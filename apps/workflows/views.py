"""Console workflow routes [Hợp đồng: paths, payload fields, response fields and error codes of
Dify 1.20.0's /console/api/apps/<app_id>/workflows..., /workflow-runs..., /advanced-chat/...]."""

import json
from contextvars import ContextVar
from datetime import timedelta
from typing import Literal

from django.db.models import F
from pydantic import BaseModel, ConfigDict, Field

from apps.applications.models import Message
from apps.applications.views import get_app, require_editor
from core.errors import ApiError, not_found
from core.http import console, no_content, ok
from core.payload import body, json_body
from core.timefmt import epoch, utcnow

from . import drafts, execution, fields, runner
from . import variables as wvars
from .models import Workflow, WorkflowDraftVariable, WorkflowNodeExecution, WorkflowRun

WORKFLOW_MODES = ("workflow", "advanced-chat")


# Set by the RAG pipeline routes, which reuse these views with a pipeline in place of an app.
PIPELINE_ROUTE: ContextVar[bool] = ContextVar("pipeline_route", default=False)
# Set by the snippet routes, which reuse them with a snippet in place of an app.
SNIPPET_ROUTE: ContextVar[bool] = ContextVar("snippet_route", default=False)


def workflow_app(ctx, app_id, modes=WORKFLOW_MODES):
    if SNIPPET_ROUTE.get():
        from apps.snippets.service import snippet_of

        return snippet_of(ctx, app_id)
    if PIPELINE_ROUTE.get():
        from apps.rag_pipeline.service import pipeline_of

        return pipeline_of(ctx.tenant.id, app_id)
    app = get_app(ctx, app_id)
    if app.mode not in modes:
        raise ApiError(400, "app_unavailable", "App unavailable, please check your app configurations.")
    return app


# ------------------------------------------------------------------------------------- draft


class SyncDraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    graph: dict
    features: dict
    hash: str | None = None
    force: bool = False
    is_collaborative: bool = Field(default=False, alias="_is_collaborative")
    environment_variable_patch: dict | None = None
    conversation_variables: list[dict] = Field(default_factory=list)


@console
def draft_get(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    return ok(drafts.detail(drafts.require_draft(app)))


@console
def draft_sync(request, ctx, app_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    if SNIPPET_ROUTE.get():
        from apps.snippets.service import check_graph

        payload = body(request, SnippetSyncPayload)
        check_graph(payload.graph)
    else:
        payload = body(request, SyncDraftPayload, style="pydantic")
    # a snippet has no conversation: the variables sent with its draft are dropped (zr: `bo_qua` reads back as none)
    variables = None if SNIPPET_ROUTE.get() else payload.conversation_variables
    draft = drafts.save_draft(app, ctx.account.id, graph=payload.graph, features=payload.features,
                              conversation_variables=variables, hash_=payload.hash)
    if SNIPPET_ROUTE.get() and payload.input_fields is not None:  # the snippet's input fields, as sent (zr)
        app.input_fields = json.dumps(payload.input_fields, ensure_ascii=False)
        app.save(update_fields=["input_fields"])
    return ok({"result": "success", "hash": drafts.graph_hash(payload.graph), "updated_at": epoch(draft.updated_at)})


class SnippetSyncPayload(BaseModel):
    """A snippet's draft (zr: fields-style validation, the graph alone is required)."""

    graph: dict
    features: dict = Field(default_factory=dict)
    hash: str | None = None
    conversation_variables: list[dict] = Field(default_factory=list)
    environment_variables: list[dict] = Field(default_factory=list)
    input_fields: list[dict] | None = None


class FeaturesPayload(BaseModel):
    features: dict


@console
def draft_features(request, ctx, app_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    payload = body(request, FeaturesPayload)
    draft = drafts.require_draft(app)
    draft.features = json.dumps(drafts.normalized_features(payload.features), ensure_ascii=False)
    draft.updated_by, draft.updated_at = ctx.account.id, utcnow().replace(microsecond=0)
    draft.save()
    return ok({"result": "success"})


# ------------------------------------------------------------------------------------- runs


def _spec(ctx, app, workflow, inputs, files=None, **extra) -> runner.RunSpec:
    return runner.RunSpec(tenant_id=str(ctx.tenant.id), app=app, workflow=workflow, inputs=inputs or {}, files=files or [],
                          account_id=str(ctx.account.id), user_ref=str(ctx.account.id), **extra)


class DraftRunPayload(BaseModel):
    inputs: dict
    files: list[dict] | None = None


def _run_style() -> str:
    """A snippet's runs answer a malformed body with the fields-style 422 (zr), an app's with pydantic's 400 text."""
    return "fields" if SNIPPET_ROUTE.get() else "pydantic"


@console
def draft_run(request, ctx, app_id):
    app = workflow_app(ctx, app_id, ("workflow",))
    payload = body(request, DraftRunPayload, style=_run_style())
    if SNIPPET_ROUTE.get():  # the snippet's input fields are checked first ("ten is required in input form", zr)
        from apps.apps_runtime.inputs import validate as check_inputs

        check_inputs([{f.get("type") or "text-input": f} for f in app.fields()], payload.inputs)
    draft = drafts.require_draft(app)
    return execution.stream_in_worker(_spec(ctx, app, draft, payload.inputs, payload.files))


class ChatRunPayload(BaseModel):
    files: list[dict] | None = None
    inputs: dict | None = None
    query: str = ""
    conversation_id: str | None = None
    parent_message_id: str | None = None


@console
def chat_draft_run(request, ctx, app_id):
    from .chat import ChatContext

    app = workflow_app(ctx, app_id, ("advanced-chat",))
    payload = body(request, ChatRunPayload, style="pydantic")
    draft = drafts.require_draft(app)
    chat = ChatContext.start(app, draft, account_id=str(ctx.account.id), query=payload.query, inputs=payload.inputs or {},
                             conversation_id=payload.conversation_id, parent_message_id=payload.parent_message_id,
                             invoke_from="debugger")
    spec = _spec(ctx, app, draft, payload.inputs or {}, payload.files, chat=chat)
    return execution.stream_in_worker(spec)


class NodeRunPayload(BaseModel):
    files: list[dict] | None = None
    inputs: dict
    query: str = ""


@console
def draft_node_run(request, ctx, app_id, node_id):
    from .single_node import run_node

    app = workflow_app(ctx, app_id)
    payload = body(request, NodeRunPayload, style=_run_style())
    draft = drafts.require_draft(app)
    row = run_node(_spec(ctx, app, draft, payload.inputs, payload.files), node_id, payload.inputs)
    return ok(fields.node_execution(row, graph=json.loads(draft.graph)))


class ContainerRunPayload(BaseModel):
    inputs: dict | None = None


def _container_run(request, ctx, app_id, node_id, modes):
    from .containers import container_spec

    app = workflow_app(ctx, app_id, modes)
    payload = body(request, ContainerRunPayload, style="pydantic")
    draft = drafts.require_draft(app)
    if (PIPELINE_ROUTE.get() or SNIPPET_ROUTE.get()) and not any(n.get("id") == node_id
                                                                 for n in json.loads(draft.graph or "{}").get("nodes") or []):
        # a pipeline or snippet answers an unknown container node with an error event (za containers:loop, zr)
        kind = "loop" if "/loop/" in request.path else "iteration"
        return runner.event_stream([{"event": "error", "workflow_run_id": None, "status": 400, "code": "invalid_param",
                                     "message": f"{kind} node id not found in workflow graph"}])
    chat = None
    if app.mode == "advanced-chat":  # a chatflow's container run is a message of a new conversation, with an empty query
        from .chat import ChatContext

        chat = ChatContext.start(app, draft, account_id=str(ctx.account.id), query="", inputs={}, invoke_from="debugger")
    spec = container_spec(_spec(ctx, app, draft, {}, chat=chat), node_id, payload.inputs or {})
    return runner.stream_response(runner.RunStream(spec))


@console
def iteration_run(request, ctx, app_id, node_id):
    return _container_run(request, ctx, app_id, node_id, ("workflow",))


@console
def loop_run(request, ctx, app_id, node_id):
    return _container_run(request, ctx, app_id, node_id, ("workflow",))


@console
def chat_iteration_run(request, ctx, app_id, node_id):
    return _container_run(request, ctx, app_id, node_id, ("advanced-chat",))


@console
def chat_loop_run(request, ctx, app_id, node_id):
    return _container_run(request, ctx, app_id, node_id, ("advanced-chat",))


@console
def node_last_run(request, ctx, app_id, node_id):
    app = workflow_app(ctx, app_id)
    draft = drafts.require_draft(app)
    row = (WorkflowNodeExecution.objects.filter(app_id=app.id, workflow_id=draft.id, node_id=node_id)
           .exclude(status="running").order_by("-created_at").first())
    if row is None:
        raise not_found("Node last run not found" if SNIPPET_ROUTE.get() else "last run not found")  # zr: a snippet's wording
    return ok(fields.node_execution(row, graph=json.loads(draft.graph)))


# ------------------------------------------------------------------------------------- run logs


class RunListQuery(BaseModel):
    last_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
    status: str | None = None
    # Trigger runs (webhook, schedule) are not listed here: other values answer 422 (yd-triggers).
    triggered_from: Literal["debugging", "app-run"] | None = None


def _runs(app, triggered_from: str | None, status: str | None):
    rows = WorkflowRun.objects.filter(tenant_id=app.tenant_id, app_id=app.id)
    rows = rows.filter(triggered_from=triggered_from) if triggered_from else rows.filter(triggered_from="debugging")
    if status:
        rows = rows.filter(status=status)
    return rows


def run_list(request, ctx, app_id, modes):
    from core.payload import query

    app = workflow_app(ctx, app_id, modes)
    q = query(request, RunListQuery)
    rows = _runs(app, q.triggered_from, q.status).order_by("-created_at")
    if q.last_id:
        last = WorkflowRun.objects.filter(id=q.last_id, app_id=app.id).first()
        if last is None:
            raise not_found("Last workflow run not exists")
        rows = rows.filter(created_at__lt=last.created_at)
    page = list(rows[: q.limit + 1])
    items = [fields.run_list_item(r) for r in page[: q.limit]]
    if app.mode == "advanced-chat":  # chat runs also name their conversation and message
        messages = {str(m.workflow_run_id): m for m in Message.objects.filter(workflow_run_id__in=[r.id for r in page[: q.limit]])}
        for item in items:
            message = messages.get(item["id"])
            item.update(conversation_id=str(message.conversation_id) if message else None, message_id=str(message.id) if message else None)
    return ok({"limit": q.limit, "has_more": len(page) > q.limit, "data": items})


@console
def workflow_runs(request, ctx, app_id):
    return run_list(request, ctx, app_id, ("workflow",))


@console
def chat_workflow_runs(request, ctx, app_id):
    return run_list(request, ctx, app_id, ("advanced-chat",))


class RunCountQuery(BaseModel):
    status: str | None = None
    time_range: str | None = None
    triggered_from: str | None = None


def _time_range(value: str | None):
    if not value:
        return None
    units = {"d": "days", "h": "hours", "m": "minutes", "s": "seconds"}
    try:
        return utcnow() - timedelta(**{units[value[-1]]: int(value[:-1])})
    except (KeyError, ValueError) as exc:
        raise ApiError(400, "invalid_param", f"Invalid time_range format: {value}") from exc


def run_count(request, ctx, app_id, modes):
    from core.payload import query

    app = workflow_app(ctx, app_id, modes)
    q = query(request, RunCountQuery)
    rows = _runs(app, q.triggered_from, q.status)
    since = _time_range(q.time_range)
    if since is not None:
        rows = rows.filter(created_at__gte=since)
    counts = {"total": 0, "running": 0, "succeeded": 0, "failed": 0, "stopped": 0, "partial_succeeded": 0}
    for status in rows.values_list("status", flat=True):
        counts["total"] += 1
        key = status.replace("-", "_")
        if key in counts:
            counts[key] += 1
    return ok(counts)


@console
def workflow_run_count(request, ctx, app_id):
    return run_count(request, ctx, app_id, ("workflow",))


@console
def chat_workflow_run_count(request, ctx, app_id):
    return run_count(request, ctx, app_id, ("advanced-chat",))


def _run(app, run_id) -> WorkflowRun:
    run = WorkflowRun.objects.filter(id=run_id, app_id=app.id, tenant_id=app.tenant_id).first()
    if run is None:
        raise not_found("Workflow run not found")
    return run


@console
def workflow_run_detail(request, ctx, app_id, run_id):
    app = workflow_app(ctx, app_id)
    return ok(fields.run_detail(_run(app, run_id)))


@console
def workflow_run_node_executions(request, ctx, app_id, run_id):
    app = workflow_app(ctx, app_id)
    run = WorkflowRun.objects.filter(id=run_id, app_id=app.id, tenant_id=app.tenant_id).first()
    if run is None:  # a run that was not kept (refused before it started) has no node executions (flow zf)
        return ok({"data": []})
    graph = json.loads(run.graph or "{}")
    rows = WorkflowNodeExecution.objects.filter(workflow_run_id=run.id).order_by("index", F("finished_at").asc(nulls_last=True))
    cache: dict = {}  # one daemon lookup per plugin tool and listing
    return ok({"data": [fields.node_execution(r, listed=True, graph=graph, cache=cache) for r in rows]})


@console
def workflow_run_children(request, ctx, app_id, run_id, node_execution_id):
    """Node executions started from another node execution (sub-workflows of agent nodes, triggered_from_node_execution_id).
    Iteration and loop rounds are not children: they are listed with the run (Dify answers [] for them too)."""
    app = workflow_app(ctx, app_id)
    run = _run(app, run_id)
    if not WorkflowNodeExecution.objects.filter(workflow_run_id=run.id, id=node_execution_id).exists():
        raise not_found("Node execution not found")
    graph = json.loads(run.graph or "{}")
    rows = WorkflowNodeExecution.objects.filter(triggered_from_node_execution_id=str(node_execution_id)).order_by("index")
    cache: dict = {}  # one daemon lookup per plugin tool and listing
    return ok({"data": [fields.node_execution(r, listed=True, graph=graph, cache=cache) for r in rows]})


@console
def workflow_task_stop(request, ctx, app_id, task_id):
    workflow_app(ctx, app_id)
    runner.request_stop(str(task_id))
    return ok({"result": "success"})


# ------------------------------------------------------------------------------------- draft variables


HTML_204 = "text/html; charset=utf-8"  # draft-variable routes answer their 204 as an empty HTML response


class PageQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


@console
def draft_variables(request, ctx, app_id):
    from core.payload import query

    app = workflow_app(ctx, app_id)
    q = query(request, PageQuery)
    rows = wvars.visible_rows(app.id, ctx.account.id)
    total = rows.count() if q.page == 1 else None  # Dify counts only for the first page
    page = rows[(q.page - 1) * q.limit: q.page * q.limit]
    return ok({"items": [wvars.item(r) for r in page], "total": total})


@console
def draft_variables_delete(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    WorkflowDraftVariable.objects.filter(app_id=app.id, user_id=ctx.account.id).delete()
    return no_content(HTML_204)


def _variable(app, ctx, variable_id) -> WorkflowDraftVariable:
    row = WorkflowDraftVariable.objects.filter(id=variable_id, app_id=app.id, user_id=ctx.account.id).first()
    if row is None:
        raise not_found(f"variable not found, id={variable_id}")
    return row


@console
def draft_variable_get(request, ctx, app_id, variable_id):
    app = workflow_app(ctx, app_id)
    return ok(wvars.item(_variable(app, ctx, variable_id), with_value=True))


class VariablePatch(BaseModel):
    name: str | None = None
    value: object | None = None


@console
def draft_variable_patch(request, ctx, app_id, variable_id):
    app = workflow_app(ctx, app_id)
    row = _variable(app, ctx, variable_id)
    data = json_body(request) or {}
    payload = body(request, VariablePatch)
    if PIPELINE_ROUTE.get() and data.get("value") is not None and not wvars.fits_type(row.value_type, data["value"]):
        from core.errors import internal_error

        raise internal_error()  # a pipeline refuses a value of another type with a server error (za draft:inspect)
    wvars.edit(row, payload.name, data.get("value") if "value" in data else None)
    return ok(wvars.item(row, with_value=True))


@console
def draft_variable_delete(request, ctx, app_id, variable_id):
    app = workflow_app(ctx, app_id)
    _variable(app, ctx, variable_id).delete()
    return no_content(HTML_204)


@console
def draft_variable_reset(request, ctx, app_id, variable_id):
    app = workflow_app(ctx, app_id)
    row = wvars.reset(_variable(app, ctx, variable_id), drafts.require_draft(app))
    return ok(wvars.item(row, with_value=True)) if row is not None else no_content(HTML_204)


@console
def node_variables(request, ctx, app_id, node_id):
    app = workflow_app(ctx, app_id)
    rows = wvars.visible_rows(app.id, ctx.account.id).filter(node_id=node_id)
    return ok({"items": [wvars.item(r, with_value=True) for r in rows]})


@console
def node_variables_delete(request, ctx, app_id, node_id):
    app = workflow_app(ctx, app_id)
    WorkflowDraftVariable.objects.filter(app_id=app.id, user_id=ctx.account.id, node_id=node_id).delete()
    return no_content(HTML_204)


@console
def system_variables(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    rows = wvars.visible_rows(app.id, ctx.account.id).filter(node_id="sys")
    return ok({"items": [wvars.item(r, with_value=True) for r in rows]})


@console
def conversation_variables_get(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    draft = drafts.require_draft(app)
    return ok({"items": [wvars.item(r, with_value=True) for r in wvars.conversation_rows(app.id, ctx.account.id, draft)]})


class ConversationVariablesPayload(BaseModel):
    conversation_variables: list[dict]


@console
def conversation_variables_set(request, ctx, app_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    payload = body(request, ConversationVariablesPayload)
    draft = drafts.require_draft(app)
    draft.conversation_variables = json.dumps(wvars.stored_conversation_variables(payload.conversation_variables), ensure_ascii=False)
    draft.updated_by, draft.updated_at = ctx.account.id, utcnow().replace(microsecond=0)
    draft.save()
    return ok({"result": "success"})


class EnvironmentPayload(BaseModel):
    environment_variables: list[dict]
    patch: bool = False
    deleted_environment_variable_ids: list[str] = Field(default_factory=list)


@console
def environment_variables_get(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    return ok({"items": wvars.inspector_environment(drafts.require_draft(app))})


@console
def environment_variables_set(request, ctx, app_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    payload = body(request, EnvironmentPayload)
    draft = drafts.require_draft(app)
    items = payload.environment_variables
    if payload.patch:
        current = {v["id"]: v for v in wvars.environment_variables(draft)}
        for item in items:
            current[item.get("id")] = item
        for deleted in payload.deleted_environment_variable_ids:
            current.pop(deleted, None)
        items = list(current.values())
    draft.environment_variables = json.dumps(wvars.store_environment(draft, items), ensure_ascii=False)
    draft.updated_by, draft.updated_at = ctx.account.id, utcnow().replace(microsecond=0)
    draft.save()
    return ok({"result": "success"})


# ------------------------------------------------------------------------------------- versions


class PublishPayload(BaseModel):
    marked_name: str | None = Field(default=None, max_length=20)
    marked_comment: str | None = Field(default=None, max_length=100)


class SnippetPublishPayload(BaseModel):
    """A snippet's publish takes any name and keeps none (zr: 30 characters accepted; renaming the version keeps the limit
    of 20)."""

    marked_name: str | None = None
    marked_comment: str | None = Field(default=None, max_length=100)


@console
def publish_get(request, ctx, app_id):
    app = workflow_app(ctx, app_id)
    published = drafts.get_published(app)
    return ok(drafts.detail(published) if published else None)


@console
def publish_post(request, ctx, app_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    payload = body(request, SnippetPublishPayload if SNIPPET_ROUTE.get() else PublishPayload)
    # a snippet's publish keeps no name or comment, whatever it is sent (zr: "Bản 1" and a 30-character name read back "")
    named = ("", "") if SNIPPET_ROUTE.get() else (payload.marked_name, payload.marked_comment)
    version = drafts.publish(app, ctx.account.id, *named)
    out = {"result": "success", "created_at": epoch(version.created_at)}
    warning = drafts.skipped_branch_warning(json.loads(version.graph or "{}"))
    if warning:
        out["warning"] = warning
    return ok(out)


class VersionsQuery(BaseModel):
    page: int = Field(default=1, ge=1, le=99999)
    limit: int = Field(default=10, ge=1, le=100)
    user_id: str | None = None
    named_only: bool = False


@console
def versions(request, ctx, app_id):
    from core.payload import query

    app = workflow_app(ctx, app_id)
    q = query(request, VersionsQuery)
    rows = Workflow.objects.filter(app_id=app.id, tenant_id=app.tenant_id)
    if q.user_id:
        rows = rows.filter(created_by=q.user_id)
    if q.named_only:
        rows = rows.exclude(marked_name="")
    draft = [r for r in rows if r.version == "draft" and not SNIPPET_ROUTE.get()]  # a snippet lists its published versions only
    # newest first; versions published in the same second keep the order of their names (creation times with microseconds)
    others = sorted((r for r in rows if r.version != "draft"), key=lambda r: (r.created_at, r.version), reverse=True)
    ordered = draft + others
    start = (q.page - 1) * q.limit
    page = ordered[start:start + q.limit]
    return ok({"items": [drafts.detail(r) for r in page], "page": q.page, "limit": q.limit, "has_more": len(ordered) > start + q.limit})


def _version(app, workflow_id, snippet_message: str = "Workflow not found") -> Workflow:
    row = Workflow.objects.filter(id=workflow_id, app_id=app.id, tenant_id=app.tenant_id).first()
    if row is None:
        # a snippet's routes word it their own way (zr: delete and restore of an unknown version)
        raise not_found(snippet_message if SNIPPET_ROUTE.get() else "Workflow not found")
    return row


@console
def version_patch(request, ctx, app_id, workflow_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    payload = body(request, PublishPayload)
    row = _version(app, workflow_id)
    data = json_body(request) or {}
    if "marked_name" in data:
        row.marked_name = payload.marked_name or ""
    if "marked_comment" in data:
        row.marked_comment = payload.marked_comment or ""
    row.updated_by, row.updated_at = ctx.account.id, utcnow().replace(microsecond=0)
    row.save()
    return ok(drafts.detail(row))


@console
def version_delete(request, ctx, app_id, workflow_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    drafts.delete_version(app, _version(app, workflow_id, f"Workflow with ID {workflow_id} not found"))
    return no_content()


@console
def version_restore(request, ctx, app_id, workflow_id):
    require_editor(ctx)
    app = workflow_app(ctx, app_id)
    draft = drafts.restore(app, ctx.account.id, _version(app, workflow_id, "Workflow not found."))
    return ok({"result": "success", "hash": drafts.graph_hash(json.loads(draft.graph)), "updated_at": epoch(draft.updated_at)})


# ------------------------------------------------------------------------------------- editor helpers


def _block_configs() -> list[dict]:
    from pathlib import Path

    from django.conf import settings

    data = json.loads((Path(__file__).parent / "data" / "default-block-configs.json").read_text())
    blocks = data["blocks"] + [dict(v, variant=k) for k, v in data.get("variants", {}).items()]
    for block in blocks:
        if block.get("type") == "http-request":
            timeout = block["config"]["timeout"]
            timeout.update(
                max_connect_timeout=settings.HTTP_REQUEST_MAX_CONNECT_TIMEOUT,
                max_read_timeout=settings.HTTP_REQUEST_MAX_READ_TIMEOUT,
                max_write_timeout=settings.HTTP_REQUEST_MAX_WRITE_TIMEOUT,
            )
    return blocks


@console
def block_configs(request, ctx, app_id):
    workflow_app(ctx, app_id)
    return ok([b for b in _block_configs() if "variant" not in b])


@console
def block_config(request, ctx, app_id, block_type):
    """One node type's default config; ?q={"code_language": ...} picks the code node's language."""
    workflow_app(ctx, app_id)
    filters = {}
    if request.GET.get("q"):
        try:
            filters = json.loads(request.GET["q"])
        except ValueError as exc:
            raise ApiError(400, "invalid_param", "Invalid filters") from exc
    blocks = _block_configs()
    language = (filters or {}).get("code_language")
    variant = next((b for b in blocks if b.get("variant") == f"{block_type}:{language}"), None) if language else None
    match = variant or next((b for b in blocks if b.get("type") == block_type and "variant" not in b), None)
    if match is None:
        return ok(None if PIPELINE_ROUTE.get() else {})  # a pipeline answers null for a type without a default
    return ok({k: v for k, v in match.items() if k != "variant"})


# ------------------------------------------------------------------------------------- output inspector


@console
def draft_run_node_outputs(request, ctx, app_id, run_id):
    from . import inspector

    return ok(inspector.run_outputs(workflow_app(ctx, app_id), run_id, published=False))


@console
def draft_run_node_output(request, ctx, app_id, run_id, node_id):
    from . import inspector

    return ok(inspector.node_outputs(workflow_app(ctx, app_id), run_id, node_id, published=False))


@console
def draft_run_output_preview(request, ctx, app_id, run_id, node_id, output_name):
    from . import inspector

    return ok(inspector.output_preview(workflow_app(ctx, app_id), run_id, node_id, output_name, published=False))


@console
def draft_run_output_events(request, ctx, app_id, run_id):
    from . import inspector

    return inspector.events(workflow_app(ctx, app_id), run_id, published=False)


@console
def published_run_node_outputs(request, ctx, app_id, run_id):
    from . import inspector

    return ok(inspector.run_outputs(workflow_app(ctx, app_id), run_id, published=True))


@console
def published_run_node_output(request, ctx, app_id, run_id, node_id):
    from . import inspector

    return ok(inspector.node_outputs(workflow_app(ctx, app_id), run_id, node_id, published=True))


@console
def published_run_output_preview(request, ctx, app_id, run_id, node_id, output_name):
    from . import inspector

    return ok(inspector.output_preview(workflow_app(ctx, app_id), run_id, node_id, output_name, published=True))


@console
def published_run_output_events(request, ctx, app_id, run_id):
    from . import inspector

    return inspector.events(workflow_app(ctx, app_id), run_id, published=True)


# ------------------------------------------------------------------------------------- logs and statistics


@console
def workflow_app_logs(request, ctx, app_id):
    from . import monitoring

    return ok(monitoring.app_logs(request, workflow_app(ctx, app_id, ("workflow",))))


def _statistics(kind):
    @console
    def view(request, ctx, app_id):
        from . import monitoring

        return ok(monitoring.statistics(request, workflow_app(ctx, app_id, ("workflow",)), ctx.account, kind))

    view.__name__ = f"statistics_{kind.replace('-', '_')}"
    return view


statistics_daily_conversations = _statistics("daily-conversations")
statistics_daily_terminals = _statistics("daily-terminals")
statistics_token_costs = _statistics("token-costs")
statistics_average_interactions = _statistics("average-app-interactions")


# ------------------------------------------------------------------------------------- triggers and presence


class TriggerRunPayload(BaseModel):
    node_id: str


class TriggerRunAllPayload(BaseModel):
    node_ids: list[str]


@console
def trigger_run(request, ctx, app_id):
    """Listen for the trigger node's next event (webhook debug calls); run the draft with it once it came."""
    from apps.triggers.views import draft_trigger_run

    app = workflow_app(ctx, app_id, ("workflow",))
    payload = body(request, TriggerRunPayload)
    _require_trigger_nodes(app, [payload.node_id])
    return draft_trigger_run(ctx, app, [payload.node_id])


def _require_trigger_nodes(app, node_ids: list):
    from apps.triggers.services import TRIGGER_TYPES

    draft = drafts.require_draft(app)
    nodes = {n.get("id"): (n.get("data") or {}).get("type") for n in json.loads(draft.graph).get("nodes") or []}
    for node_id in node_ids:
        if node_id not in nodes:
            raise not_found("Node not found")
        if nodes[node_id] not in TRIGGER_TYPES:
            raise ApiError(400, "invalid_param", f"unable to create event poller for node type {nodes[node_id]}")


@console
def trigger_run_all(request, ctx, app_id):
    from apps.triggers.views import draft_trigger_run

    app = workflow_app(ctx, app_id, ("workflow",))
    payload = body(request, TriggerRunAllPayload)
    _require_trigger_nodes(app, payload.node_ids)
    return draft_trigger_run(ctx, app, payload.node_ids)


@console
def node_trigger_run(request, ctx, app_id, node_id):
    from apps.triggers.views import draft_trigger_run

    app = workflow_app(ctx, app_id, ("workflow",))
    _require_trigger_nodes(app, [node_id])
    return draft_trigger_run(ctx, app, [node_id])


class OnlineUsersPayload(BaseModel):
    app_ids: list[str] = Field(default_factory=list)


@console
def online_users(request, ctx):
    """Who else has each app's editor open: HCC-BE has no collaborative editing, so nobody."""
    payload = body(request, OnlineUsersPayload)
    return ok({"data": [{"app_id": app_id, "users": []} for app_id in payload.app_ids]})


@console
def enterprise_only(request, ctx, app_id):
    """Routes Dify registers for its paid editions (publish evaluation, convert type): a JSON 404."""
    workflow_app(ctx, app_id)
    raise not_found()


# ------------------------------------------------------------------------------------- DSL


@console
def app_export(request, ctx, app_id):
    from django.http import HttpResponse

    from . import dsl

    app = get_app(ctx, app_id)
    include_secret = request.GET.get("include_secret", "false").lower() == "true"
    if include_secret:
        require_editor(ctx)  # plain secrets only for those who may edit the app
    if app.mode == "agent":
        from apps.agent_apps import app_package
        from apps.agent_apps import service as agent_service

        agent = agent_service.agent_of_app(app)
        package, filename = app_package.export(agent, app, version_id=request.GET.get("version_id") or None, include_secret=include_secret)
    else:
        package, filename = dsl.export_package(app, include_secret)
    response = HttpResponse(package, content_type="application/zip")
    response["Content-Disposition"] = f"attachment; filename={filename}"
    response["Cache-Control"] = "no-cache"
    response["Accept-Ranges"] = "bytes"
    return response


IMPORT_FIELDS = ("name", "description", "icon_type", "icon", "icon_background")


@console
def app_import(request, ctx):
    from . import dsl

    require_editor(ctx)
    if request.content_type and request.content_type.startswith("multipart/"):
        upload = request.FILES.get("file")
        if upload is None:
            raise ApiError(400, "invalid_param", "file is required")
        if not (upload.name or "").endswith(".ifpkg"):
            raise ApiError(400, "invalid_param", "Only .ifpkg app packages are supported")
        overrides = {k: request.POST.get(k) for k in IMPORT_FIELDS if request.POST.get(k) is not None}
        try:
            raw = upload.read()
            text = dsl.read_package(raw)
            from apps.agent_apps import app_package

            assets = app_package.read_assets(raw)
        except ValueError as exc:
            return ok({"id": "", "status": "failed", "app_id": None, "app_mode": None, "current_dsl_version": dsl.CURRENT_VERSION,
                       "imported_dsl_version": "", "error": str(exc), "warnings": [], "permission_keys": []}, status=400)
    else:
        payload = json_body(request) or {}
        mode = payload.get("mode")
        if mode == "yaml-url":
            if not payload.get("yaml_url"):
                raise ApiError(400, "invalid_param", "yaml_url is required when import_mode is yaml-url")
            try:
                text = dsl.fetch_url(payload["yaml_url"])
            except ValueError as exc:
                return ok(dsl.failed_answer(str(exc)), status=400)
        elif mode == "yaml-content":
            if not payload.get("yaml_content"):
                raise ApiError(400, "invalid_param", "yaml_content is required when import_mode is yaml-content")
            text = payload["yaml_content"]
        else:
            raise ApiError(400, "invalid_param", f"Invalid import_mode: {mode}")
        overrides = {k: payload.get(k) for k in IMPORT_FIELDS if payload.get(k) is not None}
        assets = {}
    status, answer = dsl.import_dsl(ctx, text, overrides, assets)
    return ok(answer, status=status)


@console
def app_import_confirm(request, ctx, import_id):
    from . import dsl

    require_editor(ctx)
    status, answer = dsl.confirm(ctx, str(import_id))
    return ok(answer, status=status)


@console
def app_import_check_dependencies(request, ctx, app_id):
    from . import dsl

    return ok(dsl.check_dependencies(get_app(ctx, app_id)))


# ------------------------------------------------------------------------------------- human input (debugger)


class HumanInputPreviewPayload(BaseModel):
    inputs: dict = Field(default_factory=dict)


class HumanInputRunPayload(BaseModel):
    inputs: dict = Field(default_factory=dict)
    form_inputs: dict = Field(default_factory=dict)
    action: str


class DeliveryTestPayload(BaseModel):
    delivery_method_id: str
    inputs: dict = Field(default_factory=dict)


def _human_graph(ctx, app_id, modes):
    app = workflow_app(ctx, app_id, modes)
    return json.loads(drafts.require_draft(app).graph)


@console
def human_input_preview(request, ctx, app_id, node_id):
    from . import human_input

    payload = body(request, HumanInputPreviewPayload, style="pydantic")
    return ok(human_input.preview(_human_graph(ctx, app_id, ("workflow",)), node_id, payload.inputs))


@console
def human_input_run(request, ctx, app_id, node_id):
    from . import human_input

    payload = body(request, HumanInputRunPayload, style="pydantic")
    return ok(human_input.run(_human_graph(ctx, app_id, ("workflow",)), node_id, payload.inputs, payload.action, payload.form_inputs))


@console
def chat_human_input_preview(request, ctx, app_id, node_id):
    from . import human_input

    payload = body(request, HumanInputPreviewPayload, style="pydantic")
    return ok(human_input.preview(_human_graph(ctx, app_id, ("advanced-chat",)), node_id, payload.inputs))


@console
def chat_human_input_run(request, ctx, app_id, node_id):
    from . import human_input

    payload = body(request, HumanInputRunPayload, style="pydantic")
    return ok(human_input.run(_human_graph(ctx, app_id, ("advanced-chat",)), node_id, payload.inputs, payload.action, payload.form_inputs))


@console
def human_input_delivery_test(request, ctx, app_id, node_id):
    from . import human_input

    payload = body(request, DeliveryTestPayload, style="pydantic")
    human_input.delivery_test(_human_graph(ctx, app_id, ("workflow",)), node_id, payload.delivery_method_id)
    return ok({"result": "success"})


class MessageTemplateTestRequest(BaseModel):
    """The message-template test of a human-input node (v2 channels): `channel` is required and no other
    key than `inputs` is taken (ye: delivery_method_id answers extra_forbidden)."""

    model_config = ConfigDict(extra="forbid")
    channel: str
    inputs: dict = {}


def _message_template_test(request, ctx, app_id, node_id, modes):
    from . import human_input

    body(request, MessageTemplateTestRequest, style="pydantic")
    human_input.node_data(_human_graph(ctx, app_id, modes), node_id)
    raise ApiError(400, "invalid_param", "Channel not found.")


@console
def human_input_message_template_test(request, ctx, app_id, node_id):
    return _message_template_test(request, ctx, app_id, node_id, ("workflow",))


@console
def chat_human_input_message_template_test(request, ctx, app_id, node_id):
    return _message_template_test(request, ctx, app_id, node_id, ("advanced-chat",))
