"""Chat with a published agent app through the Service API [Hợp đồng: behaviour measured on Dify 1.20.0, flows zc, zd, ze].

Each conversation gets a workspace of the agent backend and a binding to the agent's published configuration; a message
starts a run with the configuration as `composition` layers and the binding's session (the history of earlier runs).
The run's events become the chat events: a tool call is an `agent_thought` (again when called and when its result
comes), answer text an `agent_thought` and an `agent_message` per delta, the end `message` and `message_end`; a stopped
run ends with `message_end` only. Streaming only. The console's Build chat (`build_chat.BuildTurn`) runs the same way on
an account's build draft.
"""

import json
import time
import uuid
from decimal import Decimal

import httpx
from django.conf import settings
from django.http import StreamingHttpResponse

from apps.applications.models import App, Conversation, Message, MessageAgentThought
from apps.apps_runtime import generate as gen
from core import kv
from core.errors import ApiError
from core.http import live_stream, sse_text
from core.ids import uuid7
from core.timefmt import epoch, utcnow

from . import service
from . import soul as souls
from .models import Agent, AgentConfigSnapshot, AgentSkillBinding, AgentWorkspace, AgentWorkspaceBinding

TASK_KEY = "agent_run_task:{}"
CONTEXT_WINDOW = 131072


def backend(timeout: float = 600) -> httpx.Client:
    return httpx.Client(
        base_url=settings.AGENT_BACKEND_BASE_URL.rstrip("/"),
        timeout=timeout,
        headers={"Authorization": f"Bearer {settings.AGENT_BACKEND_API_TOKEN}"},
    )


# answers of the fake agent backend (AGENT_BACKEND_USE_FAKE), per AGENT_BACKEND_FAKE_SCENARIO (Dify 1.20.0, flow zm)
FAKE_ANSWERS = {"success": "hello agent"}


def run_events(client: httpx.Client, run_id: str):
    """The run's events from the agent backend's stream, None for a keep-alive. A dropped or silent stream
    (AGENT_BACKEND_STREAM_READ_TIMEOUT_SECONDS) is opened again after the last event read, at most
    AGENT_BACKEND_STREAM_MAX_RECONNECTS times."""
    last_id, reconnects = None, 0
    timeout = httpx.Timeout(settings.AGENT_BACKEND_TIMEOUT, read=settings.AGENT_BACKEND_STREAM_READ_TIMEOUT_SECONDS)
    while True:
        headers: dict[str, str] = {"Last-Event-ID": last_id} if last_id else {}
        try:
            with client.stream("GET", f"/runs/{run_id}/events/sse", headers=headers, timeout=timeout) as stream:
                for line in stream.iter_lines():
                    if line.startswith(":"):
                        yield None
                    elif line.startswith("id:"):
                        last_id = line[3:].strip()
                    elif line.startswith("data:"):
                        event = json.loads(line[5:])
                        yield event
                        if event.get("type") in ("run_succeeded", "run_failed", "run_cancelled"):
                            return
            return
        except (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.ReadError):
            reconnects += 1
            if reconnects > settings.AGENT_BACKEND_STREAM_MAX_RECONNECTS:
                raise


def published_snapshot(agent: Agent) -> AgentConfigSnapshot:
    versions = service.versions(agent)
    if not versions:
        raise ApiError(400, "agent_not_published", "Agent is not published.")
    active = next((v for v in versions if v.id == agent.active_config_snapshot_id), None)
    return active or versions[-1]


def _binding(app: App, agent: Agent, conversation: Conversation, snapshot: AgentConfigSnapshot) -> AgentWorkspaceBinding:
    binding = (
        AgentWorkspaceBinding.objects.filter(id=conversation.agent_workspace_binding_id, status="active").first()
        if conversation.agent_workspace_binding_id
        else None
    )
    if binding is not None:
        return binding
    workspace = AgentWorkspace.objects.create(
        id=uuid7(),
        tenant_id=app.tenant_id,
        app_id=app.id,
        owner_type="conversation",
        owner_id=conversation.id,
        owner_scope_key="",
        backend_workspace_ref="",
    )
    binding_id = uuid7()
    with backend() as client:
        resp = client.post(
            "/execution-bindings",
            json={
                "tenant_id": str(app.tenant_id),
                "agent_id": str(agent.id),
                "binding_id": str(binding_id),
                "workspace_id": str(workspace.id),
                "existing_workspace_ref": None,
                "home_snapshot_ref": _home_ref(snapshot),
            },
        )
        resp.raise_for_status()
        refs = resp.json()
    workspace.backend_workspace_ref = refs["workspace_ref"]
    workspace.save(update_fields=["backend_workspace_ref"])
    binding = AgentWorkspaceBinding.objects.create(
        id=binding_id,
        tenant_id=app.tenant_id,
        app_id=app.id,
        workspace_id=workspace.id,
        agent_id=agent.id,
        agent_config_version_id=snapshot.id,
        agent_config_version_kind="snapshot",
        backend_binding_ref=refs["binding_ref"],
    )
    conversation.agent_workspace_binding_id = binding.id
    conversation.save(update_fields=["agent_workspace_binding_id"])
    return binding


def _tool_spec(tenant_id, tool: dict) -> dict:
    """A Dify tool of the soul as the run's `core_tools` layer lists it (parameters as the provider declares them)."""
    from apps.tools import builtin

    provider = builtin.PROVIDERS.get(tool.get("provider_id") or tool.get("provider") or "")
    declared = next((t for t in provider.tools if t.name == tool.get("tool_name")), None) if provider else None
    params = declared.parameters if declared else []
    llm_params = [p for p in params if p.get("form") == "llm"]
    schema = {
        "type": "object",
        "properties": {
            p["name"]: {
                "type": "number" if p["type"] == "number" else "string",
                **({"description": p["llm_description"]} if p.get("llm_description") else {}),
            }
            for p in llm_params
        },
        "required": [p["name"] for p in llm_params if p.get("required")],
    }
    runtime = {p["name"]: p.get("default") for p in params if p.get("form") == "form"}
    runtime.update(tool.get("runtime_parameters") or {})
    return {
        "name": tool.get("tool_name") or tool.get("name"),
        "tool_name": tool.get("tool_name"),
        "description": tool.get("description") or "",
        "provider_type": tool.get("provider_type") or "builtin",
        "provider_id": tool.get("provider_id") or tool.get("provider"),
        "credential_id": None,
        "runtime_parameters": runtime,
        "parameters_json_schema": schema,
        "parameters": [
            {
                "name": p["name"],
                "type": p["type"],
                "form": p["form"],
                "required": p.get("required"),
                "default": p.get("default"),
                "llm_description": p.get("llm_description"),
                "input_schema": None,
                "options": [{"value": o["value"]} for o in p.get("options") or []],
            }
            for p in params
        ],
    }


def _home_ref(snapshot: AgentConfigSnapshot) -> str | None:
    """The home directory a new binding of this version starts from (kept when a build chat was applied)."""
    from .models import AgentHomeSnapshot

    if snapshot.home_snapshot_id is None:
        return None
    home = AgentHomeSnapshot.objects.filter(id=snapshot.home_snapshot_id, status="active").first()
    return home.snapshot_ref if home else None


def enabled_tools(soul: dict) -> list[dict]:
    return [t for t in (soul.get("tools") or {}).get("dify_tools") or [] if t.get("enabled", True)]


def skill_packages(agent: Agent, soul: dict) -> list[dict]:
    """Configuration skills of the soul, then the workspace skills bound to the agent (their published package)."""
    from apps.skills.models import Skill, SkillVersion

    out = [{k: s.get(k) for k in ("name", "description", "file_id", "size", "hash", "mime_type")} for s in soul.get("config_skills") or []]
    for binding in AgentSkillBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id).order_by("priority"):
        skill = Skill.objects.filter(id=binding.skill_id).first()
        version = (
            SkillVersion.objects.filter(id=skill.latest_published_version_id).first()
            if skill and skill.latest_published_version_id
            else None
        )
        if skill is not None and version is not None:
            out.append(
                {
                    "name": skill.name,
                    "description": skill.description,
                    "file_id": str(version.archive_tool_file_id),
                    "size": version.archive_size,
                    "hash": version.hash_code,
                    "mime_type": "application/zip",
                }
            )
    return out


# The soul prompt of a build chat run (HCC's own wording): the agent's prompt is the task its normal runs will do.
BUILD_MODE = """This is a build session for the agent described below. Prepare its workspace and configuration (files, notes,
tools and context) so that its normal runs can carry out its task well.

How to work:
- The task below is context: set things up for it instead of performing it now.
- Make real changes when they help: inspect, install, write files and check the result.
- Manage the agent's configuration with the `dify-agent` command, run through shell_run.

The agent's task in normal runs:
```text
{prompt}
```"""


def composition(
    app: App,
    agent: Agent,
    soul: dict,
    binding: AgentWorkspaceBinding,
    *,
    version_id,
    version_kind: str,
    user_id,
    user_from: str,
    invoke_from: str,
    conversation_id,
    text: str,
    files: list[dict],
) -> dict:
    """The run's layers for an app chat (`snapshot`, the published configuration) or a build chat step (`build_draft`);
    tools and knowledge layers only when the configuration has some."""
    model = soul.get("model") or {}
    prefix = (soul.get("prompt") or {}).get("system_prompt") or ""
    if version_kind == "build_draft":
        prefix = BUILD_MODE.format(prompt=prefix)
    context = {
        "tenant_id": str(app.tenant_id),
        "user_id": str(user_id),
        "user_from": user_from,
        "app_id": str(app.id),
        "workflow_id": None,
        "workflow_run_id": None,
        "node_id": None,
        "node_execution_id": None,
        "conversation_id": str(conversation_id),
        "agent_id": str(agent.id),
        "agent_config_version_id": str(version_id),
        "agent_config_version_kind": version_kind,
        "agent_mode": "agent_app",
        "invoke_from": invoke_from,
        "trace_id": None,
    }
    layers = [
        {
            "name": "agent_soul_prompt",
            "config": {"prefix": prefix, "user": [], "suffix": []},
        },
        {"name": "agent_app_user_prompt", "config": {"text": text, "files": files}},
        {"name": "execution_context", "config": context},
        {"name": "runtime", "config": {"backend_binding_ref": binding.backend_binding_ref}},
        {
            "name": "shell",
            "config": {
                "runtime": "runtime",
                "execution_context": "execution_context",
                "cli_tools": [],
                "env": [],
                "secret_refs": [],
                "redact_patterns": [],
            },
        },
        {
            "name": "config",
            "config": {
                "shell": "shell",
                "agent_id": str(agent.id),
                "config_version": {"id": str(version_id), "kind": version_kind, "writable": version_kind != "snapshot"},
                "skills": [{k: s.get(k) for k in ("name", "description", "size", "mime_type")} for s in skill_packages(agent, soul)],
                "files": [{k: f.get(k) for k in ("name", "size", "mime_type")} for f in soul.get("config_files") or []],
                "env_keys": [],
                "note": soul.get("config_note") or "",
                "mentioned_skill_names": [],
                "mentioned_file_names": [],
            },
        },
        {"name": "history", "config": {}},
        {
            "name": "llm",
            "config": {
                "execution_context": "execution_context",
                "plugin_id": model.get("plugin_id"),
                "model_provider": model.get("model_provider"),
                "model": model.get("model"),
                "model_settings": None,
                "context_window_tokens": CONTEXT_WINDOW,
                "supported_modalities": [],
            },
        },
        {"name": "read_media", "config": {"execution_context": "execution_context", "llm": "llm", "shell": "shell"}},
    ]
    tools = [_tool_spec(app.tenant_id, t) for t in enabled_tools(soul)]
    if tools:
        layers.append({"name": "core_tools", "config": {"execution_context": "execution_context", "tools": tools}})
    sets = (soul.get("knowledge") or {}).get("sets") or []
    if sets:
        layers.append(
            {
                "name": "knowledge",
                "config": {
                    "execution_context": "execution_context",
                    "max_observation_chars": 12000,
                    "max_result_content_chars": 2000,
                    "sets": [_knowledge_set(s) for s in sets],
                },
            }
        )
    return {"schema_version": 2, "layers": layers}


def _knowledge_set(entry: dict) -> dict:
    retrieval = entry.get("retrieval") or {}
    query = entry.get("query") or {}
    return {
        "id": entry.get("id"),
        "name": entry.get("name"),
        "description": entry.get("description"),
        "datasets": [{"id": d.get("id"), "name": d.get("name"), "description": d.get("description")} for d in entry.get("datasets") or []],
        "query": {"mode": query.get("mode"), "value": query.get("value")},
        "retrieval": {
            "mode": retrieval.get("mode") or "multiple",
            "model": None,
            "reranking_enable": bool(retrieval.get("reranking_enable")),
            "reranking_mode": retrieval.get("reranking_mode"),
            "reranking_model": retrieval.get("reranking_model"),
            "score_threshold": float(retrieval.get("score_threshold") or 0.0),
            "top_k": retrieval.get("top_k") or 4,
            "weights": retrieval.get("weights"),
        },
        "metadata_filtering": {"mode": "disabled", "conditions": None, "metadata_model_config": None},
    }


def user_files(app: App, files: list) -> list[dict]:
    from apps.files.models import UploadFile
    from apps.workflows.runtime.files import reference

    out = []
    for item in files or []:
        upload = (
            UploadFile.objects.filter(id=item.get("upload_file_id"), tenant_id=app.tenant_id).first()
            if item.get("upload_file_id")
            else None
        )
        out.append(
            {
                "type": item.get("type") or "document",
                "transfer_method": item.get("transfer_method") or "local_file",
                "filename": upload.name if upload else None,
                "reference": reference(upload.id) if upload else None,
                "url": item.get("url"),
                "delivery": "download",
            }
        )
    return out


class Turn:
    """One message of the conversation and the run answering it: an end user's, on the published configuration (the
    Service API). A build chat message (`build_chat.BuildTurn`) is an account's, on its build draft."""

    version_kind = "snapshot"  # the configuration the run uses, as the agent backend names it
    user_from = "end-user"
    invoke_from = "service-api"
    creator_role = "end_user"

    def __init__(self, app: App, agent: Agent, user, payload):
        self.app, self.agent, self.user, self.payload = app, agent, user, payload
        self.task_id = str(uuid.uuid4())
        self.version_id, self.soul = self._configuration()
        self.conversation = self._conversation()
        now = utcnow().replace(microsecond=0)
        self.message = Message.objects.create(
            app_id=app.id,
            conversation_id=self.conversation.id,
            inputs=payload.inputs or {},
            query=payload.query,
            message=[{"role": "user", "text": payload.query, "files": []}],
            message_tokens=0,
            message_unit_price=Decimal(0),
            answer="",
            answer_tokens=0,
            answer_unit_price=Decimal(0),
            provider_response_latency=0,
            total_price=Decimal(0),
            currency="USD",
            parent_message_id=gen.UUID_NIL,
            app_mode="agent",
            agent_based=True,
            created_at=now,
            updated_at=now,
            status="normal",
            **self._message_source(),
        )
        self.thoughts: list[dict] = []
        self.answer = ""
        self.files = self._message_files(payload.files or [])

    def _configuration(self) -> tuple:
        """The configuration the run uses: its id and its soul."""
        self.snapshot = published_snapshot(self.agent)
        return self.snapshot.id, souls.load(self.snapshot.config_snapshot)

    def _conversation(self) -> Conversation:
        app, user, payload = self.app, self.user, self.payload
        conversation = None
        if payload.conversation_id:
            conversation = Conversation.objects.filter(
                id=payload.conversation_id, app_id=app.id, from_end_user_id=user.id, is_deleted=False
            ).first()
            if conversation is None:
                raise ApiError(404, "not_found", "Conversation Not Exists.")
        if conversation is not None:
            return conversation
        now = utcnow().replace(microsecond=0)
        return Conversation.objects.create(
            app_id=app.id,
            app_model_config_id=app.app_model_config_id,
            mode="agent",
            name=payload.query[:50],
            inputs=payload.inputs or {},
            introduction="",
            system_instruction="",
            system_instruction_tokens=0,
            status="normal",
            from_source="api",
            from_end_user_id=user.id,
            invoke_from="service-api",
            dialogue_count=0,
            created_at=now,
            updated_at=now,
        )

    def _message_source(self) -> dict:
        return {"from_source": "api", "from_end_user_id": self.user.id, "invoke_from": "service-api"}

    def _bind(self) -> AgentWorkspaceBinding:
        """The binding of the backend workspace the run happens in."""
        return _binding(self.app, self.agent, self.conversation, self.snapshot)

    def _message_files(self, files: list) -> list[dict]:
        """The user's files kept with the message (`message_files`) as message_end lists them."""
        from apps.applications.models import MessageFile
        from apps.files.models import UploadFile
        from core import filesign

        out = []
        for item in files:
            upload = (
                UploadFile.objects.filter(id=item.get("upload_file_id"), tenant_id=self.app.tenant_id).first()
                if item.get("upload_file_id")
                else None
            )
            if upload is None:
                continue
            row = MessageFile.objects.create(
                message_id=self.message.id,
                type=item.get("type") or "document",
                transfer_method=item.get("transfer_method") or "local_file",
                upload_file_id=upload.id,
                created_by_role=self.creator_role,
                created_by=self.user.id,
                belongs_to="user",
            )
            out.append(
                {
                    "related_id": str(row.id),
                    "upload_file_id": str(upload.id),
                    "type": row.type,
                    "transfer_method": row.transfer_method,
                    "filename": upload.name,
                    "extension": f".{upload.extension}",
                    "mime_type": upload.mime_type,
                    "size": upload.size,
                    "remote_url": "",
                    "url": filesign.signed_url(upload.id, "file-preview", base=""),
                }
            )
        return out

    def base(self) -> dict:
        return {
            "conversation_id": str(self.conversation.id),
            "message_id": str(self.message.id),
            "created_at": epoch(self.message.created_at),
            "task_id": self.task_id,
        }

    def thought_event(self, thought: dict) -> dict:
        return {
            "event": "agent_thought",
            **self.base(),
            "id": thought["id"],
            "position": thought["position"],
            "thought": "",
            "tool": thought["tool"],
            "tool_input": thought["tool_input"],
            "tool_labels": thought["tool_labels"],
            "observation": thought["observation"],
            "message_files": [],
        }

    def message_event(self, kind: str, text: str) -> dict:
        event = {"event": kind, **self.base(), "id": str(self.message.id), "answer": text}
        if kind == "message":
            event["from_variable_selector"] = []
        return event

    def _new_thought(self, tool: str = "", tool_input: str = "") -> dict:
        thought = {
            "id": str(uuid.uuid4()),
            "position": len(self.thoughts) + 1,
            "tool": tool,
            "tool_input": tool_input,
            "observation": "",
            "tool_labels": {tool: {"en_US": tool, "zh_Hans": tool}} if tool else {},
            "text": "",
        }
        self.thoughts.append(thought)
        return thought

    def events(self):
        binding = self._bind()
        if settings.AGENT_BACKEND_USE_FAKE:
            yield from self._fake_events()
            return
        files = user_files(self.app, self.payload.files or [])
        session = json.loads(binding.session_snapshot) if binding.session_snapshot else None
        body = {
            "composition": composition(
                self.app,
                self.agent,
                self.soul,
                binding,
                version_id=self.version_id,
                version_kind=self.version_kind,
                user_id=self.user.id,
                user_from=self.user_from,
                invoke_from=self.invoke_from,
                conversation_id=self.conversation.id,
                text=self.payload.query,
                files=files,
            ),
            "idempotency_key": str(self.message.id),
            "session_snapshot": session,
            "metadata": {
                "tenant_id": str(self.app.tenant_id),
                "app_id": str(self.app.id),
                "agent_id": str(self.agent.id),
                "agent_config_snapshot_id": str(self.version_id),
                "conversation_id": str(self.conversation.id),
            },
        }
        counts = self._tool_counts()
        if counts["cli_tool_count"] or counts["dify_tool_count"]:
            body["metadata"]["agent_tools"] = counts
        started = time.perf_counter()
        with backend() as client:
            resp = client.post("/runs", json=body)
            resp.raise_for_status()
            run_id = resp.json()["run_id"]
            kv.set_json(TASK_KEY.format(self.task_id), run_id, 3600)
            tool_thoughts: dict[str, dict] = {}
            text_thought = None
            usage: dict = {}
            outcome = None
            pending, flushed = "", time.monotonic()
            debounce = settings.AGENT_APP_TEXT_DELTA_DEBOUNCE_SECONDS

            def flush():
                nonlocal pending, flushed
                if pending:
                    yield self.thought_event(text_thought)
                    yield self.message_event("agent_message", pending)
                pending, flushed = "", time.monotonic()

            for event in run_events(client, run_id):
                if event is None:  # a keep-alive of the stream
                    if gen.stopped(self.task_id) and outcome is None:
                        client.post(f"/runs/{run_id}/cancel", json={"reason": None, "message": None})
                        outcome = "stopping"
                    continue
                if gen.stopped(self.task_id) and outcome is None:
                    client.post(f"/runs/{run_id}/cancel", json={"reason": None, "message": None})
                    outcome = "stopping"
                kind, data = event.get("type"), event.get("data") or {}
                if kind == "pydantic_ai_event" and event.get("agent_message_delta"):
                    if text_thought is None:
                        text_thought = self._new_thought()
                    delta = event["agent_message_delta"]
                    text_thought["text"] += delta
                    self.answer += delta
                    pending += delta
                    # text deltas are sent together at most every AGENT_APP_TEXT_DELTA_DEBOUNCE_SECONDS, as Dify
                    if time.monotonic() - flushed >= debounce:
                        yield from flush()
                    continue
                yield from flush()
                if kind == "pydantic_ai_event":
                    part = data.get("part") or {}
                    step = data.get("event_kind")
                    if step == "part_start" and part.get("part_kind") == "tool-call":
                        thought = self._new_thought(
                            part.get("tool_name") or "",
                            part.get("args")
                            if isinstance(part.get("args"), str)
                            else json.dumps(part.get("args") or {}, ensure_ascii=False),
                        )
                        tool_thoughts[part.get("tool_call_id")] = thought
                        text_thought = None
                        yield self.thought_event(thought)
                    elif step == "function_tool_call" and part.get("tool_call_id") in tool_thoughts:
                        yield self.thought_event(tool_thoughts[part["tool_call_id"]])
                    elif step == "function_tool_result" and part.get("tool_call_id") in tool_thoughts:
                        thought = tool_thoughts[part["tool_call_id"]]
                        content = part.get("content")
                        thought["observation"] = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                        yield self.thought_event(thought)
                elif kind in ("run_succeeded", "run_failed", "run_cancelled"):
                    usage = data.get("usage") or {}
                    if data.get("session_snapshot") is not None:
                        binding.session_snapshot = json.dumps(data["session_snapshot"], ensure_ascii=False)
                        binding.save(update_fields=["session_snapshot"])
                    outcome = kind
                    if kind == "run_succeeded":
                        self.answer = data.get("output") or self.answer
                        yield self.message_event("message", self.answer)
                    elif kind == "run_failed":
                        self.message.error = data.get("error")
                    break
        self._save(usage, time.perf_counter() - started, outcome)
        yield {
            "event": "message_end",
            **self.base(),
            "id": str(self.message.id),
            "files": self.files,
            "metadata": {"reasoning": {}, "retriever_resources": [], "usage": usage},
        }

    def _fake_events(self):
        """AGENT_BACKEND_USE_FAKE: the run is answered here instead of by the agent backend (the binding is still made),
        as Dify's scenario `success` does: one answer, no thoughts, no tokens."""
        started = time.perf_counter()
        self.answer = FAKE_ANSWERS.get(settings.AGENT_BACKEND_FAKE_SCENARIO, FAKE_ANSWERS["success"])
        yield self.message_event("message", self.answer)
        latency = time.perf_counter() - started
        usage = {
            "prompt_tokens": 0,
            "prompt_unit_price": "0.0",
            "prompt_price_unit": "0.0",
            "prompt_price": "0.0",
            "completion_tokens": 0,
            "completion_unit_price": "0.0",
            "completion_price_unit": "0.0",
            "completion_price": "0.0",
            "total_tokens": 0,
            "total_price": "0.0",
            "currency": "USD",
            "latency": latency,
        }
        self._save(usage, latency, "run_succeeded")
        yield {
            "event": "message_end",
            **self.base(),
            "id": str(self.message.id),
            "files": self.files,
            "metadata": {"reasoning": {}, "retriever_resources": [], "usage": usage},
        }

    def _tool_counts(self) -> dict:
        tools = enabled_tools(self.soul)
        return {
            "cli_tool_count": len((self.soul.get("tools") or {}).get("cli_tools") or []),
            "dify_tool_count": len(tools),
            "dify_tool_names": [t.get("tool_name") for t in tools],
        }

    def _save(self, usage: dict, latency: float, outcome: str | None):
        message = self.message
        message.answer = self.answer
        message.message_tokens = int(usage.get("prompt_tokens") or 0)
        message.answer_tokens = int(usage.get("completion_tokens") or 0)
        message.provider_response_latency = latency
        message.total_price = Decimal(str(usage.get("total_price") or 0))
        message.status = "error" if outcome == "run_failed" else "normal"
        message.message_metadata = json.dumps(
            {"annotation_reply": None, "retriever_resources": [], "usage": usage, "reasoning": {}}, ensure_ascii=False
        )
        message.updated_at = utcnow().replace(microsecond=0)
        message.save()
        for thought in (t for t in self.thoughts if t["tool"]):  # the answer text is the message's, not a kept thought (flow zd)
            MessageAgentThought.objects.create(
                message_id=message.id,
                position=thought["position"],
                thought="",
                tool=thought["tool"],
                tool_input=thought["tool_input"],
                observation=thought["observation"],
                answer=thought["text"],
                tool_labels_str=json.dumps(thought["tool_labels"]),
                message_files="[]",
                created_by_role=self.creator_role,
                created_by=self.user.id,
                currency="USD",
            )
        Conversation.objects.filter(id=self.conversation.id).update(
            dialogue_count=self.conversation.dialogue_count + 1, updated_at=utcnow().replace(microsecond=0)
        )


def stream(turn: Turn) -> StreamingHttpResponse:
    """The turn's events as a server-sent event stream."""

    def body():
        yield "event: ping\n\n"
        for event in turn.events():
            yield sse_text(event)

    resp = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def service_chat(app: App, user, payload) -> StreamingHttpResponse:
    if payload.response_mode != "streaming":
        raise ApiError(400, "bad_request", "Agent App only supports streaming response mode.")
    agent = Agent.objects.filter(backing_app_id=app.id, status="active").first()
    if agent is None:
        raise ApiError(404, "app_not_found", "App not found")
    return stream(Turn(app, agent, user, payload))
