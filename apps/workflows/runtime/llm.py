"""LLM calls of workflow nodes (llm, question-classifier, parameter-extractor) through the plugin daemon.

The daemon request has the shape Dify 1.20.0 sends for a workflow node: {"app_id", "user_id",
"data": {provider (plugin-local name), model_type, model, credentials, prompt_messages,
model_parameters, stop, tools, stream}}; `stop` and `tools` are null when the node has none.
Streamed chunks are turned into graphon LLM results with graphon's own chunk parsing.
"""

from collections.abc import Generator, Mapping, Sequence
from typing import Any, cast

from graphon.dsl.slim.llm import _collect_llm_result, _llm_chunk_generator  # graphon's chunk parsing (Apache-2.0)
from graphon.model_runtime.entities.message_entities import PromptMessage, PromptMessageTool
from graphon.model_runtime.entities.model_entities import AIModelEntity
from graphon.model_runtime.utils.encoders import jsonable_encoder
from graphon.nodes.llm.runtime_protocols import LLMProtocol

from apps.indexing.model_calls import ModelUnavailable
from apps.models import providers as P
from apps.models import runtime
from apps.plugins import daemon


class LLMCallError(Exception):
    pass


class DaemonLLM(LLMProtocol):
    def __init__(self, *, tenant_id: str, app_id: str | None, user_id: str | None, provider: str, model: str,
                 parameters: Mapping[str, Any] | None = None, stop: Sequence[str] | None = None):
        entry = P.find(tenant_id, provider or "")
        if entry is None:
            raise ModelUnavailable(f"Provider {provider} does not exist.")
        credentials = runtime.credentials_for(tenant_id, entry, model, "llm")
        if credentials is None:
            raise ModelUnavailable(f"Model {model} credentials is not initialized.")
        self._tenant_id, self._app_id, self._user_id = tenant_id, app_id, user_id
        self._entry, self._credentials = entry, credentials
        self._provider, self._model = provider, model
        self._parameters = dict(parameters or {})
        self._stop = list(stop) if stop else None

    # ------------------------------------------------------------ properties
    @property
    def provider(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def parameters(self) -> Mapping[str, Any]:
        return dict(self._parameters)

    @parameters.setter
    def parameters(self, value: Mapping[str, Any]) -> None:
        self._parameters = dict(value)

    @property
    def stop(self) -> Sequence[str] | None:
        return None if self._stop is None else list(self._stop)

    # ------------------------------------------------------------ calls
    def _payload(self, data: dict) -> dict:
        payload: dict = {"data": {"provider": self._entry.short, "model_type": "llm", "model": self._model,
                                  "credentials": self._credentials,
                                  **data}}
        if self._user_id is not None:  # basic chat apps send no user id (t-basic-apps sides)
            payload["user_id"] = self._user_id
        if self._app_id is not None:  # "" for node calls a plugin makes outside any app
            payload["app_id"] = self._app_id
        return payload

    def _dispatch(self, path: str, data: dict):
        try:
            yield from daemon.stream(self._tenant_id, f"dispatch/{path}", self._payload(data), plugin_id=self._entry.plugin_id,
                                     plugin_unique_identifier=self._entry.plugin_unique_identifier)
        except daemon.DaemonError as exc:
            raise LLMCallError(P.plugin_error_text(exc)) from exc

    def get_model_schema(self) -> AIModelEntity:
        schema = runtime.model_schema(self._tenant_id, self._entry, self._model, "llm", self._credentials)
        if not schema:
            raise ValueError(f"Model schema not found for {self._provider}/{self._model}")
        return AIModelEntity.model_validate(schema)

    def get_llm_num_tokens(self, prompt_messages: Sequence[PromptMessage]) -> int:
        from django.conf import settings

        if not settings.PLUGIN_BASED_TOKEN_COUNTING_ENABLED:
            return 0  # as Dify: plugin token counting is off unless PLUGIN_BASED_TOKEN_COUNTING_ENABLED
        chunks = list(self._dispatch("llm/num_tokens", {"prompt_messages": [jsonable_encoder(m) for m in prompt_messages], "tools": []}))
        return int((chunks[-1] if chunks else {}).get("num_tokens") or 0)

    def _invoke(self, *, prompt_messages, model_parameters, tools, stop, stream: bool, structured: bool):
        effective_stop = stop if stop is not None else self._stop
        data = {
            "prompt_messages": [jsonable_encoder(m) for m in prompt_messages],
            "model_parameters": dict(model_parameters),
            "stop": list(effective_stop) if effective_stop else None,
            "tools": [jsonable_encoder(t) for t in tools] if tools else None,
            "stream": bool(stream),
        }
        chunks = self._dispatch("llm/invoke", data)
        generator = cast(Any, _llm_chunk_generator)(model=self._model, prompt_messages=prompt_messages, chunks=chunks,
                                                    expect_structured_output=structured)
        if stream:
            return generator
        return cast(Any, _collect_llm_result)(model=self._model, prompt_messages=prompt_messages, chunks=generator,
                                              expect_structured_output=structured)

    def invoke_llm(self, *, prompt_messages: Sequence[PromptMessage], model_parameters: Mapping[str, Any],
                   tools: Sequence[PromptMessageTool] | None, stop: Sequence[str] | None, stream: bool):
        return self._invoke(prompt_messages=prompt_messages, model_parameters=model_parameters, tools=tools, stop=stop, stream=stream,
                            structured=False)

    def invoke_llm_with_structured_output(self, *, prompt_messages: Sequence[PromptMessage], json_schema: Mapping[str, Any],
                                          model_parameters: Mapping[str, Any], stop: Sequence[str] | None, stream: bool):
        params = dict(model_parameters)
        params["json_schema"] = dict(json_schema)
        return self._invoke(prompt_messages=prompt_messages, model_parameters=params, tools=None, stop=stop, stream=stream,
                            structured=True)

    def is_structured_output_parse_error(self, error: Exception) -> bool:
        from graphon.dsl.slim.llm import SlimStructuredOutputParseError

        return isinstance(error, SlimStructuredOutputParseError)


class PromptSerializer:
    """Prompt messages as model nodes keep them in process_data: [{"role", "text", "files"}]."""

    def serialize(self, *, model_mode, prompt_messages: Sequence[PromptMessage]) -> object:
        out = []
        for message in prompt_messages:
            content = message.content
            text = content if isinstance(content, str) else "".join(
                getattr(part, "data", "") for part in (content or []) if getattr(part, "type", None) == "text")
            files = [] if isinstance(content, str) or content is None else [
                jsonable_encoder(part) for part in content if getattr(part, "type", None) != "text"]
            item = {"role": message.role.value if hasattr(message.role, "value") else str(message.role), "text": text, "files": files}
            calls = getattr(message, "tool_calls", None)
            if calls:  # an agent round's assistant message (yc: kept with the message as id, type, function)
                item["tool_calls"] = [{"id": c.id, "type": c.type, "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                      for c in calls]
            out.append(item)
        return out


__all__ = ["DaemonLLM", "LLMCallError", "PromptSerializer", "Generator"]
