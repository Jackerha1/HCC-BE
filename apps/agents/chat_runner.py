"""The agent of an agent-chat app: function calling over the app's tools [Hợp đồng: events agent_thought,
agent_message, message_end; message_agent_thoughts rows; the agent log].

Measured on Dify 1.20.0 (flow yc-agent, a model that declares tool calling):
- the "react" strategy runs the same function calling when the model calls tools natively
- each round has a thought row (position 1, 2, ...): it is announced empty, the model answers (streamed
  when the model declares stream-tool-call: one agent_message per chunk, empty ones included), the
  thought is announced again with the tools the model asked for, then once more with what they answered
- the prompt: system = the rendered pre_prompt + "\\n", the query, then for each finished round the
  assistant message with its tool calls and one tool message per call; earlier turns of the
  conversation are not sent
- the app's enabled tools go to the model as functions: the tool's description for the model, its
  "llm" parameters (type, description for the model, the options of a select) and the required ones
- the last round allowed (max_iteration + 1, at most 100) goes without tools
- a thought keeps the round's text (thought and answer), its tokens and prices, the tool names joined
  by ";", the inputs and the answers as JSON objects by tool name ({"parse": {...}}: a tool called
  twice keeps its last call), the labels {name: {en_US: name, zh_Hans: name}} and per tool its time
- what a tool answers to the model is its text messages (a JSON message is not added)
- the message keeps the summed usage, the text of every round and the last round's prompt
"""

import json
import time
from typing import Any

from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.model_runtime.entities.message_entities import (
    AssistantPromptMessage,
    PromptMessage,
    PromptMessageTool,
    SystemPromptMessage,
    ToolPromptMessage,
    UserPromptMessage,
)

from apps.applications.models import MessageAgentThought
from apps.apps_runtime import inputs as forms
from apps.tools import builtin
from apps.tools import runtime as tools_rt

MAX_ITERATION = 99
STREAM_FEATURE = "stream-tool-call"
JSON_TYPES = {"number": "number", "boolean": "boolean", "array": "array", "object": "object"}
LINK_NOTE = "result link: {}. please tell user to check it."
IMAGE_NOTE = "image has been created and sent to user already, you do not need to create it, just tell the user to check it now."


class AgentTool:
    """One enabled tool of the app as the model sees it, with what the app configured for it."""

    def __init__(self, tenant_id, entry: dict):
        self.entry = entry
        self.name = entry.get("tool_name") or ""
        self.target = tools_rt.resolve(tenant_id, str(entry.get("provider_type") or ""), str(entry.get("provider_id") or ""), self.name)
        self.configured = dict(entry.get("tool_parameters") or {})

    def description(self) -> str:
        target = self.target
        if target.kind == "builtin":
            found = builtin.PROVIDERS[target.provider_id]
            tool = next(t for t in found.tools if t.name == self.name)
            return tool.description
        if target.kind == "plugin":
            return ((target.declaration or {}).get("description") or {}).get("llm") or ""
        if target.kind == "api":
            return (target.declaration or {}).get("summary") or ""
        if target.kind == "workflow":
            return target.provider_row.description or ""
        return (target.declaration or {}).get("description") or ""

    def prompt_tool(self) -> PromptMessageTool:
        properties: dict[str, Any] = {}
        required = []
        for param in self.target.parameters:
            if param.get("form") != "llm":
                continue
            kind = str(param.get("type") or "string")
            prop: dict[str, Any] = {"type": JSON_TYPES.get(kind, "string"), "description": param.get("llm_description") or ""}
            if kind == "select" and param.get("options"):
                prop["enum"] = [o.get("value") for o in param["options"]]
            properties[param["name"]] = prop
            if param.get("required"):
                required.append(param["name"])
        return PromptMessageTool(name=self.name, description=self.description(),
                                 parameters={"type": "object", "properties": properties, "required": required})


def tool_answer(messages) -> str:
    out = []
    for kind, value in messages:
        if kind == "text":
            out.append(str(value or ""))
        elif kind == "link":
            out.append(LINK_NOTE.format(value))
        elif kind == "blob":
            out.append(IMAGE_NOTE)
    return "".join(out)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(getattr(part, "data", "") for part in content or [] if getattr(part, "type", None) == "text")


def _arguments(call) -> Any:
    try:
        return json.loads(call.function.arguments) if call.function.arguments else {}
    except ValueError:
        return {}


def _usage_columns(thought: MessageAgentThought, usage: LLMUsage | None):
    if usage is None:
        return
    thought.message_token, thought.answer_token, thought.tokens = usage.prompt_tokens, usage.completion_tokens, usage.total_tokens
    thought.message_unit_price, thought.answer_unit_price = usage.prompt_unit_price, usage.completion_unit_price
    thought.message_price_unit, thought.answer_price_unit = usage.prompt_price_unit, usage.completion_price_unit
    thought.total_price, thought.latency = usage.total_price, usage.latency


class FunctionCallAgent:
    """Runs the rounds of one answer for generate.Run (which owns the message, events and saving)."""

    def __init__(self, run, llm):
        self.run, self.llm = run, llm
        spec = run.spec
        mode = spec.config.get("agent_mode") or {}
        self.tools = [AgentTool(spec.app.tenant_id, entry) for entry in mode.get("tools") or [] if entry.get("enabled", True)]
        self.max_rounds = min(int(mode.get("max_iteration") or 5), MAX_ITERATION) + 1
        features = []
        try:
            features = [str(getattr(f, "value", f)) for f in llm.get_model_schema().features or []]
        except ValueError:
            pass
        self.stream = STREAM_FEATURE in features

    def base_prompt(self) -> list[PromptMessage]:
        spec = self.run.spec
        rendered = forms.render(spec.config.get("pre_prompt"), self.run.inputs)
        messages: list[PromptMessage] = []
        if rendered:
            messages.append(SystemPromptMessage(content=rendered + "\n"))
        messages.append(UserPromptMessage(content=spec.query))
        return messages

    def _call(self, prompt, tools) -> Any:
        llm = self.llm
        return llm.invoke_llm(prompt_messages=prompt, model_parameters=llm.parameters, tools=tools or None, stop=llm.stop,
                              stream=self.stream)

    def events(self):
        run = self.run
        spec = run.spec
        base = self.base_prompt()
        rounds: list[PromptMessage] = []
        total: LLMUsage | None = None
        answer: list[str] = []
        prompt_tools = [t.prompt_tool() for t in self.tools]
        by_name = {t.name: t for t in self.tools}
        step = 1
        calling = True
        while calling and step <= self.max_rounds:
            calling = False
            prompt = base + rounds
            run.prompt = prompt
            thought = MessageAgentThought.objects.create(
                message_id=run.message.id, position=step, thought="", tool="", tool_input="", observation="", tool_labels_str="{}",
                tool_meta_str="{}", message_files="[]", created_by_role=spec.caller.role, created_by=spec.caller.user_id,
                currency="USD", latency=0)
            run.thought = thought
            yield run.thought_event()
            text_parts: list[str] = []
            calls: list = []
            usage: LLMUsage | None = None
            try:
                result = self._call(prompt, prompt_tools if step < self.max_rounds else [])
                if self.stream:
                    for chunk in result:
                        message = chunk.delta.message
                        calls += list(message.tool_calls or []) if message else []
                        piece = _text(message.content) if message else ""
                        text_parts.append(piece)
                        yield {"event": "agent_message", **run.base(), "answer": piece}
                        if chunk.delta.usage:
                            usage = chunk.delta.usage
                else:
                    calls = list(result.message.tool_calls or []) if result.message else []
                    piece = _text(result.message.content) if result.message else ""
                    text_parts.append(piece)
                    usage = result.usage
                    yield {"event": "agent_message", **run.base(), "answer": piece}
            except Exception as exc:  # noqa: BLE001 - surfaced as an error event
                run.usage = total
                run.answer_parts = answer
                run.status, run.error = "error", str(exc)
                run._finish()
                yield {"event": "error", **run.base(), "status": 400, "code": "completion_request_error", "message": str(exc)}
                return
            text = "".join(text_parts)
            answer.append(text)
            if usage is not None:
                total = usage if total is None else total.plus(usage)
            names = [c.function.name for c in calls]
            arguments = [_arguments(c) for c in calls]
            inputs = {c.function.name: args for c, args in zip(calls, arguments, strict=True)}  # by name: the last call stays
            thought.thought, thought.answer = text, text
            thought.tool = ";".join(names)
            thought.tool_input = json.dumps(inputs, ensure_ascii=False) if calls else ""
            thought.tool_labels_str = json.dumps({n: {"en_US": n, "zh_Hans": n} for n in names}, ensure_ascii=False)
            thought.message = json.dumps([m.model_dump(mode="json") for m in prompt], ensure_ascii=False)
            _usage_columns(thought, usage)
            thought.save()
            yield run.thought_event()
            if not calls:
                break
            calling = True
            rounds.append(AssistantPromptMessage(content=text, tool_calls=calls))
            observations: dict[str, str] = {}
            meta: dict[str, dict] = {}
            for call, args in zip(calls, arguments, strict=True):
                name = call.function.name
                started = time.perf_counter()
                error = None
                tool = by_name.get(name)
                try:
                    if tool is None:
                        raise tools_rt.ToolMissing(f"there is not a tool named {name}")
                    parameters = {**tool.configured, **(args if isinstance(args, dict) else {})}
                    ctx = tools_rt.CallContext(tenant_id=str(spec.app.tenant_id), user_id=str(spec.caller.user_id), app_id=str(spec.app.id),
                                               conversation_id=str(run.conversation.id), message_id=str(run.message.id),
                                               invoke_from=spec.caller.invoke_from)
                    response = tool_answer(tools_rt.invoke(tool.target, parameters, ctx))
                except (tools_rt.ToolMissing, tools_rt.ToolInvokeError) as exc:
                    error = str(exc)
                    response = f"tool invoke error: {error}"
                observations[name] = response
                meta[name] = {"time_cost": round(time.perf_counter() - started, 6), "error": error, "tool_config": None,
                              "tool_parameters": {}}
                rounds.append(ToolPromptMessage(content=response, tool_call_id=call.id, name=name))
            thought.observation = json.dumps(observations, ensure_ascii=False)
            thought.tool_meta_str = json.dumps(meta, ensure_ascii=False)
            thought.save(update_fields=["observation", "tool_meta_str"])
            yield run.thought_event()
            step += 1
        run.usage = total
        run.answer_parts = ["".join(answer)]
        run._finish()
        yield run.end_event()
