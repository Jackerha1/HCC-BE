"""An app as an MCP server: console routes (create, read, update, new code) and the JSON-RPC endpoint
/mcp/server/<server_code>/mcp [Hợp đồng: paths, JSON-RPC messages, answers].

Measured on Dify 1.20.0 (flow yb-mcp):
- one server per app (a second create answers 409); it is created active, named after the app
- refresh gives a new 16-character code; the old code stops working
- initialize answers serverInfo {"name": "Dify", "version": "1.20.0"}, the tools capability, the
  description as instructions and the client's protocol version
- tools/list offers one tool named after the app; its input schema comes from the start node, with
  the descriptions set on the server; tools/call checks the required inputs (whatever tool name it
  gets), runs the published workflow and answers its outputs as JSON text
- notifications answer 202 without a body; a request without id that is not a notification fails
  (500); resources/list and prompts/list answer "Method not found: List...Request"; other methods
  answer 400 "Method not found"
- an unknown or inactive server answers 404 with the JSON-RPC error "Server Not Found"
- a chatflow app's tools/list fails (500)
"""

import json
import secrets
import string

from django.http import HttpResponse, JsonResponse
from pydantic import BaseModel

from apps.applications.models import App
from core.errors import ApiError, internal_error
from core.http import console, ok
from core.payload import json_body, validate
from core.timefmt import epoch, utcnow

from .models import AppMcpServer

CODE_CHARS = string.ascii_letters + string.digits
SERVER_INFO = {"name": "Dify", "version": "1.20.0"}
VAR_TYPES = {"number": "number", "checkbox": "boolean", "json_object": "object", "file": "string", "file-list": "array"}


def _code() -> str:
    while True:
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(16))
        if not AppMcpServer.objects.filter(server_code=code).exists():
            return code


def _entity(row: AppMcpServer) -> dict:
    return {"created_at": epoch(row.created_at), "description": row.description, "id": str(row.id), "name": row.name,
            "parameters": json.loads(row.parameters or "{}"), "server_code": row.server_code, "status": row.status,
            "updated_at": epoch(row.updated_at)}


def _app(ctx, app_id) -> App:
    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id).first()
    if app is None:
        raise ApiError(404, "app_not_found", "App not found.")
    return app


@console
def server(request, ctx, app_id):
    app = _app(ctx, app_id)
    row = AppMcpServer.objects.filter(tenant_id=ctx.tenant.id, app_id=app.id).first()
    payload = json_body(request) or {}
    if request.method == "GET":
        return ok(_entity(row) if row else {})
    if request.method == "POST":
        if row is not None:
            raise ApiError(409, "conflict", "MCP server already exists for this app")
        row = AppMcpServer.objects.create(tenant_id=ctx.tenant.id, app_id=app.id, name=app.name,
                                          description=payload.get("description") or "",
                                          server_code=_code(), status="active",
                                          parameters=json.dumps(payload.get("parameters") or {}, ensure_ascii=False))
        return ok(_entity(row), status=201)
    found = AppMcpServer.objects.filter(tenant_id=ctx.tenant.id, id=payload.get("id")).first() if _is_uuid(payload.get("id")) else None
    if found is None:
        from core.errors import not_found

        raise not_found()
    found.description = payload.get("description") or ""
    found.parameters = json.dumps(payload.get("parameters") or {}, ensure_ascii=False)
    if payload.get("status"):
        found.status = payload["status"]
    found.updated_at = utcnow()
    found.save()
    return ok(_entity(found))


@console
def server_refresh(request, ctx, app_id):
    app = _app(ctx, app_id)
    row = AppMcpServer.objects.filter(tenant_id=ctx.tenant.id, app_id=app.id).first()
    if row is None:
        from core.errors import not_found

        raise not_found()
    row.server_code = _code()
    row.updated_at = utcnow()
    row.save()
    return ok(_entity(row))


def _is_uuid(value) -> bool:
    import re

    return bool(re.fullmatch(r"[0-9a-fA-F-]{36}", str(value or "")))


# ============================================================================ JSON-RPC endpoint


class MCPRequestPayload(BaseModel):
    jsonrpc: str
    method: str
    params: dict | None = None
    id: int | str | None = None


def _rpc(msg_id, result=None, error=None, status: int = 200) -> JsonResponse:
    body = {"id": msg_id, "jsonrpc": "2.0"}
    if error is not None:
        body["error"] = error
    else:
        body["result"] = result
    return JsonResponse(body, status=status, json_dumps_params={"ensure_ascii": False}, content_type="application/json; charset=utf-8")


def _start_variables(app) -> list:
    from apps.workflows import drafts

    published = drafts.get_published(app)
    graph = json.loads(published.graph or "{}") if published else {}
    start = next((n for n in graph.get("nodes") or [] if (n.get("data") or {}).get("type") == "start"), None)
    return ((start or {}).get("data") or {}).get("variables") or []


def _tool(app, row: AppMcpServer) -> dict:
    if app.mode == "advanced-chat":
        raise internal_error()
    described = json.loads(row.parameters or "{}")
    properties, required = {}, []
    for var in _start_variables(app):
        name = var.get("variable")
        properties[name] = {"description": described.get(name, ""), "type": VAR_TYPES.get(var.get("type"), "string")}
        if var.get("required"):
            required.append(name)
    return {"description": row.description, "inputSchema": {"properties": properties, "required": required, "type": "object"},
            "name": app.name}


def _call(app, row: AppMcpServer, msg_id, arguments: dict) -> JsonResponse:
    from apps.service_api.auth import end_user
    from apps.workflows import drafts, runner

    for var in _start_variables(app):
        if var.get("required") and arguments.get(var.get("variable")) in (None, ""):
            return _rpc(msg_id, error={"code": -32602, "message": f"{var.get('variable')} is required in input form"})
    published = drafts.get_published(app)
    user = end_user(app, "mcp")
    spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=published, inputs=dict(arguments), end_user=user,
                          user_ref=user.session_id, invoke_from="service-api", triggered_from="app-run", app_log_from="service-api")
    final = runner.run_blocking(runner.RunStream(spec))
    outputs = (final.get("data") or {}).get("outputs") or {}
    return _rpc(msg_id, {"content": [{"text": json.dumps(outputs, ensure_ascii=False), "type": "text"}], "isError": False})


def endpoint(request, server_code):
    if request.method != "POST":
        raise ApiError(405, "method_not_allowed", "The method is not allowed for the requested URL.")
    try:
        raw = json.loads(request.body or b"null")
    except ValueError as exc:
        raise ApiError(400, "bad_request", "The browser (or proxy) sent a request that this server could not understand.") from exc
    msg_id = raw.get("id") if isinstance(raw, dict) else None
    row = AppMcpServer.objects.filter(server_code=server_code).first()
    if row is None or row.status != "active":
        return _rpc(msg_id, error={"code": -32600, "message": "Server Not Found"}, status=404)
    payload = validate(MCPRequestPayload, raw, style="pydantic")
    app = App.objects.filter(id=row.app_id).first()
    if app is None:
        return _rpc(msg_id, error={"code": -32600, "message": "Server Not Found"}, status=404)
    method = payload.method
    if payload.id is None:
        if method.startswith("notifications/"):
            return HttpResponse(status=202, content_type="application/json")
        raise internal_error()
    if method == "initialize":
        version = (payload.params or {}).get("protocolVersion") or "2025-03-26"
        return _rpc(payload.id, {"capabilities": {"tools": {"listChanged": False}}, "instructions": row.description,
                                 "protocolVersion": version, "serverInfo": SERVER_INFO})
    if method == "ping":
        return _rpc(payload.id, {})
    if method == "tools/list":
        return _rpc(payload.id, {"tools": [_tool(app, row)]})
    if method == "tools/call":
        return _call(app, row, payload.id, (payload.params or {}).get("arguments") or {})
    if method in ("resources/list", "prompts/list"):
        name = "ListResourcesRequest" if method == "resources/list" else "ListPromptsRequest"
        return _rpc(payload.id, error={"code": -32601, "message": f"Method not found: {name}"})
    return _rpc(payload.id, error={"code": -32601, "message": "Method not found"}, status=400)
