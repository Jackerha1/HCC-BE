"""The snippet library on the console: a snippet made with an empty graph, its tags of type `snippet` listed on its card
and used as a filter, the search matching the name or the description, and a deleted snippet taking its bindings
along."""

import pytest

SNIPPETS = "/console/api/workspaces/current/customized-snippets"
EMPTY_GRAPH = {"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}


@pytest.fixture
def signed_in(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return account


def _make(console, name, description=""):
    resp = console.post(SNIPPETS, {"name": name, "description": description, "graph": EMPTY_GRAPH})
    assert resp.status_code == 201
    return resp.json()["id"]


def _names(console, **query):
    return [s["name"] for s in console.get(SNIPPETS, **{"page": 1, "limit": 30, **query}).json()["data"]]


def test_a_card_shows_its_snippet_tags_and_the_list_filters_by_them(signed_in, console):
    checked = _make(console, "Kiểm tra hồ sơ GPLX", "Đoạn kiểm tra hồ sơ GPLX")
    fee = _make(console, "Tra cứu lệ phí")
    tag = console.post("/console/api/tags", {"name": "Giao thông", "type": "snippet"}).json()

    assert console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": fee, "type": "snippet"}).status_code == 200
    assert console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": checked, "type": "snippet"}).status_code == 200
    rows = {s["name"]: s for s in console.get(SNIPPETS, page=1, limit=30).json()["data"]}
    assert rows["Tra cứu lệ phí"]["tags"] == [{"id": tag["id"], "name": "Giao thông", "type": "snippet"}]

    console.post("/console/api/tag-bindings/remove", {"tag_ids": [tag["id"]], "target_id": fee, "type": "snippet"})
    assert _names(console, tag_ids=tag["id"]) == ["Kiểm tra hồ sơ GPLX"]
    assert _names(console, tag_ids="not-a-uuid") == []
    tags = console.get("/console/api/tags", type="snippet").json()
    assert [(t["name"], str(t["binding_count"])) for t in tags] == [("Giao thông", "1")]

    assert console.delete(f"{SNIPPETS}/{checked}").status_code == 204
    assert str(console.get("/console/api/tags", type="snippet").json()[0]["binding_count"]) == "0"


def test_the_search_matches_the_name_or_the_description(signed_in, console):
    _make(console, "Kiểm tra hồ sơ GPLX", "Đoạn kiểm tra hồ sơ GPLX")
    _make(console, "Tra cứu lệ phí")
    _make(console, "Hồ sơ nhập từ file", "Dùng khi tra cứu hồ sơ")

    assert _names(console, keyword="tra cứu") == ["Hồ sơ nhập từ file", "Tra cứu lệ phí"]
    assert _names(console, keyword="đoạn kiểm") == ["Kiểm tra hồ sơ GPLX"]
    assert _names(console, keyword="tra cứu", creators=str(signed_in.id)) == ["Hồ sơ nhập từ file", "Tra cứu lệ phí"]
