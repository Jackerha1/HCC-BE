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
        self.pending: list[str] = []  # moderated answer: text received since the last piece was judged

    # ------------------------------------------------------------ moderation (feature sensitive_word_avoidance)
    # [Hợp đồng: flow zw] An input the moderation answers ends the chat before the workflow runs: the stream only
    # closes the message (no message event, usage all zero). With output moderation on, the answer is sent in judged
    # pieces of MODERATION_BUFFER_SIZE characters (the rest at the end); a piece an extension overrides goes on as its
    # new text, a flagged piece replaces the whole answer (message_replace) and stops the run ("Stopped by output
    # moderation.").
    def moderation_feature(self) -> dict | None:
        return json.loads(self.workflow.features or "{}").get("sensitive_word_avoidance")

    def moderate_input(self, inputs: dict):
        from apps.moderation import service as moderation

        verdict = moderation.check_input(self.app.tenant_id, self.app.id, self.moderation_feature(), inputs, self.query)
        if verdict.preset is None:
            self.query = verdict.query
        return verdict

    def blocked(self, stream, answer: str):
        self.answer = [answer]
        message = self.message
        message.answer, message.message_tokens, message.answer_tokens = answer, 0, 0
        message.total_price, message.provider_response_latency, message.status = Decimal(0), 0.0, "normal"
        usage = stream.llm_usage()
        message.message_metadata = json.dumps({"annotation_reply": None, "retriever_resources": [], "usage": usage, "reasoning": {}},
                                              ensure_ascii=False)
        message.updated_at = utcnow().replace(microsecond=0)
        message.save()
        metadata = {"annotation_reply": None, "retriever_resources": [], "usage": usage, "reasoning": {}}
        if self.invoke_from in ("web-app", "explore"):
            metadata = {"retriever_resources": [], "reasoning": {}}
        yield {"event": "message_end", "id": str(message.id), "metadata": metadata, "files": [], **self.base(stream)}

    def _judge(self, stream, text: str, selector: list | None = None):
        """The event for a judged piece: the piece itself, or the replacement of the whole answer (the run stops)."""
        from apps.moderation import service as moderation

        hit = moderation.check_output(self.app.tenant_id, self.app.id, self.moderation_feature(), text)
        if hit is not None and hit.overridden:  # the piece goes on as its new text
            whole = "".join(self.answer)
            self.answer = [whole[:len(whole) - len(text)] + hit.text]
            text = hit.text
        if hit is None or hit.overridden:
            # a piece judged mid-stream names the answer's variable; the rest judged at the end names none (zw)
            return {"event": "message", "id": str(self.message.id), "answer": text, "from_variable_selector": list(selector or []),
                    **self.base(stream)}
        self.answer = [hit.text]
        stream.stop_by_moderation()
        return {"event": "message_replace", "answer": hit.text, "reason": "", **self.base(stream)}

    def flush(self, stream):
        """The last judged piece of a moderated answer, when some text is still held back."""
        if self.pending and stream.status != "stopped":
            text = "".join(self.pending)
            self.pending.clear()
            yield self._judge(stream, text)

    @classmethod
    def start(cls, app, workflow, *, account_id=None, end_user=None, query: str, inputs: dict, conversation_id=None,
              parent_message_id=None, invoke_from="debugger"):
        source = "console" if end_user is None else "api"
        now = utcnow()
        inputs = form_values(workflow, inputs)
        if conversation_id:
            conversation = Conversation.objects.filter(id=conversation_id, app_id=app.id, is_deleted=False).first()
            if conversation is None:
                raise not_found("Conversation Not Exists.")
            new = False
        else:
            from apps.apps_runtime.generate import conversation_name
            from apps.apps_runtime.inputs import render

            # the opening statement filled from the inputs, as for a basic chat app (flow c)
            opening = json.loads(workflow.features or "{}").get("opening_statement")
            conversation = Conversation.objects.create(
                app_id=app.id, mode=app.mode, name=conversation_name(invoke_from, query), inputs=inputs, status="normal",
                introduction=render(opening, inputs),
                                                       from_source=source,
                from_account_id=account_id if end_user is None else None, from_end_user_id=end_user.id if end_user else None,
                invoke_from=invoke_from, dialogue_count=0, created_at=now.replace(microsecond=0), updated_at=now.replace(microsecond=0))
            new = True
        count = Message.objects.filter(conversation_id=conversation.id).count() + 1
        message = Message.objects.create(
            app_id=app.id, conversation_id=conversation.id, inputs=inputs, query=query, message="", message_unit_price=Decimal(0),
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

    def chunk(self, stream, event) -> dict | None:
        from django.conf import settings

        from apps.moderation import service as moderation

        self.answer.append(event.chunk)
        if not moderation.holds_output(self.moderation_feature()):
            return {"event": "message", "id": str(self.message.id), "answer": event.chunk, "from_variable_selector": list(event.selector),
                    **self.base(stream)}
        self.pending.append(event.chunk)
        if sum(map(len, self.pending)) < settings.MODERATION_BUFFER_SIZE:
            return None
        text = "".join(self.pending)
        self.pending.clear()
        return self._judge(stream, text, list(event.selector))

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
        yield from self.flush(stream)
        usage = stream.llm_usage()
        message = self.message
        message.answer = "".join(self.answer)
        message.message_tokens = int(usage.get("prompt_tokens") or 0)
        message.answer_tokens = int(usage.get("completion_tokens") or 0)
        message.total_price = Decimal(str(usage.get("total_price") or 0))
        message.provider_response_latency = float(usage.get("latency") or 0)
        message.status = "normal" if stream.status in ("succeeded", "partial-succeeded") else "error"
        message.error = stream.error
        resources = stream.retriever_resources if self.shows_citations() else []
        message.message_metadata = json.dumps({"annotation_reply": None, "retriever_resources": resources, "usage": usage, "reasoning": {}},
                                              ensure_ascii=False)
        message.updated_at = utcnow().replace(microsecond=0)
        message.save()
        # A chatflow's conversation keeps dialogue_count 0 (yf: three answered conversations, all 0); the
        # count the run sees as sys.dialogue_count comes from the messages.
        conversation = self.conversation
        conversation.updated_at = utcnow().replace(microsecond=0)
        conversation.save(update_fields=["updated_at"])
        self.keep_variables(stream.conversation_values())
        self.keep_citations(resources)
        metadata = {"annotation_reply": None, "retriever_resources": resources, "usage": usage, "reasoning": {}}
        if self.invoke_from in ("web-app", "explore"):
            metadata = {"retriever_resources": resources, "reasoning": {}}  # their streams carry no usage (flows v, zq)
        yield {"event": "message_end", "id": str(message.id), "metadata": metadata, "files": [], **self.base(stream)}

    def shows_citations(self) -> bool:
        features = json.loads(self.workflow.features or "{}")
        return bool((features.get("retriever_resource") or {}).get("enabled"))

    def keep_citations(self, resources: list[dict]):
        from apps.applications.models import DatasetRetrieverResource

        creator = self.end_user.id if self.end_user is not None else self.account_id
        for item in resources:
            if not item.get("dataset_id"):
                continue  # citations from external knowledge carry no dataset id
            DatasetRetrieverResource.objects.create(
                message_id=self.message.id, position=item.get("position") or 0, dataset_id=item["dataset_id"],
                dataset_name=item.get("dataset_name") or "", document_id=item.get("document_id"),
                                                    document_name=item.get("document_name") or "",
                data_source_type=item.get("data_source_type"), segment_id=item.get("segment_id"), score=item.get("score"),
                content=item.get("content") or "", hit_count=item.get("hit_count"), word_count=item.get("word_count"),
                segment_position=item.get("segment_position"), index_node_hash=item.get("index_node_hash"),
                retriever_from=item.get("retriever_from") or "workflow", created_by=creator)


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


def form_values(workflow, inputs: dict) -> dict:
    """The inputs a chatflow message keeps: every start variable, an empty one as its default or null (flow u)."""
    graph = json.loads(workflow.graph or "{}")
    start = next((n for n in graph.get("nodes", []) if (n.get("data") or {}).get("type") == "start"), None)
    out = dict(inputs or {})
    for variable in ((start or {}).get("data") or {}).get("variables") or []:
        name = variable.get("variable")
        if name and out.get(name) in (None, ""):
            out[name] = variable.get("default") if variable.get("default") not in (None, "") else None
    return out
