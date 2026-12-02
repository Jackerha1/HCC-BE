"""The knowledge-retrieval node [Hợp đồng: node type and data fields query_variable_selector, dataset_ids,
retrieval_mode, multiple_retrieval_config, single_retrieval_config, metadata_filtering_*; output
`result`]. graphon has no implementation of it; this one searches the datasets with the retrieval of
apps.retrieval (the same as hit testing) and answers each chunk as Dify's workflow node does:
{"content", "title", "files", "summary", "metadata": {"_source": "knowledge", dataset, document,
segment fields, "score", "position", "retriever_from": "workflow", ...}}."""

from typing import Any, override

from django.db.models import F
from graphon.entities.base_node_data import BaseNodeData
from graphon.enums import BuiltinNodeTypes, NodeType, WorkflowNodeExecutionMetadataKey, WorkflowNodeExecutionStatus
from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.node_events.base import NodeRunResult
from graphon.nodes.base.node import Node
from graphon.variables.segments import ArrayObjectSegment
from pydantic import Field


class KnowledgeRetrievalNodeData(BaseNodeData):
    type: NodeType = BuiltinNodeTypes.KNOWLEDGE_RETRIEVAL
    query_variable_selector: list[str] | None = None
    query_attachment_selector: list[str] | None = None
    dataset_ids: list[str] = Field(default_factory=list)
    retrieval_mode: str = "multiple"
    multiple_retrieval_config: dict[str, Any] | None = None
    single_retrieval_config: dict[str, Any] | None = None
    metadata_filtering_mode: str | None = "disabled"
    metadata_filtering_conditions: dict[str, Any] | None = None
    metadata_model_config: dict[str, Any] | None = None
    vision: dict[str, Any] | None = None


def _usage() -> dict:
    return LLMUsage.empty_usage().model_dump(mode="json")


class KnowledgeRetrievalNode(Node[KnowledgeRetrievalNodeData]):
    node_type = BuiltinNodeTypes.KNOWLEDGE_RETRIEVAL

    def __init__(self, node_id: str, data: KnowledgeRetrievalNodeData, *, init_params, runtime_state, services) -> None:
        super().__init__(node_id=node_id, data=data, init_params=init_params, runtime_state=runtime_state)
        self._services = services

    @classmethod
    @override
    def version(cls) -> str:
        return "1"

    @classmethod
    def _extract_variable_selector_to_variable_mapping(cls, *, graph_config, node_id: str, node_data) -> dict:
        data = node_data if isinstance(node_data, KnowledgeRetrievalNodeData) else KnowledgeRetrievalNodeData.model_validate(node_data)
        return {f"{node_id}.query": data.query_variable_selector} if data.query_variable_selector else {}

    @override
    def _run(self) -> NodeRunResult:
        query = ""
        if self.node_data.query_variable_selector:
            segment = self.runtime_state.variable_pool.get(self.node_data.query_variable_selector)
            query = segment.text if segment is not None else ""
        inputs = {"query": query}
        metadata = {WorkflowNodeExecutionMetadataKey.TOTAL_TOKENS: 0, WorkflowNodeExecutionMetadataKey.TOTAL_PRICE: "0.0",
                    WorkflowNodeExecutionMetadataKey.CURRENCY: "USD"}
        if not query:
            return NodeRunResult(status=WorkflowNodeExecutionStatus.FAILED, inputs=inputs, error="Query is required.")
        try:
            result = self._retrieve(query)
        except Exception as exc:  # noqa: BLE001 - a failed retrieval fails the node, as any node error
            return NodeRunResult(status=WorkflowNodeExecutionStatus.FAILED, inputs=inputs, error=str(exc), error_type=type(exc).__name__)
        return NodeRunResult(status=WorkflowNodeExecutionStatus.SUCCEEDED, inputs=inputs, process_data={"usage": _usage()},
                             outputs={"result": ArrayObjectSegment(value=result)}, metadata=metadata, llm_usage=LLMUsage.empty_usage())

    def _retrieve(self, query: str) -> list[dict]:
        config = self.node_data.multiple_retrieval_config or {}
        return retrieve_results(self._services.tenant_id, self.node_data.dataset_ids, query, top_k=int(config.get("top_k") or 4),
                                threshold=config.get("score_threshold"), reranking_enable=bool(config.get("reranking_enable")))

def retrieve_results(tenant_id, dataset_ids, query: str, *, top_k: int, threshold, reranking_enable: bool,
                     retriever_from: str = "workflow") -> list[dict]:
    """Segments of the datasets that match the query, best first, in the shape a knowledge retrieval answers
    (also the agent backend's knowledge search, `/inner/api/knowledge/retrieve`)."""
    from apps.datasets.models import Dataset, Document, DocumentSegment
    from apps.retrieval import search

    datasets = list(Dataset.objects.filter(id__in=list(dataset_ids), tenant_id=tenant_id))
    found: list[tuple[Any, dict]] = []
    for dataset in datasets:
        model = dict(dataset.retrieval_model or {})
        model.update({"top_k": top_k, "score_threshold_enabled": threshold is not None, "score_threshold": threshold})
        if not reranking_enable:
            model.update({"reranking_enable": False})
        # a hierarchical dataset finds child chunks: each counts for its parent segment
        for entry in search.by_segment(dataset, search.retrieve(dataset, query, model)):
            found.append((dataset, entry))
    found.sort(key=lambda pair: pair[1]["score"], reverse=True)
    out: list[dict] = []
    for dataset, entry in found[:top_k]:
        segment, score = entry["segment"], entry["score"]
        document = Document.objects.filter(id=segment.document_id).first()
        DocumentSegment.objects.filter(id=segment.id).update(hit_count=F("hit_count") + 1)
        out.append({
            "metadata": {
                "_source": "knowledge", "dataset_id": str(dataset.id), "dataset_name": dataset.name,
                "document_id": str(segment.document_id), "document_name": document.name if document else "",
                "data_source_type": document.data_source_type if document else None, "segment_id": str(segment.id),
                "retriever_from": retriever_from, "score": score, "child_chunks": entry["children"],
                "segment_hit_count": segment.hit_count, "segment_word_count": segment.word_count,
                "segment_position": segment.position, "segment_index_node_hash": segment.index_node_hash,
                "doc_metadata": document.doc_metadata if document else None, "position": len(out) + 1,
            },
            "title": document.name if document else "", "files": None, "content": segment.content, "summary": None,
        })
    return out
