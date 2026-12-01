"""Pieces of tools, agents, triggers and human input that need no plugin daemon, model or running worker:
the publish warning about skipped branches, cron expressions of schedule triggers, human-input form
parts and mail, the agent strategy names the model config accepts, the timeout jobs of version-2 forms and
the relay of runs streamed from the worker. The full behaviour is checked by
the parity flows ya-tools, yb-mcp, yc-agent, yd-triggers, ye-human-input, yf-jobs and yg-forms-timeouts."""

import pytest
from pydantic import ValidationError

from apps.applications.views import AppModelConfigPayload
from apps.human_input import forms
from apps.triggers import services as triggers
from apps.workflows.drafts import skipped_branch_warning


def _node(node_id, kind, title, **data):
    return {"id": node_id, "data": {"type": kind, "title": title, **data}}


def _edge(source, target, handle="source"):
    return {"source": source, "target": target, "sourceHandle": handle}


def _branching_graph(end_outputs):
    return {"nodes": [_node("start", "start", "start"), _node("hi", "human-input", "Duyệt"), _node("yes", "template-transform", "Đồng ý"),
                      _node("no", "template-transform", "Không"),
                      _node("end", "end", "end", outputs=[{"variable": v, "value_selector": [v, "output"]} for v in end_outputs])],
            "edges": [_edge("start", "hi"), _edge("hi", "yes", "approve"), _edge("hi", "no", "reject"), _edge("yes", "end"),
                      _edge("no", "end")]}


def test_publish_warns_about_outputs_of_skipped_branches():
    warning = skipped_branch_warning(_branching_graph(["yes", "no"]))
    assert warning == ('2 variable references may read a skipped branch output. Use a Variable Aggregator or a default value — '
                       '"end" ← "Không"; "end" ← "Đồng ý".')


def test_publish_does_not_warn_about_nodes_that_always_run():
    graph = _branching_graph([])
    graph["nodes"][-1]["data"]["outputs"] = [{"variable": "x", "value_selector": ["hi", "__action_id"]}]
    assert skipped_branch_warning(graph) is None


@pytest.mark.parametrize(("data", "cron"), [
    ({"mode": "visual", "frequency": "daily", "visual_config": {"time": "3:05 PM"}}, "5 15 * * *"),
    ({"mode": "visual", "frequency": "weekly", "visual_config": {"time": "12:00 AM", "weekdays": ["mon", "fri"]}}, "0 0 * * 1,5"),
    ({"mode": "visual", "frequency": "hourly", "visual_config": {"on_minute": 30}}, "30 * * * *"),
    ({"mode": "cron", "cron_expression": "*/5 * * * *"}, "*/5 * * * *"),
])
def test_schedule_trigger_cron_expressions(data, cron):
    assert triggers.cron_of(data) == cron


def test_human_input_form_parts_split_text_and_inputs():
    data = {"inputs": [{"type": "paragraph", "output_variable_name": "note", "default": {"type": "constant", "value": ""}}]}
    parts = forms.resolved_parts("Đơn của Hoa. {{#$output.note#}}", data, {"note": ""})
    assert parts == [{"text": "Đơn của Hoa. ", "type": "markdown_fragment"},
                     {"default_config": {"type": "constant", "value": ""}, "output_variable_name": "note", "resolved_default_value": "",
                      "type": "paragraph_input"}]


def test_human_input_answers_fill_the_content():
    outputs = forms.completed_outputs("approve", {"note": "ok"}, "Ghi chú: {{#$output.note#}}", [{"id": "approve", "title": "Duyệt"}])
    assert outputs == {"note": "ok", "__action_id": "approve", "__action_value": "Duyệt", "__rendered_content": "Ghi chú: ok"}
    assert forms.timeout_outputs("Ghi chú: {{#$output.note#}}")["__action_id"] == ""


def test_human_input_mail_links_the_form(settings):
    settings.APP_WEB_URL = ""
    assert forms.mail_html("Mở biểu mẫu: {{#url#}}", "abc") == "<p>Mở biểu mẫu: /form/abc</p>"
    assert len(forms.access_token()) == 22


def test_agent_strategy_must_be_known():
    AppModelConfigPayload.model_validate({"model": {}, "agent_mode": {"strategy": "function_call"}})
    with pytest.raises(ValidationError) as caught:
        AppModelConfigPayload.model_validate({"model": {}, "agent_mode": {"strategy": "unknown"}})
    assert "str-enum[PlanningStrategy]" in str(caught.value)


class _Captured(Exception):
    pass


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/internal", "https://169.254.169.254/latest/meta-data"])
def test_api_tool_and_mcp_calls_go_through_the_ssrf_proxy(monkeypatch, settings, url):
    """Outgoing tool and MCP requests never go straight out: they go through the SSRF proxy (squid), which
    refuses internal and link-local addresses, as Dify's does."""
    from apps.tools import api_tools, mcp_client

    settings.SSRF_PROXY_ALL_URL = ""
    settings.SSRF_PROXY_HTTP_URL = "http://ssrf-proxy.test:3128"
    settings.SSRF_PROXY_HTTPS_URL = "http://ssrf-proxy.test:3129"
    seen = []

    def client(*args, **kwargs):
        seen.append(kwargs.get("proxy"))
        raise _Captured

    monkeypatch.setattr("httpx.Client", client)
    expected = settings.SSRF_PROXY_HTTPS_URL if url.startswith("https://") else settings.SSRF_PROXY_HTTP_URL
    with pytest.raises(_Captured):
        api_tools.request("GET", url)
    with pytest.raises(_Captured):
        mcp_client._client(url, 5)
    assert seen == [expected, expected]


# ------------------------------------------------------------------ late version-2 forms and worker runs


def _paused_run(tenant, app):
    import uuid

    from apps.workflows.models import WorkflowRun

    return WorkflowRun.objects.create(id=uuid.uuid4(), tenant_id=tenant, app_id=app, workflow_id=uuid.uuid4(), type="workflow",
                                      triggered_from="app-run", version="1", status="paused", created_by_role="end_user",
                                      created_by=uuid.uuid4())


def _v2_form(run, expires_in: int, deadline_in: int = 3600):
    from datetime import timedelta

    from apps.workflows.models import HumanInputForm
    from core.timefmt import utcnow

    now = utcnow().replace(tzinfo=None)
    return HumanInputForm.objects.create(tenant_id=run.tenant_id, app_id=run.app_id, workflow_run_id=run.id, form_kind="runtime",
                                         expiration_time=now + timedelta(seconds=expires_in),
                                         global_timeout_deadline=now + timedelta(seconds=deadline_in), resolved_form="{}")


@pytest.mark.django_db
def test_timeout_job_hands_each_late_version_2_run_to_its_handler(monkeypatch):
    import uuid

    from apps.human_input import tasks

    handed = []
    monkeypatch.setattr(tasks.handle_v2_timeout, "delay", lambda *args: handed.append(args))
    tenant, app = uuid.uuid4(), uuid.uuid4()
    late = _paused_run(tenant, app)
    _v2_form(late, -60)
    _v2_form(late, -30)
    _v2_form(_paused_run(tenant, app), 600)  # not late yet
    tasks.check_and_resume()
    assert handed == [(str(tenant), str(app), str(late.id))]


@pytest.mark.django_db
def test_a_form_past_the_node_deadline_times_out_and_the_run_goes_on(monkeypatch):
    import uuid

    from apps.human_input import tasks

    resumed = []
    monkeypatch.setattr(tasks.resume_app_execution, "delay", resumed.append)
    run = _paused_run(uuid.uuid4(), uuid.uuid4())
    form = _v2_form(run, -60)
    tasks.handle_v2_timeout(str(run.tenant_id), str(run.app_id), str(run.id))
    form.refresh_from_db()
    assert (form.status, resumed) == ("timeout", [str(run.id)])


@pytest.mark.django_db
def test_a_form_past_the_global_deadline_stops_the_run(monkeypatch):
    import uuid

    from apps.human_input import tasks

    resumed = []
    monkeypatch.setattr(tasks.resume_app_execution, "delay", resumed.append)
    run = _paused_run(uuid.uuid4(), uuid.uuid4())
    form = _v2_form(run, 600, deadline_in=-60)
    tasks.handle_v2_timeout(str(run.tenant_id), str(run.app_id), str(run.id))
    form.refresh_from_db()
    run.refresh_from_db()
    assert (form.status, run.status, run.error, run.outputs, resumed) == ("expired", "stopped", "Human input global timeout", None, [])


def test_streaming_runs_relay_the_worker_events_until_the_end():
    from apps.workflows import execution
    from core import kv

    client, key = kv.client(), execution._key("relay-test")
    for text in ("event: ping\n\n", 'data: {"event": "workflow_finished"}\n\n'):
        execution._add(client, key, {"text": text})
    execution._add(client, key, {"end": "1"})
    assert list(execution._relay("relay-test")) == ["event: ping\n\n", 'data: {"event": "workflow_finished"}\n\n']


def test_a_streaming_run_that_breaks_in_the_worker_breaks_the_stream():
    from apps.workflows import execution
    from core import kv

    client, key = kv.client(), execution._key("relay-error")
    execution._add(client, key, {"error": "ValueError: boom"})
    with pytest.raises(RuntimeError, match="boom"):
        list(execution._relay("relay-error"))
