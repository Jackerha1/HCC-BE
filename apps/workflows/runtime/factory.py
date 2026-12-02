"""Builds graphon nodes for one workflow run with HCC-BE's integrations.

graphon (Apache-2.0, pinned with Dify 1.20.0) runs the graph and owns the built-in nodes. This
factory gives each node the services of this backend: code and templates in the sandbox, models
through the plugin daemon, HTTP calls through the SSRF proxy, built-in tools, knowledge retrieval
(a node of HCC-BE, graphon has none) and human input.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, cast

from django.conf import settings
from graphon.entities.base_node_data import BaseNodeData
from graphon.enums import BuiltinNodeTypes, NodeExecutionType
from graphon.nodes.answer.answer_node import AnswerNode
from graphon.nodes.base.node import Node
from graphon.nodes.code.code_node import CodeNode
from graphon.nodes.code.entities import CodeNodeData
from graphon.nodes.code.limits import CodeNodeLimits
from graphon.nodes.document_extractor.node import DocumentExtractorNode
from graphon.nodes.end.end_node import EndNode
from graphon.nodes.http_request.config import build_http_request_config
from graphon.nodes.http_request.entities import HttpRequestNodeData
from graphon.nodes.http_request.node import HttpRequestNode, HttpRequestNodeDependencies
from graphon.nodes.human_input.human_input_node import HumanInputNode
from graphon.nodes.if_else.if_else_node import IfElseNode
from graphon.nodes.iteration.iteration_node import IterationNode
from graphon.nodes.iteration.iteration_start_node import IterationStartNode
from graphon.nodes.list_operator.entities import ListOperatorNodeData
from graphon.nodes.list_operator.node import ListOperatorNode
from graphon.nodes.llm import LLMNode, LLMNodeData
from graphon.nodes.loop.loop_end_node import LoopEndNode
from graphon.nodes.loop.loop_node import LoopNode
from graphon.nodes.loop.loop_start_node import LoopStartNode
from graphon.nodes.parameter_extractor.entities import ParameterExtractorNodeData
from graphon.nodes.parameter_extractor.parameter_extractor_node import ParameterExtractorNode
from graphon.nodes.question_classifier import QuestionClassifierNode, QuestionClassifierNodeData, QuestionClassifierNodeDependencies
from graphon.nodes.start import StartNode
from graphon.nodes.template_transform.entities import TemplateTransformNodeData
from graphon.nodes.template_transform.template_transform_node import TemplateTransformNode
from graphon.nodes.tool.entities import ToolNodeData
from graphon.nodes.tool.tool_node import ToolNode
from graphon.nodes.variable_aggregator.entities import VariableAggregatorNodeData
from graphon.nodes.variable_aggregator.variable_aggregator_node import VariableAggregatorNode
from graphon.nodes.variable_assigner.v1.node import VariableAssignerNode as AssignerV1
from graphon.nodes.variable_assigner.v1.node_data import VariableAssignerData
from graphon.nodes.variable_assigner.v2.entities import VariableAssignerNodeData
from graphon.nodes.variable_assigner.v2.node import VariableAssignerNode as AssignerV2
from graphon.runtime.init_params import InitParams
from graphon.runtime.runtime_state import RuntimeState

from . import agent, files, http, llm, pipeline_nodes, sandbox, tools, triggers
from .knowledge import KnowledgeRetrievalNode, KnowledgeRetrievalNodeData


@dataclass
class RunServices:
    """Who runs the graph and what the nodes may use (one per run)."""

    tenant_id: str
    app_id: str
    user_id: str  # account id, or the end user's session id for app runs
    invoke_from: str = "debugger"
    memory: Any = None  # conversation memory of a chat run (PromptMessageMemory)
    hitl: Any = None  # human-input callback
    extras: dict = field(default_factory=dict)


class FormNode(HumanInputNode):
    """graphon's human-input node, telling the form callback its execution id (a version-1 form takes it as id)."""

    def _run(self):
        from apps.human_input.forms import EXECUTION_ID

        token = EXECUTION_ID.set(self.execution_id)
        try:
            yield from super()._run()
        finally:
            EXECUTION_ID.reset(token)


def code_limits() -> CodeNodeLimits:
    return CodeNodeLimits(max_string_length=settings.CODE_MAX_STRING_LENGTH, max_number=settings.CODE_MAX_NUMBER,
                          min_number=settings.CODE_MIN_NUMBER, max_precision=settings.CODE_MAX_PRECISION,
                          max_depth=settings.CODE_MAX_DEPTH, max_number_array_length=settings.CODE_MAX_NUMBER_ARRAY_LENGTH,
                          max_string_array_length=settings.CODE_MAX_STRING_ARRAY_LENGTH,
                          max_object_array_length=settings.CODE_MAX_OBJECT_ARRAY_LENGTH)


def http_config():
    return build_http_request_config(max_connect_timeout=settings.HTTP_REQUEST_MAX_CONNECT_TIMEOUT,
                                     max_read_timeout=settings.HTTP_REQUEST_MAX_READ_TIMEOUT,
                                     max_write_timeout=settings.HTTP_REQUEST_MAX_WRITE_TIMEOUT,
                                     max_binary_size=settings.HTTP_REQUEST_NODE_MAX_BINARY_SIZE,
                                     max_text_size=settings.HTTP_REQUEST_NODE_MAX_TEXT_SIZE,
                                     ssl_verify=settings.HTTP_REQUEST_NODE_SSL_VERIFY,
                                     ssrf_default_max_retries=settings.SSRF_DEFAULT_MAX_RETRIES)


def _payload(data: BaseNodeData | Mapping[str, Any]) -> dict[str, Any]:
    return data.model_dump(mode="python") if isinstance(data, BaseNodeData) else dict(data)


@dataclass
class NodeFactory:
    graph_config: Mapping[str, Any]
    init_params: InitParams
    runtime_state: RuntimeState
    services: RunServices

    # ------------------------------------------------------------ graphon's factory contract
    def with_runtime_state(self, runtime_state: RuntimeState) -> "NodeFactory":
        return replace(self, runtime_state=runtime_state)

    def with_graph_config(self, graph_config: Mapping[str, Any]) -> "NodeFactory":
        return replace(self, graph_config=graph_config, init_params=self.init_params.model_copy(update={"graph_config": graph_config}))

    def node_class(self, data: Mapping[str, Any]) -> type[Node]:
        node_type = data["type"]
        if node_type in triggers.NODE_CLASSES:
            return triggers.NODE_CLASSES[node_type]
        if node_type == "agent":
            return agent.AgentNode
        if node_type == "datasource":
            return pipeline_nodes.DatasourceNode
        if node_type == "knowledge-index":
            return pipeline_nodes.KnowledgeIndexNode
        if node_type == BuiltinNodeTypes.KNOWLEDGE_RETRIEVAL:
            return KnowledgeRetrievalNode
        if node_type == BuiltinNodeTypes.LEGACY_VARIABLE_AGGREGATOR:
            return VariableAggregatorNode  # the first type name of the aggregator; it runs (and reports) as variable-aggregator
        if node_type == BuiltinNodeTypes.VARIABLE_ASSIGNER:
            return AssignerV2 if ("items" in data or str(data.get("version") or "") == AssignerV2.version()) else AssignerV1
        classes = Node.get_node_type_classes_mapping().get(node_type)
        version = str(data.get("version") or "1")
        node_cls = classes.get(version) if classes else None
        if node_cls is None and classes:
            node_cls = classes.get("1") or next(iter(classes.values()))
        if node_cls is None:
            raise ValueError(f"No class mapping found for node type: {node_type}")
        return node_cls

    def validate_node(self, node_config) -> NodeExecutionType:
        data = _payload(node_config["data"])
        node_cls = self.node_class(data)
        if issubclass(node_cls, triggers.TriggerNode):
            triggers.TriggerNodeData.model_validate(data)
        elif node_cls is agent.AgentNode:
            agent.AgentNodeData.model_validate(data)
        elif node_cls is pipeline_nodes.DatasourceNode:
            pipeline_nodes.DatasourceNodeData.model_validate(data)
        elif node_cls is pipeline_nodes.KnowledgeIndexNode:
            pipeline_nodes.KnowledgeIndexNodeData.model_validate(data)
        elif node_cls is KnowledgeRetrievalNode:
            KnowledgeRetrievalNodeData.model_validate(data)
        elif node_cls is VariableAggregatorNode:
            VariableAggregatorNodeData.model_validate({**data, "type": BuiltinNodeTypes.VARIABLE_AGGREGATOR})
        elif node_cls is AssignerV1:
            VariableAssignerData.model_validate(data)
        elif node_cls is AssignerV2:
            VariableAssignerNodeData.model_validate(data)
        else:
            node_cls.validate_node_data(node_config["data"])
        return node_cls.execution_type

    def create_node(self, node_config) -> Node:
        node_id = str(node_config["id"])
        data = _payload(node_config["data"])
        node_cls = self.node_class(data)
        base: dict[str, Any] = {"node_id": node_id, "init_params": self.init_params, "runtime_state": self.runtime_state}
        s = self.services
        if isinstance(node_cls, type) and issubclass(node_cls, triggers.TriggerNode):
            return node_cls(data=triggers.TriggerNodeData.model_validate(data), **base)
        if node_cls is agent.AgentNode:
            return agent.AgentNode(data=agent.AgentNodeData.model_validate(data), **base, services=s)
        if node_cls is pipeline_nodes.DatasourceNode:
            return pipeline_nodes.DatasourceNode(data=pipeline_nodes.DatasourceNodeData.model_validate(data), **base, services=s)
        if node_cls is pipeline_nodes.KnowledgeIndexNode:
            return pipeline_nodes.KnowledgeIndexNode(data=pipeline_nodes.KnowledgeIndexNodeData.model_validate(data), **base, services=s)
        if node_cls is TemplateTransformNode:
            return TemplateTransformNode(data=TemplateTransformNodeData.model_validate(data), **base,
                                         jinja2_template_renderer=sandbox.SandboxJinja2Renderer(),
                                         max_output_length=settings.TEMPLATE_TRANSFORM_MAX_LENGTH)
        if node_cls is CodeNode:
            return CodeNode(data=CodeNodeData.model_validate(data), **base, code_executor=sandbox.SandboxCodeExecutor(),
                            code_limits=code_limits())
        if node_cls in (LLMNode, QuestionClassifierNode, ParameterExtractorNode):
            model = data.get("model") or {}
            instance = llm.DaemonLLM(tenant_id=s.tenant_id, app_id=s.app_id, user_id=s.user_id, provider=model.get("provider") or "",
                                     model=model.get("name") or "", parameters=model.get("completion_params") or {})
            memory = s.memory if data.get("memory") else None
            if node_cls is LLMNode:
                return LLMNode(data=LLMNodeData.model_validate(data), **base, model_instance=instance, memory=memory,
                               llm_file_saver=files.LLMFileSaver(s), prompt_message_serializer=llm.PromptSerializer(),
                               http_client=http.SsrfHttpClient(), jinja2_template_renderer=sandbox.SandboxJinja2Renderer(),
                               default_query_selector=("sys", "query"))
            if node_cls is QuestionClassifierNode:
                qc_deps = QuestionClassifierNodeDependencies(model_instance=instance, template_renderer=sandbox.SandboxJinja2Renderer(),
                                                          llm_file_saver=files.LLMFileSaver(s), memory=memory,
                                                          prompt_message_serializer=llm.PromptSerializer())
                return QuestionClassifierNode(data=QuestionClassifierNodeData.model_validate(data), **base, dependencies=qc_deps)
            return ParameterExtractorNode(data=ParameterExtractorNodeData.model_validate(data), **base, model_instance=instance,
                                          memory=memory, prompt_message_serializer=llm.PromptSerializer())
        if node_cls is HttpRequestNode:
            deps = HttpRequestNodeDependencies(tool_file_manager_factory=lambda: files.ToolFileManager(s), file_manager=files.FileManager(),
                                               file_reference_factory=files.FileReferenceFactory(s), http_client=http.SsrfHttpClient())
            return HttpRequestNode(data=HttpRequestNodeData.model_validate(data), **base, http_request_config=http_config(),
                                   dependencies=deps)
        if node_cls is ToolNode:
            return ToolNode(data=ToolNodeData.model_validate(data), **base, tool_file_manager=files.ToolFileManager(s),
                            runtime=tools.ToolRuntime(s))
        if node_cls is DocumentExtractorNode:
            return DocumentExtractorNode(data=node_cls.validate_node_data(node_config["data"]), **base, http_client=http.SsrfHttpClient())
        if node_cls is HumanInputNode:
            return FormNode(data=node_cls.validate_node_data(node_config["data"]), **base, hitl_callback=s.hitl)
        if node_cls is KnowledgeRetrievalNode:
            return KnowledgeRetrievalNode(data=KnowledgeRetrievalNodeData.model_validate(data), **base, services=s)
        if node_cls is AssignerV1:
            return AssignerV1(data=VariableAssignerData.model_validate(data), **base)
        if node_cls is AssignerV2:
            return AssignerV2(data=VariableAssignerNodeData.model_validate(data), **base)
        if node_cls is VariableAggregatorNode:
            return node_cls(data=VariableAggregatorNodeData.model_validate({**data, "type": BuiltinNodeTypes.VARIABLE_AGGREGATOR}), **base)
        if node_cls is ListOperatorNode:
            return ListOperatorNode(data=ListOperatorNodeData.model_validate(data), **base)
        if node_cls in (
            StartNode,
            EndNode,
            AnswerNode,
            IfElseNode,
            IterationNode,
            IterationStartNode,
            LoopNode,
            LoopStartNode,
            LoopEndNode,
        ):
            return cast(Any, node_cls)(data=node_cls.validate_node_data(node_config["data"]), **base)
        return cast(Any, node_cls)(data=node_cls.validate_node_data(node_config["data"]), **base)


def unrunnable_node_type(graph: Mapping[str, Any]) -> str | None:
    """The first node type of a graph that no node class runs (a workflow `agent_v2` node in this edition)."""
    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        node_type = data.get("type")
        if not node_type or node_type in triggers.NODE_CLASSES or node_type in ("agent", "datasource", "knowledge-index"):
            continue
        special = (BuiltinNodeTypes.KNOWLEDGE_RETRIEVAL, BuiltinNodeTypes.LEGACY_VARIABLE_AGGREGATOR, BuiltinNodeTypes.VARIABLE_ASSIGNER)
        if node_type in special or node.get("type") == "custom-note":
            continue
        if not Node.get_node_type_classes_mapping().get(node_type):
            return node_type
    return None
