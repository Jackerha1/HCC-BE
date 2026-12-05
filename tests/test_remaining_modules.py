"""Pure rules of the snippet, CLI, moderation, explore, tracing, collaboration and job modules, as Dify 1.20.0 answers
them (flows zr, zu, zw, zq, zs, zt, zz-jobs)."""

import json

import pytest
import yaml

from apps.explore import templates
from apps.extensions import tools
from apps.moderation import service as moderation
from apps.openapi import views as cli_api
from apps.snippets.models import CustomizedSnippet
from core.errors import ApiError


def test_an_enabled_external_tool_stops_every_run():
    tools.check_run([{"enabled": False, "type": "api"}])
    with pytest.raises(ApiError) as exc:
        tools.check_run([{"enabled": True, "type": "api"}])
    assert exc.value.message == "model is required"
    with pytest.raises(ApiError) as exc:
        tools.check_saved([{"enabled": True, "type": "khong-co"}])
    assert exc.value.message == "Extension khong-co not found"


def test_a_saved_config_with_an_enabled_tool_keeps_only_its_features():
    sent = {"model": {"name": "m"}, "pre_prompt": "p {{ngoai}}", "opening_statement": "", "user_input_form": [{"text-input": {}}],
            "external_data_tools": [{"enabled": True, "type": "api"}], "agent_mode": {"strategy": "function_call"}}
    saved = tools.saved_config(sent)
    assert saved["model"] == {} and saved["pre_prompt"] == "" and "user_input_form" not in saved and "external_data_tools" not in saved
    assert saved["agent_mode"]["strategy"] == "router" and saved["dataset_configs"]["retrieval_model"] == "single"
    assert saved["opening_statement"] == ""
    off = {**sent, "external_data_tools": [{"enabled": False, "type": "api"}]}
    assert tools.saved_config(off) is off


def test_a_saved_moderation_needs_both_side_configs():
    moderation.check_saved({"enabled": False})
    with pytest.raises(ApiError) as exc:
        moderation.check_saved({"enabled": True, "type": "api", "config": {"inputs_config": {"enabled": True}}})
    assert exc.value.message == "outputs_config must be a dict"
    with pytest.raises(ApiError) as exc:
        moderation.check_saved(
            {"enabled": True, "type": "api", "config": {"inputs_config": {}, "outputs_config": {}, "api_based_extension_id": "khong-co"}}
        )
    assert exc.value.status == 500


def test_keywords_judge_input_and_output():
    feature = {
        "enabled": True,
        "type": "keywords",
        "config": {
            "keywords": "cấm",
            "inputs_config": {"enabled": True, "preset_response": "chặn"},
            "outputs_config": {"enabled": True, "preset_response": "chặn ra"},
        },
    }
    assert moderation.check_input(None, None, feature, {"ten": "An"}, "Từ cấm").preset == "chặn"
    assert moderation.check_input(None, None, feature, {}, "Xin chào").preset is None
    assert moderation.check_output(None, None, feature, "bị cấm") == moderation.Hit("chặn ra")
    assert moderation.check_output(None, None, feature, "sạch") is None
    assert moderation.holds_output(feature)


def test_an_extension_overrides_a_piece_or_blocks_the_answer(monkeypatch):
    from apps.extensions import client

    feature = {"enabled": True, "type": "api", "config": {"api_based_extension_id": "x", "inputs_config": {"enabled": True},
                                                          "outputs_config": {"enabled": True}}}
    monkeypatch.setattr(moderation, "_extension", lambda tenant_id, config: None)
    answers = {"sửa": {"flagged": True, "action": "overridden", "text": "đã sửa"},
               "chặn": {"flagged": True, "action": "direct_output", "preset_response": "bị chặn"}}
    monkeypatch.setattr(client, "call", lambda ext, point, params: answers.get(params["text"], {"flagged": False}))
    assert moderation.check_output(None, None, feature, "sửa") == moderation.Hit("đã sửa", overridden=True)
    assert moderation.check_output(None, None, feature, "chặn") == moderation.Hit("bị chặn")
    assert moderation.check_output(None, None, feature, "được") is None

    def broken(ext, point, params):
        raise client.ExtensionError("request error, status_code: 500")

    monkeypatch.setattr(client, "call", broken)
    with pytest.raises(moderation.Unavailable) as exc:
        moderation.check_input(None, None, feature, {}, "Xin chào")
    assert (exc.value.status, exc.value.code) == (503, "moderation_unavailable")


def test_a_snippet_runs_behind_a_start_node_of_its_input_fields():
    snippet = CustomizedSnippet(input_fields=json.dumps([{"variable": "ten", "label": "Tên", "type": "text-input", "required": True}]))
    graph = {
        "nodes": [
            {"id": "a", "data": {"type": "code"}},
            {"id": "b", "data": {"type": "end"}},
            {"id": "c", "data": {"type": "code", "isInIteration": True}},
        ],
        "edges": [{"source": "a", "target": "b"}],
    }
    built = snippet.with_virtual_start(graph)
    start = built["nodes"][0]
    assert start["id"] == CustomizedSnippet.VIRTUAL_START and start["data"]["variables"][0]["variable"] == "ten"
    assert [e["target"] for e in built["edges"] if e["source"] == CustomizedSnippet.VIRTUAL_START] == ["a"]
    assert snippet.with_virtual_start(built) is built


def test_the_catalog_hash_is_the_sha256_of_the_served_catalog():
    import hashlib

    assert cli_api.catalog_hash() == hashlib.sha256(cli_api.catalog_bytes()).hexdigest()
    assert "ops" in json.loads(cli_api.catalog_bytes())


def test_every_recommended_template_is_an_app_dsl():
    for item in templates.listing():
        doc = yaml.safe_load(templates.detail(item["app_id"])["export_data"])
        assert doc["kind"] == "app" and doc["app"]["mode"] == item["app"]["mode"]
        # the plugin of the model the template runs on is declared, so an import can offer to install it
        assert [d["value"]["marketplace_plugin_unique_identifier"].split(":")[0] for d in doc["dependencies"]] == ["langgenius/openai"]
    assert {i["app_id"] for i in templates.listing(learn=True)} <= {i["app_id"] for i in templates.listing()}
    assert templates.detail("00000000-0000-0000-0000-000000000000") is None


@pytest.mark.django_db
def test_reconcile_drops_agent_trace_runs_past_retention_with_their_parts():
    import uuid
    from datetime import timedelta

    from apps.tracing import tasks as trace_tasks
    from apps.tracing.models import ApplicationTraceBatch, ApplicationTraceInvocation, ApplicationTraceRun
    from core.timefmt import utcnow

    def run(age: timedelta) -> uuid.UUID:
        row = ApplicationTraceRun.objects.create(
            tenant_id=uuid.uuid4(), app_id=uuid.uuid4(), source_kind="message", source_id=uuid.uuid4(), provider="langfuse",
            config_revision="r", provider_config={}, trace_id="0" * 32, root_span_id="0" * 16, session_id="s", capture_content=True,
            capture_agent=True, state="collecting", span_count=1, payload_bytes=1, attempts=1, span_urls={},
            created_at=utcnow() - age, updated_at=utcnow())
        ApplicationTraceInvocation.objects.create(run_id=row.id, agent_id=uuid.uuid4(), parent_span_id="p", span_id="s", attempt=1,
                                                  finalized=False, created_at=utcnow())
        ApplicationTraceBatch.objects.create(run_id=row.id, invocation_id=uuid.uuid4(), payload_hash="h", spans=[], final=False,
                                             created_at=utcnow())
        return row.id

    old, kept = run(timedelta(days=8)), run(timedelta(days=6, hours=23))
    assert trace_tasks.reconcile_application_traces() == 1
    assert list(ApplicationTraceRun.objects.values_list("id", flat=True)) == [kept]
    assert not ApplicationTraceInvocation.objects.filter(run_id=old).exists()
    assert not ApplicationTraceBatch.objects.filter(run_id=old).exists()


def test_a_cli_token_gets_sixty_calls_a_window(monkeypatch):
    class Sorted:
        def __init__(self):
            self.rows = {}

        def zremrangebyscore(self, key, low, high):
            self.rows[key] = {m: s for m, s in self.rows.get(key, {}).items() if not low <= s <= high}

        def zcard(self, key):
            return len(self.rows.get(key, {}))

        def zadd(self, key, mapping):
            self.rows.setdefault(key, {}).update(mapping)

        def expire(self, key, seconds):
            pass

        def flushdb(self):
            self.rows.clear()

    from core import kv

    store = Sorted()
    monkeypatch.setattr(kv, "client", lambda: store)
    answers = [cli_api._rate_limited("hash") for _ in range(61)]
    assert answers[:60] == [False] * 60 and answers[60] is True
    assert cli_api._rate_limited("other") is False


@pytest.mark.django_db
def test_a_running_evaluation_past_its_lease_fails():
    import uuid
    from datetime import timedelta

    from apps.community.models import EvaluationRun
    from apps.community.tasks import reconcile_stale_evaluation_runs
    from core.timefmt import utcnow

    def run(status: str, beat: timedelta) -> EvaluationRun:
        return EvaluationRun.objects.create(id=uuid.uuid4(), tenant_id=uuid.uuid4(), target_type="apps", target_id=uuid.uuid4(),
                                            evaluation_config_id=uuid.uuid4(), config_snapshot="{}", status=status,
                                            created_by=uuid.uuid4(), heartbeat_at=utcnow() - beat)

    stale, fresh, pending = run("running", timedelta(hours=1)), run("running", timedelta(seconds=10)), run("pending", timedelta(hours=1))
    assert reconcile_stale_evaluation_runs() == 1
    stale.refresh_from_db()
    assert (stale.status, stale.error) == ("failed", "Evaluation run heartbeat lease expired.") and stale.completed_at
    assert stale.heartbeat_at is None and stale.execution_token is None
    assert EvaluationRun.objects.get(id=fresh.id).status == "running" and EvaluationRun.objects.get(id=pending.id).status == "pending"

    odd = run("running", timedelta(hours=1))
    EvaluationRun.objects.filter(id=odd.id).update(target_type="app")
    with pytest.raises(ValueError, match="'app' is not a valid EvaluationTargetType"):
        reconcile_stale_evaluation_runs()
    assert EvaluationRun.objects.get(id=odd.id).status == "running"


@pytest.mark.django_db
def test_the_heartbeat_reports_once_a_utc_day(monkeypatch, settings):
    from datetime import timedelta

    from apps.system.models import Setup
    from apps.tracing import tasks as trace_tasks
    from core.timefmt import utcnow

    sent = []
    monkeypatch.setattr(trace_tasks, "_telemetry_post", lambda payload: sent.append(payload["event"]) or True)
    settings.DISABLE_TELEMETRY = settings.DO_NOT_TRACK = settings.CI = False
    Setup.objects.all().delete()
    Setup.objects.create(version="1.20.0", instance_id="i-1", last_heartbeat_at=utcnow() - timedelta(days=2))
    trace_tasks.send_heartbeat()
    assert sent == ["install", "heartbeat"]
    trace_tasks.send_heartbeat()
    assert sent == ["install", "heartbeat"]  # the same UTC day: nothing more
    Setup.objects.update(last_heartbeat_at=utcnow() - timedelta(days=1))
    settings.DO_NOT_TRACK = True
    trace_tasks.send_heartbeat()
    assert sent == ["install", "heartbeat"]
    settings.DO_NOT_TRACK = False
    trace_tasks.send_heartbeat()
    assert sent == ["install", "heartbeat", "heartbeat"]


@pytest.mark.django_db
def test_a_mention_mails_whom_its_comment_or_reply_newly_names(console, make_workspace, monkeypatch,
                                                               django_capture_on_commit_callbacks):
    from apps.accounts.services import create_account
    from apps.collaboration import tasks as collab_tasks
    from apps.workspaces.services import add_member

    owner, tenant = make_workspace()
    member = create_account("member@example.com", "Member", password="x")
    add_member(tenant.id, member.id, "editor")
    sent = []
    monkeypatch.setattr(collab_tasks.send_workflow_comment_mention_email_task, "delay", lambda *a: sent.append(a[1]))
    console.login(owner.email)
    app = console.post("/console/api/apps", {"name": "Bình luận", "mode": "workflow"}).json()["id"]
    C = f"/console/api/apps/{app}/workflow/comments"

    def mailed(call):
        sent.clear()
        with django_capture_on_commit_callbacks(execute=True):
            response = call()
        return response, list(sent)

    made, to = mailed(lambda: console.post(C, {"content": "Xem", "position_x": 1, "position_y": 1,
                                               "mentioned_user_ids": [str(member.id)]}))
    assert to == ["member@example.com"]
    cid = made.json()["id"]
    # an edit that keeps the member and adds the author mails no one
    _, to = mailed(lambda: console.put(f"{C}/{cid}", {"content": "Sửa", "position_x": 1, "position_y": 1,
                                                      "mentioned_user_ids": [str(member.id), str(owner.id)]}))
    assert to == []
    # a reply naming the member the comment already names mails them
    first, to = mailed(lambda: console.post(f"{C}/{cid}/replies", {"content": "Trả lời", "mentioned_user_ids": [str(member.id)]}))
    assert to == ["member@example.com"]
    second = console.post(f"{C}/{cid}/replies", {"content": "Thứ hai"}).json()["id"]
    import datetime

    from apps.collaboration.models import WorkflowCommentReply

    later = WorkflowCommentReply.objects.get(id=second).updated_at
    WorkflowCommentReply.objects.filter(id=first.json()["id"]).update(updated_at=later - datetime.timedelta(seconds=2))
    assert [r["content"] for r in console.get(f"{C}/{cid}").json()["replies"]] == ["Trả lời", "Thứ hai"]
    WorkflowCommentReply.objects.filter(id=first.json()["id"]).update(updated_at=later + datetime.timedelta(seconds=2))
    assert [r["content"] for r in console.get(f"{C}/{cid}").json()["replies"]] == ["Thứ hai", "Trả lời"]  # edited: last


def test_an_app_tracing_config_is_checked_and_points_at_its_project():
    from apps.agent_apps import tracing

    for provider, config in (("langfuse", {}), ("langfuse", {"public_key": "p", "secret_key": "s", "host": "khong-phai-url"}),
                             ("langsmith", {"api_key": "k", "project": "p", "endpoint": "http://khong-https"})):
        with pytest.raises(ApiError) as exc:
            tracing._check_fields(provider, config)
        assert exc.value.code == "invalid_tracing_config"
    tracing._check_fields("langsmith", {"api_key": "k", "project": "p", "endpoint": "https://langsmith.example"})
    assert tracing.project_url("langfuse", {"host": "http://lf/"}, {"project_id": "pr"}) == "http://lf/project/pr"
    assert tracing.project_url("langsmith", {}, {"tenant_id": "o", "project_id": "p"}) == "https://smith.langchain.com/o/o/projects/p/p"
    assert tracing.project_url("opik", {"url": "http://op/api/", "workspace": "w", "project": "p"}, {}) == \
        "http://op/w/redirect/projects?name=p"
    assert tracing.project_url("mlflow", {"tracking_uri": "http://ml", "experiment_id": "1"}, {}) == "http://ml/#/experiments/1/traces"
    assert tracing.project_url("arize", {}, {}) is None and tracing.project_url("otel", {}, {}) is None
    assert tracing.capabilities("weave")["native_cost"] is False and tracing.capabilities("mlflow")["span_url"] is False


@pytest.mark.django_db
def test_the_jobs_no_community_route_starts_answer_as_dify(settings, monkeypatch):
    """Measured on Dify with seeded rows (flow zz-jobs)."""
    import uuid

    from apps.community import tasks as community
    from apps.human_input import tasks as human_input
    from apps.human_input.models import HumanInputImSyncRun
    from apps.tracing import tasks as tracing

    tenant = str(uuid.uuid4())
    payload = {"evaluation_run_id": str(uuid.uuid4()), "tenant_id": tenant, "target_type": "apps", "target_id": str(uuid.uuid4()),
               "evaluation_model_provider": "p", "evaluation_model": "m", "input_list": []}
    with pytest.raises(Exception, match="input_list"):
        community.run_evaluation({**payload, "input_list": "x"})
    assert community.run_evaluation(payload) is None  # no such run

    settings.ARCHIVE_STORAGE_ENABLED = False
    assert community.delete_workflow_run_archive_task(tenant, 2026, 11) is None
    assert community.prepare_workflow_run_archive_download_task(tenant, str(uuid.uuid4())) is None

    run_id = uuid.uuid4()
    with pytest.raises(ValueError, match="invalid Organization scope payload"):
        human_input.reconcile_im_contacts_task(str(run_id), "organization", tenant)
    with pytest.raises(human_input.IMSyncRunNotFoundError):
        human_input.reconcile_im_contacts_task(str(run_id), "workspace", tenant)
    run = HumanInputImSyncRun.objects.create(id=run_id, channel_id=uuid.uuid4(), channel_config_version=1, provider="slack",
                                             status="pending", added_count=0, not_matched_count=0, failed_count=0, removed_count=0,
                                             skipped_count=0, started_by_account_id=uuid.uuid4())
    with pytest.raises(ValueError, match="'pending' is not a valid IMSyncRunStatus"):
        human_input.reconcile_im_contacts_task(str(run_id), "workspace", tenant)
    for status in ("succeeded", "failed"):
        HumanInputImSyncRun.objects.filter(id=run.id).update(status=status)
        assert human_input.reconcile_im_contacts_task(str(run_id), "workspace", tenant) is None
    HumanInputImSyncRun.objects.filter(id=run.id).update(status="queued")
    with pytest.raises(human_input.IMChannelNotConfiguredError, match="Owner has no IM Channel"):
        human_input.reconcile_im_contacts_task(str(run_id), "workspace", tenant)

    assert tracing.retry_trace_export("") is None and tracing.retry_trace_export("no-such-job") is None
    assert tracing.export_application_trace(str(uuid.uuid4())) is None
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        tracing.export_application_trace("not-a-uuid")


@pytest.mark.django_db
def test_uninstalling_a_plugin_drops_its_provider_credentials():
    import uuid

    from apps.models import services
    from apps.models.models import Provider, ProviderCredential

    tenant = uuid.uuid4()
    def credential(provider: str) -> ProviderCredential:
        return ProviderCredential.objects.create(tenant_id=tenant, provider_name=provider, credential_name="x", encrypted_config="{}")

    kept, gone = credential("langgenius/other/other"), credential("langgenius/openai/openai")
    provider = Provider.objects.create(tenant_id=tenant, provider_name="langgenius/openai/openai", is_valid=True, credential_id=gone.id)
    services.forget_plugin(str(tenant), "langgenius/openai")
    assert not ProviderCredential.objects.filter(id=gone.id).exists() and ProviderCredential.objects.filter(id=kept.id).exists()
    provider.refresh_from_db()
    assert provider.credential_id is None and provider.is_valid is True


@pytest.mark.django_db
def test_the_logo_and_public_access_switches_show_where_dify_shows_them(console, make_workspace, settings, client):
    """Measured on Dify (flow zz-otel-endpoints): CAN_REPLACE_LOGO in the console features and in a web app's site (with
    the workspace's brand settings), WEBAPP_PUBLIC_ACCESS_ENABLED in the system features."""
    from apps.web_api.views import logo_fields

    account, workspace = make_workspace()
    console.login(account.email)
    settings.CAN_REPLACE_LOGO, settings.WEBAPP_PUBLIC_ACCESS_ENABLED = True, False
    assert console.get("/console/api/features").json()["can_replace_logo"] is True
    assert client.get("/console/api/system-features").json()["webapp_auth"]["allow_public_access"] is False
    brand = console.post("/console/api/workspaces/custom-config", {"remove_webapp_brand": True}).json()["tenant"]["custom_config"]
    assert brand == {"remove_webapp_brand": True, "replace_webapp_logo": None}
    tenant = str(workspace.id)
    assert logo_fields(tenant) == {"can_replace_logo": True, "custom_config": {"remove_webapp_brand": True, "replace_webapp_logo": None}}
    settings.CAN_REPLACE_LOGO = False
    assert logo_fields(tenant) == {"can_replace_logo": False, "custom_config": None}


@pytest.mark.django_db
def test_without_configured_defaults_the_job_gives_a_chat_model_once(settings, monkeypatch):
    """Measured on Dify (flow zo): with NEW_USER_DEFAULT_MODELS empty, a workspace without a chat model gets the first
    active model of its LLM list; a workspace that has one keeps it, and no other default is added."""
    import uuid

    from apps.models import views as model_views
    from apps.models.models import TenantDefaultModel
    from apps.plugins.tasks import configure_default_models

    settings.NEW_USER_DEFAULT_MODELS = ""
    listing = [{"provider": "langgenius/openrouter/openrouter",
                "models": [{"model": "off", "status": "disabled"}, {"model": "openrouter/auto", "status": "active"}]}]
    monkeypatch.setattr(model_views, "models_by_type", lambda tenant_id, model_type: listing)
    tenant = uuid.uuid4()
    assert configure_default_models(str(tenant)) == {"configured": ["llm:langgenius/openrouter/openrouter:openrouter/auto"]}
    assert configure_default_models(str(tenant)) == {"configured": []}
    assert list(TenantDefaultModel.objects.filter(tenant_id=tenant).values_list("model_type", "model_name")) == [("llm", "openrouter/auto")]
