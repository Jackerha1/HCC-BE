"""Human input in the debugger: preview a human-input node's form and run it with given answers, without
pausing a run [Hợp đồng: preview fields actions, display_in_ui, expiration_time, form_content,
form_id, form_token, inputs, node_id, node_title, resolved_default_values; run answer __action_id,
__action_value, __rendered_content plus the answers].

Measured on Dify 1.20.0 (flows r and s):
- inputs come under "<node id>.#<selector>#" for each {{#node.var#}} the form content uses
- the preview keeps {{#$output.<name>#}} placeholders, form_id is the node id, form_token,
  expiration_time and display_in_ui are null, resolved_default_values is {}
- running answers the chosen action (id and title), the content with the answers filled in, and the
  answers themselves
- delivery-test answers 400 "Delivery method not found." for an id the node does not have
Pausing a real run at the node, the form behind its token and resuming are Phase 7 (human-input-v2).
"""

import json
import re

from core.errors import ApiError

VARIABLE = re.compile(r"\{\{#([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){1,10})#\}\}")
OUTPUT = re.compile(r"\{\{#\$output\.([a-zA-Z0-9_]+)#\}\}")


def node_data(graph: dict, node_id: str) -> dict:
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == node_id), None)
    if node is None or (node.get("data") or {}).get("type") != "human-input":
        raise ApiError(404, "not_found", "Node not found")
    return node["data"]


def _value_text(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def resolve(content: str, node_id: str, inputs: dict) -> str:
    """Fill {{#node.var#}} references from the given inputs; {{#$output.x#}} stays."""

    def fill(match):
        key = f"{node_id}.#{match.group(1)}#"
        return _value_text(inputs[key]) if key in inputs else match.group(0)

    return VARIABLE.sub(fill, content or "")


def preview(graph: dict, node_id: str, inputs: dict) -> dict:
    data = node_data(graph, node_id)
    return {"form_id": node_id, "form_token": None, "node_id": node_id, "node_title": data.get("title") or "",
            "form_content": resolve(data.get("form_content") or "", node_id, inputs), "inputs": data.get("inputs") or [],
            "actions": data.get("user_actions") or [], "display_in_ui": None, "expiration_time": None, "resolved_default_values": {}}


def run(graph: dict, node_id: str, inputs: dict, action: str, answers: dict) -> dict:
    data = node_data(graph, node_id)
    chosen = next((a for a in data.get("user_actions") or [] if a.get("id") == action), None)
    if chosen is None:
        raise ApiError(400, "invalid_param", f"Invalid action: {action}")
    content = resolve(data.get("form_content") or "", node_id, inputs)
    rendered = OUTPUT.sub(lambda m: _value_text(answers.get(m.group(1), "")), content)
    return {"__action_id": action, "__action_value": chosen.get("title"), "__rendered_content": rendered, **answers}


def delivery_test(graph: dict, node_id: str, delivery_method_id: str) -> None:
    data = node_data(graph, node_id)
    methods = data.get("delivery_methods") or []
    if not any(str(m.get("id")) == str(delivery_method_id) for m in methods):
        raise ApiError(400, "invalid_param", "Delivery method not found.")
    raise ApiError(501, "not_implemented", "Delivery tests send mail or IM messages, which arrive with human-input-v2 (Phase 7).")


class HitlCallback:
    """graphon's human-input callback for a run. Pausing a run at a form belongs to Phase 7; until then a
    run that reaches a human-input node fails there instead of waiting forever."""

    def __init__(self, spec, stream):
        self.spec, self.stream = spec, stream

    def __call__(self, context):
        raise RuntimeError("Human input forms that pause a run are not available yet.")


def paused(stream, event):
    stream.status = "paused"
    return None
