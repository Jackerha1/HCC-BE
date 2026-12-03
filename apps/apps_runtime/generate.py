"""Running an app configured without a workflow (chat, completion, agent-chat) and answering like
Dify 1.20.0 [Hợp đồng: SSE events "message", "agent_thought", "agent_message", "message_end", the
blocking answer, error codes].

One run: check the inputs against the form, find or start the conversation, keep the message,
moderate the input, answer from an annotation when one matches, otherwise build the prompt and
call the model through the plugin daemon, stream the answer (in moderated pieces when output
moderation is on), honour a stop, then save the answer, tokens and prompt and close with
message_end. Each answer holds one of the app's concurrent slots while it runs (ratelimit.py).

Measured on Dify 1.20.0 (flows t, u, v, x):
- a simple prompt is the rendered pre_prompt plus "\\n": the system message of a chat app (then the
  earlier turns, then the query), the only user message of a completion app
- the daemon call carries the app id and no user id; agent apps call the model without streaming
- a stop ends the stream with message_end at once; the answer keeps what had streamed and the
  usage is all zero (prices 0E-7)
- an input stopped by moderation answers the preset text, usage all zero (prices 0.0), no model call
- output moderation on a stream: the text is held until it reaches MODERATION_BUFFER_SIZE characters,
  then checked (the whole answer so far) and sent as one message event; the rest is checked and sent
  at the end. A hit replaces the answer with the preset (message_replace, reason ""). A hit before the
  end also ends the answer like a stop (usage all zero, prices 0E-7) while the model stream is still
  read to its end; a hit at the end keeps the usage.
  The saved answer is the preset. A blocking answer is checked whole, in MODERATION_NON_STREAM_SEGMENT_SIZE
  pieces, and answers the preset with the full usage
- a streaming client that goes away leaves the message as it was made (answer "", no tokens, latency
  0): the answer is not finished nor saved, the model stream is closed
- streamed message_end usage leaves out time_to_first_token/time_to_generate; the blocking answer and
  the saved message keep them (null)
- the debugger runs with the model config of the request, kept on the conversation and the message
"""

import json
import queue
import threading
import time
import uuid
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connection
from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.model_runtime.entities.message_entities import AssistantPromptMessage, PromptMessage, SystemPromptMessage, UserPromptMessage

from apps.applications.models import App, Conversation, Message, MessageAgentThought
from apps.moderation import service as moderation
from core import kv
from core.errors import ApiError
from core.http import Pings, sse_text
from core.timefmt import epoch, utcnow

from . import inputs as forms
from . import ratelimit

UUID_NIL = "00000000-0000-0000-0000-000000000000"
STOP_POLL_SECONDS = 1.0
STOP_TTL_SECONDS = 600


class NotFound(ApiError):
    def __init__(self, message: str = "Conversation Not Exists."):
        super().__init__(404, "not_found", message)


# ------------------------------------------------------------------------------------- caller


@dataclass
class Caller:
    """Who runs the app: a console account (debugger) or an end user (Service API, web app)."""

    invoke_from: str  # debugger | service-api | web-app
    account_id: Any = None
    end_user: Any = None

    @property
    def from_source(self) -> str:
        return "console" if self.end_user is None else "api"

    @property
    def role(self) -> str:
        return "account" if self.end_user is None else "end_user"

    @property
    def user_id(self) -> str:
        return str(self.account_id if self.end_user is None else self.end_user.id)


def stop_key(task_id: str) -> str:
    return kv.key(f"generate_task_stopped:{task_id}")


def request_stop(task_id: str):
    kv.client().set(stop_key(task_id), "1", ex=STOP_TTL_SECONDS)


def stopped(task_id: str) -> bool:
    return bool(kv.client().exists(stop_key(task_id)))


# ------------------------------------------------------------------------------------- usage


def _jsonable_usage(usage: LLMUsage, *, full: bool) -> dict:
    out: dict = {}
    for key, value in usage.model_dump().items():
        out[key] = str(value) if isinstance(value, Decimal) else value
    if not full:
        for key in ("time_to_first_token", "time_to_generate"):
            if out.get(key) is None:
                out.pop(key, None)
    return out


def stopped_usage(latency: float) -> LLMUsage:
    zero = Decimal("0")
    return LLMUsage(prompt_tokens=0, prompt_unit_price=zero, prompt_price_unit=zero, prompt_price=Decimal("0E-7"), completion_tokens=0,
                    completion_unit_price=zero, completion_price_unit=zero, completion_price=Decimal("0E-7"), total_tokens=0,
                    total_price=Decimal("0E-7"), currency="USD", latency=latency)


def empty_usage(latency: float) -> LLMUsage:
    usage = LLMUsage.empty_usage()
    usage.latency = latency
    return usage


# ------------------------------------------------------------------------------------- spec


@dataclass
class Spec:
    app: App
    config: dict  # the model config the run uses (the app's, or the debugger's)
    caller: Caller
    query: str = ""
    inputs: dict = field(default_factory=dict)
    files: list = field(default_factory=list)
    conversation_id: str | None = None
    parent_message_id: str | None = None
    override: bool = False  # the config came with the request (debugger)
    auto_generate_name: bool = True
    message_id: str | None = None  # more-like-this: the message whose prompt is run again (temperature 0.9)
    stream_model: bool = True  # more-like-this in blocking mode calls the model without streaming

    @property
    def mode(self) -> str:
        return self.app.mode


def conversation_name(invoke_from: str, query: str) -> str:
    """The name a new conversation gets when no model names it (the workspace has no default LLM):
    the Service API keeps up to 50 characters (47 + "..."), the debugger and web app 20 + "…"."""
    if invoke_from == "service-api":
        return query if len(query) <= 50 else query[:47] + "..."
    return query if len(query) <= 20 else query[:20] + "…"


def _conversation_name(spec: Spec, query: str) -> str:
    return conversation_name(spec.caller.invoke_from, query)


class Run:
    """One answer: yields Dify's event payloads while keeping the database up to date."""

    def __init__(self, spec: Spec):
        self.spec = spec
        self.task_id = str(uuid.uuid4())
        self.answer_parts: list[str] = []
        self.started = time.perf_counter()
        self.usage: LLMUsage | None = None
        self.prompt: list[PromptMessage] = []
        self.status = "normal"
        self.error: str | None = None
        self.was_stopped = False
        self.annotation: Any = None  # the MessageAnnotation that answered, if any
        self.thought: MessageAgentThought | None = None
        self.client_streams = False  # set by stream_response: output moderation then works in pieces
        self.abandoned = False  # the streaming client went away
        self.pings = Pings(self.started)  # keep-alive pings of the stream, every 10 s
        self.slot = ratelimit.enter(spec.app)
        try:
            self.prepare()
        except BaseException:
            ratelimit.leave(spec.app, self.slot)
            raise

    # ------------------------------------------------------------ setup
    def prepare(self):
        from apps.extensions import tools as external_tools

        spec = self.spec
        config = spec.config
        external_tools.check_run(config.get("external_data_tools"))
        chat = spec.mode in ("chat", "agent-chat")
        conversation = None
        if chat and spec.conversation_id:
            conversation = self._find_conversation(spec.conversation_id)
            values = dict(conversation.inputs or {})
        else:
            values = forms.validate(config.get("user_input_form"), spec.inputs)
        now = utcnow().replace(microsecond=0)
        app = spec.app
        model = config.get("model") or {}
        override = json.dumps(config, ensure_ascii=False) if spec.override else None
        if conversation is None:
            conversation = Conversation.objects.create(
                app_id=app.id, app_model_config_id=app.app_model_config_id, model_provider=model.get("provider"),
                                                       model_id=model.get("name"),
                override_model_configs=override, mode=app.mode, name="" if not chat else _conversation_name(spec, spec.query),
                inputs=values, introduction=forms.render(config.get("opening_statement"), values) if chat else "",
                system_instruction="", system_instruction_tokens=0, status="normal", from_source=spec.caller.from_source,
                from_end_user_id=spec.caller.end_user.id if spec.caller.end_user else None,
                from_account_id=spec.caller.account_id if spec.caller.end_user is None else None, invoke_from=spec.caller.invoke_from,
                dialogue_count=0, created_at=now, updated_at=now)
            self.new_conversation = True
        else:
            self.new_conversation = False
        self.conversation = conversation
        self.inputs = values
        parent = spec.parent_message_id
        if spec.caller.invoke_from == "service-api" and chat:
            parent = UUID_NIL
        self.message = Message.objects.create(
            app_id=app.id, model_provider=model.get("provider"), model_id=model.get("name"), override_model_configs=override,
            conversation_id=conversation.id, inputs=values, query=spec.query, message="", message_tokens=0,
            message_unit_price=Decimal(0), answer="", answer_tokens=0, answer_unit_price=Decimal(0), provider_response_latency=0,
            total_price=Decimal(0), currency="USD", from_source=spec.caller.from_source,
            from_end_user_id=spec.caller.end_user.id if spec.caller.end_user else None,
            from_account_id=spec.caller.account_id if spec.caller.end_user is None else None, invoke_from=spec.caller.invoke_from,
            parent_message_id=parent, app_mode=app.mode, created_at=now, updated_at=now, status="normal")

    def _find_conversation(self, conversation_id) -> Conversation:
        try:
            uuid.UUID(str(conversation_id))
        except ValueError as exc:
            raise NotFound() from exc
        caller = self.spec.caller
        rows = Conversation.objects.filter(id=conversation_id, app_id=self.spec.app.id, is_deleted=False)
        rows = rows.filter(from_end_user_id=caller.end_user.id) if caller.end_user else rows.filter(from_account_id=caller.account_id)
        conversation = rows.first()
        if conversation is None:
            raise NotFound()
        return conversation

    # ------------------------------------------------------------ payloads
    def base(self) -> dict:
        out = {"task_id": self.task_id, "id": str(self.message.id), "message_id": str(self.message.id),
               "created_at": epoch(self.message.created_at)}
        if self.spec.mode != "completion":
            out["conversation_id"] = str(self.conversation.id)
        return out

    def chunk_event(self, text: str) -> dict:
        return {"event": "message", **self.base(), "answer": text, "from_variable_selector": []}

    def replace_event(self, text: str) -> dict:
        base = {k: v for k, v in self.base().items() if k != "id"}
        return {"event": "message_replace", **base, "answer": text, "reason": ""}

    def abandon(self):
        """The streaming client went away: the answer ends where it is, unsaved (as Dify leaves it)."""
        self.abandoned = True

    @property
    def shows_usage(self) -> bool:
        return self.spec.caller.invoke_from not in ("web-app", "explore")  # their streams carry no usage (flows v, zq)

    def end_event(self) -> dict:
        usage = self.usage or empty_usage(time.perf_counter() - self.started)
        metadata: dict = {"retriever_resources": [], "reasoning": {}}
        if self.shows_usage:
            metadata["usage"] = _jsonable_usage(usage, full=False)
        if self.annotation is not None:
            metadata["annotation_reply"] = self.annotation_reply()
        return {"event": "message_end", **self.base(), "metadata": metadata, "files": []}

    def blocking(self) -> dict:
        usage = self.usage or empty_usage(time.perf_counter() - self.started)
        out: dict[str, Any] = {"event": "message", "task_id": self.task_id, "id": str(self.message.id),
                               "message_id": str(self.message.id)}
        if self.spec.mode != "completion":
            out["conversation_id"] = str(self.conversation.id)
        metadata: dict[str, Any] = {"annotation_reply": self.annotation_reply() if self.annotation is not None else None,
                                    "retriever_resources": [],
                    "usage": _jsonable_usage(usage, full=True), "reasoning": {}}
        if not self.shows_usage:
            metadata = {"retriever_resources": [], "reasoning": {}}
        out.update(mode=self.spec.mode, answer="".join(self.answer_parts), metadata=metadata, created_at=epoch(self.message.created_at))
        return out

    def annotation_reply(self) -> dict | None:
        from apps.accounts.models import Account

        annotation = self.annotation
        if annotation is None:
            return None
        account = Account.objects.filter(id=annotation.account_id).first()
        return {"id": str(annotation.id), "account": {"id": str(account.id), "name": account.name} if account else None}

    # ------------------------------------------------------------ prompt
    def history(self) -> list[PromptMessage]:
        if self.spec.mode == "completion":
            return []
        rows = (Message.objects.filter(conversation_id=self.conversation.id).exclude(id=self.message.id).exclude(answer="")
                .order_by("-created_at"))[:50]
        out: list[PromptMessage] = []
        for row in reversed(list(rows)):
            out.append(UserPromptMessage(content=row.query))
            out.append(AssistantPromptMessage(content=row.answer))
        return out

    def build_prompt(self) -> list[PromptMessage]:
        config = self.spec.config
        rendered = forms.render(config.get("pre_prompt"), self.inputs, prompt=True)
        if self.spec.mode == "completion":
            return [UserPromptMessage(content=rendered + "\n")]
        messages: list[PromptMessage] = []
        if rendered:
            messages.append(SystemPromptMessage(content=rendered + "\n"))
        messages += self.history()
        messages.append(UserPromptMessage(content=self.spec.query))
        return messages

    # ------------------------------------------------------------ model
    def _model(self):
        from apps.workflows.runtime.llm import DaemonLLM

        model = self.spec.config.get("model") or {}
        parameters = {k: v for k, v in (model.get("completion_params") or {}).items() if k != "stop"}
        if self.spec.message_id:
            parameters["temperature"] = 0.9
        return DaemonLLM(tenant_id=str(self.spec.app.tenant_id), app_id=str(self.spec.app.id), user_id=None,
                         provider=model.get("provider") or "", model=model.get("name") or "", parameters=parameters,
                         stop=(model.get("completion_params") or {}).get("stop") or None)

    def _chunks(self, llm, prompt) -> Iterator[tuple[str, Any]]:
        """("text", str) for each streamed piece, then ("usage", LLMUsage)."""
        if not self.spec.stream_model:
            whole = llm.invoke_llm(prompt_messages=prompt, model_parameters=llm.parameters, tools=None, stop=llm.stop, stream=False)
            content = whole.message.content if whole.message else ""
            text = content if isinstance(content, str) else "".join(getattr(p, "data", "") for p in content or [])
            if text:
                yield "text", text
            yield "usage", whole.usage
            return
        result = llm.invoke_llm(prompt_messages=prompt, model_parameters=llm.parameters, tools=None, stop=llm.stop, stream=True)
        usage = None
        for chunk in result:
            delta = chunk.delta
            content = delta.message.content if delta.message else ""
            if isinstance(content, list):
                content = "".join(getattr(part, "data", "") for part in content if getattr(part, "type", None) == "text")
            if content:
                yield "text", content
            if delta.usage:
                usage = delta.usage
        yield "usage", usage

    def _pump(self, llm, prompt) -> queue.Queue:
        """The model stream read in a thread of its own, so a stop is seen while the model is silent; after
        a stop the thread closes the model stream at its next chunk (as Dify does)."""
        items: queue.Queue = queue.Queue()

        def work():
            chunks = self._chunks(llm, prompt)
            try:
                for item in chunks:
                    if self.was_stopped:
                        break
                    items.put(item)
            except Exception as exc:  # noqa: BLE001 - surfaced as an error event
                items.put(("error", exc))
            finally:
                chunks.close()
                connection.close()  # the model call may read credentials; return this thread's pool slot
            items.put(("done", None))

        threading.Thread(target=work, name="app-answer", daemon=True).start()
        return items

    # ------------------------------------------------------------ main loop
    def events(self) -> Generator[dict]:
        try:
            yield from self._events()
        except moderation.Unavailable as exc:
            # an extension that fails a moderation call ends the answer (zw: no id or task_id in this event)
            self.status, self.error = "error", exc.message
            self._finish()
            base = {k: v for k, v in self.base().items() if k not in ("id", "task_id")}
            yield {"event": "error", **base, "status": exc.status, "code": exc.code, "message": exc.message}
        finally:
            ratelimit.leave(self.spec.app, self.slot)

    def _events(self) -> Iterator[dict]:
        spec = self.spec
        feature = spec.config.get("sensitive_word_avoidance")
        verdict = moderation.check_input(spec.app.tenant_id, spec.app.id, feature, self.inputs, spec.query)
        preset = verdict.preset
        if preset is None:
            self.inputs, spec.query = verdict.inputs, verdict.query  # an extension may override them
        if preset is not None:
            # the preset answer goes through output moderation like any answer (zw: the plugin judges it too) and is
            # then sent whole; without output moderation a stream gets it one character per message event (zw)
            held = moderation.holds_output(feature)
            if held and (hit := moderation.check_output(spec.app.tenant_id, spec.app.id, feature, preset)) is not None:
                preset = hit.text
            self.answer_parts = [preset]
            self.usage = empty_usage(time.perf_counter() - self.started)
            self.prompt = []
            for piece in ([preset] if held or not self.client_streams else list(preset)):
                yield self.chunk_event(piece)
            self._finish()
            yield self.end_event()
            return
        if spec.mode in ("chat", "agent-chat"):
            from apps.annotations import reply

            answered = reply.match(spec.app, spec.query, self.message, spec.caller)
            if answered is not None:
                self.prompt = self.build_prompt()  # the prompt is kept even when an annotation answers (flow x)
                # the annotation's answer streams one character per message event (flow x)
                self.annotation = answered.annotation
                self.answer_parts = [answered.annotation.content]
                self.usage = empty_usage(time.perf_counter() - self.started)
                for character in answered.annotation.content:
                    yield self.chunk_event(character)
                self._finish()
                yield self.end_event()
                return
        self.prompt = self.build_prompt()
        try:
            llm = self._model()
        except ApiError as exc:
            self.status, self.error = "error", exc.message
            self._finish()
            yield {"event": "error", **self.base(), "status": exc.status, "code": exc.code, "message": exc.message}
            return
        if spec.mode == "agent-chat":
            yield from self._agent(llm)
            return
        hold = moderation.holds_output(feature)
        pending: list[str] = []  # moderated stream: text received since the last piece was sent
        sent: list[str] = []  # moderated stream: the pieces sent, an overridden piece as its new text
        items = self._pump(llm, self.prompt)
        while True:
            try:
                kind, value = items.get(timeout=STOP_POLL_SECONDS)
            except queue.Empty:
                yield from self.pings.due()
                if self.abandoned:
                    self.was_stopped = True
                    return
                if self._should_stop():
                    yield from self._stop()
                    return
                continue
            yield from self.pings.due()
            if self.abandoned:
                self.was_stopped = True
                return
            if self._should_stop():
                yield from self._stop()
                return
            if kind == "text":
                self.answer_parts.append(value)
                if not hold:
                    yield self.chunk_event(value)
                elif self.client_streams:
                    pending.append(value)
                    if sum(map(len, pending)) >= settings.MODERATION_BUFFER_SIZE:
                        # each piece is judged on its own (zw: the extension and the plugin get one piece per call)
                        hit = moderation.check_output(spec.app.tenant_id, spec.app.id, feature, "".join(pending))
                        if hit is not None and not hit.overridden:
                            # ends like a stop, but the model stream is read to its end (Dify's daemon call
                            # streams every chunk, flow t)
                            self.answer_parts = [hit.text]
                            yield self.replace_event(hit.text)
                            self.usage = stopped_usage(time.perf_counter() - self.started)
                            self._finish()
                            yield self.end_event()
                            return
                        sent.append(hit.text if hit is not None else "".join(pending))
                        yield self.chunk_event(sent[-1])
                        pending.clear()
            elif kind == "usage":
                self.usage = value
            elif kind == "error":
                self.status, self.error = "error", str(value)
                self._finish()
                yield {"event": "error", **self.base(), "status": 400, "code": "completion_request_error", "message": str(value)}
                return
            elif kind == "done":
                break
        if hold:
            answer = "".join(self.answer_parts)
            tenant, app_id = spec.app.tenant_id, spec.app.id
            if self.client_streams:
                rest = "".join(pending)
                hit = moderation.check_output(tenant, app_id, feature, rest) if rest else None
                if hit is not None and not hit.overridden:
                    self.answer_parts = [hit.text]
                    yield self.replace_event(hit.text)
                else:
                    if rest:  # the rest, or its overridden text (zw: sent as an ordinary message event)
                        sent.append(hit.text if hit is not None else rest)
                        yield self.chunk_event(sent[-1])
                    self.answer_parts = sent
            else:
                size = max(1, settings.MODERATION_NON_STREAM_SEGMENT_SIZE)
                pieces = []
                for start in range(0, max(len(answer), 1), size):
                    piece = answer[start:start + size]
                    hit = moderation.check_output(tenant, app_id, feature, piece)
                    if hit is not None and not hit.overridden:
                        pieces = [hit.text]
                        break
                    pieces.append(hit.text if hit is not None else piece)
                self.answer_parts = pieces
        self._finish()
        yield self.end_event()

    def _should_stop(self) -> bool:
        """A stop request, or an answer running longer than APP_MAX_EXECUTION_TIME (ended the same way)."""
        return stopped(self.task_id) or time.perf_counter() - self.started > settings.APP_MAX_EXECUTION_TIME

    def _stop(self):
        self.was_stopped = True
        self.usage = stopped_usage(time.perf_counter() - self.started)
        self._finish()
        yield self.end_event()

    def _agent(self, llm):
        """An agent app: function calling over its tools (apps.agents.chat_runner)."""
        from apps.agents.chat_runner import FunctionCallAgent

        try:
            agent = FunctionCallAgent(self, llm)
        except Exception as exc:  # noqa: BLE001 - a tool that cannot be found ends the answer like a model error
            self.status, self.error = "error", str(exc)
            self._finish()
            yield {"event": "error", **self.base(), "status": 400, "code": "completion_request_error", "message": str(exc)}
            return
        yield from agent.events()

    def thought_event(self) -> dict:
        thought = self.thought
        assert thought is not None
        base = self.base()
        return {"event": "agent_thought", "conversation_id": base.get("conversation_id"), "message_id": base["message_id"],
                "created_at": base["created_at"], "task_id": self.task_id, "id": str(thought.id), "position": thought.position,
                "thought": thought.thought or "", "observation": thought.observation or "", "tool": thought.tool or "",
                "tool_labels": json.loads(thought.tool_labels_str or "{}"),
                "tool_input": thought.tool_input or "", "message_files": []}

    # ------------------------------------------------------------ persistence
    def _finish(self):
        from apps.workflows.runtime.llm import PromptSerializer

        usage = self.usage or empty_usage(time.perf_counter() - self.started)
        message = self.message
        message.answer = "".join(self.answer_parts)
        message.message = PromptSerializer().serialize(model_mode="chat", prompt_messages=self.prompt) if self.prompt else []
        message.message_tokens = int(usage.prompt_tokens or 0)
        message.message_unit_price = usage.prompt_unit_price
        message.message_price_unit = usage.prompt_price_unit
        message.answer_tokens = int(usage.completion_tokens or 0)
        message.answer_unit_price = usage.completion_unit_price
        message.answer_price_unit = usage.completion_price_unit
        message.total_price = usage.total_price
        message.currency = usage.currency or "USD"
        message.provider_response_latency = float(usage.latency or 0)
        message.status = self.status
        message.error = self.error
        message.agent_based = self.spec.mode == "agent-chat"
        message.message_metadata = json.dumps({"annotation_reply": self.annotation_reply() if self.annotation is not None else None,
                                               "retriever_resources": [], "usage": _jsonable_usage(usage, full=True), "reasoning": {}},
                                              ensure_ascii=False)
        message.updated_at = utcnow().replace(microsecond=0)
        message.save()
        conversation = self.conversation
        conversation.dialogue_count = Message.objects.filter(conversation_id=conversation.id).count()
        conversation.updated_at = utcnow().replace(microsecond=0)
        conversation.save(update_fields=["dialogue_count", "updated_at"])
        if self.new_conversation and self.spec.mode != "completion" and self.spec.auto_generate_name:
            from . import naming

            naming.name_conversation(self.spec, conversation, self.spec.query)
        from apps.tracing.tasks import enqueue_message

        enqueue_message(self.spec.app, message)


def run_blocking(run: Run) -> dict:
    events = run.events()
    try:
        for event in events:
            if event.get("event") == "error":
                raise ApiError(int(event.get("status") or 400), event.get("code") or "completion_request_error", event.get("message") or "")
    finally:
        events.close()  # frees the app's concurrency slot at once, also when an error ends the answer
    return run.blocking()


def stream_response(run: Run):
    from django.http import StreamingHttpResponse

    from core.http import live_stream

    def body():
        for event in run.events():
            yield sse_text(event)

    run.client_streams = True
    resp = StreamingHttpResponse(live_stream(body(), on_gone=run.abandon), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def respond(run: Run, response_mode: str | None):
    """Answer a run: the model is called with streaming only when the client streams (flow t sides)."""
    from core.http import ok

    run.spec.stream_model = response_mode == "streaming"

    if response_mode == "streaming":
        return stream_response(run)
    resp = ok(run_blocking(run))
    resp["Content-Type"] = "application/json; charset=utf-8"
    return resp
