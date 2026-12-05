"""Background jobs of the knowledge base (Celery). Task names are Dify's, so a worker that serves
one backend's queue name scheme is easy to compare with the other."""

import csv
import io
import json
import logging
import uuid

from celery import shared_task
from django.db import transaction

from apps.indexing import keywords, runner, tokens
from apps.indexing.model_calls import text_hash
from apps.vdb import weaviate
from core import kv
from core.timefmt import utcnow_seconds

from . import services
from .models import ChildChunk, Dataset, Document, DocumentSegment

logger = logging.getLogger(__name__)
BATCH_JOB_TTL = 600


def _dataset(dataset_id) -> Dataset:
    """The dataset of a task; a task whose dataset was deleted meanwhile stops (Dataset.DoesNotExist)."""
    return Dataset.objects.get(id=dataset_id)


@shared_task(name="tasks.document_indexing_task.document_indexing_task")
def document_indexing_task(dataset_id: str, document_ids: list[str]):
    """Index the documents. A document that already has chunks keeps them (they turn `indexing`, their vectors
    stay) and gets new chunks after them, as Dify 1.20.0 does when the job runs again (flow zo)."""
    for document_id in document_ids:
        Document.objects.filter(id=document_id, indexing_status="waiting").update(processing_started_at=utcnow_seconds())
    for document_id in document_ids:
        runner.run(document_id, keep_existing=True)


# Dify splits indexing over two queues by billing plan; the work is the same.
@shared_task(name="tasks.document_indexing_task.normal_document_indexing_task")
def normal_document_indexing_task(tenant_id: str, dataset_id: str, document_ids: list[str]):
    document_indexing_task(dataset_id, document_ids)


@shared_task(name="tasks.document_indexing_task.priority_document_indexing_task")
def priority_document_indexing_task(tenant_id: str, dataset_id: str, document_ids: list[str]):
    document_indexing_task(dataset_id, document_ids)


@shared_task(name="tasks.duplicate_document_indexing_task.duplicate_document_indexing_task")
def duplicate_document_indexing_task(dataset_id: str, document_ids: list[str]):
    """Documents added again from the same file are indexed from scratch (old chunks dropped first); the dataset
    gets its vector class named in index_struct (flow zo)."""
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is not None:
        _record_index_struct(dataset)
    for document_id in document_ids:
        runner.run(document_id)


@shared_task(name="tasks.duplicate_document_indexing_task.normal_duplicate_document_indexing_task")
def normal_duplicate_document_indexing_task(tenant_id: str, dataset_id: str, document_ids: list[str]):
    duplicate_document_indexing_task(dataset_id, document_ids)


@shared_task(name="tasks.duplicate_document_indexing_task.priority_duplicate_document_indexing_task")
def priority_duplicate_document_indexing_task(tenant_id: str, dataset_id: str, document_ids: list[str]):
    duplicate_document_indexing_task(dataset_id, document_ids)


def _record_index_struct(dataset: Dataset) -> None:
    """Name the Weaviate class in datasets.index_struct if it is not named yet. Dify 1.20.0 stores it
    from a few jobs only (measured: disabling segments in flow k, updating a document in flows n and
    p, switching to high quality in flow m); indexing alone leaves it null."""
    if dataset.indexing_technique == "high_quality" and not dataset.index_struct:
        struct = json.dumps({"type": "weaviate", "vector_store": {"class_prefix": weaviate.class_name(dataset)}})
        Dataset.objects.filter(id=dataset.id).update(index_struct=struct)
        dataset.index_struct = struct


@shared_task(name="tasks.document_indexing_update_task.document_indexing_update_task")
def document_indexing_update_task(dataset_id: str, document_id: str):
    """A document got new content (Service API update): its chunks are rebuilt."""
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is not None:
        _record_index_struct(dataset)
    runner.run(document_id)


@shared_task(name="tasks.retry_document_indexing_task.retry_document_indexing_task")
def retry_document_indexing_task(dataset_id: str, document_ids: list[str]):
    for document_id in document_ids:
        try:
            runner.run(document_id)
        finally:
            services.unlock(f"document_{document_id}_is_retried")


@shared_task(name="tasks.recover_document_indexing_task.recover_document_indexing_task")
def recover_document_indexing_task(dataset_id: str, document_id: str):
    """Go on indexing a resumed document. A document still paused, or already finished, is left as it is (flow zo)."""
    document = Document.objects.filter(id=document_id).first()
    if document is None or document.is_paused or document.indexing_status in ("completed", "error"):
        return
    runner.run(document_id)


# Vector metadata by the path that writes a chunk (measured on Dify 1.20.0, flows k and l): chunks a
# user adds or edits (and their regenerated children) carry doc_type "text"; chunks put back when a
# document or segment is enabled carry none; neither keeps the upload's source path.
EDITED = {"doc_type": "text"}


def _segments_nodes(dataset: Dataset, segments, metadata: dict | None = None) -> list[tuple[str, str, str, dict]]:
    nodes: list[tuple[str, str, str, dict]] = []
    for segment in segments:
        document = Document.objects.filter(id=segment.document_id).first()
        if document is not None and document.doc_form == "hierarchical_model":
            nodes += [
                (c.index_node_id, c.content, c.index_node_hash, dict(metadata or {}))
                for c in ChildChunk.objects.filter(segment_id=segment.id).order_by("position")
                if c.content
            ]
        else:
            nodes.append((segment.index_node_id, segment.content, segment.index_node_hash, dict(metadata or {})))
    return nodes


def _add_segments(dataset: Dataset, segments, metadata: dict | None = None) -> None:
    if dataset.indexing_technique == "high_quality":
        items = []
        for segment in segments:
            items += runner.vector_items(dataset, segment.document_id, _segments_nodes(dataset, [segment], metadata))
        weaviate.add(weaviate.class_name(dataset), items)
    else:
        keywords.add_segments(dataset, segments, {str(s.id): s.keywords for s in segments if s.keywords})


def _remove_nodes(dataset: Dataset, node_ids) -> None:
    if dataset.indexing_technique == "high_quality":
        weaviate.delete_ids(weaviate.class_name(dataset), node_ids)
    else:
        keywords.remove_nodes(dataset, node_ids)


def _node_ids(document_ids=None, segment_ids=None) -> list[str]:
    segments = DocumentSegment.objects.all()
    children = ChildChunk.objects.all()
    if document_ids is not None:
        segments, children = segments.filter(document_id__in=document_ids), children.filter(document_id__in=document_ids)
    if segment_ids is not None:
        segments, children = segments.filter(id__in=segment_ids), children.filter(segment_id__in=segment_ids)
    return [n for n in [*segments.values_list("index_node_id", flat=True), *children.values_list("index_node_id", flat=True)] if n]


@shared_task(name="tasks.add_document_to_index_task.add_document_to_index_task")
def add_document_to_index_task(document_id: str):
    document = Document.objects.filter(id=document_id).first()
    try:
        if document is None or document.indexing_status != "completed":
            return
        dataset = _dataset(document.dataset_id)
        # Disabling or archiving the document turned its segments off; they all come back (flow k).
        segments = list(DocumentSegment.objects.filter(document_id=document.id, status="completed").order_by("position"))
        _add_segments(dataset, segments)
        DocumentSegment.objects.filter(document_id=document.id).update(enabled=True, disabled_at=None, disabled_by=None)
    finally:
        services.unlock(services.indexing_key(document_id))


@shared_task(name="tasks.remove_document_from_index_task.remove_document_from_index_task")
def remove_document_from_index_task(document_id: str):
    document = Document.objects.filter(id=document_id).first()
    try:
        if document is None:
            return
        _remove_nodes(_dataset(document.dataset_id), _node_ids(document_ids=[document.id]))
        # The segments are turned off with the document: by whoever disabled it, by nobody when it was
        # archived (flow k).
        DocumentSegment.objects.filter(document_id=document.id).update(
            enabled=False, disabled_at=utcnow_seconds(), disabled_by=document.disabled_by
        )
    finally:
        services.unlock(services.indexing_key(document_id))


@shared_task(name="tasks.enable_segment_to_index_task.enable_segment_to_index_task")
def enable_segment_to_index_task(segment_id: str):
    segment = DocumentSegment.objects.filter(id=segment_id).first()
    try:
        if segment is None or segment.status != "completed" or not segment.enabled:
            return
        _add_segments(_dataset(segment.dataset_id), [segment])
    finally:
        services.unlock(services.segment_key(segment_id))


@shared_task(name="tasks.disable_segment_from_index_task.disable_segment_from_index_task")
def disable_segment_from_index_task(segment_id: str):
    segment = DocumentSegment.objects.filter(id=segment_id).first()
    try:
        # Only a disabled segment whose indexing finished leaves the index (flow zo: a segment still `indexing` stays).
        if segment is None or segment.enabled or segment.status != "completed":
            return
        _remove_nodes(_dataset(segment.dataset_id), _node_ids(segment_ids=[segment.id]))
    finally:
        services.unlock(services.segment_key(segment_id))


@shared_task(name="tasks.enable_segments_to_index_task.enable_segments_to_index_task")
def enable_segments_to_index_task(segment_ids: list[str], dataset_id: str, document_id: str):
    segments = list(DocumentSegment.objects.filter(id__in=segment_ids, enabled=True, status="completed").order_by("position"))
    try:
        _add_segments(_dataset(dataset_id), segments)
    finally:
        for segment_id in segment_ids:
            services.unlock(services.segment_key(segment_id))


@shared_task(name="tasks.disable_segments_from_index_task.disable_segments_from_index_task")
def disable_segments_from_index_task(segment_ids: list[str], dataset_id: str, document_id: str):
    try:
        dataset = _dataset(dataset_id)
        _record_index_struct(dataset)
        _remove_nodes(dataset, _node_ids(segment_ids=segment_ids))
    finally:
        for segment_id in segment_ids:
            services.unlock(services.segment_key(segment_id))


@shared_task(name="tasks.delete_segment_from_index_task.delete_segment_from_index_task")
def delete_segment_from_index_task(index_node_ids: list[str], dataset_id: str, document_id: str):
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is not None:
        _remove_nodes(dataset, index_node_ids)


@shared_task(name="tasks.create_segment_to_index_task.create_segment_to_index_task")
def create_segment_to_index_task(segment_id: str, keyword_list: list[str] | None = None):
    segment = DocumentSegment.objects.filter(id=segment_id).first()
    if segment is None:
        return
    try:
        dataset = _dataset(segment.dataset_id)
        DocumentSegment.objects.filter(id=segment.id).update(status="indexing", indexing_at=utcnow_seconds())
        if dataset.indexing_technique == "high_quality":
            _add_segments(dataset, [segment], EDITED)
        else:
            keywords.add_segments(dataset, [segment], {str(segment.id): keyword_list} if keyword_list else None)
        DocumentSegment.objects.filter(id=segment.id).update(status="completed", completed_at=utcnow_seconds())
    except Exception as exc:  # noqa: BLE001 - kept on the segment, as on Dify
        logger.exception("segment %s indexing failed", segment_id)
        DocumentSegment.objects.filter(id=segment.id).update(status="error", error=str(exc), enabled=False, disabled_at=utcnow_seconds())
    finally:
        services.unlock(services.segment_key(segment_id))


@shared_task(name="tasks.clean_document_task.clean_document_task")
def clean_document_task(
    document_id: str, dataset_id: str, doc_form: str | None, file_id: str | None = None, node_ids: list[str] | None = None
):
    """Remove a deleted document's segments, child chunks, vectors or keywords, and its metadata bindings."""
    from .models import DatasetMetadataBinding

    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is not None and node_ids:
        _remove_nodes(dataset, node_ids)
    with transaction.atomic():
        ChildChunk.objects.filter(document_id=document_id).delete()
        DocumentSegment.objects.filter(document_id=document_id).delete()
        DatasetMetadataBinding.objects.filter(document_id=document_id).delete()


@shared_task(name="tasks.batch_clean_document_task.batch_clean_document_task")
def batch_clean_document_task(
    document_ids: list[str], dataset_id: str, doc_form: str | None, file_ids: list[str], node_ids: dict | None = None
):
    for document_id in document_ids:
        clean_document_task(document_id, dataset_id, doc_form, None, (node_ids or {}).get(document_id))


@shared_task(name="tasks.clean_dataset_task.clean_dataset_task")
def clean_dataset_task(
    dataset_id: str,
    tenant_id: str,
    indexing_technique: str | None,
    index_struct: str | None,
    collection_binding_id: str | None = None,
    doc_form: str | None = None,
):
    from .models import (
        DatasetKeywordTable,
        DatasetMetadata,
        DatasetMetadataBinding,
        DatasetProcessRule,
        DatasetQuery,
    )

    class_name = weaviate.class_name(type("D", (), {"id": dataset_id, "index_struct": index_struct})())
    try:
        weaviate.drop_class(class_name)
    except weaviate.WeaviateError:
        logger.exception("dropping %s failed", class_name)
    with transaction.atomic():
        for model in (
            ChildChunk,
            DocumentSegment,
            Document,
            DatasetProcessRule,
            DatasetQuery,
            DatasetMetadataBinding,
            DatasetMetadata,
            DatasetKeywordTable,
        ):
            model.objects.filter(dataset_id=dataset_id).delete()


@shared_task(name="tasks.clean_notion_document_task.clean_notion_document_task")
def clean_notion_document_task(document_ids: list[str], dataset_id: str):
    """Documents of an online source were removed: their chunks, vectors and keywords go too."""
    nodes = {str(d): _node_ids(document_ids=[d]) for d in document_ids}
    from .models import Document as Doc

    Doc.objects.filter(id__in=document_ids).delete()
    for document_id in document_ids:
        clean_document_task(document_id, dataset_id, None, None, nodes[document_id])


@shared_task(name="tasks.deal_dataset_index_update_task.deal_dataset_index_update_task")
def deal_dataset_index_update_task(dataset_id: str, action: str):
    """`update` rebuilds the dataset's vector index from its finished, enabled documents (their enabled chunks,
    without the upload's source path); the other actions leave an indexed dataset as it is (flow zo)."""
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is None or action != "update" or dataset.indexing_technique != "high_quality":
        logger.info("dataset %s index update (%s): nothing to rebuild", dataset_id, action)
        return
    weaviate.drop_class(weaviate.class_name(dataset))
    documents = Document.objects.filter(dataset_id=dataset.id, indexing_status="completed", enabled=True, archived=False)
    for document in documents.order_by("position"):
        segments = list(DocumentSegment.objects.filter(document_id=document.id, enabled=True).order_by("position"))
        if segments:
            _add_segments(dataset, segments)


@shared_task(name="tasks.generate_summary_index_task.generate_summary_index_task")
def generate_summary_index_task(dataset_id: str, document_id: str, segment_ids: list[str] | None = None):
    """Summary indexing is off unless a dataset enables it (summary_index_setting); nothing to do otherwise."""
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is None or not (dataset.summary_index_setting or {}).get("enable"):
        logger.info("dataset %s has no summary index: skipped", dataset_id)


@shared_task(name="tasks.regenerate_summary_index_task.regenerate_summary_index_task")
def regenerate_summary_index_task(dataset_id: str, regenerate_reason: str = "", regenerate_vectors_only: bool = False):
    generate_summary_index_task(dataset_id, "", None)


def _job_key(job_id: str) -> str:
    return f"segment_batch_import_{job_id}"


@shared_task(name="tasks.batch_create_segment_to_index_task.batch_create_segment_to_index_task")
def batch_create_segment_to_index_task(job_id: str, upload_file_id: str, dataset_id: str, document_id: str, tenant_id: str, user_id: str):
    """Segments from a CSV upload (first column the content; a second column the answer of a Q&A document)."""
    from apps.files.models import UploadFile
    from core import storage

    try:
        file = UploadFile.objects.get(id=upload_file_id)
        rows = list(csv.reader(io.StringIO(storage.load(file.key).decode("utf-8-sig"))))[1:]
        document = Document.objects.get(id=document_id)
        dataset = Dataset.objects.get(id=dataset_id)
        position = services.next_segment_position(document)
        created = []
        with transaction.atomic():
            for row in rows:
                if not row or not row[0].strip():
                    continue
                content = row[0]
                answer = row[1] if document.doc_form == "qa_model" and len(row) > 1 else None
                created.append(
                    DocumentSegment.objects.create(
                        tenant_id=tenant_id,
                        dataset_id=dataset_id,
                        document_id=document_id,
                        position=position,
                        content=content,
                        word_count=len(content) + len(answer or ""),
                        tokens=tokens.for_dataset(dataset, content),
                        index_node_id=str(uuid.uuid4()),
                        index_node_hash=text_hash(content),
                        hit_count=0,
                        status="completed",
                        indexing_at=utcnow_seconds(),
                        completed_at=utcnow_seconds(),
                        created_by=user_id,
                        answer=answer,
                    )
                )
                position += 1
        _add_segments(dataset, created, EDITED)
        services.segment_counts(document)
        kv.client().setex(kv.key(_job_key(job_id)), BATCH_JOB_TTL, "completed")
    except Exception:  # noqa: BLE001 - reported through the job status
        logger.exception("batch import %s failed", job_id)
        kv.client().setex(kv.key(_job_key(job_id)), BATCH_JOB_TTL, "error")


@shared_task(name="tasks.deal_dataset_vector_index_task.deal_dataset_vector_index_task")
def deal_dataset_vector_index_task(dataset_id: str, action: str):
    """The indexing technique of a dataset was switched on the console. Observed on Dify 1.20.0 (flow m,
    when its task sees the switch): to high quality, every enabled segment of the enabled, finished
    documents gets a vector (no chunk metadata) and index_struct names the class; back to economy, the
    class is dropped and index_struct stays. The keyword table is kept either way. Another embedding model
    for a high quality dataset ("update") drops the class and embeds every chunk again."""
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is None:
        return
    name = weaviate.class_name(dataset)
    if action in ("remove", "update"):
        weaviate.drop_class(name)
    if action == "remove":
        return
    documents = Document.objects.filter(dataset_id=dataset.id, indexing_status="completed", enabled=True, archived=False)
    for document in documents.order_by("position"):
        segments = list(DocumentSegment.objects.filter(document_id=document.id, enabled=True).order_by("position"))
        weaviate.add(name, runner.vector_items(dataset, document.id, _segments_nodes(dataset, segments)))
    _record_index_struct(dataset)


from . import schedule as _schedule  # noqa: E402,F401  (registers the beat jobs with Celery)

__all__ = ["document_indexing_task", "EDITED"]
