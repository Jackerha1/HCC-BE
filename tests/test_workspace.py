"""Members, owner transfer, keys, tokens and tags inside one workspace."""

import re
import uuid

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return account, tenant


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr("core.mail.send", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def test_invite_activate_role_remove(owner, console, other_console, outbox):
    account, tenant = owner
    invited = console.post(
        "/console/api/workspaces/current/members/invite-email", {"emails": ["new@example.com"], "role": "normal", "language": "vi-VN"}
    )
    assert invited.status_code == 201
    result = invited.json()["invitation_results"][0]
    assert result["status"] == "success" and result["url"].startswith("/activate?email=new%40example.com&token=")
    assert "Lời mời" in outbox[-1][1]
    token = result["url"].split("token=")[1]
    check = other_console.get("/console/api/activate/check", email="new@example.com", token=token).json()
    assert check["is_valid"] and check["data"]["account_status"] == "pending"
    assert other_console.post(
        "/console/api/activate",
        {"email": "new@example.com", "token": token, "name": "New", "interface_language": "en-US", "timezone": "UTC"},
    ).json() == {"result": "success"}
    members = {m["email"]: m for m in console.get("/console/api/workspaces/current/members").json()["accounts"]}
    assert members["new@example.com"]["status"] == "active"
    member_id = members["new@example.com"]["id"]
    assert console.put(f"/console/api/workspaces/current/members/{member_id}/update-role", {"role": "editor"}).json() == {
        "result": "success"
    }
    removed = console.delete(f"/console/api/workspaces/current/members/{member_id}").json()
    assert removed == {"result": "success", "tenant_id": str(tenant.id)}


def test_invited_first_sign_in_sets_the_password(owner, console, other_console, outbox):
    import base64

    def sign_in(client, password, token=None):
        body = {"email": "joiner@example.com", "password": base64.b64encode(password.encode()).decode(), "remember_me": True}
        if token:
            body["invite_token"] = token
        return client.client.post("/console/api/login", body, content_type="application/json")

    invited = console.post(
        "/console/api/workspaces/current/members/invite-email", {"emails": ["joiner@example.com"], "role": "editor", "language": "en-US"}
    )
    token = invited.json()["invitation_results"][0]["url"].split("token=")[1]
    # without the invitation, or with a token that is not an invitation, there is no password to sign in with
    assert sign_in(other_console, "Joiner-2026").status_code == 401
    assert sign_in(other_console, "Joiner-2026", token="not-an-invitation").status_code == 401
    # a password that breaks the rule is not taken
    assert sign_in(other_console, "12345678", token=token).status_code == 401
    # the first sign-in with the invitation chooses the password; the invitation stays valid for the settings step
    assert sign_in(other_console, "Joiner-2026", token=token).status_code == 200
    check = other_console.get("/console/api/activate/check", token=token).json()
    assert check["is_valid"] and check["data"]["email"] == "joiner@example.com"
    activated = other_console.post(
        "/console/api/activate", {"token": token, "name": "Joiner", "interface_language": "vi-VN", "timezone": "Asia/Ho_Chi_Minh"}
    )
    assert activated.json() == {"result": "success"}
    assert other_console.get("/console/api/activate/check", token=token).json() == {"is_valid": False}
    # from now on the chosen password is the account's, and a later invitation token does not replace it
    assert sign_in(other_console, "Joiner-2026").status_code == 200
    assert sign_in(other_console, "Another-2026", token=token).status_code == 401


def test_owner_transfer_with_mailed_code(owner, console, outbox):
    from apps.accounts.services import create_account
    from apps.workspaces.models import TenantAccountJoin
    from apps.workspaces.services import add_member

    account, tenant = owner
    other = create_account("next@example.com", "Next Owner")
    add_member(tenant.id, other.id, "admin")
    token = console.post("/console/api/workspaces/current/members/send-owner-transfer-confirm-email", {}).json()["data"]
    code = re.search(r"\b(\d{6})\b", outbox[-1][2]).group(1)
    checked = console.post("/console/api/workspaces/current/members/owner-transfer-check", {"code": code, "token": token}).json()
    done = console.post(f"/console/api/workspaces/current/members/{other.id}/owner-transfer", {"token": checked["token"]})
    assert done.json() == {"result": "success"}
    roles = dict(TenantAccountJoin.objects.filter(tenant_id=tenant.id).values_list("account_id", "role"))
    assert roles == {other.id: "owner", account.id: "admin"}


def test_owner_transfer_check_locks_after_failures(owner, console):
    token = console.post("/console/api/workspaces/current/members/send-owner-transfer-confirm-email", {}).json()["data"]
    for _ in range(6):
        assert (
            console.post("/console/api/workspaces/current/members/owner-transfer-check", {"code": "000000", "token": token}).status_code
            == 400
        )
    locked = console.post("/console/api/workspaces/current/members/owner-transfer-check", {"code": "000000", "token": token})
    assert locked.status_code == 429 and locked.json()["code"] == "owner_transfer_limit"


def test_app_and_dataset_keys(owner, console):
    from apps.applications.models import App
    from apps.datasets.models import Dataset

    account, tenant = owner
    app = App.objects.create(tenant_id=tenant.id, name="App", mode="chat", enable_site=True, enable_api=True)
    dataset = Dataset.objects.create(tenant_id=tenant.id, name="KB", created_by=account.id)
    key = console.post(f"/console/api/apps/{app.id}/api-keys").json()
    assert re.fullmatch(r"app-[A-Za-z0-9]{24}", key["token"])
    ds_key = console.post(f"/console/api/datasets/{dataset.id}/api-keys").json()
    assert re.fullmatch(r"ds-[A-Za-z0-9]{24}", ds_key["token"]) and ds_key["dataset_ids"] == [str(dataset.id)]
    listed = console.get(f"/console/api/datasets/{dataset.id}/api-keys").json()["data"][0]["token"]
    assert listed == f"{ds_key['token'][:5]}...{ds_key['token'][-4:]}"
    assert console.delete(f"/console/api/datasets/{dataset.id}/api-keys/{ds_key['id']}").status_code == 204
    assert console.get(f"/console/api/datasets/{dataset.id}/api-keys").json() == {"data": []}


def test_workspace_knowledge_key_for_chosen_knowledge_bases(owner, console, client):
    from apps.datasets.models import Dataset
    from apps.workspaces.models import ApiToken

    account, tenant = owner
    chosen, other, gone = (Dataset.objects.create(tenant_id=tenant.id, name=n, created_by=account.id) for n in ("A", "B", "C"))
    every = console.post("/console/api/datasets/api-keys").json()
    some = console.post("/console/api/datasets/api-keys", {"dataset_ids": [str(chosen.id)], "knowledge_space_ids": []}).json()
    assert every["dataset_ids"] == [] and some["dataset_ids"] == [str(chosen.id)]
    assert re.fullmatch(r"dataset-[A-Za-z0-9]{24}", some["token"])
    listed = console.get("/console/api/datasets/api-keys").json()["data"]
    assert [k["dataset_ids"] for k in listed] == [[], [str(chosen.id)]]
    unknown = console.post("/console/api/datasets/api-keys", {"dataset_ids": [str(uuid.uuid4())]})
    assert unknown.status_code == 404 and ApiToken.objects.filter(type="dataset").count() == 2

    def service(token, path=""):
        return client.get(f"/v1/datasets{path}", HTTP_AUTHORIZATION=f"Bearer {token}")

    assert {d["id"] for d in service(every["token"]).json()["data"]} == {str(chosen.id), str(other.id), str(gone.id)}
    assert [d["id"] for d in service(some["token"]).json()["data"]] == [str(chosen.id)]
    assert service(some["token"], f"/{chosen.id}").status_code == 200
    assert service(some["token"], f"/{other.id}").status_code == 404

    # a key made for one knowledge base alone does not outlive it (it would open every knowledge base)
    alone = console.post("/console/api/datasets/api-keys", {"dataset_ids": [str(gone.id)]}).json()
    both = console.post("/console/api/datasets/api-keys", {"dataset_ids": [str(gone.id), str(chosen.id)]}).json()
    assert console.delete(f"/console/api/datasets/{gone.id}").status_code == 204
    left = {k["id"]: k["dataset_ids"] for k in console.get("/console/api/datasets/api-keys").json()["data"]}
    assert alone["id"] not in left and left[both["id"]] == [str(chosen.id)]
    assert service(alone["token"]).status_code == 401


def test_personal_access_token_lifecycle(owner, console):
    created = console.post("/console/api/account/personal-access-tokens", {"name": "ci", "expiration": "30_days"}).json()
    assert re.fullmatch(r"dpat_[0-9a-f]{32}_[A-Za-z0-9_-]{43}", created["secret"])
    assert created["secret"].split("_")[1] == created["id"].replace("-", "")
    assert created["secret_last_four"] == created["secret"][-4:]
    conflict = console.patch(f"/console/api/account/personal-access-tokens/{created['id']}", {"name": "x", "version": 5})
    assert conflict.status_code == 409
    updated = console.patch(f"/console/api/account/personal-access-tokens/{created['id']}", {"name": "renamed", "version": 1}).json()
    assert updated["token"]["version"] == 2 and updated["token"]["name"] == "renamed"
    assert console.delete(f"/console/api/account/personal-access-tokens/{created['id']}").status_code == 204
    assert console.get(f"/console/api/account/personal-access-tokens/{created['id']}").status_code == 404
    assert console.delete(f"/console/api/account/personal-access-tokens/{created['id']}").status_code == 204


def test_resource_token_relations(owner, console):
    from apps.applications.models import App

    account, tenant = owner
    app = App.objects.create(tenant_id=tenant.id, name="App", mode="chat", enable_site=True, enable_api=True)
    created = console.post("/console/api/resource-access-tokens", {"name": "t", "resources": [{"type": "app", "id": str(app.id)}]}).json()
    assert re.fullmatch(r"sk-[0-9a-f-]{36}", created["token"])
    row = created["data"][0]
    assert row["masked_token"] == f"{created['token'][:8]}...{created['token'][-4:]}"
    assert console.get("/console/api/resource-access-tokens").json()["data"][0]["token"] is None
    assert console.delete(f"/console/api/resource-access-tokens/{row['token_id']}/relations/{row['relation_id']}").status_code == 204
    assert console.get("/console/api/resource-access-tokens").json()["total"] == 0


def test_tags(owner, console):
    from apps.applications.models import App

    account, tenant = owner
    app = App.objects.create(tenant_id=tenant.id, name="App", mode="chat", enable_site=True, enable_api=True)
    tag = console.post("/console/api/tags", {"name": "alpha", "type": "app"}).json()
    assert tag["binding_count"] == "0"
    assert console.post("/console/api/tags", {"name": "alpha", "type": "app"}).json()["message"] == "Tag name already exists"
    console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": str(app.id), "type": "app"})
    console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": str(app.id), "type": "app"})
    assert console.get("/console/api/tags", type="app").json()[0]["binding_count"] == "1"
    console.post("/console/api/tag-bindings/remove", {"tag_ids": [tag["id"]], "target_id": str(app.id), "type": "app"})
    assert console.get("/console/api/tags", type="app").json()[0]["binding_count"] == "0"
    assert console.delete(f"/console/api/tags/{tag['id']}").status_code == 204


def test_unknown_route_and_method(client):
    missing = client.get("/console/api/no-such-route")
    assert missing.status_code == 404 and missing["Content-Type"].startswith("text/html")
    wrong = client.post("/console/api/ping")
    assert wrong.status_code == 405 and wrong["Allow"] == "GET, OPTIONS, HEAD"
