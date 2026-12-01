"""Tool runtime of graphon's tool node: resolves the node's provider and tool through apps.tools and
turns the tool's messages into graphon's messages. The node's `tool_configurations` (form parameters
set on the canvas) are passed with the parameters the node computes, as in Dify (flow ya-tools: the
simple_code language and the webscraper user agent come from them); workflow tools take only their
llm parameters."""

from collections.abc import Generator, Mapping
from dataclasses import dataclass
from typing import Any

from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.nodes.tool.exc import ToolRuntimeInvocationError, ToolRuntimeResolutionError
from graphon.nodes.tool_runtime_entities import ToolRuntimeHandle, ToolRuntimeMessage, ToolRuntimeParameter

from apps.tools import runtime as tools_runtime

from . import files

M = ToolRuntimeMessage


@dataclass
class _Handle:
    target: Any
    configurations: dict
    node_id: str


def _text(text: str) -> ToolRuntimeMessage:
    return M(type=M.MessageType.TEXT, message=M.TextMessage(text=text))


class ToolRuntime:
    def __init__(self, services):
        self.services = services

    def get_runtime(self, *, node_id: str, node_data, variable_pool=None, node_execution_id: str | None = None) -> ToolRuntimeHandle:
        provider_type = getattr(node_data.provider_type, "value", node_data.provider_type)
        try:
            target = tools_runtime.cached_resolve(self.services.extras.setdefault("tool_targets", {}), self.services.tenant_id,
                                                  str(provider_type), node_data.provider_id, node_data.tool_name)
        except tools_runtime.ToolMissing as exc:
            raise ToolRuntimeResolutionError(str(exc)) from exc
        configurations = dict(getattr(node_data, "tool_configurations", None) or {})
        return ToolRuntimeHandle(raw=_Handle(target, configurations, node_id))

    def get_runtime_parameters(self, *, tool_runtime: ToolRuntimeHandle):
        handle: _Handle = tool_runtime.raw  # type: ignore[assignment]
        return [ToolRuntimeParameter(name=p.get("name"), required=bool(p.get("required"))) for p in handle.target.parameters]

    def invoke(self, *, tool_runtime: ToolRuntimeHandle, tool_parameters: Mapping[str, Any], workflow_call_depth: int,
               provider_name: str) -> Generator[ToolRuntimeMessage]:
        handle: _Handle = tool_runtime.raw  # type: ignore[assignment]
        target = handle.target
        params = dict(tool_parameters)
        if target.kind != "workflow":
            declared = {p.get("name"): p for p in target.parameters}
            for name, value in handle.configurations.items():
                if name in declared and name not in params:
                    params[name] = _form_value(value)
        s = self.services
        ctx = tools_runtime.CallContext(tenant_id=s.tenant_id, user_id=s.user_id, app_id=s.app_id, call_depth=workflow_call_depth + 1,
                                        invoke_from=s.invoke_from)
        return self._messages(target, params, ctx)

    def _messages(self, target, params, ctx) -> Generator[ToolRuntimeMessage]:
        try:
            for kind, payload in tools_runtime.invoke(target, params, ctx):
                message = self._convert(kind, payload)
                if message is not None:
                    yield message
        except (tools_runtime.ToolInvokeError, tools_runtime.ToolMissing) as exc:
            raise ToolRuntimeInvocationError(str(exc)) from exc

    def _convert(self, kind: str, payload) -> ToolRuntimeMessage | None:
        if kind == "text":
            return _text(str(payload))
        if kind == "json":
            return M(type=M.MessageType.JSON, message=M.JsonMessage(json_object=payload))
        if kind == "variable":
            name, value = payload
            return M(type=M.MessageType.VARIABLE, message=M.VariableMessage(variable_name=name, variable_value=value))
        if kind == "link":
            return M(type=M.MessageType.LINK, message=M.TextMessage(text=str(payload or "")))
        if kind == "log":
            return None
        return None

    def get_usage(self, *, tool_runtime: ToolRuntimeHandle) -> LLMUsage:
        return LLMUsage.empty_usage()

    def build_file_reference(self, *, mapping: Mapping[str, Any]):
        return files.from_mapping(self.services.tenant_id, mapping)


def _form_value(value):
    """A canvas form value: either the bare value or {"type": "constant", "value": ...}."""
    if isinstance(value, dict) and "value" in value and value.get("type") in ("constant", "mixed", "variable"):
        return value["value"]
    return value
