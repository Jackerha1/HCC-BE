"""One exporter per tracing provider: the trace in the provider's own format, sent the way Dify 1.20.0 sends it
[Hợp đồng: payloads measured against the parity fakes, flow zs; the ids and times are each run's own].

HTTP exports go through the SSRF proxy; Arize and Tencent export OTLP over gRPC.
"""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from apps.workflows.runtime.http import proxy_for

from . import otlp
from .trace import Span, Trace

TIMEOUT = 30
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)



def _usage(span) -> dict:
    """An llm span's token counts ({"input", "output", "total"}); every llm span carries them."""
    return span.usage or {}

def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _ns(dt: datetime) -> int:
    delta = dt - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def _iso_z(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _iso_ms(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def _post(url: str, **kwargs):
    with httpx.Client(proxy=proxy_for(url), timeout=TIMEOUT) as client:
        resp = client.post(url, **kwargs)
    resp.raise_for_status()
    return resp


def _join(base: str, path: str) -> str:
    return (base or "").rstrip("/") + "/" + path.lstrip("/")


def _ids(trace: Trace) -> tuple[bytes, dict]:
    trace_id = uuid.uuid4().bytes
    return trace_id, {span.uid: bytes.fromhex(span.span_id) for span in trace.spans}


def _otlp_spans(trace: Trace, attrs, kind: bool = True) -> list[dict]:
    trace_id, ids = _ids(trace)
    return [
        {
            "name": s.name,
            "trace_id": trace_id,
            "span_id": ids[s.uid],
            "parent_span_id": ids[s.parent.uid] if s.parent else None,
            "start": _ns(s.start),
            "end": _ns(s.end),
            "attributes": attrs(trace, s),
            "error": s.error,
            "kind": kind,
        }
        for s in trace.spans
    ]


def _otlp_post(url: str, headers: dict, resource: dict | None, spans: list[dict], scope: bool = True, flags: bool = True):
    body = otlp.request(resource, spans, scope=scope, flags=flags).SerializeToString()
    _post(url, content=body, headers={**headers, "Content-Type": "application/x-protobuf"})


# ------------------------------------------------------------------------------------- Langfuse (OTLP)


def _langfuse_messages(inputs) -> list:
    return [{"role": m.get("role"), "content": m.get("text"), "files": m.get("files", [])} for m in inputs or []]


def _langfuse_attrs(trace: Trace, span: Span) -> dict:
    attrs = {
        "langfuse.trace.name": trace.name,
        "langfuse.user.id": trace.user_id,
        "langfuse.session.id": trace.session_id,
        "langfuse.observation.type": "generation" if span.kind == "llm" else span.kind,
        # a message's spans send chat messages; a workflow's spans send their values as they are, but for the prompt of
        # an llm node (zs: langfuse workflow export)
        "langfuse.observation.input": _dumps(_langfuse_messages(span.inputs) if trace.entity == "message" or span.kind == "llm"
                                             else span.inputs),
        "langfuse.observation.output": _dumps([{"role": "assistant", "content": span.outputs}] if trace.entity == "message"
                                              else span.outputs),
        "langfuse.observation.metadata.dify_span_kind": span.kind,
    }
    def meta(value):  # a list or object in the metadata goes as JSON text (zs: file_list "[]")
        return _dumps(value) if isinstance(value, (list, dict)) else value

    attrs.update({f"langfuse.observation.metadata.{k}": meta(v) for k, v in span.metadata.items()})
    if span.parent is None:
        attrs.update({f"langfuse.trace.metadata.{k}": meta(v) for k, v in trace.metadata.items()})
        attrs["langfuse.trace.metadata.dify_trace_id"] = uuid.UUID(trace.source_id).hex
    if span.kind == "llm":
        attrs["langfuse.observation.model.name"] = span.model
        if trace.entity == "workflow":  # an llm node's first token (zs: a workflow trace's generation only)
            attrs["langfuse.observation.completion_start_time"] = (
                span.start + timedelta(microseconds=(span.ttft_ns or 0) / 1000)).isoformat()
        attrs["langfuse.observation.usage_details"] = _dumps(span.usage)
        attrs["langfuse.observation.cost_details"] = _dumps({"total": span.cost})
    return attrs


def langfuse(cfg: dict, trace: Trace):
    url = _join(cfg.get("host") or "https://api.langfuse.com", "api/public/otel/v1/traces")
    _otlp_post(
        url,
        {"Authorization": _basic(cfg.get("public_key") or "", cfg.get("secret_key") or "")},
        {"service.name": "dify"},
        _otlp_spans(trace, _langfuse_attrs),
    )


# ------------------------------------------------------------------------------------- OpenInference: Phoenix, Arize


def _openinference_attrs(trace: Trace, span: Span) -> dict:
    attrs = {
        "openinference.span.kind": span.kind.upper(),
        "input.value": _dumps(span.inputs),
        "input.mime_type": "application/json",
        "output.value": _dumps(span.outputs),
        "output.mime_type": "application/json",
        "metadata": _dumps(span.metadata),
        "session.id": trace.session_id,
        "user.id": trace.user_id,
        "dify.span.id": span.span_id,
    }
    if span.kind == "llm":
        attrs.update(
            {
                "llm.model_name": span.model,
                "llm.provider": span.provider,
                "llm.token_count.prompt": _usage(span)["input"],
                "llm.token_count.completion": _usage(span)["output"],
                "llm.token_count.total": _usage(span)["total"],
            }
        )
    return attrs


def _openinference_resource(cfg: dict) -> dict:
    project = cfg.get("project") or "default"
    return {"service.name": "dify-application", "openinference.project.name": project, "model_id": project}


def phoenix(cfg: dict, trace: Trace):
    _otlp_post(
        _join(cfg.get("endpoint") or "https://app.phoenix.arize.com", "v1/traces"),
        {"Authorization": f"Bearer {cfg.get('api_key') or ''}"},
        _openinference_resource(cfg),
        _otlp_spans(trace, _openinference_attrs),
    )


def arize(cfg: dict, trace: Trace):
    req = otlp.request(_openinference_resource(cfg), _otlp_spans(trace, _openinference_attrs))
    metadata = [
        ("api_key", cfg.get("api_key") or ""),
        ("authorization", f"Bearer {cfg.get('api_key') or ''}"),
        ("space_id", cfg.get("space_id") or ""),
    ]
    if not otlp.grpc_export(cfg.get("endpoint") or "", req, metadata):
        raise RuntimeError("arize export failed")


# ------------------------------------------------------------------------------------- gen_ai: OTel, Tencent


def _gen_ai_llm(span: Span) -> dict:
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.prompt": _dumps(span.inputs),
        "gen_ai.completion": _dumps(span.outputs),
        "gen_ai.input.messages": _dumps(span.inputs),
        "gen_ai.output.messages": _dumps(span.outputs),
        "gen_ai.request.model": span.model,
        "gen_ai.response.model": span.model,
        "gen_ai.provider.name": span.provider,
        "gen_ai.usage.input_tokens": _usage(span)["input"],
        "gen_ai.usage.output_tokens": _usage(span)["output"],
        "gen_ai.usage.total_tokens": _usage(span)["total"],
    }


def _dify_ids(span: Span) -> dict:
    return {f"dify.{k}": v for k, v in span.ids.items()}


def _otel_attrs(trace: Trace, span: Span) -> dict:
    attrs = {
        "gen_ai.span.kind": span.kind.upper(),  # CHAIN or LLM (zs: the OpenTelemetry provider)
        "gen_ai.session.id": trace.session_id,
        "gen_ai.framework": "dify",
        "dify.span.id": span.span_id,
        "dify.metadata": _dumps(span.metadata),
        "input.value": _dumps(span.inputs),
        "output.value": _dumps(span.outputs),
        "dify.tenant_id": trace.metadata.get("tenant_id"),
        "dify.app_id": trace.metadata.get("app_id"),
        **_dify_ids(span),
        "gen_ai.user.id": trace.user_id,
    }
    if span.kind == "llm":
        attrs.update(_gen_ai_llm(span))
        if span.ttft_ns is not None:
            attrs["gen_ai.response.time_to_first_token"] = span.ttft_ns
    attrs.update({"dify.span.kind": span.kind, "dify.span.start_time": _iso_ms(span.start), "dify.span.end_time": _iso_ms(span.end)})
    if span.kind == "llm":
        attrs.update({"dify.cost.amount": float(span.cost or 0), "dify.cost.currency": "USD"})
    return attrs


def otel(cfg: dict, trace: Trace):
    _otlp_post(cfg.get("endpoint") or "", {}, {"service.name": "dify"}, _otlp_spans(trace, _otel_attrs))


def _tencent_attrs(trace: Trace, span: Span) -> dict:
    attrs: dict[str, Any] = {
        # a model call is a GENERATION, every other span (the message itself, a workflow, a node) a WORKFLOW (zs)
        "gen_ai.span.kind": "GENERATION" if span.kind == "llm" else "WORKFLOW",
        "gen_ai.session.id": trace.session_id,
        "gen_ai.framework": "dify",
        "dify.span.id": span.span_id,
        "dify.metadata": _dumps(span.metadata),
        "gen_ai.entity.input": _dumps(span.inputs),
        "gen_ai.entity.output": _dumps(span.outputs),
    }
    if span.parent is None:
        attrs["gen_ai.is_entry"] = "true"
    attrs.update(
        {
            # the trace's workspace and app on every span, with the span's own run and node ids (zs)
            "dify.tenant_id": trace.metadata.get("tenant_id"),
            "dify.app_id": trace.metadata.get("app_id"),
            **_dify_ids(span),
            "dify.message_id": span.metadata.get("message_id") or span.ids.get("message_id"),
            "gen_ai.user.id": trace.user_id,
        }
    )
    if not attrs.get("dify.message_id"):  # a workflow's spans carry no message id at all (zs)
        attrs.pop("dify.message_id")
    if span.kind == "llm":
        attrs.update(_gen_ai_llm(span))
        if span.ttft_ns is not None:
            attrs["gen_ai.response.time_to_first_token"] = span.ttft_ns
    return attrs


def tencent(cfg: dict, trace: Trace):
    req = otlp.request({"service.name": cfg.get("service_name") or "dify"}, _otlp_spans(trace, _tencent_attrs))
    if not otlp.grpc_export(cfg.get("endpoint") or "", req, [("authorization", f"Bearer {cfg.get('token') or ''}")]):
        raise RuntimeError("tencent export failed")


# ------------------------------------------------------------------------------------- MLflow (OTLP), Databricks


def _mlflow_attrs(request_id: str, experiment: str):
    def attrs(trace: Trace, span: Span) -> dict:
        out = dict(span.metadata)
        out.update({"mlflow.traceRequestId": request_id, "mlflow.experimentId": experiment, "mlflow.spanType": span.kind.upper()})
        if span.parent is None:
            out.update({"session.id": trace.session_id, "user.id": trace.user_id})
        out.update({"mlflow.spanInputs": span.inputs, "mlflow.spanOutputs": span.outputs})
        if span.kind == "llm":
            out.update(
                {
                    "mlflow.chat.tokenUsage": {
                        "input_tokens": _usage(span)["input"],
                        "output_tokens": _usage(span)["output"],
                        "total_tokens": _usage(span)["total"],
                    },
                    "mlflow.llm.cost": {"total_cost": float(span.cost or 0)},
                    "mlflow.llm.model": span.model,
                    "mlflow.llm.provider": span.provider,
                }
            )
        return out

    return attrs


def mlflow(cfg: dict, trace: Trace):
    headers = {"Authorization": _basic(cfg["username"], cfg.get("password") or "")} if cfg.get("username") else {}
    request_id = "tr-" + uuid.uuid4().hex
    _otlp_post(
        _join(cfg.get("tracking_uri") or "", "v1/traces"),
        headers,
        None,  # MLflow's export carries no resource and no span flags (zs)
        _otlp_spans(trace, _mlflow_attrs(request_id, str(cfg.get("experiment_id") or "0")), kind=False),
        scope=False,
        flags=False,
    )


def _iso_z_ms(dt: datetime) -> str:
    """Seconds with milliseconds when the time has a fraction (a workflow run), else whole seconds (a message)."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if not dt.microsecond else _iso_ms(dt)


def databricks(cfg: dict, trace: Trace):
    root = trace.root
    llms = [s for s in trace.spans if s.kind == "llm"]
    usage = {k: sum(_usage(s)[k] for s in llms) for k in ("input", "output", "total")}
    cost = sum(float(s.cost or 0) for s in llms)
    request_id = uuid.UUID(trace.source_id).hex
    info = {
        "trace_id": f"tr-{request_id}",
        "client_request_id": request_id,
        "trace_location": {"type": "MLFLOW_EXPERIMENT", "mlflow_experiment": {"experiment_id": str(cfg.get("experiment_id") or "")}},
        "request_time": _iso_z(root.start.replace(microsecond=0)),
        "execution_duration": f"{(root.end - root.start).total_seconds():.3f}s",
        "state": "ERROR" if root.error else "OK",
        "trace_metadata": {
            "mlflow.trace.cost": _dumps({"total_cost": cost}),
            "mlflow.trace.user": trace.user_id,
            "mlflow.trace.tokenUsage": _dumps(
                {"input_tokens": usage["input"], "output_tokens": usage["output"], "total_tokens": usage["total"]}
            ),
            "mlflow.trace.session": trace.session_id,
        },
        "tags": {"mlflow.traceName": trace.name},
        "request_preview": _dumps(root.inputs),
        "response_preview": _dumps(root.outputs),
    }
    _post(
        _join(cfg.get("host") or "", "api/3.0/mlflow/traces"),
        json={"trace": {"trace_info": info}},
        headers={"Authorization": f"Bearer {cfg.get('personal_access_token') or ''}"},
    )


# ------------------------------------------------------------------------------------- LangSmith, Opik, Weave (JSON)


def langsmith(cfg: dict, trace: Trace):
    url = _join(cfg.get("endpoint") or "https://api.smith.langchain.com", "runs")
    root_id = trace.source_id
    ids = {s.uid: (root_id if s.parent is None else str(uuid.uuid5(uuid.UUID(root_id), s.span_id))) for s in trace.spans}
    for span in trace.spans:
        # a message's spans and llm nodes send prompt messages; a workflow and its nodes send their values as they are
        prompts = trace.entity == "message" or span.kind == "llm"
        message = trace.entity == "message" or not isinstance(span.outputs, dict)
        outputs = {"output": span.outputs} if message else dict(span.outputs)
        metadata = {**span.metadata, "dify_trace_id": uuid.UUID(root_id).hex, "session_id": trace.session_id}
        if trace.entity == "workflow" and span.kind == "llm":
            metadata.update(ls_provider=span.provider, ls_model_name=span.model)
        if span.kind == "llm":
            outputs["usage_metadata"] = {
                "input_tokens": _usage(span)["input"],
                "output_tokens": _usage(span)["output"],
                "total_tokens": _usage(span)["total"],
                "total_cost": float(span.cost or 0),
            }
        stamp = span.start.strftime("%Y%m%dT%H%M%S%fZ")
        dotted = (
            f"{stamp}{ids[span.uid]}"
            if span.parent is None
            else f"{trace.root.start.strftime('%Y%m%dT%H%M%S%fZ')}{root_id}.{stamp}{ids[span.uid]}"
        )
        run = {
            "id": ids[span.uid],
            "outputs": outputs,
            "start_time": span.start.isoformat(),
            "end_time": span.end.isoformat(),
            "parent_run_id": ids[span.parent.uid] if span.parent else None,
            "trace_id": root_id,
            "dotted_order": dotted,
            "extra": {"metadata": metadata},
            "error": span.error or None,
            "session_name": cfg.get("project") or "default",
            "name": span.name,
            "inputs": {"input": span.inputs} if prompts else span.inputs,
            "run_type": span.kind,
        }
        _post(url, json=run, headers={"x-api-key": cfg.get("api_key") or ""})


def opik(cfg: dict, trace: Trace):
    from core.ids import uuid7

    base = cfg.get("url") or "https://www.comet.com/opik/api/"
    headers = {"authorization": cfg.get("api_key") or "", "Comet-Workspace": cfg.get("workspace") or ""}
    project = cfg.get("project") or "Default Project"
    trace_id = str(uuid7())
    dify_trace = uuid.UUID(trace.source_id).hex
    _post(
        _join(base, "v1/private/traces"),
        headers=headers,
        json={
            "id": trace_id,
            "project_name": project,
            "name": trace.name,
            "start_time": _iso_z(trace.start),
            "end_time": _iso_z(trace.end),
            "input": trace.root.inputs,
            "output": trace.root.outputs,
            "metadata": {**trace.metadata, "dify_trace_id": dify_trace},
            "thread_id": trace.session_id,
        },
    )
    ids = {s.uid: str(uuid7()) for s in trace.spans}
    spans = []
    for span in trace.spans:
        item = {"id": ids[span.uid], "project_name": project, "trace_id": trace_id}
        if span.parent:
            item["parent_span_id"] = ids[span.parent.uid]
        item.update(
            {
                "name": span.name,
                "type": "llm" if span.kind == "llm" else "general",
                "start_time": _iso_z(span.start),
                "end_time": _iso_z(span.end),
                "input": span.inputs,
                "output": span.outputs,
                "metadata": {
                    **span.metadata,
                    "dify_span_kind": span.kind,
                    "dify_span_id": span.span_id,
                    "dify_trace_id": dify_trace,
                    "session_id": trace.session_id,
                },
            }
        )
        if span.kind == "llm":
            item.update(
                {
                    "model": span.model,
                    "provider": span.provider,
                    "usage": {
                        "prompt_tokens": _usage(span)["input"],
                        "completion_tokens": _usage(span)["output"],
                        "total_tokens": _usage(span)["total"],
                    },
                    "total_estimated_cost": float(span.cost or 0),
                }
            )
            if span.ttft_ns is not None:  # an llm node's time to first token, in milliseconds
                item["ttft"] = span.ttft_ns / 1_000_000
        spans.append(item)
    _post(_join(base, "v1/private/spans/batch"), headers=headers, json={"spans": spans})


def _weave_summary(span) -> dict:
    """An llm call's token use, by model."""
    if span.kind != "llm" or not span.usage:
        return {}
    usage = span.usage
    return {"usage": {span.model or "": {"prompt_tokens": usage["input"], "completion_tokens": usage["output"], "requests": 1,
                                         "total_tokens": usage["total"]}}}


def weave(cfg: dict, trace: Trace):
    """A call (start, then end) per span. Prompt messages go in as {"input": [...]}; a workflow and its other nodes send
    their inputs and outputs as they are."""
    endpoint = cfg.get("endpoint") or "https://trace.wandb.ai"
    headers = {"Authorization": _basic("api", cfg.get("api_key") or "")}
    project = f"{cfg.get('entity') or ''}/{cfg.get('project') or ''}"
    ids = {s.uid: str(uuid.uuid5(uuid.UUID(trace.source_id), s.span_id)) for s in trace.spans}
    for span in trace.spans:
        prompts = trace.entity == "message" or span.kind == "llm"
        _post(
            _join(endpoint, "call/start"),
            headers=headers,
            json={
                "start": {
                    "project_id": project,
                    "id": ids[span.uid],
                    "op_name": span.name,
                    "display_name": span.name,
                    "trace_id": trace.source_id,
                    "parent_id": ids[span.parent.uid] if span.parent else None,
                    "thread_id": trace.session_id,
                    "turn_id": ids[trace.root.uid],
                    "started_at": span.start.isoformat(),
                    "attributes": {**span.metadata, "dify_span_kind": span.kind, "dify_span_id": span.span_id},
                    "inputs": {"input": span.inputs} if prompts else span.inputs,
                }
            },
        )
        _post(
            _join(endpoint, "call/end"),
            headers=headers,
            json={
                "end": {
                    "project_id": project,
                    "id": ids[span.uid],
                    "ended_at": span.end.isoformat(),
                    "output": span.outputs,
                    "summary": _weave_summary(span),
                    "exception": span.error or None,
                }
            },
        )


EXPORTERS = {
    "langfuse": langfuse,
    "langsmith": langsmith,
    "opik": opik,
    "weave": weave,
    "arize": arize,
    "phoenix": phoenix,
    "mlflow": mlflow,
    "databricks": databricks,
    "tencent": tencent,
    "otel": otel,
}
