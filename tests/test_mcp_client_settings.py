"""The OAuth client of an MCP server: registered dynamically by default, or given by the user (the server is stubbed)."""

from types import SimpleNamespace

import pytest

from apps.tools import mcp_client
from apps.tools import mcp_providers as M
from core import kv

BASE = {"server_url": "http://mcp.example/mcp", "name": "MCP", "server_identifier": "mcp-x", "icon": "🔗", "icon_type": "emoji",
        "icon_background": "#EEF3FB", "identity_mode": "off", "configuration": {"timeout": 30, "sse_read_timeout": 300}}
GIVEN = {"client_id": "my-app", "client_secret": "s3cret"}


@pytest.fixture
def ctx(make_workspace, monkeypatch):
    account, tenant = make_workspace()

    def refuse(*args, **kwargs):
        raise mcp_client.McpError("unauthorized")

    monkeypatch.setattr(mcp_client, "list_tools", refuse)
    return SimpleNamespace(tenant=tenant, account=account)


def test_a_given_client_is_kept_masked_and_its_secret_survives_a_masked_save(ctx):
    row = M.add(ctx, {**BASE, "is_dynamic_registration": False, "authentication": GIVEN})
    shown = M.entity(row, "me")
    assert shown["is_dynamic_registration"] is False
    assert shown["authentication"]["client_id"] != "my-app" and shown["authentication"]["client_secret"] is None
    M.update(ctx, {**BASE, "provider_id": str(row.id), "is_dynamic_registration": False,
                   "authentication": {"client_id": shown["authentication"]["client_id"], "client_secret": "[__HIDDEN__]"}})
    row.refresh_from_db()
    assert M.credentials_of(row)["client_id"] == "my-app" and M.credentials_of(row)["client_secret"] == "s3cret"


def test_turning_dynamic_registration_back_on_forgets_the_given_client(ctx):
    row = M.add(ctx, {**BASE, "is_dynamic_registration": False, "authentication": GIVEN})
    M.update(ctx, {**BASE, "provider_id": str(row.id), "is_dynamic_registration": True,
                   "authentication": {"client_id": "", "client_secret": ""}})
    row.refresh_from_db()
    assert "client_id" not in M.credentials_of(row)
    assert M.entity(row, "me")["is_dynamic_registration"] is True


def test_a_dynamic_server_keeps_no_client_until_it_registers(ctx):
    row = M.add(ctx, {**BASE, "is_dynamic_registration": True, "authentication": {"client_id": "", "client_secret": ""}})
    assert M.credentials_of(row) == {}
    assert M.entity(row, "me")["is_dynamic_registration"] is True


def test_the_callback_sends_the_given_clients_secret_with_the_code(ctx, monkeypatch):
    row = M.add(ctx, {**BASE, "is_dynamic_registration": False, "authentication": GIVEN})
    sent = {}

    def exchange(server, client_id, code, verifier, redirect_uri, client_secret=None):
        sent.update(client_id=client_id, client_secret=client_secret)
        return {"access_token": "tok", "token_type": "Bearer"}

    monkeypatch.setattr(mcp_client, "exchange_code", exchange)
    kv.set_json("mcp_oauth_state:st", {"provider_id": str(row.id), "tenant_id": str(row.tenant_id), "verifier": "v",
                                        "server": {"token_endpoint": "http://mcp.example/token"}, "client_id": "my-app"}, 60)
    M.callback("code-1", "st")
    row.refresh_from_db()
    assert sent == {"client_id": "my-app", "client_secret": "s3cret"}
    assert row.authed and M.credentials_of(row)["access_token"] == "tok"
