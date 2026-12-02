"""Jobs in the agent sandbox."""

import httpx

from . import config

ADMIN = {"mode": "stdio", "output_limit": 16384, "idle_flush_seconds": 0.5}


def _client(timeout: float = 120) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=config.SANDBOX_URL, timeout=timeout, headers={"Authorization": f"Bearer {config.SANDBOX_TOKEN}"})


async def run(script: str, *, cwd: str, env: dict, mode: str = "stdio", timeout: float = 30.0, keep: bool = False) -> dict:
    """Run a job and wait for it (up to `timeout`); a finished admin job is deleted afterwards."""
    async with _client(timeout + 30) as client:
        resp = await client.post(
            "/v1/jobs/run",
            json={
                "script": script,
                "cwd": cwd,
                "env": env,
                "mode": mode,
                "timeout": timeout,
                "output_limit": 16384,
                "idle_flush_seconds": 0.5,
            },
        )
        resp.raise_for_status()
        result = resp.json()
        if not keep and result.get("done"):
            await client.delete(f"/v1/jobs/{result['job_id']}")
        return result


async def wait(job_id: str, timeout: float = 30.0) -> dict:
    async with _client(timeout + 30) as client:
        resp = await client.post(f"/v1/jobs/{job_id}/wait", json={"timeout": timeout})
        resp.raise_for_status()
        return resp.json()


async def send_input(job_id: str, text: str, timeout: float = 30.0) -> dict:
    async with _client(timeout + 30) as client:
        resp = await client.post(f"/v1/jobs/{job_id}/input", json={"text": text, "timeout": timeout})
        resp.raise_for_status()
        return resp.json()


async def interrupt(job_id: str, grace_seconds: float = 10.0) -> dict:
    """Stop a job (`terminate`), then read what it wrote last."""
    async with _client(grace_seconds + 30) as client:
        resp = await client.post(f"/v1/jobs/{job_id}/terminate", json={})
        resp.raise_for_status()
        tail = await client.get(f"/v1/jobs/{job_id}/log/tail")
        tail.raise_for_status()
        return tail.json()


async def delete(job_id: str):
    async with _client() as client:
        await client.delete(f"/v1/jobs/{job_id}")


def home(binding_id: str) -> str:
    return f"{config.HOME_ROOT}/{binding_id}"


def workspace(workspace_id: str) -> str:
    return f"{config.WORKSPACE_ROOT}/{workspace_id}"


async def prepare(binding_id: str, workspace_id: str):
    await run(
        f"exec 2>&1\nset -eu\nmkdir -p {workspace(workspace_id)}\nmkdir -p {home(binding_id)}\n"
        f"chmod 700 {home(binding_id)} {workspace(workspace_id)}",
        cwd=config.WORKSPACE_ROOT,
        env={"HOME": config.HOME_ROOT},
    )


async def check(binding_id: str, workspace_id: str):
    await run(
        f"exec 2>&1\nset -eu\ntest -d {home(binding_id)}\ntest -d {workspace(workspace_id)}",
        cwd=workspace(workspace_id),
        env={"HOME": home(binding_id)},
        timeout=10.0,
    )


async def destroy(binding_id: str, workspace_id: str | None):
    targets = home(binding_id) + (f" {workspace(workspace_id)}" if workspace_id else "")
    await run(f"exec 2>&1\nrm -rf -- {targets}", cwd=config.WORKSPACE_ROOT, env={"HOME": config.HOME_ROOT})
