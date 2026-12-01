"""GET /console/api/apps/<id>/agent/logs: the rounds of one agent answer [Hợp đồng: fields, error texts].

Measured on Dify 1.20.0 (flow yc-agent):
- meta: the answer's strategy (agent_mode of the config it ran with), its time, executor (the account
  name), start time, iterations (thought rows), status "success" and total tokens
- an iteration per thought: its time, tokens, text, and per tool name in the thought: the input and
  answer kept for that name, the label, the time it took and the provider icon; tool_raw holds the
  thought's input and observation texts
- an unknown message answers 400 "Message not found: <id>"; message_id is required (422)
"""

import json

from pydantic import BaseModel

from apps.applications.models import AppModelConfig, Conversation, EndUser, Message, MessageAgentThought
from apps.applications.views import get_app
from apps.tools import runtime as tools_rt
from core.errors import ApiError
from core.http import console, ok
from core.payload import query_dict, validate


class LogsQuery(BaseModel):
    conversation_id: str
    message_id: str


def message_config(message: Message) -> dict:
    """The model config the answer ran with: the debugger's own, else the conversation's saved one."""
    if message.override_model_configs:
        return json.loads(message.override_model_configs)
    conversation = Conversation.objects.filter(id=message.conversation_id).first()
    config_id = conversation.app_model_config_id if conversation else None
    config = AppModelConfig.objects.filter(id=config_id).first() if config_id else None
    if config is None:
        return {}
    return {"agent_mode": json.loads(config.agent_mode or "{}")}


def _icons(tenant_id, config: dict) -> dict:
    icons: dict = {}
    for entry in (config.get("agent_mode") or {}).get("tools") or []:
        name = entry.get("tool_name") or ""
        if name in icons:
            continue
        try:
            icons[name] = tools_rt.resolve(tenant_id, str(entry.get("provider_type") or ""), str(entry.get("provider_id") or ""), name).icon
        except tools_rt.ToolMissing:
            icons[name] = ""
    return icons


def _executor(message: Message) -> str:
    from apps.accounts.models import Account

    if message.from_account_id:
        account = Account.objects.filter(id=message.from_account_id).only("name").first()
        return account.name if account else ""
    user = EndUser.objects.filter(id=message.from_end_user_id).first() if message.from_end_user_id else None
    return (user.session_id or "") if user else ""


def _iteration(thought: MessageAgentThought, icons: dict) -> dict:
    labels = json.loads(thought.tool_labels_str or "{}")
    meta = json.loads(thought.tool_meta_str or "{}")
    inputs = json.loads(thought.tool_input or "") if (thought.tool_input or "").startswith("{") else {}
    outputs = json.loads(thought.observation or "") if (thought.observation or "").startswith("{") else {}
    calls = []
    for name in [n for n in (thought.tool or "").split(";") if n]:
        info = meta.get(name) or {}
        calls.append({"status": "error" if info.get("error") else "success", "error": info.get("error"),
                      "time_cost": info.get("time_cost", 0), "tool_name": name, "tool_label": labels.get(name),
                      "tool_input": inputs.get(name), "tool_output": outputs.get(name),
                      "tool_parameters": info.get("tool_parameters") or {}, "tool_icon": icons.get(name, "")})
    return {"tokens": thought.tokens, "tool_calls": calls,
            "tool_raw": {"inputs": thought.tool_input or "", "outputs": thought.observation or ""}, "thought": thought.thought or "",
            "created_at": thought.created_at.isoformat() if thought.created_at else None, "files": []}


@console
def agent_logs(request, ctx, app_id):
    app = get_app(ctx, app_id)
    q = validate(LogsQuery, query_dict(request))
    message = Message.objects.filter(id=q.message_id, conversation_id=q.conversation_id, app_id=app.id).first() \
        if tools_rt._uuid(q.message_id) and tools_rt._uuid(q.conversation_id) else None
    if message is None:
        raise ApiError(400, "invalid_param", f"Message not found: {q.message_id}")
    config = message_config(message)
    thoughts = list(MessageAgentThought.objects.filter(message_id=message.id).order_by("position"))
    icons = _icons(app.tenant_id, config)
    start = message.created_at.isoformat() + "+00:00" if message.created_at else None
    return ok({
        "meta": {"status": "success", "executor": _executor(message), "start_time": start,
                 "elapsed_time": message.provider_response_latency,
                 "total_tokens": (message.message_tokens or 0) + (message.answer_tokens or 0),
                 "agent_mode": (config.get("agent_mode") or {}).get("strategy") or "react", "iterations": len(thoughts)},
        "iterations": [_iteration(t, icons) for t in thoughts],
        "files": [],
    })
