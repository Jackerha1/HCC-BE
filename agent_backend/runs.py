"""Agent runs [Hợp đồng: run API and events observed between Dify 1.20.0 and its agent backend, flows zc, zd, ze].

A run reads its `composition` layers (soul prompt, user prompt, execution context, runtime binding, shell, config,
history, llm, core tools, knowledge), checks the binding's directories, then runs a pydantic-ai agent. Its events go to a
Redis stream: `run_started`, `pydantic_ai_event` (the agent's stream events, with `agent_message_delta` for answer
text), and one of `run_succeeded` {output, session_snapshot, usage}, `run_cancelled` {reason, message,
session_snapshot, usage}, `run_failed` {error, error_type}. The session snapshot carries the message history to the
next run of the binding. The prompts are HCC's own wording.
"""

import asyncio
import json
import logging
import time
import uuid
from datetime import UTC, datetime

import redis.asyncio as redis
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_core import to_jsonable_python

from . import config, sandbox_client, tools
from .model import InnerModel

TERMINAL = ("run_succeeded", "run_failed", "run_cancelled")
logger = logging.getLogger("agent_backend.runs")
SHELL_PROMPT = (
    "You work in an isolated Linux shell workspace (your current directory). Use shell_run to run commands or scripts; when it "
    "answers done=false, call shell_wait with the job_id it gave (never make one up). Use shell_input only for a job waiting for "
    "input, and shell_interrupt to stop one. Files you create stay in the workspace for the rest of the conversation.\n\n"
    "`dify-agent` is a command of the workspace: run it with shell_run, never call it as a tool. To give the user a file, run "
    "`dify-agent file upload <path>` and share the public_download_url it prints. Files the user attached are listed with their "
    "transfer_method and reference: fetch one with `dify-agent file download <transfer_method> <reference> --to .`."
)

_redis: redis.Redis | None = None
tasks: dict[str, asyncio.Task] = {}


def store() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.from_url(config.REDIS_URL)
    return _redis


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def state_key(run_id: str) -> str:
    return f"agent_backend:run:{run_id}"


def events_key(run_id: str) -> str:
    return f"agent_backend:run:{run_id}:events"


async def publish(run_id: str, kind: str, data: dict, delta=None, *, with_delta: bool = False):
    event = {"type": kind, "run_id": run_id, "created_at": now_iso(), "data": data}
    if with_delta:
        event["agent_message_delta"] = delta
    await store().xadd(events_key(run_id), {"event": json.dumps(event, ensure_ascii=False, default=str)})
    await store().expire(events_key(run_id), config.EVENTS_TTL_SECONDS)


async def set_state(run_id: str, **values):
    raw = await store().get(state_key(run_id))
    current = json.loads(raw) if raw else {"run_id": run_id, "created_at": now_iso(), "error": None, "error_type": None}
    current.update(values, updated_at=now_iso())
    await store().set(state_key(run_id), json.dumps(current), ex=config.EVENTS_TTL_SECONDS)
    return current


async def get_state(run_id: str) -> dict | None:
    raw = await store().get(state_key(run_id))
    return json.loads(raw) if raw else None


class Run:
    def __init__(self, run_id: str, body: dict):
        self.id = run_id
        layers = {layer["name"]: layer.get("config") or {} for layer in (body.get("composition") or {}).get("layers") or []}
        self.layers = layers
        self.context = layers.get("execution_context") or {}
        binding_ref = (layers.get("runtime") or {}).get("backend_binding_ref") or ":"
        self.binding_id, _, self.workspace_id = binding_ref.partition(":")
        self.llm = layers.get("llm") or {}
        self.core_tools = (layers.get("core_tools") or {}).get("tools") or []
        self.knowledge = layers.get("knowledge") or {}
        self.knowledge_sets = self.knowledge.get("sets") or []
        cfg = layers.get("config") or {}
        self.config_skills = cfg.get("skills") or []
        self.config_files = cfg.get("files") or []
        self.config_note = cfg.get("note") or ""
        self.soul = layers.get("agent_soul_prompt") or {}
        self.user = layers.get("agent_app_user_prompt") or layers.get("workflow_node_prompt") or {}
        snapshot = body.get("session_snapshot") or {}
        history = ((snapshot.get("layers") or {}).get("history") or {}).get("messages") or []
        self.history = ModelMessagesTypeAdapter.validate_python(history) if history else []
        self.messages: list = list(self.history)

    def stub_claims(self) -> dict:
        return {
            "run_id": self.id,
            "binding_id": self.binding_id,
            "workspace_id": self.workspace_id,
            **{
                k: self.context.get(k)
                for k in (
                    "tenant_id",
                    "user_id",
                    "user_from",
                    "invoke_from",
                    "app_id",
                    "conversation_id",
                    "agent_id",
                    "agent_config_version_id",
                    "agent_config_version_kind",
                )
            },
        }

    def tool_caller(self) -> dict:
        keys = (
            "tenant_id",
            "user_id",
            "user_from",
            "app_id",
            "invoke_from",
            "conversation_id",
            "workflow_id",
            "workflow_run_id",
            "node_id",
            "node_execution_id",
            "agent_id",
            "agent_config_version_id",
        )
        return {k: self.context.get(k) for k in keys}

    def knowledge_caller(self) -> dict:
        return {k: self.context.get(k) for k in ("tenant_id", "user_id", "app_id", "user_from", "invoke_from")}

    def system_prompts(self) -> list[str]:
        parts = [SHELL_PROMPT]
        if self.config_files or self.config_skills or self.config_note:
            lines = ["The agent has configuration material:"]
            if self.config_files:
                lines.append(
                    "- files (pull them with `dify-agent config files pull <name>...`): "
                    + ", ".join(f["name"] if isinstance(f, dict) else str(f) for f in self.config_files)
                )
            if self.config_skills:
                lines.append(
                    "- skills (read one with read_config_skill_md before using it): "
                    + ", ".join(
                        f"{s.get('name')}: {s.get('description') or ''}" if isinstance(s, dict) else str(s) for s in self.config_skills
                    )
                )
            if self.config_note:
                lines.append(f"- note: {self.config_note}")
            parts.append("\n".join(lines))
        if self.soul.get("prefix"):
            parts.append(self.soul["prefix"])
        return parts

    def user_prompt(self) -> str:
        text = self.user.get("text") or self.user.get("prompt") or ""
        files = self.user.get("files") or []
        if files:
            lines = [
                f"- {f.get('filename')}: `dify-agent file download {f.get('transfer_method')} {f.get('reference')} --to .`" for f in files
            ]
            text = f"{text}\n\nThe user attached {len(files)} file(s); download one into the workspace with:\n" + "\n".join(lines)
        return text

    def snapshot(self) -> dict:
        history = ModelMessagesTypeAdapter.dump_python(self.messages, mode="json")
        return {
            "layers": {
                "agent_app_user_prompt": {},
                "agent_soul_prompt": {},
                "config": {"initialized": True, "pulled_file_outputs": {}, "pulled_skill_outputs": {}},
                "core_tools": {},
                "execution_context": {},
                "history": {"messages": history},
                "knowledge": {"eager_config_fingerprint": None, "eager_results": []},
                "llm": {},
                "read_media": {},
                "runtime": {},
                "shell": {"initialized": True, "job_ids": [], "job_offsets": {}},
            },
            "schema_version": 2,
        }


def _delta(event) -> str | None:
    kind = getattr(event, "event_kind", None)
    if kind == "part_start" and getattr(event.part, "part_kind", None) == "text":
        return event.part.content
    if kind == "part_delta" and getattr(event.delta, "part_delta_kind", None) == "text":
        return event.delta.content_delta
    return None


def _usage(model) -> dict:
    return model.log.as_usage() if model is not None else {}


class MissingModule(Exception):
    """A composition without a layer every run needs: the run fails at once, with no error type."""


async def execute(run: Run):
    model = None
    try:
        if "llm" not in run.layers:
            await publish(run.id, "run_started", {})
            raise MissingModule("Missing required 'llm' module")
        model = InnerModel(
            plugin_id=run.llm.get("plugin_id") or "",
            model_provider=run.llm.get("model_provider") or "",
            model=run.llm.get("model") or "",
            caller={**run.context, "agent_run_id": run.id},
            system_messages=run.system_prompts(),
        )
        # a model that answers nothing is asked again a few times before the run fails
        agent = Agent(model, tools=tools.build(run), retries=3)
        await publish(run.id, "run_started", {})
        await set_state(run.id, status="running")
        await sandbox_client.check(run.binding_id, run.workspace_id)
        output = ""
        async with agent.run_stream_events(run.user_prompt(), message_history=run.history or None) as stream:
            async for event in stream:
                if getattr(event, "event_kind", None) == "agent_run_result":
                    output = str(event.result.output)
                    run.messages = event.result.all_messages()
                    continue
                await publish(run.id, "pydantic_ai_event", to_jsonable_python(event), _delta(event), with_delta=True)
        await publish(run.id, "run_succeeded", {"output": output, "session_snapshot": run.snapshot(), "usage": _usage(model)})
        await set_state(run.id, status="succeeded")
    except asyncio.CancelledError:
        await publish(
            run.id, "run_cancelled", {"reason": None, "message": None, "session_snapshot": run.snapshot(), "usage": _usage(model)}
        )
        await set_state(run.id, status="cancelled")
    except MissingModule as exc:
        await publish(
            run.id, "run_failed", {"error": str(exc), "error_type": None, "reason": None, "session_snapshot": None, "usage": None}
        )
        await set_state(run.id, status="failed", error=str(exc), error_type=None)
    except Exception as exc:  # noqa: BLE001 - a failed run is reported as an event
        logger.exception("run %s failed", run.id)
        await publish(
            run.id,
            "run_failed",
            {"error": str(exc), "error_type": type(exc).__name__, "session_snapshot": run.snapshot(), "usage": _usage(model)},
        )
        await set_state(run.id, status="failed", error=str(exc), error_type=type(exc).__name__)
    finally:
        tasks.pop(run.id, None)


async def start(body: dict) -> dict:
    run_id = str(uuid.uuid4())
    await set_state(run_id, status="running")
    tasks[run_id] = asyncio.create_task(execute(Run(run_id, body)))
    return {"run_id": run_id, "status": "running"}


class RunFinished(Exception):
    pass


async def cancel(run_id: str) -> dict | None:
    """Cancel a running run; None for an unknown run, RunFinished for one that has ended."""
    state = await get_state(run_id)
    if state is None:
        return None
    if state.get("status") not in (None, "running"):
        raise RunFinished(f"run already finished with status '{state['status']}'")
    task = tasks.get(run_id)
    if task is not None:
        task.cancel()
        deadline = time.monotonic() + 10
        while run_id in tasks and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
    return {"run_id": run_id, "status": "cancelled"}


async def events(run_id: str, after: str | None = None):
    """The run's events as server-sent events, from the first one (or after the `after` stream id) to the end of the run."""
    last = after or "0"
    while True:
        found = await store().xread({events_key(run_id): last}, block=1000, count=100)
        if not found:
            state = await get_state(run_id)
            if state is None or state.get("status") != "running" or run_id not in tasks:  # ended, or its task is gone
                return
            yield ": keep-alive\n\n"  # lets the reader act on a stop request while the run is quiet
            continue
        for _key, items in found:
            for stream_id, fields in items:
                last = stream_id.decode() if isinstance(stream_id, bytes) else stream_id
                event = json.loads(fields[b"event"] if b"event" in fields else fields["event"])
                event["id"] = last
                yield f"id: {last}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if event["type"] in TERMINAL:
                    return


async def event_page(run_id: str, after: str = "0-0", limit: int = 100) -> dict:
    """The run's events after a cursor (Redis stream id), at most `limit` of them."""
    found = await store().xrange(events_key(run_id), min=f"({after}" if after and after != "0-0" else "-", count=limit)
    events, last = [], None
    for stream_id, fields in found:
        last = stream_id.decode() if isinstance(stream_id, bytes) else stream_id
        events.append({**json.loads(fields[b"event"] if b"event" in fields else fields["event"]), "id": last})
    return {"run_id": run_id, "events": events, "next_cursor": last}
