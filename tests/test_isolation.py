"""Workspace isolation: with ids of workspace B, a member of workspace A gets exactly what Dify 1.20.0
answered in the recorded flow f-isolation (status, code and message), and lists never show B's rows.
Expected answers are copied from that recording (parity/fixtures/f-isolation, steps a-uses-b-ids)."""

import pytest

pytestmark = pytest.mark.django_db

ZERO = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def two_workspaces(make_workspace, console, other_console):
    from apps.applications.models import App
    from apps.datasets.models import Dataset

    a_account, a_tenant = make_workspace("a@example.com", "Alice")
    b_account, b_tenant = make_workspace("b@example.com", "Bob")
    other_console.login(b_account.email)
    b_app = App.objects.create(tenant_id=b_tenant.id, name="B app", mode="chat", enable_site=True, enable_api=True)
    b_dataset = Dataset.objects.create(tenant_id=b_tenant.id, name="B dataset", created_by=b_account.id)
    a_app = App.objects.create(tenant_id=a_tenant.id, name="A app", mode="chat", enable_site=True, enable_api=True)
    a_dataset = Dataset.objects.create(tenant_id=a_tenant.id, name="A dataset", created_by=a_account.id)
    b = {
        "account": b_account,
        "tenant": b_tenant,
        "app": b_app,
        "dataset": b_dataset,
        "tag": other_console.post("/console/api/tags", {"name": "b-tag", "type": "app"}).json(),
        "file": other_console.upload("/console/api/files/upload", "b.txt", b"tenant b\n").json(),
        "app_key": other_console.post(f"/console/api/apps/{b_app.id}/api-keys").json(),
        "dataset_key": other_console.post(f"/console/api/datasets/{b_dataset.id}/api-keys").json(),
        "pat": other_console.post("/console/api/account/personal-access-tokens", {"name": "b-pat"}).json(),
        "rat": other_console.post(
            "/console/api/resource-access-tokens", {"name": "b-rat", "resources": [{"type": "app", "id": str(b_app.id)}]}
        ).json()["data"][0],
    }
    other_console.post("/console/api/tag-bindings", {"tag_ids": [b["tag"]["id"]], "target_id": str(b_app.id), "type": "app"})
    console.login(a_account.email)
    return {"a_app": a_app, "a_dataset": a_dataset, "a_account": a_account}, b


def expect(resp, status, code=None, message=None):
    assert resp.status_code == status, resp.content
    if code is not None:
        body = resp.json()
        assert (body["code"], body["message"]) == (code, message)


def test_a_cannot_reach_b(two_workspaces, console):
    a, b = two_workspaces
    app, dataset, member = b["app"].id, b["dataset"].id, b["account"].id
    expect(
        console.post("/console/api/workspaces/switch", {"tenant_id": str(b["tenant"].id)}),
        403,
        "account_not_link_tenant",
        "Account not link tenant",
    )
    expect(console.get(f"/console/api/apps/{app}/api-keys"), 404, "not_found", "App not found.")
    expect(console.post(f"/console/api/apps/{app}/api-keys"), 404, "not_found", "App not found.")
    expect(console.delete(f"/console/api/apps/{app}/api-keys/{b['app_key']['id']}"), 404, "not_found", "App not found.")
    expect(console.delete(f"/console/api/apps/{a['a_app'].id}/api-keys/{b['app_key']['id']}"), 404, "not_found", "API key not found")
    expect(console.get(f"/console/api/datasets/{dataset}/api-keys"), 404, "not_found", "Dataset not found.")
    expect(console.post(f"/console/api/datasets/{dataset}/api-keys"), 404, "not_found", "Dataset not found.")
    expect(
        console.delete(f"/console/api/datasets/{a['a_dataset'].id}/api-keys/{b['dataset_key']['id']}"),
        404,
        "not_found",
        "API key not found",
    )
    expect(console.patch(f"/console/api/tags/{b['tag']['id']}", {"name": "taken"}), 404, "not_found", "Tag not found")
    expect(console.delete(f"/console/api/tags/{b['tag']['id']}"), 404, "not_found", "Tag not found")
    # Dify answers success here and binds nothing: the tag is not in the caller's workspace.
    expect(console.post("/console/api/tag-bindings", {"tag_ids": [b["tag"]["id"]], "target_id": str(a["a_app"].id), "type": "app"}), 200)
    expect(
        console.post("/console/api/tag-bindings/remove", {"tag_ids": [b["tag"]["id"]], "target_id": str(app), "type": "app"}),
        404,
        "not_found",
        "App not found",
    )
    expect(console.get(f"/console/api/files/{b['file']['id']}/preview"), 404, "not_found", "File not found")
    expect(console.get("/console/api/account/avatar", avatar=b["file"]["id"]), 404, "not_found", "Avatar file not found")
    expect(
        console.put(f"/console/api/workspaces/current/members/{member}/update-role", {"role": "admin"}),
        404,
        "member_not_found",
        "Member not in tenant.",
    )
    expect(console.delete(f"/console/api/workspaces/current/members/{member}"), 404, "member_not_found", "Member not in tenant.")
    expect(
        console.post(f"/console/api/workspaces/current/members/{member}/owner-transfer", {"token": ZERO}),
        400,
        "invalid_or_expired_token",
        "The token is invalid or has expired.",
    )
    pat = b["pat"]["id"]
    expect(console.get(f"/console/api/account/personal-access-tokens/{pat}"), 404, "not_found", "Personal access token not found.")
    expect(
        console.patch(f"/console/api/account/personal-access-tokens/{pat}", {"name": "x", "version": 1}),
        404,
        "not_found",
        "Personal access token not found.",
    )
    expect(console.delete(f"/console/api/account/personal-access-tokens/{pat}"), 404, "not_found", "Personal access token not found.")
    expect(
        console.post("/console/api/resource-access-tokens", {"name": "x", "resources": [{"type": "app", "id": str(app)}]}),
        404,
        "not_found",
        "App not found.",
    )
    expect(
        console.post("/console/api/resource-access-tokens", {"name": "x", "resources": [{"type": "knowledge", "id": str(dataset)}]}),
        404,
        "not_found",
        "Knowledge base not found.",
    )
    rat = b["rat"]
    expect(
        console.patch(
            f"/console/api/resource-access-tokens/{rat['token_id']}",
            {"name": "x", "resources": [{"type": "app", "id": str(a["a_app"].id)}]},
        ),
        404,
        "not_found",
        "Resource access token not found.",
    )
    expect(
        console.delete(f"/console/api/resource-access-tokens/{rat['token_id']}/relations/{rat['relation_id']}"),
        404,
        "not_found",
        "Resource access token not found.",
    )


def test_lists_hold_only_own_rows(two_workspaces, console, other_console):
    a, b = two_workspaces
    assert [w["name"] for w in console.get("/console/api/workspaces").json()["workspaces"]] == ["Alice's Workspace"]
    assert console.get("/console/api/tags", type="app").json() == []
    assert console.get("/console/api/resource-access-tokens").json()["total"] == 0
    assert console.get("/console/api/account/personal-access-tokens").json()["total"] == 0
    resources = console.get("/console/api/account/personal-access-token-resources").json()["data"]
    assert {r["display_name"] for r in resources} == {"A app", "A dataset"}
    assert [m["email"] for m in console.get("/console/api/workspaces/current/members").json()["accounts"]] == ["a@example.com"]
    # B's rows are still all there after A's attempts.
    test_a_cannot_reach_b(two_workspaces, console)
    assert other_console.get("/console/api/tags", type="app").json()[0]["binding_count"] == "1"
    assert len(other_console.get(f"/console/api/apps/{b['app'].id}/api-keys").json()["data"]) == 1
    assert other_console.get(f"/console/api/account/personal-access-tokens/{b['pat']['id']}").status_code == 200
    assert other_console.get("/console/api/resource-access-tokens").json()["total"] == 1
    assert other_console.get(f"/console/api/files/{b['file']['id']}/preview").json() == {"content": "tenant b\n"}
