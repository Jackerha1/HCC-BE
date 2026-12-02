"""Inner API the agent backend calls back (X-Inner-Api-Key = INNER_API_KEY) [Hợp đồng: routes and answers observed between
Dify 1.20.0's agent backend and its API, flows zc, zd, ze].

  POST /inner/api/agent/llm/invoke                    the run's model call, streamed back ({"code", "data", "message"} events)
  POST /inner/api/agent/tools/invoke                  a Dify tool of the run -> {messages, metadata, observation}
  POST /inner/api/knowledge/retrieve                  knowledge search -> {results, usage}
  POST /inner/api/agent/files/upload-request          a signed URL to upload a file the agent made
  POST /inner/api/agent/files/download-request        a signed URL of a file handle
  POST /inner/api/agent-config/<agent>/download-request   a configuration file or skill of the run's configuration version
  POST /inner/api/agent-config/<agent>/note           the configuration note pushed from the sandbox
"""

import base64
import json
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse

from core import filesign
from core.errors import ApiError
from core.http import live_stream
from core.payload import json_body

from . import config_package as package
from . import soul as souls
from .models import Agent, AgentConfigDraft, AgentConfigSnapshot

MAX_UPLOAD = 52428800


def agent_inner(handler):
    def wrapped(request, **kwargs):
        if not settings.INNER_API_KEY or request.headers.get("X-Inner-Api-Key") != settings.INNER_API_KEY:
            return JsonResponse({"code": "unauthorized", "message": "Unauthorized", "status": 401}, status=401)
        try:
            return handler(request, json_body(request) or {}, **kwargs)
        except ApiError as exc:
            return exc.response()

    wrapped.__name__ = handler.__name__
    return wrapped


def _chunk(chunk: dict) -> dict:
    delta = dict(chunk.get("delta") or {})
    delta["message"] = {k: v for k, v in (delta.get("message") or {}).items() if k not in ("opaque_body", "tool_call_id")}
    return {"delta": delta, "model": chunk.get("model"), "system_fingerprint": chunk.get("system_fingerprint", "")}


@agent_inner
def llm_invoke(request, body):
    from apps.plugins import inner as plugin_inner

    caller, target = body.get("caller") or {}, body.get("target") or {}
    tenant_id, entry, credentials = plugin_inner._model(
        {"tenant_id": caller.get("tenant_id"), "provider": target.get("provider"), "model": target.get("model")},
        "llm",
        disabled_message=True,
    )
    data = {
        "provider": entry.short,
        "model_type": "llm",
        "model": target.get("model"),
        "credentials": credentials,
        "prompt_messages": [plugin_inner._message(m) for m in target.get("prompt_messages") or []],
        "model_parameters": target.get("model_parameters") or {},
        "stop": target.get("stop"),
        "tools": target.get("tools"),
        "stream": True,
    }
    chunks = plugin_inner._dispatch_stream(tenant_id, entry, "llm/invoke", caller.get("user_id"), data)

    def events():
        try:
            for chunk in chunks:
                yield "data: " + json.dumps({"code": 0, "data": _chunk(chunk), "message": ""}, ensure_ascii=False) + "\n\n"
        except Exception as exc:  # noqa: BLE001 - the model's failure is the run's to report
            yield "data: " + json.dumps({"code": 500, "data": None, "message": str(exc)}, ensure_ascii=False) + "\n\n"

    resp = StreamingHttpResponse(live_stream(events()), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    return resp


@agent_inner
def tools_invoke(request, body):
    from apps.tools import runtime as tools_rt

    caller, tool = body.get("caller") or {}, body.get("tool") or {}
    tenant_id = str(caller.get("tenant_id"))
    try:
        target = tools_rt.resolve(
            tenant_id, str(tool.get("provider_type") or "builtin"), str(tool.get("provider_id") or ""), str(tool.get("tool_name") or "")
        )
    except tools_rt.ToolMissing as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc
    ctx = tools_rt.CallContext(
        tenant_id=tenant_id,
        user_id=str(caller.get("user_id") or ""),
        app_id=caller.get("app_id"),
        invoke_from=caller.get("invoke_from") or "service-api",
    )
    parameters = {**(tool.get("runtime_parameters") or {}), **(tool.get("tool_parameters") or {})}
    messages, texts = [], []
    try:
        for kind, value in tools_rt.invoke(target, parameters, ctx):
            if kind in ("text", "link"):
                messages.append({"type": kind, "message": {"text": value}, "meta": None})
                texts.append(str(value))
            elif kind == "json":
                messages.append({"type": "json", "message": {"json_object": value}, "meta": None})
                texts.append(json.dumps(value, ensure_ascii=False))
    except tools_rt.ToolInvokeError as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc
    return JsonResponse(
        {
            "messages": messages,
            "observation": "\n".join(texts),
            "metadata": {
                "provider_type": tool.get("provider_type"),
                "provider_id": tool.get("provider_id"),
                "tool_name": tool.get("tool_name"),
            },
        },
        json_dumps_params={"ensure_ascii": False},
    )


@agent_inner
def knowledge_retrieve(request, body):
    from apps.workflows.runtime.knowledge import retrieve_results

    caller, retrieval = body.get("caller") or {}, body.get("retrieval") or {}
    threshold = retrieval.get("score_threshold")
    results = retrieve_results(
        caller.get("tenant_id"),
        body.get("dataset_ids") or [],
        body.get("query") or "",
        top_k=int(retrieval.get("top_k") or 4),
        threshold=threshold if threshold else None,
        reranking_enable=bool(retrieval.get("reranking_enable")),
    )
    usage = {
        "prompt_tokens": 0,
        "prompt_unit_price": "0.0",
        "prompt_price_unit": "0.0",
        "prompt_price": "0.0",
        "completion_tokens": 0,
        "completion_unit_price": "0.0",
        "completion_price_unit": "0.0",
        "completion_price": "0.0",
        "total_tokens": 0,
        "total_price": "0.0",
        "currency": "USD",
        "latency": 0.0,
    }
    return JsonResponse({"results": results, "usage": usage}, json_dumps_params={"ensure_ascii": False})


@agent_inner
def files_upload_request(request, body):
    """Where the sandbox uploads a file the agent made (a tool file of the conversation)."""
    from apps.plugins.inner import request_store

    tenant_id, user_id = body.get("tenant_id"), body.get("user_id")
    subject = f"{body.get('filename')}|{body.get('mimetype')}|{tenant_id}|{user_id}"
    timestamp, nonce, sign = filesign.sign("upload-for-plugin", subject)
    request_store(nonce, body.get("filename"), body.get("mimetype"))
    uri = (
        f"/files/upload/for-plugin?timestamp={timestamp}&nonce={nonce}&sign={quote(sign, safe='')}&user_id={user_id}"
        f"&tenant_id={tenant_id}&conversation_id={body.get('conversation_id') or ''}&user_from={body.get('user_from') or ''}"
        f"&max_size={int(body.get('max_size') or MAX_UPLOAD)}"
    )
    return JsonResponse({"upload_uri": uri})


def _record_id(reference: str) -> str | None:
    if not reference.startswith("dify-file-ref:"):
        return None
    try:
        return json.loads(base64.b64decode(reference.split(":", 1)[1])).get("record_id")
    except (ValueError, TypeError):
        return None


@agent_inner
def files_download_request(request, body):
    from apps.files.models import ToolFile, UploadFile
    from apps.workflows.runtime.files import tool_file_url

    file, tenant_id = body.get("file") or {}, body.get("tenant_id")
    record = _record_id(file.get("reference") or "")
    method = file.get("transfer_method")
    if record and method == "tool_file":
        row = ToolFile.objects.filter(id=record, tenant_id=tenant_id).first()
        if row is not None:
            extension = "." + row.name.rsplit(".", 1)[-1] if "." in row.name else ".bin"
            return JsonResponse(
                {
                    "download_uri": tool_file_url(str(row.id), extension, base=""),
                    "filename": row.name,
                    "mime_type": row.mimetype,
                    "size": row.size,
                }
            )
    if record and method == "local_file":
        row = UploadFile.objects.filter(id=record, tenant_id=tenant_id).first()
        if row is not None:
            return JsonResponse(
                {
                    "download_uri": filesign.signed_url(row.id, "file-preview", base=""),
                    "filename": row.name,
                    "mime_type": row.mime_type,
                    "size": row.size,
                }
            )
    raise ApiError(404, "not_found", "Invalid upload file")


def _version_soul(agent: Agent, version_id, kind: str) -> tuple[dict, object]:
    row: AgentConfigDraft | AgentConfigSnapshot | None
    if kind in ("draft", "build_draft"):
        row = AgentConfigDraft.objects.filter(id=version_id, agent_id=agent.id).first()
    else:
        row = AgentConfigSnapshot.objects.filter(id=version_id, agent_id=agent.id).first()
    if row is None:
        raise ApiError(404, "agent_version_not_found_error", "Agent config version not found.")
    return souls.load(row.config_snapshot), row


@agent_inner
def config_download_request(request, body, agent_id):
    from apps.files.models import ToolFile, UploadFile
    from apps.workflows.runtime.files import tool_file_url

    agent = Agent.objects.filter(id=agent_id, tenant_id=body.get("tenant_id")).first()
    if agent is None:
        raise ApiError(404, "agent_not_found_error", "Agent not found.")
    soul, _row = _version_soul(agent, body.get("config_version_id"), body.get("config_version_kind") or "snapshot")
    wanted = body.get("config") or {}
    if wanted.get("kind") == "skill":
        from .chat import skill_packages

        ref = next((s for s in skill_packages(agent, soul) if s.get("name") == wanted.get("name")), None)
        tool_file = ToolFile.objects.filter(id=ref["file_id"]).first() if ref else None
        if tool_file is None:
            raise package.skill_not_found()
        return JsonResponse(
            {
                "download_uri": tool_file_url(str(tool_file.id), ".zip", base="") + "&as_attachment=true",
                "filename": f"{ref['name']}.zip",
                "mime_type": "application/zip",
                "size": tool_file.size,
            }
        )
    ref = next((f for f in soul.get("config_files") or [] if f.get("name") == wanted.get("name")), None)
    upload = UploadFile.objects.filter(id=ref["file_id"]).first() if ref else None
    if upload is None:
        raise package.file_not_found()
    return JsonResponse(
        {
            "download_uri": filesign.signed_url(upload.id, "file-preview", base="") + "&as_attachment=true",
            "filename": ref["name"],
            "mime_type": upload.mime_type,
            "size": upload.size,
        }
    )


@agent_inner
def config_note(request, body, agent_id):
    agent = Agent.objects.filter(id=agent_id, tenant_id=body.get("tenant_id")).first()
    if agent is None:
        raise ApiError(404, "agent_not_found_error", "Agent not found.")
    soul, row = _version_soul(agent, body.get("config_version_id"), body.get("config_version_kind") or "snapshot")
    if not isinstance(row, AgentConfigDraft):
        raise ApiError(400, "config_version_read_only", "the configuration version is read-only")
    soul["config_note"] = body.get("note") or ""
    row.config_snapshot = souls.dump(soul)
    row.save(update_fields=["config_snapshot"])
    return HttpResponse(json.dumps({"result": "success"}), content_type="application/json")
