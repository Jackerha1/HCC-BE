"""The agent node: an agent strategy of a plugin, run by the daemon (dispatch/agent_strategy/invoke)
[Hợp đồng: node data fields, the agent_log event, outputs, execution metadata]. graphon has no agent
node; the strategy calls the model and the tools back through the inner API.

Measured on Dify 1.20.0 (flow yc-agent, langgenius/agent 0.0.52):
- the strategy gets the node's parameters: strings with {{#node.var#}} rendered, the model as the
  model selector's value with the model's schema (entity) and no history, the tools as tool entities
  (identity, declared parameters, description: the canvas's extra.description for the model,
  provider type, runtime parameters: the values the canvas fixed)
- the node's inputs show the parameters as rendered, each tool's parameters as {name: value or null}
- a log message of the plugin becomes an agent_log event (node_execution_id = the node id); a log
  whose metadata names a provider gets its icon: a model provider's icon file, a plugin tool
  provider's icon links (light and dark), otherwise the strategy plugin's icon file
- text messages stream as the node's text; the closing JSON {"execution_metadata": {...}} gives the
  node's tokens, price and currency
- outputs: text, files [], json = the agent logs (last state of each, in order of first appearance) and
  {"data": [the strategy's other JSON messages]}, usage (the execution metadata, prices as decimal text);
  execution metadata: currency, total_price, total_tokens, tool_info {agent_strategy, icon}, agent_log
- a provider the daemon does not know fails the node: "Failed to get agent strategy: <daemon error>"
"""

import re
from collections.abc import Generator
from typing import Any, override

from graphon.entities.base_node_data import BaseNodeData
from graphon.enums import WorkflowNodeExecutionMetadataKey as Meta
from graphon.enums import WorkflowNodeExecutionStatus
from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.node_events import AgentLogEvent, StreamChunkEvent, StreamCompletedEvent
from graphon.node_events.base import NodeRunResult
from graphon.nodes.base.node import Node
from pydantic import ConfigDict, Field

from apps.plugins import daemon

TEMPLATE = re.compile(r"\{\{#([a-zA-Z0-9_]{1,50}(?:\.[a-zA-Z0-9_]{1,50}){1,10})#\}\}")


class AgentNodeData(BaseNodeData):
    model_config = ConfigDict(extra="allow")
    type: str = "agent"
    agent_strategy_provider_name: str = ""
    agent_strategy_name: str = ""
    agent_strategy_label: str = ""
    plugin_unique_identifier: str | None = None
    agent_parameters: dict[str, Any] = Field(default_factory=dict)


PRICE_KEYS = ("prompt_unit_price", "prompt_price_unit", "prompt_price", "completion_unit_price", "completion_price_unit",
              "completion_price", "total_price")


def _usage(metadata: dict) -> dict:
    """The strategy's execution metadata as the node's `usage` output (prices as decimal text)."""
    from decimal import Decimal

    # as each value came: a float 0.0 reads "0.0", a decimal text "0" stays "0" (yc: function_calling / ReAct)
    out: dict[str, Any] = {k: str(Decimal(str(metadata[k] if metadata.get(k) is not None else 0))) for k in PRICE_KEYS}
    out.update(prompt_tokens=metadata.get("prompt_tokens", 0), completion_tokens=metadata.get("completion_tokens", 0),
               total_tokens=metadata.get("total_tokens", 0), currency=metadata.get("currency", ""), latency=metadata.get("latency", 0.0),
               time_to_first_token=None, time_to_generate=None)
    return out


def _split(provider: str) -> tuple[str, str]:
    plugin_id, _, short = provider.rpartition("/")
    return plugin_id, short


def strategy_provider(tenant_id, provider: str, cache: dict | None = None) -> dict:
    """The daemon's agent strategy provider (once per run); raises daemon.DaemonError."""
    key = ("agent_strategy", provider)
    if cache is not None and key in cache:
        found = cache[key]
        if isinstance(found, Exception):
            raise found
        return found
    plugin_id, short = _split(provider)
    try:
        found = daemon.request("GET", str(tenant_id), "management/agent_strategy", params={"provider": short, "plugin_id": plugin_id})
    except daemon.DaemonError as exc:
        if cache is not None:
            cache[key] = exc
        raise
    if cache is not None:
        cache[key] = found
    return found


def strategy_display(tenant_id, data: dict, cache: dict | None = None) -> dict:
    """`agent_strategy` of the node_started event: the strategy name and its plugin's icon file."""
    try:
        provider = strategy_provider(tenant_id, str(data.get("agent_strategy_provider_name") or ""), cache)
        icon = ((provider.get("declaration") or {}).get("identity") or {}).get("icon")
    except daemon.DaemonError:
        icon = None
    return {"icon": icon, "name": data.get("agent_strategy_name")}


class AgentNode(Node[AgentNodeData]):
    node_type = "agent"

    def __init__(self, node_id: str, data: AgentNodeData, *, init_params, runtime_state, services) -> None:
        super().__init__(node_id=node_id, data=data, init_params=init_params, runtime_state=runtime_state)
        self._services = services

    @classmethod
    @override
    def version(cls) -> str:
        return "1"

    @classmethod
    def _extract_variable_selector_to_variable_mapping(cls, *, graph_config, node_id: str, node_data) -> dict:
        data = node_data if isinstance(node_data, AgentNodeData) else AgentNodeData.model_validate(node_data)
        out: dict[str, list[str]] = {}
        for name, param in (data.agent_parameters or {}).items():
            value = (param or {}).get("value")
            if (param or {}).get("type") == "variable" and isinstance(value, list):
                out[f"{node_id}.{name}"] = list(value)
            elif isinstance(value, str):
                for match in TEMPLATE.finditer(value):
                    out[f"{node_id}.#{match.group(1)}#"] = match.group(1).split(".")
        return out

    # ------------------------------------------------------------ parameters
    def _render(self, text: str) -> str:
        pool = self.runtime_state.variable_pool

        def value(match) -> str:
            segment = pool.get(match.group(1).split("."))
            return segment.text if segment is not None else match.group(0)

        return TEMPLATE.sub(value, text)

    def _value(self, param: dict) -> Any:
        kind, value = param.get("type"), param.get("value")
        if kind == "variable" and isinstance(value, list):
            segment = self.runtime_state.variable_pool.get(value)
            return segment.value if segment is not None else None
        if isinstance(value, str):
            return self._render(value)
        return value

    def _model(self, value: dict) -> dict:
        from apps.models import providers as P
        from apps.models import runtime

        tenant = self._services.tenant_id
        provider, model = value.get("provider") or "", value.get("model") or ""
        entry = P.find(tenant, provider)
        credentials = runtime.credentials_for(tenant, entry, model, "llm") if entry else None
        schema = runtime.model_schema(tenant, entry, model, "llm", credentials or {}) if entry else None
        return {"provider": provider, "model": model, "model_type": value.get("model_type") or "llm", "mode": value.get("mode") or "chat",
                "completion_params": value.get("completion_params") or {}, "entity": schema, "history_prompt_messages": []}

    def _tools(self, value: list) -> tuple[list, list]:
        """(tool entities for the strategy, the tools as the node's inputs show them)."""
        from apps.tools import runtime as tools_rt

        entities, shown = [], []
        for tool in value or []:
            if not tool.get("enabled", True):
                continue
            settings = {name: (spec or {}).get("value", {}).get("value") if isinstance((spec or {}).get("value"), dict)
                        else (spec or {}).get("value") for name, spec in (tool.get("parameters") or {}).items()}
            fixed = {name: settings[name] for name, spec in (tool.get("parameters") or {}).items() if not (spec or {}).get("auto")}
            shown.append({**{k: v for k, v in tool.items() if k != "parameters"}, "parameters": settings})
            try:
                target = tools_rt.resolve(self._services.tenant_id, str(tool.get("type") or ""), str(tool.get("provider_name") or ""),
                                          str(tool.get("tool_name") or ""))
            except tools_rt.ToolMissing:
                continue
            label = {"en_US": tool.get("tool_label") or tool.get("tool_name")}
            description = (tool.get("extra") or {}).get("description") or tool.get("tool_description") or ""
            entities.append({
                "identity": {"author": "", "name": tool.get("tool_name"), "label": label, "provider": tool.get("provider_name")},
                "parameters": [p for p in target.parameters if p.get("name")],
                "description": {"human": {"en_US": tool.get("tool_description") or ""}, "llm": description},
                "provider_type": tool.get("type"), "runtime_parameters": fixed,
            })
        return entities, shown

    # ------------------------------------------------------------ icons
    def _log_icon(self, metadata: dict, strategy_icon: str | None, cache: dict) -> tuple[Any, Any]:
        from apps.models import providers as P
        from apps.tools.providers import plugin_icon_url, plugin_provider

        provider = str(metadata.get("provider") or "")
        if provider in cache:
            return cache[provider]
        tenant = self._services.tenant_id
        found: tuple[Any, Any] = (strategy_icon, None)
        entry = P.find(tenant, provider) if provider.count("/") == 2 else None
        if entry is not None:
            found = (((entry.declaration or {}).get("icon_small") or {}).get("en_US"), None)
        elif provider.count("/") == 2:
            item = plugin_provider(tenant, provider)
            identity = ((item or {}).get("declaration") or {}).get("identity") or {}
            if item:
                found = (plugin_icon_url(tenant, identity.get("icon")), plugin_icon_url(tenant, identity.get("icon_dark")) or None)
        cache[provider] = found
        return found

    # ------------------------------------------------------------ run
    @override
    def _run(self) -> Generator:
        data = self.node_data
        tenant = self._services.tenant_id
        cache = self._services.extras.setdefault("agent_targets", {})
        try:
            provider = strategy_provider(tenant, data.agent_strategy_provider_name, cache)
        except daemon.DaemonError as exc:
            yield StreamCompletedEvent(node_run_result=NodeRunResult(
                status=WorkflowNodeExecutionStatus.FAILED, inputs={}, error=f"Failed to get agent strategy: {exc.with_request_id()}"))
            return
        identity = (provider.get("declaration") or {}).get("identity") or {}
        strategy_icon = identity.get("icon")
        params: dict[str, Any] = {}
        inputs: dict[str, Any] = {}
        for name, param in (data.agent_parameters or {}).items():
            value = self._value(param or {})
            if isinstance(value, dict) and value.get("type") == "model-selector":
                params[name], inputs[name] = self._model(value), value
            elif name == "tools" and isinstance(value, list):
                params[name], inputs[name] = self._tools(value)
            else:
                params[name] = inputs[name] = value
        plugin_id, short = _split(data.agent_strategy_provider_name)
        payload = {"user_id": self._services.user_id, "app_id": self._services.app_id, "conversation_id": None, "message_id": None,
                   "data": {"agent_strategy_provider": short, "agent_strategy": data.agent_strategy_name, "agent_strategy_params": params}}
        text: list[str] = []
        extra_json: list = []
        logs: dict[str, dict] = {}  # by log id, in order of first appearance
        usage: dict = {}
        icons: dict = {}
        try:
            for chunk in daemon.stream(tenant, "dispatch/agent_strategy/invoke", payload, plugin_id=plugin_id,
                                       plugin_unique_identifier=provider.get("plugin_unique_identifier") or data.plugin_unique_identifier):
                kind, message = chunk.get("type"), chunk.get("message") or {}
                if kind == "log":
                    metadata = dict(message.get("metadata") or {})
                    if "provider" in metadata:
                        # appended after the daemon's own keys (yc: the json output prints them last)
                        metadata["icon"], metadata["icon_dark"] = self._log_icon(metadata, strategy_icon, icons)
                    log_id, label, status = str(message.get("id")), str(message.get("label") or ""), str(message.get("status") or "")
                    parent, error, body = message.get("parent_id"), message.get("error"), dict(message.get("data") or {})
                    logs[log_id] = {"id": log_id, "parent_id": parent, "error": error, "status": status, "data": body, "label": label,
                                    "metadata": metadata, "node_id": self.id}  # key order as Dify prints the json output
                    yield AgentLogEvent(message_id=log_id, label=label, node_execution_id=self.id, parent_id=parent, error=error,
                                        status=status, data=body, metadata=metadata, node_id=self.id)
                elif kind == "text":
                    piece = message.get("text") or ""
                    text.append(piece)
                    yield StreamChunkEvent(selector=[self.id, "text"], chunk=piece, is_final=False)
                elif kind == "json":
                    found = message.get("json_object")
                    if isinstance(found, dict) and "execution_metadata" in found:
                        usage = found["execution_metadata"] or {}
                    else:
                        extra_json.append(found)
        except daemon.DaemonError as exc:
            yield StreamCompletedEvent(node_run_result=NodeRunResult(
                status=WorkflowNodeExecutionStatus.FAILED, inputs=inputs, error=exc.with_request_id()))
            return
        yield StreamChunkEvent(selector=[self.id, "text"], chunk="", is_final=True)
        agent_log = [{"message_id": log["id"], "label": log["label"], "parent_id": log["parent_id"], "error": log["error"],
                      "status": log["status"], "data": log["data"], "metadata": log["metadata"], "node_execution_id": self.id,
                      "node_id": self.id} for log in logs.values()]
        metadata = {Meta.TOTAL_TOKENS: usage.get("total_tokens", 0), Meta.TOTAL_PRICE: usage.get("total_price", 0.0),
                    Meta.CURRENCY: usage.get("currency", ""),
                    Meta.TOOL_INFO: {"icon": strategy_icon, "agent_strategy": data.agent_strategy_name}, Meta.AGENT_LOG: agent_log}
        outputs: dict[str, Any] = {"text": "".join(text), "files": [], "json": [*logs.values(), {"data": extra_json}]}
        llm_usage = LLMUsage.empty_usage()
        if usage:
            outputs["usage"] = _usage(usage)
            llm_usage = LLMUsage.empty_usage().model_copy(update={
                "prompt_tokens": int(usage.get("prompt_tokens") or 0), "completion_tokens": int(usage.get("completion_tokens") or 0),
                "total_tokens": int(usage.get("total_tokens") or 0)})
        yield StreamCompletedEvent(node_run_result=NodeRunResult(status=WorkflowNodeExecutionStatus.SUCCEEDED, inputs=inputs,
                                                                 outputs=outputs, metadata=metadata, llm_usage=llm_usage))
