"""Flow (s): managing a workflow app around its runs: draft features and environment variables,
default node configs, publishing, versions (list, rename, restore, delete), published runs through
the Service API with their app logs, the node output inspector, draft variables, statistics,
stopping a running task, a human-input pause and its resume, and the routes that only answer
errors on this edition. See flows/s-workflow-management.md."""

import time

from paritylib import wf
from paritylib.wf import FAKE_HTTP, Graph, end_outputs, sel, var


def base_graph(greeting: str = "Chào") -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("name")])
    g.node("tpl", "template-transform", "Lời chào", template=f"{greeting} {{{{ name }}}} ({{{{ region }}}}/{{{{ limit }}}})",
           variables=[sel("start", "name"), {"variable": "region", "value_selector": ["env", "region"]},
                      {"variable": "limit", "value_selector": ["env", "limit"]}])
    g.node("end", "end", "Kết thúc", outputs=end_outputs(("greeting", "tpl", "output")))
    g.chain("start", "tpl", "end")
    return g.build()


ENV = [
    {"id": "env-region", "name": "region", "value_type": "string", "value": "Huế", "description": "Vùng"},
    {"id": "env-limit", "name": "limit", "value_type": "number", "value": 3, "description": ""},
    {"id": "env-token", "name": "token", "value_type": "secret", "value": "s3cr3t-parity-value", "description": "Khóa"},
]
FEATURES = {"opening_statement": "", "suggested_questions": [], "suggested_questions_after_answer": {"enabled": False},
            "text_to_speech": {"enabled": False, "voice": "", "language": ""}, "speech_to_text": {"enabled": False},
            "retriever_resource": {"enabled": False}, "sensitive_word_avoidance": {"enabled": False},
            "file_upload": {"enabled": True, "allowed_file_types": ["document"], "allowed_file_extensions": [],
                            "allowed_file_upload_methods": ["local_file"], "number_limits": 2}}


def variables(c, ctx, app, draft):
    """Draft variables: list with paging, read, edit, reset, delete; node and system variables."""
    c.step("variables:list")
    c.get(f"{draft.base}/variables", params={"page": 1, "limit": 2})
    c.get(f"{draft.base}/variables", params={"page": 2, "limit": 2})
    everything = c.get(f"{draft.base}/variables", params={"page": 1, "limit": 100}).json()["items"]
    c.get(f"{draft.base}/system-variables")
    c.get(f"{draft.base}/conversation-variables", expect=(200, 400))
    c.get(f"{draft.base}/environment-variables")
    by_selector = {tuple(v["selector"]): v for v in everything}
    name_var, out_var, end_var = by_selector[("start", "name")], by_selector[("tpl", "output")], by_selector[("end", "greeting")]
    c.step("variables:read")
    c.get(f"{draft.base}/variables/{name_var['id']}")
    c.step("variables:edit-value")
    c.patch(f"{draft.base}/variables/{name_var['id']}", json={"value": "Đã sửa"})
    c.get(f"{draft.base}/variables/{name_var['id']}")
    c.step("variables:node-run-uses-edit")  # a single-node run without inputs reads the edited draft value
    draft.node_run("tpl", {})
    c.step("variables:rename")
    c.patch(f"{draft.base}/variables/{out_var['id']}", json={"name": "ten_moi"}, expect=(200, 400))
    c.get(f"{draft.base}/variables/{out_var['id']}")
    c.step("variables:reset")
    c.put(f"{draft.base}/variables/{name_var['id']}/reset", expect=(200, 204))
    c.get(f"{draft.base}/variables/{name_var['id']}", expect=(200, 404))
    c.put(f"{draft.base}/variables/{out_var['id']}/reset", expect=(200, 204))
    c.step("variables:node")
    c.get(f"{draft.base}/nodes/tpl/variables")
    c.delete(f"{draft.base}/nodes/tpl/variables", expect=(200, 204))
    c.get(f"{draft.base}/nodes/tpl/variables")
    c.step("variables:delete")
    c.delete(f"{draft.base}/variables/{end_var['id']}", expect=(200, 204))
    c.get(f"{draft.base}/variables/{end_var['id']}", expect=(200, 404))
    c.delete(f"{draft.base}/variables/{end_var['id']}", expect=(200, 204, 404))
    c.get(f"{draft.base}/variables", params={"page": 1, "limit": 100})
    c.delete(f"{draft.base}/variables", expect=(200, 204))
    c.get(f"{draft.base}/variables", params={"page": 1, "limit": 100})


def inspector(c, app, kind: str, run: str, node: str, output: str):
    base = f"/console/api/apps/{app}/workflows/{kind}/runs/{run}/node-outputs"
    c.get(base)
    c.get(f"{base}/{node}")
    c.get(f"{base}/{node}/{output}/preview")
    c.get(f"{base}/{node}/missing/preview", expect=(200, 404))
    c.get(f"{base}/events")


def stop_run(c, ctx, app, draft):
    """Stop a draft run while its slow HTTP node is still waiting for the answer."""
    g = Graph()
    g.node("start", "start", variables=[])
    g.node("slow", "http-request", "Chậm", method="get", url=f"{FAKE_HTTP}/slow?seconds=4", authorization={"type": "no-auth", "config": None},
           headers="", params="", body={"type": "none", "data": []}, timeout={"connect": 10, "read": 60, "write": 20})
    g.node("after", "template-transform", "Sau", template="xong", variables=[])
    g.node("end", "end", outputs=end_outputs(("after", "after", "output")))
    g.chain("start", "slow", "after", "end")
    c.step("stop:sync")
    draft.sync(g.build(), FEATURES)
    c.step("stop:run")
    running = c.start_async("slow-run", "POST", f"{draft.base}/run", json={"inputs": {}}).wait_first()
    first = wf.sse_events(type("R", (), {"text": "\n".join(running.lines)})())
    task = next((e.get("task_id") for e in first if e.get("task_id")), None)
    time.sleep(1)
    c.post(f"/console/api/apps/{app}/workflow-runs/tasks/{task}/stop", wait="slow-run")
    text = running.join()
    run = next((e.get("workflow_run_id") for e in wf.sse_events(type("R", (), {"text": text})()) if e.get("workflow_run_id")), None)
    c.step("stop:inspect")
    wf.inspect_run(c, app, run)
    c.post(f"/console/api/apps/{app}/workflow-runs/tasks/{task}/stop")  # stopping a finished task again


def human_input(c, ctx, app, draft):
    """A human-input node pauses the run; the initiator submits the form and the run resumes."""
    g = Graph()
    g.node("start", "start", variables=[var("name")])
    g.node("hi", "human-input", "Duyệt", version="2", form_content="Yêu cầu của {{#start.name#}}.\n\nGhi chú: {{#$output.note#}}",
           inputs=[{"type": "paragraph", "output_variable_name": "note", "default": {"type": "constant", "value": "", "selector": []}}],
           user_actions=[{"id": "approve", "title": "Duyệt", "button_style": "primary"},
                         {"id": "reject", "title": "Từ chối", "button_style": "default"}],
           recipients_spec=[{"type": "initiator"}], message_template={"subject": "Cần duyệt", "body": "Mở: {{#url#}}"},
           debug_mode={"enabled": False, "channels": []}, timeout=1, timeout_unit="hour")
    g.node("yes", "template-transform", "Đồng ý", template="duyệt: {{ note }}", variables=[{"variable": "note", "value_selector": ["hi", "note"]}])
    g.node("no", "template-transform", "Không", template="từ chối", variables=[])
    g.node("end", "end", outputs=end_outputs(("yes", "yes", "output"), ("no", "no", "output")))
    g.edge("start", "hi")
    g.edge("hi", "yes", "approve")
    g.edge("hi", "no", "reject")
    g.edge("yes", "end")
    g.edge("no", "end")
    c.step("human:sync")
    draft.sync(g.build(), FEATURES)
    c.step("human:preview")
    c.post(f"{draft.base}/human-input/nodes/hi/form/preview", json={"inputs": {"hi.#start.name#": "Lan"}})
    c.post(f"{draft.base}/human-input/nodes/hi/form/run", json={"inputs": {"hi.#start.name#": "Lan"}, "form_inputs": {"note": "ok"},
                                                                   "action": "approve"})
    c.post(f"{draft.base}/human-input/nodes/hi/delivery-test", json={"delivery_method_id": "missing", "inputs": {}}, expect=(200, 400))
    c.step("human:run")
    paused = draft.run({"name": "Lan"})
    events = wf.sse_events(paused)
    run = wf.run_id(paused)
    token = next((e["data"].get("form_token") for e in events if e.get("event") == "human_input_required"), None)
    c.get(f"/console/api/workflow/{run}/pause-details")
    c.get(f"/console/api/apps/{app}/workflow-runs/{run}")
    c.step("human:form")
    c.get(f"/console/api/form/human-input/v2/{token}")
    c.step("human:submit")
    c.post(f"/console/api/form/human-input/v2/{token}", json={"inputs": {"note": "đồng ý"}, "action": "approve"})
    c.step("human:resumed")
    c.poll(f"/console/api/apps/{app}/workflow-runs/{run}", lambda d: d.get("status") not in ("running", "paused"), interval=1, timeout=120)
    wf.inspect_run(c, app, run)
    c.get(f"/console/api/workflow/{run}/pause-details")
    c.post(f"/console/api/form/human-input/v2/{token}", json={"inputs": {"note": "lần hai"}, "action": "approve"}, expect=None)


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    c.step("create-app")
    app = wf.create_app(c, f"parity s {ctx.nonce}", "workflow")
    draft = wf.Draft(c, app)
    base = f"/console/api/apps/{app}"
    chat_app = converted = None
    try:
        c.step("draft")
        draft.sync(base_graph(), FEATURES)
        c.post(f"{draft.base}/features", json={"features": dict(FEATURES, opening_statement="(parity)")})
        draft.read()

        c.step("env:replace")
        c.get(f"{draft.base}/environment-variables")
        c.post(f"{draft.base}/environment-variables", json={"environment_variables": ENV})
        c.get(f"{draft.base}/environment-variables")
        draft.read()
        c.step("env:patch")
        updated = [dict(ENV[0], value="Cần Thơ")]
        c.post(f"{draft.base}/environment-variables", json={"environment_variables": updated, "patch": True,
                                                           "deleted_environment_variable_ids": []})
        c.post(f"{draft.base}/environment-variables", json={"environment_variables": [dict(ENV[2], value="[__HIDDEN__]")], "patch": True,
                                                           "deleted_environment_variable_ids": []})
        c.get(f"{draft.base}/environment-variables")
        c.step("env:invalid")
        c.post(f"{draft.base}/environment-variables", json={"environment_variables": [{"name": "x", "value_type": "file", "value": ""}]},
               expect=(200, 400))

        c.step("block-configs")
        c.get(f"{base}/workflows/default-workflow-block-configs")
        c.get(f"{base}/workflows/default-workflow-block-configs/code", params={"q": '{"code_language": "javascript"}'})
        c.get(f"{base}/workflows/default-workflow-block-configs/llm")
        c.get(f"{base}/workflows/default-workflow-block-configs/http-request")
        c.get(f"{base}/workflows/default-workflow-block-configs/unknown-type", expect=(200, 400, 404))

        c.step("draft-run")
        first = draft.run({"name": "An"})
        draft_run = wf.run_id(first)
        wf.inspect_run(c, app, draft_run)
        c.step("inspector:draft")
        inspector(c, app, "draft", draft_run, "tpl", "output")
        variables(c, ctx, app, draft)

        c.step("publish:v1")
        c.get(f"{base}/workflows/publish", expect=(200, 404))
        c.post(f"{base}/workflows/publish", json={"marked_name": f"v1 {ctx.nonce}", "marked_comment": "bản đầu"})
        v1 = c.get(f"{base}/workflows/publish").json()["id"]
        c.step("publish:invalid")
        c.post(f"{base}/workflows/publish", json={"marked_name": "x" * 25}, expect=None)
        c.step("publish:v2")
        draft.read()
        draft.sync(base_graph("Xin chào"), FEATURES)
        c.post(f"{base}/workflows/publish", json={})
        c.get(f"{base}/workflows/publish")
        c.step("versions")
        c.get(f"{base}/workflows", params={"page": 1, "limit": 10})
        c.get(f"{base}/workflows", params={"page": 1, "limit": 1})
        c.get(f"{base}/workflows", params={"page": 1, "limit": 10, "named_only": "true"})
        c.patch(f"{base}/workflows/{v1}", json={"marked_name": "v1 đổi tên", "marked_comment": "đã sửa"})
        c.patch(f"{base}/workflows/{v1}", json={"marked_name": "y" * 30}, expect=None)
        c.step("restore")
        c.post(f"{base}/workflows/{v1}/restore")
        restored = draft.read()
        c.step("delete-version")
        versions = c.get(f"{base}/workflows", params={"page": 1, "limit": 10}).json()["items"]
        current = c.get(f"{base}/workflows/publish").json()["id"]
        c.delete(f"{base}/workflows/{current}", expect=(200, 204, 400, 403))
        c.delete(f"{base}/workflows/{v1}", expect=(200, 204, 400))
        c.delete(f"{base}/workflows/{restored['id']}", expect=(200, 204, 400))
        c.get(f"{base}/workflows", params={"page": 1, "limit": 10})
        ctx.log(f"{len(versions)} versions before delete")

        c.step("service-run")
        key = c.post(f"{base}/api-keys").json()["token"]
        auth = {"Authorization": f"Bearer {key}"}
        blocking = c.post("/v1/workflows/run", json={"inputs": {"name": "Bảo"}, "response_mode": "blocking", "user": f"parity-{ctx.nonce}"},
                          headers=auth).json()
        time.sleep(1.1)  # logs are listed newest first by second: keep the two runs apart
        c.post("/v1/workflows/run", json={"inputs": {"name": "Cúc"}, "response_mode": "streaming", "user": f"parity-{ctx.nonce}"},
               headers=auth)
        c.post("/v1/workflows/run", json={"inputs": {}, "response_mode": "blocking", "user": f"parity-{ctx.nonce}"}, headers=auth,
               expect=None)
        published_run = blocking.get("workflow_run_id")
        c.step("logs")
        c.get(f"{base}/workflow-app-logs")
        c.get(f"{base}/workflow-app-logs", params={"page": 1, "limit": 1})
        c.get(f"{base}/workflow-app-logs", params={"status": "succeeded", "detail": "true"})
        c.get(f"{base}/workflow-app-logs", params={"keyword": "Bảo"})
        c.get(f"{base}/workflow-app-logs", params={"created_by_end_user_session_id": f"parity-{ctx.nonce}"})
        c.get(f"{base}/workflow-runs", params={"limit": 20})
        c.get(f"{base}/workflow-runs", params={"triggered_from": "app-run", "limit": 20})
        c.get(f"{base}/workflow-runs", params={"status": "succeeded", "limit": 2})
        c.get(f"{base}/workflow-runs/count")
        c.get(f"{base}/workflow-runs/count", params={"triggered_from": "app-run"})
        c.get(f"{base}/workflow-runs/count", params={"time_range": "7d", "status": "failed"})
        c.step("inspector:published")
        inspector(c, app, "published", published_run, "tpl", "output")
        c.step("statistics")
        for name in ("daily-conversations", "daily-terminals", "token-costs", "average-app-interactions"):
            c.get(f"{base}/workflow/statistics/{name}")
            c.get(f"{base}/workflow/statistics/{name}", params={"start": "2026-01-01 00:00", "end": "2026-01-31 23:59"})

        stop_run(c, ctx, app, draft)
        human_input(c, ctx, app, draft)

        c.step("unsupported")  # routes that answer errors on this edition or without trigger nodes
        c.post(f"{base}/workflows/publish/evaluation", json={}, expect=(200, 400, 403, 404))
        c.post(f"{base}/workflows/convert-type", params={"target_type": "advanced-chat"}, expect=(200, 400, 404))
        c.post(f"{draft.base}/trigger/run", json={}, expect=None)
        c.post(f"{draft.base}/trigger/run-all", json={}, expect=None)
        c.post(f"{draft.base}/nodes/start/trigger/run", json={}, expect=(200, 400))
        c.get(f"/console/api/workflow/{draft_run}/pause-details")
        c.post("/console/api/apps/workflows/online-users", json={"app_ids": [app]})

        c.step("convert-to-workflow")  # a basic chat app becomes a new chatflow app
        chat_app = wf.create_app(c, f"parity s chat {ctx.nonce}", "chat")
        body = {"name": f"parity s converted {ctx.nonce}", "icon_type": "emoji", "icon": "🔁", "icon_background": "#FFEAD5"}
        c.post(f"/console/api/apps/{chat_app}/convert-to-workflow", json=body, expect=None)  # no prompt yet: refused
        config = c.get(f"/console/api/apps/{chat_app}").json()["model_config"]
        config.update(pre_prompt="Bạn là trợ lý về {{topic}}.", model={**wf.LLM, "completion_params": {"temperature": 0}},
                      user_input_form=[{"text-input": {"label": "topic", "variable": "topic", "required": False, "max_length": 48,
                                                       "default": ""}}])
        c.post(f"/console/api/apps/{chat_app}/model-config", json=config)
        converted = c.post(f"/console/api/apps/{chat_app}/convert-to-workflow", json=body).json().get("new_app_id")
        c.get(f"/console/api/apps/{converted}")
        c.get(f"/console/api/apps/{converted}/workflows/draft")
    finally:
        c.step("cleanup")
        for item in (converted, chat_app, app):
            if item:
                c.delete(f"/console/api/apps/{item}", expect=(200, 204, 404))
