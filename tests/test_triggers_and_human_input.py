"""Pieces of tools, agents, triggers and human input that need no plugin daemon, model or running worker:
the publish warning about skipped branches, cron expressions of schedule triggers, human-input form
parts and mail, and the agent strategy names the model config accepts. The full behaviour is checked by
the parity flows ya-tools, yb-mcp, yc-agent, yd-triggers, ye-human-input and yf-jobs."""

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
