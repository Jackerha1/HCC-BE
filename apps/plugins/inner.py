"""Inner API the plugin daemon calls back (backwards invocations of plugins) [Hợp đồng].

The daemon (dify-plugin-daemon 0.6.15, internal/core/dify_invocation/calldify) sends JSON with the
shared key in X-Inner-Api-Key and reads either one JSON answer {"data": ..., "error": ""} or, for
streaming calls, length-prefixed frames of the same shape (core of the contract: see
parity/paritylib/fixtures.py, "lp"). Routes reject bad input the way Dify does: some with
400 {"code": "invalid_param", ...}, the others with 200 {"data": null, "error": "..."}.
"""

import json
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse

from apps.models import providers as P
from apps.models import runtime
from core import encryption, filesign
from core.errors import ApiError
from core.http import live_stream
from core.payload import json_body

from . import daemon
from .daemon import DaemonError


def _lp(payloads) -> bytes:
    out = bytearray()
    for payload in payloads:
        data = json.dumps(payload, ensure_ascii=False).encode()
        out += bytes([0x0F, 0]) + (0x0A).to_bytes(2, "little") + len(data).to_bytes(4, "little") + bytes(6) + data
    return bytes(out)


def _stream(chunks):
    def frames():
        try:
            for chunk in chunks:
                yield _lp([{"data": chunk, "error": ""}])
        except (DaemonError, ApiError) as exc:
            yield _lp([{"data": None, "error": getattr(exc, "message", str(exc))}])

    return StreamingHttpResponse(live_stream(frames()), content_type="text/event-stream; charset=utf-8")


def _answer(data):
    return JsonResponse({"data": data, "error": ""}, json_dumps_params={"ensure_ascii": False})


def _failed(message: str, model_call: bool = False):
    body: dict = {"data": None, "error": message}
    if model_call:
        body.update({"error_code": "invocation_failed", "retryable": False})
    return JsonResponse(body, json_dumps_params={"ensure_ascii": False})


def flask_error(exc: ApiError) -> HttpResponse:
    """An error body byte-for-byte as Dify's Flask app writes it: the daemon puts the raw body into the
    message the plugin sees (compact JSON, ASCII escapes, "/" escaped, trailing newline)."""
    text = json.dumps({"code": exc.code, "message": exc.message, "status": exc.status}, separators=(",", ":")).replace("/", "\\/")
    return HttpResponse(text + "\n", status=exc.status, content_type="application/json")


def inner(handler):
    """Require the plugin inner API key; the view receives the parsed JSON body."""

    def wrapped(request, **kwargs):
        if request.headers.get("X-Inner-Api-Key") != settings.INNER_API_KEY_FOR_PLUGIN:
            return flask_error(ApiError(401, "unauthorized", "Unauthorized"))
        try:
            return handler(request, json_body(request) or {}, **kwargs)
        except ApiError as exc:
            return flask_error(exc)

    wrapped.__name__ = handler.__name__
    return wrapped


def plugin_user(tenant_id: str, user_id: str | None) -> str:
    """The user a plugin call runs as: the given one, else the workspace's default end user."""
    if user_id:
        return user_id
    from apps.applications.models import EndUser

    user = EndUser.objects.filter(tenant_id=tenant_id, app_id=None, type="service_api", session_id="DEFAULT-USER").first()
    if user is None:
        user = EndUser.objects.create(
            tenant_id=tenant_id, type="service_api", session_id="DEFAULT-USER", name="DEFAULT-USER", is_anonymous=True
        )
    return str(user.id)


# ============================================================================ encryption


@inner
def invoke_encrypt(request, body):
    """Encrypt or decrypt the secret fields of plugin settings (endpoint settings, tool credentials)."""
    tenant_id, data = body.get("tenant_id"), dict(body.get("data") or {})
    secret_names = {c.get("name") for c in body.get("config") or [] if c.get("type") == "secret-input"}
    opt = body.get("opt")
    if opt == "encrypt":
        data = {k: (encryption.encrypt(tenant_id, v) if k in secret_names and isinstance(v, str) and v else v) for k, v in data.items()}
    elif opt == "decrypt":
        data = {k: (_decrypted(tenant_id, v) if k in secret_names and isinstance(v, str) else v) for k, v in data.items()}
    elif opt == "clear":
        data = {}
    return _answer({"data": data})


def _decrypted(tenant_id, value: str) -> str:
    try:
        return encryption.decrypt(tenant_id, value)
    except (ValueError, ApiError):
        return value


# ============================================================================ models


def _model(body, model_type: str, disabled_message: bool):
    tenant_id = body.get("tenant_id")
    entry = P.find(tenant_id, body.get("provider") or "")
    model = body.get("model") or ""
    if entry is None:
        raise ApiError(400, "invalid_param", f"Provider {body.get('provider')} does not exist.")
    credentials = runtime.credentials_for(tenant_id, entry, model, model_type)
    if credentials is None:
        message = f"Model {model} is disabled." if disabled_message else f"Model {model} credentials is not initialized."
        raise ApiError(400, "invalid_param", message)
    return tenant_id, entry, credentials


def _dispatch_stream(tenant_id, entry, path, user_id, data):
    return daemon.stream(
        tenant_id,
        f"dispatch/{path}",
        {"user_id": plugin_user(tenant_id, user_id), "data": data},
        plugin_id=entry.plugin_id,
        plugin_unique_identifier=entry.plugin_unique_identifier,
    )


def _dispatch_one(tenant_id, entry, path, user_id, data):
    chunks = list(_dispatch_stream(tenant_id, entry, path, user_id, data))
    return chunks[-1] if chunks else None


def llm_chunk(chunk: dict) -> dict:
    delta = dict(chunk.get("delta") or {})
    message = {k: v for k, v in (delta.get("message") or {}).items() if k not in ("opaque_body", "tool_call_id")}
    delta["message"] = message
    return {"delta": delta, "model": chunk.get("model"), "prompt_messages": [], "system_fingerprint": chunk.get("system_fingerprint", "")}


def _message(m: dict) -> dict:
    """A prompt message passed on to the model plugin without its empty extras; an assistant message keeps
    its tool call list, empty or not (the daemon would send a missing one as null, which the model
    plugin refuses: an agent strategy's ReAct rounds, yc)."""
    out = {k: v for k, v in m.items() if k in ("role", "content", "name") or v}
    if m.get("role") == "assistant":
        out["tool_calls"] = m.get("tool_calls") or []
    return out


@inner
def invoke_llm(request, body):
    tenant_id, entry, credentials = _model(body, "llm", disabled_message=True)
    data = {
        "provider": entry.short,
        "model_type": "llm",
        "model": body.get("model"),
        "credentials": credentials,
        "prompt_messages": [_message(m) for m in body.get("prompt_messages") or []],
        "model_parameters": body.get("completion_params") or {},
        "stop": body.get("stop"),
        "tools": body.get("tools"),
        "stream": bool(body.get("stream", True)),
    }
    chunks = _dispatch_stream(tenant_id, entry, "llm/invoke", body.get("user_id"), data)
    if data["stream"]:
        return _stream(llm_chunk(c) for c in chunks)
    return _stream(llm_result_chunk(c) for c in chunks)


@inner
def invoke_llm_structured_output(request, body):
    """A blocking model call whose answer must follow a JSON schema (one chunk with "structured_output")."""
    from apps.workflows import inner_nodes

    tenant_id, entry, credentials = _model(body, "llm", disabled_message=True)
    schema = body.get("structured_output_schema") or {}
    messages = [_message(m) for m in body.get("prompt_messages") or []]
    params = dict(body.get("completion_params") or {})
    if inner_nodes.native_structured_output(credentials):
        params["json_schema"] = json.dumps(schema)
    else:
        messages = inner_nodes.structured_output_messages(schema, messages)
    data = {"provider": entry.short, "model_type": "llm", "model": body.get("model"), "credentials": credentials,
            "prompt_messages": messages, "model_parameters": params, "stop": body.get("stop"), "tools": body.get("tools"), "stream": False}

    def chunks():
        for chunk in _dispatch_stream(tenant_id, entry, "llm/invoke", body.get("user_id"), data):
            out = llm_result_chunk(chunk)
            out["structured_output"] = inner_nodes.parse_structured_output((out["delta"].get("message") or {}).get("content") or "")
            yield out

    return _stream(chunks())


def _node_call(body, build):
    from apps.workflows import inner_nodes

    tenant_id = body.get("tenant_id")
    try:
        result = inner_nodes.run_node(tenant_id, plugin_user(tenant_id, body.get("user_id")), build(body), body.get("query") or "")
    except Exception as exc:  # noqa: BLE001 - the plugin sees the node's error
        return _failed(str(exc))
    return _answer(result)


@inner
def invoke_parameter_extractor(request, body):
    from apps.workflows import inner_nodes

    return _node_call(body, inner_nodes.parameter_extractor_data)


@inner
def invoke_question_classifier(request, body):
    from apps.workflows import inner_nodes

    return _node_call(body, inner_nodes.question_classifier_data)


USAGE_TIMINGS = {"time_to_first_token": None, "time_to_generate": None}


def llm_result_chunk(chunk: dict) -> dict:
    """A blocking result handed back as one chunk (finish reason "", unnamed message, full usage)."""
    out = llm_chunk(chunk)
    delta = out["delta"]
    delta["finish_reason"] = delta.get("finish_reason") or ""
    delta["message"]["name"] = delta["message"].get("name") or None
    if isinstance(delta.get("usage"), dict):
        delta["usage"] = {**delta["usage"], **{k: v for k, v in USAGE_TIMINGS.items() if k not in delta["usage"]}}
    out["system_fingerprint"] = chunk.get("system_fingerprint") or None
    return out


# Only the embedding routes tag their failures with an error code (as Dify 1.20.0 answers them).
CODED_ERRORS = ("text-embedding",)


def _plain_model_call(body, model_type: str, path: str, extra: dict, status_errors: bool = False):
    try:
        tenant_id, entry, credentials = _model(body, model_type, disabled_message=False)
        data = {"provider": entry.short, "model_type": model_type, "model": body.get("model"), "credentials": credentials, **extra}
        return _answer(_dispatch_one(tenant_id, entry, path, body.get("user_id"), data))
    except ApiError as exc:
        if status_errors:
            raise
        return _failed(exc.message, model_call=model_type in CODED_ERRORS)
    except DaemonError as exc:
        return _failed(P.plugin_error_text(exc), model_call=model_type in CODED_ERRORS)


@inner
def invoke_text_embedding(request, body):
    return _plain_model_call(
        body, "text-embedding", "text_embedding/invoke", {"texts": body.get("texts") or [], "input_type": body.get("input_type", "query")}
    )


@inner
def invoke_multimodal_embedding(request, body):
    return _plain_model_call(
        body,
        "text-embedding",
        "multimodal_embedding/invoke",
        {"documents": body.get("documents") or [], "input_type": body.get("input_type", "query")},
    )


@inner
def invoke_rerank(request, body):
    return _plain_model_call(
        body,
        "rerank",
        "rerank/invoke",
        {
            "query": body.get("query"),
            "docs": body.get("docs") or [],
            "score_threshold": float(body.get("score_threshold") or 0.0),
            "top_n": body.get("top_n"),
        },
    )


@inner
def invoke_tts(request, body):
    tenant_id, entry, credentials = _model(body, "tts", disabled_message=False)
    data = {
        "provider": entry.short,
        "model_type": "tts",
        "model": body.get("model"),
        "credentials": credentials,
        "content_text": body.get("content_text"),
        "voice": body.get("voice"),
    }
    return _stream(_dispatch_stream(tenant_id, entry, "tts/invoke", body.get("user_id"), data))


@inner
def invoke_speech2text(request, body):
    return _plain_model_call(body, "speech2text", "speech2text/invoke", {"file": body.get("file")})


@inner
def invoke_moderation(request, body):
    return _plain_model_call(body, "moderation", "moderation/invoke", {"text": body.get("text")})


@inner
def invoke_summary(request, body):
    from apps.models.models import TenantDefaultModel

    default = TenantDefaultModel.objects.filter(tenant_id=body.get("tenant_id"), model_type="llm").first()
    if default is None:
        return _failed("Default model not found for llm")
    # Summarising with the default LLM needs the prompt and the LLM runtime of the app layer.
    raise NotImplementedError("system summary with a default LLM arrives with the app runtime")


# ============================================================================ tools, apps, files


@inner
def invoke_tool(request, body):
    tenant_id, provider_id, tool = body.get("tenant_id"), body.get("provider") or "", body.get("tool")
    if (body.get("tool_type") or "builtin") != "builtin":
        return _runtime_tool(body)
    plugin_id, _, short = provider_id.rpartition("/")
    try:
        found = daemon.request("GET", tenant_id, "management/tool", params={"provider": short, "plugin_id": plugin_id})
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", f"plugin provider {provider_id} not found") from exc
    tools = (found.get("declaration") or {}).get("tools") or []
    declared = next((t for t in tools if (t.get("identity") or {}).get("name") == tool), None)
    if declared is None:
        raise ApiError(400, "invalid_param", f"Tool with name {tool} not found")
    params = dict(body.get("tool_parameters") or {})
    for param in declared.get("parameters") or []:
        params.setdefault(param["name"], param.get("default") if param.get("default") is not None else "")
    data = {"provider": short, "tool": tool, "tool_parameters": params, "credential_type": "api-key", "credentials": {}}
    payload = {
        "user_id": plugin_user(tenant_id, body.get("user_id")),
        "app_id": None,
        "conversation_id": None,
        "message_id": None,
        "data": data,
    }
    chunks = daemon.stream(
        tenant_id, "dispatch/tool/invoke", payload, plugin_id=plugin_id, plugin_unique_identifier=found.get("plugin_unique_identifier")
    )
    return _stream(_tool_message(c) for c in chunks)


def _runtime_tool(body):
    """An api, workflow or MCP tool a plugin calls (an agent strategy): run here, its messages streamed
    back in the daemon's tool message shape."""
    from apps.tools import runtime as tools_rt

    tenant_id = str(body.get("tenant_id"))
    try:
        target = tools_rt.resolve(tenant_id, str(body.get("tool_type")), str(body.get("provider") or ""), str(body.get("tool") or ""))
    except tools_rt.ToolMissing as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc
    ctx = tools_rt.CallContext(tenant_id=tenant_id, user_id=str(body.get("user_id") or ""), app_id=body.get("app_id"),
                               invoke_from="service-api")
    return _stream(_runtime_messages(target, dict(body.get("tool_parameters") or {}), ctx))


def _runtime_messages(target, parameters: dict, ctx):
    from apps.tools import runtime as tools_rt

    try:
        for kind, value in tools_rt.invoke(target, parameters, ctx):
            if kind == "text":
                yield {"type": "text", "message": {"text": value}, "meta": None}
            elif kind == "json":
                yield {"type": "json", "message": {"json_object": value, "suppress_output": False}, "meta": None}
            elif kind == "link":
                yield {"type": "link", "message": {"text": value}, "meta": None}
            elif kind == "variable":
                yield {"type": "variable", "message": {"variable_name": value[0], "variable_value": value[1], "stream": False},
                       "meta": None}
    except tools_rt.ToolInvokeError as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc


def _tool_message(chunk: dict) -> dict:
    if chunk.get("type") == "json" and isinstance(chunk.get("message"), dict):
        chunk = {**chunk, "message": {"suppress_output": False, **chunk["message"]}}
    return chunk


@inner
def fetch_app_info(request, body):
    from apps.applications.models import App
    from apps.service_api.views import parameters_dict

    app = App.objects.filter(id=_uuid(body.get("app_id")), tenant_id=body.get("tenant_id")).first()
    if app is None:
        raise ApiError(400, "invalid_param", "app not found")
    # Measured on Dify 1.20.0 (flow j): the app's parameters with the moderation and text-to-speech
    # features as the config keeps them.
    return JsonResponse({"data": {"data": parameters_dict(app, raw=True)}, "error": ""}, json_dumps_params={"ensure_ascii": False})


@inner
def invoke_app(request, body):
    from apps.applications.models import App, EndUser
    from apps.apps_runtime import generate as gen
    from apps.service_api.views import run_config

    app = App.objects.filter(id=_uuid(body.get("app_id")), tenant_id=body.get("tenant_id")).first()
    if app is None:
        raise ApiError(400, "invalid_param", "app not found")
    user = EndUser.objects.get(id=plugin_user(str(app.tenant_id), body.get("user_id") or None))
    if app.mode in ("chat", "agent-chat", "completion"):
        run = gen.Run(gen.Spec(app=app, config=run_config(app), caller=gen.Caller("service-api", end_user=user),
                               query=body.get("query") or "", inputs=body.get("inputs") or {},
                               conversation_id=body.get("conversation_id") or None))
        if body.get("response_mode") == "streaming":
            return gen.stream_response(run)
        return JsonResponse(gen.run_blocking(run), json_dumps_params={"ensure_ascii": False})
    raise ApiError(400, "invalid_param", "unexpected app type")


def _uuid(value):
    import uuid

    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@inner
def upload_file_request(request, body):
    """A signed URL where the plugin sends one file (POST /files/upload/for-plugin)."""
    tenant_id = body.get("tenant_id")
    user_id = plugin_user(tenant_id, body.get("user_id"))
    subject = f"{body.get('filename')}|{body.get('mimetype')}|{tenant_id}|{user_id}"
    timestamp, nonce, sign = filesign.sign("upload-for-plugin", subject)
    base = (settings.FILES_URL or "").rstrip("/")
    url = (
        f"{base}/files/upload/for-plugin?timestamp={timestamp}&nonce={nonce}&sign={quote(sign, safe='')}"
        f"&user_id={user_id}&tenant_id={tenant_id}"
    )
    request_store(nonce, body.get("filename"), body.get("mimetype"))
    return _answer({"url": url})


def request_store(nonce: str, filename: str, mimetype: str):
    from core import kv

    kv.set_json(f"plugin_upload:{nonce}", {"filename": filename, "mimetype": mimetype}, settings.FILES_ACCESS_TIMEOUT)
