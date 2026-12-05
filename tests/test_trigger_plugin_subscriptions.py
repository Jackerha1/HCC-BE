"""Subscriptions of a trigger plugin: made by hand (the endpoint logs what it receives while the builder is open),
with an API key checked by the plugin, or with OAuth through the workspace's own client; edited, verified again and
deleted (the plugin unregisters it). The daemon is stubbed as the parity trigger probe answers."""

import json

import pytest

from apps.plugins.daemon import DaemonError
from apps.triggers import plugin_providers as P
from apps.triggers.models import TriggerSubscription
from core import encryption
from core.errors import ApiError

PROVIDER = "parity/probe_trigger/probe_trigger"
SECRET = {"name": "api_key", "type": "secret-input", "required": True}
ITEM = {
    "plugin_id": "parity/probe_trigger",
    "provider": "probe_trigger",
    "plugin_unique_identifier": "parity/probe_trigger:0.0.1@x",
    "declaration": {
        "identity": {"author": "parity", "name": "probe_trigger", "label": {"en_US": "Trigger probe"}, "icon": "icon.svg"},
        "subscription_schema": [{"name": "webhook_secret", "type": "secret-input"}],
        "subscription_constructor": {
            "parameters": [{"name": "room", "type": "string", "required": True}],
            "credentials_schema": [SECRET],
            "oauth_schema": {
                "client_schema": [{"name": "client_id", "type": "text-input"}, {"name": "client_secret", "type": "secret-input"}],
                "credentials_schema": [{"name": "access_token", "type": "secret-input"}],
            },
        },
        "events": [{"identity": {"name": "message", "label": {"en_US": "New message"}}, "parameters": [], "output_schema": {}}],
    },
}
RESPONSE = ("HTTP/1.1 200 \r\nContent-Type: application/json\r\n\r\n" + '{"ok": true}').encode().hex()


@pytest.fixture
def workspace(make_workspace):
    account, tenant = make_workspace()
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])
    return account, tenant


@pytest.fixture
def plugin(monkeypatch):
    calls = []

    def stream_all(tenant_id, path, payload, **kwargs):
        data = payload["data"]
        calls.append((path, data))
        if path == "dispatch/trigger/validate_credentials":
            if data["credentials"].get("api_key") != "parity-trigger-key":
                detail = {"args": {"traceback": "Traceback ..."}, "error_type": "TriggerProviderCredentialValidationError",
                          "message": "API key is not valid"}
                raise DaemonError("PluginInvokeError", json.dumps(detail))
            return [{"result": True}]
        if path == "dispatch/trigger/subscribe":
            return [{"subscription": {"endpoint": data["endpoint"], "expires_at": -1, "parameters": data["parameters"],
                                      "properties": {"external_id": f"room-{data['parameters'].get('room')}"}}}]
        if path == "dispatch/trigger/unsubscribe":
            return [{"subscription": {"success": True, "message": "removed"}}]
        if path == "dispatch/trigger/dispatch_event":
            return [{"user_id": "", "events": ["message"], "payload": {}, "response": RESPONSE}]
        if path == "dispatch/oauth/get_authorization_url":
            return [{"authorization_url": f"http://consent/?client_id={data['system_credentials']['client_id']}"}]
        if path == "dispatch/oauth/get_credentials":
            return [{"credentials": {"access_token": "token-abc"}, "expires_at": -1}]
        raise AssertionError(path)

    monkeypatch.setattr(P.daemon, "stream_all", stream_all)
    monkeypatch.setattr(P, "item_of", lambda tenant_id, provider_id: ITEM)
    return calls


def test_the_provider_offers_oauth_api_key_and_manual_creation(workspace):
    _, tenant = workspace
    entity = P.provider_entity(tenant.id, ITEM)
    assert entity["name"] == PROVIDER
    assert entity["supported_creation_methods"] == ["OAUTH", "APIKEY", "MANUAL"]
    assert [e["name"] for e in entity["events"]] == ["message"]


def test_a_manual_subscription_logs_what_its_endpoint_receives_and_keeps_only_its_name(workspace, plugin, client):
    account, tenant = workspace
    builder = P.new_builder(tenant.id, account.id, PROVIDER, P.UNAUTHORIZED)
    assert P.builder_entity(builder, ITEM)["endpoint"].endswith(f"/triggers/plugin/{builder['id']}")
    resp = client.post(f"/triggers/plugin/{builder['id']}", data='{"text": "xin chao"}', content_type="application/json")
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    logs = P.builder_logs(builder)
    assert len(logs) == 1 and logs[0]["response"]["status_code"] == 200 and '"xin chao"' in logs[0]["request"]["data"]

    P.update_builder(builder, ITEM, {"name": "Phòng thủ công"})
    row = P.build(tenant.id, account.id, builder, ITEM)
    assert str(row.id) == builder["id"] == row.endpoint_id and row.properties == {}
    assert not any(path == "dispatch/trigger/subscribe" for path, _ in plugin)  # nothing to register by hand
    with pytest.raises(ApiError):
        P.get_builder(tenant.id, builder["id"])  # the builder is gone once built
    assert client.post(f"/triggers/plugin/{row.endpoint_id}", data="{}", content_type="application/json").status_code == 200
    assert client.post("/triggers/plugin/nothing", data="{}", content_type="application/json").status_code == 404


def test_an_api_key_subscription_is_verified_registered_and_verified_again_with_the_stored_key(workspace, plugin):
    account, tenant = workspace
    builder = P.new_builder(tenant.id, account.id, PROVIDER, P.API_KEY)
    with pytest.raises(ApiError) as caught:
        P.verify_builder(tenant.id, account.id, builder, ITEM, {"api_key": "sai-khoa"})
    assert caught.value.message == "API key is not valid"  # the plugin's words, without the traceback
    P.verify_builder(tenant.id, account.id, builder, ITEM, {"api_key": "parity-trigger-key"})
    P.update_builder(builder, ITEM, {"name": "Phòng khóa API", "parameters": {"room": "phong-1"}})
    row = P.build(tenant.id, account.id, builder, ITEM)
    subscribe = next(data for path, data in plugin if path == "dispatch/trigger/subscribe")
    assert subscribe["credentials"] == {"api_key": "parity-trigger-key"} and subscribe["parameters"] == {"room": "phong-1"}
    shown = P.subscription_entity(row, ITEM)
    assert shown["properties"] == {"external_id": "room-phong-1"} and shown["credentials"]["api_key"] != "parity-trigger-key"

    P.verify_subscription(tenant.id, account.id, row, ITEM, {"api_key": P.HIDDEN})
    path, data = plugin[-1]
    assert path == "dispatch/trigger/validate_credentials" and data["credentials"] == {"api_key": "parity-trigger-key"}
    P.update_subscription(row, ITEM, {"name": "Phòng khóa API (sửa)", "parameters": {"room": "phong-2"}})
    row.refresh_from_db()
    assert (row.name, row.parameters) == ("Phòng khóa API (sửa)", {"room": "phong-2"})


def test_an_oauth_subscription_takes_its_token_from_the_callback_and_is_unregistered_when_deleted(
    workspace, plugin, client, settings
):
    account, tenant = workspace
    settings.CONSOLE_WEB_URL = "http://web"
    with pytest.raises(ApiError):
        P.authorize(tenant.id, account.id, PROVIDER, ITEM)  # no OAuth client yet
    P.save_client(tenant.id, ITEM, {"client_id": "parity-app", "client_secret": "s3cret-value"}, True)
    info = P.client_info(tenant.id, PROVIDER, ITEM)
    assert info["configured"] and info["custom_enabled"] and info["params"]["client_secret"] != "s3cret-value"
    P.save_client(tenant.id, ITEM, {"client_id": "parity-app", "client_secret": info["params"]["client_secret"]}, True)
    assert P.client_params(tenant.id, ITEM) == {"client_id": "parity-app", "client_secret": "s3cret-value"}  # a masked secret is kept

    builder, url, context_id = P.authorize(tenant.id, account.id, PROVIDER, ITEM)
    assert url == "http://consent/?client_id=parity-app"
    client.cookies["context_id"] = context_id
    resp = client.get(f"/console/api/oauth/plugin/{PROVIDER}/trigger/callback?code=parity-app-code")  # no console session
    assert resp.status_code == 302 and resp["Location"] == "http://web/oauth-callback"
    builder = P.get_builder(tenant.id, builder["id"])
    assert P.builder_credentials(builder, ITEM) == {"access_token": "token-abc"}

    P.update_builder(builder, ITEM, {"name": "Phòng OAuth", "parameters": {"room": "phong-3"}})
    row = P.build(tenant.id, account.id, builder, ITEM)
    assert row.credential_type == P.OAUTH
    P.delete_subscription(tenant.id, account.id, row, ITEM)
    assert plugin[-1][0] == "dispatch/trigger/unsubscribe"
    assert not TriggerSubscription.objects.exists()
    P.remove_client(tenant.id, ITEM)
    assert P.client_info(tenant.id, PROVIDER, ITEM)["configured"] is False


def test_names_are_unique_per_provider(workspace, plugin):
    account, tenant = workspace
    first = P.new_builder(tenant.id, account.id, PROVIDER, P.UNAUTHORIZED)
    P.update_builder(first, ITEM, {"name": "Phòng"})
    P.build(tenant.id, account.id, first, ITEM)
    second = P.new_builder(tenant.id, account.id, PROVIDER, P.UNAUTHORIZED)
    P.update_builder(second, ITEM, {"name": "Phòng"})
    with pytest.raises(ApiError):
        P.build(tenant.id, account.id, second, ITEM)
