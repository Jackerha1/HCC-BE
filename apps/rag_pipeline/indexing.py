"""What the knowledge-index node does with chunks [Hợp đồng: chunk structures `text_model`,
`hierarchical_model`, `qa_model` and the node outputs of Dify 1.20.0].

Chunks arrive as the chunker tools (or a code node) produce them:
  text_model          ["chunk", ...]  or  {"general_chunks": [...]}
  hierarchical_model  {"parent_mode", "parent_child_chunks": [{"parent_content", "child_contents": [...]}]}
  qa_model            {"qa_chunks": [{"question", "answer"}]}
A test run previews them; a document run (published pipeline) writes them as the document's segments
(child chunks, answers) and indexes them like a classic document.
"""

import time
from typing import Any

from apps.datasets.models import Dataset, Document, DocumentSegment
from apps.indexing import chunking, runner, tokens
from apps.indexing.model_calls import text_hash
from core.timefmt import utcnow_seconds

PREVIEW_LIMIT = 10


def _general(chunks: Any) -> list[str]:
    if isinstance(chunks, dict):
        chunks = chunks.get("general_chunks") or []
    return [c if isinstance(c, str) else (c or {}).get("content", "") for c in chunks or []]


def _parent_child(chunks: Any) -> tuple[str, list[dict]]:
    if not isinstance(chunks, dict):
        return "paragraph", []
    items = list(chunks.get("parent_child_chunks") or [])
    mode = chunks.get("parent_mode") or next((i.get("parent_mode") for i in items if i.get("parent_mode")), None) or "paragraph"
    return mode, items


def _qa(chunks: Any) -> list[dict]:
    if isinstance(chunks, dict):
        return list(chunks.get("qa_chunks") or [])
    return list(chunks or [])


def chunk_inputs(chunks: Any) -> Any:
    """The node's recorded input: the chunks as they came."""
    return chunks


def preview(data, chunks: Any) -> dict:
    structure = data.chunk_structure
    if structure == "hierarchical_model":
        mode, items = _parent_child(chunks)
        shown = [{"content": item.get("parent_content"), "child_chunks": list(item.get("child_contents") or [])} for item in items]
        return {"chunk_structure": structure, "parent_mode": mode, "preview": shown[:PREVIEW_LIMIT], "qa_preview": [],
                "total_segments": len(items)}
    if structure == "qa_model":
        items = _qa(chunks)
        pairs = [{"question": q.get("question"), "answer": q.get("answer")} for q in items]
        return {"chunk_structure": structure, "preview": [], "qa_preview": pairs[:PREVIEW_LIMIT], "total_segments": len(items)}
    texts = _general(chunks)
    return {"chunk_structure": structure, "preview": [{"content": t} for t in texts][:PREVIEW_LIMIT], "qa_preview": [],
            "total_segments": len(texts)}


def to_chunks(data, chunks: Any) -> list[chunking.Chunk]:
    structure = data.chunk_structure
    out: list[chunking.Chunk] = []
    if structure == "hierarchical_model":
        _mode, items = _parent_child(chunks)
        for item in items:
            children = [_chunk(c) for c in item.get("child_contents") or [] if c]
            parent = _chunk(item.get("parent_content") or "")
            parent.children = children
            out.append(parent)
    elif structure == "qa_model":
        for item in _qa(chunks):
            chunk = _chunk(item.get("question") or "")
            chunk.answer = item.get("answer") or ""  # type: ignore[attr-defined]
            out.append(chunk)
    else:
        out = [_chunk(t) for t in _general(chunks) if t]
    return out


def _chunk(text: str) -> chunking.Chunk:
    return chunking.Chunk(text, text_hash(text), {}, raw=text)


def index_document(services, data, chunks: Any, context: dict) -> dict:
    """Write the run's document from the chunks and index it; answers what the node outputs."""
    started = time.perf_counter()
    document = Document.objects.get(id=context["document_id"])
    dataset = Dataset.objects.get(id=document.dataset_id)
    items = to_chunks(data, chunks)
    rule_id = document.dataset_process_rule_id
    if data.chunk_structure == "hierarchical_model":
        import json

        from apps.datasets.models import DatasetProcessRule

        mode, _items = _parent_child(chunks)
        rule_id = DatasetProcessRule.objects.create(dataset_id=dataset.id, mode="hierarchical", rules=json.dumps({"parent_mode": mode}),
                                                    created_by=document.created_by).id
    Document.objects.filter(id=document.id).update(indexing_status="indexing", doc_form=data.chunk_structure,
                                                   dataset_process_rule_id=rule_id)
    document.refresh_from_db()
    segments = runner._save_segments(document, dataset, items)
    runner._index_segments(document, dataset, segments, items)
    # a pipeline's chunks keep no indexing time (za published-run state: indexing_at null, completed_at set)
    DocumentSegment.objects.filter(document_id=document.id).update(indexing_at=None)
    Document.objects.filter(id=document.id).update(indexing_status="completed", completed_at=utcnow_seconds(), error=None,
                                                   word_count=sum(len(c.content) for c in items),
                                                   indexing_latency=time.perf_counter() - started)
    _ = tokens
    return {"dataset_id": str(dataset.id), "dataset_name": dataset.name, "batch": document.batch, "document_id": str(document.id),
            "document_name": document.name, "created_at": int(document.created_at.timestamp()) if document.created_at else None,
            "display_status": "completed"}
