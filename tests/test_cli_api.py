"""The CLI API `/openapi/v1` with a bearer token: apps, settings, environment variables, versions and workspace lists
answer in the CLI's shapes (flow zu)."""

import pytest

from apps.openapi import device
from apps.openapi.views import catalog_hash


@pytest.fixture
def cli(client, make_workspace):
    account, tenant = make_workspace()
    token, _ = device.issue_token(account, "difyctl", "test")
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token}", "HTTP_X_DIFY_CATALOG": catalog_hash()}

    class Cli:
        workspace = str(tenant.id)

        def call(self, method, path, data=None, **extra):
            send = getattr(client, method.lower())
            kwargs = {"content_type": "application/json"} if data is not None else {}
            if method == "GET":
                return send(f"/openapi/v1{path}", data or {}, **headers, **extra)
            return send(f"/openapi/v1{path}", data if data is not None else None, **kwargs, **headers, **extra)

    return Cli()


@pytest.mark.django_db
def test_a_workflow_app_through_the_cli(cli):
    W = f"/workspaces/{cli.workspace}"
    assert cli.call("POST", f"{W}/apps/workflow", {}).status_code == 422
    made = cli.call("POST", f"{W}/apps/workflow", {"name": "CLI app", "icon": "🧪", "icon_type": "emoji"})
    assert made.status_code == 201
    app_id = made.json()["app_id"]
    A = f"/apps/{app_id}"

    listed = cli.call("GET", "/apps", {"workspace_id": cli.workspace}).json()
    assert [a["id"] for a in listed["data"]] == [app_id] and listed["total"] == 1
    assert cli.call("GET", "/apps").json()["message"] == "workspace not found"

    described = cli.call("GET", A, {"fields": "info"}).json()
    assert described["info"]["mode"] == "workflow" and described["parameters"] is None
    assert cli.call("GET", f"{A}/app-info/advanced-chat").json()["code"] == "app_mode_mismatch"
    assert cli.call("PATCH", f"{A}/app-info/workflow", {"name": "Đổi tên"}).json()["name"] == "Đổi tên"
    assert cli.call("PATCH", f"{A}/webapp/workflow", {"default_language": "khong-co"}).status_code == 422
    assert cli.call("PATCH", f"{A}/service-api", {"enabled": False}).json()["enabled"] is False
    assert cli.call("GET", f"{A}/webapp-access").status_code == 403

    env_id = "11111111-aaaa-4bbb-8ccc-000000000001"
    before = cli.call("GET", f"{A}/dsl").json()["draft_hash"]
    assert cli.call("PUT", f"{A}/env/{env_id}", {"name": "VUNG", "value": "HN", "value_type": "string"}).json() == {"result": "success"}
    after = cli.call("GET", f"{A}/dsl").json()["draft_hash"]
    assert before and after != before  # the CLI hash covers environment variables, the console graph hash does not
    assert cli.call("PUT", f"{A}/env/{env_id}", {"name": "SO", "value": "1", "value_type": "number"}).json()["message"] == \
        "invalid number value 1"
    assert [e["name"] for e in cli.call("GET", f"{A}/env").json()["data"]] == ["VUNG"]
    assert cli.call("DELETE", f"{A}/env/{env_id}").json() == {"result": "success"}
    assert cli.call("DELETE", f"{A}/env/{env_id}").json()["code"] == "env_variable_not_found"

    assert cli.call("GET", f"{A}/release:check").json()["changes"]["published"] is False
    unserved = cli.call("GET", A).json()
    assert unserved["input_schema"]["properties"] == {} and set(unserved["parameters"]) == {
        "opening_statement", "suggested_questions", "user_input_form", "file_upload", "system_parameters"}
    published = cli.call("POST", f"{A}:publish", {"marked_name": "v1"}).json()
    served = cli.call("GET", A).json()
    assert served["input_schema"]["required"] == ["inputs"] and served["input_schema"]["properties"]["inputs"]["type"] == "object"
    assert served["parameters"]["opening_statement"] is None and "annotation_reply" in served["parameters"]
    assert cli.call("GET", f"{A}/dsl").json()["draft_hash"]
    versions = cli.call("GET", f"{A}/versions").json()
    assert versions["data"][0]["id"] == published["version_id"] and versions["data"][0]["current"] is True
    assert cli.call("POST", f"{A}/versions/{published['version_id']}:restore").json()["result"] == "success"
    assert cli.call("GET", f"{A}/runs").json() == {"data": [], "has_more": False, "hints": [], "limit": 20}
    assert "app:" in cli.call("GET", f"{A}/dsl").json()["data"]


@pytest.mark.django_db
def test_workspace_lists_through_the_cli(cli, monkeypatch):
    from apps.tools import providers

    # no plugin daemon in CI: builtin tools only, and a provider name the daemon does not know
    monkeypatch.setattr(providers, "plugin_providers", lambda tenant_id: [])
    monkeypatch.setattr(providers, "plugin_provider", lambda tenant_id, provider: None)
    W = f"/workspaces/{cli.workspace}"
    members = cli.call("GET", f"{W}/members").json()
    assert [m["role"] for m in members["data"]] == ["owner"]
    assert cli.call("POST", f"{W}/members", {"email": "khong-phai-email", "role": "normal"}).status_code == 422
    assert cli.call("PATCH", f"{W}/members/00000000-0000-0000-0000-000000000000", {"role": "admin"}).json()["message"] == \
        "member not found"
    assert cli.call("GET", f"{W}/knowledge-bases").json()["total"] == 0
    tools = cli.call("GET", f"{W}/tools", {"provider_type": "builtin", "query": "time"}).json()
    assert tools["data"] and all(t["provider"] == "time" for t in tools["data"])
    assert cli.call("GET", f"{W}/tool-providers/khong-co").json()["code"] == "provider_not_found"
    assert cli.call("GET", f"{W}/tool-providers/time").json()["provider"] == "time"
    assert cli.call("GET", f"{W}/skills").json()["total"] == 0
    assert cli.call("POST", f"{W}/skills/imports", {"files": {}}).json()["code"] == "skill_package_invalid"


@pytest.mark.django_db
def test_node_types_and_enterprise_only_routes_through_the_cli(cli):
    llm = cli.call("GET", "/node-types/llm").json()
    assert (llm["type"], llm["version"], llm["default_config"]["type"]) == ("llm", "1", "llm")
    start = cli.call("GET", "/node-types/start").json()
    assert start["default_config"] == {} and start["type"] == "start"
    missing = cli.call("GET", "/permitted-external-apps")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"


@pytest.mark.django_db
def test_device_sign_in_is_approved_from_the_console_within_its_limits(console, make_workspace, client, settings):
    from apps.openapi import views

    account, _tenant = make_workspace()
    code = client.post("/openapi/v1/oauth/device/code", {"client_id": "difyctl", "device_label": "laptop"},
                       content_type="application/json").json()
    assert code["verification_uri"].endswith("/device") and code["interval"] == 5
    lookup = client.get("/openapi/v1/oauth/device/lookup", {"user_code": code["user_code"]}).json()
    assert lookup["valid"] is True and lookup["client_id"] == "difyctl"
    assert client.get("/openapi/v1/oauth/device/lookup", {"user_code": "ABCD-3456"}).json()["valid"] is False

    console.login(account.email)
    assert console.post("/openapi/v1/oauth/device/approve", {"user_code": "ABCD-3456"}).json() == {"error": "expired_or_unknown"}
    assert console.post("/openapi/v1/oauth/device/approve", {"user_code": code["user_code"]}).json() == {"status": "approved"}
    assert client.get("/openapi/v1/oauth/device/lookup", {"user_code": code["user_code"]}).json()["valid"] is False

    settings.DEVICE_FLOW_APPROVE_RATE_LIMIT_PER_HOUR = 2  # two approvals made above: the anonymous session is full
    limited = console.post("/openapi/v1/oauth/device/approve", {"user_code": "ABCD-3456"})
    assert limited.status_code == 429 and limited.json()["code"] == "too_many_requests"

    for _ in range(views.LOOKUP_LIMIT - 3):
        client.get("/openapi/v1/oauth/device/lookup", {"user_code": "ABCD-3456"})
    assert client.get("/openapi/v1/oauth/device/lookup", {"user_code": "ABCD-3456"}).status_code == 429


def test_user_codes_avoid_look_alike_characters():
    from apps.openapi import device

    assert set(device.USER_CODE_ALPHABET).isdisjoint("012IOZ") and len(device.USER_CODE_ALPHABET) == 30
