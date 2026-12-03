"""Indexing of one document: parse, clean, split, then embed into Weaviate (high_quality) or add
to the keyword table (economy). Status and timestamps move as Dify 1.20.0 shows them
[Hợp đồng: indexing_status waiting -> parsing -> cleaning -> splitting -> indexing -> completed | error].
"""

import json
import logging
import os
import secrets
import shutil
import string
import tempfile
import time
import uuid

from django.db import transaction
from django.db.models import Max

from apps.datasets.models import ChildChunk, Dataset, DatasetProcessRule, Document, DocumentSegment
from apps.files.models import UploadFile
from apps.vdb import weaviate
from core import storage
from core.timefmt import utcnow, utcnow_seconds

from . import chunking, extract, keywords, tokens
from . import model_calls as models

logger = logging.getLogger(__name__)
NAME_CHARS = string.ascii_lowercase + string.digits + "_"
# Chunk metadata kept in the vector store per file type (measured on Dify 1.20.0): text, Word, Excel
# and PDF chunks name the temporary file they were read from; CSV rows carry an empty source.
SOURCE_FROM_FILE = {"txt", "text", "xlsx", "xls", "docx", "pdf"}


class DocumentPaused(Exception):
    pass


def _temp_path(extension: str) -> tuple[str, str]:
    directory = tempfile.mkdtemp(dir="/tmp") if os.path.isdir("/tmp") else tempfile.mkdtemp()
    name = "".join(secrets.choice(NAME_CHARS) for _ in range(8))
    return directory, f"{directory}/{name}.{extension}"


def document_parts(document: Document) -> list[extract.Part]:
    """Read the document's upload file and extract its parts (with Dify's chunk metadata)."""
    info = json.loads(document.data_source_info or "{}")
    if document.data_source_type == "notion_import":
        from apps.datasources import notion

        return [extract.Part(notion.page_text(document.tenant_id, info), {})]
    if document.data_source_type == "website_crawl":
        from apps.datasources import crawl

        page = crawl.page_text(document.tenant_id, info)
        return [extract.Part(page.get("markdown") or "", {"source_url": info.get("url"), "title": page.get("title"),
                                                          "description": page.get("description")})]
    file_id = info.get("upload_file_id")
    file = UploadFile.objects.filter(id=file_id).first() if file_id else None
    if file is None:
        raise FileNotFoundError("file not found")
    data = storage.load(file.key)
    return parts_of(data, file.extension)


def parts_of(data: bytes, extension: str) -> list[extract.Part]:
    ext = extension.lower().lstrip(".")
    directory, path = _temp_path(ext)
    try:
        with open(path, "wb") as fh:
            fh.write(data)
        parts = extract.extract(data, ext)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    for part in parts:
        if ext in SOURCE_FROM_FILE:
            part.metadata.setdefault("source", path)
    return parts


def process_rule_of(document: Document) -> tuple[str, dict | None]:
    rule_id = document.dataset_process_rule_id
    rule = DatasetProcessRule.objects.filter(id=rule_id).first() if rule_id else None
    if rule is None:
        return "automatic", None
    return rule.mode, json.loads(rule.rules) if rule.rules else None


def _check_paused(document_id):
    if Document.objects.filter(id=document_id, is_paused=True).exists():
        raise DocumentPaused()


def embedding_ref(dataset: Dataset) -> models.ModelRef:
    return models.ModelRef(str(dataset.tenant_id), dataset.embedding_model_provider or "", dataset.embedding_model or "", "text-embedding")


VECTOR_METADATA = ("source", "row", "page", "doc_type", "source_url", "title", "description")


def vector_items(dataset: Dataset, document_id, nodes: list[tuple[str, str, str, dict]]) -> list[dict]:
    """nodes: (index_node_id, text, doc_hash, metadata) -> objects with their vectors."""
    if not nodes:
        return []
    vectors = models.embed_documents(embedding_ref(dataset), [text for _, text, _, _ in nodes])
    items = []
    for (node_id, text, doc_hash, metadata), vector in zip(nodes, vectors, strict=True):
        props = {"text": text, "doc_id": node_id, "document_id": str(document_id), "dataset_id": str(dataset.id), "doc_hash": doc_hash}
        # file chunks keep where they came from; web pages their title, description and address (zb website dataset)
        props.update({k: v for k, v in metadata.items() if k in VECTOR_METADATA})
        items.append({"id": node_id, "properties": props, "vector": vector})
    return items


def index_nodes(dataset: Dataset, document_id, nodes: list[tuple[str, str, str, dict]]) -> None:
    if dataset.indexing_technique == "high_quality":
        weaviate.add(weaviate.class_name(dataset), vector_items(dataset, document_id, nodes))


def segment_nodes(dataset: Dataset, segments, *, metadata: dict | None = None) -> list[tuple[str, str, str, dict]]:
    """Vector store nodes of segments: the segments themselves, or their child chunks (parent-child)."""
    nodes = []
    for segment in segments:
        if segment.answer is None and getattr(segment, "_children", None) is None and _is_hierarchical(segment):
            for child in ChildChunk.objects.filter(segment_id=segment.id).order_by("position"):
                nodes.append((child.index_node_id, child.content, child.index_node_hash, dict(metadata or {})))
        else:
            nodes.append((segment.index_node_id, segment.content, segment.index_node_hash, dict(metadata or {})))
    return nodes


def _is_hierarchical(segment: DocumentSegment) -> bool:
    return Document.objects.filter(id=segment.document_id, doc_form="hierarchical_model").exists()


def run(document_id, keep_existing: bool = False) -> None:
    """Index one document from its upload file. Errors mark the document, never raise.

    keep_existing: the indexing jobs (normal / priority) run on a document that already has chunks keep them, as
    Dify 1.20.0 does (flow zo): the old chunks turn to `indexing` and keep their vectors, the new ones follow them."""
    document = Document.objects.filter(id=document_id).first()
    if document is None or document.is_paused:
        return
    dataset = Dataset.objects.get(id=document.dataset_id)
    started = time.perf_counter()
    try:
        Document.objects.filter(id=document.id).update(indexing_status="parsing", processing_started_at=utcnow_seconds())
        parts = document_parts(document)
        _check_paused(document.id)
        Document.objects.filter(id=document.id).update(indexing_status="cleaning", parsing_completed_at=utcnow_seconds())
        mode, rules = process_rule_of(document)
        chunks = chunking.chunk_parts(parts, mode, rules, document.doc_form)
        _check_paused(document.id)
        Document.objects.filter(id=document.id).update(indexing_status="splitting", cleaning_completed_at=utcnow_seconds())
        segments = _save_segments(document, dataset, chunks, keep_existing)
        _check_paused(document.id)
        Document.objects.filter(id=document.id).update(
            indexing_status="indexing",
            splitting_completed_at=utcnow_seconds(),
            word_count=sum(len(c.content) for c in chunks),
            tokens=sum(tokens.for_dataset(dataset, c.content) for c in chunks),
        )
        _index_segments(document, dataset, segments, chunks)
        Document.objects.filter(id=document.id).update(
            indexing_status="completed", completed_at=utcnow_seconds(), error=None, indexing_latency=time.perf_counter() - started
        )
    except DocumentPaused:
        logger.info("document %s paused", document_id)
    except Exception as exc:  # noqa: BLE001 - the document keeps the error, as on Dify
        logger.exception("indexing document %s failed", document_id)
        Document.objects.filter(id=document.id).update(indexing_status="error", error=str(exc), stopped_at=utcnow_seconds())


def _save_segments(
    document: Document, dataset: Dataset, chunks: list[chunking.Chunk], keep_existing: bool = False
) -> list[DocumentSegment]:
    with transaction.atomic():
        old: list = []
        first = 1
        if keep_existing:
            existing = DocumentSegment.objects.filter(document_id=document.id)
            first = (existing.aggregate(top=Max("position"))["top"] or 0) + 1
            existing.update(status="indexing")
        else:
            old = list(DocumentSegment.objects.filter(document_id=document.id).values_list("index_node_id", flat=True))
            old += list(ChildChunk.objects.filter(document_id=document.id).values_list("index_node_id", flat=True))
            ChildChunk.objects.filter(document_id=document.id).delete()
            DocumentSegment.objects.filter(document_id=document.id).delete()
        now = utcnow_seconds()
        segments = []
        for position, chunk in enumerate(chunks, first):
            segment = DocumentSegment.objects.create(
                tenant_id=document.tenant_id,
                dataset_id=document.dataset_id,
                document_id=document.id,
                position=position,
                content=chunk.content,
                answer=getattr(chunk, "answer", None),
                word_count=len(chunk.content),
                tokens=tokens.for_dataset(dataset, chunk.content),
                index_node_id=str(uuid.uuid4()),
                index_node_hash=chunk.hash,
                hit_count=0,
                status="indexing",
                indexing_at=now,
                created_by=document.created_by,
            )
            for child_position, child in enumerate(chunk.children, 1):
                ChildChunk.objects.create(
                    tenant_id=document.tenant_id,
                    dataset_id=document.dataset_id,
                    document_id=document.id,
                    segment_id=segment.id,
                    position=child_position,
                    content=child.content,
                    word_count=len(child.content),
                    index_node_id=str(uuid.uuid4()),
                    index_node_hash=child.hash,
                    type="automatic",
                    created_by=document.created_by,
                )
            segments.append(segment)
    if old and dataset.indexing_technique == "high_quality":
        weaviate.delete_ids(weaviate.class_name(dataset), old)
    return segments


def _index_segments(document: Document, dataset: Dataset, segments: list[DocumentSegment], chunks: list[chunking.Chunk]) -> None:
    if dataset.indexing_technique == "high_quality":
        nodes = []
        for segment, chunk in zip(segments, chunks, strict=True):
            if chunk.children:
                for child in ChildChunk.objects.filter(segment_id=segment.id).order_by("position"):
                    nodes.append((child.index_node_id, child.content, child.index_node_hash, chunk.metadata))
            else:
                nodes.append((segment.index_node_id, segment.content, segment.index_node_hash, chunk.metadata))
        weaviate.add(weaviate.class_name(dataset), vector_items(dataset, document.id, nodes))
    else:
        keywords.add_segments(dataset, segments)
    now = utcnow_seconds()
    # Child chunks keep indexing_at and completed_at null (Dify 1.20.0, every state of flow l).
    DocumentSegment.objects.filter(id__in=[s.id for s in segments]).update(status="completed", completed_at=now)


__all__ = ["run", "parts_of", "document_parts", "index_nodes", "segment_nodes", "vector_items", "embedding_ref", "utcnow"]
