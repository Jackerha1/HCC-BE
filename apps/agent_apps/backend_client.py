"""HTTP client of the agent backend [Hợp đồng: API observed between Dify 1.20.0 and its agent backend].

POST /execution-bindings, POST /execution-bindings/destroy, POST /runs, GET /runs/<id>, GET /runs/<id>/events/sse,
POST /runs/<id>/cancel, POST /home-snapshots/from-binding, POST /home-snapshots/delete; bearer token
AGENT_BACKEND_API_TOKEN.
"""

import httpx
from django.conf import settings
from django.utils import timezone

from core import kv

from .models import AgentHomeSnapshot, AgentWorkspace, AgentWorkspaceBinding

TASK_KEY = "agent_run_task:{}"


def _client(timeout: float | None = None) -> httpx.Client:
    return httpx.Client(
        base_url=settings.AGENT_BACKEND_BASE_URL.rstrip("/"),
        timeout=timeout or settings.AGENT_BACKEND_TIMEOUT,
        headers={"Authorization": f"Bearer {settings.AGENT_BACKEND_API_TOKEN}"},
    )


def _post(path: str, payload: dict) -> httpx.Response:
    with _client() as client:
        resp = client.post(path, json=payload)
    resp.raise_for_status()
    return resp


def destroy_binding(binding: AgentWorkspaceBinding, workspace: AgentWorkspace | None, destroy_workspace: bool = True):
    _post(
        "/execution-bindings/destroy",
        {
            "binding_ref": binding.backend_binding_ref,
            "destroy_workspace": destroy_workspace,
            "workspace_ref": workspace.backend_workspace_ref if workspace else None,
        },
    )


def delete_home_snapshot(snapshot: AgentHomeSnapshot):
    _post("/home-snapshots/delete", {"snapshot_ref": snapshot.snapshot_ref})


def stop_task(agent, task_id: str):
    """Cancel the run a chat task started (a task that is not running is ignored)."""
    run_id = kv.get_json(TASK_KEY.format(task_id))
    if not run_id:
        return
    _post(f"/runs/{run_id}/cancel", {"reason": None, "message": None})


def collect_resources(tenant_id: str, agent_id: str):
    now = timezone.now().replace(tzinfo=None)
    for binding in AgentWorkspaceBinding.objects.filter(tenant_id=tenant_id, agent_id=agent_id, status="active"):
        workspace = AgentWorkspace.objects.filter(id=binding.workspace_id).first()
        destroy_binding(binding, workspace)
        binding.status, binding.retired_at = "retired", now
        binding.save(update_fields=["status", "retired_at"])
        if workspace is not None:
            workspace.status, workspace.retired_at, workspace.active_guard = "retired", now, None
            workspace.save(update_fields=["status", "retired_at", "active_guard"])
    for snapshot in AgentHomeSnapshot.objects.filter(tenant_id=tenant_id, agent_id=agent_id, status="active"):
        delete_home_snapshot(snapshot)
        snapshot.status, snapshot.retired_at = "retired", now
        snapshot.save(update_fields=["status", "retired_at"])


def sandbox_view(binding: AgentWorkspaceBinding, action: str, path: str | None, account_id=None) -> dict:
    """The console's look into a binding's workspace (info, list, read, download), answered by the agent backend."""
    claims = {
        "tenant_id": str(binding.tenant_id),
        "user_id": str(account_id) if account_id else None,
        "user_from": "account",
        "invoke_from": "debugger",
        "app_id": str(binding.app_id),
        "agent_id": str(binding.agent_id),
        "agent_config_version_id": str(binding.agent_config_version_id),
        "agent_config_version_kind": binding.agent_config_version_kind,
    }
    resp = _post(
        "/execution-bindings/files",
        {"binding_ref": binding.backend_binding_ref, "action": action or "info", "path": path, "claims": claims},
    )
    return resp.json()
