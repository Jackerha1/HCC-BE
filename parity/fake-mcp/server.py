"""Fake MCP server for the tool flows: the external MCP server a workspace adds as an `mcp` tool
provider, with a fake OAuth authorization server, so no flow reaches the internet and every answer is
the same on every run. Harness code, not Dify's; it follows the public MCP specification
(JSON-RPC 2.0 over streamable HTTP or HTTP+SSE) and OAuth 2.1 with PKCE, dynamic client
registration (RFC 7591) and protected resource metadata (RFC 9728).

The backend reaches it through its SSRF proxy and the recorder side port 5019 (`tool->mcp`), so a
replay compares what the backend sent and what it got back. --public-url is the address the backend
uses (default http://host.docker.internal:5019); metadata documents carry it.

  POST/GET/DELETE /mcp          streamable HTTP, no authentication
  GET  /sse  + POST /messages   HTTP+SSE transport (2024-11-05), no authentication
  POST /key/mcp                 streamable HTTP, needs header X-Parity-Key: parity-mcp-key
  POST /oauth/mcp               streamable HTTP, needs a bearer token from /token (else 401 with
                                WWW-Authenticate: Bearer resource_metadata=...)
  GET  /.well-known/oauth-protected-resource[/oauth/mcp]   RFC 9728 metadata
  GET  /.well-known/oauth-authorization-server              RFC 8414 metadata
  POST /register                dynamic client registration
  GET  /authorize               approves at once: 302 to redirect_uri?code=&state=
  GET  /app/authorize           consent page of a third-party OAuth app (the auth probe plugin's tool
                                credentials): any client, approves at once with a fixed code
  POST /token                   authorization_code (PKCE S256 checked) and refresh_token grants
  GET  /__fake__/log            what the server received (harness inspection), POST /__fake__/reset

Tools: echo {text}, add {a, b}, cities {} (structured JSON), fail {} (a tool error).

Run:   uv run python fake-mcp/server.py --port 8094     (or `bin/parity up fake-mcp`)
"""

import argparse
import asyncio
import base64
import hashlib
import json
import urllib.parse
import uuid

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

SERVER_INFO = {"name": "parity-fake-mcp", "version": "1.0.0"}
API_KEY = "parity-mcp-key"
TOOLS = [
    {"name": "echo", "description": "Trả lại đoạn văn bản đã nhận.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "description": "Văn bản"}}, "required": ["text"]}},
    {"name": "add", "description": "Cộng hai số.",
     "inputSchema": {"type": "object", "properties": {"a": {"type": "number", "description": "Số thứ nhất"},
                                                      "b": {"type": "number", "description": "Số thứ hai"}}, "required": ["a", "b"]}},
    {"name": "cities", "description": "Danh sách thành phố mẫu.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "fail", "description": "Luôn báo lỗi.", "inputSchema": {"type": "object", "properties": {}}},
]
CITIES = [{"id": 1, "name": "Hà Nội"}, {"id": 2, "name": "Huế"}, {"id": 3, "name": "Cần Thơ"}]

STATE: dict = {"clients": {}, "codes": {}, "tokens": {}, "refresh": {}, "sessions": {}, "log": []}
PUBLIC = {"url": "http://host.docker.internal:5019"}


# ----------------------------------------------------------------------------- JSON-RPC


def _result(msg_id, result) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _number(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def call_tool(name: str, args: dict) -> dict:
    if name == "echo":
        return {"content": [{"type": "text", "text": f"echo: {args.get('text', '')}"}], "isError": False}
    if name == "add":
        try:
            total = _number(float(args["a"]) + float(args["b"]))
        except (KeyError, TypeError, ValueError):
            return {"content": [{"type": "text", "text": "a và b phải là số"}], "isError": True}
        return {"content": [{"type": "text", "text": str(total)}], "isError": False}
    if name == "cities":
        return {"content": [{"type": "text", "text": json.dumps(CITIES, ensure_ascii=False)}], "structuredContent": {"cities": CITIES},
                "isError": False}
    if name == "fail":
        return {"content": [{"type": "text", "text": "Công cụ giả báo lỗi."}], "isError": True}
    return None  # unknown tool


def handle(message: dict) -> dict | None:
    """One JSON-RPC message -> its response (None for a notification)."""
    method, msg_id = message.get("method"), message.get("id")
    if msg_id is None:
        return None
    params = message.get("params") or {}
    if method == "initialize":
        version = params.get("protocolVersion") or "2025-03-26"
        return _result(msg_id, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        out = call_tool(params.get("name"), params.get("arguments") or {})
        return _error(msg_id, -32602, f"Unknown tool: {params.get('name')}") if out is None else _result(msg_id, out)
    return _error(msg_id, -32601, f"Method not found: {method}")


def _log(request: Request, body):
    STATE["log"].append({"method": request.method, "path": request.url.path, "body": body})


# ----------------------------------------------------------------------------- streamable HTTP


def _unauthorized(resource_path: str | None) -> Response:
    headers = {}
    if resource_path is not None:
        headers["WWW-Authenticate"] = f'Bearer resource_metadata="{PUBLIC["url"]}/.well-known/oauth-protected-resource{resource_path}"'
    return JSONResponse({"error": "invalid_token", "error_description": "Missing or invalid credentials"}, status_code=401, headers=headers)


def _authorized(request: Request, mode: str) -> bool:
    if mode == "key":
        return request.headers.get("x-parity-key") == API_KEY
    if mode == "oauth":
        auth = request.headers.get("authorization", "")
        return auth.startswith("Bearer ") and auth[7:] in STATE["tokens"]
    return True


async def streamable(request: Request, mode: str = "open"):
    if not _authorized(request, mode):
        return _unauthorized("/oauth/mcp" if mode == "oauth" else None)
    if request.method == "GET":
        return Response(status_code=405, headers={"Allow": "POST, DELETE"})
    if request.method == "DELETE":
        return Response(status_code=200)
    try:
        payload = json.loads(await request.body() or b"null")
    except ValueError:
        return JSONResponse(_error(None, -32700, "Parse error"), status_code=400)
    _log(request, payload)
    messages = payload if isinstance(payload, list) else [payload]
    # Session ids are handed out but not checked: a client may close its session (DELETE) while its
    # last notification is still on the way (Dify, yb self-replay), and the answer must not depend on
    # which request arrives first.
    initializing = any(isinstance(m, dict) and m.get("method") == "initialize" for m in messages)
    replies = [r for r in (handle(m) for m in messages if isinstance(m, dict)) if r is not None]
    headers = {}
    if initializing:
        headers["Mcp-Session-Id"] = str(uuid.uuid4())
    if not replies:
        return Response(status_code=202, headers=headers)
    body = replies if isinstance(payload, list) else replies[0]
    if "text/event-stream" in request.headers.get("accept", "") and "application/json" not in request.headers.get("accept", ""):
        data = "".join(f"event: message\ndata: {json.dumps(r, ensure_ascii=False)}\n\n" for r in replies)
        return Response(data, media_type="text/event-stream", headers=headers)
    return JSONResponse(body, headers=headers)


async def open_mcp(request: Request):
    return await streamable(request, "open")


async def key_mcp(request: Request):
    return await streamable(request, "key")


async def oauth_mcp(request: Request):
    return await streamable(request, "oauth")


# ----------------------------------------------------------------------------- HTTP+SSE


async def sse(request: Request):
    session = str(uuid.uuid4())
    queue: asyncio.Queue = asyncio.Queue()
    STATE["sessions"][session] = queue

    async def events():
        yield f"event: endpoint\ndata: /messages?session_id={session}\n\n"
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    break
                yield f"event: message\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            STATE["sessions"].pop(session, None)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def sse_messages(request: Request):
    queue = STATE["sessions"].get(request.query_params.get("session_id", ""))
    if not isinstance(queue, asyncio.Queue):
        return JSONResponse({"error": "unknown session"}, status_code=404)
    try:
        payload = json.loads(await request.body() or b"null")
    except ValueError:
        return JSONResponse({"error": "parse error"}, status_code=400)
    _log(request, payload)
    for message in payload if isinstance(payload, list) else [payload]:
        if isinstance(message, dict) and (reply := handle(message)) is not None:
            await queue.put(reply)
    return Response("Accepted", status_code=202)


# ----------------------------------------------------------------------------- OAuth


async def protected_resource(request: Request):
    return JSONResponse({"resource": f"{PUBLIC['url']}/oauth/mcp", "authorization_servers": [PUBLIC["url"]],
                         "bearer_methods_supported": ["header"], "scopes_supported": ["mcp"]})


async def authorization_server(request: Request):
    base = PUBLIC["url"]
    return JSONResponse({"issuer": base, "authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token",
                         "registration_endpoint": f"{base}/register", "response_types_supported": ["code"],
                         "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
                         "token_endpoint_auth_methods_supported": ["none", "client_secret_post"], "scopes_supported": ["mcp"]})


async def register(request: Request):
    body = json.loads(await request.body() or b"{}")
    _log(request, body)
    # Numbered from the last reset, so a flow that resets first gets the same client ids every run (the
    # backend shows them masked by their first and last characters).
    client_id = f"parity-client-{len(STATE['clients']) + 1}"
    info = {**body, "client_id": client_id, "token_endpoint_auth_method": body.get("token_endpoint_auth_method") or "none"}
    STATE["clients"][client_id] = info
    return JSONResponse(info, status_code=201)


async def authorize(request: Request):
    q = request.query_params
    client = STATE["clients"].get(q.get("client_id", ""))
    redirect = q.get("redirect_uri", "")
    if client is None or (client.get("redirect_uris") and redirect not in client["redirect_uris"]):
        return JSONResponse({"error": "invalid_client"}, status_code=400)
    # The code is the client's own state value: the callback a driver replays then carries values the
    # replay already learned from the backend's authorization URL (state), nothing new to learn.
    code = q.get("state") or str(uuid.uuid4())
    STATE["codes"][code] = {"client_id": q.get("client_id"), "challenge": q.get("code_challenge"), "redirect_uri": redirect}
    sep = "&" if "?" in redirect else "?"
    return RedirectResponse(f"{redirect}{sep}code={code}&state={q.get('state', '')}", status_code=302)


async def app_authorize(request: Request):
    """The consent page of a plugin's OAuth app: no client registration, the plugin itself turns the code
    into its credentials (probe-auth-plugin). The code is fixed so every run sends the same callback."""
    q = request.query_params
    _log(request, dict(q))
    redirect = q.get("redirect_uri", "")
    if not redirect:
        return JSONResponse({"error": "invalid_request"}, status_code=400)
    sep = "&" if "?" in redirect else "?"
    state = f"&state={urllib.parse.quote(q['state'])}" if q.get("state") else ""
    return RedirectResponse(f"{redirect}{sep}code=parity-app-code{state}", status_code=302)


def _tokens() -> dict:
    access, refresh = str(uuid.uuid4()), str(uuid.uuid4())
    STATE["tokens"][access] = True
    STATE["refresh"][refresh] = True
    return {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "refresh_token": refresh, "scope": "mcp"}


async def token(request: Request):
    form = dict(urllib.parse.parse_qsl((await request.body()).decode()))
    _log(request, {k: v for k, v in form.items() if k not in ("code", "code_verifier", "refresh_token")})
    if form.get("grant_type") == "authorization_code":
        grant = STATE["codes"].pop(form.get("code", ""), None)
        if grant is None:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if grant["challenge"] and challenge != grant["challenge"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE check failed"}, status_code=400)
        return JSONResponse(_tokens())
    if form.get("grant_type") == "refresh_token":
        if not STATE["refresh"].pop(form.get("refresh_token", ""), None):
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        return JSONResponse(_tokens())
    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


async def fake_log(request: Request):
    if request.method == "POST":
        for key in ("clients", "codes", "tokens", "refresh", "log"):
            STATE[key].clear()
        return JSONResponse({"result": "success"})
    return JSONResponse(STATE["log"])


app = Starlette(routes=[
    Route("/mcp", open_mcp, methods=["GET", "POST", "DELETE"]),
    Route("/key/mcp", key_mcp, methods=["GET", "POST", "DELETE"]),
    Route("/oauth/mcp", oauth_mcp, methods=["GET", "POST", "DELETE"]),
    Route("/sse", sse, methods=["GET"]),
    Route("/messages", sse_messages, methods=["POST"]),
    Route("/messages/", sse_messages, methods=["POST"]),
    Route("/.well-known/oauth-protected-resource", protected_resource, methods=["GET"]),
    Route("/.well-known/oauth-protected-resource/oauth/mcp", protected_resource, methods=["GET"]),
    Route("/.well-known/oauth-authorization-server", authorization_server, methods=["GET"]),
    Route("/.well-known/oauth-authorization-server/oauth/mcp", authorization_server, methods=["GET"]),
    Route("/register", register, methods=["POST"]),
    Route("/authorize", authorize, methods=["GET"]),
    Route("/app/authorize", app_authorize, methods=["GET"]),
    Route("/token", token, methods=["POST"]),
    Route("/__fake__/log", fake_log, methods=["GET"]),
    Route("/__fake__/reset", fake_log, methods=["POST"]),
])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8094)
    parser.add_argument("--public-url", default="http://host.docker.internal:5019")
    args = parser.parse_args()
    PUBLIC["url"] = args.public_url.rstrip("/")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
