"""Service API of RAG pipelines [Hợp đồng: /v1/datasets/<id>/pipeline/..., /v1/datasets/pipeline/file-upload,
payloads and answers of Dify 1.20.0]. A dataset API key authenticates; calls run as the workspace owner."""

import json

from django.http import StreamingHttpResponse
from pydantic import BaseModel

from apps.datasets.models import Dataset
from apps.datasets.service_api import dataset_api, in_scope
from apps.datasources import plugin as dp
from apps.workflows import drafts
from apps.workflows.models import Workflow
from core.errors import ApiError, not_found
from core.http import ok
from core.payload import body, query

from . import datasource_runtime, runs
from .models import Pipeline


def _dataset_pipeline(ctx, dataset_id) -> tuple[Dataset, Pipeline]:
    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=ctx.tenant.id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    in_scope(ctx, dataset)
    pipeline = Pipeline.objects.filter(id=dataset.pipeline_id).first() if dataset.pipeline_id else None
    if pipeline is None:
        raise not_found("Pipeline not found.")
    return dataset, pipeline


def _workflow(pipeline: Pipeline, published: bool) -> Workflow:
    if published:
        row = Workflow.objects.filter(id=pipeline.workflow_id).first() if pipeline.workflow_id else None
        if row is None:
            raise ApiError(400, "invalid_param", "Published workflow not found")
        return row
    return drafts.require_draft(pipeline)


class PluginsQuery(BaseModel):
    is_published: str = "true"


@dataset_api
def datasource_plugins(request, ctx, dataset_id):
    _dataset, pipeline = _dataset_pipeline(ctx, dataset_id)
    q = query(request, PluginsQuery)
    workflow = _workflow(pipeline, q.is_published.lower() != "false")
    graph = json.loads(workflow.graph or "{}")
    variables = runs.variables_of(workflow)
    out = []
    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        if data.get("type") != "datasource":
            continue
        credentials = []
        if data.get("provider_type") != "local_file":
            # each credential is read with the provider's declaration, as in the console lists (zb pipe:service-api)
            listed = dp.listed_credentials(ctx.tenant.id, data.get("plugin_id"), data.get("provider_name"))
            credentials = [{"id": c["id"], "name": c["name"], "type": c["type"], "is_default": c["is_default"]} for c in listed]
        out.append({"node_id": node.get("id"), "plugin_id": data.get("plugin_id"), "provider_name": data.get("provider_name"),
                    "datasource_type": data.get("provider_type"), "title": data.get("title"), "credentials": credentials,
                    "user_input_variables": [{"description": "", **v} for v in variables if v.get("belong_to_node_id") == node.get("id")]})
    return ok(out)


@dataset_api
def file_upload(request, ctx):
    from apps.files import services as file_services

    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    row = file_services.save_upload(ctx, upload.name, upload.read(), upload.content_type)
    return ok({"id": str(row.id), "name": row.name, "size": row.size, "extension": row.extension, "mime_type": row.mime_type,
               "created_by": str(row.created_by), "created_at": row.created_at.isoformat() if row.created_at else None}, status=201)


class NodeRunPayload(BaseModel):
    inputs: dict
    datasource_type: str
    is_published: bool
    credential_id: str | None = None


@dataset_api
def datasource_node_run(request, ctx, dataset_id, node_id):
    _dataset, pipeline = _dataset_pipeline(ctx, dataset_id)
    payload = body(request, NodeRunPayload)
    workflow = _workflow(pipeline, payload.is_published)
    graph = json.loads(workflow.graph or "{}")
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == node_id and (n.get("data") or {}).get("type") == "datasource"), None)
    events = datasource_runtime.run_stream(ctx.tenant.id, ctx.account.id, node, payload.datasource_type, payload.inputs,
                                           payload.credential_id)
    return StreamingHttpResponse(events, content_type="text/event-stream; charset=utf-8")


class PipelineRunApiEntity(BaseModel):
    inputs: dict
    datasource_type: str
    datasource_info_list: list[dict]
    start_node_id: str
    is_published: bool
    response_mode: str


@dataset_api
def pipeline_run(request, ctx, dataset_id):
    _dataset, pipeline = _dataset_pipeline(ctx, dataset_id)
    payload = body(request, PipelineRunApiEntity, style="pydantic")
    data = payload.model_dump()
    if payload.is_published:
        return runs.published_run(ctx.tenant.id, ctx.account.id, pipeline, {**data, "is_preview": False}, invoke_from="published",
                                  api_request=True)
    workflow = drafts.require_draft(pipeline)
    return runs.test_run(ctx.tenant.id, ctx.account.id, pipeline, workflow, data, streaming=payload.response_mode == "streaming")
