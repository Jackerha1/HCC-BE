"""The agent sandbox: shell jobs for agent runs [Hợp đồng: job API observed between Dify 1.20.0's agent backend and
its local sandbox, flows zc, zd].

POST /v1/jobs/run {script, cwd, env, mode (stdio|pty), timeout, output_limit, idle_flush_seconds} starts `bash -c script`
and answers when it ends or when `timeout` seconds pass: {job_id, done, status, exit_code, output_path, output, offset,
truncated}, `output` being the end of the job's log. GET /v1/jobs lists the jobs, GET /v1/jobs/<id> is a job's status,
GET /v1/jobs/<id>/log/tail the end of its log, POST /v1/jobs/<id>/wait {timeout} waits for it, POST /v1/jobs/<id>/input
{text} writes to a pty job (a stdio job answers 409 input_unsupported), POST /v1/jobs/<id>/terminate stops it,
DELETE /v1/jobs/<id> forgets a finished one (a running one answers 409 job_running); an unknown id answers 404
job_not_found. POST /v1/snapshot/save answers the sandbox user's home as a zstd tar; POST /v1/snapshot/restore extracts
one into it ({entries, bytes_written}; 400 archive_malformed). Errors are {"error": {"code", "message"}}. Output is kept
in ~/.local/share/shellctl/jobs/<id>/output.log of the sandbox user; `offset` is the log's length.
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


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Job:
    def __init__(self, job_id: str, proc: subprocess.Popen, master_fd: int | None, output_limit: int):
        self.id, self.proc, self.master_fd, self.output_limit = job_id, proc, master_fd, output_limit
        self.dir = JOBS / job_id
        self.log = self.dir / "output.log"
        self.read_offset = 0
        self.last_output = time.monotonic()
        self.created_at = self.started_at = _now()
        self.ended_at: str | None = None
        self.terminated = False

    def status(self) -> str:
        if not self.done():
            return "running"
        self.ended_at = self.ended_at or _now()
        return "terminated" if self.terminated else "exited"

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
    """The job's output: from `offset` when given, else the last `output_limit` bytes of its log (`truncated` when the
    log is longer); `offset` is the log's length."""
    data = job.log.read_bytes() if job.log.exists() else b""
    chunk = data[offset:] if offset is not None else data
    truncated = len(chunk) > job.output_limit
    chunk = chunk[-job.output_limit :] if truncated else chunk
    job.read_offset = len(data)
    done = job.done()
    return {
        "job_id": job.id,
        "done": done,
        "status": job.status(),
        "exit_code": _exit_code(job) if done else None,
        "output_path": str(job.log),
        "output": chunk.decode("utf-8", "replace"),
        "offset": job.read_offset,
        "truncated": truncated,
    }


def _exit_code(job: Job) -> int:
    code = job.proc.returncode
    return 0 if job.terminated else (128 - code if code is not None and code < 0 else code)


def _status(job: Job) -> dict:
    done = job.done()
    return {
        "job_id": job.id,
        "status": job.status(),
        "done": done,
        "exit_code": _exit_code(job) if done else None,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "ended_at": job.ended_at,
        "offset": job.read_offset,
    }


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _unauthorized() -> JSONResponse:
    return _error("unauthorized", "missing or invalid bearer token", 401)


def _missing() -> JSONResponse:
    return _error("job_not_found", "Unknown job id", 404)


async def _wait(job: Job, timeout: float, idle_flush: float):
    deadline = time.monotonic() + timeout
    while not job.done() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    if job.done():
        await asyncio.sleep(min(idle_flush, 0.2))  # let the last bytes reach the log


async def run(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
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


async def list_jobs(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    return JSONResponse(
        {"jobs": [{"job_id": j.id, "status": j.status(), "created_at": j.created_at, "started_at": j.started_at} for j in jobs.values()]}
    )


async def status(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job = _job(request)
    return _missing() if job is None else JSONResponse(_status(job))


async def tail(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job = _job(request)
    return _missing() if job is None else JSONResponse(_answer(job))


async def wait(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job = _job(request)
    if job is None:
        return _missing()
    body = await request.json() if await request.body() else {}
    await _wait(job, float(body.get("timeout") or 30), 0.5)
    offset = body.get("offset")
    return JSONResponse(_answer(job, int(offset) if offset is not None else None))


async def send_input(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job = _job(request)
    if job is None:
        return _missing()
    if job.master_fd is None:
        return _error("input_unsupported", "stdio jobs do not support input", 409)
    body = await request.json() if await request.body() else {}
    os.write(job.master_fd, str(body.get("text") or "").encode())
    await _wait(job, float(body.get("timeout") or 5), 0.5)
    return JSONResponse(_answer(job))


async def terminate(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job = _job(request)
    if job is None:
        return _missing()
    if not job.done():
        job.terminated = True
        os.killpg(job.proc.pid, signal.SIGTERM)
        await _wait(job, 2, 0.2)
        if not job.done():
            os.killpg(job.proc.pid, signal.SIGKILL)
            await _wait(job, 2, 0.2)
    return JSONResponse(_status(job))


async def delete(request: Request) -> Response:
    if not _authorized(request):
        return _unauthorized()
    job_id = request.path_params["job_id"]
    if job_id not in jobs and not (JOBS / job_id).exists():
        return _missing()
    if job_id in jobs and not jobs[job_id].done():
        return _error("job_running", f"Job {job_id} is still running", 409)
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
    return JSONResponse({"job_id": job_id, "deleted": True})


SNAPSHOT_SKIP = "./.local/share/shellctl"  # job logs are not part of a home snapshot


async def snapshot_save(request: Request) -> Response:
    """The sandbox user's home as a zstd tar (job logs left out)."""
    if not _authorized(request):
        return _unauthorized()
    proc = await asyncio.create_subprocess_exec(
        "tar", "--zstd", "-C", str(HOME), f"--exclude={SNAPSHOT_SKIP}", "-cf", "-", ".", stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    data, err = await proc.communicate()
    if proc.returncode != 0:
        return _error("snapshot_failed", err.decode("utf-8", "replace").strip() or "snapshot failed", 500)
    return Response(data, media_type="application/octet-stream")


async def snapshot_restore(request: Request) -> Response:
    """Extract a home snapshot (zstd tar) into the sandbox user's home: {entries, bytes_written}."""
    import io
    import tarfile

    if not _authorized(request):
        return _unauthorized()
    proc = await asyncio.create_subprocess_exec("zstd", "-dc", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    raw, _err = await proc.communicate(await request.body())
    try:
        if proc.returncode != 0:
            raise tarfile.ReadError("unexpected EOF")
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            members = archive.getmembers()
            archive.extractall(HOME, filter="data")
    except (tarfile.TarError, EOFError) as exc:
        return _error("archive_malformed", f"archive malformed: {exc or 'unexpected EOF'}", 400)
    return JSONResponse({"entries": len(members), "bytes_written": sum(m.size for m in members if m.isfile())})


async def health(request: Request) -> Response:
    return Response(json.dumps({"status": "ok"}), media_type="application/json")


app = Starlette(
    routes=[
        Route("/healthz", health),
        Route("/v1/jobs", list_jobs, methods=["GET"]),
        Route("/v1/jobs/run", run, methods=["POST"]),
        Route("/v1/jobs/{job_id}", status, methods=["GET"]),
        Route("/v1/jobs/{job_id}", delete, methods=["DELETE"]),
        Route("/v1/jobs/{job_id}/log/tail", tail, methods=["GET"]),
        Route("/v1/jobs/{job_id}/wait", wait, methods=["POST"]),
        Route("/v1/jobs/{job_id}/input", send_input, methods=["POST"]),
        Route("/v1/jobs/{job_id}/terminate", terminate, methods=["POST"]),
        Route("/v1/snapshot/save", snapshot_save, methods=["POST"]),
        Route("/v1/snapshot/restore", snapshot_restore, methods=["POST"]),
    ]
)
