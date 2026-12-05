"""Editing a Custom Endpoint (API-based extension): the console shows the key masked and sends it back unchanged; the
backend then keeps the stored key and pings with it. A new key replaces it; a failing ping keeps the dialog's error."""

import pytest

from apps.extensions import client as ext_client
from apps.extensions.models import APIBasedExtension
from core import encryption

KEY = "parity-ext-key"
LIST = "/console/api/api-based-extension"


@pytest.fixture
def pings(make_workspace, console, monkeypatch):
    account, tenant = make_workspace()
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])
    console.login(account.email)
    seen: list[tuple[str, str]] = []

    def ping(endpoint, api_key):
        seen.append((endpoint, api_key))
        if endpoint.endswith("-bad"):
            raise ext_client.ExtensionError("{'result': 'not pong'}")

    monkeypatch.setattr(ext_client, "ping", ping)
    return seen


def test_the_masked_key_sent_back_keeps_the_stored_one(console, pings):
    resp = console.post(LIST, {"name": "Kiểm duyệt ngoài", "api_endpoint": "http://x/extension-bad", "api_key": KEY})
    assert resp.status_code == 400 and resp.json()["message"] == "connection error: {'result': 'not pong'}"

    made = console.post(LIST, {"name": "Kiểm duyệt ngoài", "api_endpoint": "http://x/extension", "api_key": KEY})
    assert made.status_code == 201
    shown = made.json()
    assert shown["api_key"] == "par******key"

    edited = console.post(
        f"{LIST}/{shown['id']}",
        {"name": "Kiểm duyệt ngoài (sửa)", "api_endpoint": shown["api_endpoint"], "api_key": shown["api_key"]},
    )
    assert edited.status_code == 200 and edited.json()["name"] == "Kiểm duyệt ngoài (sửa)"
    assert pings[-1] == ("http://x/extension", KEY)
    row = APIBasedExtension.objects.get(id=shown["id"])
    assert encryption.decrypt(row.tenant_id, row.api_key) == KEY

    console.post(f"{LIST}/{shown['id']}", {"name": "Mới", "api_endpoint": "http://x/extension", "api_key": "khoa-moi-12"})
    row.refresh_from_db()
    assert pings[-1][1] == "khoa-moi-12" and encryption.decrypt(row.tenant_id, row.api_key) == "khoa-moi-12"

    assert console.delete(f"{LIST}/{shown['id']}").status_code == 204
    assert console.get(LIST).json() == []
