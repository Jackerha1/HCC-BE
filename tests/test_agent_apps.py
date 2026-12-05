"""Agent apps and workspace skills without the agent backend or a model: the roster agent's soul and versions, its
configuration package, the run composition sent to the agent backend, the inner API's guard and note, workspace skill
packages, the unrunnable `agent_v2` node, and the agent backend's tool helpers. The HTTP contracts and the runs themselves
are checked by the parity flows zc-agent-apps, zd-agent-runtime, ze-skills and zf-agent-node."""

import asyncio
import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from django.test import override_settings

from agent_backend import tools as backend_tools
from apps.agent_apps import chat, service
from apps.agent_apps import config_package as package
from apps.agent_apps import soul as souls
from apps.agent_apps.models import AgentConfigDraft, AgentConfigRevision, AgentConfigSnapshot, AgentDebugConversation
from apps.applications.models import App
from apps.skills import service as skills
from apps.workflows.runtime.factory import unrunnable_node_type

MODEL = {
    "plugin_id": "langgenius/openai_api_compatible",
    "model_provider": "langgenius/openai_api_compatible/openai_api_compatible",
    "model": "gemma",
}


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return buf.getvalue()


@pytest.fixture
def ctx(make_workspace):
    account, tenant = make_workspace()
    return SimpleNamespace(account=account, tenant=tenant)


@pytest.fixture
def agent(ctx):
    soul = souls.default_soul(MODEL)
    soul["prompt"]["system_prompt"] = "Bạn là trợ lý hành chính công."
    return service.create_roster_agent(ctx, name="Trợ lý", description="Hỏi đáp thủ tục", soul=soul)


def test_roster_agent_starts_with_a_version_and_a_debug_conversation(agent):
    app = App.objects.get(id=agent.backing_app_id)
    assert (app.mode, app.enable_site, app.enable_api) == ("agent", False, False)
    snapshot = AgentConfigSnapshot.objects.get(id=agent.active_config_snapshot_id)
    assert snapshot.version == 1 and agent.active_config_has_model is True
    assert AgentConfigRevision.objects.get(agent_id=agent.id).operation == "create_version"
    assert AgentDebugConversation.objects.filter(agent_id=agent.id).count() == 1
    assert service.versions(agent) == []  # a new agent has nothing published


def test_a_new_agent_starts_with_the_default_chat_model_else_the_first_usable_one(ctx, monkeypatch):
    from apps.models.models import TenantDefaultModel

    listing = [
        {"provider": "langgenius/openrouter/openrouter", "models": [
            {"model": "openrouter/no-key", "status": "no-permission"},
            {"model": "openrouter/auto", "status": "active"},
            {"model": "google/gemma-4-26b-a4b-it", "status": "active"},
        ]},
        {"provider": "langgenius/openai_api_compatible/openai_api_compatible", "models": [{"model": "gemma", "status": "active"}]},
    ]
    monkeypatch.setattr("apps.models.views.models_by_type", lambda tenant_id, model_type: listing)
    assert souls.workspace_model(ctx.tenant.id) == {
        "plugin_id": "langgenius/openrouter",
        "model_provider": "langgenius/openrouter/openrouter",
        "model": "openrouter/auto",
    }
    TenantDefaultModel.objects.create(tenant_id=ctx.tenant.id, provider_name=MODEL["model_provider"], model_name="gemma", model_type="llm")
    assert souls.workspace_model(ctx.tenant.id) == MODEL


def test_draft_publish_and_restore(ctx, agent):
    soul = service.current_soul(agent)
    soul["prompt"]["system_prompt"] = "Phiên bản 2"
    draft = service.save_shared_draft(agent, soul, ctx.account.id)
    agent.refresh_from_db()
    assert draft.draft_type == "draft" and agent.active_config_is_published is False
    first, _draft, kind = service.publish(agent, ctx.account.id, version_note="v2")
    assert kind == "first" and App.objects.get(id=agent.backing_app_id).enable_api is True
    soul["prompt"]["system_prompt"] = "Phiên bản 3"
    service.save_shared_draft(agent, soul, ctx.account.id)
    second, _draft, kind = service.publish(agent, ctx.account.id)
    assert kind == "update" and [s.id for s in service.versions(agent)] == [first.id, second.id]
    restored = service.restore(agent, first, ctx.account.id)
    assert souls.load(restored.config_snapshot)["prompt"]["system_prompt"] == "Phiên bản 2"
    assert AgentConfigDraft.objects.filter(agent_id=agent.id, draft_type="draft").count() == 1


def test_config_skill_drops_its_top_folder_and_packs_the_same_bytes(ctx, agent):
    upload = _zip({"tra-cuu/SKILL.md": "---\nname: tra-cuu\ndescription: Tra cứu thủ tục.\n---\nNội dung", "tra-cuu/ref/a.md": "A"})
    target = package.Target(agent, ctx.account.id)
    item = package.add_skill(target, "tra-cuu.zip", upload)
    assert (item["name"], item["description"]) == ("tra-cuu", "Tra cứu thủ tục.")
    inspected = package.inspect_skill(package.Target(agent, ctx.account.id), "tra-cuu")
    assert [f["path"] for f in inspected["files"]] == ["SKILL.md", "ref", "ref/a.md"]
    again = package.Target(agent, ctx.account.id)
    assert package.add_skill(again, "tra-cuu.zip", upload)["hash"] == item["hash"]  # fixed dates: same archive
    assert again.version["kind"] == "draft" and again.version["writable"] is True


def test_composition_layers_follow_the_configuration(ctx, agent):
    app = App.objects.get(id=agent.backing_app_id)
    binding = SimpleNamespace(backend_binding_ref="b:w")
    soul = service.current_soul(agent)
    soul["config_skills"] = [{"name": "s", "description": "d", "file_id": "f", "size": 3, "hash": "h", "mime_type": "application/zip"}]
    common = dict(version_id=agent.active_config_snapshot_id, user_id=ctx.account.id, conversation_id="c", text="Xin chào", files=[])
    chat_run = chat.composition(
        app, agent, soul, binding, version_kind="snapshot", user_from="end-user", invoke_from="service-api", **common
    )
    names = [layer["name"] for layer in chat_run["layers"]]
    assert names == [
        "agent_soul_prompt",
        "agent_app_user_prompt",
        "execution_context",
        "runtime",
        "shell",
        "config",
        "history",
        "llm",
        "read_media",
    ]  # no tools and no knowledge: no layers for them
    config = chat_run["layers"][5]["config"]
    assert config["skills"] == [{"name": "s", "description": "d", "size": 3, "mime_type": "application/zip"}]
    assert config["config_version"]["writable"] is False
    assert chat_run["layers"][0]["config"]["prefix"] == "Bạn là trợ lý hành chính công."

    soul["tools"]["dify_tools"] = [{"provider_type": "builtin", "provider_id": "time", "tool_name": "current_time", "enabled": True}]
    build = chat.composition(app, agent, soul, binding, version_kind="build_draft", user_from="account", invoke_from="debugger", **common)
    assert build["layers"][-1]["name"] == "core_tools" and build["layers"][-1]["config"]["tools"][0]["tool_name"] == "current_time"
    prefix = build["layers"][0]["config"]["prefix"]
    assert "Bạn là trợ lý hành chính công." in prefix and prefix != "Bạn là trợ lý hành chính công."
    assert build["layers"][5]["config"]["config_version"] == {
        "id": str(agent.active_config_snapshot_id),
        "kind": "build_draft",
        "writable": True,
    }


@override_settings(INNER_API_KEY="inner-test-key")
def test_inner_api_needs_its_key_and_writes_only_build_drafts(client, ctx, agent):
    url = f"/inner/api/agent-config/{agent.id}/note"
    version = {
        "tenant_id": str(ctx.tenant.id),
        "config_version_id": str(agent.active_config_snapshot_id),
        "config_version_kind": "snapshot",
        "user_id": str(ctx.account.id),
    }
    headers = {"HTTP_X_INNER_API_KEY": "inner-test-key"}
    assert client.put(url, {**version, "note": "ghi chú"}, content_type="application/json").status_code == 401
    refused = client.put(url, {**version, "note": "ghi chú"}, content_type="application/json", **headers)
    assert refused.status_code == 403 and refused.json() == {
        "code": "config_not_writable",
        "message": "config push is only allowed for build drafts",
    }
    draft = service.checkout_build_draft(agent, ctx.account.id, force=False)
    build = {**version, "config_version_id": str(draft.id), "config_version_kind": "build_draft"}
    assert client.put(url, {**build, "note": "ghi chú"}, content_type="application/json", **headers).json() == {"result": "success"}
    manifest = client.get(f"/inner/api/agent-config/{agent.id}/manifest", build, **headers).json()
    assert manifest["note"] == "ghi chú" and manifest["config_version"] == {"id": str(draft.id), "kind": "build_draft", "writable": True}
    prompt = client.get(f"/inner/api/agent-config/{agent.id}/prompt", version, **headers).json()
    assert prompt == {"prompt": "Bạn là trợ lý hành chính công."}


def test_skill_package_round_trip(ctx):
    data = _zip(
        {
            "thu-tuc/SKILL.md": "---\nname: thu-tuc\ndescription: Hướng dẫn.\nmetadata:\n  display-name: Thủ tục\n---\nBước 1",
            "thu-tuc/docs/a.txt": "a",
        }
    )
    name, description, display, files, folders = skills.read_package(data)
    assert (name, description, display, sorted(files), folders) == (
        "thu-tuc",
        "Hướng dẫn.",
        "Thủ tục",
        ["SKILL.md", "docs/a.txt"],
        {"docs"},
    )
    skill = skills.import_package(ctx, data)
    version = skills.publish(ctx, skill, "lần đầu", None)
    skill.refresh_from_db()
    assert version.version_number == 1 and skill.latest_published_version_id == version.id
    packed, packed_folders = skills.version_files(version)
    assert packed["docs/a.txt"] == b"a" and "docs" in packed_folders
    fields, body = skills.front_matter(packed["SKILL.md"].decode())
    assert fields["name"] == "thu-tuc" and fields["metadata"] == {"display-name": "Thủ tục"} and body.strip() == "Bước 1"


def test_agent_v2_node_is_not_runnable():
    graph = {"nodes": [{"id": "start", "data": {"type": "start"}}, {"id": "agent1", "data": {"type": "agent_v2"}}]}
    assert unrunnable_node_type(graph) == "agent_v2"
    assert unrunnable_node_type({"nodes": [{"id": "start", "data": {"type": "start"}}]}) is None


def test_backend_tool_helpers():
    claims = {"tenant_id": "t", "agent_id": "a"}
    token = backend_tools.stub_token(claims)
    assert {k: v for k, v in backend_tools.read_stub_token(token).items() if k != "iat"} == claims
    assert backend_tools.read_stub_token(token[:-2] + "xx") is None
    text = backend_tools.observation({"job_id": "j", "status": "exited", "done": True, "exit_code": 0, "output": "ok"})
    assert (
        text.startswith("<metadata>\n") and json.loads(text.split("\n")[1])["exit_code"] == 0 and text.endswith("<output>\nok\n</output>")
    )

    async def boom():
        raise ValueError("boom")

    assert asyncio.run(backend_tools._safe(boom)()) == "Tool failed: ValueError: boom"


def test_deleting_an_agent_queues_its_cleanup_with_its_id(ctx, agent, monkeypatch):
    from apps.agent_apps import runtime, tasks
    from apps.agent_apps.models import AgentWorkspace, AgentWorkspaceBinding

    workspace = AgentWorkspace.objects.create(
        tenant_id=ctx.tenant.id,
        app_id=agent.backing_app_id,
        owner_type="conversation",
        owner_id=agent.id,
        owner_scope_key="",
        backend_workspace_ref="w",
    )
    AgentWorkspaceBinding.objects.create(
        tenant_id=ctx.tenant.id,
        app_id=agent.backing_app_id,
        workspace_id=workspace.id,
        agent_id=agent.id,
        agent_config_version_id=agent.active_config_snapshot_id,
        agent_config_version_kind="snapshot",
        backend_binding_ref="b:w",
    )
    queued = []
    monkeypatch.setattr(tasks.collect_agent_resources, "apply_async", lambda args, countdown: queued.append(args))
    agent_id = agent.id
    service.delete_agent(agent)
    assert agent.id is None  # a deleted instance loses its id: the id is passed on
    runtime.collect_agent_resources_later(agent, agent_id=agent_id)
    assert queued == [(str(ctx.tenant.id), str(agent_id), None)]
