"""Apps configured without a workflow and the pieces around them that need neither the model nor the
plugin daemon: input checks, keyword moderation, conversation names, large-value truncation, the web
app passport token, the generators' workflow layout, annotations and the console routes of basic
apps. The model-backed behaviour is checked by the parity flows t, u, v, w and x."""

import json

import pytest
from django.test import override_settings

from apps.apps_runtime import generate as gen
from apps.apps_runtime import generators
from apps.apps_runtime import inputs as forms
from apps.moderation import keywords
from apps.workflows import truncation
from core import hs256
from core.errors import ApiError


@pytest.fixture(autouse=True)
def _no_model_providers(monkeypatch):
    """No plugin daemon runs in the tests: the workspaces offer no model, so a new basic app starts
    without one (the model list is what the daemon would answer)."""
    monkeypatch.setattr("apps.models.views.models_by_type", lambda tenant_id, model_type: [])


FORM = [{"text-input": {"label": "Tên", "variable": "name", "required": True, "max_length": 5, "default": ""}},
        {"select": {"label": "Kiểu", "variable": "tone", "required": False, "options": ["ngắn", "dài"], "default": ""}},
        {"number": {"label": "Số", "variable": "n", "required": False, "default": ""}}]


def test_inputs_follow_the_form():
    assert forms.validate(FORM, {"name": "An", "tone": "ngắn", "n": "3", "extra": "x"}) == {"name": "An", "tone": "ngắn", "n": 3}
    assert forms.validate(FORM, {"name": "An"}) == {"name": "An", "tone": "", "n": ""}
    for bad, message in (({}, "name is required in input form"), ({"name": "quá dài"}, "name in input form must be less than 5 characters"),
                         ({"name": "An", "tone": "x"}, "tone in input form must be one of the following: ['ngắn', 'dài']"),
                         ({"name": "An", "n": "x"}, "n in input form must be a valid number")):
        with pytest.raises(ApiError) as caught:
            forms.validate(FORM, bad)
        assert (caught.value.status, caught.value.message) == (400, message)
    assert forms.render("Chào {{name}}, {{missing}}", {"name": "An"}) == "Chào An, {{missing}}"


MODERATION = {"enabled": True, "type": "keywords", "config": {
    "keywords": "cấm\nbadword", "inputs_config": {"enabled": True, "preset_response": "Câu hỏi bị chặn"},
    "outputs_config": {"enabled": True, "preset_response": "Câu trả lời bị chặn"}}}


def test_keyword_moderation():
    assert keywords.check_input(MODERATION, {"name": "An"}, "Câu này bị CẤM") == "Câu hỏi bị chặn"
    assert keywords.check_input(MODERATION, {"name": "badword"}, "Xin chào") == "Câu hỏi bị chặn"
    assert keywords.check_input(MODERATION, {}, "Xin chào") is None
    assert keywords.holds_output(MODERATION) and not keywords.holds_output({"enabled": False})
    assert keywords.check_output(MODERATION, "đây là từ cấm") == "Câu trả lời bị chặn"
    assert keywords.check_input({"enabled": True, "type": "api", "config": {}}, {}, "cấm") is None


def test_conversation_names_without_a_default_model():
    long = "Tổng thời gian đào tạo lái xe hạng B học xe số tự động là bao nhiêu giờ?"
    assert gen.conversation_name("service-api", long) == long[:47] + "..."
    assert gen.conversation_name("service-api", "Kể chuyện [[parity:slow-stream]]") == "Kể chuyện [[parity:slow-stream]]"
    assert gen.conversation_name("debugger", "Kể chuyện [[parity:slow-stream]]") == "Kể chuyện [[parity:s…"
    assert gen.conversation_name("web-app", "Xin chào") == "Xin chào"


def test_stopped_usage_prices():
    usage = gen._jsonable_usage(gen.stopped_usage(1.5), full=False)
    assert usage["total_price"] == "0E-7" and usage["prompt_unit_price"] == "0" and "time_to_first_token" not in usage
    assert gen._jsonable_usage(gen.empty_usage(0.1), full=True)["time_to_generate"] is None


@override_settings(WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH=3, WORKFLOW_VARIABLE_TRUNCATION_STRING_LENGTH=10,
                   WORKFLOW_VARIABLE_TRUNCATION_MAX_SIZE=1000, MAX_VARIABLE_SIZE=200)
def test_truncation_of_large_values():
    shown, cut = truncation.node_part({"rows": [{"i": i} for i in range(5)], "n": [1, 2, 3], "text": "x" * 50})
    assert cut and len(shown["rows"]) == 3 and shown["n"] == [1, 2, 3] and len(shown["text"]) == 50  # strings stay under the size limit
    shown, cut = truncation.node_part({"text": "Đ" * 600})  # over the byte limit: strings are cut too
    assert cut and shown["text"] == "Đ" * 10
    assert truncation.node_part({"n": [1, 2, 3]}) == ({"n": [1, 2, 3]}, False)
    kept, whole = truncation.draft_value("y" * 12)
    assert kept == "y" * 5 + "..." and whole == "y" * 12
    kept, whole = truncation.draft_value({"rows": list(range(4))})
    assert kept == {"rows": [0, 1, 2]} and whole == {"rows": [0, 1, 2, 3]}
    assert truncation.draft_value([1, 2, 3]) == ([1, 2, 3], None)
    assert truncation.full_content_meta("Đ" * 4, "string") == {"size_bytes": 8, "length": None, "value_type": "string"}
    assert truncation.full_content_meta({"a": 1, "b": 2}, "object")["length"] == 2
    assert truncation.preview("z" * 600) == "z" * 500 + "…"


def test_passport_token():
    token = hs256.encode({"app_code": "abc", "end_user_id": "u"}, "key")
    assert hs256.decode(token, "key")["app_code"] == "abc"
    assert hs256.decode(token, "other key") is None
    assert hs256.decode(hs256.encode({"exp": 1}, "key"), "key") is None
    assert hs256.decode("not.a.token", "key") is None


def test_generated_workflow_layout():
    plan = {"title": "t", "description": "d", "app_name": "a", "icon": "🤖", "mode": "workflow",
            "nodes": [{"label": "Start", "node_type": "start", "purpose": ""}, {"label": "Dịch", "node_type": "llm", "purpose": "Dịch"},
                      {"label": "End", "node_type": "end", "purpose": ""}],
            "start_inputs": [{"variable": "text", "label": "Câu", "type": "paragraph"}]}
    graph = generators._graph(plan, {"provider": "p", "name": "m", "mode": "chat", "completion_params": {"temperature": 0}})
    assert [n["id"] for n in graph["nodes"]] == ["node1", "node2", "node3"]
    assert [n["position"]["x"] for n in graph["nodes"]] == [80.0, 400.0, 720.0]
    assert graph["edges"][0]["id"] == "node1-source-node2-target"
    assert graph["nodes"][1]["data"]["prompt_template"][1]["text"] == "{{#node1.text#}}"
    assert graph["nodes"][2]["data"]["outputs"] == [{"variable": "result", "value_selector": ["node2", "text"]}]
    assert generators._json_block('```json\n{"a": 1}\n```') == {"a": 1}


@pytest.mark.django_db
def test_basic_app_console_routes(console, make_workspace):
    account, _tenant = make_workspace()
    console.login(account.email)
    created = console.post("/console/api/apps", {"name": "Dịch", "mode": "completion", "icon_type": "emoji", "icon": "🧪"})
    assert created.status_code == 201
    app = created.json()
    assert app["model_config"]["pre_prompt"] == "{{query}}"
    assert app["model_config"]["user_input_form"] == [{"paragraph": {"label": "Query", "variable": "query", "required": True,
                                                                     "default": ""}}]
    app_id = app["id"]
    assert console.post(f"/console/api/apps/{app_id}/model-config", {"pre_prompt": "x"}).status_code == 400
    saved = console.post(f"/console/api/apps/{app_id}/model-config", {
        "model": {"provider": "p", "name": "m", "mode": "chat", "completion_params": {}}, "pre_prompt": "Dịch: {{query}}",
        "opening_statement": "", "sensitive_word_avoidance": {"enabled": False, "type": "", "config": {}}})
    assert saved.status_code == 200
    detail = console.get(f"/console/api/apps/{app_id}").json()["model_config"]
    assert detail["opening_statement"] is None and detail["sensitive_word_avoidance"] == {"enabled": False}  # completion: none
    assert detail["model"]["completion_params"] == {"stop": []}
    listed = console.get("/console/api/apps", page=1, limit=30).json()
    assert listed["data"][0]["description"] == "Dịch: {{query}}"  # the prompt stands in for an empty description
    assert console.get("/console/api/apps", mode="nonsense").status_code == 400
    assert console.post(f"/console/api/apps/{app_id}/star").status_code == 200
    assert console.get("/console/api/apps/starred").json()["total"] == 1
    assert console.put(f"/console/api/apps/{app_id}", {"name": ""}).status_code == 422
    stats = console.get(f"/console/api/apps/{app_id}/statistics/average-response-time", start="2020-01-01 00:00", end="2099-12-31 23:59")
    assert stats.status_code == 200 and stats.json() == {"data": []}
    assert console.post(f"/console/api/apps/{app_id}/chat-messages/unknown/stop").json() == {"result": "success"}


@pytest.mark.django_db
def test_annotation_routes_without_the_reply_switch(console, make_workspace):
    account, _tenant = make_workspace()
    console.login(account.email)
    app_id = console.post("/console/api/apps", {"name": "Chat", "mode": "chat"}).json()["id"]
    base = f"/console/api/apps/{app_id}"
    assert console.get(f"{base}/annotation-setting").json() == {"enabled": False, "id": None, "score_threshold": None,
                                                                "embedding_model": None}
    missing = console.post(f"{base}/annotations", {"question": "", "answer": "x"})
    assert missing.status_code == 400 and missing.json()["message"] == "'question' is required when 'message_id' is not provided"
    first = console.post(f"{base}/annotations", {"question": "Hạng A1?", "answer": "Xe máy"}).json()
    assert console.get(f"{base}/annotations/count").json() == {"count": 1}
    assert console.get(f"{base}/annotations", keyword="A1").json()["total"] == 1
    assert console.post(f"{base}/annotations/{first['id']}", {"question": "Hạng A1?", "answer": "Mô tô"}).json()["answer"] == "Mô tô"
    assert console.post(f"{base}/annotation-reply/nonsense", {}).status_code == 400
    assert console.post(f"{base}/annotation-reply/disable", {}).status_code == 422
    job = console.post(f"{base}/annotation-reply/disable", {"score_threshold": 0.9, "embedding_provider_name": "p",
                                                          "embedding_model_name": "m"}).json()
    assert console.get(f"{base}/annotation-reply/disable/status/{job['job_id']}").json()["job_status"] == "waiting"
    assert console.delete(f"{base}/annotations").status_code == 204
    assert console.get(f"{base}/annotations/count").json() == {"count": 0}
    assert json.loads(json.dumps(console.get(f"{base}/annotations/export").json())) == {"data": []}


@pytest.mark.django_db
def test_deleted_conversations_are_swept_and_apps_take_their_data(console, make_workspace):
    from decimal import Decimal

    from apps.applications import tasks
    from apps.applications.models import Conversation, Message, MessageFeedback

    account, _tenant = make_workspace()
    console.login(account.email)
    app_id = console.post("/console/api/apps", {"name": "Chat", "mode": "chat"}).json()["id"]

    def conversation(deleted):
        row = Conversation.objects.create(app_id=app_id, mode="chat", name="c", inputs={}, status="normal", from_source="console",
                                          from_account_id=account.id, invoke_from="debugger", dialogue_count=1, is_deleted=deleted)
        message = Message.objects.create(app_id=app_id, conversation_id=row.id, inputs={}, query="q", message=[], answer="a",
                                         message_unit_price=Decimal(0), answer_unit_price=Decimal(0), currency="USD",
                                         from_source="console", from_account_id=account.id, invoke_from="debugger")
        MessageFeedback.objects.create(app_id=app_id, conversation_id=row.id, message_id=message.id, rating="like",
                                       from_source="admin", from_account_id=account.id)
        return row

    gone, kept = conversation(True), conversation(False)
    assert tasks.sweep_deleted_conversations() == 1
    assert list(Conversation.objects.values_list("id", flat=True)) == [kept.id]
    assert Message.objects.filter(conversation_id=gone.id).count() == 0 and MessageFeedback.objects.count() == 1
    assert console.delete(f"/console/api/apps/{app_id}").status_code == 204
    assert (Conversation.objects.count(), Message.objects.count(), MessageFeedback.objects.count()) == (0, 0, 0)


@pytest.mark.django_db
def test_draft_variables_keep_runtime_values(console, make_workspace):
    from graphon.variables.segments import StringSegment

    from apps.workflows import variables

    account, _tenant = make_workspace()
    console.login(account.email)
    app_id = console.post("/console/api/apps", {"name": "Wf", "mode": "workflow"}).json()["id"]
    row = variables.upsert(app_id, account.id, "grouped", "Group1", {"output": StringSegment(value="nhánh có")}, "object")
    assert json.loads(row.value) == {"output": "nhánh có"} and row.file_id is None


@override_settings(WORKFLOW_GENERATOR_NODE_BUILDER_MAX_WORKERS=2)
def test_model_nodes_get_their_own_prompts(monkeypatch):
    import threading

    seen = []

    def ask(llm, system, user):
        seen.append(threading.current_thread().name)
        return "Prompt cho " + user.split("Bước: ")[1].split("\n")[0]

    monkeypatch.setattr(generators, "_ask", ask)
    monkeypatch.setattr(generators, "_llm", lambda *a, **k: None)
    plan = {"description": "Dịch", "nodes": [{"label": "Start", "node_type": "start", "purpose": ""},
                                             {"label": "Dịch", "node_type": "llm", "purpose": "Dịch"},
                                             {"label": "Tóm tắt", "node_type": "llm", "purpose": "Tóm tắt"},
                                             {"label": "End", "node_type": "end", "purpose": ""}], "start_inputs": []}
    generators._build_nodes("t", {}, plan, "x")
    assert [n.get("prompt") for n in plan["nodes"]] == [None, "Prompt cho Dịch", "Prompt cho Tóm tắt", None]
    assert all(name != "MainThread" for name in seen) and len(seen) == 2
    graph = generators._graph(plan, {"provider": "p", "name": "m"})
    assert graph["nodes"][2]["data"]["prompt_template"][0]["text"] == "Prompt cho Tóm tắt"


def test_answers_end_after_the_execution_time_limit():
    import time
    from types import SimpleNamespace

    run = SimpleNamespace(task_id="parity-task", started=time.perf_counter() - 10)
    with override_settings(APP_MAX_EXECUTION_TIME=5):
        assert gen.Run._should_stop(run)
    with override_settings(APP_MAX_EXECUTION_TIME=3600):
        assert not gen.Run._should_stop(run)
        gen.request_stop("parity-task")
        assert gen.Run._should_stop(run)


def test_concurrent_answers_per_app():
    import uuid
    from types import SimpleNamespace

    from apps.apps_runtime import ratelimit

    with override_settings(APP_DEFAULT_ACTIVE_REQUESTS=0, APP_MAX_ACTIVE_REQUESTS=0):
        assert (ratelimit.limit_for(None), ratelimit.limit_for(0), ratelimit.limit_for(2)) == (0, 0, 2)
    with override_settings(APP_DEFAULT_ACTIVE_REQUESTS=3, APP_MAX_ACTIVE_REQUESTS=2):
        assert (ratelimit.limit_for(0), ratelimit.limit_for(1), ratelimit.limit_for(5)) == (2, 1, 2)
    app = SimpleNamespace(id=uuid.uuid4(), max_active_requests=1)
    with override_settings(APP_DEFAULT_ACTIVE_REQUESTS=0, APP_MAX_ACTIVE_REQUESTS=0):
        slot = ratelimit.enter(app)
        with pytest.raises(ApiError) as caught:
            ratelimit.enter(app)
        assert (caught.value.status, caught.value.code, caught.value.message) == (
            400, "invalid_param",
            f"Too many requests. Please try again later. The current maximum concurrent requests allowed for {app.id} is 1.")
        ratelimit.leave(app, slot)
        ratelimit.leave(app, ratelimit.enter(app))  # the slot is free again
        assert ratelimit.enter(SimpleNamespace(id=app.id, max_active_requests=0)) is None


PIECE = "Đoạn x: giấy phép lái xe được cấp theo hạng, mỗi hạng ứng với loại xe và độ tuổi tối thiểu riêng. "  # 98 characters


def _answer_run(chunks: list[str], *, streams: bool):
    """A completion run whose model answers `chunks`, with keyword moderation on its output."""
    import datetime
    import queue
    import time
    import uuid
    from types import SimpleNamespace

    from core.http import Pings

    run = object.__new__(gen.Run)
    run.spec = SimpleNamespace(config={"sensitive_word_avoidance": MODERATION}, mode="completion", query="Kể dài",
                               app=SimpleNamespace(tenant_id=None, id=None),
                               caller=SimpleNamespace(invoke_from="debugger"))
    run.task_id, run.slot, run.inputs, run.annotation = "task", None, {}, None
    run.answer_parts, run.usage, run.prompt, run.status, run.error = [], None, [], "normal", None
    run.was_stopped, run.abandoned, run.client_streams, run.started = False, False, streams, time.perf_counter()
    run.pings = Pings(run.started)
    run.message = SimpleNamespace(id=uuid.uuid4(), created_at=datetime.datetime(2026, 11, 30, tzinfo=datetime.UTC))
    run.finished = []
    items: queue.Queue = queue.Queue()
    for chunk in chunks:
        items.put(("text", chunk))
    items.put(("done", None))
    run.build_prompt = lambda: []
    run._model = lambda: None
    run._pump = lambda llm, prompt: items
    run._should_stop = lambda: False
    run._finish = lambda: run.finished.append("".join(run.answer_parts))
    return run


def _shape(events):
    return [e["event"] if e["event"] == "message_end" else f"{e['event']}:{len(e['answer'])}" for e in events]


def test_moderated_stream_goes_out_in_checked_pieces():
    with override_settings(MODERATION_BUFFER_SIZE=300):
        clean = _answer_run([PIECE] * 10, streams=True)
        assert _shape(list(clean.events())) == ["message:392", "message:392", "message:196", "message_end"]
        assert clean.finished == [PIECE * 10]

        early = _answer_run([PIECE] * 5 + [PIECE.replace("được cấp", "bị cấm cấp")] + [PIECE] * 4, streams=True)
        events = list(early.events())
        assert _shape(events) == ["message:392", "message_replace:19", "message_end"]
        assert events[1]["reason"] == "" and "id" not in events[1]
        assert not early.was_stopped and early.usage.total_tokens == 0 and early.finished == ["Câu trả lời bị chặn"]

        late = _answer_run([PIECE] * 9 + [PIECE.replace("được cấp", "bị cấm cấp")], streams=True)
        assert _shape(list(late.events())) == ["message:392", "message:392", "message_replace:19", "message_end"]
        assert not late.was_stopped and late.finished == ["Câu trả lời bị chặn"]

        blocking = _answer_run([PIECE] * 5 + [PIECE.replace("được cấp", "bị cấm cấp")] + [PIECE] * 4, streams=False)
        assert _shape(list(blocking.events())) == ["message_end"]
        assert not blocking.was_stopped and blocking.answer_parts == ["Câu trả lời bị chặn"]


def test_an_answer_whose_client_left_is_not_saved():
    run = _answer_run([PIECE] * 3, streams=True)
    run.spec.config = {}
    stream = run.events()
    assert next(stream)["event"] == "message"
    run.abandon()
    assert list(stream) == [] and run.was_stopped and run.finished == []


def test_keep_alive_pings_follow_the_clock():
    import time

    from core.http import Pings, sse_text

    pings = Pings(time.perf_counter() - 25)  # 25 s into the stream: the pings of 10 s and 20 s are due
    assert list(pings.due()) == [{"event": "ping"}, {"event": "ping"}]
    assert list(pings.due()) == []  # each ping once
    assert sse_text({"event": "ping"}) == "event: ping\n\n"
    assert sse_text({"event": "message", "answer": "Chào"}) == 'data: {"event": "message", "answer": "Chào"}\n\n'
