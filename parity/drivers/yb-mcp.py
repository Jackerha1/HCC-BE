"""Flow (yb): MCP in workspace B. As a client: MCP tool providers on the fake MCP server (streamable
HTTP, HTTP+SSE, a header key, OAuth with the fake authorization server), their tool lists, refresh,
update, a workflow whose tool nodes call MCP tools, and deletion. As a server: an app's MCP server
(create, read, update, refresh the code, disable) and the JSON-RPC endpoint /mcp/server/<code>/mcp.
See flows/yb-mcp.md."""

import time
from urllib.parse import parse_qs, urlsplit

import httpx
from paritylib import toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.toolsteps import FAKE_MCP, FAKE_MCP_DIRECT, T, W, publish
from paritylib.wf import Graph, end_outputs, sel, var

M = f"{T}/mcp"


def oauth_consent(args: dict, runner=None) -> dict:
    """Action `oauth-consent`: the browser step of the OAuth flow. Opens the authorization URL the
    backend handed out on the fake authorization server (directly, not recorded) and returns the
    redirect it answers with; the driver then calls the backend's callback with it."""
    url = args["authorization_url"].replace(FAKE_MCP, FAKE_MCP_DIRECT)
    resp = httpx.get(url, follow_redirects=False, timeout=30)
    return {"location": resp.headers.get("location", ""), "status": resp.status_code}


def reset_fake(args=None, runner=None):
    httpx.post(f"{FAKE_MCP_DIRECT}/__fake__/reset", timeout=10)


ACTIONS = {"oauth-consent": oauth_consent, "reset-fake-mcp": reset_fake}


def add(c, ctx, name: str, url: str, ident: str, headers=None, expect=None):
    body = {"server_url": url, "name": f"{name} {ctx.nonce}", "icon": "🔌", "icon_type": "emoji", "icon_background": "#EFF1F5",
            "server_identifier": f"{ident}-{ctx.nonce}", "headers": headers or {}, "configuration": {"timeout": 30, "sse_read_timeout": 300}}
    return c.post(M, json=body, expect=expect)


def providers(c) -> list:
    return c.get(f"{W}/tools/mcp").json()


def client_side(c, ctx) -> dict:
    """Add the four kinds of MCP server; returns {kind: provider id}."""
    ids = {}
    c.step("client:add-http")
    resp = add(c, ctx, "MCP http", f"{FAKE_MCP}/mcp", "http")
    ids["http"] = (resp.json() or {}).get("id") if resp.status_code == 200 else None
    add(c, ctx, "MCP http", f"{FAKE_MCP}/mcp", "http")  # same name and identifier again
    add(c, ctx, "MCP trùng url", f"{FAKE_MCP}/mcp", "http-dup")  # same URL under another name
    add(c, ctx, "MCP sai", "ftp://example.test/mcp", "bad-url")
    add(c, ctx, "MCP tắt", "http://127.0.0.1:1/mcp", "down")

    c.step("client:add-sse")
    resp = add(c, ctx, "MCP sse", f"{FAKE_MCP}/sse", "sse")
    ids["sse"] = (resp.json() or {}).get("id") if resp.status_code == 200 else None

    c.step("client:add-key")
    resp = add(c, ctx, "MCP key", f"{FAKE_MCP}/key/mcp", "key")  # no key: the server answers 401 without OAuth metadata
    resp = add(c, ctx, "MCP key2", f"{FAKE_MCP}/key/mcp?with=header", "key2", headers={"X-Parity-Key": "parity-mcp-key"})
    ids["key"] = (resp.json() or {}).get("id") if resp.status_code == 200 else None

    c.step("client:add-oauth")
    resp = add(c, ctx, "MCP oauth", f"{FAKE_MCP}/oauth/mcp", "oauth")
    ids["oauth"] = (resp.json() or {}).get("id") if resp.status_code == 200 else None
    c.step("client:list")
    found = providers(c)
    for item in found:
        if not ids.get("oauth") and item.get("server_identifier") == f"oauth-{ctx.nonce}":
            ids["oauth"] = item["id"]
        if not ids.get("key") and item.get("server_identifier") == f"key-{ctx.nonce}":
            ids["key0"] = item["id"]
    c.get(f"{W}/tool-providers", params={"type": "mcp"})
    return ids


def oauth(c, ctx, provider_id: str):
    c.step("oauth:start")
    resp = c.post(f"{M}/auth", json={"provider_id": provider_id}, expect=None)
    url = (resp.json() or {}).get("authorization_url") if resp.headers.get("content-type", "").startswith("application/json") else None
    if not url:
        ctx.log(f"no authorization url: {resp.status_code} {resp.text[:200]}")
        return
    c.step("oauth:consent")
    args = {"authorization_url": url}
    c.action("oauth-consent", args)
    redirect = oauth_consent(args)["location"]
    query = parse_qs(urlsplit(redirect).query)
    c.step("oauth:callback")
    c.get("/console/api/mcp/oauth/callback", params={"code": query.get("code", [""])[0], "state": query.get("state", [""])[0]},
          expect=None)
    c.get("/console/api/mcp/oauth/callback", params={"code": "sai", "state": "sai"}, expect=None)
    c.get("/console/api/mcp/oauth/callback", expect=None)
    c.step("oauth:after")
    c.post(f"{M}/auth", json={"provider_id": provider_id}, expect=None)
    c.get(f"{M}/tools/{provider_id}", expect=None)
    c.get(f"{M}/update/{provider_id}", expect=None)


def manage(c, ctx, ids: dict):
    for kind in ("http", "sse", "key"):
        pid = ids.get(kind)
        if not pid:
            continue
        c.step(f"client:tools-{kind}")
        c.get(f"{M}/tools/{pid}", expect=None)
        c.get(f"{M}/update/{pid}", expect=None)
    c.step("client:errors")
    c.get(f"{M}/tools/00000000-0000-0000-0000-000000000000", expect=None)
    c.get(f"{M}/update/00000000-0000-0000-0000-000000000000", expect=None)
    c.post(f"{M}/auth", json={"provider_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    if ids.get("http"):
        c.post(f"{M}/auth", json={"provider_id": ids["http"]}, expect=None)  # a server without OAuth
    c.step("client:update")
    if pid := ids.get("sse"):
        body = {"provider_id": pid, "server_url": f"{FAKE_MCP}/sse", "name": f"MCP sse (sửa) {ctx.nonce}", "icon": "🛰️",
                "icon_type": "emoji", "icon_background": "#FEF7C3", "server_identifier": f"sse2-{ctx.nonce}", "headers": {},
                "configuration": {"timeout": 20, "sse_read_timeout": 200}}
        c.put(M, json=body, expect=None)
        c.put(M, json={**body, "server_url": "[__HIDDEN__]"}, expect=None)  # URL kept when sent back masked
        c.put(M, json={**body, "server_url": f"{FAKE_MCP}/mcp"}, expect=None)  # switch transport: tools reloaded
        c.put(M, json={**body, "provider_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.step("client:list-after")
    providers(c)


def mcp_graph(http_id: str, sse_id: str, key_id: str, oauth_id: str) -> dict:
    g = Graph()
    g.node("start", "start", variables=[var("text")])
    g.node("echo", "tool", "Echo", provider_id=http_id, provider_type="mcp", provider_name=http_id, tool_name="echo", tool_label="echo",
           tool_configurations={}, tool_node_version="2", tool_parameters={"text": {"type": "mixed", "value": "{{#start.text#}}"}})
    g.node("add", "tool", "Cộng", provider_id=sse_id, provider_type="mcp", provider_name=sse_id, tool_name="add", tool_label="add",
           tool_configurations={}, tool_node_version="2",
           tool_parameters={"a": {"type": "constant", "value": 2}, "b": {"type": "constant", "value": 40}})
    g.node("cities", "tool", "Thành phố", provider_id=http_id, provider_type="mcp", provider_name=http_id, tool_name="cities",
           tool_label="cities", tool_configurations={}, tool_node_version="2", tool_parameters={})
    g.node("fail", "tool", "Lỗi", provider_id=http_id, provider_type="mcp", provider_name=http_id, tool_name="fail", tool_label="fail",
           tool_configurations={}, tool_node_version="2", tool_parameters={}, error_strategy="default-value",
           default_value=[{"key": "text", "type": "string", "value": "mặc định"}])
    g.node("keyed", "tool", "Có khóa", provider_id=key_id, provider_type="mcp", provider_name=key_id, tool_name="echo", tool_label="echo",
           tool_configurations={}, tool_node_version="2", tool_parameters={"text": {"type": "mixed", "value": "khóa"}})
    g.node("secure", "tool", "OAuth", provider_id=oauth_id, provider_type="mcp", provider_name=oauth_id, tool_name="echo",
           tool_label="echo", tool_configurations={}, tool_node_version="2", tool_parameters={"text": {"type": "mixed", "value": "oauth"}})
    g.node("end", "end", outputs=end_outputs(("echo", "echo", "text"), ("sum", "add", "text"), ("cities", "cities", "json"),
                                             ("fail", "fail", "text"), ("keyed", "keyed", "text"), ("secure", "secure", "text")))
    g.chain("start", "echo", "add", "cities", "fail", "keyed", "secure", "end")
    return g.build()


def app_server(c, ctx) -> tuple[str, str]:
    """A workflow app exposed as an MCP server; returns (app id, server code)."""
    c.step("server:app")
    app = wf.create_app(c, f"parity yb server {ctx.nonce}", "workflow")
    draft = wf.Draft(c, app)
    g = Graph()
    g.node("start", "start", variables=[var("city"), var("days", "number", required=False)])
    g.node("tpl", "template-transform", "Câu", template="{{ city }}: {{ days }} ngày", variables=[sel("start", "city"), sel("start", "days")])
    g.node("end", "end", outputs=end_outputs(("answer", "tpl", "output")))
    g.chain("start", "tpl", "end")
    draft.sync(g.build())
    publish(c, app)
    base = f"/console/api/apps/{app}/server"
    c.step("server:create")
    c.get(base, expect=None)
    created = c.post(base, json={"description": "Máy chủ MCP thử", "parameters": {"city": "Tên thành phố", "days": "Số ngày"}}, expect=None)
    c.post(base, json={"description": "lần hai", "parameters": {}}, expect=None)
    server = c.get(base, expect=None).json() or {}
    server_id, code = server.get("id") or (created.json() or {}).get("id"), server.get("server_code")
    c.step("server:update")
    c.put(base, json={"id": server_id, "description": "Đã sửa", "parameters": {"city": "Thành phố"}, "status": "active"}, expect=None)
    c.put(base, json={"id": "00000000-0000-0000-0000-000000000000", "description": "x", "parameters": {}}, expect=None)
    c.get(base, expect=None)
    return app, code, server_id


def rpc(c, code: str, payload, headers=None, expect=None):
    hdrs = {"Accept": "application/json, text/event-stream", **(headers or {})}
    return c.post(f"/mcp/server/{code}/mcp", json=payload, headers=hdrs, expect=expect)


def server_endpoint(c, ctx, code: str):
    c.step("endpoint:initialize")
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "parity", "version": "1.0"}}}
    rpc(c, code, init)
    rpc(c, code, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    rpc(c, code, {**init, "params": {**init["params"], "protocolVersion": "2024-11-05"}})
    c.step("endpoint:tools")
    rpc(c, code, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    rpc(c, code, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "parity yb server " + ctx.nonce,
                                                                                    "arguments": {"city": "Huế", "days": 2}}})
    c.step("endpoint:call")
    tools = rpc(c, code, {"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    name = None
    try:
        name = ((tools.json() or {}).get("result") or {}).get("tools", [{}])[0].get("name")
    except (ValueError, AttributeError, IndexError):
        pass
    rpc(c, code, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": name, "arguments": {"city": "Huế", "days": 2}}})
    rpc(c, code, {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": name, "arguments": {}}})
    rpc(c, code, {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "khong-co", "arguments": {}}})
    c.step("endpoint:other")
    rpc(c, code, {"jsonrpc": "2.0", "id": 8, "method": "ping"})
    rpc(c, code, {"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
    rpc(c, code, {"jsonrpc": "2.0", "id": 10, "method": "prompts/list"})
    rpc(c, code, {"jsonrpc": "2.0", "id": 11, "method": "khong/co"})
    rpc(c, code, {"jsonrpc": "2.0", "method": "tools/list"})  # no id
    rpc(c, code, {"id": 14})
    c.post(f"/mcp/server/{code}/mcp", content=b"{khong phai json", headers={"Content-Type": "application/json"}, expect=None)
    c.get(f"/mcp/server/{code}/mcp", expect=None)
    rpc(c, "khongcoma", {"jsonrpc": "2.0", "id": 1, "method": "ping"})


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    c.step("reset-fake")
    c.action("reset-fake-mcp", {})
    reset_fake()
    c.get(f"{W}/tools/mcp")
    ids, app, tool_app, chat_app = {}, None, None, None
    try:
        ids = client_side(c, ctx)
        manage(c, ctx, ids)
        if ids.get("oauth"):
            oauth(c, ctx, ids["oauth"])

        c.step("node:sync")
        tool_app = wf.create_app(c, f"parity yb tools {ctx.nonce}", "workflow")
        draft = wf.Draft(c, tool_app)
        draft.sync(mcp_graph(ids.get("http") or "", ids.get("sse") or "", ids.get("key") or "", ids.get("oauth") or ""))
        c.step("node:run")
        wf.inspect_run(c, tool_app, wf.run_id(draft.run({"text": "xin chào"})))
        c.step("node:single")
        draft.node_run("echo", {"echo.#start.text#": "một mình"})

        app, code, server_id = app_server(c, ctx)
        if code:
            server_endpoint(c, ctx, code)
            c.step("server:refresh")
            c.post(f"/console/api/apps/{server_id}/server/refresh", expect=None)
            c.post(f"/console/api/apps/{app}/server/refresh", expect=None)
            fresh = c.get(f"/console/api/apps/{app}/server").json() or {}
            rpc(c, code, {"jsonrpc": "2.0", "id": 1, "method": "ping"})  # the old code no longer works
            new_code = fresh.get("server_code") or code
            rpc(c, new_code, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            c.step("server:disable")
            c.put(f"/console/api/apps/{app}/server", json={"id": fresh.get("id"), "description": "Tắt", "parameters": {},
                                                           "status": "inactive"}, expect=None)
            rpc(c, new_code, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            c.put(f"/console/api/apps/{app}/server", json={"id": fresh.get("id"), "description": "Bật", "parameters": {},
                                                           "status": "active"}, expect=None)
            rpc(c, new_code, {"jsonrpc": "2.0", "id": 2, "method": "ping"})

        c.step("server:chat-app")  # a chatflow app as an MCP server: its tool takes the query
        chat_app = wf.create_app(c, f"parity yb chat {ctx.nonce}", "advanced-chat")
        c.get(f"/console/api/apps/{chat_app}/server", expect=None)
        c.post(f"/console/api/apps/{chat_app}/server", json={"description": "Chat", "parameters": {}}, expect=None)
        chat_server = c.get(f"/console/api/apps/{chat_app}/server", expect=None).json() or {}
        if chat_server.get("server_code"):
            rpc(c, chat_server["server_code"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        time.sleep(0.5)
    finally:
        c.step("delete:apps")
        for item in (tool_app, app, chat_app):
            if item:
                c.delete(f"/console/api/apps/{item}", expect=(200, 204, 404))
        c.step("delete:providers")
        for item in providers(c):
            c.delete(M, json={"provider_id": item["id"]}, expect=None)
        c.delete(M, json={"provider_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
        c.get(f"{W}/tools/mcp")
