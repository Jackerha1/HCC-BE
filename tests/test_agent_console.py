"""The console's agent pages: the list's filters and sort options, the backing app naming its agent, KnowledgeFS
features (off), the Build chat, which runs the agent on the account's build draft in its debug conversation (the
preview chat stays closed; the run itself is the fake agent backend's, the binding is not asked of the agent backend
here), the log list's filters, order, ratings and read marks, tracing's Save & Enable, a composer save that leaves the
files out (they stay), and the agent's app package with its files and skills."""

import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from django.test import override_settings

from apps.agent_apps import build_chat, service
from apps.agent_apps import config_package as package
from apps.agent_apps import soul as souls
from apps.agent_apps.models import Agent
from apps.applications.models import Message
from apps.files.services import save_upload
from core.timefmt import utcnow

MODEL = {
    "plugin_id": "langgenius/openai_api_compatible",
    "model_provider": "langgenius/openai_api_compatible/openai_api_compatible",
    "model": "gemma",
}
LIST = "/console/api/agent"


@pytest.fixture
def ctx(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return SimpleNamespace(account=account, tenant=tenant)


def _agent(ctx, name):
    return service.create_roster_agent(ctx, name=name, description="", soul=souls.default_soul(MODEL))


def _names(console, **params):
    answer = console.get(LIST, page=1, limit=30, **params)
    assert answer.status_code == 200
    return [a["name"] for a in answer.json()["data"]]


def test_the_list_sorts_and_filters_by_publication(ctx, console):
    first, second = _agent(ctx, "Thứ nhất"), _agent(ctx, "Thứ hai")
    service.save_shared_draft(first, service.current_soul(first), ctx.account.id)
    service.publish(first, ctx.account.id)
    Agent.objects.filter(id=second.id).update(updated_at=utcnow())  # modified last
    assert _names(console, sort_by="last_modified") == ["Thứ hai", "Thứ nhất"]
    assert _names(console, sort_by="earliest_created") == ["Thứ nhất", "Thứ hai"]
    assert _names(console, sort_by="recently_created") == ["Thứ hai", "Thứ nhất"]
    assert _names(console, sort_by="last_modified", publication_status="published") == ["Thứ nhất"]
    assert _names(console, sort_by="last_modified", publication_status="drafts") == ["Thứ hai"]
    counts = console.get(LIST, page=1, limit=30).json()["publication_counts"]
    assert counts == {"drafts": 1, "published": 1}


def test_the_backing_app_names_its_agent(ctx, console):
    agent = _agent(ctx, "Trợ lý")
    detail = console.get(f"/console/api/apps/{agent.backing_app_id}").json()
    assert (detail["mode"], detail["bound_agent_id"]) == ("agent", str(agent.id))
    assert "bound_agent_id" not in console.get(f"{LIST}/{agent.id}").json()


def test_knowledge_fs_is_off(ctx, console):
    answer = console.get("/console/api/knowledge-fs/features")
    assert (answer.status_code, answer.json()) == (200, {"enabled": False})


def _send(console, agent, **fields):
    body = {"query": "Thêm vào prompt một dòng", "inputs": {}, "files": [], "parent_message_id": None, "response_mode": "streaming"}
    return console.post(f"{LIST}/{agent.id}/chat-messages", {**body, **fields})


def test_the_preview_chat_stays_closed_and_a_build_message_needs_a_build_draft(ctx, console):
    agent = _agent(ctx, "Trợ lý")
    closed = _send(console, agent, draft_type="draft")
    assert (closed.status_code, closed.json()["code"]) == (403, "agent_preview_unavailable")
    missing = _send(console, agent, draft_type="debug_build")
    assert (missing.status_code, missing.json()["code"]) == (404, "agent_version_not_found_error")


@override_settings(AGENT_BACKEND_USE_FAKE=True)
def test_a_build_message_runs_on_the_build_draft_in_the_debug_conversation(ctx, console, monkeypatch):
    agent = _agent(ctx, "Trợ lý")
    draft = service.checkout_build_draft(agent, ctx.account.id, force=False)
    bound = []
    monkeypatch.setattr(build_chat, "_binding", lambda app, agent, draft: bound.append(draft.id) or SimpleNamespace(session_snapshot=None))
    conversation = service.debug_conversation(agent, ctx.account.id)
    payload = SimpleNamespace(query="Thêm vào prompt một dòng", inputs={}, files=[], conversation_id=str(conversation.id))
    events = list(build_chat.BuildTurn(service.backing_app(agent), agent, ctx.account, payload).events())
    assert [e["event"] for e in events] == ["message", "message_end"]
    assert {e["conversation_id"] for e in events} == {str(conversation.id)} and bound == [draft.id]
    message = Message.objects.get(id=events[0]["message_id"])
    assert (message.from_source, message.from_account_id, message.invoke_from) == ("console", ctx.account.id, "debugger")
    history = console.get(f"{LIST}/{agent.id}/chat-messages", conversation_id=str(conversation.id)).json()["data"]
    assert [m["answer"] for m in history] == ["hello agent"]
    answer = _send(console, agent, draft_type="debug_build", conversation_id=str(conversation.id))
    assert answer.status_code == 200 and answer["Content-Type"].startswith("text/event-stream")
    other = _send(console, agent, draft_type="debug_build", conversation_id="00000000-0000-0000-0000-000000000000")
    assert other.status_code == 404


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for path, body in files.items():
            archive.writestr(path, body)
    return buf.getvalue()


def test_the_log_list_filters_by_time_source_and_keyword_and_sorts(ctx, console):
    from datetime import datetime
    from decimal import Decimal

    from apps.applications.models import Conversation, MessageFeedback

    agent = _agent(ctx, "Trợ lý")
    app_id = agent.backing_app_id
    made = {}
    times = (("đổi GPLX", "2026-12-01 09:00", "2026-12-02 10:00"), ("cấp lại GPLX", "2026-12-02 09:00", "2026-12-02 09:30"))
    for name, created, updated in times:
        row = Conversation.objects.create(app_id=app_id, mode="agent", name=name, inputs={}, status="normal", from_source="api",
                                          invoke_from="service-api", dialogue_count=1)
        Conversation.objects.filter(id=row.id).update(
            created_at=datetime.fromisoformat(created), updated_at=datetime.fromisoformat(updated)
        )
        made[name] = Message.objects.create(app_id=app_id, conversation_id=row.id, inputs={}, query=f"Hỏi {name}", message=[], answer="Đáp",
                                            message_unit_price=Decimal(0), answer_unit_price=Decimal(0), currency="USD",
                                            from_source="api", invoke_from="service-api")
    logs = f"/console/api/agent/{agent.id}/logs"

    def titles(**params):
        answer = console.get(logs, page=1, limit=25, **params)
        assert answer.status_code == 200
        return [r["title"] for r in answer.json()["data"]]

    assert titles(sort_by="created_at", sort_order="desc") == ["Hỏi cấp lại GPLX", "Hỏi đổi GPLX"]
    assert titles(sort_by="updated_at", sort_order="desc") == ["Hỏi đổi GPLX", "Hỏi cấp lại GPLX"]
    assert titles(sort_by="updated_at", sort_order="asc") == ["Hỏi cấp lại GPLX", "Hỏi đổi GPLX"]
    assert titles(sort_by="created_at", sort_order="desc", start="2026-12-02 00:00", end="2026-12-02 23:59") == ["Hỏi cấp lại GPLX"]
    assert titles(sort_by="created_at", sort_order="desc", start="2026-11-25 00:00", end="2026-11-30 23:59") == []
    assert titles(sort_by="created_at", sort_order="desc", keyword="cấp lại") == ["Hỏi cấp lại GPLX"]
    assert titles(sort_by="created_at", sort_order="desc", sources=f"webapp:{app_id}") == ["Hỏi cấp lại GPLX", "Hỏi đổi GPLX"]
    assert titles(sort_by="created_at", sort_order="desc", sources="workflow:other") == []

    row = console.get(logs, page=1, limit=25, keyword="đổi").json()["data"][0]
    assert row["unread"] is True and row["operation_rate"] is None
    message = made["đổi GPLX"]
    MessageFeedback.objects.create(app_id=app_id, conversation_id=message.conversation_id, message_id=message.id, rating="dislike",
                                   from_source="admin", from_account_id=ctx.account.id)
    opened = console.get(f"{logs}/{message.conversation_id}/messages", page=1, limit=100, sort_by="created_at", sort_order="asc")
    assert opened.status_code == 200 and [m["query"] for m in opened.json()["data"]] == ["Hỏi đổi GPLX"]
    row = console.get(logs, page=1, limit=25, keyword="đổi").json()["data"][0]
    assert row["unread"] is False and row["operation_rate"] == {"like": 0, "dislike": 1} and row["user_rate"] is None


def test_save_and_enable_switches_an_agents_tracing_on(ctx, console, monkeypatch):
    from apps.agent_apps import tracing

    monkeypatch.setattr(tracing, "_verify", lambda provider, config: {})  # the provider is not asked here
    base = f"/console/api/agent/{_agent(ctx, 'Trợ lý').id}"
    langfuse = {"public_key": "pk-lf", "secret_key": "sk-lf", "host": "http://langfuse.test"}
    created = console.post(f"{base}/trace-config", {"tracing_provider": "langfuse", "tracing_config": langfuse, "activate": True})
    assert created.status_code == 201 and created.json()["tracing_provider"] == "langfuse"
    state = console.get(f"{base}/trace").json()
    assert (state["enabled"], state["tracing_provider"]) == (True, "langfuse")
    phoenix = {"api_key": "phoenix-key", "project": "p", "endpoint": "http://phoenix.test"}
    assert console.post(f"{base}/trace-config", {"tracing_provider": "phoenix", "tracing_config": phoenix}).status_code == 201
    assert console.get(f"{base}/trace").json()["tracing_provider"] == "langfuse"  # saved only, not switched to


def test_a_composer_save_without_files_keeps_the_drafts_files(ctx, console):
    agent = _agent(ctx, "Trợ lý")
    upload = save_upload(ctx, "huong-dan.md", "# Hướng dẫn".encode(), "text/markdown")
    package.add_files(package.Target(agent, ctx.account.id), [str(upload.id)])
    soul = service.current_soul(agent)
    soul.pop("config_files")
    soul["prompt"]["system_prompt"] = "Trả lời ngắn gọn."
    payload = {"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}
    assert console.put(f"/console/api/agent/{agent.id}/composer", payload).status_code == 200
    saved = service.current_soul(agent)
    assert saved["prompt"]["system_prompt"] == "Trả lời ngắn gọn."
    assert [f["name"] for f in saved["config_files"]] == ["huong-dan.md"]
    payload["agent_soul"] = {**soul, "config_files": []}  # sent empty, they are removed
    assert console.put(f"/console/api/agent/{agent.id}/composer", payload).status_code == 200
    assert service.current_soul(agent)["config_files"] == []


def test_an_agent_package_carries_files_and_skills_and_imports_as_a_new_draft(ctx, console):
    agent = _agent(ctx, "Trợ lý")
    target = package.Target(agent, ctx.account.id)
    upload = save_upload(ctx, "huong-dan.md", "# Hướng dẫn".encode(), "text/markdown")
    package.add_files(target, [str(upload.id)])
    skill = _zip({"tra-cuu/SKILL.md": b"---\nname: tra-cuu\ndescription: Tra cuu.\n---\nNoi dung"})
    package.add_skill(package.Target(agent, ctx.account.id), "tra-cuu.zip", skill)
    first, _draft, _kind = service.publish(agent, ctx.account.id)
    package.remove_file(package.Target(agent, ctx.account.id), "huong-dan.md")  # the draft moves on; version 1 keeps it

    answer = console.get(f"/console/api/apps/{agent.backing_app_id}/export", include_secret="false", version_id=str(first.id))
    assert answer.status_code == 200 and answer["Content-Disposition"].endswith(".ifpkg")
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert sorted(archive.namelist()) == ["app.yaml", "f_000001.md", "manifest.yaml", "s_000001.zip"]
    assert archive.read("f_000001.md").decode() == "# Hướng dẫn"
    current = zipfile.ZipFile(io.BytesIO(console.get(f"/console/api/apps/{agent.backing_app_id}/export", format="ifpkg").content))
    assert "f_000001.md" not in current.namelist() and "s_000001.zip" in current.namelist()

    from django.core.files.uploadedfile import SimpleUploadedFile

    imported = console.client.post(
        "/console/api/apps/imports", {"file": SimpleUploadedFile("tro-ly.ifpkg", answer.content, "application/zip")}, **console._headers()
    )
    assert imported.status_code == 200, imported.content
    result = imported.json()
    assert (result["status"], result["app_mode"]) == ("completed", "agent")
    new_id = console.get(f"/console/api/apps/{result['app_id']}").json()["bound_agent_id"]
    new = Agent.objects.get(id=new_id)
    assert new.name == "Trợ lý (1)" and new.active_config_is_published is False
    soul = service.current_soul(new)
    assert [f["name"] for f in soul["config_files"]] == ["huong-dan.md"] and [s["name"] for s in soul["config_skills"]] == ["tra-cuu"]
    preview = console.get(f"{LIST}/{new.id}/config/files/huong-dan.md/preview", draft_type="draft").json()
    assert "Hướng dẫn" in json.dumps(preview, ensure_ascii=False)
