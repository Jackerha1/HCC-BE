"""Knowledge Service API (/v1/datasets...) with workspace `dataset-` keys [Hợp đồng].

The objects are the console's with the Service API's own differences (measured on Dify 1.20.0,
parity flow n): datasets carry no ACL fields, created datasets answer 200, document details show
the upload file under data_source_info, segment lists page with has_more, and several actions
answer {"result": "success"} where the console answers 204.
"""

import json
from dataclasses import dataclass
from typing import Annotated, Literal

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from apps.accounts.models import Account
from apps.files import services as file_services
from apps.workspaces.models import ApiToken, Tag, TagBinding, TenantAccountJoin
from core.errors import ApiError, bad_request, not_found, unauthorized
from core.http import no_content, ok
from core.payload import body, json_body, query
from core.timefmt import epoch, utcnow_seconds

from . import documents as kd
from . import fields, services, tasks
from . import views as kv
from .models import ChildChunk, Dataset, DatasetProcessRule, Document, DocumentSegment

SERVICE_HIDDEN = ("keyword_number", "partial_member_list", "permission_keys", "knowledge_fs_upgrade")


@dataclass
class ServiceContext:
    tenant: object
    account: object
    token: ApiToken
    scope: frozenset[str] | None = None  # the knowledge bases the key was made for; None: every one
    is_admin_or_owner: bool = True
    is_dataset_editor: bool = True
    is_editor: bool = True


def dataset_api(handler):
    """Authenticate a workspace dataset key; the view runs as the workspace owner."""

    def wrapped(request, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise unauthorized("Authorization header must be provided and start with 'Bearer'")
        token = ApiToken.objects.filter(token=header[7:].strip(), type="dataset").first()
        if token is None:
            raise unauthorized("Access token is invalid")
        from apps.workspaces.models import Tenant

        tenant = Tenant.objects.filter(id=token.tenant_id).first()
        join = TenantAccountJoin.objects.filter(tenant_id=token.tenant_id, role="owner").first()
        account = Account.objects.filter(id=join.account_id).first() if join else None
        if tenant is None or account is None:
            raise unauthorized("Access token is invalid")
        from apps.workspaces.access_keys import workspace_key_scope

        return handler(request, ServiceContext(tenant, account, token, workspace_key_scope(token)), **kwargs)

    wrapped.__name__ = getattr(handler, "__name__", "dataset_api_view")
    return wrapped


def in_scope(ctx, dataset: Dataset) -> Dataset:
    """A key made for some knowledge bases does not see the others."""
    if ctx.scope is not None and str(dataset.id) not in ctx.scope:
        raise not_found("Dataset not found.")
    return dataset


def _dataset(ctx, dataset_id) -> Dataset:
    dataset = in_scope(ctx, services.dataset_or_404(ctx.tenant.id, dataset_id))
    if not dataset.enable_api:
        raise ApiError(403, "dataset_api_disabled", "Dataset api access is not enabled.")
    return dataset


def service_dataset(dataset: Dataset, embedding: bool | None) -> dict:
    out = fields.dataset_dict(dataset, embedding=embedding)
    for key in SERVICE_HIDDEN:
        out.pop(key, None)
    return out


# ---------------------------------------------------------------------------------------- datasets


class CreatePayload(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    description: Annotated[str, StringConstraints(max_length=settings.DATASET_DESCRIPTION_MAX_LENGTH)] = ""
    indexing_technique: Literal["high_quality", "economy"] | None = None
    permission: Literal["only_me", "all_team_members", "partial_members"] | None = "only_me"
    provider: str = "vendor"
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    retrieval_model: dict | None = None
    external_knowledge_api_id: str | None = None
    external_knowledge_id: str | None = None


@dataset_api
def dataset_list(request, ctx):
    params = query(request, kv.ListQuery)
    rows = Dataset.objects.filter(tenant_id=ctx.tenant.id)
    if ctx.scope is not None:
        rows = rows.filter(id__in=list(ctx.scope))
    if params.keyword:
        rows = rows.filter(name__icontains=params.keyword)
    tag_ids = request.GET.getlist("tag_ids")
    if tag_ids:
        targets = TagBinding.objects.filter(tag_id__in=tag_ids, tenant_id=ctx.tenant.id).values_list("target_id", flat=True)
        rows = rows.filter(id__in=list(targets))
    rows = rows.order_by("-created_at", "-id")
    return ok(kv.paginate(rows, params.page, params.limit, lambda d: service_dataset(d, fields.embedding_available(d))))


@dataset_api
def dataset_create(request, ctx):
    payload = body(request, CreatePayload)
    dataset = services.create_dataset(
        ctx.tenant.id,
        ctx.account.id,
        payload.name,
        description=payload.description,
        indexing_technique=payload.indexing_technique,
        permission=payload.permission or "only_me",
        provider=payload.provider,
        embedding_model=payload.embedding_model,
        embedding_provider=payload.embedding_model_provider,
        retrieval_model=payload.retrieval_model,
        bind_collection=False,  # a dataset made here keeps collection_binding_id null (flow n)
    )
    return ok(service_dataset(dataset, None))


@dataset_api
def dataset_get(request, ctx, dataset_id):
    dataset = _dataset(ctx, dataset_id)
    return ok(service_dataset(dataset, fields.embedding_available(dataset)))


@dataset_api
def dataset_update(request, ctx, dataset_id):
    payload = body(request, kv.UpdatePayload)
    dataset = _dataset(ctx, dataset_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("name") and services.name_taken(ctx.tenant.id, data["name"], exclude=dataset.id):
        raise ApiError(409, "dataset_name_duplicate", "The dataset name already exists. Please modify your dataset name.")
    for key in ("name", "description", "permission"):
        if data.get(key) is not None:
            setattr(dataset, key, data[key])
    if data.get("retrieval_model") is not None:
        dataset.retrieval_model = services.normalized_retrieval(data["retrieval_model"])
    dataset.updated_by, dataset.updated_at = ctx.account.id, utcnow_seconds()
    dataset.save()
    # The update answers with the member list too, unlike the other Service API dataset routes (flow n).
    return ok({**service_dataset(dataset, None), "partial_member_list": fields.partial_members(dataset)})


@dataset_api
def dataset_delete(request, ctx, dataset_id):
    dataset = _dataset(ctx, dataset_id)
    args = (
        str(dataset.id),
        str(dataset.tenant_id),
        dataset.indexing_technique,
        dataset.index_struct,
        str(dataset.collection_binding_id) if dataset.collection_binding_id else None,
        fields.doc_form_of(dataset),
    )
    from apps.workspaces.access_keys import drop_keys_scoped_to

    with transaction.atomic():
        TagBinding.objects.filter(target_id=dataset.id).delete()
        drop_keys_scoped_to(dataset.id)
        dataset.delete()
    transaction.on_commit(lambda: tasks.clean_dataset_task.delay(*args))
    return no_content()


# ---------------------------------------------------------------------------------------- documents


class TextPayload(BaseModel):
    name: str
    text: str
    process_rule: dict | None = None
    indexing_technique: Literal["high_quality", "economy"] | None = None
    doc_form: str = "text_model"
    doc_language: str = "English"
    retrieval_model: dict | None = None
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    original_document_id: str | None = None


class FileData(BaseModel):
    process_rule: dict | None = None
    indexing_technique: Literal["high_quality", "economy"] | None = None
    doc_form: str = "text_model"
    doc_language: str = "English"
    retrieval_model: dict | None = None
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    original_document_id: str | None = None


def _ensure_technique(dataset: Dataset, payload) -> None:
    if not dataset.indexing_technique and not payload.indexing_technique:
        raise bad_request("invalid_param", "indexing_technique is required.")
    services.adopt_first_documents(
        dataset,
        dataset.created_by,
        payload.indexing_technique,
        payload.embedding_model,
        payload.embedding_model_provider,
        payload.retrieval_model,
        "upload_file",
    )


def _create(ctx, dataset: Dataset, file, payload, name: str | None = None) -> dict:
    _ensure_technique(dataset, payload)
    with transaction.atomic():
        documents, batch = services.create_documents(
            dataset,
            ctx.account.id,
            [file],
            payload.process_rule or {"mode": "automatic"},
            payload.doc_form,
            payload.doc_language,
            created_from="api",
            names=[name] if name else None,
        )
        services.start_indexing(dataset, documents)
    return {"document": fields.document_dict(documents[0], dataset), "batch": batch}


@dataset_api
def create_by_text(request, ctx, dataset_id):
    payload = body(request, TextPayload)
    dataset = _dataset(ctx, dataset_id)
    file = services.text_upload(ctx.tenant.id, ctx.account.id, payload.name, payload.text)
    return ok(_create(ctx, dataset, file, payload, payload.name))


def _file_payload(request) -> tuple[object, FileData]:
    upload = request.FILES.get("file")
    if upload is None:
        raise bad_request("no_file_uploaded", "Please upload your file.")
    try:
        data = json.loads(request.POST.get("data") or "{}")
    except ValueError:
        raise bad_request("invalid_param", "Invalid data.") from None
    try:
        payload = FileData.model_validate(data)
    except ValidationError as exc:
        raise bad_request("invalid_param", str(exc)) from exc
    return upload, payload


class _UploadCtx:
    def __init__(self, ctx):
        self.tenant, self.account = ctx.tenant, ctx.account


@dataset_api
def create_by_file(request, ctx, dataset_id):
    upload, payload = _file_payload(request)
    dataset = _dataset(ctx, dataset_id)
    file = file_services.save_upload(_UploadCtx(ctx), upload.name, upload.read(), upload.content_type)
    return ok(_create(ctx, dataset, file, payload))


def _reindex(ctx, dataset: Dataset, document: Document, file, process_rule: dict | None, name: str | None) -> dict:
    """Update-by-text / update-by-file: new content (and rules) for the same document, indexed again."""
    with transaction.atomic():
        if process_rule:
            rule = services.save_process_rule(dataset, ctx.account.id, process_rule)
            document.dataset_process_rule_id = rule.id
        document.data_source_info = json.dumps({"upload_file_id": str(file.id)})
        if name:
            document.name = name
        else:
            document.name = file.name
        # Measured on Dify 1.20.0 (flow n): the document is queued again under its old batch, counts until
        # the new indexing finishes, and is marked as created from the web.
        document.created_from = "web"
        document.indexing_status = "waiting"
        document.error = None
        document.save()
        transaction.on_commit(lambda: tasks.document_indexing_update_task.delay(str(dataset.id), str(document.id)))
    return {"document": fields.document_dict(document, dataset), "batch": document.batch}


class UpdateTextPayload(BaseModel):
    name: str | None = None
    text: str | None = None
    process_rule: dict | None = None
    doc_form: str | None = None
    doc_language: str | None = None


@dataset_api
def update_by_text(request, ctx, dataset_id, document_id):
    payload = body(request, UpdateTextPayload)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    if payload.text is None:
        return ok({"document": fields.document_dict(document, dataset), "batch": document.batch})
    file = services.text_upload(ctx.tenant.id, ctx.account.id, payload.name or document.name, payload.text)
    return ok(_reindex(ctx, dataset, document, file, payload.process_rule, payload.name))


@dataset_api
def update_by_file(request, ctx, dataset_id, document_id):
    upload, payload = _file_payload(request)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    file = file_services.save_upload(_UploadCtx(ctx), upload.name, upload.read(), upload.content_type)
    return ok(_reindex(ctx, dataset, document, file, payload.process_rule, None))


def _document(dataset: Dataset, document_id) -> Document:
    document = Document.objects.filter(id=document_id, dataset_id=dataset.id).first()
    if document is None:
        raise not_found("Document not found.")
    return document


@dataset_api
def document_list(request, ctx, dataset_id):
    dataset = _dataset(ctx, dataset_id)
    params = query(request, kd.DocumentListQuery)
    rows = Document.objects.filter(dataset_id=dataset.id)
    if params.keyword:
        rows = rows.filter(name__icontains=params.keyword)
    rows = rows.order_by("-created_at", "-position")
    return ok(kv.paginate(rows, params.page, params.limit, lambda d: fields.document_dict(d, dataset)))


@dataset_api
def batch_status(request, ctx, dataset_id, batch):
    dataset = _dataset(ctx, dataset_id)
    return ok({"data": [fields.indexing_status_dict(d) for d in Document.objects.filter(dataset_id=dataset.id, batch=batch)]})


@dataset_api
def document_get(request, ctx, dataset_id, document_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    metadata = request.GET.get("metadata", "all")
    out = fields.document_detail(document, dataset, metadata)
    if metadata == "only":
        return ok(out)
    out["data_source_info"] = fields.data_source_detail(document)
    out.pop("data_source_detail_dict", None)
    count = out.get("segment_count") or 0
    out["average_segment_length"] = (
        sum(DocumentSegment.objects.filter(document_id=document.id).values_list("word_count", flat=True)) // count if count else 0
    )
    latest = DatasetProcessRule.objects.filter(dataset_id=dataset.id).order_by("-created_at", "-id").first()
    out["dataset_process_rule"] = fields.process_rule_full(latest)
    own = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first()
    out["document_process_rule"] = (
        {"id": str(own.id), "dataset_id": str(own.dataset_id), "mode": own.mode, "rules": json.loads(own.rules) if own.rules else None}
        if own
        else None
    )
    out["summary_index_status"] = None
    return ok(out)


@dataset_api
def document_update(request, ctx, dataset_id, document_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    data = json_body(request) or {}
    if not data.get("data_source") and not data.get("process_rule"):
        raise bad_request("invalid_param", "Data source or Process rule is required")
    file_ids = ((data.get("data_source") or {}).get("info_list") or {}).get("file_info_list", {}).get("file_ids") or []
    files = services.upload_files(ctx.tenant.id, file_ids[:1])
    from apps.files.models import UploadFile

    file = files[0] if files else UploadFile.objects.get(id=(fields.data_source_info(document) or {}).get("upload_file_id"))
    return ok(_reindex(ctx, dataset, document, file, data.get("process_rule"), data.get("name")))


@dataset_api
def document_delete(request, ctx, dataset_id, document_id):
    dataset = _dataset(ctx, dataset_id)
    document = Document.objects.filter(id=document_id, dataset_id=dataset.id).first()
    if document is None:
        raise not_found("Document Not Exists.")
    kd._delete_documents(dataset, [document])
    return no_content()


@dataset_api
def document_download(request, ctx, dataset_id, document_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    from core import filesign

    info = fields.data_source_info(document) or {}
    return ok({"url": filesign.signed_url(info.get("upload_file_id")) + "&as_attachment=true"})


@dataset_api
def documents_download_zip(request, ctx, dataset_id):
    import io
    import uuid
    import zipfile

    from django.http import HttpResponse

    from apps.files.models import UploadFile
    from core import storage

    payload = body(request, kd.ZipPayload)
    dataset = _dataset(ctx, dataset_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for document_id in payload.document_ids:
            document = _document(dataset, document_id)
            info = fields.data_source_info(document) or {}
            file = UploadFile.objects.filter(id=info.get("upload_file_id")).first()
            if file is not None:
                archive.writestr(file.name, storage.load(file.key))
    resp = HttpResponse(buf.getvalue(), content_type="application/zip")
    resp["Content-Disposition"] = f"attachment; filename={uuid.uuid4().hex}.zip"
    return resp


class StatusPayload(BaseModel):
    document_ids: list[str]


@dataset_api
def documents_status(request, ctx, dataset_id, action):
    payload = body(request, StatusPayload)
    dataset = _dataset(ctx, dataset_id)
    if action not in services.DOCUMENT_ACTIONS:
        raise bad_request("invalid_action", f"Invalid action: {action}. Must be one of {services.DOCUMENT_ACTIONS}")
    kd.apply_document_action(ctx, dataset, payload.document_ids, action)
    return ok({"result": "success"})


# ---------------------------------------------------------------------------------------- segments


class SegmentItem(BaseModel):
    content: str
    answer: str | None = None
    keywords: list[str] | None = None


class SegmentCreatePayload(BaseModel):
    segments: Annotated[list[SegmentItem], Field(min_length=1)]


def _error_body(exc: ValidationError):
    return JsonResponse({"error": str(exc)}, status=400)


@dataset_api
def segment_list(request, ctx, dataset_id, document_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    params = query(request, kd.SegmentListQuery)
    rows = DocumentSegment.objects.filter(document_id=document.id)
    statuses = request.GET.getlist("status")
    if statuses:
        rows = rows.filter(status__in=statuses)
    if params.keyword:
        rows = rows.filter(content__icontains=params.keyword)
    rows = rows.order_by("position", "id")
    page = kv.paginate(rows, params.page, params.limit, fields.segment_dict)
    page["doc_form"] = document.doc_form
    return ok(page)


@dataset_api
def segment_create(request, ctx, dataset_id, document_id):
    try:
        payload = SegmentCreatePayload.model_validate(json_body(request))
    except ValidationError as exc:
        return _error_body(exc)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    if document.indexing_status != "completed":
        raise not_found("Document is not completed.")
    if not document.enabled:
        raise not_found("Document is disabled.")
    # Keywords are stored as given ([] when none), whatever the indexing technique (flow n).
    created = [
        kd.create_segment(dataset, document, ctx.account.id, s.content, s.answer, s.keywords, stored_keywords=s.keywords or [])
        for s in payload.segments
    ]
    return ok({"data": [fields.segment_dict(s) for s in created], "doc_form": document.doc_form})


@dataset_api
def segment_get(request, ctx, dataset_id, document_id, segment_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    return ok({"data": fields.segment_dict(segment), "doc_form": document.doc_form})


class SegmentUpdate(BaseModel):
    content: str | None = None
    answer: str | None = None
    keywords: list[str] | None = None
    enabled: bool | None = None
    regenerate_child_chunks: bool = False


class SegmentUpdatePayload(BaseModel):
    segment: SegmentUpdate


@dataset_api
def segment_update(request, ctx, dataset_id, document_id, segment_id):
    payload = body(request, SegmentUpdatePayload)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    item = payload.segment
    if item.enabled is False and item.content is None:
        kd.set_segments_enabled(ctx.account.id, dataset, document, [segment], "disable")
        segment.refresh_from_db()
        return ok({"data": fields.segment_dict(segment), "doc_form": document.doc_form})
    segment = kd.update_segment(
        dataset,
        document,
        segment,
        ctx.account.id,
        item.content if item.content is not None else segment.content,
        item.answer,
        item.keywords,
        item.regenerate_child_chunks,
        enabled=item.enabled,
    )
    return ok({"data": fields.segment_dict(segment), "doc_form": document.doc_form})


@dataset_api
def segment_delete(request, ctx, dataset_id, document_id, segment_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    kd.delete_segments(dataset, document, [segment])
    return no_content()


@dataset_api
def child_chunk_list(request, ctx, dataset_id, document_id, segment_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    params = query(request, kd.SegmentListQuery)
    rows = ChildChunk.objects.filter(segment_id=segment.id).order_by("position", "id")
    if params.keyword:
        rows = rows.filter(content__icontains=params.keyword)
    page = kv.paginate(rows, params.page, params.limit, fields.child_chunk_dict)
    page["total_pages"] = (page["total"] + params.limit - 1) // params.limit if params.limit else 0
    page.pop("has_more")
    return ok(page)


@dataset_api
def child_chunk_create(request, ctx, dataset_id, document_id, segment_id):
    payload = body(request, kd.ChildChunkPayload)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    return ok({"data": fields.child_chunk_dict(kd.add_child(ctx.account.id, dataset, document, segment, payload.content))})


@dataset_api
def child_chunk_update(request, ctx, dataset_id, document_id, segment_id, child_chunk_id):
    payload = body(request, kd.ChildChunkPayload)
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    chunk = kd._child(segment, child_chunk_id)
    kd.update_child(ctx.account.id, dataset, document, chunk, payload.content)
    return ok({"data": fields.child_chunk_dict(chunk)})


@dataset_api
def child_chunk_delete(request, ctx, dataset_id, document_id, segment_id, child_chunk_id):
    dataset = _dataset(ctx, dataset_id)
    document = _document(dataset, document_id)
    segment = services.segment_or_404(document, segment_id)
    kd.delete_child(dataset, kd._child(segment, child_chunk_id))
    return no_content()


# ---------------------------------------------------------------------------------------- metadata, retrieval, tags


@dataset_api
def metadata_get(request, ctx, dataset_id):
    return ok(kd.metadata_list(_dataset(ctx, dataset_id)))


@dataset_api
def metadata_create(request, ctx, dataset_id):
    payload = body(request, kd.MetadataPayload)
    dataset = _dataset(ctx, dataset_id)
    meta = kd.create_metadata(dataset, ctx.account.id, payload.type, payload.name)
    return ok({"id": str(meta.id), "type": meta.type, "name": meta.name}, status=201)


@dataset_api
def metadata_update(request, ctx, dataset_id, metadata_id):
    payload = body(request, kd.MetadataRename)
    dataset = _dataset(ctx, dataset_id)
    meta = kd.rename(dataset, ctx.account.id, metadata_id, payload.name)
    return ok({"id": str(meta.id), "type": meta.type, "name": meta.name})


@dataset_api
def metadata_delete(request, ctx, dataset_id, metadata_id):
    dataset = _dataset(ctx, dataset_id)
    services.delete_metadata(dataset, services.metadata_or_404(dataset, metadata_id))
    return no_content()


@dataset_api
def metadata_built_in_list(request, ctx, dataset_id):
    _dataset(ctx, dataset_id)
    return ok({"fields": [{"name": name, "type": kind} for name, kind in fields.BUILT_IN_FIELDS]})


@dataset_api
def metadata_built_in(request, ctx, dataset_id, action):
    dataset = _dataset(ctx, dataset_id)
    kd.set_built_in(dataset, action)
    return ok({"result": "success"})


@dataset_api
def documents_metadata(request, ctx, dataset_id):
    payload = body(request, kd.OperationPayload)
    dataset = _dataset(ctx, dataset_id)
    kd.set_document_metadata(dataset, ctx.account.id, payload.operation_data)
    return ok({"result": "success"})


@dataset_api
def retrieve(request, ctx, dataset_id):
    from apps.retrieval.views import run_hit_testing

    dataset = _dataset(ctx, dataset_id)
    return ok(run_hit_testing(request, dataset, ctx.account.id))


class TagPayload(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=50)]


class TagUpdate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=50)]
    tag_id: str


class TagDelete(BaseModel):
    tag_id: str


class TagBind(BaseModel):
    tag_ids: list[str]
    target_id: str


class TagUnbind(BaseModel):
    tag_id: str
    target_id: str


def _tag(ctx, tag_id) -> Tag:
    tag = Tag.objects.filter(id=tag_id, tenant_id=ctx.tenant.id, type="knowledge").first()
    if tag is None:
        raise not_found("Tag not found.")
    return tag


def _tag_dict(tag: Tag) -> dict:
    return {
        "id": str(tag.id),
        "name": tag.name,
        "type": tag.type,
        "binding_count": str(TagBinding.objects.filter(tag_id=tag.id, tenant_id=tag.tenant_id).count()),
    }


@dataset_api
def tags(request, ctx):
    if request.method == "GET":
        return ok([_tag_dict(t) for t in Tag.objects.filter(tenant_id=ctx.tenant.id, type="knowledge").order_by("-created_at")])
    if request.method == "POST":
        payload = body(request, TagPayload)
        if Tag.objects.filter(tenant_id=ctx.tenant.id, type="knowledge", name=payload.name).exists():
            raise bad_request("invalid_param", "Tag name already exists")
        tag = Tag.objects.create(tenant_id=ctx.tenant.id, type="knowledge", name=payload.name, created_by=ctx.account.id)
        return ok(_tag_dict(tag))
    if request.method == "PATCH":
        payload = body(request, TagUpdate)
        tag = _tag(ctx, payload.tag_id)
        tag.name = payload.name
        tag.save(update_fields=["name"])
        return ok(_tag_dict(tag))
    payload = body(request, TagDelete)
    tag = _tag(ctx, payload.tag_id)
    with transaction.atomic():
        TagBinding.objects.filter(tag_id=tag.id).delete()
        tag.delete()
    return no_content()


@dataset_api
def tag_binding(request, ctx):
    payload = body(request, TagBind)
    dataset = services.dataset_or_404(ctx.tenant.id, payload.target_id)
    for tag_id in payload.tag_ids:
        tag = _tag(ctx, tag_id)
        if not TagBinding.objects.filter(tag_id=tag.id, target_id=dataset.id).exists():
            TagBinding.objects.create(tenant_id=ctx.tenant.id, tag_id=tag.id, target_id=dataset.id, created_by=ctx.account.id)
    return no_content()


@dataset_api
def tag_unbinding(request, ctx):
    payload = body(request, TagUnbind)
    TagBinding.objects.filter(tag_id=payload.tag_id, target_id=payload.target_id, tenant_id=ctx.tenant.id).delete()
    return no_content()


@dataset_api
def dataset_tags(request, ctx, dataset_id):
    dataset = _dataset(ctx, dataset_id)
    tag_ids = TagBinding.objects.filter(target_id=dataset.id).values_list("tag_id", flat=True)
    data = [{"id": str(t.id), "name": t.name} for t in Tag.objects.filter(id__in=list(tag_ids), type="knowledge")]
    return ok({"data": data, "total": len(data)})


__all__ = ["epoch"]
