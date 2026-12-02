"""Runs of agents through the agent backend: bindings, runs, stop, home snapshots, sandbox reads, resource cleanup.

Every agent run happens in a workspace of the agent backend bound to a conversation, a build draft or a node run
(`agent_workspaces`, `agent_workspace_bindings`). The console's sandbox routes read the binding of the caller; with
none they answer `no_active_binding`.
"""

from core.errors import ApiError

from .models import Agent, AgentWorkspaceBinding

NO_BINDING = ("no_active_binding", "this caller has no active Agent Workspace Binding")


def collect_agent_resources_later(agent: Agent, bindings: list | None = None, *, agent_id=None):
    """Queue the job `collect_agent_resources`: the given backend bindings, or everything of a deleted agent (whose id is
    passed as `agent_id`: a deleted instance has none)."""
    from .models import AgentHomeSnapshot
    from .tasks import collect_agent_resources

    agent_id = agent_id or agent.id
    left = (
        AgentWorkspaceBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent_id, status="active").exists()
        or AgentHomeSnapshot.objects.filter(tenant_id=agent.tenant_id, agent_id=agent_id, status="active").exists()
    )
    if bindings is not None or left:
        # queued a little later, as Dify's job runs after the request has answered (zd: its calls are background traffic)
        collect_agent_resources.apply_async(args=(str(agent.tenant_id), str(agent_id), bindings), countdown=3)


def retire_build_chat(agent: Agent, draft):
    """An applied build draft goes away with its workspace and binding; the backend binding is destroyed later."""
    from .models import AgentWorkspace

    binding = (
        AgentWorkspaceBinding.objects.filter(id=draft.agent_workspace_binding_id).first() if draft.agent_workspace_binding_id else None
    )
    refs = None
    if binding is not None:
        workspace = AgentWorkspace.objects.filter(id=binding.workspace_id).first()
        refs = [[binding.backend_binding_ref, workspace.backend_workspace_ref if workspace else None]]
        binding.delete()
        if workspace is not None:
            workspace.delete()
    draft.delete()
    if refs:
        collect_agent_resources_later(agent, refs)


def snapshot_build_home(agent: Agent, draft, account_id):
    """Keep the home directory of the build chat's workspace for the applied configuration (nothing without a binding)."""
    if draft.agent_workspace_binding_id is None:
        return None
    from . import build_chat

    return build_chat.snapshot_home(agent, draft)


def finalize_build_chat(agent: Agent, account_id):
    """End the account's build chat: the agent persists what the chat changed (flow zc)."""
    from . import build_chat

    build_chat.finalize(agent, account_id)


def stop_task(agent: Agent, task_id: str, account_id):
    from . import backend_client

    backend_client.stop_task(agent, task_id)


def console_sandbox(agent: Agent, account_id, caller_type: str, caller_id: str, action: str, path: str | None) -> dict:
    """The sandbox of the console caller's binding: the console preview chat or a build chat of this account."""
    binding = _caller_binding(agent, account_id, caller_type, caller_id)
    if binding is None:
        raise ApiError(404, *NO_BINDING)
    from . import backend_client

    return backend_client.sandbox_view(binding, action, path, account_id)


def _caller_binding(agent: Agent, account_id, caller_type: str, caller_id: str):
    from . import service

    if caller_type == "build_draft":
        draft = service.build_draft(agent, account_id)
        # the caller is this account's build draft, named by its id
        if draft is None or draft.agent_workspace_binding_id is None or str(draft.id) != str(caller_id):
            return None
        return AgentWorkspaceBinding.objects.filter(id=draft.agent_workspace_binding_id, status="active").first()
    # conversations of the console preview only (closed in this edition): API and web app conversations are not callers
    return None
