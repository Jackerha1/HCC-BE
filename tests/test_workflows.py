"""Workflow pieces that do not need the model, the sandbox or the plugin daemon: DSL dataset-id encryption
and packaging, debugger human-input forms, structured-output parsing, the output inspector's declared
outputs, statistics by day and the log cleanup job. The HTTP contracts themselves are checked by the
parity flows q, r, s, d and j."""

import hashlib
import io
import uuid
import zipfile
from datetime import timedelta
from types import SimpleNamespace

import pytest
import yaml
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from apps.workflows import dsl, human_input, inner_nodes, inspector, tasks
from apps.workflows.apps import DEFAULT_STORAGE, check_storage_settings
from apps.workflows.models import WorkflowAppLog, WorkflowNodeExecution, WorkflowRun
from core.errors import ApiError
from core.timefmt import utcnow

TENANT = "9fe09b8d-1c9a-4980-8be7-848a78b9e4fb"


def test_dataset_id_encryption_matches_dify():
    # the value Dify 1.20.0 wrote for this workspace and dataset (flow d, rec-1)
    recorded = "rVRISwMbFo8ojH9F2tnpj5u6TZhaMktmkOVlxVnBADSYLUvGN/+jGxbM+NQKTR0m"
    assert dsl.encrypt_dataset_id(TENANT, "cc058ac4-afed-4ae0-85b2-e0704d190ae0") == recorded
    assert dsl.decrypt_dataset_id(TENANT, recorded) == "cc058ac4-afed-4ae0-85b2-e0704d190ae0"
    assert dsl.decrypt_dataset_id(str(uuid.uuid4()), recorded) is None  # another workspace cannot read it
    assert dsl.decrypt_dataset_id(TENANT, "not base64 !") is None


def test_slug_and_plugin_ids():
    assert dsl.slug("Trợ lý Hành chính công (parity, model-proxy)") == "tr-l-h-nh-ch-nh-c-ng-parity-model-proxy"
    graph = {"nodes": [
        {"data": {"type": "llm", "model": {"provider": "langgenius/openai_api_compatible/openai_api_compatible"}}},
        {"data": {"type": "knowledge-retrieval", "multiple_retrieval_config": {"reranking_model": {"provider": "langgenius/x/x"}}}},
        {"data": {"type": "question-classifier", "model": {"provider": "langgenius/openai_api_compatible/openai_api_compatible"}}},
    ]}
    assert dsl.graph_plugin_ids(graph) == ["langgenius/openai_api_compatible", "langgenius/x"]


def test_dependency_shapes():
    uid = "langgenius/openai_api_compatible:0.0.87@" + "f" * 64
    assert dsl.dependency({"plugin_unique_identifier": uid, "source": "marketplace"}) == {
        "current_identifier": None, "type": "marketplace", "value": {"marketplace_plugin_unique_identifier": uid, "version": None}}
    assert dsl.dependency({"plugin_unique_identifier": uid, "source": "package"})["value"] == {
        "plugin_unique_identifier": uid,
        "version": None,
    }


def test_package_round_trip():
    text = "app:\n  mode: workflow\n  name: x\nversion: 0.7.0\n"
    buffer = io.BytesIO()
    manifest = yaml.dump({"apps": [{"path": "app.yaml", "sha256": hashlib.sha256(text.encode()).hexdigest(), "size": len(text)}],
                          "format": "dify.app", "format_version": 2})
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.yaml", manifest)
        archive.writestr("app.yaml", text)
    assert dsl.read_package(buffer.getvalue()) == text
    with pytest.raises(ValueError):
        dsl.read_package(b"not a zip")


def test_app_import_from_a_url(monkeypatch, make_workspace, console):
    """POST /apps/imports {mode: yaml-url} fetches the DSL through the SSRF proxy (a GitHub file page as its raw
    file) and imports it like pasted content; a URL that cannot be read is a failed import."""
    import httpx

    from apps.applications.models import App

    owner, _ = make_workspace()
    console.login(owner.email)
    text = ("app:\n  mode: workflow\n  name: Tra cứu GPLX\nkind: app\nversion: 0.6.0\n"
            "workflow:\n  graph:\n    nodes: []\n    edges: []\n")
    pages = {"https://raw.githubusercontent.com/hcc/dsl/main/gplx.yml": text, "https://example.test/empty.yml": ""}
    asked = []
    real_client = httpx.Client

    def handler(request):
        asked.append(str(request.url))
        body = pages.get(str(request.url))
        return httpx.Response(404) if body is None else httpx.Response(200, text=body)

    monkeypatch.setattr(dsl.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    imported = console.post("/console/api/apps/imports", {"mode": "yaml-url", "name": "Bản nhập",
                                                          "yaml_url": " https://github.com/hcc/dsl/blob/main/gplx.yml "})
    assert imported.status_code == 200, imported.content
    assert imported.json()["status"] == "completed"
    assert App.objects.get(id=imported.json()["app_id"]).name == "Bản nhập"
    assert asked == ["https://raw.githubusercontent.com/hcc/dsl/main/gplx.yml"]

    missing = console.post("/console/api/apps/imports", {"mode": "yaml-url", "yaml_url": "https://example.test/gone.yml"})
    assert missing.status_code == 400
    assert missing.json()["status"] == "failed" and missing.json()["error"].startswith("Error fetching YAML from URL:")
    empty = console.post("/console/api/apps/imports", {"mode": "yaml-url", "yaml_url": "https://example.test/empty.yml"})
    assert (empty.status_code, empty.json()["error"]) == (400, "Empty content from url")
    assert console.post("/console/api/apps/imports", {"mode": "yaml-url"}).status_code == 400
    assert console.post("/console/api/apps/imports", {"mode": "yaml-file", "yaml_content": text}).status_code == 400


GRAPH = {"nodes": [{"id": "hi", "data": {
    "type": "human-input", "title": "Duyệt", "form_content": "Yêu cầu của {{#start.name#}}.\n\nGhi chú: {{#$output.note#}}",
    "inputs": [{"output_variable_name": "note", "type": "paragraph"}],
    "user_actions": [{"id": "approve", "title": "Duyệt", "button_style": "primary"}]}}]}


def test_human_input_preview_and_run():
    preview = human_input.preview(GRAPH, "hi", {"hi.#start.name#": "Lan"})
    assert preview["form_content"] == "Yêu cầu của Lan.\n\nGhi chú: {{#$output.note#}}"
    assert preview["form_id"] == "hi" and preview["form_token"] is None and preview["resolved_default_values"] == {}
    result = human_input.run(GRAPH, "hi", {"hi.#start.name#": "Lan"}, "approve", {"note": "ok"})
    assert result == {"__action_id": "approve", "__action_value": "Duyệt", "__rendered_content": "Yêu cầu của Lan.\n\nGhi chú: ok",
                      "note": "ok"}
    with pytest.raises(ApiError) as error:
        human_input.delivery_test(GRAPH, "hi", "missing")
    assert error.value.message == "Delivery method not found."


def test_structured_output():
    assert inner_nodes.parse_structured_output('```json\n{"province": "Huế"}\n```') == {"province": "Huế"}
    assert inner_nodes.parse_structured_output('answer {"a": 1} done') == {"a": 1}
    with pytest.raises(ValueError):
        inner_nodes.parse_structured_output("no json here")
    messages = inner_nodes.structured_output_messages({"type": "object"}, [{"role": "user", "content": "q", "name": ""}])
    assert messages[0]["role"] == "system" and messages[0]["content"].endswith('Here is the JSON schema:\n{"type": "object"}\n')
    assert messages[1] == {"role": "user", "content": "q", "name": ""}


def test_declared_outputs():
    start = {"data": {"type": "start", "variables": [{"variable": "name"}]}}
    end = {"data": {"type": "end", "outputs": [{"variable": "greeting", "value_selector": ["tpl", "output"]}]}}
    assert inspector.declared_outputs(start, {}) == ["name"]
    assert inspector.declared_outputs(end, {}) == ["greeting"]
    assert inspector.declared_outputs({"data": {"type": "template-transform"}}, {}) == ["output"]
    assert inspector.declared_outputs({"data": {"type": "some-plugin-node"}}, {"x": 1}) == ["x"]


def test_storage_settings_accept_only_the_database():
    from django.conf import settings

    check_storage_settings(settings)
    with pytest.raises(ImproperlyConfigured):
        check_storage_settings(
            SimpleNamespace(**{**{k: v[0] for k, v in DEFAULT_STORAGE.items()}, "WORKFLOW_NODE_EXECUTION_STORAGE": "logstore"})
        )


def _run(created_at, workflow_id):
    run = WorkflowRun.objects.create(tenant_id=uuid.uuid4(), app_id=uuid.uuid4(), workflow_id=workflow_id, type="workflow",
                                     triggered_from="app-run", version="v", graph="{}", inputs="{}", status="succeeded",
                                     created_by_role="account", created_by=uuid.uuid4(), created_at=created_at)
    WorkflowNodeExecution.objects.create(tenant_id=run.tenant_id, app_id=run.app_id, workflow_id=workflow_id, triggered_from="workflow-run",
                                         workflow_run_id=run.id, index=1, node_id="start", node_type="start", title="s", status="succeeded",
                                         created_by_role="account", created_by=run.created_by, created_at=created_at)
    WorkflowAppLog.objects.create(tenant_id=run.tenant_id, app_id=run.app_id, workflow_id=workflow_id, workflow_run_id=run.id,
                                  created_from="service-api", created_by_role="end_user", created_by=uuid.uuid4(), created_at=created_at)
    return run


@pytest.mark.django_db
def test_log_cleanup_removes_expired_runs_only():
    keep_workflow, other_workflow = uuid.uuid4(), uuid.uuid4()
    old = _run(utcnow() - timedelta(days=40), keep_workflow)
    old_other = _run(utcnow() - timedelta(days=40), other_workflow)
    fresh = _run(utcnow(), keep_workflow)
    with override_settings(WORKFLOW_LOG_CLEANUP_ENABLED=False):
        assert tasks.clean_workflow_runlogs_precise() == 0
    with override_settings(WORKFLOW_LOG_CLEANUP_ENABLED=True, WORKFLOW_LOG_RETENTION_DAYS=30, WORKFLOW_LOG_CLEANUP_BATCH_SIZE=1,
                           WORKFLOW_LOG_CLEANUP_SPECIFIC_WORKFLOW_IDS=str(keep_workflow)):
        assert tasks.clean_workflow_runlogs_precise() == 1
    assert not WorkflowRun.objects.filter(id=old.id).exists()
    assert not WorkflowNodeExecution.objects.filter(workflow_run_id=old.id).exists()
    assert not WorkflowAppLog.objects.filter(workflow_run_id=old.id).exists()
    assert WorkflowRun.objects.filter(id__in=[old_other.id, fresh.id]).count() == 2
    with override_settings(WORKFLOW_LOG_CLEANUP_ENABLED=True, WORKFLOW_LOG_RETENTION_DAYS=30):
        assert tasks.clean_workflow_runs_task() == 1
    assert list(WorkflowRun.objects.values_list("id", flat=True)) == [fresh.id]


class _Request:
    def __init__(self, **params):
        from django.http import QueryDict

        self.GET = QueryDict(mutable=True)
        for key, value in params.items():
            self.GET[key] = value


@pytest.mark.django_db
def test_statistics_group_by_the_accounts_day():
    from apps.workflows import monitoring

    app = SimpleNamespace(tenant_id=uuid.uuid4(), id=uuid.uuid4())
    user = uuid.uuid4()
    for _ in range(2):  # 02:58 UTC on 30 Nov is 29 Nov in New York (flow s)
        WorkflowRun.objects.create(
            tenant_id=app.tenant_id,
            app_id=app.id,
            workflow_id=uuid.uuid4(),
            type="workflow",
            triggered_from="app-run",
            version="v",
            graph="{}",
            inputs="{}",
            status="succeeded",
            created_by_role="end_user",
            created_by=user,
            created_at=utcnow().replace(year=2026, month=11, day=30, hour=2, minute=58),
            total_tokens=3,
        )
    WorkflowRun.objects.create(
        tenant_id=app.tenant_id,
        app_id=app.id,
        workflow_id=uuid.uuid4(),
        type="workflow",
        triggered_from="debugging",
        version="draft",
        graph="{}",
        inputs="{}",
        status="succeeded",
        created_by_role="account",
        created_by=user,
        created_at=utcnow().replace(year=2026, month=11, day=30, hour=2, minute=58),
    )
    account = SimpleNamespace(timezone="America/New_York")
    assert monitoring.statistics(_Request(), app, account, "daily-conversations") == {"data": [{"date": "2026-11-29", "runs": 2}]}
    assert monitoring.statistics(_Request(), app, account, "daily-terminals") == {"data": [{"date": "2026-11-29", "terminal_count": 1}]}
    assert monitoring.statistics(_Request(), app, account, "token-costs") == {"data": [{"date": "2026-11-29", "token_count": 6}]}
    assert monitoring.statistics(_Request(), app, account, "average-app-interactions") == {
        "data": [{"date": "2026-11-29", "interactions": 2.0}]
    }
    january = _Request(start="2026-01-01 00:00", end="2026-01-31 23:59")
    assert monitoring.statistics(january, app, account, "daily-conversations") == {"data": []}


def test_keyword_matches_the_stored_json_as_dify_keeps_it():
    from apps.workflows import monitoring

    stored = '{"name": "Bảo", "city": "Hue"}'
    assert "hue" in monitoring._ascii_json(stored)
    assert "bảo" not in monitoring._ascii_json(stored)  # Dify keeps non-ASCII text escaped, so such keywords find nothing


@pytest.mark.django_db(transaction=True)
def test_node_threads_hand_their_connection_back():
    """graphon runs each node in a worker thread; the thread's database connection is returned after the node."""
    import threading

    from django.db import connection

    from apps.workflows.runner import ConnectionLayer

    seen = {}

    def worker():
        with ConnectionLayer().node_run_context(None):
            connection.ensure_connection()
            seen["during"] = connection.connection is not None
        seen["after"] = connection.connection is None

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert seen == {"during": True, "after": True}
