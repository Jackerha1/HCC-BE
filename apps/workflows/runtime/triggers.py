"""Trigger nodes: trigger-webhook, trigger-schedule and trigger-plugin start a workflow in place of the start
node [Hợp đồng: node types and data fields]. graphon has none of them; these are root nodes that hand the
run's inputs to the graph like the start node does.

Measured on Dify 1.20.0 (flow yd-triggers): a webhook run's inputs are webhook_body, webhook_data
{body, files, headers, method, query_params}, webhook_headers and webhook_query_params. The webhook
node's outputs are each declared header (name with "-" as "_"), each declared query parameter and
each declared body field (null when absent), `_webhook_raw` (webhook_data) and the system variables.
"""

from typing import Any, override

from graphon.entities.base_node_data import BaseNodeData
from graphon.enums import NodeExecutionType, WorkflowNodeExecutionStatus
from graphon.node_events.base import NodeRunResult
from graphon.nodes.base.node import Node
from pydantic import ConfigDict

TRIGGER_TYPES = ("trigger-webhook", "trigger-schedule", "trigger-plugin")


class TriggerNodeData(BaseNodeData):
    model_config = ConfigDict(extra="allow")
    type: str = "trigger-webhook"


def _lookup(mapping: dict, name: str):
    lowered = {str(k).lower(): v for k, v in (mapping or {}).items()}
    return lowered.get(str(name).lower())


class TriggerNode(Node[TriggerNodeData]):
    node_type = "trigger-webhook"
    execution_type = NodeExecutionType.ROOT

    @classmethod
    @override
    def version(cls) -> str:
        return "1"

    @override
    def _run(self) -> NodeRunResult:
        pool = self.runtime_state.variable_pool
        node_inputs = dict(pool.get_by_prefix(self.id))
        outputs: dict[str, Any] = dict(pool.flatten(unprefixed_node_id=self.id))
        data: dict[str, Any] = self.node_data.model_dump()
        if data.get("type") == "trigger-webhook":
            # The webhook_* inputs themselves are not among the outputs (yd-triggers draft run).
            outputs = {k: v for k, v in outputs.items() if k not in node_inputs}
            raw: dict[str, Any] = dict(node_inputs.get("webhook_data") or {})  # type: ignore[call-overload]
            for header in data.get("headers") or []:
                outputs[str(header.get("name", "")).replace("-", "_")] = _lookup(raw.get("headers") or {}, header.get("name", ""))
            for param in data.get("params") or []:
                outputs[param.get("name")] = (raw.get("query_params") or {}).get(param.get("name"))
            body: dict[str, Any] = raw["body"] if isinstance(raw.get("body"), dict) else {}
            for field in data.get("body") or []:
                outputs[field.get("name")] = body.get(field.get("name"))
            outputs["_webhook_raw"] = raw
        else:
            outputs.update(node_inputs)
        return NodeRunResult(status=WorkflowNodeExecutionStatus.SUCCEEDED, inputs=node_inputs, outputs=outputs)


def trigger_root(graph: dict) -> dict | None:
    return next((n for n in graph.get("nodes") or [] if (n.get("data") or {}).get("type") in TRIGGER_TYPES), None)


class WebhookTriggerNode(TriggerNode):
    node_type = "trigger-webhook"


class ScheduleTriggerNode(TriggerNode):
    node_type = "trigger-schedule"


class PluginTriggerNode(TriggerNode):
    node_type = "trigger-plugin"


NODE_CLASSES = {"trigger-webhook": WebhookTriggerNode, "trigger-schedule": ScheduleTriggerNode, "trigger-plugin": PluginTriggerNode}
