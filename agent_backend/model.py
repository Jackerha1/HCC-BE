"""A pydantic-ai model whose calls go to the workspace's model through HCC-BE (`/inner/api/agent/llm/invoke`).

Messages are sent in Dify's prompt message shape (system, user, assistant with tool calls, tool results); the system
prompt is added to every call and is not kept in the run's history. The answer streams back as the plugin daemon's
chunks: text deltas, whole tool calls, and the usage on the last chunk.
"""

import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.usage import RequestUsage

from . import inner_client

FINISH = {"tool_calls": "tool_call", "stop": "stop", "length": "length", "content_filter": "content_filter"}


@dataclass
class CallLog:
    """What the run's model calls cost, summed (the run's `usage`)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency: float = 0.0
    calls: int = 0

    def as_usage(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "prompt_unit_price": "0",
            "prompt_price_unit": "0",
            "prompt_price": "0",
            "completion_tokens": self.completion_tokens,
            "completion_unit_price": "0",
            "completion_price_unit": "0",
            "completion_price": "0",
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "total_price": "0",
            "currency": "USD",
            "latency": self.latency,
            "time_to_first_token": None,
            "time_to_generate": None,
        }


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item if isinstance(item, str) else str(getattr(item, "content", item)) for item in content)
    return json.dumps(content, ensure_ascii=False, default=str)


def prompt_messages(system: list[str], messages: list[ModelMessage]) -> list[dict]:
    out = [{"role": "system", "content": text, "name": None} for text in system if text]
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, SystemPromptPart):
                    out.append({"role": "system", "content": part.content, "name": None})
                elif isinstance(part, UserPromptPart):
                    out.append({"role": "user", "content": _text(part.content), "name": None})
                elif isinstance(part, ToolReturnPart):
                    out.append(
                        {"role": "tool", "content": part.model_response_str(), "name": part.tool_name, "tool_call_id": part.tool_call_id}
                    )
                elif isinstance(part, RetryPromptPart):
                    if part.tool_name:
                        out.append(
                            {"role": "tool", "content": part.model_response(), "name": part.tool_name, "tool_call_id": part.tool_call_id}
                        )
                    else:
                        out.append({"role": "user", "content": part.model_response(), "name": None})
        elif isinstance(message, ModelResponse):
            text = "".join(p.content for p in message.parts if isinstance(p, TextPart))
            calls = [
                {"id": p.tool_call_id, "type": "function", "function": {"name": p.tool_name, "arguments": p.args_as_json_str()}}
                for p in message.parts
                if isinstance(p, ToolCallPart)
            ]
            entry = {"role": "assistant", "content": text, "name": None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)
    return out


def tool_specs(parameters: ModelRequestParameters) -> list[dict]:
    tools = list(parameters.function_tools) + list(parameters.output_tools)
    return [{"name": t.name, "description": t.description or "", "parameters": t.parameters_json_schema} for t in tools]


@dataclass
class InnerModel(Model):
    """The run's model: provider and model of the `llm` layer, called on behalf of the run's caller."""

    plugin_id: str
    model_provider: str
    model: str
    caller: dict
    system_messages: list[str]
    log: CallLog = field(default_factory=CallLog)

    def __post_init__(self):
        super().__init__()

    @property
    def model_name(self) -> str:
        return self.model

    @property
    def system(self) -> str:
        return f"DifyAPI/{self.plugin_id}"

    def _payload(self, messages: list[ModelMessage], parameters: ModelRequestParameters) -> dict:
        self.log.calls += 1
        caller = {
            **self.caller,
            "call_index": self.log.calls,
            "invocation_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.caller.get('agent_run_id')}:{self.log.calls}")),
        }
        provider = self.model_provider if self.model_provider.count("/") >= 2 else f"{self.plugin_id}/{self.model_provider}"
        return {
            "caller": caller,
            "target": {
                "provider": provider,
                "model": self.model,
                "prompt_messages": prompt_messages(self.system_messages, messages),
                "model_parameters": {},
                "tools": tool_specs(parameters),
                "stop": None,
                "stream": True,
            },
        }

    async def request(self, messages, model_settings, model_request_parameters) -> ModelResponse:
        async with self.request_stream(messages, model_settings, model_request_parameters) as stream:
            async for _event in stream:
                pass
            return stream.get()

    @asynccontextmanager
    async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None) -> AsyncIterator[StreamedResponse]:
        payload = self._payload(messages, model_request_parameters)
        yield InnerStreamedResponse(
            model_request_parameters=model_request_parameters,
            _model_name=self.model,
            _provider_name=self.system,
            _chunks=inner_client.llm_stream(payload),
            _log=self.log,
        )


@dataclass
class InnerStreamedResponse(StreamedResponse):
    _model_name: str = ""
    _provider_name: str = ""
    _chunks: AsyncIterator[dict] | None = None
    _log: CallLog | None = None
    _timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    async def _get_event_iterator(self):
        started = time.perf_counter()
        async for chunk in self._chunks:
            delta = chunk.get("delta") or {}
            message = delta.get("message") or {}
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(item.get("data", "") if isinstance(item, dict) else str(item) for item in content)
            if content:
                for event in self._parts_manager.handle_text_delta(
                    vendor_part_id="content", content=content, provider_name=self._provider_name
                ):
                    yield event
            for index, call in enumerate(message.get("tool_calls") or []):
                function = call.get("function") or {}
                if call.get("id") and function.get("name"):
                    yield self._parts_manager.handle_tool_call_part(
                        vendor_part_id=call["id"],
                        tool_name=function["name"],
                        args=function.get("arguments") or "{}",
                        tool_call_id=call["id"],
                        provider_name=self._provider_name,
                    )
                else:
                    event = self._parts_manager.handle_tool_call_delta(
                        vendor_part_id=index,
                        tool_name=function.get("name"),
                        args=function.get("arguments"),
                        tool_call_id=call.get("id"),
                        provider_name=self._provider_name,
                    )
                    if event is not None:
                        yield event
            usage = delta.get("usage")
            if usage:
                self._usage = RequestUsage(input_tokens=usage.get("prompt_tokens") or 0, output_tokens=usage.get("completion_tokens") or 0)
                if self._log is not None:
                    self._log.prompt_tokens += usage.get("prompt_tokens") or 0
                    self._log.completion_tokens += usage.get("completion_tokens") or 0
                    self._log.latency += float(usage.get("latency") or (time.perf_counter() - started))
            if delta.get("finish_reason"):
                self.finish_reason = FINISH.get(delta["finish_reason"], "stop")

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def provider_name(self) -> str | None:
        return self._provider_name

    @property
    def provider_url(self) -> str | None:
        return None

    @property
    def timestamp(self) -> datetime:
        return self._timestamp
