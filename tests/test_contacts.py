"""The Contacts page of human input: the workspace's members listed beside its external contacts, filtered by group and
searched by name or email, an external contact's email unique in the workspace, its uploaded avatar shown through a
signed file URL, members kept out of the remove action, and the whole directory closed to members who are not admins."""

from types import SimpleNamespace

import pytest

from tests.conftest import PASSWORD

BASE = "/console/api/workspaces/current/human-input/v2/contacts"


@pytest.fixture
def ctx(make_workspace, console):
    account, tenant = make_workspace(name="Admin")
    console.login(account.email)
    return SimpleNamespace(account=account, tenant=tenant)


def _list(console, **query):
    return console.get(BASE, **{"page": 1, "limit": 20, **query}).json()


def test_the_directory_lists_members_and_external_contacts(ctx, console):
    added = console.post(f"{BASE}/external", {"name": "Nguyễn Văn Bình", "email": "binh@example.com"})
    assert added.status_code == 200
    contact = added.json()["contact"]
    assert contact["type"] == "external" and contact["avatar_url"] == ""

    everyone = _list(console)
    assert everyone["total"] == 2 and [c["type"] for c in everyone["data"]] == ["workspace", "external"]
    member = everyone["data"][0]
    assert member["name"] == "Admin" and member["email"] == ctx.account.email
    assert _list(console, group="workspace", limit=1)["total"] == 1
    assert _list(console, group="external", limit=1)["total"] == 1
    # the member keeps the same contact id each time
    assert _list(console, group="workspace")["data"][0]["id"] == member["id"]

    assert [c["name"] for c in _list(console, keyword="bình")["data"]] == ["Nguyễn Văn Bình"]
    assert [c["name"] for c in _list(console, keyword="BINH@")["data"]] == ["Nguyễn Văn Bình"]
    assert _list(console, keyword="zzz")["total"] == 0

    detail = console.get(f"{BASE}/{member['id']}").json()
    assert detail["contact"]["type"] == "workspace" and detail["im_binding_details"] == []


def test_an_external_contact_has_a_unique_email_and_an_avatar(ctx, console):
    avatar = console.upload("/console/api/files/upload", "avatar.png", b"\x89PNG\r\n\x1a\n", content_type="image/png").json()
    made = console.post(f"{BASE}/external", {"name": "An", "email": "an.nguyen@example.com", "avatar": avatar["id"]}).json()["contact"]
    assert made["avatar_url"].startswith(f"/files/{avatar['id']}/file-preview?timestamp=")

    twin = console.post(f"{BASE}/external", {"name": "Trùng email", "email": " AN.NGUYEN@example.com"})
    assert twin.status_code == 409 and twin.json()["message"] == "An external contact with this email already exists."

    renamed = console.patch(f"{BASE}/external/{made['id']}", {"name": "Nguyễn Văn Bình", "email": "an.nguyen@example.com"}).json()
    assert renamed["contact"]["name"] == "Nguyễn Văn Bình" and renamed["contact"]["avatar_url"].startswith(f"/files/{avatar['id']}/")
    other = console.upload("/console/api/files/upload", "avatar-2.png", b"\x89PNG\r\n\x1a\n", content_type="image/png").json()
    body = {"name": "Nguyễn Văn Bình", "email": "an.nguyen@example.com", "avatar": other["id"]}
    changed = console.patch(f"{BASE}/external/{made['id']}", body)
    assert changed.json()["contact"]["avatar_url"].startswith(f"/files/{other['id']}/")
    cleared = console.patch(f"{BASE}/external/{made['id']}", {"avatar": ""}).json()
    assert cleared["contact"]["avatar_url"] == ""


def test_members_are_not_removed_here_and_removed_contacts_are_gone(ctx, console):
    member = _list(console, group="workspace")["data"][0]
    one = console.post(f"{BASE}/external", {"name": "Cúc", "email": "cuc@example.com"}).json()["contact"]
    two = console.post(f"{BASE}/external", {"name": "Dũng", "email": "dung@example.com"}).json()["contact"]

    refused = console.post(f"{BASE}/remove", {"contact_ids": [member["id"], one["id"]]})
    assert refused.status_code == 400 and "member management" in refused.json()["message"]
    assert _list(console, group="external")["total"] == 2

    assert console.post(f"{BASE}/remove", {"contact_ids": [one["id"], two["id"]]}).status_code == 200
    assert _list(console, group="external")["total"] == 0
    assert console.get(f"{BASE}/{one['id']}").status_code == 404


def test_only_admins_and_owners_open_the_directory(ctx, console):
    from apps.accounts.services import create_account
    from apps.workspaces.services import add_member

    editor = create_account("editor@example.com", "Editor", password=PASSWORD)
    add_member(ctx.tenant.id, editor.id, "editor")
    console.login(editor.email)
    console.post("/console/api/workspaces/switch", {"tenant_id": str(ctx.tenant.id)})
    assert console.get(BASE, page=1, limit=20).status_code == 403
    assert console.post(f"{BASE}/external", {"name": "X", "email": "x@example.com"}).status_code == 403
