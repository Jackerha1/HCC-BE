"""What the CLI API `/openapi/v1` does inside an app [Hợp đồng: routes, fields and errors as Dify 1.20.0 answers them,
flow zu]: environment variables of the draft, DSL export and imports, release checks, versions, files, draft and
published runs, run logs, stops and human-input forms.

The CLI works on the same drafts, versions and runs as the console; the console's 400 answers come back as
`bad_request` with the same message.
"""

import json
import uuid
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from apps.applications.models import App
from apps.workflows import drafts, execution, runner
from apps.workflows import variables as wvars
from apps.workflows.models import Workflow, WorkflowNodeExecution, WorkflowRun
from core.errors import ApiError
from core.http import Console
from core.payload import json_body, query_dict
from core.timefmt import epoch, utcnow_seconds

from .cli_apps import _check_mode, _console_ctx, _validated, app_of, mode_mismatch, op_suffix
from .views import BearerContext, _json, _workspace, bearer

WORKFLOW_MODES = ("workflow", "advanced-chat")


def _console(ctx: BearerContext, tenant_id) -> Console:
    found = _console_ctx(ctx, tenant_id)
    return Console(found.account, found.tenant, found.role, None)  # type: ignore[arg-type]  # a token, no browser session


def bad_request(exc: ApiError) -> ApiError:
    """A console refusal as the CLI words it."""
    if exc.status == 400:
        return ApiError(400, "bad_request", exc.message)
    return exc


def _workflow_app(ctx: BearerContext, app_id, mode: str | None = None) -> App:
    """An app that runs a workflow (workflow or chatflow); a mode-named op serves that mode only."""
    app = app_of(ctx, app_id)
    if mode is not None:
        _check_mode(app, mode)
    elif app.mode not in WORKFLOW_MODES:
        raise mode_mismatch()
    return app


def _draft(app: App) -> Workflow:
    try:
        return drafts.require_draft(app)
    except ApiError as exc:
        raise bad_request(exc) from exc


# ------------------------------------------------------------------------------------- environment variables


class EnvPayload(BaseModel):
    name: str
    value_type: Literal["string", "number", "secret"]
    value: Any
    description: str = ""


def _env_item(item: dict) -> dict:
    value = wvars.MASK if item.get("value_type") == "secret" else item.get("value")
    return {"id": item.get("id"), "name": item.get("name"), "value": value, "value_type": item.get("value_type"),
            "description": item.get("description", "")}


@bearer
def env_list(request, ctx: BearerContext, app_id):
    draft = _draft(_workflow_app(ctx, app_id))
    return _json({"data": [_env_item(i) for i in wvars.environment_variables(draft)]})


def _check_value(value_type: str, value):
    if value_type == "number" and (isinstance(value, bool) or not isinstance(value, int | float)):
        raise ApiError(400, "bad_request", f"invalid number value {value}")
    if value_type in ("string", "secret") and not isinstance(value, str):
        raise ApiError(400, "bad_request", f"invalid {value_type} value {value}")


def _save_env(draft: Workflow, account_id, items: list[dict]):
    draft.environment_variables = json.dumps(wvars.store_environment(draft, items), ensure_ascii=False)
    draft.updated_by, draft.updated_at = account_id, utcnow_seconds()
    draft.save(update_fields=["environment_variables", "updated_by", "updated_at"])


@bearer
def env_item(request, ctx: BearerContext, app_id, env_id):
    draft = _draft(_workflow_app(ctx, app_id))
    items = wvars.environment_variables(draft)
    if request.method == "DELETE":
        kept = [i for i in items if str(i.get("id")) != str(env_id)]
        if len(kept) == len(items):
            raise ApiError(404, "env_variable_not_found", "The draft has no environment variable with this id.")
        _save_env(draft, ctx.account.id, kept)
        return _json({"result": "success"})
    payload, error = _validated(EnvPayload, json_body(request))
    if error is not None:
        return error
    _check_value(payload.value_type, payload.value)
    item = {"id": str(env_id), "name": payload.name, "value": payload.value, "value_type": payload.value_type,
            "description": payload.description, "selector": ["env", payload.name]}
    found = False
    for index, old in enumerate(items):
        if str(old.get("id")) == str(env_id):
            items[index], found = item, True
    if not found:
        items.append(item)
    _save_env(draft, ctx.account.id, items)
    return _json({"result": "success"})


# ------------------------------------------------------------------------------------- DSL, dependencies, release


class ExportQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    include_secret: bool = False
    workflow_id: str | None = None


@bearer
def dsl_export(request, ctx: BearerContext, app_id):
    from apps.workflows import dsl

    q, error = _validated(ExportQuery, query_dict(request))
    if error is not None:
        return error
    app = app_of(ctx, app_id)
    # with the hash of the draft the export was made from (zu: a workflow app; null for an app without a draft)
    draft = drafts.get_draft(app) if app.mode in WORKFLOW_MODES else None
    return _json({"data": dsl.export_yaml(app, q.include_secret),
                  "draft_hash": drafts.content_hash(draft) if draft is not None else None})


@bearer
def dependency_check(request, ctx: BearerContext, app_id):
    from apps.workflows import dsl

    app = app_of(ctx, app_id)
    return _json({"leaked_dependencies": dsl.check_dependencies(app).get("leaked_dependencies") or [], "hints": []})


def _nodes(graph: dict) -> dict[str, dict]:
    return {n.get("id"): n for n in graph.get("nodes") or [] if n.get("id")}


def _edge_names(graph: dict) -> set[str]:
    return {f"{e.get('source')} → {e.get('target')} ({e.get('sourceHandle') or 'source'})" for e in graph.get("edges") or []}


def _node_brief(node: dict, changed: list | None = None) -> dict:
    data = node.get("data") or {}
    return {"id": node.get("id"), "title": data.get("title"), "type": data.get("type"), "fields": changed or []}


def release_changes(draft: Workflow, published: Workflow | None) -> dict:
    """What publishing the draft would change against the published version."""
    graph = json.loads(draft.graph or "{}")
    before = json.loads(published.graph or "{}") if published else {}
    now_nodes, old_nodes = _nodes(graph), _nodes(before)
    changed = []
    for node_id in sorted(set(now_nodes) & set(old_nodes)):
        new_data, old_data = now_nodes[node_id].get("data") or {}, old_nodes[node_id].get("data") or {}
        keys = sorted(k for k in set(new_data) | set(old_data) if new_data.get(k) != old_data.get(k))
        if keys:
            changed.append(_node_brief(now_nodes[node_id], keys))
    env_now = {i.get("name") for i in wvars.environment_variables(draft)}
    env_old = {i.get("name") for i in wvars.environment_variables(published)} if published else set()
    features_now = json.loads(draft.features or "{}")
    features_old = json.loads(published.features or "{}") if published else features_now
    return {"published": published is not None,
            "nodes_added": [_node_brief(now_nodes[i]) for i in sorted(set(now_nodes) - set(old_nodes))],
            "nodes_removed": [_node_brief(old_nodes[i]) for i in sorted(set(old_nodes) - set(now_nodes))],
            "nodes_changed": changed,
            "edges_added": sorted(_edge_names(graph) - _edge_names(before)),
            "edges_removed": sorted(_edge_names(before) - _edge_names(graph)),
            "env_added": sorted(env_now - env_old), "env_removed": sorted(env_old - env_now),
            "features_changed": features_now != features_old}


def _tested(app: App, draft: Workflow) -> bool:
    """A draft run that succeeded since the draft was last saved."""
    return WorkflowRun.objects.filter(app_id=app.id, version="draft", triggered_from="debugging", status="succeeded",
                                      created_at__gte=draft.updated_at).exists()


@bearer
def release_check(request, ctx: BearerContext, app_id):
    app = _workflow_app(ctx, app_id)
    draft = _draft(app)
    tested = _tested(app, draft)
    checks = [{"name": "draft_valid", "passed": True, "detail": "No issues"},
              {"name": "tested", "passed": tested,
               "detail": "A draft test passed on the current draft" if tested else "No passing draft test on the current draft"}]
    hints = [] if tested else [{"op": f"test.console_app.{op_suffix(app.mode)}", "summary": "Run the draft on the acceptance cases",
                                "input": {"app_id": str(app.id)}, "form": None}]
    return _json({"ready": all(c["passed"] for c in checks), "checks": checks, "issues": [],
                  "changes": release_changes(draft, drafts.get_published(app)),
                  "state": {"service_api_enabled": app.enable_api, "webapp_enabled": app.enable_site}, "hints": hints})


# ------------------------------------------------------------------------------------- versions


class VersionsQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    named_only: bool = False


@bearer
def versions(request, ctx: BearerContext, app_id):
    q, error = _validated(VersionsQuery, query_dict(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id)
    rows = Workflow.objects.filter(app_id=app.id, tenant_id=app.tenant_id).exclude(version="draft")
    if q.named_only:
        rows = rows.exclude(marked_name="")
    ordered = sorted(rows, key=lambda r: (r.created_at, r.version), reverse=True)
    start = (q.page - 1) * q.limit
    page = ordered[start : start + q.limit]
    more = len(ordered) > start + q.limit
    data = [{"id": str(r.id), "marked_name": r.marked_name, "marked_comment": r.marked_comment, "created_at": epoch(r.created_at),
             "created_by": str(r.created_by) if r.created_by else None, "current": str(app.workflow_id) == str(r.id)} for r in page]
    hints = [{"op": "get.console_app.version", "summary": "Next page", "input": {"app_id": str(app.id), "page": q.page + 1,
                                                                                  "limit": q.limit}, "form": None}] if more else []
    return _json({"data": data, "page": q.page, "limit": q.limit, "has_more": more, "hints": hints})


class PublishPayload(BaseModel):
    marked_name: str = Field(default="", max_length=20)
    marked_comment: str = Field(default="", max_length=100)


@bearer
def publish(request, ctx: BearerContext, app_id):
    payload, error = _validated(PublishPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id)
    _draft(app)
    version = drafts.publish(app, ctx.account.id, payload.marked_name, payload.marked_comment)
    warning = drafts.skipped_branch_warning(json.loads(version.graph or "{}"))
    return _json({"version_id": str(version.id), "created_at": epoch(version.created_at), "warning": warning or None})


@bearer
def version_restore(request, ctx: BearerContext, app_id, version_id):
    app = _workflow_app(ctx, app_id)
    try:
        version = Workflow.objects.filter(id=uuid.UUID(str(version_id)), app_id=app.id).exclude(version="draft").first()
    except ValueError:
        version = None
    if version is None:
        raise ApiError(404, "version_not_found", "No version with this id exists for this app.")
    draft = drafts.restore(app, ctx.account.id, version)
    return _json({"result": "success", "draft_hash": drafts.content_hash(draft)})


# ------------------------------------------------------------------------------------- files


@bearer
def upload_file(request, ctx: BearerContext, app_id):
    from apps.files import services as files

    app = app_of(ctx, app_id)
    upload = request.FILES.get("file")
    if upload is None:
        return _json({"code": "invalid_param", "message": "Request validation failed",
                      "details": [{"loc": ["file"], "msg": "Field required", "type": "missing"}], "status": 422}, status=422)
    row = files.save_upload(_console(ctx, app.tenant_id), upload.name, upload.read(), upload.content_type)
    return _json(files.upload_dict(row), status=201)


# ------------------------------------------------------------------------------------- runs


class WorkflowRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict
    files: dict | None = None
    attachments: list | None = None
    workspace_id: str | None = None
    workflow_id: str | None = None


class DraftWorkflowRunPayload(WorkflowRunPayload):
    workflow_id: None = Field(default=None, exclude=True)


class ChatRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    inputs: dict = Field(default_factory=dict)
    conversation_id: str | None = None
    auto_generate_name: bool = True
    files: dict | None = None
    attachments: list | None = None
    workspace_id: str | None = None
    workflow_id: str | None = None


class NodeRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict
    files: dict | None = None
    query: str = ""


def _spec(ctx: BearerContext, app: App, workflow: Workflow, inputs: dict, **extra) -> runner.RunSpec:
    return runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=workflow, inputs=inputs or {}, files=[],
                          account_id=str(ctx.account.id), user_ref=str(ctx.account.id), **extra)


def _published(app: App, workflow_id: str | None) -> Workflow:
    if workflow_id:
        row = Workflow.objects.filter(id=workflow_id, app_id=app.id).exclude(version="draft").first()
        if row is None:
            raise ApiError(404, "version_not_found", "No version with this id exists for this app.")
        return row
    published = drafts.get_published(app)
    if published is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    return published


@bearer
def draft_workflow_run(request, ctx: BearerContext, app_id):
    payload, error = _validated(DraftWorkflowRunPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id, "workflow")
    return execution.stream_in_worker(_spec(ctx, app, _draft(app), payload.inputs))


@bearer
def workflow_run(request, ctx: BearerContext, app_id):
    payload, error = _validated(WorkflowRunPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id, "workflow")
    spec = _spec(ctx, app, _published(app, payload.workflow_id), payload.inputs, invoke_from=CLI_INVOKE_FROM,
                 triggered_from=CLI_TRIGGERED_FROM, app_log_from=CLI_LOG_FROM)
    return execution.stream_in_worker(spec)


def _chat_run(ctx: BearerContext, app: App, workflow: Workflow, payload: ChatRunPayload, invoke_from: str, op: str, **extra):
    from apps.workflows.chat import ChatContext

    chat = ChatContext.start(app, workflow, account_id=str(ctx.account.id), query=payload.query, inputs=payload.inputs or {},
                             conversation_id=payload.conversation_id, parent_message_id=None, invoke_from=invoke_from)

    def hinted(event: dict) -> dict:
        # the end of the reply names the op that answers in the same conversation (zu)
        if event.get("event") != "message_end":
            return event
        hint = {"op": op, "summary": "Reply in this conversation",
                "input": {"app_id": str(app.id), "conversation_id": str(chat.conversation.id), "inputs": payload.inputs or {},
                          "query": None}}
        return {**event, "hints": [hint]}

    return execution.stream_in_worker(_spec(ctx, app, workflow, payload.inputs or {}, chat=chat, invoke_from=invoke_from, **extra),
                                      edit=hinted)


@bearer
def draft_chat_run(request, ctx: BearerContext, app_id):
    payload, error = _validated(ChatRunPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id, "advanced-chat")
    return _chat_run(ctx, app, _draft(app), payload, "debugger", "test.console_app.advanced_chat")


@bearer
def chat_run(request, ctx: BearerContext, app_id):
    payload, error = _validated(ChatRunPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id, "advanced-chat")
    # a chat message keeps no workflow app log (zu runs:rows)
    return _chat_run(ctx, app, _published(app, payload.workflow_id), payload, CLI_INVOKE_FROM, "run.console_app.advanced_chat",
                     triggered_from=CLI_TRIGGERED_FROM)


class BasicRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict = Field(default_factory=dict)
    query: str = ""
    conversation_id: str | None = None
    auto_generate_name: bool = True
    files: dict | None = None
    attachments: list | None = None
    workspace_id: str | None = None


@bearer
def basic_app_run(request, ctx: BearerContext, app_id, mode):
    """chat:run and completion:run: the published model config of a chat or completion app, answered as a stream."""
    from apps.apps_runtime import generate as gen
    from apps.service_api.views import run_config

    app = app_of(ctx, app_id)
    _check_mode(app, mode)
    payload, error = _validated(BasicRunPayload, json_body(request))
    if error is not None:
        return error
    caller = gen.Caller(CLI_INVOKE_FROM, account_id=ctx.account.id)
    try:
        run = gen.Run(gen.Spec(app=app, config=run_config(app), caller=caller, query=payload.query, inputs=payload.inputs,
                               conversation_id=payload.conversation_id or None, auto_generate_name=payload.auto_generate_name))
        return gen.respond(run, "streaming")
    except ApiError as exc:
        raise bad_request(exc) from exc


def _graph_node(workflow: Workflow, node_id: str) -> bool:
    return any(n.get("id") == node_id for n in json.loads(workflow.graph or "{}").get("nodes") or [])


@bearer
def draft_node_run(request, ctx: BearerContext, app_id, mode, node_id):
    from apps.workflows import fields
    from apps.workflows.single_node import run_node

    payload, error = _validated(NodeRunPayload, json_body(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id, mode)
    draft = _draft(app)
    if not _graph_node(draft, node_id):
        raise ApiError(404, "node_not_found", "The draft has no node with this id.")
    inputs = dict(payload.inputs)
    try:
        row = run_node(_spec(ctx, app, draft, inputs), node_id, inputs)
    except ApiError as exc:
        raise bad_request(exc) from exc
    return _json(fields.node_execution(row, graph=json.loads(draft.graph)))


# ------------------------------------------------------------------------------------- run logs


class RunListQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    last_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
    status: str | None = None
    triggered_from: Literal["debugging", "app-run"] = "debugging"


@bearer
def run_list(request, ctx: BearerContext, app_id):
    from apps.workflows import fields

    q, error = _validated(RunListQuery, query_dict(request))
    if error is not None:
        return error
    app = _workflow_app(ctx, app_id)
    rows = WorkflowRun.objects.filter(tenant_id=app.tenant_id, app_id=app.id, triggered_from=q.triggered_from)
    if q.status:
        rows = rows.filter(status=q.status)
    rows = rows.order_by("-created_at")
    if q.last_id:
        last = WorkflowRun.objects.filter(id=q.last_id, app_id=app.id).first()
        if last is None:
            raise ApiError(404, "run_not_found", "No run with this id exists for this app.")
        rows = rows.filter(created_at__lt=last.created_at)
    page = list(rows[: q.limit + 1])
    more = len(page) > q.limit
    data = [fields.run_list_item(r) for r in page[: q.limit]]
    hints = [{"op": "get.run", "summary": "Next page", "input": {"app_id": str(app.id), "last_id": data[-1]["id"], "limit": q.limit},
              "form": None}] if more else []
    return _json({"data": data, "limit": q.limit, "has_more": more, "hints": hints})


def _run(app: App, run_id) -> WorkflowRun:
    try:
        run = WorkflowRun.objects.filter(id=uuid.UUID(str(run_id)), app_id=app.id, tenant_id=app.tenant_id).first()
    except ValueError:
        run = None
    if run is None:
        raise ApiError(404, "run_not_found", "No run with this id exists for this app.")
    return run


@bearer
def run_detail(request, ctx: BearerContext, app_id, run_id):
    from apps.workflows import fields

    app = _workflow_app(ctx, app_id)
    return _json(fields.run_detail(_run(app, run_id)))


@bearer
def run_nodes(request, ctx: BearerContext, app_id, run_id):
    from django.db.models import F

    from apps.workflows import fields

    app = _workflow_app(ctx, app_id)
    run = _run(app, run_id)
    graph = json.loads(run.graph or "{}")
    rows = WorkflowNodeExecution.objects.filter(workflow_run_id=run.id).order_by("index", F("finished_at").asc(nulls_last=True))
    cache: dict = {}
    return _json({"data": [fields.node_execution(r, listed=True, graph=graph, cache=cache) for r in rows]})


@bearer
def run_events(request, ctx: BearerContext, app_id, run_id):
    from apps.workflows import service_api

    app = _workflow_app(ctx, app_id)
    run = _run(app, run_id)
    return service_api.run_events(app, run.id, None)


@bearer
def run_stop(request, ctx: BearerContext, app_id, run_id):
    app = _workflow_app(ctx, app_id)
    run = _run(app, run_id)
    if run.status != "running":
        raise ApiError(409, "run_not_stoppable", "This run has already finished, or it started before runs recorded a stop id; "
                                                 "stop it from the console.")
    runner.request_stop(str(run.id))
    return _json({"result": "success"})


@bearer
def task_stop(request, ctx: BearerContext, app_id, task_id):
    """Stop a message's generation by its task id: apps that answer in messages only (a workflow run stops by its run)."""
    from apps.apps_runtime import generate as gen

    app = app_of(ctx, app_id)
    if app.mode == "workflow":
        raise mode_mismatch()
    if app.mode == "advanced-chat":
        runner.request_stop(str(task_id))
    else:
        gen.request_stop(str(task_id))
    return _json({"result": "success"})


FORM_NOT_FOUND = ("form_not_found", "No human-input form matches this token. It may be wrong, expired, or already submitted.")


@bearer
def run_form(request, ctx: BearerContext, app_id, form_token):
    """A paused run's human-input form of this app, by the token of one of its recipients."""
    from apps.human_input import views as human_input

    app = app_of(ctx, app_id)
    recipient = human_input._recipient(form_token)
    form = human_input._form_of(recipient)
    if form is None or str(form.app_id) != str(app.id) or form.status != "waiting":
        raise ApiError(404, *FORM_NOT_FOUND)
    if request.method == "GET":
        return _json({**human_input._definition(form), "expiration_time": epoch(form.expiration_time)})
    payload, error = _validated(human_input.SubmitPayload, json_body(request))
    if error is not None:
        return error
    try:
        human_input._submit_v1(form, recipient, payload, account_id=ctx.account.id)
    except ApiError as exc:
        raise bad_request(exc) from exc
    return _json({"result": "success"})


# ------------------------------------------------------------------------------------- DSL imports


class ImportCheckPayload(BaseModel):
    yaml_content: str
    app_id: str | None = None


class ImportPayload(BaseModel):
    mode: Literal["yaml-content", "yaml-url"]
    yaml_content: str | None = None
    yaml_url: str | None = None
    name: str | None = None
    description: str | None = None
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None
    app_id: str | None = None
    draft_hash: str | None = None


def _yaml(text: str) -> dict:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ApiError(400, "bad_request", f"Invalid YAML: {exc}") from exc
    return data if isinstance(data, dict) else {}


@bearer
def import_check(request, ctx: BearerContext, workspace_id):
    _workspace(ctx, workspace_id)
    payload, error = _validated(ImportCheckPayload, json_body(request))
    if error is not None:
        return error
    _yaml(payload.yaml_content)
    return _json({"valid": True, "issues": [], "hints": []})


def _import_answer(workspace_id: str, status: int, answer: dict) -> tuple[int, dict]:
    if answer.get("status") == "pending":
        answer["hints"] = [{"op": "confirm.console_app.dsl_import", "summary": "Confirm the pending import",
                            "input": {"workspace_id": workspace_id, "import_id": answer.get("id")}, "form": None}]
    elif status < 400:
        answer["hints"] = []
    return status, answer


@bearer
def app_import(request, ctx: BearerContext, workspace_id):
    from apps.workflows import dsl
    from apps.workflows.views import IMPORT_FIELDS

    found = _workspace(ctx, workspace_id)
    payload, error = _validated(ImportPayload, json_body(request))
    if error is not None:
        return error
    if payload.mode == "yaml-url":
        from apps.rag_pipeline.service import _fetch

        try:
            text = _fetch(payload.yaml_url or "")
        except Exception as exc:  # noqa: BLE001 - an unreachable URL is the caller's error
            raise ApiError(400, "bad_request", f"Error fetching YAML from URL: {exc}") from exc
    else:
        text = payload.yaml_content or ""
    overrides = {k: getattr(payload, k) for k in IMPORT_FIELDS if getattr(payload, k) is not None}
    status, answer = dsl.import_dsl(_console(ctx, found["id"]), text, overrides)
    status, answer = _import_answer(found["id"], status, answer)
    return _json(answer, status=status)


@bearer
def import_confirm(request, ctx: BearerContext, workspace_id, import_id):
    from apps.workflows import dsl

    found = _workspace(ctx, workspace_id)
    status, answer = dsl.confirm(_console(ctx, found["id"]), str(import_id))
    return _json(answer, status=status)


# How a run the CLI starts on a published app is kept (zu runs:rows): an "app-run" run, a workflow app log from "openapi",
# chat messages invoked from "openapi" (from_source "console", the caller being an account)
CLI_INVOKE_FROM = "openapi"
CLI_TRIGGERED_FROM = "app-run"
CLI_LOG_FROM = "openapi"
