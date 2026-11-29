"""Console routes for plugin endpoints and dynamic parameter options, and the upload route plugins
send files to [Hợp đồng]."""

import base64
import json
import mimetypes
import uuid
from urllib.parse import unquote

from django.conf import settings
from pydantic import BaseModel, ValidationError

from core import filesign, kv, storage
from core.errors import ApiError, internal_error
from core.http import console, ok
from core.payload import body, query

from . import daemon, entities
from .daemon import DaemonError


def _call(method, ctx, path, **kwargs):
    try:
        return daemon.request(method, str(ctx.tenant.id), path, **kwargs)
    except DaemonError as exc:
        raise internal_error() from exc


def mask(value: str) -> str:
    """How endpoint secrets are shown: first and last two characters around stars."""
    if not isinstance(value, str) or len(value) <= 4:
        return value
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def endpoint_entity(src: dict) -> dict:
    declaration = src.get("declaration") or {}
    secrets_ = {s.get("name") for s in declaration.get("settings") or [] if s.get("type") == "secret-input"}
    settings_ = {k: (mask(v) if k in secrets_ else v) for k, v in (src.get("settings") or {}).items()}
    out = {k: v for k, v in src.items() if k != "user_id"}
    out.update(
        {
            "settings": settings_,
            "created_at": entities.ts(src.get("created_at")),
            "updated_at": entities.ts(src.get("updated_at")),
            "expired_at": entities.ts(src.get("expired_at")),
            "url": settings.ENDPOINT_URL_TEMPLATE.replace("{hook_id}", src.get("hook_id", "")),
        }
    )
    return out


class PageQuery(BaseModel):
    page: int = 1
    page_size: int = 100


@console
def endpoint_list(request, ctx):
    q = query(request, PageQuery)
    data = _call("GET", ctx, "endpoint/list", params={"page": q.page, "page_size": q.page_size})
    return ok({"endpoints": [endpoint_entity(e) for e in data or []]})


class PluginPageQuery(PageQuery):
    plugin_id: str


@console
def endpoint_list_plugin(request, ctx):
    q = query(request, PluginPageQuery)
    data = _call("GET", ctx, "endpoint/list/plugin", params={"plugin_id": q.plugin_id, "page": q.page, "page_size": q.page_size})
    return ok({"endpoints": [endpoint_entity(e) for e in data or []]})


class CreatePayload(BaseModel):
    plugin_unique_identifier: str
    settings: dict
    name: str


@console
def endpoint_create(request, ctx):
    payload = body(request, CreatePayload)
    _call(
        "POST",
        ctx,
        "endpoint/setup",
        json_body={
            "plugin_unique_identifier": payload.plugin_unique_identifier,
            "settings": payload.settings,
            "name": payload.name,
            "user_id": str(ctx.account.id),
        },
    )
    return ok({"success": True})


class UpdatePayload(BaseModel):
    endpoint_id: str
    settings: dict
    name: str


def _update(ctx, endpoint_id: str, name: str, settings_: dict):
    _call(
        "POST",
        ctx,
        "endpoint/update",
        json_body={"endpoint_id": endpoint_id, "name": name, "settings": settings_, "user_id": str(ctx.account.id)},
    )
    return ok({"success": True})


@console
def endpoint_update(request, ctx):
    payload = body(request, UpdatePayload)
    return _update(ctx, payload.endpoint_id, payload.name, payload.settings)


class PatchPayload(BaseModel):
    settings: dict
    name: str


@console
def endpoint_patch(request, ctx, id):
    payload = body(request, PatchPayload)
    return _update(ctx, str(id), payload.name, payload.settings)


class IdPayload(BaseModel):
    endpoint_id: str


def _by_id(ctx, path: str, endpoint_id: str):
    _call("POST", ctx, path, json_body={"endpoint_id": endpoint_id})
    return ok({"success": True})


@console
def endpoint_delete(request, ctx):
    return _by_id(ctx, "endpoint/remove", body(request, IdPayload).endpoint_id)


@console
def endpoint_delete_rest(request, ctx, id):
    return _by_id(ctx, "endpoint/remove", str(id))


@console
def endpoint_enable(request, ctx):
    return _by_id(ctx, "endpoint/enable", body(request, IdPayload).endpoint_id)


@console
def endpoint_disable(request, ctx):
    return _by_id(ctx, "endpoint/disable", body(request, IdPayload).endpoint_id)


# ============================================================================ dynamic options


class OptionsQuery(BaseModel):
    plugin_id: str
    provider: str
    action: str
    parameter: str
    provider_type: str


@console
def dynamic_options(request, ctx):
    q = query(request, OptionsQuery)
    tenant_id = str(ctx.tenant.id)
    short = q.provider.rpartition("/")[2]
    found = _call("GET", ctx, "management/tool", params={"provider": short, "plugin_id": q.plugin_id})
    data = {"provider": short, "provider_action": q.action, "parameter": q.parameter, "credentials": {}, "credential_type": "unauthorized"}
    try:
        chunks = daemon.stream_all(
            tenant_id,
            "dispatch/dynamic_select/fetch_parameter_options",
            {"user_id": str(ctx.account.id), "data": data},
            plugin_id=q.plugin_id,
            plugin_unique_identifier=found.get("plugin_unique_identifier"),
        )
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", exc.message) from exc
    options = (chunks[-1] if chunks else {}).get("options") or []
    return ok(
        {"options": [{"value": o.get("value"), "label": entities.i18n4(o.get("label")), "icon": o.get("icon") or ""} for o in options]}
    )


class OptionsWithCredentials(BaseModel):
    plugin_id: str
    provider: str
    action: str
    parameter: str
    credential_id: str
    credentials: dict
    provider_type: str = "tool"


@console
def dynamic_options_with_credentials(request, ctx):
    payload = body(request, OptionsWithCredentials)
    raise ApiError(400, "invalid_param", f"Subscription {payload.credential_id} not found")


# ============================================================================ upload for plugins


class PluginUploadQuery(BaseModel):
    timestamp: str
    nonce: str
    sign: str
    tenant_id: str
    user_id: str


def upload_for_plugin(request):
    """POST /files/upload/for-plugin: the file a plugin was given a signed URL for (upload/file/request)."""
    try:
        q = PluginUploadQuery.model_validate({k: request.GET.get(k) for k in request.GET.keys()})
    except ValidationError as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc
    pending = kv.get_json(f"plugin_upload:{q.nonce}") or {}
    subject = f"{pending.get('filename')}|{pending.get('mimetype')}|{q.tenant_id}|{q.user_id}"
    if not pending or not filesign.verify(subject, "upload-for-plugin", q.timestamp, q.nonce, unquote(q.sign)):
        raise ApiError(403, "invalid_plugin_file_upload", "The plugin file upload request is invalid or expired.")
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    content = upload.read()
    if len(content) > settings.PLUGIN_MAX_FILE_SIZE:
        raise ApiError(413, "file_too_large", "File size exceeded.")
    from apps.files.models import ToolFile

    mimetype = pending.get("mimetype") or upload.content_type or "application/octet-stream"
    extension = mimetypes.guess_extension(mimetype) or ""
    if upload.name and "." in upload.name:
        extension = "." + upload.name.rsplit(".", 1)[1]
    file_key = f"tools/{q.tenant_id}/{uuid.uuid4().hex}{extension}"
    storage.save(file_key, content)
    tool_file = ToolFile.objects.create(
        user_id=q.user_id,
        tenant_id=q.tenant_id,
        file_key=file_key,
        mimetype=mimetype,
        name=upload.name or pending.get("filename") or "file",
        size=len(content),
    )
    timestamp, nonce, sign = filesign.sign("tool-file", str(tool_file.id))
    base = (settings.FILES_URL or "").rstrip("/")
    reference = "dify-file-ref:" + base64.b64encode(json.dumps({"record_id": str(tool_file.id)}, separators=(",", ":")).encode()).decode()
    return ok(
        {
            "id": str(tool_file.id),
            "user_id": q.user_id,
            "tenant_id": q.tenant_id,
            "conversation_id": None,
            "file_key": file_key,
            "mime_type": mimetype,
            "original_url": None,
            "name": tool_file.name,
            "size": tool_file.size,
            "extension": extension,
            "preview_url": f"{base}/files/tools/{tool_file.id}{extension}?timestamp={timestamp}&nonce={nonce}&sign={sign}",
            "source_url": None,
            "created_at": None,
            "created_by": None,
            "reference": reference,
        },
        status=201,
    )
