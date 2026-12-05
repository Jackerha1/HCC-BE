"""The build chat of an agent's build draft [Hợp đồng: calls measured on Dify 1.20.0, flow zc; the console's Build
chat, web flow web-agents].

A message of the Build chat (`POST /console/api/agent/<id>/chat-messages`, `draft_type=debug_build`) runs the agent on
the account's build draft in its debug conversation, through the build draft's binding: the agent changes the draft
with the sandbox's `dify-agent config` commands. Its first message binds a workspace to the build draft (version kind
`build_draft`, the debug conversation, debugger caller). `finalize` runs the agent once more on that binding to persist
what the chat changed in the draft's configuration (its note); the answer waits for the run's end. `apply` keeps a
snapshot of that binding's home for the configuration it applies. The instruction to the agent is HCC's own wording.
"""

import json
import uuid

from django.conf import settings

from apps.applications.models import App
from core.errors import ApiError

from . import chat, service
from . import soul as souls
from .chat import backend, composition
from .models import AgentConfigDraft, AgentHomeSnapshot, AgentWorkspace, AgentWorkspaceBinding

FINALIZE = (
    "Wrap up this build chat. Keep in the agent's configuration only what this chat changed and is meant to stay: when the "
    "chat settled something the agent should remember, write it to .dify_conf/note.md and run `dify-agent config note push "
    "./.dify_conf/note.md` with shell_run. Do not install anything, change other files or run checks. When nothing needs to "
    "be kept, answer that the configuration is unchanged."
)


def _binding(app: App, agent, draft: AgentConfigDraft) -> AgentWorkspaceBinding:
    binding = (
        AgentWorkspaceBinding.objects.filter(id=draft.agent_workspace_binding_id, status="active").first()
        if draft.agent_workspace_binding_id
        else None
    )
    if binding is not None:
        return binding
    from core.ids import uuid7

    workspace = AgentWorkspace.objects.create(
        id=uuid7(),
        tenant_id=agent.tenant_id,
        app_id=app.id,
        owner_type="build_draft",
        owner_id=draft.id,
        owner_scope_key=str(draft.account_id or ""),
        backend_workspace_ref="",
    )
    binding_id = uuid7()
    with backend() as client:
        resp = client.post(
            "/execution-bindings",
            json={
                "tenant_id": str(agent.tenant_id),
                "agent_id": str(agent.id),
                "binding_id": str(binding_id),
                "workspace_id": str(workspace.id),
                "existing_workspace_ref": None,
                "home_snapshot_ref": None,
            },
        )
        resp.raise_for_status()
        refs = resp.json()
    workspace.backend_workspace_ref = refs["workspace_ref"]
    workspace.save(update_fields=["backend_workspace_ref"])
    binding = AgentWorkspaceBinding.objects.create(
        id=binding_id,
        tenant_id=agent.tenant_id,
        app_id=app.id,
        workspace_id=workspace.id,
        agent_id=agent.id,
        agent_config_version_id=draft.id,
        agent_config_version_kind="build_draft",
        backend_binding_ref=refs["binding_ref"],
    )
    draft.agent_workspace_binding_id = binding.id
    draft.save(update_fields=["agent_workspace_binding_id"])
    return binding


def finalize(agent, account_id):
    draft = service.build_draft(agent, account_id)
    if draft is None:
        raise service.version_not_found()
    app = service.backing_app(agent)
    conversation = service.debug_conversation(agent, account_id)
    soul = souls.load(draft.config_snapshot)
    binding = _binding(app, agent, draft)
    session = json.loads(binding.session_snapshot) if binding.session_snapshot else None
    body = {
        "composition": composition(
            app,
            agent,
            soul,
            binding,
            version_id=draft.id,
            version_kind="build_draft",
            user_id=account_id,
            user_from="account",
            invoke_from="debugger",
            conversation_id=conversation.id,
            text=FINALIZE,
            files=[],
        ),
        "idempotency_key": str(uuid.uuid4()),
        "session_snapshot": session,
        "metadata": {
            "tenant_id": str(agent.tenant_id),
            "app_id": str(app.id),
            "agent_id": str(agent.id),
            "agent_config_snapshot_id": str(draft.id),
            "conversation_id": str(conversation.id),
        },
    }
    with backend() as client:
        resp = client.post("/runs", json=body)
        resp.raise_for_status()
        run_id = resp.json()["run_id"]
        with client.stream("GET", f"/runs/{run_id}/events/sse") as stream:
            for line in stream.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                if event.get("type") in ("run_succeeded", "run_failed", "run_cancelled"):
                    snapshot = (event.get("data") or {}).get("session_snapshot")
                    if snapshot is not None:
                        binding.session_snapshot = json.dumps(snapshot, ensure_ascii=False)
                        binding.save(update_fields=["session_snapshot"])
                    break


class BuildTurn(chat.Turn):
    """One message of an account's build chat: the run uses the account's build draft, in its debug conversation."""

    version_kind = "build_draft"
    user_from = "account"
    invoke_from = "debugger"
    creator_role = "account"

    def _configuration(self) -> tuple:
        draft = service.build_draft(self.agent, self.user.id)
        if draft is None:
            raise service.version_not_found()
        self.draft: AgentConfigDraft = draft
        return draft.id, souls.load(draft.config_snapshot)

    def _conversation(self):
        conversation = service.debug_conversation(self.agent, self.user.id)
        if self.payload.conversation_id and self.payload.conversation_id != str(conversation.id):
            raise ApiError(404, "not_found", "Conversation Not Exists.")
        return conversation

    def _message_source(self) -> dict:
        return {"from_source": "console", "from_account_id": self.user.id, "invoke_from": "debugger"}

    def _bind(self) -> AgentWorkspaceBinding:
        return _binding(self.app, self.agent, self.draft)


def build_chat(agent, account, payload):
    """Answer a message of the account's build chat as a stream (streaming only, as the agent app's chat)."""
    if payload.response_mode != "streaming":
        raise ApiError(400, "bad_request", "Agent App only supports streaming response mode.")
    return chat.stream(BuildTurn(service.backing_app(agent), agent, account, payload))


def snapshot_home(agent, draft: AgentConfigDraft) -> AgentHomeSnapshot | None:
    """Keep the build chat's home for the configuration it applies (the shared draft points at the snapshot)."""
    from core.ids import uuid7

    if draft.agent_workspace_binding_id is None:
        return None
    binding = AgentWorkspaceBinding.objects.filter(id=draft.agent_workspace_binding_id, status="active").first()
    if binding is None:
        return None
    snapshot_id = uuid7()
    with backend(settings.AGENT_BACKEND_HOME_SNAPSHOT_TIMEOUT_SECONDS) as client:
        resp = client.post(
            "/home-snapshots/from-binding",
            json={
                "tenant_id": str(agent.tenant_id),
                "agent_id": str(agent.id),
                "home_snapshot_id": str(snapshot_id),
                "backend_binding_ref": binding.backend_binding_ref,
            },
        )
        resp.raise_for_status()
        ref = resp.json()["snapshot_ref"]
    return AgentHomeSnapshot.objects.create(id=snapshot_id, tenant_id=agent.tenant_id, agent_id=agent.id, snapshot_ref=ref)
