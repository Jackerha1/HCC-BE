"""Plugin operations shared by routes and background jobs."""

import time

from . import daemon
from .daemon import DaemonError

TASK_DONE = ("success", "failed")


def uninstall(ctx, installation_id: str):
    """Uninstall one installation of the workspace; returns the daemon's result."""
    tenant_id = str(ctx.tenant.id)
    try:
        installed = daemon.request("GET", tenant_id, "management/list", params={"page": 1, "page_size": 256, "response_type": "paged"})
        found = next((p for p in installed["list"] if p.get("id") == installation_id), None)
        result = daemon.request("POST", tenant_id, "management/uninstall", json_body={"plugin_installation_id": installation_id})
    except DaemonError as exc:
        raise exc.as_plugin_error() from exc
    if found and found.get("plugin_id"):
        from apps.models import services as model_services

        model_services.forget_plugin(tenant_id, found["plugin_id"])
    return result


def upload_package(tenant_id: str, content: bytes) -> dict:
    return daemon.request(
        "POST",
        tenant_id,
        "management/install/upload/package",
        data={"verify_signature": "false"},
        files={"dify_pkg": ("dify_pkg", content, "application/octet-stream")},
    )


def install_identifiers(tenant_id: str, uids: list[str], source: str, metas: list[dict]) -> dict:
    """Ask the daemon to install packages it stores; the provider catalog of the workspace changes."""
    from apps.models.services import bump_providers_generation

    data = daemon.request(
        "POST", tenant_id, "management/install/identifiers", json_body={"plugin_unique_identifiers": uids, "source": source, "metas": metas}
    )
    bump_providers_generation(tenant_id)
    return data


def wait_task(tenant_id: str, task_id: str, timeout: float = 600, interval: float = 2) -> dict:
    """Poll an install task until it succeeded or failed (or the timeout passed)."""
    deadline = time.monotonic() + timeout
    while True:
        task = daemon.request("GET", tenant_id, f"management/install/tasks/{task_id}")
        if task.get("status") in TASK_DONE or time.monotonic() > deadline:
            return task
        time.sleep(interval)


def list_installed(tenant_id: str) -> list[dict]:
    plugins: list[dict] = []
    page = 1
    while True:
        data = daemon.request("GET", tenant_id, "management/list", params={"page": page, "page_size": 256, "response_type": "paged"})
        plugins += data.get("list") or []
        if len(plugins) >= data.get("total", 0) or not data.get("list"):
            return plugins
        page += 1
