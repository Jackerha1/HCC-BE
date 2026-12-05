"""The console's skill library: an untitled skill named after its display name until named by hand, the Skill Builder
writing a new skill a stage at a time on the model the request names, an agent showing a library skill as published,
the typed name a skill in use needs before it is deleted, the list searched by description, and a card binding a
skill tag."""

import re
from types import SimpleNamespace

import pytest

from apps.agent_apps import service as agents
from apps.agent_apps import soul as souls
from apps.agent_apps.schemas import SkillAssistMessagePayload
from apps.skills import assistant
from apps.skills import service as skills

BASE = "/console/api/workspaces/current/skills"
PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": PROVIDER, "model": "m"}
DRAFT = (
    "---\nname: tra-cuu-gplx\ndescription: Tra cứu hồ sơ cấp đổi GPLX.\nmetadata:\n  display-name: Tra cứu GPLX\n---\n\n"
    "# Tra cứu GPLX\n\n1. Hỏi người dùng đang ở tỉnh nào.\n"
)
PLAN = {
    "reply": "Đã soạn SKILL.md.",
    "suggested_name": "tra-cuu-gplx",
    "suggested_display_name": "Tra cứu GPLX",
    "suggestions": ["Thêm tài liệu", "Hoàn tất", "Đặt tên", "Thừa"],
    "operations": [
        {"operation": "upsert_text", "path": "SKILL.md", "content": DRAFT},
        {"operation": "upsert_text", "path": "references/le-phi.md", "content": "135.000 đồng"},
        {"operation": "upsert_text", "path": "../ngoai.md", "content": "x"},
    ],
}


@pytest.fixture
def ctx(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return SimpleNamespace(account=account, tenant=tenant)


def _skill_md(console, skill_id) -> str:
    files = console.get(f"{BASE}/{skill_id}").json()["files"]
    return next(f["content"] for f in files if f["path"] == "SKILL.md")


def test_an_untitled_skill_takes_its_name_from_its_display_name_until_named_by_hand(ctx, console):
    first, second = console.post(BASE, {}), console.post(BASE, {})
    assert first.status_code == second.status_code == 201
    one, two = first.json(), second.json()
    assert one["display_name"] == "Untitled skill" and one["name_manually_edited"] is False
    assert re.fullmatch(r"untitled-skill-[0-9a-f]{8}", one["name"]) and one["name"] != two["name"]

    renamed = console.patch(f"{BASE}/{one['id']}", {"display_name": "Tra cứu GPLX", "expected_updated_at": one["updated_at"]})
    assert renamed.status_code == 200 and renamed.json()["name"] == "tra-c-u-gplx"
    assert "name: tra-c-u-gplx\n" in _skill_md(console, one["id"])
    # a name typed into SKILL.md does not rename the skill
    text = _skill_md(console, one["id"]).replace("name: tra-c-u-gplx", "name: tra-cuu-gplx")
    edited = console.patch(f"{BASE}/{one['id']}/files", {"operation": "upsert_text", "path": "SKILL.md", "content": text})
    assert edited.status_code == 200 and edited.json()["name"] == "tra-c-u-gplx"
    assert console.patch(f"{BASE}/{one['id']}", {"display_name": "Tra cứu giấy phép lái xe"}).json()["name"] == "tra-c-u-gi-y-ph-p-l-i-xe"

    named = console.post(BASE, {"name": "tu-dat"}).json()
    assert named["name_manually_edited"] is True
    assert console.patch(f"{BASE}/{named['id']}", {"display_name": "Khác"}).json()["name"] == "tu-dat"


def _assist(ctx, skill_id, **fields) -> list[dict]:
    """The builder's events for one message (read from the generator: the HTTP stream runs in a thread of its own,
    which does not see the test's transaction)."""
    item = skills.get_skill(ctx, skill_id)
    return list(assistant._events(ctx, item, SkillAssistMessagePayload.model_validate(fields)))


def test_the_builder_writes_a_new_skill_a_stage_at_a_time(ctx, console, monkeypatch):
    asked = []

    def ask(tenant_id, model, system, history, text):
        asked.append((model, system, history))
        return "Cần mô tả trước.", PLAN

    monkeypatch.setattr(assistant, "_ask", ask)
    created = console.post(BASE, {}).json()
    model = {"provider": MODEL["model_provider"], "model": "m", "model_settings": {"temperature": 0.2}}
    events = _assist(ctx, created["id"], message="Kỹ năng tra cứu GPLX", history=[], attachments=[], model=model, target_path="SKILL.md")
    kinds = [e["event"] for e in events]
    progress, end = ["skill_assistant_progress"] * 2, ["skill_detail_updated", "message_end"]
    middle = ["skill_assistant_reasoning_chunk", "skill_assistant_name_suggestion", "message", "skill_assistant_suggestions"]
    assert kinds == progress + middle + progress + end
    assert asked[0][0] == (MODEL["model_provider"], "m", {"temperature": 0.2}) and "Skill Authoring assistant" in asked[0][1]
    assert events[5]["suggestions"] == ["Thêm tài liệu", "Hoàn tất", "Đặt tên"]
    detail = events[8]["detail"]
    # the scenario stage: only the description, and the names
    assert (detail["display_name"], detail["name"]) == ("Tra cứu GPLX", "tra-c-u-gplx")
    assert detail["description"] == "Tra cứu hồ sơ cấp đổi GPLX." and [f["path"] for f in detail["files"]] == ["SKILL.md"]
    assert events[8]["operations"] == [{"operation": "upsert_text", "path": "SKILL.md"}]
    text = _skill_md(console, created["id"])
    assert "# Untitled skill" in text and "Hỏi người dùng" not in text and "name: tra-c-u-gplx" in text

    item = skills.get_skill(ctx, created["id"])
    assert assistant.stage_of(item) == "workflow"
    history = [{"role": "user", "content": "Kỹ năng tra cứu GPLX"}, {"role": "assistant", "content": "Đã soạn SKILL.md."}]
    _assist(ctx, created["id"], message="Viết các bước", history=history, model=model)
    assert asked[1][2] == [("user", "Kỹ năng tra cứu GPLX"), ("assistant", "Đã soạn SKILL.md.")]
    text = _skill_md(console, created["id"])
    assert "Hỏi người dùng" in text and "description: Tra cứu hồ sơ cấp đổi GPLX." in text and "name: tra-c-u-gplx" in text
    item.refresh_from_db()
    assert assistant.stage_of(item) == "resources"
    _assist(ctx, created["id"], message="Thêm lệ phí", model=model)
    paths = [f["path"] for f in console.get(f"{BASE}/{created['id']}").json()["files"]]
    assert paths == ["SKILL.md", "references", "references/le-phi.md"]  # nothing outside the skill's folders
    item.refresh_from_db()
    assert assistant.stage_of(item) == "finalize"


def test_an_agent_shows_the_published_version_of_a_library_skill(ctx, console):
    agent = agents.create_roster_agent(ctx, name="Trợ lý", description="", soul=souls.default_soul(MODEL))
    created = console.post(BASE, {}).json()
    console.patch(f"{BASE}/{created['id']}", {"display_name": "Tra cứu GPLX"})
    assert console.post(f"{BASE}/{created['id']}/publish", {}).status_code == 200
    published = console.get(f"{BASE}/{created['id']}").json()
    assert published["updated_at"] == published["latest_published_at"]  # up to date
    console.patch(f"{BASE}/{created['id']}", {"display_name": "Tra cứu giấy phép lái xe"})
    url = f"/console/api/workspaces/current/agents/{agent.id}/skills"
    assert console.put(url, {"skill_ids": [created["id"]]}).status_code == 200
    shown = console.get(url).json()["data"][0]
    assert (shown["display_name"], shown["name"]) == ("Tra cứu GPLX", "tra-c-u-gplx")
    refused = console.put(url, {"skill_ids": [created["id"]] + [str(i) for i in range(20)]})
    assert refused.status_code == 400 and refused.json()["code"] == "agent_skill_limit_exceeded"

    # in use: deleting needs the display name typed
    wrong = console.send("delete", f"{BASE}/{created['id']}", {"confirmation_name": "Tra cứu GPLX"})
    assert wrong.status_code == 400
    assert console.send("delete", f"{BASE}/{created['id']}", {"confirmation_name": "Tra cứu giấy phép lái xe"}).status_code == 200


def test_the_list_searches_names_and_descriptions(ctx, console):
    console.post(BASE, {"name": "le-phi", "display_name": "Lệ phí"})
    other = console.post(BASE, {"name": "ho-so"}).json()
    console.patch(f"{BASE}/{other['id']}/files", {"operation": "upsert_text", "path": "SKILL.md",
                                                 "content": "---\nname: ho-so\ndescription: Hồ sơ cấp lại\n---\n"})
    found = console.get(BASE, page=1, limit=20, keyword="cấp lại").json()["data"]
    assert [s["name"] for s in found] == ["ho-so"]
    assert [s["name"] for s in console.get(BASE, page=1, limit=20, keyword="phí").json()["data"]] == ["le-phi"]


def test_a_card_tags_a_skill_with_a_skill_tag(ctx, console):
    skill = console.post(BASE, {"name": "le-phi", "display_name": "Lệ phí"}).json()
    tag = console.post("/console/api/tags", {"name": "GPLX", "type": "skill"}).json()
    bound = console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": skill["id"], "type": "skill"})
    assert bound.status_code == 200
    assert console.get(BASE, page=1, limit=20, tag="GPLX").json()["data"][0]["tags"] == ["GPLX"]
    assert console.get("/console/api/tags", type="skill").json()[0]["binding_count"] == "1"

    console.post("/console/api/tag-bindings/remove", {"tag_ids": [tag["id"]], "target_id": skill["id"], "type": "skill"})
    assert console.get(f"{BASE}/{skill['id']}").json()["tags"] == []
    missing = console.post("/console/api/tag-bindings", {"tag_ids": [tag["id"]], "target_id": tag["id"], "type": "skill"})
    assert missing.status_code == 404 and missing.json()["message"] == "Skill not found"
