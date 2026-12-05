"""The CLI API `/openapi/v1` [Hợp đồng: routes, fields, errors and the catalog handshake as Dify 1.20.0 answers them,
flow zu].

- `_health`, `_version`, `_catalog` (the operations this backend offers; its sha256 goes back in X-Dify-Catalog) need
  no token.
- The OAuth device flow (client `difyctl`): code, token polling, lookup; approve and deny with the console session.
- Every other route takes `Authorization: Bearer dfoa_...` (else 401 "bearer required" / "invalid bearer") and the
  hash of the catalog the request was built from (else 412 catalog_stale).
"""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from pydantic import BaseModel, Field, ValidationError

from apps.accounts.models import Account
from apps.workspaces.models import Tenant, TenantAccountJoin
from core.errors import NOT_FOUND_MESSAGE, ApiError, route_not_found
from core.http import client_ip, console
from core.payload import json_body, query_dict
from core.timefmt import utcnow

from . import device
from .models import OAuthAccessToken

CATALOG = Path(__file__).with_name("data") / "catalog.json"


def _json(data, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, safe=False, json_dumps_params={"ensure_ascii": False})


@lru_cache(maxsize=1)
def catalog_bytes() -> bytes:
    return json.dumps(json.loads(CATALOG.read_text()), ensure_ascii=False, sort_keys=True).encode()


def catalog_hash() -> str:
    return hashlib.sha256(catalog_bytes()).hexdigest()


# ------------------------------------------------------------------------------------- public


def health(request):
    return _json({"ok": True})


def version(request):
    return _json({"edition": "COMMUNITY", "version": settings.APP_VERSION})


def catalog(request):
    resp = HttpResponse(catalog_bytes(), content_type="application/json")
    resp["X-Dify-Catalog"] = catalog_hash()
    return resp


# ------------------------------------------------------------------------------------- device flow


class DeviceCodeRequest(BaseModel):
    client_id: str
    device_label: str


class DeviceTokenRequest(BaseModel):
    client_id: str
    device_code: str


class DeviceLookupQuery(BaseModel):
    user_code: str


class DeviceMutateRequest(BaseModel):
    user_code: str


def _parse(model, data):
    try:
        return model.model_validate(data if isinstance(data, dict) else {})
    except ValidationError as exc:
        raise ApiError(400, "bad_request", str(exc)) from exc


def _error(code: str, status: int = 400) -> JsonResponse:
    return _json({"error": code}, status=status)


def device_code(request):
    payload = _parse(DeviceCodeRequest, json_body(request))
    if payload.client_id not in device.CLIENTS:
        return _error("unsupported_client")
    codes = device.new_codes(payload.client_id, payload.device_label)
    # the console's address, or this request's own when CONSOLE_WEB_URL is not set (flow zu: http://localhost/device)
    base = settings.CONSOLE_WEB_URL or request.build_absolute_uri("/")
    return _json({**codes, "verification_uri": f"{base.rstrip('/')}/device"})


def _workspaces(account) -> list[dict]:
    joins = {j.tenant_id: j for j in TenantAccountJoin.objects.filter(account_id=account.id)}
    tenants = Tenant.objects.filter(id__in=joins.keys(), status="normal").order_by("created_at")
    return [{"id": str(t.id), "name": t.name, "role": joins[t.id].role} for t in tenants]


def _default_workspace(account) -> str | None:
    join = (
        TenantAccountJoin.objects.filter(account_id=account.id, current=True).first()
        or TenantAccountJoin.objects.filter(account_id=account.id).order_by("created_at").first()
    )
    return str(join.tenant_id) if join else None


def _brief(account) -> dict:
    return {"id": str(account.id), "email": account.email, "name": account.name}


def device_token(request):
    payload = _parse(DeviceTokenRequest, json_body(request))
    state = device.by_device(payload.device_code)
    if state is None:
        return _error("expired_token")
    now = __import__("time").time()
    if now - float(state.get("last_poll") or 0) < device.INTERVAL:
        state["last_poll"] = now
        device.save(payload.device_code, state)
        return _error("slow_down")
    state["last_poll"] = now
    if payload.client_id != state["client_id"]:
        device.save(payload.device_code, state)
        return _error("invalid_client")
    if state["status"] == "denied":
        device.forget(payload.device_code, state)
        return _error("access_denied")
    if state["status"] != "approved":
        device.save(payload.device_code, state)
        return _error("authorization_pending")
    device.forget(payload.device_code, state)
    account = Account.objects.get(id=state["account_id"])
    token, row = device.issue_token(account, state["client_id"], state["device_label"])
    return _json(
        {
            "token": token,
            "token_id": str(row.id),
            "subject_type": "account",
            "account": _brief(account),
            "default_workspace_id": _default_workspace(account),
            "workspaces": _workspaces(account),
            "expires_at": row.expires_at.isoformat(),
        }
    )


LOOKUP_LIMIT, LOOKUP_WINDOW = 60, 300  # code lookups one IP may make in a sliding window of seconds


def _too_many() -> ApiError:
    return ApiError(429, "too_many_requests", "This user has exceeded an allotted request count. Try again later.")


def device_lookup(request):
    """Public: whether a user code is still waiting for approval. Each IP gets LOOKUP_LIMIT lookups per LOOKUP_WINDOW."""
    if _rate_limited(f"ip:{client_ip(request)}", LOOKUP_LIMIT, LOOKUP_WINDOW):
        raise _too_many()
    q = _parse(DeviceLookupQuery, query_dict(request))
    code, state = device.by_user(q.user_code)
    if state is None or state["status"] != "pending":
        return _json({"valid": False, "client_id": None, "expires_in_remaining": 0})
    return _json({"valid": True, "client_id": state["client_id"], "expires_in_remaining": device.remaining(code)})


def device_console(view):
    """The console session approving a device: a request without one answers 401 "Unauthorized." (zu); with one, the
    console's own checks apply (CSRF token)."""
    from core import auth

    wrapped = console(view)

    def handler(request, **kwargs):
        if not request.COOKIES.get(auth.ACCESS_COOKIE) and not request.headers.get("Authorization"):
            raise ApiError(401, "unauthorized", "Unauthorized.")
        return wrapped(request, **kwargs)

    handler.__name__ = view.__name__
    return handler


def _resolve(request, ctx, status: str):
    payload = _parse(DeviceMutateRequest, json_body(request))
    code, state = device.by_user(payload.user_code)
    if state is None or code is None:
        return _error("expired_or_unknown", 404)
    if state["status"] != "pending":
        return _error("already_resolved", 409)
    state["status"], state["account_id"] = status, str(ctx.account.id)
    device.save(code, state)
    return _json({"status": status})


@device_console
def device_approve(request, ctx):
    """Approvals are counted per browser session, DEVICE_FLOW_APPROVE_RATE_LIMIT_PER_HOUR an hour. The console keeps no
    server-side session, so every approval falls on the one anonymous session's count, as in Dify."""
    if _rate_limited("session:anon", settings.DEVICE_FLOW_APPROVE_RATE_LIMIT_PER_HOUR, 3600):
        raise _too_many()
    return _resolve(request, ctx, "approved")


@device_console
def device_deny(request, ctx):
    return _resolve(request, ctx, "denied")


def device_not_offered(request, **kwargs):
    """SSO device sign-in and external approval: not routes of the Community edition (Flask's 404 page)."""
    raise route_not_found()


# ------------------------------------------------------------------------------------- bearer routes


RATE_LIMIT, RATE_WINDOW = 60, 60  # calls a token may make in a sliding window of seconds [Hợp đồng: the 61st is 429, flow zu]


def _rate_limited(subject: str, limit: int = RATE_LIMIT, window: int = RATE_WINDOW) -> bool:
    """Count one call of `subject` in a sliding window (Redis `rl:<subject>`); True when the window is already full."""
    import time
    import uuid

    from core import kv

    client, key, now = kv.client(), kv.key(f"rl:{subject}"), time.time()
    client.zremrangebyscore(key, 0, now - window)
    if client.zcard(key) >= limit:
        return True
    client.zadd(key, {f"{now}:{uuid.uuid4().hex}": now})
    client.expire(key, window * 2)
    return False


class BearerContext:
    def __init__(self, token: OAuthAccessToken, account: Account):
        self.token, self.account = token, account


def bearer(view):
    def wrapped(request, **kwargs):
        header = request.headers.get("Authorization") or ""
        if not header.startswith("Bearer "):
            raise ApiError(401, "unauthorized", "bearer required")
        raw = header[len("Bearer ") :].strip()
        row = (
            OAuthAccessToken.objects.filter(token_hash=device.hash_token(raw), revoked_at__isnull=True, expires_at__gt=utcnow()).first()
            if raw.startswith(device.TOKEN_PREFIX)
            else None
        )
        account = Account.objects.filter(id=row.account_id).first() if row else None
        if account is None:
            raise ApiError(401, "unauthorized", "invalid bearer")
        if _rate_limited(f"token_id:token:{row.token_hash}"):
            raise ApiError(429, "too_many_requests", "This user has exceeded an allotted request count. Try again later.")
        if request.headers.get("X-Dify-Catalog") != catalog_hash():
            return _json(
                {
                    "code": "catalog_stale",
                    "message": "The request was built from a catalog that is not this server's current catalog.",
                    "hint": "GET /openapi/v1/_catalog, rebuild the request from it, and send its sha256 in X-Dify-Catalog.",
                    "status": 412,
                },
                status=412,
            )
        return view(request, BearerContext(row, account), **kwargs)

    wrapped.__name__ = view.__name__
    return wrapped


def invalid(exc: ValidationError) -> JsonResponse:
    details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return _json({"code": "invalid_param", "message": "Request validation failed", "details": details, "status": 422}, status=422)


class PageQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=100, ge=1, le=200)


def page_of(items: list, q, op: str, total: int | None = None) -> dict:
    total = len(items) if total is None else total
    data = items[(q.page - 1) * q.limit : q.page * q.limit]
    more = q.page * q.limit < total
    hints = [{"op": op, "summary": "Next page", "input": {"page": q.page + 1, "limit": q.limit}, "form": None}] if more else []
    return {"data": data, "page": q.page, "limit": q.limit, "total": total, "has_more": more, "hints": hints}


def _iso_z(value) -> str | None:
    return value.astimezone(__import__("datetime").UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if value else None


@bearer
def account(request, ctx: BearerContext):
    return _json(
        {
            "subject_type": "account",
            "subject_email": ctx.token.subject_email,
            "subject_issuer": ctx.token.subject_issuer,
            "account": _brief(ctx.account),
            "default_workspace_id": _default_workspace(ctx.account),
            "workspaces": _workspaces(ctx.account),
        }
    )


@bearer
def sessions(request, ctx: BearerContext):
    try:
        q = PageQuery.model_validate(query_dict(request))
    except ValidationError as exc:
        return invalid(exc)
    rows = OAuthAccessToken.objects.filter(account_id=ctx.account.id, revoked_at__isnull=True, expires_at__gt=utcnow()).order_by(
        "-created_at"
    )
    items = [
        {
            "id": str(r.id),
            "client_id": r.client_id,
            "device_label": r.device_label,
            "prefix": r.prefix,
            "created_at": _iso_z(r.created_at),
            "expires_at": _iso_z(r.expires_at),
            "last_used_at": _iso_z(r.last_used_at),
        }
        for r in rows
    ]
    return _json(page_of(items, q, "get.account.session"))


@bearer
def session_revoke(request, ctx: BearerContext, session_id: str):
    row: OAuthAccessToken | None
    if session_id == "self":
        row = ctx.token
    else:
        try:
            row = OAuthAccessToken.objects.filter(id=session_id, account_id=ctx.account.id, revoked_at__isnull=True).first()
        except ValidationError:
            row = None
        except Exception:  # noqa: BLE001 - not a UUID
            row = None
    if row is None:
        raise ApiError(404, "not_found", "session not found")
    row.revoked_at = utcnow()
    row.save(update_fields=["revoked_at"])
    return _json({"status": "revoked"})


class WorkspaceQuery(PageQuery):
    limit: int = Field(default=20, ge=1, le=200)


def _workspace(ctx: BearerContext, workspace_id) -> dict:
    join = TenantAccountJoin.objects.filter(account_id=ctx.account.id, tenant_id=_uuid(workspace_id)).first()
    tenant = Tenant.objects.filter(id=join.tenant_id).first() if join else None
    if tenant is None or join is None:
        raise ApiError(404, "not_found", "workspace not found")
    return {
        "id": str(tenant.id),
        "name": tenant.name,
        "role": join.role,
        "status": tenant.status,
        "created_at": tenant.created_at.replace(microsecond=0).isoformat(),
    }


def _uuid(value):
    from core.ids import lookup_id

    return lookup_id(value)


@bearer
def workspaces(request, ctx: BearerContext):
    try:
        q = WorkspaceQuery.model_validate(query_dict(request))
    except ValidationError as exc:
        return invalid(exc)
    joins = {j.tenant_id: j for j in TenantAccountJoin.objects.filter(account_id=ctx.account.id)}
    tenants = Tenant.objects.filter(id__in=joins.keys()).order_by("created_at")
    items = [{"id": str(t.id), "name": t.name, "role": joins[t.id].role, "status": t.status} for t in tenants]
    return _json(page_of(items, q, "get.workspace"))


@bearer
def workspace(request, ctx: BearerContext, workspace_id):
    return _json(_workspace(ctx, workspace_id))


@bearer
def workspace_switch(request, ctx: BearerContext, workspace_id):
    found = _workspace(ctx, workspace_id)
    TenantAccountJoin.objects.filter(account_id=ctx.account.id).update(current=False)
    TenantAccountJoin.objects.filter(account_id=ctx.account.id, tenant_id=found["id"]).update(current=True)
    return _json(found)


# ------------------------------------------------------------------------------------- node types

# The node types this backend runs, with their versions [Hợp đồng: Dify 1.20.0 lists these, flow zu].
NODE_TYPES = [("agent", "2"), ("answer", "1"), ("assigner", "2"), ("code", "1"), ("datasource", "1"), ("document-extractor", "1"),
              ("end", "1"), ("http-request", "1"), ("human-input", "2"), ("if-else", "1"), ("iteration", "1"), ("iteration-start", "1"),
              ("knowledge-index", "1"), ("knowledge-retrieval", "1"), ("knowledge-retrieval-v2", "1"), ("list-operator", "1"),
              ("llm", "1"), ("loop", "1"), ("loop-end", "1"), ("loop-start", "1"), ("parameter-extractor", "1"),
              ("question-classifier", "1"), ("start", "1"), ("template-transform", "1"), ("tool", "1"), ("trigger-plugin", "1"),
              ("trigger-schedule", "1"), ("trigger-webhook", "1"), ("variable-aggregator", "1")]


@bearer
def node_types(request, ctx: BearerContext):
    return _json({"data": [{"type": t, "version": v} for t, v in NODE_TYPES]})


def _node_class(node_type: str, version: str):
    from graphon.nodes.base.node import Node

    import apps.workflows.runtime.factory  # noqa: F401 - registers this backend's node classes

    classes = Node.get_node_type_classes_mapping().get(node_type.removesuffix("-v2")) or {}
    return classes.get(version) or classes.get("1") or next(iter(classes.values()), None)



@bearer
def permitted_external_apps(request, ctx: BearerContext, app_id: str | None = None):
    """Apps of other workspaces a token may run, an Enterprise feature: the Community edition answers 404 (zu)."""
    raise ApiError(404, "not_found", NOT_FOUND_MESSAGE)


@bearer
def node_type(request, ctx: BearerContext, node_type: str):
    from apps.workflows.views import _block_configs

    version = dict(NODE_TYPES).get(node_type)
    cls = _node_class(node_type, version) if version else None
    if cls is None:
        return _json({"code": "node_type_not_found", "message": "No node type with this name exists on this server.",
                      "hint": "List the node types with get.node_type.", "status": 404}, status=404)
    block = next((b for b in _block_configs() if b.get("type") == node_type and "variant" not in b), None) or {}
    data_type = getattr(cls, "_node_data_type", None)
    schema = data_type.model_json_schema() if data_type is not None else {}
    # the block's default config as the console gets it (its type included; {} for a node without one, as start)
    return _json({"type": node_type, "version": version, "default_config": {k: v for k, v in block.items() if k != "variant"},
                  "schema": schema})
