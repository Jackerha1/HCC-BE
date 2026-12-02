"""HTTP client of the agent backend [Hợp đồng: API observed between Dify 1.20.0 and its agent backend].

POST /execution-bindings, POST /execution-bindings/destroy, POST /runs, GET /runs/<id>, GET /runs/<id>/events/sse,
POST /runs/<id>/cancel, POST /home-snapshots/from-binding, POST /home-snapshots/delete; bearer token
AGENT_BACKEND_API_TOKEN.
"""

import httpx
from django.conf import settings

from core import kv
from core.errors import ApiError

from .models import AgentHomeSnapshot, AgentWorkspace, AgentWorkspaceBinding

TASK_KEY = "agent_run_task:{}"
READ_LIMIT = 262144  # bytes of a file the console sandbox view reads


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


def destroy_refs(binding_ref: str, workspace_ref: str | None, destroy_workspace: bool = True):
    _post(
        "/execution-bindings/destroy", {"binding_ref": binding_ref, "destroy_workspace": destroy_workspace, "workspace_ref": workspace_ref}
    )


def destroy_binding(binding: AgentWorkspaceBinding, workspace: AgentWorkspace | None, destroy_workspace: bool = True):
    destroy_refs(binding.backend_binding_ref, workspace.backend_workspace_ref if workspace else None, destroy_workspace)


def delete_home_snapshot(snapshot: AgentHomeSnapshot):
    _post("/home-snapshots/delete", {"snapshot_ref": snapshot.snapshot_ref})


def stop_task(agent, task_id: str):
    """Cancel the run a chat task started (a task that is not running is ignored)."""
    run_id = kv.get_json(TASK_KEY.format(task_id))
    if not run_id:
        return
    _post(f"/runs/{run_id}/cancel", {"reason": None, "message": None})


def collect_resources(tenant_id: str, agent_id: str, bindings: list | None = None):
    """With `bindings` ([binding_ref, workspace_ref] pairs whose rows are already gone, as a build chat's once applied),
    destroy those on the agent backend. Without, remove what a deleted agent left: each binding and its workspace are
    destroyed on the backend and their rows deleted, then its home snapshots (as Dify, flow zg)."""
    if bindings is not None:
        for binding_ref, workspace_ref in bindings:
            destroy_refs(binding_ref, workspace_ref)
        return
    for binding in AgentWorkspaceBinding.objects.filter(tenant_id=tenant_id, agent_id=agent_id):
        workspace = AgentWorkspace.objects.filter(id=binding.workspace_id).first()
        if binding.status == "active":
            destroy_binding(binding, workspace)
        binding.delete()
        if workspace is not None:
            workspace.delete()
    for snapshot in AgentHomeSnapshot.objects.filter(tenant_id=tenant_id, agent_id=agent_id):
        if snapshot.status == "active":
            delete_home_snapshot(snapshot)
        snapshot.delete()


def sandbox_view(binding: AgentWorkspaceBinding, action: str, path: str | None, account_id=None) -> dict:
    """The console's look into a binding's workspace: info (answered here), list, read and download (the agent backend's
    `execution-bindings/files/*`); a backend refusal is the console's answer (code and message)."""
    if not action:
        return {"workspace_cwd": "."}
    payload: dict = {"backend_binding_ref": binding.backend_binding_ref, "path": path or "."}
    if action == "read":
        payload["max_bytes"] = READ_LIMIT
    if action == "download":
        payload["execution_context"] = {
            "agent_config_version_id": str(binding.agent_config_version_id),
            "agent_config_version_kind": binding.agent_config_version_kind,
            "agent_id": str(binding.agent_id),
            "agent_mode": "agent_app",
            "app_id": str(binding.app_id),
            "conversation_id": None,
            "invoke_from": "debugger",
            "node_execution_id": None,
            "node_id": None,
            "tenant_id": str(binding.tenant_id),
            "trace_id": None,
            "tracing": None,
            "user_from": "account",
            "user_id": str(account_id) if account_id else None,
            "workflow_id": None,
            "workflow_run_id": None,
        }
    timeout = settings.AGENT_BACKEND_BINDING_FILE_DOWNLOAD_TIMEOUT_SECONDS if action == "download" else None
    with _client(timeout) as client:
        resp = client.post(f"/execution-bindings/files/{action}", json=payload)
    if resp.status_code >= 400:
        detail = (resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}).get("detail") or {}
        raise ApiError(resp.status_code, detail.get("code") or "agent_backend_error", detail.get("message") or resp.text)
    return resp.json()
