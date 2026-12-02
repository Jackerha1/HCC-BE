"""Response shapes of workflow runs and node executions [Hợp đồng: field names]."""

import json

from apps.applications.models import EndUser
from core.timefmt import epoch

from .models import WorkflowNodeExecution, WorkflowRun
from .runner import account_brief


def _json(text, default=None):
    if text in (None, ""):
        return default
    try:
        return fresh_urls(json.loads(text))
    except (TypeError, ValueError):
        return default


def fresh_urls(value):
    """Stored file values get a newly signed URL each time they are answered (as Dify signs on every read)."""
    if isinstance(value, dict):
        if value.get("dify_model_identity") == "__dify__file__" and value.get("related_id"):
            from .runtime.files import FileRuntime

            method = value.get("transfer_method")
            if method == "tool_file":
                value = {
                    **value,
                    "url": FileRuntime().resolve_tool_file_url(tool_file_id=value["related_id"], extension=value.get("extension") or ""),
                }
            elif method in ("local_file", "datasource_file"):
                value = {**value, "url": FileRuntime().resolve_upload_file_url(upload_file_id=value["related_id"])}
            return value
        return {k: fresh_urls(v) for k, v in value.items()}
    if isinstance(value, list):
        return [fresh_urls(v) for v in value]
    return value


def _creator(role: str, created_by) -> tuple[dict | None, dict | None]:
    if role == "end_user":
        user = EndUser.objects.filter(id=created_by).first()
        return None, ({"id": str(user.id), "type": user.type, "is_anonymous": user.is_anonymous, "session_id": user.session_id}
                      if user else None)
    return account_brief(created_by) or None, None


def _datasource_extras(row: WorkflowNodeExecution, graph: dict | None) -> dict:
    from apps.workflows.runtime.pipeline_nodes import DatasourceNodeData, datasource_icon

    try:  # the run kept the icon with the datasource info
        shown = (json.loads(row.execution_metadata or "{}") or {}).get("datasource_info") or {}
    except ValueError:
        shown = {}
    if shown.get("icon"):
        return {"icon": shown["icon"]}

    node = next((n for n in (graph or {}).get("nodes") or [] if n.get("id") == row.node_id), None)
    data = DatasourceNodeData.model_validate({**((node or {}).get("data") or {}), "type": "datasource"})
    return {"icon": datasource_icon(row.tenant_id, data)}


def _extras(row: WorkflowNodeExecution, graph: dict | None = None, cache: dict | None = None) -> dict:
    if row.node_type == "datasource":
        return _datasource_extras(row, graph)
    if row.node_type == "tool" and graph:
        from apps.tools.runtime import node_extras

        node = next((n for n in graph.get("nodes", []) if n.get("id") == row.node_id), None)
        return node_extras(str(row.tenant_id), (node or {}).get("data") or {}, cache)
    return {}


def node_execution(row: WorkflowNodeExecution, *, listed: bool = False, graph: dict | None = None, cache: dict | None = None) -> dict:
    account, end_user = _creator(row.created_by_role, row.created_by)
    metadata = _json(row.execution_metadata, {}) or {}
    if listed or row.workflow_run_id is not None:  # executions of a run carry their container ids (null at the top level)
        metadata = {**metadata, "iteration_id": metadata.get("iteration_id"), "loop_id": metadata.get("loop_id")}
    out = {
        "id": row.node_execution_id or str(row.id),
        "index": row.index,
        "predecessor_node_id": row.predecessor_node_id,
        "node_id": row.node_id,
        "node_type": row.node_type,
        "title": row.title,
        "inputs": _json(row.inputs),
        "process_data": _json(row.process_data),
        "outputs": _json(row.outputs),
        "status": row.status,
        "error": row.error,
        "elapsed_time": row.elapsed_time,
        "execution_metadata": metadata,
        "extras": _extras(row, graph, cache),
        "created_at": epoch(row.created_at),
        "created_by_role": row.created_by_role,
        "created_by_account": account,
        "created_by_end_user": end_user,
        "finished_at": epoch(row.finished_at),
    }
    from .truncation import flags

    out.update(flags(row))
    if row.status == "retry" and row.node_execution_id and ":retry:" in row.node_execution_id:
        out["retry_index"] = int(row.node_execution_id.rsplit(":", 1)[1])
    return out


def run_list_item(run: WorkflowRun) -> dict:
    account, _ = _creator(run.created_by_role, run.created_by)
    return {"id": str(run.id), "version": run.version, "status": run.status, "elapsed_time": run.elapsed_time,
            "total_tokens": run.total_tokens, "total_steps": run.total_steps, "created_by_account": account,
            "created_at": epoch(run.created_at), "finished_at": epoch(run.finished_at), "exceptions_count": run.exceptions_count,
            "retry_index": None}


def run_detail(run: WorkflowRun) -> dict:
    account, end_user = _creator(run.created_by_role, run.created_by)
    return {"id": str(run.id), "version": run.version, "graph": _json(run.graph, {}), "inputs": _json(run.inputs, {}),
            "status": run.status, "outputs": _json(run.outputs, {}), "error": run.error, "elapsed_time": run.elapsed_time,
            "total_tokens": run.total_tokens, "total_steps": run.total_steps, "created_by_role": run.created_by_role,
            "created_by_account": account, "created_by_end_user": end_user, "created_at": epoch(run.created_at),
            "finished_at": epoch(run.finished_at), "exceptions_count": run.exceptions_count}
