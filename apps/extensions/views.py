"""API-based and code-based extensions on the console [Hợp đồng: Dify 1.20.0 answers, flow zp].

Saving an extension pings its endpoint with the given key first; the key is stored encrypted and read back masked. An
edit that sends the masked key back as it was read keeps the stored key, and the ping goes out with that key (the
console's edit dialog shows the key masked and sends it unchanged).
"""

from pydantic import BaseModel

from core import encryption
from core.errors import ApiError
from core.http import console, no_content, ok
from core.payload import body, query
from core.timefmt import epoch

from . import client
from .models import APIBasedExtension

MODULES = ("moderation", "external_data_tool")


class APIBasedExtensionPayload(BaseModel):
    name: str
    api_endpoint: str
    api_key: str


class CodeBasedExtensionQuery(BaseModel):
    module: str


def mask(key: str) -> str:
    return key[:3] + "*" * 6 + key[-3:]


def item(row: APIBasedExtension) -> dict:
    return {"id": str(row.id), "name": row.name, "api_endpoint": row.api_endpoint,
            "api_key": mask(encryption.decrypt(row.tenant_id, row.api_key)), "created_at": epoch(row.created_at)}


def _invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_param", message)


def _get(ctx, extension_id) -> APIBasedExtension:
    row = APIBasedExtension.objects.filter(id=extension_id, tenant_id=ctx.tenant.id).first()
    if row is None:
        raise _invalid("API based extension is not found")
    return row


def _check(ctx, payload: APIBasedExtensionPayload, own_id=None):
    if len(payload.api_key) < 5:
        raise _invalid("api_key must be at least 5 characters")
    same = APIBasedExtension.objects.filter(tenant_id=ctx.tenant.id, name=payload.name)
    if own_id is not None:
        same = same.exclude(id=own_id)
    if same.exists():
        raise _invalid("name must be unique, it is already existed")
    try:
        client.ping(payload.api_endpoint, payload.api_key)
    except client.ExtensionError as exc:
        raise _invalid(f"connection error: {exc}") from exc


@console
def extensions(request, ctx):
    if request.method == "GET":
        rows = APIBasedExtension.objects.filter(tenant_id=ctx.tenant.id).order_by("-created_at")
        return ok([item(r) for r in rows])
    payload = body(request, APIBasedExtensionPayload)
    _check(ctx, payload)
    row = APIBasedExtension.objects.create(tenant_id=ctx.tenant.id, name=payload.name, api_endpoint=payload.api_endpoint,
                                           api_key=encryption.encrypt(ctx.tenant.id, payload.api_key))
    return ok(item(row), status=201)


@console
def extension(request, ctx, id):
    if request.method == "GET":
        return ok(item(_get(ctx, id)))
    if request.method == "DELETE":
        _get(ctx, id).delete()
        return no_content()
    payload = body(request, APIBasedExtensionPayload)
    row = _get(ctx, id)
    stored = encryption.decrypt(row.tenant_id, row.api_key)
    if payload.api_key == mask(stored):
        payload = payload.model_copy(update={"api_key": stored})
    _check(ctx, payload, own_id=row.id)
    row.name, row.api_endpoint, row.api_key = payload.name, payload.api_endpoint, encryption.encrypt(ctx.tenant.id, payload.api_key)
    row.save(update_fields=["name", "api_endpoint", "api_key"])
    return ok(item(row))


@console
def code_based_extensions(request, ctx):
    q = query(request, CodeBasedExtensionQuery)
    if q.module not in MODULES:
        raise _invalid(f"Extension Module {q.module} not found")
    return ok({"module": q.module, "data": []})
