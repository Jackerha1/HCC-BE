"""The OAuth callback of a datasource plugin: reached by the browser coming back from the provider, without the
console's CSRF header; the context cookie names the workspace and account (the daemon is stubbed)."""

import pytest

from apps.datasources import plugin as dp
from apps.datasources.models import DatasourceProvider
from core import encryption

PLUGIN, NAME = "parity/probe_datasource", "datasource_probe"
ITEM = {"plugin_id": PLUGIN, "provider": NAME,
        "declaration": {"oauth_schema": {"credentials_schema": [{"name": "access_token", "type": "secret-input"}]}}}


@pytest.fixture
def workspace(make_workspace, monkeypatch):
    account, tenant = make_workspace()
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])

    def dispatch(tenant_id, user_id, plugin_id, name, path, data, item=None):
        assert path == "oauth/get_credentials"
        return [{"credentials": {"access_token": "tok"}, "expires_at": -1, "metadata": {"name": "Parity workspace", "avatar_url": "a.png"}}]

    monkeypatch.setattr(dp, "provider", lambda tenant_id, plugin_id, name: ITEM)
    monkeypatch.setattr(dp, "client_params", lambda *args, **kwargs: {"client_id": "parity-app"})
    monkeypatch.setattr(dp, "dispatch", dispatch)
    return account, tenant


def test_the_callback_keeps_the_credential_the_plugin_names_without_a_console_session(workspace, client, settings):
    account, tenant = workspace
    settings.CONSOLE_WEB_URL = "http://web"
    context_id = dp.new_context({"user_id": str(account.id), "tenant_id": str(tenant.id), "plugin_id": PLUGIN, "provider": NAME,
                                 "credential_id": None})
    path = f"/console/api/oauth/plugin/{PLUGIN}/{NAME}/datasource/callback?code=parity-app-code"
    assert client.get(path).status_code == 400  # no context
    client.cookies["context_id"] = context_id
    resp = client.get(path)
    assert resp.status_code == 302 and resp["Location"] == "http://web/oauth-callback"
    row = DatasourceProvider.objects.get()
    assert (row.name, row.auth_type, row.avatar_url, row.is_default) == ("Parity workspace", "oauth2", "a.png", True)
