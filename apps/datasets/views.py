"""Console routes of knowledge bases: datasets, settings, estimate, init [Hợp đồng: /console/api/datasets...]."""

import json
import math
from typing import Annotated, Literal

from django.conf import settings
from django.db import transaction
from pydantic import BaseModel, Field, StringConstraints

from apps.applications.models import App, AppDatasetJoin
from apps.workspaces.models import TagBinding
from core.errors import ApiError, bad_request, forbidden, not_found
from core.http import console, no_content, ok
from core.payload import body, json_body, query
from core.timefmt import utcnow_seconds

from . import fields, services
from .models import (
    Dataset,
    DatasetAutoDisableLog,
    DatasetPermission,
    DatasetProcessRule,
    DatasetQuery,
    Document,
)

Name = Annotated[str, StringConstraints(min_length=1, max_length=40)]
DEFAULT_RULES = {
    "mode": "custom",
    "rules": {
        "pre_processing_rules": [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": False}],
        "segmentation": {"delimiter": "\n", "max_tokens": 1024, "chunk_overlap": 50},
    },
}


def paginate(rows, page: int, limit: int, render) -> dict:
    total = rows.count()
    items = list(rows[(page - 1) * limit : page * limit])
    return {"data": [render(r) for r in items], "has_more": page * limit < total, "limit": limit, "total": total, "page": page}


def editable_dataset(ctx, dataset_id) -> Dataset:
    dataset = services.dataset_or_404(ctx.tenant.id, dataset_id)
    services.check_permission(dataset, ctx)
    return dataset


def require_dataset_editor(ctx):
    if not ctx.is_dataset_editor:
        raise forbidden()


# ---------------------------------------------------------------------------------------- list, create


class ListQuery(BaseModel):
    page: int = 1
    limit: int = 20
    keyword: str | None = None
    include_all: bool = False


class CreatePayload(BaseModel):
    name: Name
    description: Annotated[str, StringConstraints(max_length=settings.DATASET_DESCRIPTION_MAX_LENGTH)] = ""
    indexing_technique: Literal["high_quality", "economy"] | None = None
    permission: Literal["only_me", "all_team_members", "partial_members"] | None = "only_me"
    provider: Literal["vendor", "external"] = "vendor"
    external_knowledge_api_id: str | None = None
    external_knowledge_id: str | None = None


@console
def dataset_list(request, ctx):
    params = query(request, ListQuery)
    rows = services.visible_datasets(ctx)
    ids = request.GET.getlist("ids")
    if ids:
        rows = rows.filter(id__in=ids)
    if params.keyword:
        rows = rows.filter(name__icontains=params.keyword)
    tag_ids = request.GET.getlist("tag_ids")
    if tag_ids:
        targets = TagBinding.objects.filter(tag_id__in=tag_ids, tenant_id=ctx.tenant.id).values_list("target_id", flat=True)
        rows = rows.filter(id__in=list(targets))
    rows = rows.order_by("-created_at", "-id")
    return ok(
        paginate(
            rows,
            params.page,
            params.limit,
            lambda d: fields.dataset_dict(d, embedding=fields.embedding_available(d), members=fields.partial_members(d), list_item=True),
        )
    )


@console
def dataset_create(request, ctx):
    payload = body(request, CreatePayload)
    require_dataset_editor(ctx)
    dataset = services.create_dataset(
        ctx.tenant.id,
        ctx.account.id,
        payload.name,
        description=payload.description,
        indexing_technique=payload.indexing_technique,
        permission=payload.permission or "only_me",
        provider=payload.provider,
    )
    return ok(fields.dataset_dict(dataset), status=201)


# ---------------------------------------------------------------------------------------- one dataset


@console
def dataset_get(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    if dataset.runtime_mode == "rag_pipeline" and not dataset.indexing_technique:
        # A pipeline knowledge base without index settings yet looks up the workspace's model providers
        # (Dify asks the daemon for its models and their plugins here, za empty:create).
        from apps.models import providers

        providers.catalog(str(ctx.tenant.id))
    return ok(fields.dataset_dict(dataset, embedding=fields.embedding_available(dataset)))


class UpdatePayload(BaseModel):
    name: Name | None = None
    description: Annotated[str, StringConstraints(max_length=settings.DATASET_DESCRIPTION_MAX_LENGTH)] | None = None
    indexing_technique: Literal["high_quality", "economy"] | None = None
    permission: Literal["only_me", "all_team_members", "partial_members"] | None = None
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    retrieval_model: dict | None = None
    partial_member_list: list[dict] | None = None
    external_retrieval_model: dict | None = None
    external_knowledge_id: str | None = None
    external_knowledge_api_id: str | None = None
    icon_info: dict | None = None
    keyword_number: int | None = None
    summary_index_setting: dict | None = None


SUMMARY_SETTING_KEYS = ("enable", "model_name", "model_provider_name", "summary_prompt")


@console
def dataset_update(request, ctx, dataset_id):
    payload = body(request, UpdatePayload)
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] and services.name_taken(ctx.tenant.id, data["name"], exclude=dataset.id):
        raise ApiError(409, "dataset_name_duplicate", "The dataset name already exists. Please modify your dataset name.")
    action = None
    for key in ("name", "description", "permission", "icon_info"):
        if key in data and data[key] is not None:
            setattr(dataset, key, data[key])
    if data.get("retrieval_model") is not None:
        dataset.retrieval_model = services.normalized_retrieval(data["retrieval_model"])
    if data.get("keyword_number") is not None:
        dataset.keyword_number = data["keyword_number"]
    if data.get("summary_index_setting") is not None:
        setting = data["summary_index_setting"]
        dataset.summary_index_setting = {k: setting[k] for k in SUMMARY_SETTING_KEYS if k in setting}
    technique = data.get("indexing_technique")
    model, provider = data.get("embedding_model"), data.get("embedding_model_provider")
    if (
        dataset.indexing_technique == "high_quality"
        and technique in (None, "high_quality")
        and model
        and provider
        and (model, provider) != (dataset.embedding_model, dataset.embedding_model_provider)
    ):
        # another embedding model for a high quality knowledge base: every chunk is embedded again with it
        dataset.embedding_model, dataset.embedding_model_provider = model, provider
        dataset.collection_binding_id = services.collection_binding(provider, model).id
        action = "update"
    elif technique and technique != dataset.indexing_technique:
        if technique == "high_quality":
            dataset.embedding_model = data.get("embedding_model")
            dataset.embedding_model_provider = data.get("embedding_model_provider")
            if dataset.embedding_model and dataset.embedding_model_provider:
                dataset.collection_binding_id = services.collection_binding(dataset.embedding_model_provider, dataset.embedding_model).id
            action = "add"
        else:
            action = "remove"
            dataset.embedding_model = dataset.embedding_model_provider = None
            dataset.collection_binding_id = None
        dataset.indexing_technique = technique
    if dataset.provider == "external":
        _update_external(ctx, dataset, data)
    dataset.updated_by, dataset.updated_at = ctx.account.id, utcnow_seconds()
    with transaction.atomic():
        dataset.save()
        if data.get("permission") == "partial_members" and payload.partial_member_list is not None:
            DatasetPermission.objects.filter(dataset_id=dataset.id).delete()
            for member in payload.partial_member_list:
                DatasetPermission.objects.create(dataset_id=dataset.id, account_id=member.get("user_id"), tenant_id=ctx.tenant.id)
        elif data.get("permission") in ("only_me", "all_team_members"):
            DatasetPermission.objects.filter(dataset_id=dataset.id).delete()
    if action:
        from .tasks import deal_dataset_vector_index_task

        transaction.on_commit(lambda: deal_dataset_vector_index_task.delay(str(dataset.id), action))
    return ok(fields.dataset_dict(dataset, members=fields.partial_members(dataset)))


def _update_external(ctx, dataset: Dataset, data: dict) -> None:
    from .models import ExternalKnowledgeBinding

    if data.get("external_retrieval_model") is not None:
        dataset.retrieval_model = data["external_retrieval_model"]
    binding = ExternalKnowledgeBinding.objects.filter(dataset_id=dataset.id).first()
    if binding and (data.get("external_knowledge_id") or data.get("external_knowledge_api_id")):
        binding.external_knowledge_id = data.get("external_knowledge_id") or binding.external_knowledge_id
        binding.external_knowledge_api_id = data.get("external_knowledge_api_id") or binding.external_knowledge_api_id
        binding.updated_at = utcnow_seconds()
        binding.save()


@console
def dataset_delete(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    if AppDatasetJoin.objects.filter(dataset_id=dataset.id).exists():
        raise ApiError(
            409, "dataset_in_use", "The dataset is being used by some apps. Please remove the dataset from the apps before deleting it."
        )
    from apps.workspaces.access_keys import drop_keys_scoped_to

    from .tasks import clean_dataset_task

    args = (
        str(dataset.id),
        str(dataset.tenant_id),
        dataset.indexing_technique,
        dataset.index_struct,
        str(dataset.collection_binding_id) if dataset.collection_binding_id else None,
        fields.doc_form_of(dataset),
    )
    with transaction.atomic():
        TagBinding.objects.filter(target_id=dataset.id).delete()
        DatasetPermission.objects.filter(dataset_id=dataset.id).delete()
        drop_keys_scoped_to(dataset.id)
        dataset.delete()
    if dataset.provider != "external":  # an external dataset leaves its binding and queries behind (Dify 1.20.0)
        transaction.on_commit(lambda: clean_dataset_task.delay(*args))
    return no_content()


@console
def dataset_use_check(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    return ok({"is_using": AppDatasetJoin.objects.filter(dataset_id=dataset.id).exists()})


@console
def dataset_related_apps(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    app_ids = AppDatasetJoin.objects.filter(dataset_id=dataset.id).values_list("app_id", flat=True)
    apps = [a for a in App.objects.filter(id__in=list(app_ids), tenant_id=ctx.tenant.id)]
    data = [
        {
            "id": str(a.id),
            "name": a.name,
            "mode": a.mode,
            "icon_type": a.icon_type,
            "icon": a.icon,
            "icon_background": a.icon_background,
            "icon_url": None,
        }
        for a in apps
    ]
    return ok({"data": data, "total": len(data)})


@console
def dataset_error_docs(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    docs = Document.objects.filter(dataset_id=dataset.id, indexing_status__in=["error", "paused"]).order_by("position")
    # Error documents carry no segment counts here (null), unlike the indexing-status routes.
    data = [{**fields.indexing_status_dict(d), "completed_segments": None, "total_segments": None} for d in docs]
    return ok({"data": data, "total": len(data)})


@console
def dataset_auto_disable_logs(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    ids = [str(i) for i in DatasetAutoDisableLog.objects.filter(dataset_id=dataset.id).values_list("document_id", flat=True)]
    return ok({"document_ids": ids, "count": len(ids)})


@console
def dataset_indexing_status(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    return ok({"data": [fields.indexing_status_dict(d) for d in Document.objects.filter(dataset_id=dataset.id)]})


@console
def dataset_permission_users(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    return ok({"data": [{"user_id": str(p.account_id)} for p in DatasetPermission.objects.filter(dataset_id=dataset.id)]})


class PageQuery(BaseModel):
    page: int = 1
    limit: int = 20


@console
def dataset_queries(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    params = query(request, PageQuery)
    rows = DatasetQuery.objects.filter(dataset_id=dataset.id).order_by("-created_at", "-id")
    from core.timefmt import epoch

    def render(q):
        return {
            "id": str(q.id),
            "queries": _query_items(q),
            "source": q.source,
            "source_app_id": str(q.source_app_id) if q.source_app_id else None,
            "created_by_role": q.created_by_role,
            "created_by": str(q.created_by),
            "created_at": epoch(q.created_at),
        }

    return ok(paginate(rows, params.page, params.limit, render))


def _query_items(q: DatasetQuery) -> list[dict]:
    import json

    try:
        items = json.loads(q.content)
    except ValueError:
        items = None
    if not isinstance(items, list):
        items = [{"content_type": "text_query", "content": q.content}]
    return [{"content": i.get("content"), "content_type": i.get("content_type"), "file_info": i.get("file_info")} for i in items]


class RetryPayload(BaseModel):
    document_ids: list[str]


@console
def dataset_retry(request, ctx, dataset_id):
    payload = body(request, RetryPayload)
    dataset = editable_dataset(ctx, dataset_id)
    from .tasks import retry_document_indexing_task

    documents = []
    for document_id in payload.document_ids:
        document = Document.objects.filter(id=document_id, dataset_id=dataset.id).first()
        if document is None:
            raise not_found("Document not found.")
        if document.indexing_status == "completed":
            continue  # a finished document is left as it is; Dify 1.20.0 answers 204 all the same (flow p)
        services.lock(f"document_{document.id}_is_retried")
        # Queued again; the last error stays until the new run ends (flow p).
        Document.objects.filter(id=document.id).update(indexing_status="waiting", is_paused=False)
        documents.append(str(document.id))
    transaction.on_commit(lambda: retry_document_indexing_task.delay(str(dataset.id), documents))
    return no_content()


@console
def dataset_api_status(request, ctx, dataset_id, status):
    dataset = editable_dataset(ctx, dataset_id)
    # Any status other than "enable" switches the Service API off (Dify 1.20.0, parity flow p).
    Dataset.objects.filter(id=dataset.id).update(enable_api=status == "enable", updated_by=ctx.account.id, updated_at=utcnow_seconds())
    return ok({"result": "success"})


# ---------------------------------------------------------------------------------------- settings


@console
def api_base_info(request, ctx):
    base = (settings.SERVICE_API_URL or "").rstrip("/") or request.build_absolute_uri("/").rstrip("/")
    return ok({"api_base_url": f"{base}/v1"})


RETRIEVAL_METHODS = ["semantic_search", "full_text_search", "hybrid_search"]


@console
def retrieval_setting(request, ctx, vector_type=None):
    return ok({"retrieval_method": RETRIEVAL_METHODS})


@console
def process_rule(request, ctx):
    document_id = request.GET.get("document_id")
    limits = {"indexing_max_segmentation_tokens_length": settings.INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH}
    if document_id:
        document = Document.objects.filter(id=document_id, tenant_id=ctx.tenant.id).first()
        if document is None:
            raise not_found("Document not found.")
        dataset = services.dataset_or_404(ctx.tenant.id, document.dataset_id)
        services.check_permission(dataset, ctx)
        rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first()
        if rule is not None:
            return ok({**fields.process_rule_full(rule), "limits": limits})
    rule = DatasetProcessRule(mode=DEFAULT_RULES["mode"])
    import json

    rule.rules = json.dumps(DEFAULT_RULES["rules"])
    return ok({**fields.process_rule_full(rule), "limits": limits})


@console
def built_in_metadata(request, ctx):
    return ok({"fields": [{"name": name, "type": kind} for name, kind in fields.BUILT_IN_FIELDS]})


# ---------------------------------------------------------------------------------------- estimate and init


class InfoList(BaseModel):
    data_source_type: Literal["upload_file", "notion_import", "website_crawl"]
    file_info_list: dict | None = None
    notion_info_list: list | None = None
    website_info_list: dict | None = None


class EstimatePayload(BaseModel):
    info_list: InfoList
    process_rule: dict
    indexing_technique: Literal["high_quality", "economy"]
    doc_form: str = "text_model"
    doc_language: str = "English"
    dataset_id: str | None = None


def _file_ids(info: InfoList) -> list[str]:
    return list((info.file_info_list or {}).get("file_ids") or [])


@console
def indexing_estimate(request, ctx):
    payload = body(request, EstimatePayload)
    if payload.info_list.data_source_type != "upload_file":
        raise bad_request("invalid_param", "Data source type not support")
    return ok(services.estimate(ctx.tenant.id, _file_ids(payload.info_list), payload.process_rule, payload.doc_form))


class DataSource(BaseModel):
    type: str
    info_list: InfoList


class InitPayload(BaseModel):
    data_source: DataSource
    indexing_technique: Literal["high_quality", "economy"]
    process_rule: dict = Field(default_factory=lambda: {"mode": "automatic"})
    doc_form: str = "text_model"
    doc_language: str = "English"
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    retrieval_model: dict | None = None


def _create_documents(ctx, dataset: Dataset, payload) -> dict:
    if payload.data_source.type == "website_crawl":
        services.adopt_first_documents(dataset, ctx.account.id, payload.indexing_technique, payload.embedding_model,
                                       payload.embedding_model_provider, payload.retrieval_model, payload.data_source.type)
        with transaction.atomic():
            documents, batch = services.create_website_documents(dataset, ctx.account.id,
                                                                 payload.data_source.info_list.website_info_list or {},
                                                                 payload.process_rule, payload.doc_form, payload.doc_language)
            services.start_indexing(dataset, documents)
        dataset.refresh_from_db()
        return {"dataset": fields.dataset_brief(dataset), "documents": [fields.document_dict(d, dataset) for d in documents],
                "batch": batch}
    files = services.upload_files(ctx.tenant.id, _file_ids(payload.data_source.info_list))
    services.adopt_first_documents(
        dataset,
        ctx.account.id,
        payload.indexing_technique,
        payload.embedding_model,
        payload.embedding_model_provider,
        payload.retrieval_model,
        payload.data_source.type,
    )
    with transaction.atomic():
        documents, batch = services.create_documents(
            dataset, ctx.account.id, files, payload.process_rule, payload.doc_form, payload.doc_language
        )
        services.start_indexing(dataset, documents)
    dataset.refresh_from_db()
    return {"dataset": fields.dataset_brief(dataset), "documents": [fields.document_dict(d, dataset) for d in documents], "batch": batch}


@console
def dataset_init(request, ctx):
    payload = body(request, InitPayload)
    require_dataset_editor(ctx)
    files = services.upload_files(ctx.tenant.id, _file_ids(payload.data_source.info_list))
    first = files[0].name if files else "dataset"
    name = f"{first[:18]}..."
    dataset = services.create_dataset(
        ctx.tenant.id,
        ctx.account.id,
        name,
        description=f"useful for when you want to answer queries about the {first}",
        indexing_technique=payload.indexing_technique,
        permission="only_me",
        embedding_model=payload.embedding_model,
        embedding_provider=payload.embedding_model_provider,
        retrieval_model=payload.retrieval_model,
    )
    return ok(_create_documents(ctx, dataset, payload))


class AddDocumentsPayload(InitPayload):
    indexing_technique: Literal["high_quality", "economy"] | None = None  # type: ignore[assignment]
    original_document_id: str | None = None
    duplicate: bool = True


class ReprocessPayload(BaseModel):
    original_document_id: str
    process_rule: dict | None = None
    doc_form: str = "text_model"
    doc_language: str = "English"
    data_source: DataSource | None = None
    indexing_technique: Literal["high_quality", "economy"] | None = None


def _reprocess(ctx, dataset: Dataset, payload: ReprocessPayload) -> dict:
    """One document cut again (its chunk settings page): the new process rule, and the new file when one is
    sent, then the document queued again under its old batch; its old chunks go when the new ones are made."""
    from .tasks import document_indexing_update_task

    document = services.document_or_404(dataset, payload.original_document_id)
    if fields.display_status(document) != "available":
        raise bad_request("invalid_param", "Document is not available")
    file_ids = _file_ids(payload.data_source.info_list) if payload.data_source else []
    files = services.upload_files(ctx.tenant.id, file_ids[:1]) if file_ids else []
    with transaction.atomic():
        if payload.process_rule:
            rule = services.save_process_rule(dataset, ctx.account.id, payload.process_rule)
            document.dataset_process_rule_id = rule.id
        if files:
            document.data_source_info = json.dumps({"upload_file_id": str(files[0].id)})
            document.name = files[0].name
        document.doc_form = payload.doc_form
        document.doc_language = payload.doc_language
        document.indexing_status = "waiting"
        document.processing_started_at = None
        document.parsing_completed_at = None
        document.cleaning_completed_at = None
        document.splitting_completed_at = None
        document.completed_at = None
        document.error = None
        document.created_from = "web"
        document.save()
        transaction.on_commit(lambda: document_indexing_update_task.delay(str(dataset.id), str(document.id)))
    dataset.refresh_from_db()
    return {"dataset": fields.dataset_brief(dataset), "documents": [fields.document_dict(document, dataset)], "batch": document.batch}


@console
def documents_create(request, ctx, dataset_id):
    if (json_body(request) or {}).get("original_document_id"):
        reprocess = body(request, ReprocessPayload)
        dataset = editable_dataset(ctx, dataset_id)
        require_dataset_editor(ctx)
        return ok(_reprocess(ctx, dataset, reprocess))
    payload = body(request, AddDocumentsPayload)
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    if not payload.indexing_technique and not dataset.indexing_technique:
        raise bad_request("invalid_param", "indexing_technique is required.")
    payload.indexing_technique = payload.indexing_technique or dataset.indexing_technique
    return ok(_create_documents(ctx, dataset, payload))


__all__ = ["paginate", "math", "json_body"]


# ---------------------------------------------------------------------------------------- hit testing, KnowledgeFS switch


@console
def hit_testing(request, ctx, dataset_id):
    from apps.retrieval.views import run_hit_testing

    dataset = editable_dataset(ctx, dataset_id)
    if dataset.provider == "external":
        from .external import SERVER_ERROR

        raise SERVER_ERROR  # Dify 1.20.0 fails this route for external datasets (parity flow o)
    return ok(run_hit_testing(request, dataset, ctx.account.id))


# KnowledgeFS is off in this backend as in Dify's community edition: the upgrade routes answer the
# way Dify 1.20.0 answers them with the feature disabled.
@console
def knowledge_fs_upgrade(request, ctx, dataset_id):
    editable_dataset(ctx, dataset_id)
    if request.method == "POST" and not request.headers.get("Idempotency-Key"):
        raise ApiError(400, "bad_request", "A valid Idempotency-Key header is required")
    if request.method == "POST":
        raise ApiError(403, "forbidden", "KnowledgeFS is disabled.")
    return ok({"job": None, "can_upgrade": False, "can_retry": False, "block_reason": "feature_disabled", "models": None})


@console
def knowledge_fs_upgrade_job(request, ctx, dataset_id, job_id):
    editable_dataset(ctx, dataset_id)
    if request.method == "POST":
        raise not_found(
            "The requested URL was not found on the server. If you entered the URL manually please check your spelling and try again."
        )
    raise ApiError(500, "unknown", "Internal Server Error")


@console
def knowledge_fs_upgrade_jobs(request, ctx):
    return ok({"data": []})


@console
def knowledge_fs_features(request, ctx):
    """What KnowledgeFS offers the console (the agent Configure page asks): nothing, as it is off. HCC's own answer."""
    return ok({"enabled": False})


@console
def generate_summary(request, ctx, dataset_id):
    editable_dataset(ctx, dataset_id)
    data = json_body(request) or {}
    if not data.get("document_list"):
        raise ApiError(400, "bad_request", "document_list cannot be empty.")
    raise ApiError(400, "invalid_param", "Summary index is not enabled for this dataset. Please enable it in the dataset settings.")
