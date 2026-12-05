"""Console routes of documents, segments, child chunks and document metadata [Hợp đồng]."""

import io
import json
import uuid
import zipfile
from functools import partial
from typing import Annotated, Literal

from django.db import transaction
from django.http import HttpResponse
from pydantic import BaseModel, StringConstraints

from apps.files.models import UploadFile
from apps.indexing import keywords as keyword_index
from apps.indexing import tokens
from apps.indexing.model_calls import text_hash
from core import filesign, kv, storage
from core.errors import ApiError, bad_request, not_found
from core.http import console, no_content, ok, success
from core.payload import body, query
from core.timefmt import utcnow_seconds

from . import fields, services, tasks
from .models import ChildChunk, DatasetMetadata, DatasetMetadataBinding, Document, DocumentSegment
from .views import editable_dataset, paginate, require_dataset_editor

SORTS = {
    "-created_at": ("-created_at", "-position"),
    "created_at": ("created_at", "position"),
    "-hit_count": ("-created_at", "-position"),
    "hit_count": ("created_at", "position"),
}


def _doc(ctx, dataset_id, document_id):
    dataset = editable_dataset(ctx, dataset_id)
    return dataset, services.document_or_404(dataset, document_id)


# ---------------------------------------------------------------------------------------- documents


class DocumentListQuery(BaseModel):
    page: int = 1
    limit: int = 20
    keyword: str | None = None
    sort: str = "-created_at"
    fetch: bool = False
    status: str | None = None


@console
def document_list(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    params = query(request, DocumentListQuery)
    rows = Document.objects.filter(dataset_id=dataset.id, tenant_id=ctx.tenant.id)
    if params.keyword:
        rows = rows.filter(name__icontains=params.keyword)
    rows = rows.order_by(*SORTS.get(params.sort, SORTS["-created_at"]))
    return ok(paginate(rows, params.page, params.limit, lambda d: fields.document_dict(d, dataset, with_rule=True)))


@console
def document_get(request, ctx, dataset_id, document_id):
    dataset, document = _doc(ctx, dataset_id, document_id)
    metadata = request.GET.get("metadata", "all")
    if metadata not in ("all", "only", "without"):
        raise bad_request("invalid_param", f"Invalid metadata value: {metadata}")
    return ok(fields.document_detail(document, dataset, metadata))


def _delete_documents(dataset, documents, *, batch: bool = False) -> None:
    """Delete documents; their chunks and vectors go in a job: clean_document_task for the single-document
    routes, batch_clean_document_task for the batch route (the task names Dify 1.20.0 queues)."""
    for document in documents:
        if document.indexing_status in ("parsing", "cleaning", "splitting", "indexing"):
            raise ApiError(400, "document_indexing", "Cannot delete document during indexing.")
    payloads = []
    with transaction.atomic():
        for document in documents:
            nodes = tasks._node_ids(document_ids=[document.id])
            info = fields.data_source_info(document) or {}
            payloads.append((str(document.id), str(dataset.id), document.doc_form, info.get("upload_file_id"), nodes))
            document.delete()
    if batch:
        ids = [p[0] for p in payloads]
        files = [p[3] for p in payloads if p[3]]
        nodes_by_document = {p[0]: p[4] for p in payloads}
        doc_form = payloads[0][2] if payloads else None
        transaction.on_commit(partial(tasks.batch_clean_document_task.delay, ids, str(dataset.id), doc_form, files, nodes_by_document))
        return
    for args in payloads:
        transaction.on_commit(partial(tasks.clean_document_task.delay, *args))


@console
def document_delete(request, ctx, dataset_id, document_id):
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    _delete_documents(dataset, [document])
    return no_content()


@console
def documents_delete(request, ctx, dataset_id):
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    ids = request.GET.getlist("document_id")
    if not ids:
        return no_content()
    documents = list(Document.objects.filter(id__in=ids, dataset_id=dataset.id))
    _delete_documents(dataset, documents, batch=True)
    return no_content()


class RenamePayload(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]


@console
def document_rename(request, ctx, dataset_id, document_id):
    payload = body(request, RenamePayload)
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    with transaction.atomic():
        document.name = payload.name
        document.save(update_fields=["name"])
        info = fields.data_source_info(document) or {}
        if info.get("upload_file_id"):
            UploadFile.objects.filter(id=info["upload_file_id"]).update(name=payload.name)
    return ok(fields.document_dict(document, dataset))


@console
def document_indexing_status(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    return ok(fields.indexing_status_dict(document))


@console
def batch_indexing_status(request, ctx, dataset_id, batch):
    dataset = editable_dataset(ctx, dataset_id)
    documents = Document.objects.filter(dataset_id=dataset.id, batch=batch, tenant_id=ctx.tenant.id)
    return ok({"data": [fields.indexing_status_dict(d) for d in documents]})


@console
def document_indexing_estimate(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    if document.indexing_status in ("completed", "error"):
        raise ApiError(
            400, "document_already_finished", "The document has been processed. Please refresh the page or go to the document details."
        )
    info = fields.data_source_info(document) or {}
    from .models import DatasetProcessRule

    rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first()
    process = {"mode": rule.mode if rule else "automatic", "rules": json.loads(rule.rules) if rule and rule.rules else None}
    return ok(services.estimate(ctx.tenant.id, [info.get("upload_file_id")], process, document.doc_form))


@console
def batch_indexing_estimate(request, ctx, dataset_id, batch):
    dataset = editable_dataset(ctx, dataset_id)
    documents = list(Document.objects.filter(dataset_id=dataset.id, batch=batch))
    if not documents:
        raise not_found("Documents not found.")
    if any(d.indexing_status in ("completed", "error") for d in documents):
        raise ApiError(
            400, "document_already_finished", "The document has been processed. Please refresh the page or go to the document details."
        )
    file_ids = [(fields.data_source_info(d) or {}).get("upload_file_id") for d in documents]
    from .models import DatasetProcessRule

    rule = DatasetProcessRule.objects.filter(id=documents[0].dataset_process_rule_id).first()
    process = {"mode": rule.mode if rule else "automatic", "rules": json.loads(rule.rules) if rule and rule.rules else None}
    return ok(services.estimate(ctx.tenant.id, file_ids, process, documents[0].doc_form))


@console
def document_processing(request, ctx, dataset_id, document_id, action):
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    if action == "pause":
        if document.indexing_status == "completed":
            raise ApiError(400, "document_indexing", "Cannot pause completed document.")
        if document.indexing_status == "error":
            raise ApiError(400, "document_indexing", "Cannot pause error document.")
        Document.objects.filter(id=document.id).update(is_paused=True, paused_by=ctx.account.id, paused_at=utcnow_seconds())
    elif action == "resume":
        if not document.is_paused:
            raise ApiError(400, "document_indexing", "Document is not in paused status.")
        Document.objects.filter(id=document.id).update(is_paused=False, paused_by=None, paused_at=None)
        transaction.on_commit(lambda: tasks.recover_document_indexing_task.delay(str(dataset.id), str(document.id)))
    else:
        raise bad_request("invalid_action", "Invalid action.")
    return ok({"result": "success"})


@console
def document_download(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    info = fields.data_source_info(document) or {}
    if not info.get("upload_file_id"):
        raise not_found("Upload file not found.")
    return ok({"url": filesign.signed_url(info["upload_file_id"]) + "&as_attachment=true"})


class ZipPayload(BaseModel):
    document_ids: list[str]


@console
def documents_download_zip(request, ctx, dataset_id):
    payload = body(request, ZipPayload)
    dataset = editable_dataset(ctx, dataset_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for document_id in payload.document_ids:
            document = services.document_or_404(dataset, document_id)
            info = fields.data_source_info(document) or {}
            file = UploadFile.objects.filter(id=info.get("upload_file_id")).first()
            if file is not None:
                archive.writestr(file.name, storage.load(file.key))
    resp = HttpResponse(buf.getvalue(), content_type="application/zip")
    resp["Content-Disposition"] = f"attachment; filename={uuid.uuid4().hex}.zip"
    return resp


@console
def document_summary_status(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    segments = list(DocumentSegment.objects.filter(document_id=document.id, enabled=True))
    summaries = [
        {
            "segment_id": str(s.id),
            "segment_position": s.position,
            "status": "not_started",
            "summary_preview": None,
            "error": None,
            "created_at": None,
            "updated_at": None,
        }
        for s in segments
    ]
    return ok(
        {
            "total_segments": len(summaries),
            "summary_status": {"completed": 0, "generating": 0, "error": 0, "not_started": len(summaries), "timeout": 0},
            "summaries": summaries,
        }
    )


@console
def document_pipeline_log(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    from .models import DocumentPipelineExecutionLog

    log = DocumentPipelineExecutionLog.objects.filter(document_id=document.id).order_by("-created_at").first()
    if log is None:
        return ok({"datasource_info": None, "datasource_type": None, "input_data": None, "datasource_node_id": None})
    return ok(
        {
            "datasource_info": json.loads(log.datasource_info),
            "datasource_type": log.datasource_type,
            "input_data": log.input_data,
            "datasource_node_id": log.datasource_node_id,
        }
    )


@console
def document_website_sync(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    if document.data_source_type != "website_crawl":
        raise bad_request("invalid_param", "Document is not a website document.")
    from apps.datasources.tasks import sync_website_document_indexing_task

    info = json.loads(document.data_source_info or "{}")
    info["mode"] = "scrape"
    Document.objects.filter(id=document.id).update(data_source_info=json.dumps(info), updated_at=utcnow_seconds())
    sync_website_document_indexing_task.delay(str(document.dataset_id), str(document.id))
    return ok({"result": "success"})


class LegacyMetadataPayload(BaseModel):
    doc_type: str
    doc_metadata: dict


@console
def document_metadata_put(request, ctx, dataset_id, document_id):
    payload = body(request, LegacyMetadataPayload)
    _, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    Document.objects.filter(id=document.id).update(
        doc_type=payload.doc_type, doc_metadata=payload.doc_metadata, updated_at=utcnow_seconds()
    )
    return ok({"result": "success", "message": "Document metadata updated."})


@console
def documents_status_batch(request, ctx, dataset_id, action):
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    if action not in services.DOCUMENT_ACTIONS:
        raise bad_request("invalid_action", f"Invalid action: {action}. Must be one of {services.DOCUMENT_ACTIONS}")
    apply_document_action(ctx, dataset, request.GET.getlist("document_id"), action)
    return ok({"result": "success"})


def apply_document_action(ctx, dataset, document_ids: list[str], action: str) -> None:
    documents = [services.document_or_404(dataset, i) for i in document_ids]
    for document in documents:
        if services.locked(services.indexing_key(document.id)):
            raise bad_request("invalid_action", f"Document:{document.name} is being indexed, please try again later")
    now = utcnow_seconds()
    for document in documents:
        if action == "enable" and not document.enabled:
            Document.objects.filter(id=document.id).update(enabled=True, disabled_at=None, disabled_by=None, updated_at=now)
            services.lock(services.indexing_key(document.id))
            transaction.on_commit(partial(tasks.add_document_to_index_task.delay, str(document.id)))
        elif action == "disable" and document.enabled:
            if document.indexing_status != "completed":
                raise bad_request("invalid_action", "Document is not completed.")
            Document.objects.filter(id=document.id).update(enabled=False, disabled_at=now, disabled_by=ctx.account.id, updated_at=now)
            services.lock(services.indexing_key(document.id))
            transaction.on_commit(partial(tasks.remove_document_from_index_task.delay, str(document.id)))
        elif action == "archive" and not document.archived:
            Document.objects.filter(id=document.id).update(archived=True, archived_at=now, archived_by=ctx.account.id, updated_at=now)
            if document.enabled:
                services.lock(services.indexing_key(document.id))
                transaction.on_commit(partial(tasks.remove_document_from_index_task.delay, str(document.id)))
        elif action == "un_archive" and document.archived:
            Document.objects.filter(id=document.id).update(archived=False, archived_at=None, archived_by=None, updated_at=now)
            if document.enabled:
                services.lock(services.indexing_key(document.id))
                transaction.on_commit(partial(tasks.add_document_to_index_task.delay, str(document.id)))


# ---------------------------------------------------------------------------------------- segments


class SegmentListQuery(BaseModel):
    page: int = 1
    limit: int = 20
    keyword: str | None = None
    enabled: str = "all"
    hit_count_gte: int | None = None


@console
def segment_list(request, ctx, dataset_id, document_id):
    _, document = _doc(ctx, dataset_id, document_id)
    params = query(request, SegmentListQuery)
    rows = DocumentSegment.objects.filter(document_id=document.id, tenant_id=ctx.tenant.id)
    statuses = request.GET.getlist("status")
    if statuses:
        rows = rows.filter(status__in=statuses)
    if params.hit_count_gte is not None:
        rows = rows.filter(hit_count__gte=params.hit_count_gte)
    if params.keyword:
        rows = rows.filter(content__icontains=params.keyword)
    if params.enabled.lower() in ("true", "false"):
        rows = rows.filter(enabled=params.enabled.lower() == "true")
    rows = rows.order_by("position", "id")
    # A full-doc parent is listed without its children; they have their own paginated route (flow l).
    children = services.parent_mode(document) != "full-doc"
    page = paginate(rows, params.page, params.limit, lambda s: fields.segment_dict(s, children=children))
    page["total_pages"] = (page["total"] + params.limit - 1) // params.limit if params.limit else 0
    page.pop("has_more")
    return ok(page)


class SegmentPayload(BaseModel):
    content: str
    answer: str | None = None
    keywords: list[str] | None = None
    attachment_ids: list[str] | None = None
    regenerate_child_chunks: bool = False
    summary: str | None = None


def _check_content(dataset, document, payload: SegmentPayload):
    if not payload.content or not payload.content.strip():
        raise bad_request("invalid_param", "Content is empty")
    if document.doc_form == "qa_model" and not (payload.answer or "").strip():
        raise bad_request("invalid_param", "Answer is required")


@console
def segment_create(request, ctx, dataset_id, document_id):
    payload = body(request, SegmentPayload)
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    _check_content(dataset, document, payload)
    segment = create_segment(dataset, document, ctx.account.id, payload.content, payload.answer, payload.keywords)
    return ok({"data": fields.segment_dict(segment), "doc_form": document.doc_form})


def create_segment(
    dataset,
    document,
    account_id,
    content: str,
    answer: str | None,
    keyword_list: list[str] | None,
    *,
    stored_keywords: list[str] | None = None,
) -> DocumentSegment:
    now = utcnow_seconds()
    with transaction.atomic():
        segment = DocumentSegment.objects.create(
            tenant_id=dataset.tenant_id,
            dataset_id=dataset.id,
            document_id=document.id,
            position=services.next_segment_position(document),
            content=content,
            word_count=len(content) + len(answer or ""),
            tokens=tokens.for_dataset(dataset, content),
            index_node_id=str(uuid.uuid4()),
            index_node_hash=text_hash(content),
            hit_count=0,
            status="completed",
            indexing_at=now,
            completed_at=now,
            created_by=account_id,
            answer=answer if document.doc_form == "qa_model" else None,
            keywords=stored_keywords,
        )
        if document.doc_form == "hierarchical_model":
            _regenerate_children(dataset, document, segment, account_id)
    tasks.create_segment_to_index_task(str(segment.id), keyword_list or None)
    services.segment_counts(document)
    segment.refresh_from_db()
    return segment


def _regenerate_children(dataset, document, segment, account_id) -> None:
    from apps.indexing import split
    from apps.indexing.chunking import _chunks, separator_of

    from .models import DatasetProcessRule

    rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first()
    rules = json.loads(rule.rules) if rule and rule.rules else {}
    sub = rules.get("subchunk_segmentation") or {}
    children = _chunks(split.fixed(segment.content, separator_of(sub), int(sub.get("max_tokens") or 200), 0), {})
    ChildChunk.objects.filter(segment_id=segment.id).delete()
    for position, child in enumerate(children, 1):
        ChildChunk.objects.create(
            tenant_id=dataset.tenant_id,
            dataset_id=dataset.id,
            document_id=document.id,
            segment_id=segment.id,
            position=position,
            content=child.content,
            word_count=len(child.content),
            index_node_id=str(uuid.uuid4()),
            index_node_hash=child.hash,
            type="automatic",
            created_by=account_id,
        )


@console
def segment_update(request, ctx, dataset_id, document_id, segment_id):
    payload = body(request, SegmentPayload)
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    segment = services.segment_or_404(document, segment_id)
    if services.locked(services.segment_key(segment.id)):
        raise bad_request("invalid_param", "Segment is indexing, please try again later")
    _check_content(dataset, document, payload)
    segment = update_segment(
        dataset,
        document,
        segment,
        ctx.account.id,
        payload.content,
        payload.answer,
        payload.keywords,
        payload.regenerate_child_chunks,
        enabled=None,
    )
    return ok({"data": fields.segment_dict(segment), "doc_form": document.doc_form})


def update_segment(dataset, document, segment, account_id, content, answer, keyword_list, regenerate: bool, enabled: bool | None):
    now = utcnow_seconds()
    old_nodes = tasks._node_ids(segment_ids=[segment.id])
    changed = content != segment.content or (answer or None) != segment.answer
    with transaction.atomic():
        if changed:
            segment.content = content
            segment.answer = answer if document.doc_form == "qa_model" else None
            segment.word_count = len(content) + len(segment.answer or "")
            segment.tokens = tokens.for_dataset(dataset, content)
            segment.index_node_hash = text_hash(content)
        if enabled is not None:
            segment.enabled = enabled
            segment.disabled_at = None if enabled else now
            segment.disabled_by = None if enabled else account_id
        if changed:  # new keywords alone leave who and when untouched (flow m)
            segment.updated_by, segment.updated_at = account_id, now
            segment.indexing_at = segment.completed_at = now
        segment.status = "completed"
        segment.save()
        if document.doc_form == "hierarchical_model" and regenerate:
            _regenerate_children(dataset, document, segment, account_id)
    if changed or keyword_list is not None or (document.doc_form == "hierarchical_model" and regenerate):
        if dataset.indexing_technique == "high_quality":
            if document.doc_form != "hierarchical_model" or regenerate:
                tasks._remove_nodes(dataset, old_nodes if regenerate else [segment.index_node_id])
                if segment.enabled:
                    tasks._add_segments(dataset, [segment], tasks.EDITED)
        else:
            keyword_index.remove_nodes(dataset, [segment.index_node_id])
            if segment.enabled:
                keyword_index.add_segments(dataset, [segment], {str(segment.id): keyword_list} if keyword_list else None)
    services.segment_counts(document)
    segment.refresh_from_db()
    return segment


@console
def segment_delete(request, ctx, dataset_id, document_id, segment_id):
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    segment = services.segment_or_404(document, segment_id)
    delete_segments(dataset, document, [segment])
    return no_content()


def delete_segments(dataset, document, segments) -> None:
    for segment in segments:
        if services.locked(services.segment_key(segment.id)):
            raise bad_request("invalid_param", "Segment is deleting.")
    nodes = tasks._node_ids(segment_ids=[s.id for s in segments])
    with transaction.atomic():
        ChildChunk.objects.filter(segment_id__in=[s.id for s in segments]).delete()
        DocumentSegment.objects.filter(id__in=[s.id for s in segments]).delete()
    tasks.delete_segment_from_index_task(nodes, str(dataset.id), str(document.id))
    services.segment_counts(document)


@console
def segments_delete(request, ctx, dataset_id, document_id):
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    ids = request.GET.getlist("segment_id")
    segments = list(DocumentSegment.objects.filter(id__in=ids, document_id=document.id))
    if not segments:
        raise not_found("Segment not found.")
    delete_segments(dataset, document, segments)
    return no_content()


@console
def segment_status(request, ctx, dataset_id, document_id, action):
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    ids = request.GET.getlist("segment_id")
    segments = list(DocumentSegment.objects.filter(id__in=ids, document_id=document.id))
    if not segments:
        raise not_found("Segment not found.")
    set_segments_enabled(ctx.account.id, dataset, document, segments, action)
    return ok({"result": "success"})


def set_segments_enabled(account_id, dataset, document, segments, action: str) -> None:
    if action not in ("enable", "disable"):
        raise bad_request("invalid_action", "Invalid action.")
    now = utcnow_seconds()
    for segment in segments:
        if services.locked(services.segment_key(segment.id)):
            raise bad_request("invalid_param", "Segment is being indexed, please try again later")
    enable = action == "enable"
    targets = [s for s in segments if s.enabled != enable]
    for segment in targets:
        DocumentSegment.objects.filter(id=segment.id).update(
            enabled=enable, disabled_at=None if enable else now, disabled_by=None if enable else account_id
        )
        services.lock(services.segment_key(segment.id))
    ids = [str(s.id) for s in targets]
    if not ids:
        return
    if enable:
        tasks.enable_segments_to_index_task(ids, str(dataset.id), str(document.id))
    else:
        tasks.disable_segments_from_index_task(ids, str(dataset.id), str(document.id))


# ---------------------------------------------------------------------------------------- batch import


class BatchImportPayload(BaseModel):
    upload_file_id: str


@console
def segments_batch_import(request, ctx, dataset_id, document_id):
    payload = body(request, BatchImportPayload)
    dataset, document = _doc(ctx, dataset_id, document_id)
    require_dataset_editor(ctx)
    file = UploadFile.objects.filter(id=payload.upload_file_id, tenant_id=ctx.tenant.id).first()
    if file is None:
        raise not_found("File not found.")
    job_id = str(uuid.uuid4())
    kv.client().setex(kv.key(f"segment_batch_import_{job_id}"), tasks.BATCH_JOB_TTL, "waiting")
    transaction.on_commit(
        lambda: tasks.batch_create_segment_to_index_task.delay(
            job_id, str(file.id), str(dataset.id), str(document.id), str(ctx.tenant.id), str(ctx.account.id)
        )
    )
    return ok({"job_id": job_id, "job_status": "waiting"})


@console
def batch_import_status(request, ctx, job_id):
    status = kv.client().get(kv.key(f"segment_batch_import_{job_id}"))
    if status is None:
        raise bad_request("invalid_param", "The job does not exist.")
    return ok({"job_id": str(job_id), "job_status": status})


# ---------------------------------------------------------------------------------------- child chunks


class ChildChunkPayload(BaseModel):
    content: str


def _segment(ctx, dataset_id, document_id, segment_id):
    dataset, document = _doc(ctx, dataset_id, document_id)
    return dataset, document, services.segment_or_404(document, segment_id)


@console
def child_chunk_list(request, ctx, dataset_id, document_id, segment_id):
    _, _, segment = _segment(ctx, dataset_id, document_id, segment_id)
    params = query(request, SegmentListQuery)
    rows = ChildChunk.objects.filter(segment_id=segment.id)
    if params.keyword:
        rows = rows.filter(content__icontains=params.keyword)
    rows = rows.order_by("position", "id")
    page = paginate(rows, params.page, params.limit, fields.child_chunk_dict)
    page["total_pages"] = (page["total"] + params.limit - 1) // params.limit if params.limit else 0
    page.pop("has_more")
    return ok(page)


def _index_child(dataset, document, chunk: ChildChunk) -> None:
    """A child chunk a user adds or edits gets its own vector (none for an empty one)."""
    if dataset.indexing_technique == "high_quality" and chunk.content:
        from apps.indexing import runner
        from apps.vdb import weaviate

        nodes: list[tuple[str, str, str, dict]] = [(chunk.index_node_id, chunk.content, chunk.index_node_hash, {})]
        weaviate.add(weaviate.class_name(dataset), runner.vector_items(dataset, document.id, nodes))


@console
def child_chunk_create(request, ctx, dataset_id, document_id, segment_id):
    payload = body(request, ChildChunkPayload)
    dataset, document, segment = _segment(ctx, dataset_id, document_id, segment_id)
    require_dataset_editor(ctx)
    chunk = add_child(ctx.account.id, dataset, document, segment, payload.content)
    return ok({"data": fields.child_chunk_dict(chunk)})


def add_child(account_id, dataset, document, segment, content: str) -> ChildChunk:
    chunk = ChildChunk.objects.create(
        tenant_id=dataset.tenant_id,
        dataset_id=dataset.id,
        document_id=document.id,
        segment_id=segment.id,
        position=services.next_child_position(segment),
        content=content,
        word_count=len(content),
        index_node_id=str(uuid.uuid4()),
        index_node_hash=text_hash(content),
        type="customized",
        created_by=account_id,
    )
    _index_child(dataset, document, chunk)
    return chunk


class ChildChunksPayload(BaseModel):
    chunks: list[dict]


@console
def child_chunks_update(request, ctx, dataset_id, document_id, segment_id):
    """Replace the child chunks of a segment: listed ids are kept (updated when their text changed), new
    entries are created, the rest is deleted. The answer lists the changed and the new chunks."""
    payload = body(request, ChildChunksPayload)
    dataset, document, segment = _segment(ctx, dataset_id, document_id, segment_id)
    require_dataset_editor(ctx)
    existing = {str(c.id): c for c in ChildChunk.objects.filter(segment_id=segment.id)}
    kept: set[str] = set()
    answer: list[ChildChunk] = []
    for item in payload.chunks:
        chunk_id, content = item.get("id"), item.get("content") or ""
        if chunk_id and chunk_id in existing:
            kept.add(chunk_id)
            chunk = existing[chunk_id]
            if content != chunk.content:
                update_child(ctx.account.id, dataset, document, chunk, content)
                answer.append(chunk)
        else:
            answer.append(add_child(ctx.account.id, dataset, document, segment, content))
    removed = [c for cid, c in existing.items() if cid not in kept]
    if removed and dataset.indexing_technique == "high_quality":
        from apps.vdb import weaviate

        weaviate.delete_ids(weaviate.class_name(dataset), [c.index_node_id for c in removed])
    ChildChunk.objects.filter(id__in=[c.id for c in removed]).delete()
    return ok({"data": [fields.child_chunk_dict(c) for c in answer]})


def _child(segment, child_chunk_id) -> ChildChunk:
    chunk = ChildChunk.objects.filter(id=child_chunk_id, segment_id=segment.id).first()
    if chunk is None:
        raise not_found("Child chunk not found.")
    return chunk


@console
def child_chunk_update(request, ctx, dataset_id, document_id, segment_id, child_chunk_id):
    payload = body(request, ChildChunkPayload)
    dataset, document, segment = _segment(ctx, dataset_id, document_id, segment_id)
    require_dataset_editor(ctx)
    chunk = _child(segment, child_chunk_id)
    update_child(ctx.account.id, dataset, document, chunk, payload.content)
    return ok({"data": fields.child_chunk_dict(chunk)})


def update_child(account_id, dataset, document, chunk: ChildChunk, content: str) -> None:
    from apps.vdb import weaviate

    if dataset.indexing_technique == "high_quality":
        weaviate.delete_ids(weaviate.class_name(dataset), [chunk.index_node_id])
    # The hash stays the one the chunk was created with; the vector gets the new text under it (flow l).
    chunk.content, chunk.word_count = content, len(content)
    chunk.type, chunk.updated_by, chunk.updated_at = "customized", account_id, utcnow_seconds()
    chunk.save()
    _index_child(dataset, document, chunk)


@console
def child_chunk_delete(request, ctx, dataset_id, document_id, segment_id, child_chunk_id):
    dataset, document, segment = _segment(ctx, dataset_id, document_id, segment_id)
    require_dataset_editor(ctx)
    chunk = _child(segment, child_chunk_id)
    delete_child(dataset, chunk)
    return no_content()


def delete_child(dataset, chunk: ChildChunk) -> None:
    from apps.vdb import weaviate

    if dataset.indexing_technique == "high_quality":
        weaviate.delete_ids(weaviate.class_name(dataset), [chunk.index_node_id])
    chunk.delete()


# ---------------------------------------------------------------------------------------- dataset metadata


class MetadataPayload(BaseModel):
    type: Literal["string", "number", "time"]
    name: Annotated[str, StringConstraints(min_length=1)]


class MetadataRename(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1)]


def metadata_list(dataset) -> dict:
    out = []
    for meta in fields.metadata_fields(dataset):
        count = DatasetMetadataBinding.objects.filter(metadata_id=meta.id, dataset_id=dataset.id).count()
        out.append({"id": str(meta.id), "name": meta.name, "type": meta.type, "count": count})
    return {"doc_metadata": out, "built_in_field_enabled": dataset.built_in_field_enabled}


@console
def metadata_get(request, ctx, dataset_id):
    return ok(metadata_list(editable_dataset(ctx, dataset_id)))


def create_metadata(dataset, account_id, kind: str, name: str) -> DatasetMetadata:
    if len(name) > 255:
        raise bad_request("invalid_param", "Metadata name cannot exceed 255 characters.")
    if DatasetMetadata.objects.filter(dataset_id=dataset.id, name=name).exists():
        raise bad_request("invalid_param", "Metadata name already exists.")
    if name in {n for n, _ in fields.BUILT_IN_FIELDS}:
        raise bad_request("invalid_param", "Metadata name already exists in Built-in fields.")
    return DatasetMetadata.objects.create(tenant_id=dataset.tenant_id, dataset_id=dataset.id, type=kind, name=name, created_by=account_id)


@console
def metadata_create(request, ctx, dataset_id):
    payload = body(request, MetadataPayload)
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    meta = create_metadata(dataset, ctx.account.id, payload.type, payload.name)
    return ok({"id": str(meta.id), "type": meta.type, "name": meta.name}, status=201)


def rename(dataset, account_id, metadata_id, name: str) -> DatasetMetadata:
    meta = services.metadata_or_404(dataset, metadata_id)
    if DatasetMetadata.objects.filter(dataset_id=dataset.id, name=name).exclude(id=meta.id).exists():
        raise bad_request("invalid_param", "Metadata name already exists.")
    if name in {n for n, _ in fields.BUILT_IN_FIELDS}:
        raise bad_request("invalid_param", "Metadata name already exists in Built-in fields.")
    services.rename_metadata(dataset, meta, name, account_id)
    return meta


@console
def metadata_update(request, ctx, dataset_id, metadata_id):
    payload = body(request, MetadataRename)
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    meta = rename(dataset, ctx.account.id, metadata_id, payload.name)
    return ok({"id": str(meta.id), "type": meta.type, "name": meta.name})


@console
def metadata_delete(request, ctx, dataset_id, metadata_id):
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    services.delete_metadata(dataset, services.metadata_or_404(dataset, metadata_id))
    return no_content()


def set_built_in(dataset, action: str) -> None:
    from .models import Dataset

    if action not in ("enable", "disable"):
        raise bad_request("invalid_action", "Invalid action.")
    enabled = action == "enable"
    if dataset.built_in_field_enabled == enabled:
        return
    Dataset.objects.filter(id=dataset.id).update(built_in_field_enabled=enabled)
    dataset.built_in_field_enabled = enabled
    for document in Document.objects.filter(dataset_id=dataset.id, archived=False):
        services.refresh_built_in(dataset, document)


@console
def metadata_built_in(request, ctx, dataset_id, action):
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    set_built_in(dataset, action)
    return no_content()


class OperationPayload(BaseModel):
    operation_data: list[dict]


def set_document_metadata(dataset, account_id, operations: list[dict]) -> None:
    with transaction.atomic():
        for operation in operations:
            document = services.document_or_404(dataset, operation.get("document_id"))
            items = operation.get("metadata_list") or []
            current = document.doc_metadata or {}
            bindings = DatasetMetadataBinding.objects.filter(document_id=document.id)
            if operation.get("partial_update"):
                # only the fields sent change; the document keeps its other values
                values = dict(current)
                bindings.filter(metadata_id__in=[item["id"] for item in items]).delete()
            else:
                values = {k: v for k, v in current.items() if k in {n for n, _ in fields.BUILT_IN_FIELDS}}
                bindings.delete()
            for item in items:
                values[item["name"]] = item.get("value")
                DatasetMetadataBinding.objects.create(
                    tenant_id=dataset.tenant_id,
                    dataset_id=dataset.id,
                    metadata_id=item["id"],
                    document_id=document.id,
                    created_by=account_id,
                )
            Document.objects.filter(id=document.id).update(doc_metadata=values, updated_at=utcnow_seconds())
            if dataset.built_in_field_enabled:
                document.refresh_from_db()
                services.refresh_built_in(dataset, document)


@console
def documents_metadata(request, ctx, dataset_id):
    payload = body(request, OperationPayload)
    dataset = editable_dataset(ctx, dataset_id)
    require_dataset_editor(ctx)
    set_document_metadata(dataset, ctx.account.id, payload.operation_data)
    return no_content()


__all__ = ["success"]
