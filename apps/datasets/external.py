"""External knowledge APIs and external datasets (console) [Hợp đồng: /console/api/datasets/external...].

An external knowledge API is an endpoint plus key; Dify checks it when it is saved by posting an
empty retrieval request ({"knowledge_id": "", "query": "", "retrieval_setting": {"top_k": 1,
"score_threshold": 0.0}}) to <endpoint>/retrieval through the SSRF proxy.
"""

import json
from typing import Annotated

import httpx
from django.conf import settings
from django.db import transaction
from pydantic import BaseModel, StringConstraints

from core.errors import ApiError, bad_request, not_found
from core.http import console, no_content, ok
from core.payload import body, query
from core.timefmt import iso_seconds, utcnow_seconds

from . import fields, services
from .models import Dataset, DatasetQuery, ExternalKnowledgeApi, ExternalKnowledgeBinding
from .views import PageQuery, editable_dataset, paginate, require_dataset_editor

PROBE = {"knowledge_id": "", "query": "", "retrieval_setting": {"top_k": 1, "score_threshold": 0.0}}


def _client() -> httpx.Client:
    proxy = settings.SSRF_PROXY_HTTP_URL or None
    return httpx.Client(proxy=proxy, timeout=settings.SSRF_DEFAULT_TIME_OUT if hasattr(settings, "SSRF_DEFAULT_TIME_OUT") else 5)


def call_retrieval(settings_: dict, payload: dict) -> httpx.Response:
    endpoint = settings_.get("endpoint", "").rstrip("/")
    with _client() as client:
        return client.post(
            f"{endpoint}/retrieval",
            json=payload,
            headers={"Authorization": f"Bearer {settings_.get('api_key', '')}", "Content-Type": "application/json"},
        )


def check_endpoint(settings_: dict) -> None:
    endpoint = settings_.get("endpoint") or ""
    if not endpoint.startswith(("http://", "https://")):
        raise bad_request("invalid_param", "endpoint must start with http:// or https://")
    try:
        resp = call_retrieval(settings_, PROBE)
    except httpx.HTTPError as exc:
        raise bad_request("invalid_param", f"failed to connect to the endpoint: {endpoint.rstrip('/')}/retrieval") from exc
    if resp.status_code == 404:
        raise bad_request("invalid_param", f"Not Found: failed to connect to the endpoint: {endpoint.rstrip('/')}/retrieval")
    if resp.status_code == 403:
        raise bad_request("invalid_param", "Forbidden: Authorization failed with the provided api_key")
    if resp.status_code >= 400:
        raise bad_request("invalid_param", f"failed to connect to the endpoint: {endpoint.rstrip('/')}/retrieval")


def api_dict(api: ExternalKnowledgeApi) -> dict:
    datasets = []
    for binding in ExternalKnowledgeBinding.objects.filter(external_knowledge_api_id=api.id).order_by("created_at"):
        dataset = Dataset.objects.filter(id=binding.dataset_id).first()
        if dataset:
            datasets.append({"id": str(dataset.id), "name": dataset.name})
    return {"id": str(api.id), "tenant_id": str(api.tenant_id), "name": api.name, "description": api.description,
            "settings": json.loads(api.settings) if api.settings else None, "dataset_bindings": datasets, "created_by": str(api.created_by),
            "created_at": iso_seconds(api.created_at)}


def _api(ctx, api_id) -> ExternalKnowledgeApi:
    api = ExternalKnowledgeApi.objects.filter(id=api_id, tenant_id=ctx.tenant.id).first()
    if api is None:
        raise not_found("API template not found.")
    return api


class ApiPayload(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    description: str = ""
    settings: dict


class ApiListQuery(PageQuery):
    keyword: str | None = None


@console
def api_list(request, ctx):
    params = query(request, ApiListQuery)
    rows = ExternalKnowledgeApi.objects.filter(tenant_id=ctx.tenant.id)
    if params.keyword:
        rows = rows.filter(name__icontains=params.keyword)
    return ok(paginate(rows.order_by("-created_at", "-id"), params.page, params.limit, api_dict))


@console
def api_create(request, ctx):
    payload = body(request, ApiPayload)
    require_dataset_editor(ctx)
    check_endpoint(payload.settings)
    api = ExternalKnowledgeApi.objects.create(
        tenant_id=ctx.tenant.id,
        name=payload.name,
        description="",  # Dify 1.20.0 keeps no description on create (flow o)
        settings=json.dumps(payload.settings, ensure_ascii=False),
        created_by=ctx.account.id,
        updated_by=ctx.account.id,
    )
    return ok(api_dict(api), status=201)


@console
def api_get(request, ctx, external_knowledge_api_id):
    return ok(api_dict(_api(ctx, external_knowledge_api_id)))


@console
def api_update(request, ctx, external_knowledge_api_id):
    payload = body(request, ApiPayload)
    require_dataset_editor(ctx)
    api = _api(ctx, external_knowledge_api_id)
    check_endpoint(payload.settings)
    api.name = payload.name
    api.settings = json.dumps(payload.settings, ensure_ascii=False)
    api.updated_by, api.updated_at = ctx.account.id, utcnow_seconds()
    api.save()
    return ok(api_dict(api))


@console
def api_delete(request, ctx, external_knowledge_api_id):
    require_dataset_editor(ctx)
    api = _api(ctx, external_knowledge_api_id)
    api.delete()
    return no_content()


@console
def api_use_check(request, ctx, external_knowledge_api_id):
    api = _api(ctx, external_knowledge_api_id)
    count = ExternalKnowledgeBinding.objects.filter(external_knowledge_api_id=api.id).count()
    return ok({"is_using": count > 0, "count": count})


class ExternalDatasetPayload(BaseModel):
    external_knowledge_api_id: str
    external_knowledge_id: str
    name: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    description: str = ""
    external_retrieval_model: dict | None = None


@console
def external_dataset_create(request, ctx):
    payload = body(request, ExternalDatasetPayload)
    require_dataset_editor(ctx)
    api = _api(ctx, payload.external_knowledge_api_id)
    if services.name_taken(ctx.tenant.id, payload.name):
        raise ApiError(409, "dataset_name_duplicate", "The dataset name already exists. Please modify your dataset name.")
    with transaction.atomic():
        dataset = Dataset.objects.create(
            tenant_id=ctx.tenant.id,
            name=payload.name,
            description=payload.description,
            provider="external",
            created_by=ctx.account.id,
            updated_by=None,  # flow o: null until the dataset is edited
            maintainer=ctx.account.id,
            retrieval_model=payload.external_retrieval_model,
            embedding_model=None,
            embedding_model_provider=None,
        )
        ExternalKnowledgeBinding.objects.create(
            tenant_id=ctx.tenant.id,
            external_knowledge_api_id=api.id,
            dataset_id=dataset.id,
            external_knowledge_id=payload.external_knowledge_id,
            created_by=ctx.account.id,
        )
    out = fields.dataset_dict(dataset)
    out.pop("partial_member_list")  # absent from this answer (flow o)
    return ok(out, status=201)


class ExternalHitPayload(BaseModel):
    query: Annotated[str, StringConstraints(max_length=250)] = ""
    external_retrieval_model: dict | None = None
    metadata_filtering_conditions: dict | None = None


@console
def external_hit_testing(request, ctx, dataset_id):
    payload = body(request, ExternalHitPayload, style="pydantic")
    dataset = editable_dataset(ctx, dataset_id)
    return ok(external_retrieve(ctx, dataset, payload.query, payload.external_retrieval_model, payload.metadata_filtering_conditions))


SERVER_ERROR = ApiError(500, "internal_server_error", "The server encountered an internal error and was unable to complete your request. "
                        "Either the server is overloaded or there is an error in the application.")


def external_retrieve(ctx, dataset: Dataset, query_text: str, retrieval: dict | None, conditions: dict | None) -> dict:
    binding = ExternalKnowledgeBinding.objects.filter(dataset_id=dataset.id).first()
    api = ExternalKnowledgeApi.objects.filter(id=binding.external_knowledge_api_id).first() if binding else None
    if binding is None or api is None:
        raise SERVER_ERROR
    # Only the request's settings are sent; without them top_k is null and the external side decides
    # (flow o: the dataset's own top_k 2 is not used).
    stored = retrieval or {}
    setting = {
        "top_k": stored.get("top_k"),
        "score_threshold": stored.get("score_threshold", 0.0) if stored.get("score_threshold_enabled") else 0.0,
    }
    request_body = {"knowledge_id": binding.external_knowledge_id, "query": query_text, "retrieval_setting": setting}
    if conditions:
        request_body["metadata_condition"] = conditions
    resp = call_retrieval(json.loads(api.settings or "{}"), request_body)
    if resp.status_code != 200:
        # The service refused (an id it does not know answers 404): the test fails with a server error and the
        # question is not kept, as Dify answers it.
        raise SERVER_ERROR
    records = resp.json().get("records")
    DatasetQuery.objects.create(
        dataset_id=dataset.id, content=query_text, source="hit_testing", created_by_role="account", created_by=ctx.account.id
    )
    out = [
        {"content": r.get("content"), "title": r.get("title"), "score": r.get("score"), "metadata": r.get("metadata")}
        for r in records or []
    ]
    return {"query": {"content": query_text}, "records": out}
