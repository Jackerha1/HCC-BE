"""Flow (zu): the CLI API `/openapi/v1` and its OAuth device flow, in workspace B.

  device     device code (unknown client, the CLI client), token before approval (pending), too fast (slow down), lookup
             and approve or deny with the console session, the token, a used or unknown device code; SSO and external
             approval routes the Community edition does not serve
  public     health, version, operation catalog, the OpenAPI document; any other route without a bearer token
  account    account, sessions (list, revoke one, revoke the current one at the end), workspaces, switch
  catalog    node types
  apps       create a workflow and a chatflow app, list with filters, read with fields, app info and web app settings of
             each mode (and of the wrong mode), web app access, Service API switch, environment variables, DSL export,
             dependency and release checks, publish, versions and restore, file upload, draft and published runs (SSE),
             single-node runs, runs, their nodes and events, stop, chat / completion runs on the wrong mode, a form token
             that does not exist, DSL import (check, import, confirm), permitted external apps
  workspace  members (invite, role, remove), knowledge bases, tools and a built-in tool provider, plugins (install the
             OpenAI-API-compatible package, its task, models of a provider, credentials, uninstall), skills (import,
             read, versions, archive, publish)
Everything the flow adds is removed at the end.
"""

import io
import time
import zipfile

import yaml

from paritylib import flowsteps, jobs, toolsteps, wf
from paritylib.flowsteps import OAI_ID, OAI_PROVIDER, OAI_UID, PROXY_URL, login_b

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
O = "/openapi/v1"
NO_ID = "00000000-0000-0000-0000-000000000000"
MEMBER = "parity-zu-member@example.com"


class Bearer:
    """Requests with the CLI's bearer token (no console cookies), on the flow's current step."""

    def __init__(self, c, token: str):
        self.parent, self.token = c, token
        self._client = c.as_actor("cli")
        self.catalog = ""  # sha256 of the server's catalog (X-Dify-Catalog of GET /_catalog), sent with every call
        self.calls = 0
        self.pacing = True

    def request(self, method, path, catalog=True, **kw):
        # A token may make 60 calls a window (rl:token_id:*, zu rec-1: the 61st answered 429): the flow starts a new
        # window every 40 calls; the limit itself is checked in its own step.
        self.calls += 1
        if self.pacing and self.calls % 40 == 0:
            jobs.kv_reset(self.parent, ["rl:token_id:*", "rl:account:*"])
        self._client.step_name = self.parent.step_name
        headers = {**(kw.pop("headers", None) or {}), "Authorization": f"Bearer {self.token}"}
        if catalog and self.catalog:
            headers.setdefault("X-Dify-Catalog", self.catalog)
        kw.setdefault("expect", None)
        return self._client.request(method, path, headers=headers, csrf=False, **kw)

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def patch(self, path, **kw):
        return self.request("PATCH", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)


def device(c, ctx) -> str:
    c.step("device")
    # the device flow keeps sliding rate-limit windows per client address and per session (rl:ip:*, rl:session:*): a
    # run starts from empty windows, as the first run of an hour would
    jobs.kv_reset(c, ["rl:ip:*", "rl:session:*"])
    # and from no CLI session: tokens a broken earlier run left would show in the session list
    jobs.sql(c, "delete from oauth_access_tokens where client_id = 'difyctl'")
    pub = c.as_actor("device")
    D = f"{O}/oauth/device"
    for body in ({}, {"client_id": "khong-co", "device_label": "parity"}, {"client_id": "difyctl"}):
        pub.post(f"{D}/code", json=body, csrf=False, **E)
    code = pub.post(f"{D}/code", json={"client_id": "difyctl", "device_label": f"parity zu {ctx.nonce}"}, csrf=False).json()
    pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": code["device_code"]}, csrf=False, **E)
    pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": code["device_code"]}, csrf=False, **E)
    pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": "dc_khong-co"}, csrf=False, **E)
    pub.post(f"{D}/token", json={"client_id": "khac", "device_code": code["device_code"]}, csrf=False, **E)
    pub.get(f"{D}/lookup", params={"user_code": code["user_code"]}, csrf=False, **E)
    c.get(f"{D}/lookup", params={"user_code": "AAAA-BBBB"}, **E)
    c.get(f"{D}/lookup", **E)
    c.get(f"{D}/lookup", params={"user_code": code["user_code"]})
    c.get(f"{D}/approval-context", **E)
    for path in (f"{D}/sso-initiate", f"{D}/sso-complete"):
        c.get(path, **E)
        pub.get(path, csrf=False, **E)
    c.post(f"{D}/approve-external", json={"user_code": code["user_code"]}, **E)
    pub.post(f"{D}/approve", json={"user_code": code["user_code"]}, csrf=False, **E)
    c.post(f"{D}/approve", json={}, **E)
    c.post(f"{D}/approve", json={"user_code": "AAAA-BBBB"}, **E)
    c.post(f"{D}/approve", json={"user_code": code["user_code"]})
    c.post(f"{D}/approve", json={"user_code": code["user_code"]}, **E)
    denied = pub.post(f"{D}/code", json={"client_id": "difyctl", "device_label": "parity từ chối"}, csrf=False).json()
    c.post(f"{D}/deny", json={"user_code": denied["user_code"]})
    c.post(f"{D}/deny", json={"user_code": denied["user_code"]}, **E)
    c.post(f"{D}/deny", json={}, **E)
    time.sleep(5.5)
    pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": denied["device_code"]}, csrf=False, **E)
    token = pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": code["device_code"]}, csrf=False).json()["token"]
    time.sleep(5.5)
    pub.post(f"{D}/token", json={"client_id": "difyctl", "device_code": code["device_code"]}, csrf=False, **E)
    return token


def public(c, cli):
    c.step("public")
    anon = c.as_actor("anonymous")
    for path in ("_health", "_version", "_catalog", "openapi.json", "swagger-ui.html", "account", "apps", "node-types"):
        resp = anon.get(f"{O}/{path}", csrf=False, **E)
        if path == "_catalog":
            cli.catalog = resp.headers.get("X-Dify-Catalog", "")
    # the CLI must send the hash of the catalog it built its request from: none, or another one, is refused
    cli.get(f"{O}/account", catalog=False)
    cli.get(f"{O}/account", headers={"X-Dify-Catalog": "0" * 64})
    anon.get(f"{O}/account", headers={"Authorization": "Bearer dfoa_khong-hop-le"}, csrf=False, **E)
    anon.get(f"{O}/account", headers={"Authorization": "Basic eDp5"}, csrf=False, **E)
    c.get(f"{O}/account", **E)  # a console session is not a bearer token


def rate_limit(c, cli):
    """60 calls a window per token: the 61st is refused (429)."""
    c.step("rate-limit")
    jobs.kv_reset(c, ["rl:token_id:*", "rl:account:*"])
    cli.pacing = False
    for _ in range(61):
        if cli.get(f"{O}/account").status_code == 429:
            break
    cli.pacing = True
    jobs.kv_reset(c, ["rl:token_id:*", "rl:account:*"])
    cli.calls = 0


def account(c, cli, workspace: str):
    c.step("account")
    cli.get(f"{O}/account")
    cli.get(f"{O}/account/sessions")
    cli.get(f"{O}/account/sessions", params={"page": 1, "limit": 1})
    cli.get(f"{O}/account/sessions", params={"limit": 0})
    cli.delete(f"{O}/account/sessions/{NO_ID}")
    cli.delete(f"{O}/account/sessions/khong-co")
    cli.get(f"{O}/workspaces")
    cli.get(f"{O}/workspaces", params={"page": 2, "limit": 1})
    cli.get(f"{O}/workspaces/{workspace}")
    cli.get(f"{O}/workspaces/{NO_ID}")
    cli.post(f"{O}/workspaces/{workspace}:switch")
    cli.post(f"{O}/workspaces/{NO_ID}:switch")
    c.step("catalog")
    cli.get(f"{O}/node-types")
    for kind in ("llm", "code", "start", "khong-co"):
        cli.get(f"{O}/node-types/{kind}")


def graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[wf.var("ten")])
    g.node("gop", "variable-aggregator", "Gộp", output_type="string", variables=[["start", "ten"]])
    g.node("end", "end", "Kết thúc", outputs=wf.end_outputs(("ten", "gop", "output")))
    g.chain("start", "gop", "end")
    return g.build()


def chat_graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[])
    g.node("answer", "answer", "Trả lời", answer="Bạn hỏi: {{#sys.query#}}")
    g.chain("start", "answer")
    return g.build()


def apps(c, ctx, cli, workspace: str, made: list) -> None:
    W = f"{O}/workspaces/{workspace}"
    c.step("apps:create")
    cli.post(f"{W}/apps/workflow", json={})
    flow = cli.post(f"{W}/apps/workflow", json={"name": f"parity zu {ctx.nonce}", "description": "Ứng dụng CLI",
                                               "icon_type": "emoji", "icon": "🧪", "icon_background": "#FFEAD5"}).json()
    time.sleep(1.1)  # apps list newest first: a second apart, the order does not rest on ids
    chat = cli.post(f"{W}/apps/advanced-chat", json={"name": f"parity zu chat {ctx.nonce}"}).json()
    app, chat_app = flow.get("app_id", NO_ID), chat.get("app_id", NO_ID)
    made += [app, chat_app]
    cli.post(f"{O}/workspaces/{NO_ID}/apps/workflow", json={"name": "x"})
    A = f"{O}/apps/{app}"
    CA = f"{O}/apps/{chat_app}"
    draft = wf.Draft(c, app)
    draft.read()  # an app the CLI creates comes with a draft: the sync needs its hash
    draft.sync(graph())
    c.post(f"{draft.base}/environment-variables", json={"environment_variables": [{
        "id": "11111111-aaaa-4bbb-8ccc-000000000001", "name": "VUNG", "value": "HN", "value_type": "string", "description": "vùng"}]})
    chat_draft = wf.Draft(c, chat_app)
    chat_draft.read()
    chat_draft.sync(chat_graph())

    c.step("apps:read")
    for params in (None, {"page": 1, "limit": 1}, {"mode": "workflow"}, {"name": "zu chat"}, {"workspace_id": workspace},
                   {"workspace_id": NO_ID}, {"mode": "khong-co"}):
        cli.get(f"{O}/apps", params=params)
    cli.get(A)
    cli.get(A, params={"fields": "id,name,mode"})
    cli.get(A, params={"fields": "info"})
    cli.get(A, params={"fields": "info,parameters,input_schema"})
    cli.get(f"{O}/apps/{NO_ID}")
    for mode in ("workflow", "advanced-chat", "chat"):
        cli.get(f"{A}/app-info/{mode}")
        cli.get(f"{A}/webapp/{mode}")
    cli.patch(f"{A}/app-info/workflow", json={"name": f"parity zu {ctx.nonce} (sửa)", "description": "đã sửa"})
    cli.patch(f"{A}/app-info/workflow", json={"name": ""})
    cli.patch(f"{A}/app-info/chat", json={"name": "x"})
    cli.patch(f"{CA}/app-info/advanced-chat", json={"use_icon_as_answer_icon": True})
    cli.patch(f"{A}/webapp/workflow", json={"enabled": True, "title": "Trang CLI", "default_language": "vi-VN"})
    cli.patch(f"{A}/webapp/workflow", json={"default_language": "khong-co"})
    cli.patch(f"{CA}/webapp/advanced-chat", json={"title": "Chat CLI", "chat_color_theme": "#123456"})
    cli.patch(f"{A}/webapp/chat", json={"title": "Chat CLI"})  # the chat op of a workflow app
    cli.patch(f"{CA}/webapp/chat", json={"title": "Chat CLI"})  # and of an advanced-chat app
    cli.post(f"{A}/webapp:reset")
    cli.post(f"{A}/webapp/agent:reset")
    cli.get(f"{A}/webapp-access")
    cli.put(f"{A}/webapp-access", json={"access_mode": "public"})
    cli.put(f"{A}/webapp-access", json={"access_mode": "khong-co"})
    cli.get(f"{A}/webapp-access/agent")
    cli.put(f"{A}/webapp-access/agent", json={"access_mode": "public"})
    cli.get(f"{A}/service-api")
    cli.patch(f"{A}/service-api", json={"enabled": False})
    cli.patch(f"{A}/service-api", json={"enabled": True})
    cli.patch(f"{A}/service-api", json={})
    cli.get(f"{A}/service-api/agent")
    cli.patch(f"{A}/service-api/agent", json={"enabled": True})
    for mode in ("agent", "agent-chat", "completion"):
        cli.get(f"{A}/app-info/{mode}")
        cli.patch(f"{A}/app-info/{mode}", json={"name": "x"})
        cli.get(f"{A}/webapp/{mode}")
        cli.patch(f"{A}/webapp/{mode}", json={"title": "x"})

    c.step("apps:env")
    env = cli.get(f"{A}/env").json() or {}
    items = env.get("data") or env.get("items") or env.get("environment_variables") or []
    env_id = items[0]["id"] if items else NO_ID
    cli.put(f"{A}/env/{env_id}", json={"name": "VUNG", "value": "HCM", "value_type": "string", "description": "đổi"})
    cli.put(f"{A}/env/{NO_ID}", json={"name": "MOI", "value": "1", "value_type": "number"})
    cli.put(f"{A}/env/22222222-aaaa-4bbb-8ccc-000000000002", json={"name": "BI_MAT", "value": "s3cr3t", "value_type": "secret"})
    cli.put(f"{A}/env/{env_id}", json={"name": "VUNG"})
    cli.get(f"{A}/env")
    cli.delete(f"{A}/env/22222222-aaaa-4bbb-8ccc-000000000002")
    cli.delete(f"{A}/env/{NO_ID}")
    cli.get(f"{A}/env")

    c.step("apps:dsl")
    exported = cli.get(f"{A}/dsl")
    cli.get(f"{A}/dsl", params={"include_secret": "true"})
    cli.get(f"{A}/dependencies:check")
    cli.get(f"{A}/release:check")
    cli.get(f"{A}/versions")
    cli.post(f"{A}:publish", json={"marked_name": "Bản CLI", "marked_comment": "đầu tiên"})
    time.sleep(1.1)
    cli.post(f"{A}:publish", json={})
    versions = cli.get(f"{A}/versions", params={"page": 1, "limit": 10}).json() or {}
    cli.get(f"{A}/versions", params={"named_only": "true"})
    vlist = versions.get("data") or versions.get("items") or []
    if vlist:
        cli.post(f"{A}/versions/{vlist[-1]['id']}:restore")
    cli.post(f"{A}/versions/{NO_ID}:restore")
    cli.get(f"{A}/release:check")
    cli.get(A)  # the published workflow's inputs and features

    c.step("apps:files")
    cli.post(f"{A}/files", files={"file": ("ghi-chu.txt", "Ghi chú CLI".encode(), "text/plain")})
    cli.post(f"{A}/files")

    c.step("apps:runs")
    time.sleep(1.1)
    first = cli.post(f"{A}/draft/workflow:run", json={"inputs": {"ten": "Lan"}})
    cli.post(f"{A}/draft/workflow:run", json={"inputs": {}})
    cli.post(f"{A}/draft/workflow/nodes/gop:run", json={"inputs": {"start.ten": "Minh"}})
    cli.post(f"{A}/draft/workflow/nodes/khong-co:run", json={"inputs": {}})
    time.sleep(1.1)
    cli.post(f"{A}/workflow:run", json={"inputs": {"ten": "Bảo"}})
    cli.post(f"{A}/workflow:run", json={"inputs": {"ten": "Bảo"}, "response_mode": "blocking"})
    cli.post(f"{A}/chat:run", json={"query": "x"})
    cli.post(f"{A}/completion:run", json={"inputs": {}})
    cli.post(f"{A}/advanced-chat:run", json={"query": "x"})
    time.sleep(1.1)
    cli.post(f"{CA}/draft/advanced-chat:run", json={"query": "Xin chào"})
    cli.post(f"{CA}/draft/advanced-chat/nodes/answer:run", json={"query": "Chào", "inputs": {}})
    cli.post(f"{CA}:publish", json={})
    cli.get(CA)
    time.sleep(1.1)
    cli.post(f"{CA}/advanced-chat:run", json={"query": "Chào CLI"})
    cli.post(f"{CA}/workflow:run", json={"inputs": {}})
    # how the CLI's runs are kept: draft runs are debugging runs, published runs and chat messages say where they came from
    # (no ids: rows sort by their values, and random ids would order two draft runs differently on each run)
    c.state("runs:rows", rows=[
        {"table": "workflow_runs", "column": "app_id", "ids": [app, chat_app],
         "columns": ["triggered_from", "created_by_role", "version", "status"]},
        {"table": "workflow_app_logs", "column": "app_id", "ids": [app, chat_app], "columns": ["created_from", "created_by_role"]},
        {"table": "messages", "column": "app_id", "ids": [chat_app], "columns": ["invoke_from", "from_source"]}])
    runs = cli.get(f"{A}/runs").json() or {}
    cli.get(f"{A}/runs", params={"status": "succeeded", "limit": 1})
    cli.get(f"{A}/runs", params={"triggered_from": "debugging"})
    run_id = wf.run_id(first) if first.status_code == 200 else None
    rows = runs.get("data") or []
    run_id = run_id or (rows[0]["id"] if rows else NO_ID)
    cli.get(f"{A}/runs/{run_id}")
    cli.get(f"{A}/runs/{run_id}/nodes")
    cli.get(f"{A}/runs/{run_id}/events")
    cli.get(f"{A}/runs/{NO_ID}")
    cli.post(f"{A}/runs/{run_id}:stop")
    cli.post(f"{A}/tasks/{NO_ID}:stop")
    cli.get(f"{A}/human-input-forms/khong-co")
    cli.post(f"{A}/human-input-forms/khong-co:submit", json={"action": "approve", "inputs": {}})

    c.step("apps:imports")
    text = exported.json().get("data") if exported.status_code == 200 and isinstance(exported.json(), dict) else None
    text = text or (exported.text if exported.status_code == 200 else "")
    if isinstance(text, dict):
        text = yaml.safe_dump(text, allow_unicode=True)
    cli.post(f"{W}/apps/imports:check", json={"yaml_content": text})
    cli.post(f"{W}/apps/imports:check", json={"yaml_content": "khong: [hop-le"})
    imported = cli.post(f"{W}/apps/imports", json={"mode": "yaml-content", "yaml_content": text, "name": f"parity zu nhập {ctx.nonce}"})
    new = (imported.json() or {}).get("app_id") if imported.status_code < 300 else None
    if new:
        made.append(new)
    doc = yaml.safe_load(text) if text else {}
    if doc:
        doc["version"] = "9.9.9"
        pending = cli.post(f"{W}/apps/imports", json={"mode": "yaml-content", "yaml_content": yaml.safe_dump(doc, allow_unicode=True),
                                                      "name": f"parity zu mới {ctx.nonce}"})
        body = pending.json() if pending.status_code < 300 else {}
        if body.get("id"):
            confirmed = cli.post(f"{W}/apps/imports/{body['id']}:confirm")
            if confirmed.status_code < 300 and (confirmed.json() or {}).get("app_id"):
                made.append(confirmed.json()["app_id"])
    cli.post(f"{W}/apps/imports/khong-co:confirm")
    cli.post(f"{W}/apps/imports", json={"mode": "khong-co"})
    cli.get(f"{O}/permitted-external-apps")
    cli.get(f"{O}/permitted-external-apps/{app}")


def skill_zip_files() -> dict:
    return {"SKILL.md": "---\nname: zu-ky-nang\ndescription: Kỹ năng mẫu của CLI.\n---\n\nTrả lời ngắn gọn.\n"}


def workspace_parts(c, ctx, cli, workspace: str):
    W = f"{O}/workspaces/{workspace}"
    c.step("members")
    cli.get(f"{W}/members")
    cli.get(f"{W}/members", params={"page": 1, "limit": 1})
    cli.post(f"{W}/members", json={"email": MEMBER, "role": "normal"})
    cli.post(f"{W}/members", json={"email": "khong-phai-email", "role": "normal"})
    cli.post(f"{W}/members", json={"email": MEMBER, "role": "owner"})
    listed = cli.get(f"{W}/members").json() or {}
    member = next((m["id"] for m in listed.get("data") or [] if m.get("email") == MEMBER), NO_ID)
    cli.patch(f"{W}/members/{member}", json={"role": "editor"})
    cli.patch(f"{W}/members/{member}", json={"role": "owner"})
    cli.patch(f"{W}/members/{NO_ID}", json={"role": "admin"})
    cli.delete(f"{W}/members/{member}")
    cli.delete(f"{W}/members/{member}")
    cli.get(f"{O}/workspaces/{NO_ID}/members")

    c.step("knowledge-tools")
    cli.get(f"{W}/knowledge-bases")
    cli.get(f"{W}/knowledge-bases", params={"query": "Parity", "limit": 1})
    cli.get(f"{W}/tools")
    cli.get(f"{W}/tools", params={"provider_type": "builtin", "query": "time"})
    cli.get(f"{W}/tool-providers/time")
    cli.get(f"{W}/tool-providers/khong-co")
    cli.post(f"{W}/tool-providers/time/credentials", json={"credentials": {}})
    cli.patch(f"{W}/tool-providers/time/credentials/{NO_ID}", json={"credentials": {}})

    c.step("plugins")
    cli.get(f"{W}/plugins")
    cli.get(f"{W}/plugins", params={"category": "model"})
    flowsteps.install(c, OAI_UID, step="plugins:upload")
    # the provider's models come from this flow, not from what earlier runs left (credentials outlive the plugin)
    flowsteps.register_proxy_models(c, ctx, step="plugins:models")
    c.step("plugins:cli")
    cli.get(f"{W}/plugins")
    cli.get(f"{W}/plugin-tasks/{NO_ID}")
    cli.post(f"{W}/plugins:install", json={"identifiers": [OAI_UID]})
    cli.post(f"{W}/plugins:install", json={"identifiers": []})
    cli.get(f"{W}/model-providers/{OAI_PROVIDER}")
    cli.get(f"{W}/model-providers/langgenius/khong-co/khong-co")
    cli.get(f"{W}/models")
    cli.get(f"{W}/models", params={"model_type": "llm", "provider": OAI_PROVIDER})
    cred = cli.post(f"{W}/model-providers/{OAI_PROVIDER}/models/credentials", json={
        "model": "google/gemma-4-31b-it", "model_type": "llm", "name": "proxy zu",
        "credentials": {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), "mode": "chat", "context_size": "131072",
                        "max_tokens_to_sample": "8192"}})
    cred_id = (cred.json() or {}).get("id") or (cred.json() or {}).get("credential_id") if cred.status_code < 300 else None
    cli.patch(f"{W}/model-providers/{OAI_PROVIDER}/models/credentials/{cred_id or NO_ID}", json={
        "model": "google/gemma-4-31b-it", "model_type": "llm", "name": "proxy zu (sửa)",
        "credentials": {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), "mode": "chat"}})
    cli.post(f"{W}/model-providers/{OAI_PROVIDER}/credentials", json={"credentials": {}})
    cli.patch(f"{W}/model-providers/{OAI_PROVIDER}/credentials/{NO_ID}", json={"credentials": {}})
    cli.get(f"{W}/models", params={"model_type": "llm"})
    flowsteps.remove_models(c, OAI_PROVIDER, step="plugins:remove-models")
    c.step("plugins:delete")
    cli.delete(f"{W}/plugins/{OAI_ID}")
    cli.delete(f"{W}/plugins/langgenius/khong-co")
    cli.get(f"{W}/plugins")

    c.step("skills")
    cli.get(f"{W}/skills")
    # each file goes as a multipart part named files[<its path in the skill folder>]
    imported = cli.post(f"{W}/skills/imports", files=[(f"files[{name}]", (name, text.encode(), "text/markdown"))
                                                      for name, text in skill_zip_files().items()])
    cli.post(f"{W}/skills/imports", json={"files": {}})
    skill = (imported.json() or {}).get("skill_id") or (imported.json() or {}).get("id") if imported.status_code < 300 else None
    skill = skill or NO_ID
    cli.get(f"{W}/skills", params={"keyword": "zu"})
    cli.get(f"{W}/skills/{skill}")
    cli.get(f"{W}/skills/{skill}/versions")
    cli.post(f"{W}/skills/{skill}:publish", json={"version_name": "v1", "publish_note": "đầu tiên"})
    cli.get(f"{W}/skills/{skill}/versions")
    cli.get(f"{W}/skills/{skill}/archive")
    cli.get(f"{W}/skills/{NO_ID}")
    if skill != NO_ID:
        c.request("DELETE", f"/console/api/workspaces/current/skills/{skill}", json={"confirmation_name": "zu-ky-nang"}, expect=None)


def run(c, ctx):
    login_b(c, ctx)
    flowsteps.require_clean(c)
    workspace = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    made: list[str] = []
    token = device(c, ctx)
    cli = Bearer(c, token)
    try:
        public(c, cli)
        rate_limit(c, cli)
        account(c, cli, workspace)
        apps(c, ctx, cli, workspace, made)
        workspace_parts(c, ctx, cli, workspace)
    finally:
        c.step("cleanup")
        for app in made:
            c.delete(f"/console/api/apps/{app}", expect=None)
        if any(p.get("plugin_id") == OAI_ID for p in flowsteps.plugins(c)):
            flowsteps.uninstall(c)
        members = c.get("/console/api/workspaces/current/members").json()["accounts"]
        for m in members:
            if m["email"] == MEMBER:
                c.delete(f"/console/api/workspaces/current/members/{m['id']}", expect=None)
        cli.delete(f"{O}/account/sessions/self")
        cli.get(f"{O}/account")
