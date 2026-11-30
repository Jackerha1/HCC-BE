"""Chatflow (advanced-chat) runs: the conversation and message around one graph run [Hợp đồng: SSE events
"message" and "message_end", sys.query, sys.dialogue_count, conversation variables].

Measured on Dify 1.20.0 (flow r):
- every event carries conversation_id, message_id and the message's created_at; the answer streams as
  "message" events (one per chunk, with the selector it comes from); "message_end" (usage of the
  run's model calls, no retriever resources, no annotation) comes before "workflow_finished"
- conversation variables start from the workflow's defaults in a new conversation and are kept per
  conversation (workflow_conversation_variables); the debugger also keeps them as draft variables,
  written when the run starts and again when an assigner changes them
- memory of a model node is the earlier turns of the conversation (query and answer of each message)
"""

import json
import uuid
from collections.abc import Sequence
from decimal import Decimal

from graphon.model_runtime.entities.message_entities import AssistantPromptMessage, PromptMessage, UserPromptMessage

from apps.applications.models import Conversation, Message
from core.errors import not_found
from core.timefmt import epoch, utcnow

from . import variables as wvars
from .models import WorkflowConversationVariable


class ConversationMemory:
    """graphon's memory port: earlier turns of the conversation as prompt messages."""

    def __init__(self, conversation_id, current_message_id):
        self.conversation_id, self.current_message_id = conversation_id, current_message_id

    def get_history_prompt_messages(self, max_token_limit: int = 2000, message_limit: int | None = None) -> Sequence[PromptMessage]:
        rows = (Message.objects.filter(conversation_id=self.conversation_id).exclude(id=self.current_message_id)
                .exclude(answer="").order_by("-created_at"))
        if message_limit:
            rows = rows[:message_limit]
        out: list[PromptMessage] = []
        for message in reversed(list(rows)):
            out.append(UserPromptMessage(content=message.query))
            out.append(AssistantPromptMessage(content=message.answer))
        return out


class ChatContext:
    def __init__(self, app, workflow, conversation: Conversation, message: Message, query: str, dialogue_count: int, new: bool,
                 account_id=None, end_user=None, invoke_from: str = "debugger"):
        self.app, self.workflow, self.conversation, self.message = app, workflow, conversation, message
        self.query, self.dialogue_count, self.new = query, dialogue_count, new
        self.account_id, self.end_user, self.invoke_from = account_id, end_user, invoke_from
        self.answer: list[str] = []

    @classmethod
    def start(cls, app, workflow, *, account_id=None, end_user=None, query: str, inputs: dict, conversation_id=None,
              parent_message_id=None, invoke_from="debugger"):
        source = "console" if end_user is None else "api"
        now = utcnow()
        if conversation_id:
            conversation = Conversation.objects.filter(id=conversation_id, app_id=app.id, is_deleted=False).first()
            if conversation is None:
                raise not_found("Conversation Not Exists.")
            new = False
        else:
            conversation = Conversation.objects.create(
                app_id=app.id, mode=app.mode, name="New conversation", inputs=inputs, status="normal", from_source=source,
                from_account_id=account_id if end_user is None else None, from_end_user_id=end_user.id if end_user else None,
                invoke_from=invoke_from, dialogue_count=0, created_at=now.replace(microsecond=0), updated_at=now.replace(microsecond=0))
            new = True
        count = Message.objects.filter(conversation_id=conversation.id).count() + 1
        message = Message.objects.create(
            app_id=app.id, conversation_id=conversation.id, inputs=inputs, query=query, message=[], message_unit_price=Decimal(0),
            answer="", answer_unit_price=Decimal(0), currency="USD", from_source=source,
            from_account_id=account_id if end_user is None else None, from_end_user_id=end_user.id if end_user else None,
            invoke_from=invoke_from, parent_message_id=parent_message_id, app_mode=app.mode, created_at=now.replace(microsecond=0),
            updated_at=now.replace(microsecond=0))
        return cls(app, workflow, conversation, message, query, count, new, account_id, end_user, invoke_from)

    # ------------------------------------------------------------ variables and memory
    def conversation_values(self) -> dict:
        defaults = {v["name"]: v.get("value") for v in wvars.conversation_variables(self.workflow)}
        if not self.new:
            ids = {v["id"]: v["name"] for v in wvars.conversation_variables(self.workflow)}
            for row in WorkflowConversationVariable.objects.filter(conversation_id=self.conversation.id):
                data = json.loads(row.data or "{}")
                name = ids.get(str(row.id)) or data.get("name")
                if name in defaults:
                    defaults[name] = data.get("value")
        if self.invoke_from == "debugger" and self.account_id:
            wvars.conversation_rows(self.app.id, self.account_id, self.workflow)
        return defaults

    def memory(self) -> ConversationMemory:
        return ConversationMemory(self.conversation.id, self.message.id)

    def attach_run(self, run_id: str):
        self.message.workflow_run_id = run_id
        self.message.save(update_fields=["workflow_run_id"])

    # ------------------------------------------------------------ events
    def base(self, stream) -> dict:
        return {"task_id": stream.task_id, "message_id": str(self.message.id), "conversation_id": str(self.conversation.id),
                "created_at": epoch(self.message.created_at)}

    def chunk(self, stream, event) -> dict:
        self.answer.append(event.chunk)
        return {"event": "message", "id": str(self.message.id), "answer": event.chunk, "from_variable_selector": list(event.selector),
                **self.base(stream)}

    def keep_variables(self, pool_values: dict):
        for item in wvars.conversation_variables(self.workflow):
            name = item["name"]
            if name not in pool_values:
                continue
            data = json.dumps({**item, "value": pool_values[name]}, ensure_ascii=False)
            WorkflowConversationVariable.objects.update_or_create(
                id=uuid.UUID(str(item["id"])) if _is_uuid(item.get("id")) else uuid.uuid5(uuid.NAMESPACE_URL, f"{self.app.id}:{name}"),
                conversation_id=self.conversation.id, defaults={"app_id": self.app.id, "data": data, "updated_at": utcnow()})

    def finish(self, stream):
        usage = stream.llm_usage()
        message = self.message
        message.answer = "".join(self.answer)
        message.message_tokens = int(usage.get("prompt_tokens") or 0)
        message.answer_tokens = int(usage.get("completion_tokens") or 0)
        message.total_price = Decimal(str(usage.get("total_price") or 0))
        message.provider_response_latency = float(usage.get("latency") or 0)
        message.status = "normal" if stream.status in ("succeeded", "partial-succeeded") else "error"
        message.error = stream.error
        message.updated_at = utcnow().replace(microsecond=0)
        message.save()
        conversation = self.conversation
        conversation.dialogue_count = self.dialogue_count
        conversation.updated_at = utcnow().replace(microsecond=0)
        conversation.save(update_fields=["dialogue_count", "updated_at"])
        self.keep_variables(stream.conversation_values())
        yield {"event": "message_end", "id": str(message.id),
               "metadata": {"annotation_reply": None, "retriever_resources": [], "usage": usage, "reasoning": {}}, "files": [],
               **self.base(stream)}


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False
