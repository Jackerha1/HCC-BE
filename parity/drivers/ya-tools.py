"""Flow (ya): tool providers in workspace B: the built-in providers (time, code, webscraper, audio),
a plugin tool provider (json_process, installed from a signed package), an `api` provider made from an
OpenAPI document served by the fake HTTP server, a `workflow` provider made from a published workflow,
labels and lists; then a workflow whose tool nodes call each kind, and the cleanup.
See flows/ya-tools.md."""

from paritylib import toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.toolsteps import FAKE_HTTP, JSON_PACKAGE, JSON_PROVIDER, T, W, cleanup_b, install_file, publish
from paritylib.wf import Graph, end_outputs, sel, var

ACTIONS = dict(toolsteps.ACTIONS)
BUILTIN = ["time", "code", "webscraper", "audio"]
ICON = {"content": "🔧", "background": "#FEF7C3"}


def lists(c, label: str):
    c.step(f"lists:{label}")
    c.get(f"{W}/tool-providers")
    for kind in ("builtin", "api", "workflow", "mcp"):
        c.get(f"{W}/tool-providers", params={"type": kind})
        c.get(f"{W}/tools/{kind}")


def builtin_routes(c, provider: str):
    base = f"{T}/builtin/{provider}"
    c.step(f"builtin:{provider}")
    c.get(f"{base}/info", expect=None)
    c.get(f"{base}/tools", expect=None)
    c.get(f"{base}/icon", expect=None)
    c.get(f"{base}/credential/info", expect=None)
    c.get(f"{base}/credentials", expect=None)
    c.get(f"{base}/credential/schema/api-key", expect=None)
    c.get(f"{base}/credential/schema/oauth2", expect=None)
    c.get(f"{base}/oauth/client-schema", expect=None)
    c.get(f"{base}/oauth/custom-client", expect=None)


def builtin_errors(c):
    c.step("builtin:errors")
    base = f"{T}/builtin/time"
    c.post(f"{base}/add", json={"credentials": {}, "type": "api-key", "name": "x"}, expect=None)
    c.post(f"{base}/update", json={"credential_id": "00000000-0000-0000-0000-000000000000", "credentials": {}, "name": "x"}, expect=None)
    c.post(f"{base}/delete", json={"credential_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.post(f"{base}/default-credential", json={"id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.post(f"{base}/oauth/custom-client", json={"client_params": {}, "enable_oauth_custom_client": False}, expect=None)
    c.delete(f"{base}/oauth/custom-client", expect=None)
    c.get("/console/api/oauth/plugin/time/tool/authorization-url", expect=None)
    c.get("/console/api/oauth/plugin/time/tool/callback", expect=None)
    c.get(f"{T}/builtin/no_such_provider/info", expect=None)
    c.get(f"{T}/builtin/no_such_provider/tools", expect=None)
    c.get(f"{T}/builtin/no_such_provider/icon", expect=None)


def api_provider(c, ctx) -> str:
    """Parse documents, fetch one by URL, test an operation, add, read, update; returns the provider name."""
    c.step("api:schema")
    doc = c.get(f"{T}/api/remote", params={"url": f"{FAKE_HTTP}/openapi/parity.json"}, expect=None)
    schema = (doc.json() or {}).get("schema") if doc.status_code == 200 else None
    swagger = c.get(f"{T}/api/remote", params={"url": f"{FAKE_HTTP}/openapi/swagger.json"}, expect=None)
    c.get(f"{T}/api/remote", params={"url": f"{FAKE_HTTP}/status/404"}, expect=None)
    c.get(f"{T}/api/remote", params={"url": "http://127.0.0.1:1/x"}, expect=None)
    c.post(f"{T}/api/schema", json={"schema": schema or ""}, expect=None)
    if swagger.status_code == 200:
        c.post(f"{T}/api/schema", json={"schema": swagger.json().get("schema") or ""}, expect=None)
    c.post(f"{T}/api/schema", json={"schema": '{"openapi": "3.0.1", "paths": '}, expect=None)
    c.post(f"{T}/api/schema", json={"schema": ""}, expect=None)

    c.step("api:test")
    none = {"auth_type": "none"}
    key = {"auth_type": "api_key_header", "api_key_header": "X-Parity-Key", "api_key_value": "khoa-thu", "api_key_header_prefix": "custom"}
    bearer = {"auth_type": "api_key_header", "api_key_header": "Authorization", "api_key_value": "token-thu", "api_key_header_prefix": "bearer"}
    query = {"auth_type": "api_key_query", "api_key_query_param": "key", "api_key_value": "q-thu"}
    for creds in (none, key, bearer, query):
        c.post(f"{T}/api/test/pre", json={"tool_name": "getWeather", "provider_name": "", "credentials": creds,
                                          "parameters": {"city": "Huế"}, "schema_type": "openapi", "schema": schema}, expect=None)
    c.post(f"{T}/api/test/pre", json={"tool_name": "sumNumbers", "provider_name": "", "credentials": none,
                                      "parameters": {"a": 2, "b": 3.5}, "schema_type": "openapi", "schema": schema}, expect=None)
    c.post(f"{T}/api/test/pre", json={"tool_name": "missing", "provider_name": "", "credentials": none,
                                      "parameters": {}, "schema_type": "openapi", "schema": schema}, expect=None)

    name = f"parity api {ctx.nonce}"
    c.step("api:add")
    body = {"provider": name, "credentials": key, "schema_type": "openapi", "schema": schema, "icon": ICON, "privacy_policy": "",
            "custom_disclaimer": "", "labels": ["weather"]}
    c.post(f"{T}/api/add", json=body, expect=None)
    c.post(f"{T}/api/add", json=body, expect=None)  # same name twice
    c.post(f"{T}/api/add", json={**body, "provider": f"parity bad {ctx.nonce}", "schema": "{"}, expect=None)
    c.step("api:read")
    c.get(f"{T}/api/get", params={"provider": name}, expect=None)
    c.get(f"{T}/api/tools", params={"provider": name}, expect=None)
    c.get(f"{T}/api/get", params={"provider": "no such provider"}, expect=None)
    c.step("api:update")
    c.post(f"{T}/api/update", json={**body, "original_provider": name, "credentials": {**key, "api_key_value": "[__HIDDEN__]"},
                                    "labels": ["weather", "utilities"], "privacy_policy": "https://example.test/privacy"}, expect=None)
    c.get(f"{T}/api/get", params={"provider": name}, expect=None)
    return name


def workflow_app(c, ctx) -> str:
    """A published workflow the workflow tool provider wraps: city -> a sentence."""
    app = wf.create_app(c, f"parity ya wf {ctx.nonce}", "workflow")
    draft = wf.Draft(c, app)
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("city"), var("days", "number", required=False)])
    g.node("tpl", "template-transform", "Câu", template="Thời tiết {{ city }} trong {{ days }} ngày",
           variables=[sel("start", "city"), sel("start", "days")])
    g.node("end", "end", "Kết thúc", outputs=end_outputs(("sentence", "tpl", "output")))
    g.chain("start", "tpl", "end")
    draft.sync(g.build())
    publish(c, app)
    return app


def workflow_provider(c, ctx, app: str) -> str:
    c.step("workflow:create")
    params = [{"name": "city", "description": "Tên thành phố", "form": "llm"}, {"name": "days", "description": "Số ngày", "form": "form"}]
    body = {"workflow_app_id": app, "name": f"parity_wf_{ctx.nonce}", "label": "Thời tiết", "description": "Câu thời tiết",
            "icon": ICON, "parameters": params, "privacy_policy": "", "labels": ["weather"]}
    c.post(f"{T}/workflow/create", json=body, expect=None)
    c.post(f"{T}/workflow/create", json=body, expect=None)  # the app already has a tool
    c.post(f"{T}/workflow/create", json={**body, "name": "tên có dấu cách"}, expect=None)
    c.step("workflow:read")
    by_app = c.get(f"{T}/workflow/get", params={"workflow_app_id": app}, expect=None)
    tool_id = (by_app.json() or {}).get("workflow_tool_id") if by_app.status_code == 200 else None
    c.get(f"{T}/workflow/get", params={"workflow_tool_id": tool_id}, expect=None)
    c.get(f"{T}/workflow/tools", params={"workflow_tool_id": tool_id}, expect=None)
    c.get(f"{T}/workflow/get", params={"workflow_tool_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.get(f"{T}/workflow/get", expect=None)
    c.get(f"/console/api/apps/{app}/workflows/publish", expect=None)  # tool_published
    c.step("workflow:update")
    c.post(f"{T}/workflow/update", json={**body, "workflow_tool_id": tool_id, "label": "Thời tiết (sửa)",
                                         "description": "Đã sửa", "labels": ["weather", "travel"]}, expect=None)
    c.get(f"{T}/workflow/get", params={"workflow_tool_id": tool_id}, expect=None)
    return tool_id


def tool_graph(api_name: str, api_provider_id: str, wf_provider_id: str, wf_name: str, json_uid: str) -> dict:
    g = Graph()
    g.node("start", "start", variables=[var("city")])
    g.node("weekday", "tool", "Thứ", provider_id="time", provider_type="builtin", provider_name="time", tool_name="weekday",
           tool_label="Weekday", tool_configurations={}, tool_node_version="2",
           tool_parameters={"year": {"type": "constant", "value": 2026}, "month": {"type": "constant", "value": 12},
                            "day": {"type": "constant", "value": 1}})
    g.node("code", "tool", "Mã", provider_id="code", provider_type="builtin", provider_name="code", tool_name="simple_code",
           tool_label="Code", tool_configurations={"language": "python3"}, tool_node_version="2",
           tool_parameters={"code": {"type": "mixed", "value": "print(len('{{#start.city#}}'))"}})
    g.node("scrape", "tool", "Đọc trang", provider_id="webscraper", provider_type="builtin", provider_name="webscraper",
           tool_name="webscraper", tool_label="Web Scraper", tool_configurations={"generate_summary": False}, tool_node_version="2",
           tool_parameters={"url": {"type": "mixed", "value": f"{FAKE_HTTP}/text"},
                            "user_agent": {"type": "mixed", "value": "parity-agent"}})
    g.node("weather", "tool", "Thời tiết", provider_id=api_provider_id, provider_type="api", provider_name=api_name,
           tool_name="getWeather", tool_label="getWeather", tool_configurations={}, tool_node_version="2",
           tool_parameters={"city": {"type": "mixed", "value": "{{#start.city#}}"}})
    g.node("sentence", "tool", "Câu", provider_id=wf_provider_id, provider_type="workflow", provider_name=wf_name, tool_name=wf_name,
           tool_label="Thời tiết", tool_configurations={"days": 3}, tool_node_version="2",
           tool_parameters={"city": {"type": "mixed", "value": "{{#start.city#}}"}})
    g.node("parse", "tool", "JSON", provider_id=JSON_PROVIDER, provider_type="builtin", provider_name=JSON_PROVIDER,
           tool_name="parse", tool_label="JSON Parse", tool_configurations={}, tool_node_version="2", plugin_unique_identifier=json_uid,
           tool_parameters={"content": {"type": "mixed", "value": '{"city": "{{#start.city#}}", "n": 3}'},
                            "json_filter": {"type": "mixed", "value": "city"}, "ensure_ascii": {"type": "constant", "value": False}})
    g.node("pixel", "tool", "Ảnh", provider_id=api_provider_id, provider_type="api", provider_name=api_name,
           tool_name="getPixel", tool_label="getPixel", tool_configurations={}, tool_node_version="2", tool_parameters={})
    # A tool file: the http-request node keeps a file answer as a tool file served under /files/tools.
    g.node("download", "http-request", "Tải ảnh", method="get", url=f"{FAKE_HTTP}/files/pixel.png",
           authorization={"type": "no-auth", "config": None}, headers="", params="", body={"type": "none", "data": []},
           timeout={"connect": 10, "read": 60, "write": 20})
    g.node("end", "end", outputs=end_outputs(("weekday", "weekday", "text"), ("code", "code", "text"), ("scrape", "scrape", "text"),
                                             ("weather", "weather", "text"), ("weather_json", "weather", "json"),
                                             ("sentence", "sentence", "text"), ("parsed", "parse", "text"), ("pixel", "pixel", "text"),
                                             ("file", "download", "files")))
    g.chain("start", "weekday", "code", "scrape", "weather", "sentence", "parse", "pixel", "download", "end")
    return g.build()


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    lists(c, "empty")
    c.step("labels")
    c.get(f"{W}/tool-labels")
    for provider in BUILTIN:
        builtin_routes(c, provider)
    builtin_errors(c)

    json_uid = install_file(c, JSON_PACKAGE, step="install-json")
    builtin_routes(c, JSON_PROVIDER)
    lists(c, "plugin")

    tool_app = wf_app = None
    api_name = wf_tool = None
    try:
        api_name = api_provider(c, ctx)
        c.step("workflow:app")
        wf_app = workflow_app(c, ctx)
        wf_tool = workflow_provider(c, ctx, wf_app)
        lists(c, "all")

        c.step("node:sync")
        tool_app = wf.create_app(c, f"parity ya tools {ctx.nonce}", "workflow")
        draft = wf.Draft(c, tool_app)
        api_info = c.get(f"{T}/api/get", params={"provider": api_name}, expect=None).json()
        wf_info = c.get(f"{T}/workflow/get", params={"workflow_tool_id": wf_tool}, expect=None).json()
        api_id = next((p["id"] for p in c.get(f"{W}/tools/api").json() if p.get("name") == api_name), "")
        c.get(f"{W}/tools/workflow")
        ctx.log(f"api provider {api_id} ({api_info.get('schema_type')}), workflow provider {wf_tool}")
        draft.sync(tool_graph(api_name, api_id, wf_tool, wf_info.get("name") or "", json_uid))
        c.step("node:run")
        wf.inspect_run(c, tool_app, wf.run_id(draft.run({"city": "Huế"})))
        c.step("node:single")
        draft.node_run("weather", {"weather.#start.city#": "Cần Thơ"})
        draft.node_run("parse", {"parse.#start.city#": "Hà Nội"})
        c.step("node:last-run")
        c.get(f"{draft.base}/nodes/weather/last-run", expect=None)
        c.step("node:publish-run")
        publish(c, tool_app)
        key = c.post(f"/console/api/apps/{tool_app}/api-keys").json()["token"]
        done = c.post("/v1/workflows/run", json={"inputs": {"city": "Hà Nội"}, "response_mode": "blocking", "user": f"parity-{ctx.nonce}"},
                      headers={"Authorization": f"Bearer {key}"}).json()
        c.step("tool-file")
        for item in ((done.get("data") or {}).get("outputs") or {}).get("file") or []:
            url = item.get("url") or ""
            path = url.split("://", 1)[-1].split("/", 1)[-1] if "://" in url else url.lstrip("/")
            c.get("/" + path, expect=None)
            c.get("/" + path.split("?")[0], expect=None)  # unsigned
    finally:
        c.step("delete:workflow-tool")
        if wf_tool:
            c.post(f"{T}/workflow/delete", json={"workflow_tool_id": wf_tool}, expect=None)
            c.post(f"{T}/workflow/delete", json={"workflow_tool_id": wf_tool}, expect=None)
        c.step("delete:api")
        if api_name:
            c.post(f"{T}/api/delete", json={"provider": api_name}, expect=None)
            c.post(f"{T}/api/delete", json={"provider": api_name}, expect=None)
        c.step("delete:apps")
        for app in (tool_app, wf_app):
            if app:
                c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
        lists(c, "after")
        cleanup_b(c, models=False)
