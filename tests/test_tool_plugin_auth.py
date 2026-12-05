"""Credentials of plugin tool providers: API keys checked by the plugin, visibility, masked values sent back,
the default credential, the workspace's OAuth client and the OAuth callback (the daemon is stubbed)."""

import pytest

from apps.plugins.daemon import DaemonError
from apps.tools import plugin_auth as A
from apps.tools.models import BuiltinToolProvider
from core import encryption
from core.errors import ApiError

PROVIDER = "parity/probe_auth/auth_probe"
SECRET = {"name": "api_key", "type": "secret-input", "required": True}
ITEM = {
    "plugin_unique_identifier": "parity/probe_auth:0.0.1@x",
    "declaration": {
        "credentials_schema": [SECRET],
        "oauth_schema": {
            "client_schema": [{"name": "client_id", "type": "text-input"}, {"name": "client_secret", "type": "secret-input"}],
            "credentials_schema": [{"name": "access_token", "type": "secret-input"}],
        },
    },
}


@pytest.fixture
def workspace(make_workspace):
    account, tenant = make_workspace()
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])
    return account, tenant


@pytest.fixture
def plugin(monkeypatch):
    """The daemon as the probe plugin answers: only parity-tool-key passes; OAuth gives a token for the code."""
    calls = []

    def stream_all(tenant_id, path, payload, **kwargs):
        calls.append((path, payload["data"]))
        data = payload["data"]
        if path == "dispatch/tool/validate_credentials":
            if data["credentials"].get("api_key") != "parity-tool-key":
                detail = '{"error_type":"ToolProviderCredentialValidationError","message":"API key is not valid"}'
                raise DaemonError("PluginInvokeError", detail)
            return [{"result": True}]
        if path == "dispatch/oauth/get_authorization_url":
            return [{"authorization_url": f"http://consent/?client_id={data['system_credentials']['client_id']}"}]
        if path == "dispatch/oauth/get_credentials":
            return [{"credentials": {"access_token": "token-abc"}, "expires_at": -1}]
        raise AssertionError(path)

    monkeypatch.setattr(A.daemon, "stream_all", stream_all)
    monkeypatch.setattr(A, "plugin_provider", lambda tenant_id, provider: ITEM)
    return calls


def test_a_refused_api_key_answers_the_plugins_error_and_keeps_nothing(workspace, plugin):
    account, tenant = workspace
    with pytest.raises(ApiError) as caught:
        A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name="Khóa sai", values={"api_key": "sai"},
              visibility="all_team_members")
    assert caught.value.status == 400
    assert caught.value.message.startswith("req_id: ") and "PluginInvokeError" in caught.value.message
    assert "API key is not valid" in caught.value.message
    assert not BuiltinToolProvider.objects.exists()


def test_an_api_key_is_kept_sealed_listed_masked_and_the_first_is_default(workspace, plugin):
    account, tenant = workspace
    A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name="Khóa thử", values={"api_key": "parity-tool-key"},
          visibility="only_me")
    row = BuiltinToolProvider.objects.get()
    assert row.is_default and row.visibility == "only_me" and "parity-tool-key" not in row.encrypted_credentials
    listed = A.listed(tenant.id, row, ITEM["declaration"])
    assert listed["credentials"] == {"api_key": "pa***********ey"}
    assert A.plain(tenant.id, row, ITEM["declaration"]) == {"api_key": "parity-tool-key"}


def test_a_credential_only_for_its_owner_is_hidden_from_other_members(workspace, plugin, make_workspace):
    account, tenant = workspace
    A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name="Mine", values={"api_key": "parity-tool-key"},
          visibility="only_me")
    other, _ = make_workspace(email="member@example.com", name="Member")
    assert A.rows(tenant.id, account.id, PROVIDER).count() == 1
    assert A.rows(tenant.id, other.id, PROVIDER).count() == 0
    assert A.rows(tenant.id, "web-app-user", PROVIDER).count() == 0


def test_a_masked_key_sent_back_keeps_the_stored_one_and_a_rename_is_checked(workspace, plugin):
    account, tenant = workspace
    A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name="Một", values={"api_key": "parity-tool-key"},
          visibility="all_team_members")
    A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name="Hai", values={"api_key": "parity-tool-key"},
          visibility="all_team_members")
    one = BuiltinToolProvider.objects.get(name="Một")
    A.update(tenant.id, account.id, PROVIDER, ITEM, one, name="Một (sửa)", values={"api_key": "pa***********ey"})
    one.refresh_from_db()
    assert one.name == "Một (sửa)" and A.plain(tenant.id, one, ITEM["declaration"]) == {"api_key": "parity-tool-key"}
    with pytest.raises(ApiError):
        A.update(tenant.id, account.id, PROVIDER, ITEM, one, name="Hai", values=None)


def test_deleting_the_default_makes_the_oldest_left_the_default(workspace, plugin):
    account, tenant = workspace
    for name in ("A", "B"):
        A.add(tenant.id, account.id, PROVIDER, ITEM, credential_type="api-key", name=name, values={"api_key": "parity-tool-key"},
              visibility="all_team_members")
    A.delete(tenant.id, PROVIDER, BuiltinToolProvider.objects.get(name="A"))
    assert BuiltinToolProvider.objects.get().is_default


def test_oauth_uses_the_workspace_client_and_the_callback_keeps_auth_1(workspace, plugin, settings):
    account, tenant = workspace
    settings.CONSOLE_API_URL = "http://console"
    declaration = ITEM["declaration"]
    with pytest.raises(ApiError):
        A.authorization_url(tenant.id, account.id, PROVIDER, ITEM, "only_me", None)
    A.save_client(tenant.id, PROVIDER, declaration, {"client_id": "parity-app", "client_secret": "s3cret-value"}, True)
    schema = A.client_schema(tenant.id, PROVIDER, declaration)
    assert schema["is_oauth_custom_client_enabled"]
    assert schema["client_params"] == {"client_id": "parity-app", "client_secret": "s3********ue"}
    assert schema["redirect_uri"] == f"http://console/console/api/oauth/plugin/{PROVIDER}/tool/callback"

    url, context_id = A.authorization_url(tenant.id, account.id, PROVIDER, ITEM, "only_me", None)
    assert url == "http://consent/?client_id=parity-app"
    A.finish(A.take_context(context_id), "")
    row = BuiltinToolProvider.objects.get()
    assert (row.name, row.credential_type, row.visibility, row.is_default) == ("AUTH 1", "oauth2", "only_me", True)
    assert A.plain(tenant.id, row, declaration) == {"access_token": "token-abc"}
    with pytest.raises(ApiError):
        A.take_context(context_id)  # a context is used once

    A.remove_client(tenant.id, PROVIDER)
    assert not A.client_schema(tenant.id, PROVIDER, declaration)["is_oauth_custom_client_enabled"]


def test_the_callback_needs_no_console_session_only_the_context_cookie(workspace, plugin, settings, client):
    """The provider sends the browser back without the console's CSRF header: the context cookie is what counts."""
    account, tenant = workspace
    settings.CONSOLE_WEB_URL = "http://web"
    A.save_client(tenant.id, PROVIDER, ITEM["declaration"], {"client_id": "parity-app", "client_secret": "s3cret-value"}, True)
    _, context_id = A.authorization_url(tenant.id, account.id, PROVIDER, ITEM, "all_team_members", None)
    path = f"/console/api/oauth/plugin/{PROVIDER}/tool/callback?code=parity-app-code"
    assert client.get(path).status_code == 403  # no context, no credential
    client.cookies["context_id"] = context_id
    resp = client.get(path)
    assert resp.status_code == 302 and resp["Location"] == "http://web/oauth-callback"
    row = BuiltinToolProvider.objects.get()
    assert (row.name, row.user_id, row.visibility) == ("AUTH 1", account.id, "all_team_members")
