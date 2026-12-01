"""Retrieval over one dataset [Hợp đồng: retrieval_model search_method, reranking_*, weights, top_k,
score_threshold*, metadata_filtering_conditions].

Behaviour measured on Dify 1.20.0 (parity flows l, m):
  semantic_search   nearest vectors, score = 1 - cosine distance (Weaviate's float32 distance)
  full_text_search  BM25 over chunk text, score = Weaviate's float32 BM25 score
  hybrid_search     both searches merged (one entry per chunk, the higher score kept), then reranked
  keyword_search    economy datasets (any method on an economy dataset searches keywords), score 0
  reranking_model   the rerank model's score replaces the search score (threshold on that score)
  weighted_score    vector_weight * search score + keyword_weight * TF-IDF cosine of the jieba
                    keywords of query and chunk (IDF over the candidates)
  parent-child      chunks are child chunks; each parent comes back once with its matching children,
                    scored by its best child
"""

import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from apps.datasets.models import ChildChunk, Dataset, Document, DocumentSegment
from apps.indexing import keywords, runner
from apps.indexing import model_calls as models
from apps.vdb import weaviate

from . import metadata_filter


@dataclass
class Hit:
    node_id: str
    text: str
    score: float
    document_id: str
    children: list = field(default_factory=list)


def _f32(value) -> float:
    return float(np.float32(value))


def _semantic(dataset: Dataset, query: str, top_k: int, threshold: float | None, document_ids) -> list[Hit]:
    vector = models.embed_query(runner.embedding_ref(dataset), query)
    rows = weaviate.search_vector(weaviate.class_name(dataset), vector, top_k, document_ids)
    hits = [
        Hit(
            r["properties"].get("doc_id") or r["id"],
            r["properties"].get("text", ""),
            1 - _f32(r["distance"]),
            r["properties"].get("document_id", ""),
        )
        for r in rows
    ]
    if threshold is not None:
        hits = [h for h in hits if h.score >= threshold]
    return hits


def _full_text(dataset: Dataset, query: str, top_k: int, document_ids) -> list[Hit]:
    rows = weaviate.search_bm25(weaviate.class_name(dataset), query, top_k, document_ids)
    return [
        Hit(
            r["properties"].get("doc_id") or r["id"],
            r["properties"].get("text", ""),
            _f32(r["score"]),
            r["properties"].get("document_id", ""),
        )
        for r in rows
    ]


def _keyword(dataset: Dataset, query: str, top_k: int, document_ids) -> list[Hit]:
    hits = []
    for node_id in keywords.search(dataset, query, top_k if document_ids is None else 10_000):
        segment = DocumentSegment.objects.filter(dataset_id=dataset.id, index_node_id=node_id, enabled=True).first()
        if segment is None or (document_ids is not None and str(segment.document_id) not in document_ids):
            continue
        hits.append(Hit(node_id, segment.content, 0.0, str(segment.document_id)))
    return hits[:top_k]


def _dedupe(hits: list[Hit]) -> list[Hit]:
    best: dict[str, Hit] = {}
    order: list[str] = []
    for hit in hits:
        if hit.node_id not in best:
            order.append(hit.node_id)
            best[hit.node_id] = hit
        elif hit.score > best[hit.node_id].score:
            best[hit.node_id] = hit
    return [best[n] for n in order]


def _tfidf_scores(query: str, texts: list[str]) -> list[float]:
    # Top 10 keywords of each text: this reproduces Dify 1.20.0's weighted scores exactly (flow m, 12
    # records); taking every keyword does not. The query is short enough for the limit not to matter there.
    query_words = list(keywords.extract(query, 10))
    docs_words = [list(keywords.extract(t, 10)) for t in texts]
    total = len(docs_words)
    vocabulary = {w for words in docs_words for w in words}
    idf = {w: math.log((1 + total) / (1 + sum(1 for words in docs_words if w in words))) + 1 for w in vocabulary}

    def weights(words):
        return {w: c * idf.get(w, 0) for w, c in Counter(words).items()}

    q = weights(query_words)
    out = []
    for words in docs_words:
        d = weights(words)
        shared = set(q) & set(d)
        numerator = sum(q[w] * d[w] for w in shared)
        denominator = math.sqrt(sum(v * v for v in q.values())) * math.sqrt(sum(v * v for v in d.values()))
        out.append(float(numerator) / denominator if denominator else 0.0)
    return out


def _rerank_model(dataset_tenant: str, model: dict, query: str, hits: list[Hit], threshold: float | None, top_n: int) -> list[Hit]:
    if not hits:
        return []
    ref = models.ModelRef(dataset_tenant, model.get("reranking_provider_name") or "", model.get("reranking_model_name") or "", "rerank")
    ranked = models.rerank(ref, query, [h.text for h in hits], threshold, top_n)
    out = []
    for item in ranked:
        hit = hits[item["index"]]
        out.append(Hit(hit.node_id, hit.text, item["score"], hit.document_id))
    return out


def _weighted(weights: dict, query: str, hits: list[Hit], threshold: float | None, top_n: int) -> list[Hit]:
    vector_weight = (weights.get("vector_setting") or {}).get("vector_weight", 0.7)
    keyword_weight = (weights.get("keyword_setting") or {}).get("keyword_weight", 0.3)
    scores = _tfidf_scores(query, [h.text for h in hits])
    out = []
    for hit, keyword_score in zip(hits, scores, strict=True):
        score = vector_weight * hit.score + keyword_weight * keyword_score
        if threshold and score < threshold:
            continue
        out.append(Hit(hit.node_id, hit.text, score, hit.document_id))
    out.sort(key=lambda h: h.score, reverse=True)
    return out[:top_n]


def retrieve(dataset: Dataset, query: str, retrieval_model: dict, document_ids: list[str] | None = None) -> list[Hit]:
    method = retrieval_model.get("search_method") or "semantic_search"
    top_k = int(retrieval_model.get("top_k") or 4)
    threshold = retrieval_model.get("score_threshold") if retrieval_model.get("score_threshold_enabled") else None
    conditions = retrieval_model.get("metadata_filtering_conditions")
    if conditions:
        allowed = metadata_filter.document_ids(dataset, conditions)
        document_ids = allowed if document_ids is None else [d for d in document_ids if d in set(allowed)]
        if not document_ids:
            return []
    if dataset.indexing_technique == "economy":
        return _keyword(dataset, query, top_k, document_ids)
    if method == "keyword_search":
        return []
    rerank = retrieval_model.get("reranking_enable") and retrieval_model.get("reranking_mode") != "weighted_score"
    if method == "semantic_search":
        hits = _semantic(dataset, query, top_k, None if rerank else threshold, document_ids)
    elif method == "full_text_search":
        hits = _full_text(dataset, query, top_k, document_ids)
    else:
        hits = _dedupe(_semantic(dataset, query, top_k, None, document_ids) + _full_text(dataset, query, top_k, document_ids))
    mode = retrieval_model.get("reranking_mode") or "reranking_model"
    if method == "hybrid_search" and mode == "weighted_score" and retrieval_model.get("weights"):
        return _weighted(retrieval_model["weights"], query, hits, threshold, top_k)
    if (
        retrieval_model.get("reranking_enable")
        and mode == "reranking_model"
        and (retrieval_model.get("reranking_model") or {}).get("reranking_model_name")
    ):
        return _rerank_model(str(dataset.tenant_id), retrieval_model["reranking_model"], query, hits, threshold, top_k)
    return hits[:top_k]


# ---------------------------------------------------------------------------------------- records


def by_segment(dataset: Dataset, hits: list[Hit]) -> list[dict]:
    """Hits grouped by segment, best first: {segment, score, children}. A child chunk hit (hierarchical
    dataset) counts for its parent segment, whose score is the best of its children."""
    parents: dict[str, dict] = {}
    order: list[str] = []
    for hit in hits:
        segment = DocumentSegment.objects.filter(dataset_id=dataset.id, index_node_id=hit.node_id).first()
        child = None
        if segment is None:
            child = ChildChunk.objects.filter(dataset_id=dataset.id, index_node_id=hit.node_id).first()
            if child is None:
                continue
            segment = DocumentSegment.objects.filter(id=child.segment_id).first()
            if segment is None:
                continue
        if not segment.enabled or segment.status != "completed":
            continue
        key = str(segment.id)
        if key not in parents:
            order.append(key)
            parents[key] = {"segment": segment, "score": hit.score, "children": []}
        entry = parents[key]
        entry["score"] = max(entry["score"], hit.score)
        if child is not None:
            entry["children"].append({"id": str(child.id), "content": child.content, "position": child.position, "score": hit.score})
    return [parents[key] for key in sorted(order, key=lambda k: parents[k]["score"], reverse=True)]


def records(dataset: Dataset, hits: list[Hit]) -> list[dict]:
    """Hit testing records: one per segment (parents with their matching child chunks), best first."""
    from apps.datasets import fields

    out = []
    for entry in by_segment(dataset, hits):
        segment = entry["segment"]
        document = Document.objects.filter(id=segment.document_id).first()
        data = fields.segment_dict(segment, children=False)
        for name in ("child_chunks", "attachments", "summary", "updated_at", "updated_by"):
            data.pop(name, None)
        data["sign_content"] = None
        data["keywords"] = segment.keywords or []
        data["document"] = (
            {
                "id": str(document.id),
                "data_source_type": document.data_source_type,
                "name": document.name,
                "doc_type": document.doc_type,
                "doc_metadata": document.doc_metadata,
            }
            if document
            else None
        )
        children = sorted(entry["children"], key=lambda c: c["score"], reverse=True)
        out.append(
            {"segment": data, "child_chunks": children, "score": entry["score"], "tsne_position": None, "files": [], "summary": None}
        )
    return out
