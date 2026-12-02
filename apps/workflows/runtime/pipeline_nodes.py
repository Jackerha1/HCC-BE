"""The two nodes of RAG pipelines [Hợp đồng: node types `datasource` and `knowledge-index`, their data
fields and outputs as Dify 1.20.0 shows them]. graphon has neither.

datasource       root of a pipeline run. The run's chosen data source item (RunServices.extras["pipeline"])
                 becomes the node's input; outputs by source type:
                   local_file       {"file": <file>, "datasource_type"}
                   website_crawl    the page {"content", "description", "source_url", "title", "datasource_type"}
                   online_document  the page content read through the plugin {"content", "page_id", "title",
                                    ..., "workspace_id", "datasource_type"}
                   online_drive     {"file": <downloaded file>, "datasource_type"}
knowledge-index  last node: chunks from `index_chunk_variable_selector`. In a test run it previews them
                 ({"chunk_structure", "preview", "qa_preview", "total_segments"}); in a document run it writes the
                 segments of the run's document and indexes them.
"""

import threading
import uuid
from typing import Any, override

from graphon.entities.base_node_data import BaseNodeData
from graphon.enums import NodeExecutionType, NodeType, WorkflowNodeExecutionMetadataKey, WorkflowNodeExecutionStatus
from graphon.node_events.base import NodeRunResult
from graphon.nodes.base.node import Node
from pydantic import ConfigDict

FILE_ICON = "https://assets.dify.ai/images/File%20Upload.svg"


class DatasourceNodeData(BaseNodeData):
    model_config = ConfigDict(extra="allow")
    type: NodeType = "datasource"
    plugin_id: str = ""
    provider_name: str = ""
    provider_type: str = ""
    datasource_name: str | None = None
    datasource_parameters: dict[str, Any] | None = None
    datasource_configurations: dict[str, Any] | None = None


class KnowledgeIndexNodeData(BaseNodeData):
    model_config = ConfigDict(extra="allow")
    type: NodeType = "knowledge-index"
    chunk_structure: str = "text_model"
    index_chunk_variable_selector: list[str] = []
    indexing_technique: str | None = None
    embedding_model: str | None = None
    embedding_model_provider: str | None = None
    keyword_number: int | None = 10
    retrieval_model: dict | None = None


def datasource_item(tenant_id, data: DatasourceNodeData, cache: dict | None = None) -> dict:
    """The provider declaration of a datasource node, asked of the daemon once per run (`cache`): Dify reads
    it once for the node, and once more for each credential it decrypts (zb pipe:* side calls)."""
    from apps.datasources import plugin as dp

    if cache is None:
        return dp.provider(tenant_id, data.plugin_id, data.provider_name) or {}
    key = (data.plugin_id, data.provider_name)
    with cache.setdefault("lock", threading.Lock()):  # the engine thread and the run's own thread may ask together
        if key not in cache:
            cache[key] = dp.provider(tenant_id, data.plugin_id, data.provider_name) or {}
        return cache[key]


def datasource_icon(tenant_id, data: DatasourceNodeData, cache: dict | None = None) -> str | None:
    if data.provider_type == "local_file":
        return FILE_ICON
    from apps.datasources import plugin as dp

    item = datasource_item(tenant_id, data, cache)
    return dp.icon_url(tenant_id, (dp.declaration_of(item).get("identity") or {}).get("icon"))


class DatasourceNode(Node[DatasourceNodeData]):
    node_type = "datasource"
    execution_type = NodeExecutionType.ROOT

    def __init__(self, node_id: str, data: DatasourceNodeData, *, init_params, runtime_state, services) -> None:
        super().__init__(node_id=node_id, data=data, init_params=init_params, runtime_state=runtime_state)
        self._services = services

    @classmethod
    @override
    def version(cls) -> str:
        return "1"

    @classmethod
    def _extract_variable_selector_to_variable_mapping(cls, *, graph_config, node_id: str, node_data) -> dict:
        return {}

    @override
    def _run(self) -> NodeRunResult:
        from apps.rag_pipeline import datasource_runtime

        context = self._services.extras.get("pipeline") or {}
        info = dict(context.get("datasource_info") or {})
        cache = self._services.extras.setdefault("datasource_items", {})
        icon = datasource_icon(self._services.tenant_id, self.node_data, cache)
        shown = {**info, "icon": icon}
        try:
            item = None
            if self.node_data.provider_type != "local_file":
                item = datasource_item(self._services.tenant_id, self.node_data, cache)
            outputs, files = datasource_runtime.node_outputs(self._services, self.node_data, info, item=item)
        except Exception as exc:  # noqa: BLE001 - a failing data source fails the node, as any node error
            return NodeRunResult(status=WorkflowNodeExecutionStatus.FAILED, inputs=shown, error=str(exc), error_type=type(exc).__name__,
                                 metadata={WorkflowNodeExecutionMetadataKey.DATASOURCE_INFO: shown})
        return NodeRunResult(status=WorkflowNodeExecutionStatus.SUCCEEDED, inputs=shown, outputs=outputs, process_data={},
                             metadata={WorkflowNodeExecutionMetadataKey.DATASOURCE_INFO: shown})


class KnowledgeIndexNode(Node[KnowledgeIndexNodeData]):
    node_type = "knowledge-index"

    def __init__(self, node_id: str, data: KnowledgeIndexNodeData, *, init_params, runtime_state, services) -> None:
        super().__init__(node_id=node_id, data=data, init_params=init_params, runtime_state=runtime_state)
        self._services = services

    @classmethod
    @override
    def version(cls) -> str:
        return "1"

    @classmethod
    def _extract_variable_selector_to_variable_mapping(cls, *, graph_config, node_id: str, node_data) -> dict:
        data = node_data if isinstance(node_data, KnowledgeIndexNodeData) else KnowledgeIndexNodeData.model_validate(node_data)
        return {f"{node_id}.index_chunk_variable_selector": data.index_chunk_variable_selector}

    @override
    def _run(self) -> NodeRunResult:
        from apps.rag_pipeline import indexing

        segment = self.runtime_state.variable_pool.get(self.node_data.index_chunk_variable_selector)
        chunks = segment.to_object() if segment is not None else None
        context = self._services.extras.get("pipeline") or {}
        inputs = {"chunks": indexing.chunk_inputs(chunks)}
        if chunks is None:
            return NodeRunResult(status=WorkflowNodeExecutionStatus.FAILED, inputs=inputs, error="Chunks is required.")
        try:
            if context.get("document_id"):
                outputs = indexing.index_document(self._services, self.node_data, chunks, context)
            else:
                outputs = indexing.preview(self.node_data, chunks)
        except Exception as exc:  # noqa: BLE001 - indexing errors fail the node (and the document)
            return NodeRunResult(status=WorkflowNodeExecutionStatus.FAILED, inputs=inputs, error=str(exc), error_type=type(exc).__name__)
        return NodeRunResult(status=WorkflowNodeExecutionStatus.SUCCEEDED, inputs=inputs, outputs=outputs, process_data={})


def new_id() -> str:
    return str(uuid.uuid4())
