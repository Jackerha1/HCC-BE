"""Console routes of RAG pipelines [Hợp đồng: /console/api/rag/... paths, payloads, answers and error
texts of Dify 1.20.0]. Routes shared with workflow apps (runs, versions, draft variables, single-node
and container runs) reuse the workflow views with the pipeline in place of the app."""

import json

import yaml
from django.conf import settings
from django.http import StreamingHttpResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.accounts.models import Account
from apps.workflows import drafts, fields
from apps.workflows import views as wf
from apps.workflows.models import Workflow, WorkflowNodeExecution, WorkflowRun
from core.errors import ApiError, not_found
from core.http import console, no_content, ok
from core.payload import body, query
from core.timefmt import epoch, utcnow_seconds

from . import datasource_runtime, runs, service, templates
from .models import PipelineCustomizedTemplate, PipelineRecommendedPlugin

FORBIDDEN = ("You don't have the permission to access the requested resource. It is either read-protected or not readable by the "
             "server.")


def as_pipeline(view):
    """A workflow view run for a pipeline (its id in place of the app id)."""

    def handler(request, pipeline_id, **kwargs):
        token = wf.PIPELINE_ROUTE.set(True)
        try:
            return view(request, app_id=pipeline_id, **kwargs)
        finally:
            wf.PIPELINE_ROUTE.reset(token)

    return handler


# ============================================================================ templates


class TemplateQuery(BaseModel):
    type: str = "built-in"
    language: str = "en-US"


def _customized_item(row: PipelineCustomizedTemplate) -> dict:
    return {"id": str(row.id), "name": row.name, "icon": {"icon_url": None, **(row.icon or {})}, "description": row.description,
            "position": row.position, "chunk_structure": row.chunk_structure, "copyright": None, "privacy_policy": None}


def _built_in_rows() -> list[dict]:
    from .models import PipelineBuiltInTemplate

    if settings.HOSTED_FETCH_PIPELINE_TEMPLATES_MODE == "database":
        return [{"id": str(r.id), "name": r.name, "icon": r.icon, "description": r.description, "position": r.position,
                 "chunk_structure": r.chunk_structure, "copyright": r.copyright, "privacy_policy": r.privacy_policy}
                for r in PipelineBuiltInTemplate.objects.order_by("position")]
    return templates.listing()


@console
def template_list(request, ctx):
    q = query(request, TemplateQuery)
    if q.type == "customized":
        rows = PipelineCustomizedTemplate.objects.filter(tenant_id=ctx.tenant.id, language=q.language).order_by("position", "-created_at")
        return ok({"pipeline_templates": [_customized_item(r) for r in rows]})
    return ok({"pipeline_templates": _built_in_rows()})


def _customized(ctx, template_id) -> PipelineCustomizedTemplate | None:
    try:
        return PipelineCustomizedTemplate.objects.filter(id=template_id, tenant_id=ctx.tenant.id).first()
    except Exception:  # noqa: BLE001 - not a uuid
        return None


@console
def template_detail(request, ctx, template_id):
    q = query(request, TemplateQuery)
    missing = ApiError(404, "not_found", "Pipeline template not found from upstream service.")
    if q.type == "customized":
        row = _customized(ctx, template_id)
        if row is None:
            raise missing
        doc = yaml.safe_load(row.yaml_content) or {}
        creator = Account.objects.filter(id=row.created_by).values_list("name", flat=True).first()
        return ok({"id": str(row.id), "name": row.name, "icon_info": {"icon_url": None, **(row.icon or {})}, "description": row.description,
                   "chunk_structure": row.chunk_structure, "export_data": row.yaml_content,
                   "graph": ((doc.get("workflow") or {}).get("graph") or {}), "created_by": creator})
    found = templates.detail(str(template_id))
    if found is None:
        raise missing
    return ok(found)


class TemplatePatch(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""
    icon_info: dict | None = None


@console
def customized_template(request, ctx, template_id):
    row = _customized(ctx, template_id)
    if request.method == "PATCH":
        payload = body(request, TemplatePatch)
        if row is None:
            raise ApiError(400, "invalid_param", "Customized pipeline template not found.")
        row.name, row.description = payload.name, payload.description
        if payload.icon_info is not None:
            row.icon = payload.icon_info
        row.updated_by, row.updated_at = ctx.account.id, utcnow_seconds()
        row.save()
        return no_content()
    if request.method == "DELETE":
        if row is None:
            raise ApiError(400, "invalid_param", "Customized pipeline template not found.")
        row.delete()
        return no_content()
    if row is None:
        raise not_found("Customized pipeline template not found.")
    return ok({"data": row.yaml_content})


@console
def customized_publish(request, ctx, pipeline_id):
    raise ApiError(403, "forbidden", FORBIDDEN)  # knowledge_pipeline.publish_enabled is off on this edition


# ============================================================================ knowledge bases


class DslPayload(BaseModel):
    yaml_content: str


@console
def dataset_from_dsl(request, ctx):
    payload = body(request, DslPayload)
    _status, answer = service.import_dsl(ctx.tenant.id, ctx.account.id, mode="yaml-content", yaml_content=payload.yaml_content,
                                         create_dataset=True)
    return ok(answer, status=201)


@console
def empty_dataset(request, ctx):
    dataset = service.create_empty(ctx.tenant.id, ctx.account.id)
    return ok(service.dataset_answer(dataset, with_permissions=False), status=201)


class ImportPayload(BaseModel):
    mode: str
    yaml_content: str | None = None
    yaml_url: str | None = None
    pipeline_id: str | None = None


@console
def imports(request, ctx):
    payload = body(request, ImportPayload)
    # without a pipeline the DSL makes a new knowledge base around it (the console's "import from DSL")
    status, answer = service.import_dsl(ctx.tenant.id, ctx.account.id, mode=payload.mode, yaml_content=payload.yaml_content,
                                        yaml_url=payload.yaml_url, pipeline_id=payload.pipeline_id,
                                        create_dataset=not payload.pipeline_id)
    return ok(answer, status=status)


@console
def import_confirm(request, ctx, import_id):
    status, answer = service.confirm_import(ctx.tenant.id, ctx.account.id, str(import_id))
    return ok(answer, status=status)


@console
def check_dependencies(request, ctx, pipeline_id):
    return ok(service.check_dependencies(service.pipeline_of(ctx.tenant.id, pipeline_id)))


class ExportQuery(BaseModel):
    include_secret: str = "false"


@console
def export(request, ctx, pipeline_id):
    pipeline = service.pipeline_of(ctx.tenant.id, pipeline_id)
    q = query(request, ExportQuery)
    return ok({"data": service.export_dsl(pipeline, q.include_secret.lower() == "true")})


@console
def datasource_plugins(request, ctx):
    from apps.datasources import plugin as dp
    from apps.plugins.entities import i18n4_deep

    out = [dp.LOCAL_FILE_PROVIDER]
    for item in dp.installed(ctx.tenant.id):
        plugin_id, name = item.get("plugin_id"), item.get("provider")
        full = f"{plugin_id}/{name}"
        declaration = resolve_schema_refs(i18n4_deep(dp.declaration_of(item)))  # texts in the four languages (zb pipe:parameters)
        identity = declaration.get("identity") or {}
        declaration["identity"] = {**identity, "name": full, "icon": dp.icon_url(ctx.tenant.id, identity.get("icon"))}
        # each datasource names its provider, its parameters always have options and a placeholder
        for source in declaration.get("datasources") or []:
            source["identity"] = {**(source.get("identity") or {}), "provider": full}
            source["parameters"] = [{**p, "options": p.get("options") or [], "placeholder": p.get("placeholder")}
                                    for p in source.get("parameters") or []]
        # authorized: the provider's credential can be read (one daemon call per provider with credentials)
        rows = dp.credential_rows(ctx.tenant.id, plugin_id, name)
        authorized = rows.exists() and dp.default_credential(ctx.tenant.id, plugin_id, name) != {}
        out.append({"provider": name, "plugin_unique_identifier": item.get("plugin_unique_identifier"), "plugin_id": plugin_id,
                    "is_authorized": authorized, "declaration": declaration})
    return ok(out)


# Schemas plugin declarations refer to by URL, as Dify shows them resolved (zb pipe:parameters, online drive file)
SCHEMA_REFS = {
    "https://dify.ai/schemas/v1/file.json": {
        "description": "Schema for file objects (v1)", "title": "File", "type": "object", "required": ["name"],
        "properties": {"extension": {"description": "file extension", "type": "string"},
                       "mime_type": {"description": "file mime type", "type": "string"},
                       "name": {"description": "file name", "type": "string"},
                       "related_id": {"description": "file related id", "type": "string"},
                       "size": {"description": "file size", "type": "number"},
                       "transfer_method": {"description": "file transfer method", "type": "string"},
                       "type": {"description": "file type", "type": "string"},
                       "url": {"description": "file url", "type": "string"}}},
}


def resolve_schema_refs(value):
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref in SCHEMA_REFS:
            return {**{k: resolve_schema_refs(v) for k, v in value.items() if k != "$ref"}, **SCHEMA_REFS[ref]}
        return {k: resolve_schema_refs(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_schema_refs(v) for v in value]
    return value


@console
def recommended_plugins(request, ctx):
    rows = PipelineRecommendedPlugin.objects.filter(active=True).order_by("position")
    return ok({"installed_recommended_plugins": [], "uninstalled_recommended_plugins": [
        {"plugin_id": r.plugin_id, "provider_name": r.provider_name, "type": r.type} for r in rows]})


@console
def transform(request, ctx, dataset_id):
    from . import transform as tr

    return ok(tr.transform(ctx, dataset_id))


# ============================================================================ draft


class PipelineDraftPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    graph: dict
    features: dict = {}
    hash: str | None = None
    environment_variables: list[dict] = []
    conversation_variables: list[dict] = []
    rag_pipeline_variables: list[dict] = []


def _pipeline(ctx, pipeline_id):
    return service.pipeline_of(ctx.tenant.id, pipeline_id)


@console
def draft(request, ctx, pipeline_id):
    pipeline = _pipeline(ctx, pipeline_id)
    if request.method == "GET":
        return ok(drafts.detail(drafts.require_draft(pipeline)))
    payload = body(request, PipelineDraftPayload)
    row = drafts.save_draft(pipeline, ctx.account.id, graph=payload.graph, features=payload.features,
                            conversation_variables=payload.conversation_variables, hash_=payload.hash,
                            environment_variables=payload.environment_variables)
    row.rag_pipeline_variables = json.dumps(service.normalized_variables(payload.rag_pipeline_variables), ensure_ascii=False)
    row.save(update_fields=["rag_pipeline_variables"])
    return ok({"result": "success", "hash": drafts.graph_hash(payload.graph), "updated_at": epoch(row.updated_at)})


class NodeQuery(BaseModel):
    node_id: str


def _workflow(pipeline, published: bool) -> Workflow:
    if published:
        row = Workflow.objects.filter(id=pipeline.workflow_id).first() if pipeline.workflow_id else None
        if row is None:
            raise ApiError(400, "invalid_param", "Published workflow not found")
        return row
    return drafts.require_draft(pipeline)


def _parameters(request, ctx, pipeline_id, published: bool, pre: bool):
    q = query(request, NodeQuery)
    pipeline = _pipeline(ctx, pipeline_id)
    workflow = _workflow(pipeline, published)
    variables = runs.variables_of(workflow)
    if pre:
        graph = json.loads(workflow.graph or "{}")
        node = next((n for n in graph.get("nodes") or [] if n.get("id") == q.node_id and (n.get("data") or {}).get("type") == "datasource"),
                    None)
        if node is None:
            raise ApiError(400, "invalid_param", "Datasource node data not found")
        return ok({"variables": [v for v in variables if v.get("belong_to_node_id") == q.node_id]})
    return ok({"variables": [v for v in variables if v.get("belong_to_node_id") == "shared"]})


@console
def draft_pre_parameters(request, ctx, pipeline_id):
    return _parameters(request, ctx, pipeline_id, False, True)


@console
def draft_parameters(request, ctx, pipeline_id):
    return _parameters(request, ctx, pipeline_id, False, False)


@console
def published_pre_parameters(request, ctx, pipeline_id):
    return _parameters(request, ctx, pipeline_id, True, True)


@console
def published_parameters(request, ctx, pipeline_id):
    return _parameters(request, ctx, pipeline_id, True, False)


# ============================================================================ runs


class RunPayload(BaseModel):
    inputs: dict
    datasource_type: str
    datasource_info_list: list[dict]
    start_node_id: str
    is_preview: bool = False
    response_mode: str = "streaming"
    original_document_id: str | None = None


@console
def draft_run(request, ctx, pipeline_id):
    pipeline = _pipeline(ctx, pipeline_id)
    payload = body(request, RunPayload)
    workflow = drafts.require_draft(pipeline)
    return runs.test_run(ctx.tenant.id, ctx.account.id, pipeline, workflow, payload.model_dump(), streaming=True)


@console
def published_run(request, ctx, pipeline_id):
    pipeline = _pipeline(ctx, pipeline_id)
    payload = body(request, RunPayload)
    return runs.published_run(ctx.tenant.id, ctx.account.id, pipeline, payload.model_dump())


class DatasourceRunPayload(BaseModel):
    inputs: dict
    datasource_type: str
    credential_id: str | None = None


def _node(workflow: Workflow, node_id: str) -> dict | None:
    graph = json.loads(workflow.graph or "{}")
    return next((n for n in graph.get("nodes") or [] if n.get("id") == node_id and (n.get("data") or {}).get("type") == "datasource"), None)


def _datasource_stream(ctx, pipeline_id, node_id, published: bool, request):
    pipeline = _pipeline(ctx, pipeline_id)
    payload = body(request, DatasourceRunPayload)
    workflow = _workflow(pipeline, published)
    events = datasource_runtime.run_stream(ctx.tenant.id, ctx.account.id, _node(workflow, node_id), payload.datasource_type,
                                           payload.inputs, payload.credential_id)
    return StreamingHttpResponse(events, content_type="text/event-stream; charset=utf-8")


@console
def draft_datasource_run(request, ctx, pipeline_id, node_id):
    return _datasource_stream(ctx, pipeline_id, node_id, False, request)


@console
def published_datasource_run(request, ctx, pipeline_id, node_id):
    return _datasource_stream(ctx, pipeline_id, node_id, True, request)


class PreviewPayload(BaseModel):
    inputs: dict
    datasource_type: str
    datasource_info: dict
    credential_id: str | None = None


@console
def published_datasource_preview(request, ctx, pipeline_id, node_id):
    from apps.workflows.runtime.pipeline_nodes import DatasourceNodeData

    pipeline = _pipeline(ctx, pipeline_id)
    payload = body(request, PreviewPayload)
    workflow = _workflow(pipeline, True)
    node = _node(workflow, node_id)
    if node is None:
        raise ApiError(400, "invalid_param", "Datasource node data not found")
    data = DatasourceNodeData.model_validate({**node["data"], "type": "datasource"})
    if payload.datasource_type != "online_document":
        from core.errors import internal_error

        raise internal_error()
    from apps.workflows.runtime.factory import RunServices

    services = RunServices(tenant_id=str(ctx.tenant.id), app_id=str(pipeline.id), user_id=str(ctx.account.id))
    source = payload.datasource_info
    # the preview asks the plugin for an empty page (page id, type and workspace all empty, zb pipe:published)
    # and fails with a server error
    info = {"page": {"page_id": "", "type": ""}, "workspace_id": "", "credential_id": payload.credential_id or source.get("credential_id")}
    try:
        outputs, _files = datasource_runtime.node_outputs(services, data, info)
    except RuntimeError as exc:
        from core.errors import internal_error

        raise internal_error() from exc
    return ok({node_id: outputs})


class InspectPayload(BaseModel):
    datasource_type: str
    datasource_info: dict
    start_node_id: str
    start_node_title: str
    credential_id: str | None = None


@console
def datasource_variables_inspect(request, ctx, pipeline_id):
    """Run the chosen datasource node alone (its outputs become draft variables) and answer the execution."""
    from apps.workflows.single_node import run_node

    pipeline = _pipeline(ctx, pipeline_id)
    payload = body(request, InspectPayload)
    workflow = drafts.require_draft(pipeline)
    spec = runs.spec_for(ctx.tenant.id, ctx.account.id, pipeline, workflow, inputs={}, datasource_type=payload.datasource_type,
                         info=payload.datasource_info, start_node_id=payload.start_node_id, invoke_from="debugger",
                         triggered_from="rag-pipeline-debugging")
    row = run_node(spec, payload.start_node_id, {})
    return ok(fields.node_execution(row, graph=json.loads(workflow.graph or "{}")))


class RunListQuery(BaseModel):
    last_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


@console
def workflow_runs(request, ctx, pipeline_id):
    pipeline = _pipeline(ctx, pipeline_id)
    q = query(request, RunListQuery)
    rows = WorkflowRun.objects.filter(tenant_id=pipeline.tenant_id, app_id=pipeline.id).order_by("-created_at")
    if q.last_id:
        last = WorkflowRun.objects.filter(id=q.last_id, app_id=pipeline.id).first()
        if last is None:
            raise not_found("Last workflow run not exists")
        rows = rows.filter(created_at__lt=last.created_at)
    page = list(rows[: q.limit + 1])
    return ok({"limit": q.limit, "has_more": len(page) > q.limit, "data": [fields.run_list_item(r) for r in page[: q.limit]]})


# ============================================================================ publish


@console
def publish(request, ctx, pipeline_id):
    pipeline = _pipeline(ctx, pipeline_id)
    if request.method == "GET":
        published = drafts.get_published(pipeline)
        return ok(drafts.detail(published) if published else None)
    version = service.publish(pipeline, ctx.account.id)
    return ok({"result": "success", "created_at": epoch(version.created_at)})


__all__ = ["as_pipeline", "WorkflowNodeExecution"]

