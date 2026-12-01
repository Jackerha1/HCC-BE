"""Flow (yd): triggers in workspace B. A workflow started by a webhook (draft webhook info, publish, the
app's trigger list, enable and disable, calls to /triggers/webhook/<id> with good and bad requests, the
debug webhook while the draft listens), a workflow started by a schedule (the plan, then the poller
job run by name on both sides after the plan is moved due), and the plugin trigger routes, which only
answer errors without a trigger plugin. Internal rows (app triggers, webhook and schedule rows, trigger
logs, runs) are compared through state snapshots. See flows/yd-triggers.md."""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.toolsteps import W
from paritylib.wf import Graph, end_outputs

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
TP = f"{W}/trigger-provider"
POLLER = "schedule.workflow_schedule_task.poll_workflow_schedules"


def rows(app: str) -> list:
    """Rows of one app the trigger steps write (compared after each step)."""
    by_app = [{"table": t, "column": "app_id", "ids": [app]} for t in
              ("app_triggers", "workflow_webhook_triggers", "workflow_schedule_plans", "workflow_trigger_logs", "workflow_plugin_triggers")]
    runs = {"table": "workflow_runs", "column": "app_id", "ids": [app],
            "columns": ["id", "workflow_id", "type", "triggered_from", "version", "inputs", "status", "outputs", "error",
                        "total_steps", "created_by_role", "exceptions_count"]}
    return by_app + [runs]


def plugin_routes(c):
    c.step("plugin:lists")
    c.get(f"{W}/triggers", expect=None)
    provider = "langgenius/khong_co/khong_co"
    c.step("plugin:provider")
    for path in ("info", "icon", "oauth/client", "subscriptions/list", "subscriptions/oauth/authorize",
                 "subscriptions/builder/00000000-0000-0000-0000-000000000000",
                 "subscriptions/builder/logs/00000000-0000-0000-0000-000000000000"):
        c.get(f"{TP}/{provider}/{path}", expect=None)
    c.post(f"{TP}/{provider}/oauth/client", json={"client_params": {}, "enabled": False}, expect=None)
    c.delete(f"{TP}/{provider}/oauth/client", expect=None)
    c.post(f"{TP}/{provider}/subscriptions/builder/create", json={"credential_type": "api-key"}, expect=None)
    for path in ("update", "verify-and-update", "build"):
        target = f"{TP}/{provider}/subscriptions/builder/{path}/00000000-0000-0000-0000-000000000000"
        c.post(target, json={"name": "x", "parameters": {}, "properties": {}, "credentials": {}}, expect=None)
    c.post(f"{TP}/{provider}/subscriptions/verify/00000000-0000-0000-0000-000000000000", json={"credentials": {}}, expect=None)
    c.post(f"{TP}/00000000-0000-0000-0000-000000000000/subscriptions/update", json={"name": "x"}, expect=None)
    c.post(f"{TP}/00000000-0000-0000-0000-000000000000/subscriptions/delete", json={}, expect=None)
    c.get(f"/console/api/oauth/plugin/{provider}/trigger/callback", expect=None)
    c.step("plugin:endpoint")
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        c.request(method, "/triggers/plugin/khongco0123456789abcdef", expect=None)


def webhook_graph(status_code: int = 200, response_body: str = "") -> dict:
    g = Graph()
    g.node("wh", "trigger-webhook", "Webhook", method="POST", content_type="application/json",
           headers=[{"name": "X-Nguon", "required": False}], params=[{"name": "lan", "required": False}],
           body=[{"name": "city", "type": "string", "required": True}, {"name": "days", "type": "number", "required": False}],
           status_code=status_code, response_body=response_body, async_mode=True, variables=[])
    g.node("tpl", "template-transform", "Câu", template="Webhook: {{ city }} / {{ days }}",
           variables=[{"variable": "city", "value_selector": ["wh", "city"]}, {"variable": "days", "value_selector": ["wh", "days"]}])
    g.node("end", "end", outputs=end_outputs(("sentence", "tpl", "output")))
    g.chain("wh", "tpl", "end")
    return g.build()


def schedule_graph(cron: str = "0 3 1 1 *") -> dict:
    g = Graph()
    g.node("sch", "trigger-schedule", "Lịch", mode="cron", cron_expression=cron, timezone="Asia/Ho_Chi_Minh", frequency="daily",
           visual_config={"time": "3:00 AM", "weekdays": [], "on_minute": 0, "monthly_days": []})
    g.node("tpl", "template-transform", "Câu", template="Chạy theo lịch", variables=[])
    g.node("end", "end", outputs=end_outputs(("sentence", "tpl", "output")))
    g.chain("sch", "tpl", "end")
    return g.build()


def call_webhook(c, path: str, **kw):
    """Webhook calls come from outside the console: no session cookie (it would show in the run inputs)."""
    return c.as_actor("caller").post(path, expect=None, **kw)


def webhook_app(c, ctx, apps: list):
    c.step("webhook:create")
    app = wf.create_app(c, f"parity yd webhook {ctx.nonce}", "workflow")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    draft = wf.Draft(c, app)
    draft.sync(webhook_graph())
    c.step("webhook:info")
    info = c.get(f"{base}/workflows/triggers/webhook", params={"node_id": "wh"}, expect=None)
    c.get(f"{base}/workflows/triggers/webhook", params={"node_id": "khong_co"}, expect=None)
    c.get(f"{base}/workflows/triggers/webhook", expect=None)
    data = info.json() if info.status_code == 200 else {}
    hook = data.get("webhook_id") or ""
    c.get(f"{base}/triggers", expect=None)
    c.state("webhook:draft", rows=rows(app))

    c.step("webhook:before-publish")
    if hook:
        call_webhook(c, f"/triggers/webhook/{hook}", json={"city": "Huế"})

    c.step("webhook:publish")
    toolsteps.publish(c, app)
    c.get(f"{base}/triggers", expect=None)
    c.get(f"{base}/workflows/triggers/webhook", params={"node_id": "wh"}, expect=None)
    c.state("webhook:published", rows=rows(app))

    c.step("webhook:call")
    if hook:
        call_webhook(c, f"/triggers/webhook/{hook}", json={"city": "Huế", "days": 3}, params={"lan": "1"}, headers={"X-Nguon": "thu"})
        c.state("webhook:called", rows=rows(app))
        time.sleep(1.1)
        call_webhook(c, f"/triggers/webhook/{hook}", json={"days": 3})  # required field missing
        call_webhook(c, f"/triggers/webhook/{hook}", content=b"city=Hue", headers={"Content-Type": "application/x-www-form-urlencoded"})
        call_webhook(c, f"/triggers/webhook/{hook}", content=b"{khong", headers={"Content-Type": "application/json"})
        caller = c.as_actor("caller")
        caller.get(f"/triggers/webhook/{hook}", expect=None)
        caller.put(f"/triggers/webhook/{hook}", json={"city": "Huế"}, expect=None)
        caller.patch(f"/triggers/webhook/{hook}", json={"city": "Huế"}, expect=None)
        caller.delete(f"/triggers/webhook/{hook}", expect=None)
        call_webhook(c, "/triggers/webhook/khongco0123456789abcdef", json={"city": "Huế"})
        c.state("webhook:bad-calls", rows=rows(app))
    c.step("webhook:runs")
    c.get(f"{base}/workflow-runs", params={"limit": 20}, expect=None)
    c.get(f"{base}/workflow-runs", params={"limit": 20, "triggered_from": "webhook"}, expect=None)
    c.get(f"{base}/workflow-app-logs", expect=None)

    c.step("webhook:disable")
    triggers = c.get(f"{base}/triggers", expect=None).json() or {}
    items = triggers.get("data") if isinstance(triggers, dict) else triggers
    trigger_id = (items or [{}])[0].get("id") if items else None
    c.post(f"{base}/trigger-enable", json={"trigger_id": trigger_id, "enable_trigger": False}, expect=None)
    c.get(f"{base}/triggers", expect=None)
    if hook:
        call_webhook(c, f"/triggers/webhook/{hook}", json={"city": "Hà Nội"})
    c.post(f"{base}/trigger-enable", json={"trigger_id": trigger_id, "enable_trigger": True}, expect=None)
    c.post(f"{base}/trigger-enable", json={"trigger_id": "00000000-0000-0000-0000-000000000000", "enable_trigger": True}, expect=None)
    c.post(f"{base}/trigger-enable", json={}, expect=None)
    c.state("webhook:toggled", rows=rows(app))

    c.step("webhook:debug")
    listening = c.start_async("listen", "POST", f"{draft.base}/trigger/run", json={"node_id": "wh"})
    listening.wait_first()
    time.sleep(1)
    if hook:
        c.as_actor("caller").post(f"/triggers/webhook-debug/{hook}", json={"city": "Cần Thơ", "days": 1}, wait="listen", expect=None)
    listening.join()
    c.as_actor("caller").post(f"/triggers/webhook-debug/{hook or 'khongco0123456789abcdef'}", json={"city": "Cần Thơ"},
                              expect=None)  # nobody listens
    c.post(f"{draft.base}/trigger/run-all", json={"node_ids": ["wh"]}, expect=None)
    c.step("webhook:custom-response")
    draft.sync(webhook_graph(202, '{"nhan": "ok"}'))
    toolsteps.publish(c, app)
    if hook:
        call_webhook(c, f"/triggers/webhook/{hook}", json={"city": "Đà Lạt"})
    c.state("webhook:republished", rows=rows(app))
    return app


def schedule_app(c, ctx, apps: list):
    c.step("schedule:create")
    app = wf.create_app(c, f"parity yd schedule {ctx.nonce}", "workflow")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    draft = wf.Draft(c, app)
    draft.sync(schedule_graph())
    c.get(f"{base}/triggers", expect=None)
    c.step("schedule:publish")
    toolsteps.publish(c, app)
    c.get(f"{base}/triggers", expect=None)
    c.state("schedule:published", rows=rows(app))
    c.step("schedule:due")
    jobs.sql(c, f"update workflow_schedule_plans set next_run_at = now() at time zone 'utc' - interval '1 minute' where app_id = '{app}'")
    jobs.job(c, POLLER)
    c.state("schedule:polled", rows=rows(app))
    c.get(f"{base}/workflow-runs", params={"limit": 20}, expect=None)
    c.step("schedule:not-due")
    jobs.job(c, POLLER)
    c.state("schedule:polled-again", rows=rows(app))
    c.step("schedule:disabled")
    triggers = c.get(f"{base}/triggers", expect=None).json() or {}
    items = triggers.get("data") if isinstance(triggers, dict) else triggers
    trigger_id = (items or [{}])[0].get("id") if items else None
    c.post(f"{base}/trigger-enable", json={"trigger_id": trigger_id, "enable_trigger": False}, expect=None)
    jobs.sql(c, f"update workflow_schedule_plans set next_run_at = now() at time zone 'utc' - interval '1 minute' where app_id = '{app}'")
    jobs.job(c, POLLER)
    c.state("schedule:disabled", rows=rows(app))
    c.step("schedule:change")
    c.post(f"{base}/trigger-enable", json={"trigger_id": trigger_id, "enable_trigger": True}, expect=None)
    draft.read()
    draft.sync(schedule_graph("30 6 * * 1"))
    toolsteps.publish(c, app)
    c.state("schedule:changed", rows=rows(app))
    return app


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    apps: list[str] = []
    try:
        plugin_routes(c)
        webhook_app(c, ctx, apps)
        schedule_app(c, ctx, apps)
    finally:
        c.step("delete:apps")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
        for index, app in enumerate(apps):
            c.state(f"deleted:{index}", rows=rows(app))
