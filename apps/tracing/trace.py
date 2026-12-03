"""What a trace carries, independent of the provider [Hợp đồng: the fields Dify 1.20.0 sends, measured on its exports to
the parity fakes, flow zs].

A trace is a tree of spans. A chat message is a `message` span (kind chain) with one `llm` span below it; both carry
the message's metadata (in this order: trace_event_id, message_id, ls_provider, ls_model_name, status,
from_account_id, agent_based, from_source, conversation_id, tenant_id, app_id, user_id, app_name, workspace_name,
trace_entity_type). Inputs are the prompt messages ({role, text, files}); the output is the answer.
"""

import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass
class Span:
    name: str
    kind: str  # chain, llm, workflow, ...
    start: datetime
    end: datetime
    inputs: Any = None
    outputs: Any = None
    metadata: dict = field(default_factory=dict)
    parent: "Span | None" = None
    model: str | None = None
    provider: str | None = None
    usage: dict | None = None  # {"input", "output", "total"}
    cost: float | None = None
    error: str | None = None
    span_id: str = field(default_factory=lambda: secrets.token_hex(8))
    uid: str = field(default_factory=lambda: str(uuid.uuid4()))
    ids: dict = field(default_factory=dict)  # the source's ids a provider shows (message_id, or run and node execution ids)
    ttft_ns: int | None = None  # an llm node's time to first token


@dataclass
class Trace:
    entity: str  # message | workflow
    name: str
    source_id: str  # the message's (or run's) id
    user_id: str
    session_id: str | None
    metadata: dict
    spans: list[Span]
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def root(self) -> Span:
        return self.spans[0]

    @property
    def start(self) -> datetime:
        return self.root.start

    @property
    def end(self) -> datetime:
        return self.root.end


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def message_trace(app, message) -> Trace:
    user_id = str(message.from_account_id or message.from_end_user_id or "")
    event_id = uuid.uuid4().hex
    metadata = {
        "trace_event_id": event_id,
        "message_id": str(message.id),
        "ls_provider": message.model_provider,
        "ls_model_name": message.model_id,
        "status": message.status,
        "from_account_id": str(message.from_account_id or ""),
        "agent_based": bool(message.agent_based),
        "from_source": message.from_source,
        "conversation_id": str(message.conversation_id),
        "tenant_id": str(app.tenant_id),
        "app_id": str(app.id),
        "user_id": user_id,
        "app_name": "",
        "workspace_name": "",
        "trace_entity_type": "message",
    }
    if message.from_account_id is None:
        metadata["from_account_id"] = None
    start = _aware(message.created_at)
    end = start + timedelta(seconds=float(message.provider_response_latency or 0))
    inputs = message.message if isinstance(message.message, list) else []
    usage = {"input": int(message.message_tokens or 0), "output": int(message.answer_tokens or 0)}
    usage["total"] = usage["input"] + usage["output"]
    ids = {"message_id": str(message.id)}
    root = Span("message", "chain", start, end, inputs, message.answer, metadata, error=message.error, ids=ids)
    llm = Span(
        "llm",
        "llm",
        start,
        end,
        inputs,
        message.answer,
        metadata,
        parent=root,
        model=message.model_id,
        provider=message.model_provider,
        usage=usage,
        cost=float(message.total_price or 0),
        error=message.error,
        ids=ids,
    )
    trace = Trace("message", "message", str(message.id), user_id, str(message.conversation_id), metadata, [root, llm], event_id)
    return trace


def _json(text, default):
    import json

    try:
        return json.loads(text) if isinstance(text, str) and text else default
    except ValueError:
        return default


def workflow_trace(app, run) -> Trace:
    """A workflow run: a `workflow` span (its inputs with the system values, its outputs) and one span per node run,
    named <node type>_<title>, in the order the nodes ran."""
    from apps.workflows.models import WorkflowNodeExecution

    event_id = uuid.uuid4().hex
    user_id = str(run.created_by or "")
    start = _aware(run.created_at)
    end = _aware(run.finished_at) if run.finished_at else start + timedelta(seconds=float(run.elapsed_time or 0))
    metadata = {
        "trace_event_id": event_id,
        "workflow_id": str(run.workflow_id),
        "workflow_run_id": str(run.id),
        "tenant_id": str(app.tenant_id),
        "elapsed_time": float(run.elapsed_time or 0),
        "status": run.status,
        "version": run.version,
        "total_tokens": int(run.total_tokens or 0),
        "file_list": [],
        "triggered_from": run.triggered_from,
        "user_id": user_id,
        "app_id": str(app.id),
        "app_name": "",
        "workspace_name": "",
    }
    root = Span(
        "workflow",
        "chain",
        start,
        end,
        _json(run.inputs, {}),
        _json(run.outputs, {}),
        metadata,
        error=run.error,
        ids={"workflow_run_id": str(run.id)},
    )
    spans = [root]
    for node in WorkflowNodeExecution.objects.filter(workflow_run_id=run.id).order_by("index", "created_at"):
        if node.node_type in ("iteration-start", "loop-start"):
            continue
        outputs = _json(node.outputs, {})
        process = _json(node.process_data, {})
        node_meta = {"node_id": node.node_id, "node_execution_id": str(node.id), "node_type": node.node_type, "status": node.status}
        kind = "llm" if node.node_type == "llm" else "chain"
        n_start = _aware(node.created_at)
        n_end = _aware(node.finished_at) if node.finished_at else n_start + timedelta(seconds=float(node.elapsed_time or 0))
        span = Span(
            f"{node.node_type}_{node.title}",
            kind,
            n_start,
            n_end,
            _json(node.inputs, {}),
            outputs,
            node_meta,
            parent=root,
            error=node.error,
            ids={"workflow_run_id": str(run.id), "node_execution_id": str(node.id)},
        )
        if kind == "llm":
            usage = outputs.get("usage") or (process.get("usage") or {})
            span.inputs = process.get("prompts") or span.inputs
            span.model = (
                process.get("model_name")
                or (_json(node.execution_metadata, {}) or {}).get("model_name")
                or (outputs.get("model") if isinstance(outputs.get("model"), str) else None)
            )
            span.provider = process.get("model_provider")
            span.usage = {
                "input": int(usage.get("prompt_tokens") or 0),
                "output": int(usage.get("completion_tokens") or 0),
                "total": int(usage.get("total_tokens") or 0),
            }
            span.cost = float(usage.get("total_price") or 0)
            span.metadata = {
                "total_tokens": span.usage["total"],
                "total_price": str(usage.get("total_price") or "0"),
                "currency": usage.get("currency") or "USD",
                **node_meta,
            }
            ttft = usage.get("time_to_first_token")
            span.ttft_ns = int(float(ttft) * 1_000_000_000) if ttft is not None else None
        spans.append(span)
    return Trace("workflow", "workflow", str(run.id), user_id, str(run.id), metadata, spans, event_id)
