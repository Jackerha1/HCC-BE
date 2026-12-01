"""Node outputs of one run as the editor's output inspector shows them [Hợp đồng: fields node_outputs,
node_id, node_display_name, node_kind, node_status, node_started_at, node_completed_at, outputs[name,
status, value_preview, type, type_check, output_check, retried]; error code node_output_not_declared].

Measured on Dify 1.20.0 (flow s, draft and published runs):
- the nodes come in execution order; a finished node and each of its outputs are "ready"
- the outputs listed are the ones the node declares (start: its variables, end: its outputs, template:
  "output"); a name the node does not declare answers 404 node_output_not_declared
- times are naive UTC ISO strings with microseconds
- the events route is a stream with one "snapshot" (id 0) of the whole run and, once the run is over,
  "workflow_run_completed" (id 1)
Not measured: a node that is still running or failed (shown here with the run's own status words), the
outputs of node kinds without a fixed declaration (the outputs the execution produced are listed).
"""

import json

from django.http import StreamingHttpResponse

from core.errors import ApiError
from core.http import live_stream

from . import truncation
from .models import WorkflowNodeExecution, WorkflowRun
from .runner import HIDDEN_NODE_TYPES, jsonable

FIXED_OUTPUTS = {"template-transform": ["output"], "answer": ["answer", "files"], "if-else": ["result", "selected_case_id"],
                 "llm": ["text", "reasoning_content", "usage"], "question-classifier": ["class_name", "class_id", "class_label", "usage"],
                 "knowledge-retrieval": ["result"], "variable-aggregator": ["output"], "iteration": ["output"],
                 "http-request": ["status_code", "body", "headers", "files"], "document-extractor": ["text"],
                 "list-operator": ["result", "first_record", "last_record"]}
FINISHED = {"succeeded": "ready", "exception": "failed", "failed": "failed", "stopped": "stopped"}


def declared_outputs(node: dict, produced: dict) -> list[str]:
    data = node.get("data") or {}
    kind = data.get("type")
    if kind == "start":
        return [v.get("variable") for v in data.get("variables") or [] if v.get("variable")]
    if kind == "end":
        return [o.get("variable") for o in data.get("outputs") or [] if o.get("variable")]
    if kind == "code":
        return list((data.get("outputs") or {}).keys())
    if kind == "parameter-extractor":
        return [p.get("name") for p in data.get("parameters") or [] if p.get("name")]
    if kind in FIXED_OUTPUTS:
        return FIXED_OUTPUTS[kind]
    return list(produced)


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _run(app, run_id, published: bool) -> WorkflowRun:
    rows = WorkflowRun.objects.filter(id=run_id, app_id=app.id)
    rows = rows.exclude(version="draft") if published else rows.filter(version="draft")
    run = rows.first()
    if run is None:
        raise ApiError(404, "workflow_run_not_found", "Workflow run not found.")
    return run


def _node_entry(execution: WorkflowNodeExecution, graph_nodes: dict) -> dict:
    produced = json.loads(execution.outputs) if execution.outputs else {}
    node = graph_nodes.get(execution.node_id) or {"data": {"type": execution.node_type}}
    status = FINISHED.get(execution.status, execution.status)
    outputs = []
    for name in declared_outputs(node, produced):
        if name not in produced and status == "ready":
            continue
        outputs.append({"name": name, "status": status if name in produced else "pending",
                        "value_preview": truncation.preview(jsonable(produced.get(name))),
                        "type": None, "type_check": None, "output_check": None, "retried": 0})
    return {"node_id": execution.node_id, "node_display_name": execution.title, "node_kind": execution.node_type, "node_status": status,
            "node_started_at": _iso(execution.created_at), "node_completed_at": _iso(execution.finished_at), "outputs": outputs}


def _snapshot(run: WorkflowRun) -> dict:
    graph_nodes = {n["id"]: n for n in (json.loads(run.graph or "{}").get("nodes") or [])}
    rows = (WorkflowNodeExecution.objects.filter(workflow_run_id=run.id).exclude(node_type__in=HIDDEN_NODE_TYPES)
            .order_by("index", "created_at"))
    top = [r for r in rows if not (json.loads(r.execution_metadata or "{}").get("iteration_id")
                                   or json.loads(r.execution_metadata or "{}").get("loop_id"))]
    return {"workflow_run_id": str(run.id), "workflow_run_status": run.status, "node_outputs": [_node_entry(r, graph_nodes) for r in top]}


def run_outputs(app, run_id, published: bool) -> dict:
    return _snapshot(_run(app, run_id, published))


def node_outputs(app, run_id, node_id: str, published: bool) -> dict:
    snapshot = _snapshot(_run(app, run_id, published))
    entry = next((n for n in snapshot["node_outputs"] if n["node_id"] == node_id), None)
    if entry is None:
        raise ApiError(404, "node_not_found", f"Node '{node_id}' has no output in this run.")
    return entry


def output_preview(app, run_id, node_id: str, name: str, published: bool) -> dict:
    run = _run(app, run_id, published)
    graph_nodes = {n["id"]: n for n in (json.loads(run.graph or "{}").get("nodes") or [])}
    execution = (WorkflowNodeExecution.objects.filter(workflow_run_id=run.id, node_id=node_id).order_by("-index").first())
    produced = json.loads(execution.outputs) if execution and execution.outputs else {}
    node = graph_nodes.get(node_id)
    if node is None:
        raise ApiError(404, "node_not_found", f"Node '{node_id}' not found.")
    if name not in declared_outputs(node, produced):
        raise ApiError(404, "node_output_not_declared", f"Output '{name}' is not declared on node '{node_id}'.")
    status = FINISHED.get(execution.status, execution.status) if execution else "pending"
    return {"node_id": node_id, "output_name": name, "status": status if name in produced else "pending", "type": None,
            "value": jsonable(produced.get(name))}


def events(app, run_id, published: bool) -> StreamingHttpResponse:
    run = _run(app, run_id, published)

    def body():
        yield _event("snapshot", 0, _snapshot(run))
        run.refresh_from_db()
        if run.status not in ("running", "paused"):
            yield _event("workflow_run_completed", 1, {"workflow_run_id": str(run.id), "workflow_run_status": run.status})

    response = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    return response


def _event(name: str, event_id: int, data: dict) -> str:
    return f"id: {event_id}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
