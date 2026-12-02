"""The agent sandbox: shell jobs for agent runs [Hợp đồng: job API observed between Dify 1.20.0's agent backend and
its local sandbox, flows zc, zd].

POST /v1/jobs/run {script, cwd, env, mode (stdio|pty), timeout, output_limit, idle_flush_seconds} starts `bash -c script`
and answers when it ends or when `timeout` seconds pass: {job_id, status, done, exit_code, output, output_path,
truncated, offset}. GET /v1/jobs/<id>?offset=&timeout= waits for more output, POST /v1/jobs/<id>/input writes stdin,
POST /v1/jobs/<id>/interrupt stops the job, DELETE /v1/jobs/<id> forgets it. Output is kept in
~/.local/share/shellctl/jobs/<id>/output.log of the sandbox user; `offset` is how many bytes of it were read.
Bearer token: SANDBOX_AUTH_TOKEN. Run as the sandbox user; every binding has its own home and workspace (mode 700).
"""

import asyncio
import json
import os
import pty
import secrets
import signal
import subprocess
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

HOME = Path(os.environ.get("SANDBOX_HOME", "/home/dify"))
JOBS = HOME / ".local" / "share" / "shellctl" / "jobs"
TOKEN = os.environ.get("SANDBOX_AUTH_TOKEN", "")
JOBS.mkdir(parents=True, exist_ok=True)


class Job:
    def __init__(self, job_id: str, proc: subprocess.Popen, master_fd: int | None, output_limit: int):
        self.id, self.proc, self.master_fd, self.output_limit = job_id, proc, master_fd, output_limit
        self.dir = JOBS / job_id
        self.log = self.dir / "output.log"
        self.read_offset = 0
        self.last_output = time.monotonic()

    def done(self) -> bool:
        return self.proc.poll() is not None


jobs: dict[str, Job] = {}


def _authorized(request: Request) -> bool:
    return not TOKEN or request.headers.get("authorization", "") == f"Bearer {TOKEN}"


async def _pump(job: Job, stream):
    """Copy the job's output to its log (a pty writes \\r\\n; the log keeps \\n)."""
    loop = asyncio.get_running_loop()
    with job.log.open("ab") as out:
        while True:
            try:
                chunk = await loop.run_in_executor(None, stream, 65536)
            except OSError:
                break
            if not chunk:
                break
            out.write(chunk.replace(b"\r\n", b"\n"))
            out.flush()
            job.last_output = time.monotonic()


def _answer(job: Job, offset: int | None = None) -> dict:
    start = job.read_offset if offset is None else offset
    data = job.log.read_bytes() if job.log.exists() else b""
    chunk = data[start:]
    truncated = len(chunk) > job.output_limit
    chunk = chunk[: job.output_limit]
    job.read_offset = start + len(chunk)
    done = job.done()
    return {
        "job_id": job.id,
        "status": "exited" if done else "running",
        "done": done,
        "exit_code": job.proc.returncode if done else None,
        "output": chunk.decode("utf-8", "replace"),
        "output_path": str(job.log),
        "truncated": truncated,
        "offset": job.read_offset,
    }


async def _wait(job: Job, timeout: float, idle_flush: float):
    deadline = time.monotonic() + timeout
    while not job.done() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    if job.done():
        await asyncio.sleep(min(idle_flush, 0.2))  # let the last bytes reach the log


async def run(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    body = await request.json()
    job_id = secrets.token_hex(8)
    job_dir = JOBS / job_id
    job_dir.mkdir(parents=True)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", **{k: str(v) for k, v in (body.get("env") or {}).items()}}
    cwd = body.get("cwd") or str(HOME)
    if body.get("mode") == "pty":
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            ["bash", "-c", body["script"]],
            cwd=cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave)
        job = Job(job_id, proc, master, int(body.get("output_limit") or 16384))
        asyncio.create_task(_pump(job, lambda n: os.read(master, n)))
    else:
        proc = subprocess.Popen(
            ["bash", "-c", body["script"]],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        job = Job(job_id, proc, None, int(body.get("output_limit") or 16384))
        asyncio.create_task(_pump(job, proc.stdout.read1))
    jobs[job_id] = job
    await _wait(job, float(body.get("timeout") or 30), float(body.get("idle_flush_seconds") or 0.5))
    return JSONResponse(_answer(job))


def _job(request: Request) -> Job | None:
    return jobs.get(request.path_params["job_id"])


async def wait(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    job = _job(request)
    if job is None:
        return JSONResponse({"error": "job not found"}, status_code=404)
    offset = request.query_params.get("offset")
    await _wait(job, float(request.query_params.get("timeout") or 30), 0.5)
    return JSONResponse(_answer(job, int(offset) if offset is not None else None))


async def send_input(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    job = _job(request)
    if job is None:
        return JSONResponse({"error": "job not found"}, status_code=404)
    text = (await request.json()).get("text") or ""
    if job.master_fd is not None:
        os.write(job.master_fd, text.encode())
    elif job.proc.stdin:
        job.proc.stdin.write(text.encode())
        job.proc.stdin.flush()
    await _wait(job, float(request.query_params.get("timeout") or 5), 0.5)
    return JSONResponse(_answer(job))


async def interrupt(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    job = _job(request)
    if job is None:
        return JSONResponse({"error": "job not found"}, status_code=404)
    grace = float((await request.json() if await request.body() else {}).get("grace_seconds") or 2)
    if not job.done():
        os.killpg(job.proc.pid, signal.SIGINT)
        await _wait(job, grace, 0.2)
        if not job.done():
            os.killpg(job.proc.pid, signal.SIGKILL)
            await _wait(job, 2, 0.2)
    return JSONResponse(_answer(job))


async def delete(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    job_id = request.path_params["job_id"]
    job = jobs.pop(job_id, None)
    if job is not None:
        if not job.done():
            os.killpg(job.proc.pid, signal.SIGKILL)
        if job.master_fd is not None:
            try:
                os.close(job.master_fd)
            except OSError:
                pass
    for path in sorted((JOBS / job_id).glob("**/*"), reverse=True) if (JOBS / job_id).exists() else []:
        path.unlink(missing_ok=True) if path.is_file() else path.rmdir()
    if (JOBS / job_id).exists():
        (JOBS / job_id).rmdir()
    return JSONResponse({"deleted": True, "job_id": job_id})


async def health(request: Request) -> Response:
    return Response(json.dumps({"status": "ok"}), media_type="application/json")


app = Starlette(
    routes=[
        Route("/health", health),
        Route("/v1/jobs/run", run, methods=["POST"]),
        Route("/v1/jobs/{job_id}", wait, methods=["GET"]),
        Route("/v1/jobs/{job_id}", delete, methods=["DELETE"]),
        Route("/v1/jobs/{job_id}/input", send_input, methods=["POST"]),
        Route("/v1/jobs/{job_id}/interrupt", interrupt, methods=["POST"]),
    ]
)
