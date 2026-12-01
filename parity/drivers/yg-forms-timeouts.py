"""Flow (yg): what the human input and trigger flows leave out, in workspace B. The webhook debug URL
called with other methods than the node's and with an unknown id; forms answered through the Service API
(a version-2 form of a published app run by an end user, and a version-1 form of a published run, which
also mails its email recipients), the public version-2 form route; version-2 forms that time out at the
node's deadline (the run goes on by __timeout) and at the global deadline (the run stops), through the
timeout job run by name on both sides. The published runs stream, so they also go through the background
app execution queue. Internal rows and mail are compared through state snapshots. See flows/yg-forms-timeouts.md."""

import importlib.util
from pathlib import Path

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.wf import Graph, end_outputs, var


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ye = _sibling("ye-human-input")
yd = _sibling("yd-triggers")

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS, "mail-wait": ye.mail_wait}
TIMEOUT_JOB = "human_input_form_timeout.check_and_resume"
UNKNOWN_HOOK = "khongco0123456789abcdef"


def v2_timeout_graph() -> dict:
    """A version-2 form whose deadline leads somewhere: __timeout goes to a node of its own."""
    g = Graph()
    g.node("start", "start", variables=[var("name")])
    g.node("hi", "human-input", "Duyệt v2", version="2", form_content="Đơn của {{#start.name#}}. {{#$output.note#}}", inputs=[ye.NOTE],
           user_actions=ye.ACTIONS_UI, recipients_spec=[{"type": "initiator"}],
           message_template={"subject": "Cần duyệt", "body": "Mở: {{#url#}}"}, debug_mode={"enabled": False, "channels": []},
           timeout=2, timeout_unit="hour")
    g.node("yes", "template-transform", "Đồng ý", template="v2: {{ note }}", variables=[{"variable": "note", "value_selector": ["hi", "note"]}])
    g.node("no", "template-transform", "Không", template="v2 từ chối", variables=[])
    g.node("late", "template-transform", "Quá hạn", template="v2 quá hạn", variables=[])
    g.node("end", "end", outputs=end_outputs(("yes", "yes", "output"), ("no", "no", "output"), ("late", "late", "output")))
    g.edge("start", "hi")
    g.edge("hi", "yes", "approve")
    g.edge("hi", "no", "reject")
    g.edge("hi", "late", "__timeout")
    for node in ("yes", "no", "late"):
        g.edge(node, "end")
    return g.build()


def published_app(c, ctx, apps: list, name: str, graph: dict) -> tuple[str, dict]:
    app = wf.create_app(c, f"parity yg {name} {ctx.nonce}", "workflow")
    apps.append(app)
    wf.Draft(c, app).sync(graph)
    toolsteps.publish(c, app)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    return app, {"Authorization": f"Bearer {key}"}


def service_run(c, ctx, auth: dict, name: str):
    """A streaming Service API run that stops at the form: (form token, run id, form id)."""
    resp = c.post("/v1/workflows/run", json={"inputs": {"name": name}, "response_mode": "streaming", "user": f"parity-{ctx.nonce}"},
                  headers=auth, expect=None)
    required = ye.first_event(resp, "human_input_required")
    return required.get("form_token"), wf.run_id(resp), required.get("form_id")


def wait_run(c, app: str, run_id: str | None):
    if run_id:
        c.poll(f"/console/api/apps/{app}/workflow-runs/{run_id}", lambda d: d.get("status") not in ("running", "paused"), interval=1,
               timeout=120, expect=None)


def webhook_debug(c, ctx, apps: list):
    c.step("debug:create")
    app = wf.create_app(c, f"parity yg webhook {ctx.nonce}", "workflow")
    apps.append(app)
    wf.Draft(c, app).sync(yd.webhook_graph())
    info = c.get(f"/console/api/apps/{app}/workflows/triggers/webhook", params={"node_id": "wh"}, expect=None)
    hook = (info.json() if info.status_code == 200 else {}).get("webhook_id") or UNKNOWN_HOOK
    c.step("debug:methods")
    caller = c.as_actor("caller")
    caller.get(f"/triggers/webhook-debug/{hook}", expect=None)
    caller.put(f"/triggers/webhook-debug/{hook}", json={"city": "Huế"}, expect=None)
    caller.patch(f"/triggers/webhook-debug/{hook}", json={"city": "Huế"}, expect=None)
    caller.delete(f"/triggers/webhook-debug/{hook}", expect=None)
    c.step("debug:unknown")
    caller.get(f"/triggers/webhook-debug/{UNKNOWN_HOOK}", expect=None)
    caller.put(f"/triggers/webhook-debug/{UNKNOWN_HOOK}", json={"city": "Huế"}, expect=None)
    caller.patch(f"/triggers/webhook-debug/{UNKNOWN_HOOK}", json={"city": "Huế"}, expect=None)
    caller.delete(f"/triggers/webhook-debug/{UNKNOWN_HOOK}", expect=None)


def service_v2(c, ctx, apps: list) -> dict:
    c.step("v2:create")
    app, auth = published_app(c, ctx, apps, "v2", ye.v2_graph())
    c.step("v2:run")
    token, run_id, _ = service_run(c, ctx, auth, "Lan")
    c.state("v2:paused", rows=ye.form_rows(app))
    c.step("v2:read")
    c.get(f"/v1/form/human_input/{token}", headers=auth, expect=None)
    c.step("v2:bad-answers")
    user = f"parity-{ctx.nonce}"
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "x"}, "action": "approve"}, expect=None)
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"action": "approve", "user": user}, expect=None)
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "x"}, "action": "khong_co", "user": user}, expect=None)
    c.post("/v1/form/human_input/khongco", headers=auth, json={"inputs": {}, "action": "approve", "user": user}, expect=None)
    c.step("v2:public")
    c.post(f"/api/form/human-input/v2/public/{token}", json={"inputs": {"note": "x"}, "action": "approve"}, expect=None)
    c.post("/api/form/human-input/v2/public/khongco", json={"inputs": {}, "action": "approve"}, expect=None)
    c.step("v2:submit")
    # another end user of the same app may answer
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "qua api"}, "action": "approve", "user": f"khac-{ctx.nonce}"},
           expect=None)
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "lần hai"}, "action": "approve", "user": user}, expect=None)
    c.step("v2:resumed")
    wait_run(c, app, run_id)
    c.get(f"/v1/workflows/run/{run_id}", headers=auth, expect=None)
    c.state("v2:resumed", rows=ye.form_rows(app))
    return {"token": token}


def service_v1(c, ctx, apps: list, other: dict):
    c.step("v1:create")
    app, auth = published_app(c, ctx, apps, "v1", ye.v1_graph(ctx))
    jobs.mail_reset(c)
    c.step("v1:run")
    token, run_id, form_id = service_run(c, ctx, auth, "Minh")
    c.action("mail-wait", {"count": 1})
    ye.mail_wait({"count": 1}, timeout=30)
    c.state("v1:paused", rows=ye.form_rows(app) + ye.form_children([form_id] if form_id else []), mail=[ye.mail_box(ctx)])
    c.step("v1:read")
    c.get(f"/v1/form/human_input/{token}", headers=auth, expect=None)
    c.get(f"/api/form/human_input/{token}", expect=None)
    c.step("v1:bad-answers")
    user = f"parity-{ctx.nonce}"
    if other.get("token"):  # a form of another app
        c.post(f"/v1/form/human_input/{other['token']}", headers=auth, json={"inputs": {}, "action": "approve", "user": user}, expect=None)
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "x"}, "action": "khong_co", "user": user}, expect=None)
    c.step("v1:submit")
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "qua api"}, "action": "approve", "user": user}, expect=None)
    c.post(f"/v1/form/human_input/{token}", headers=auth, json={"inputs": {"note": "lần hai"}, "action": "approve", "user": user}, expect=None)
    c.step("v1:resumed")
    wait_run(c, app, run_id)
    c.state("v1:resumed", rows=ye.form_rows(app) + ye.form_children([form_id] if form_id else []))


def timeouts(c, ctx, apps: list):
    c.step("timeout:create")
    app, auth = published_app(c, ctx, apps, "timeout", v2_timeout_graph())
    c.step("timeout:node")
    _, run_id, _ = service_run(c, ctx, auth, "Hoa")
    if run_id:
        jobs.sql(c, f"update hitlv2_forms set expiration_time = now() at time zone 'utc' - interval '1 minute' where workflow_run_id = '{run_id}'")
        jobs.job(c, TIMEOUT_JOB)
        wait_run(c, app, run_id)
    c.state("timeout:node", rows=ye.form_rows(app))
    c.step("timeout:global")
    _, late_run, _ = service_run(c, ctx, auth, "Bình")
    if late_run:
        jobs.sql(c, "update hitlv2_forms set global_timeout_deadline = now() at time zone 'utc' - interval '1 minute' "
                    f"where workflow_run_id = '{late_run}'")
        jobs.job(c, TIMEOUT_JOB)
        wait_run(c, app, late_run)
        c.get(f"/v1/workflows/run/{late_run}", headers=auth, expect=None)
    c.state("timeout:global", rows=ye.form_rows(app))


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    apps: list[str] = []
    try:
        webhook_debug(c, ctx, apps)
        other = service_v2(c, ctx, apps)
        service_v1(c, ctx, apps, other)
        timeouts(c, ctx, apps)
    finally:
        c.step("delete:apps")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
