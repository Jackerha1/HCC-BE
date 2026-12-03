"""Direct calls to the agent sandbox and the agent backend: routes of their APIs that neither Dify's API nor its agent
backend call in the recorded flows (a job's status, log tail, wait, input, terminate, the job list, a run's event page).

A flow driver records a probe with `FlowClient.state(label, service="<probe>", ...)`; the probe runs a fixed sequence of
calls against the target's service once (no settling: the calls start and stop jobs) and the snapshot holds each call's
route template, status and body. Values that differ by nature are reduced: job ids keep their numbering through the
volatile `job` rule of the agent flows, timestamps become whether they are set. Replay compares call by call; each call
judges its route in the matrix (`[agent-sandbox] ...`, `[agent-backend] ...`).

Where the services are, per state profile:
  dify  the parity bridge's ports (`parity sides up`): sandbox 127.0.0.1:15004, agent backend 127.0.0.1:15050; their
        tokens are read from the running containers' environment
  hcc   HCC-BE's agent sandbox 127.0.0.1:5004 and agent backend 127.0.0.1:5050; tokens from HCC-BE's local-dev.vars
"""

import re
import subprocess
from pathlib import Path

import httpx

from .config import ROOT

TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
SERVICES = {"agent-sandbox": "[agent-sandbox] ", "agent-backend": "[agent-backend] "}
DIRECTIONS = {"agent-sandbox": "probe->sandbox", "agent-backend": "probe->agent"}


def _container_env(container: str, *names: str) -> str:
    for name in names:
        out = subprocess.run(["docker", "exec", container, "printenv", name], capture_output=True, text=True).stdout.strip()
        if out:
            return out
    return ""


def _local_var(name: str) -> str:
    path = Path(ROOT).parent / "local-dev.vars"
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    return ""


def endpoint(profile: str, service: str) -> tuple[str, str]:
    """(base URL, bearer token) of a service of the target."""
    if profile == "dify":
        if service == "agent-sandbox":
            return "http://127.0.0.1:15004", _container_env("docker-local_sandbox-1", "SHELLCTL_AUTH_TOKEN")
        return "http://127.0.0.1:15050", _container_env("docker-agent_backend-1", "DIFY_AGENT_SERVER_API_TOKEN", "DIFY_AGENT_API_TOKEN",
                                                         "AGENT_BACKEND_API_TOKEN")
    if service == "agent-sandbox":
        return "http://127.0.0.1:5004", _local_var("AGENT_SANDBOX_AUTH_TOKEN") or "hcc-dev-agent-sandbox"
    return "http://127.0.0.1:5050", _local_var("AGENT_BACKEND_API_TOKEN")


def _reduce(value):
    """Timestamps become whether they are set; the rest is kept for the comparison's normalisation."""
    if isinstance(value, dict):
        return {k: _reduce(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_reduce(v) for v in value]
    if isinstance(value, str) and TIMESTAMP.match(value):
        return "<timestamp>"
    return value


class Calls:
    def __init__(self, profile: str):
        self.profile, self.log, self.last = profile, [], b""

    def call(self, service: str, method: str, template: str, path: str | None = None, body=None, query=None, keep=None,
             raw: bytes | None = None) -> dict:
        base, token = endpoint(self.profile, service)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if raw is not None:
            headers["Content-Type"] = "application/octet-stream"
        resp = httpx.request(method, base + (path or template), json=body if raw is None else None, content=raw, params=query, timeout=60,
                             headers=headers)
        self.last = resp.content
        try:
            payload = resp.json()
        except ValueError:
            payload = {"kind": "binary" if not resp.headers.get("content-type", "").startswith("text") else "text",
                       "content_type": resp.headers.get("content-type", "").split(";")[0]}
        if keep:
            payload = keep(payload)
        self.log.append({"service": service, "method": method, "path": template, "status": resp.status_code, "body": _reduce(payload)})
        return payload


def sandbox_jobs(calls: Calls):
    """The job API around one stdio job and one pty job (run, list, status, tail, wait, input, terminate, delete)."""
    sb = "agent-sandbox"
    calls.call(sb, "GET", "/healthz")
    run = {"cwd": "/tmp", "env": {}, "mode": "stdio", "timeout": 1, "output_limit": 16384, "idle_flush_seconds": 0.5}
    job = calls.call(sb, "POST", "/v1/jobs/run", body={**run, "script": "echo bat-dau; sleep 4; echo xong"})["job_id"]
    calls.call(sb, "GET", "/v1/jobs", keep=lambda b: {"jobs": [j for j in b.get("jobs") or [] if j.get("job_id") == job]})
    calls.call(sb, "GET", "/v1/jobs/{job_id}", f"/v1/jobs/{job}")
    calls.call(sb, "GET", "/v1/jobs/{job_id}/log/tail", f"/v1/jobs/{job}/log/tail")
    calls.call(sb, "POST", "/v1/jobs/{job_id}/wait", f"/v1/jobs/{job}/wait", body={"timeout": 0.5})
    calls.call(sb, "POST", "/v1/jobs/{job_id}/input", f"/v1/jobs/{job}/input", body={"text": "x\n"})
    calls.call(sb, "POST", "/v1/jobs/{job_id}/terminate", f"/v1/jobs/{job}/terminate", body={})
    calls.call(sb, "GET", "/v1/jobs/{job_id}", f"/v1/jobs/{job}")
    calls.call(sb, "DELETE", "/v1/jobs/{job_id}", f"/v1/jobs/{job}")
    calls.call(sb, "GET", "/v1/jobs/{job_id}", "/v1/jobs/0000000000000000")
    pty_job = calls.call(sb, "POST", "/v1/jobs/run", body={**run, "mode": "pty", "script": "read x; echo nhan $x"})["job_id"]
    calls.call(sb, "POST", "/v1/jobs/{job_id}/input", f"/v1/jobs/{pty_job}/input", body={"text": "abc\n"})
    calls.call(sb, "POST", "/v1/jobs/{job_id}/wait", f"/v1/jobs/{pty_job}/wait", body={"timeout": 2})
    calls.call(sb, "DELETE", "/v1/jobs/{job_id}", f"/v1/jobs/{pty_job}")


def sandbox_snapshot(calls: Calls):
    """A snapshot of the sandbox user's home (a zstd tar) and its restore; a body that is no archive is refused. The
    restore counts depend on the image's home files, so their types are compared."""
    sb = "agent-sandbox"
    calls.call(sb, "POST", "/v1/snapshot/save", body={})
    archive = calls.last
    calls.call(sb, "POST", "/v1/snapshot/restore", raw=archive, keep=lambda b: {k: type(v).__name__ for k, v in b.items()})
    calls.call(sb, "POST", "/v1/snapshot/restore", body={})


def run_events(calls: Calls):
    """A run of the agent backend that fails at once (no model layer), read as a status and as pages of events."""
    import time

    ab = "agent-backend"
    run_id = calls.call(ab, "POST", "/runs", body={"composition": {"schema_version": 2, "layers": []}})["run_id"]
    for _ in range(50):  # until the run has ended (not logged: the number of polls varies)
        base, token = endpoint(calls.profile, ab)
        if httpx.get(f"{base}/runs/{run_id}", headers={"Authorization": f"Bearer {token}"}, timeout=30).json().get("status") != "running":
            break
        time.sleep(0.2)
    calls.call(ab, "GET", "/runs/{run_id}", f"/runs/{run_id}")
    first = calls.call(ab, "GET", "/runs/{run_id}/events", f"/runs/{run_id}/events", query={"limit": 1})
    after = {"after": first.get("next_cursor") or "0-0", "limit": 10}
    calls.call(ab, "GET", "/runs/{run_id}/events", f"/runs/{run_id}/events", query=after)
    calls.call(ab, "GET", "/runs/{run_id}/events", f"/runs/{run_id}/events")
    calls.call(ab, "GET", "/runs/{run_id}/events", "/runs/00000000-0000-0000-0000-000000000000/events")
    calls.call(ab, "POST", "/runs/{run_id}/cancel", f"/runs/{run_id}/cancel", body={"reason": None, "message": None})


def openapi_contract(body):
    """An OpenAPI document reduced to its contract: version and each path with its methods. Titles, descriptions and
    schema names are each backend's own wording."""
    if not isinstance(body, dict) or "paths" not in body:
        return body
    return {"openapi": body.get("openapi"),
            "paths": {path: sorted(m for m in ops if m in ("get", "post", "put", "patch", "delete")) for path, ops in sorted(body["paths"].items())}}


def agent_docs(calls: Calls):
    """The agent backend's API documentation pages: the OpenAPI document (compared as its contract) and the pages
    that render it (compared by type)."""
    ab = "agent-backend"
    calls.call(ab, "GET", "/openapi.json", keep=openapi_contract)
    for page in ("/docs", "/docs/oauth2-redirect", "/redoc"):
        calls.call(ab, "GET", page)


PROBES = {"sandbox-jobs": sandbox_jobs, "sandbox-snapshot": sandbox_snapshot, "run-events": run_events, "agent-docs": agent_docs}


def snapshot(profile: str, scope: dict) -> dict:
    calls = Calls(profile)
    PROBES[scope["service"]](calls, *(scope.get("args") or []))
    return {"calls": calls.log}


def checks(expected: dict, actual: dict, diffs: list) -> list:
    """(direction, method, route, ok) of each recorded call: ok when no difference was found under that call."""
    failed = {int(m.group(1)) for d in diffs if (m := re.match(r"\$state(?:\.value)?\.calls\[(\d+)\]", str(d[0])))}
    return [(DIRECTIONS[c["service"]], c["method"], c["path"], i not in failed) for i, c in enumerate(expected.get("calls") or [])]
