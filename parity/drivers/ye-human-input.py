"""Flow (ye): human input in workspace B. A version-1 human-input node that delivers its form in the web
app and by mail (the fake SMTP server catches it): the paused run, the form behind each token (console,
web app, Service API), file upload tokens, submitting, the resumed run and its event stream, and a form
left to expire (the timeout job run by name after the form is moved past its deadline). A version-2
node in a published app run through the Service API, its v2 form routes, and the workspace settings of
human-input v2 (channels, contacts, IM), which this edition mostly refuses. Internal rows and mail are
compared through state snapshots. See flows/ye-human-input.md."""

import re
import time

import httpx
from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.wf import Graph, end_outputs, var

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
H = "/console/api/workspaces/current/human-input/v2"
TIMEOUT_JOB = "human_input_form_timeout.check_and_resume"
ZERO = "00000000-0000-0000-0000-000000000000"
NOTE = {"type": "paragraph", "output_variable_name": "note", "default": {"type": "constant", "value": "", "selector": []}}
ACTIONS_UI = [{"id": "approve", "title": "Duyệt", "button_style": "primary"}, {"id": "reject", "title": "Từ chối", "button_style": "default"}]


def mail_box(ctx) -> str:
    return f"duyet-{ctx.nonce}@hcc.test"


def form_rows(app: str) -> list:
    return [{"table": "human_input_forms", "column": "app_id", "ids": [app]},
            {"table": "hitlv2_forms", "column": "app_id", "ids": [app]},
            {"table": "workflow_runs", "column": "app_id", "ids": [app],
             "columns": ["id", "triggered_from", "status", "outputs", "error", "total_steps", "created_by_role", "exceptions_count"]},
            {"table": "workflow_node_executions", "column": "app_id", "ids": [app],
             "columns": ["node_id", "node_type", "status", "outputs", "error", "triggered_from"]}]


def form_children(form_ids: list) -> list:
    return [{"table": "human_input_form_deliveries", "column": "form_id", "ids": form_ids},
            # the web app and the mail recipient rows differ only by ids and token: compared by their content
            {"table": "human_input_form_recipients", "column": "form_id", "ids": form_ids, "columns": ["recipient_type", "recipient_payload"]},
            {"table": "hitlv2_recipients", "column": "form_id", "ids": form_ids},
            {"table": "hitlv2_deliveries", "column": "form_id", "ids": form_ids,
             "columns": ["id", "recipient_id", "auth_type", "target_type", "target_snapshot"]}]


def v1_graph(ctx, timeout: int = 1, unit: str = "hour") -> dict:
    g = Graph()
    g.node("start", "start", variables=[var("name")])
    methods = [{"id": "11111111-1111-4111-8111-111111111111", "type": "webapp", "enabled": True},
               {"id": "22222222-2222-4222-8222-222222222222", "type": "email", "enabled": True,
                "config": {"recipients": {"whole_workspace": False, "items": [{"type": "external", "email": mail_box(ctx)}]},
                           "subject": "Cần duyệt yêu cầu của {{#start.name#}}", "body": "Mở biểu mẫu: {{#url#}}", "debug_mode": False}}]
    g.node("hi", "human-input", "Duyệt", version="1", form_content="Yêu cầu của {{#start.name#}}.\n\nGhi chú: {{#$output.note#}}",
           inputs=[NOTE], user_actions=ACTIONS_UI, delivery_methods=methods, timeout=timeout, timeout_unit=unit)
    g.node("yes", "template-transform", "Đồng ý", template="duyệt: {{ note }}", variables=[{"variable": "note", "value_selector": ["hi", "note"]}])
    g.node("no", "template-transform", "Không", template="từ chối", variables=[])
    g.node("late", "template-transform", "Quá hạn", template="quá hạn", variables=[])
    g.node("end", "end", outputs=end_outputs(("yes", "yes", "output"), ("no", "no", "output"), ("late", "late", "output")))
    g.edge("start", "hi")
    g.edge("hi", "yes", "approve")
    g.edge("hi", "no", "reject")
    g.edge("hi", "late", "__timeout")
    for node in ("yes", "no", "late"):
        g.edge(node, "end")
    return g.build()


def v2_graph() -> dict:
    g = Graph()
    g.node("start", "start", variables=[var("name")])
    g.node("hi", "human-input", "Duyệt v2", version="2", form_content="Đơn của {{#start.name#}}. {{#$output.note#}}", inputs=[NOTE],
           user_actions=ACTIONS_UI, recipients_spec=[{"type": "initiator"}],
           message_template={"subject": "Cần duyệt", "body": "Mở: {{#url#}}"}, debug_mode={"enabled": False, "channels": []},
           timeout=2, timeout_unit="hour")
    g.node("yes", "template-transform", "Đồng ý", template="v2: {{ note }}", variables=[{"variable": "note", "value_selector": ["hi", "note"]}])
    g.node("no", "template-transform", "Không", template="v2 từ chối", variables=[])
    g.node("end", "end", outputs=end_outputs(("yes", "yes", "output"), ("no", "no", "output")))
    g.edge("start", "hi")
    g.edge("hi", "yes", "approve")
    g.edge("hi", "no", "reject")
    g.edge("yes", "end")
    g.edge("no", "end")
    return g.build()


def workspace_settings(c):
    c.step("v2:start")
    if c.get(f"{H}/contacts").json().get("data"):
        raise RuntimeError("workspace B has human-input contacts left; remove them before recording")
    c.step("v2:lists")
    for path in ("channel-providers", "channels", "test-channels", "contacts", "contacts/batch", "contact-options", "contact-options/batch",
                 "im-identities", "organization-candidates", "im-sync-runs/latest", "im-sync-runs/latest/results", f"contacts/{ZERO}"):
        c.get(f"{H}/{path}", expect=None)
    c.step("v2:email-channel")
    email = {"provider": "smtp", "sender_email": "parity@hcc.test", "sender_name": "Parity", "credentials": {}}
    c.post(f"{H}/channels/email", json=email, expect=None)
    c.post(f"{H}/channels/email/test", json={**email, "recipient": "x@hcc.test"}, expect=None)
    c.get(f"{H}/channels/email/{ZERO}", expect=None)
    c.put(f"{H}/channels/email/{ZERO}", json=email, expect=None)
    c.post(f"{H}/channels/email/{ZERO}/test", json={"recipient": "x@hcc.test"}, expect=None)
    c.delete(f"{H}/channels/email/{ZERO}", expect=None)
    c.step("v2:im-channel")
    im = {"provider": "slack", "connection_mode": "custom_app", "credentials": {}}
    c.post(f"{H}/channels/im", json=im, expect=None)
    c.post(f"{H}/channels/im/test", json=im, expect=None)
    c.get(f"{H}/channels/im/{ZERO}", expect=None)
    c.put(f"{H}/channels/im/{ZERO}", json=im, expect=None)
    c.post(f"{H}/channels/im/{ZERO}/replacement", json=im, expect=None)
    c.post(f"{H}/channels/im/{ZERO}/test", json={}, expect=None)
    c.delete(f"{H}/channels/im/{ZERO}", expect=None)
    c.step("v2:contacts")
    created = c.post(f"{H}/contacts/external", json={"name": "Khách", "email": "khach@hcc.test"}, expect=None)
    contact = ((created.json() or {}).get("contact") or {}).get("id") if created.status_code < 300 else None
    c.get(f"{H}/contacts", expect=None)
    c.get(f"{H}/contact-options", expect=None)
    if contact:
        c.get(f"{H}/contacts/{contact}", expect=None)
        c.patch(f"{H}/contacts/external/{contact}", json={"name": "Khách đã sửa"}, expect=None)
        c.get(f"{H}/contacts/batch", params={"ids": contact}, expect=None)
    c.patch(f"{H}/contacts/external/{ZERO}", json={"name": "Khách 2"}, expect=None)
    c.post(f"{H}/contacts/platform", json={"account_ids": [ZERO]}, expect=None)
    c.post(f"{H}/contacts/remove", json={"contact_ids": [ZERO]}, expect=None)
    c.put(f"{H}/contacts/{ZERO}/im-bindings", json={"bindings": []}, expect=None)
    c.delete(f"{H}/contacts/{ZERO}/im-bindings", expect=None)
    c.put(f"{H}/contacts/{ZERO}/im-override", json={}, expect=None)
    c.delete(f"{H}/contacts/{ZERO}/im-override", expect=None)
    c.post(f"{H}/im-sync-runs", json={}, expect=None)
    c.post(f"{H}/node-data-migration", json={}, expect=None)
    c.post("/callbacks/human-input/v2/im/khongco", json={}, expect=None)
    if contact:
        c.post(f"{H}/contacts/remove", json={"contact_ids": [contact]}, expect=None)
    c.get(f"{H}/contacts", expect=None)


def first_event(resp, name: str) -> dict:
    return next((e.get("data") or {} for e in wf.sse_events(resp) if e.get("event") == name), {})


def mail_token(ctx) -> str | None:
    """The form token in the mail the fake SMTP server caught for this run's address (link /form/<token>)."""
    for message in reversed(httpx.get("http://127.0.0.1:8095/messages", timeout=10).json()):
        if mail_box(ctx) in (message.get("to") or []):
            found = re.search(r"/form/([A-Za-z0-9_\-]+)", message.get("html") or message.get("text") or "")
            if found:
                return found.group(1)
    return None


def mail_wait(args: dict, runner=None, timeout: float = 60):
    """Action `mail-wait`: wait until the fake SMTP server holds `count` messages."""
    started = time.time()
    while time.time() - started < timeout:
        if len(httpx.get("http://127.0.0.1:8095/messages", timeout=10).json()) >= args["count"]:
            return
        time.sleep(0.5)


ACTIONS["mail-wait"] = mail_wait


def v1_app(c, ctx, apps: list):
    c.step("v1:create")
    app = wf.create_app(c, f"parity ye v1 {ctx.nonce}", "workflow")
    apps.append(app)
    draft = wf.Draft(c, app)
    draft.sync(v1_graph(ctx))
    jobs.mail_reset(c)

    c.step("v1:run")
    paused = draft.run({"name": "Lan"})
    required = first_event(paused, "human_input_required")
    run_id = wf.run_id(paused)
    token, form_id = required.get("form_token"), required.get("form_id")
    c.action("mail-wait", {"count": 1})
    mail_wait({"count": 1})
    c.state("v1:paused", rows=form_rows(app) + form_children([form_id] if form_id else []), mail=[mail_box(ctx)])
    c.get(f"/console/api/workflow/{run_id}/pause-details")

    c.step("v1:forms")
    emailed = mail_token(ctx)
    toolsteps.publish(c, app)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    for t in filter(None, (token, emailed)):
        c.get(f"/console/api/form/human_input/{t}", expect=None)
        c.get(f"/api/form/human_input/{t}", expect=None)
        c.get(f"/v1/form/human_input/{t}", headers={"Authorization": f"Bearer {key}"}, expect=None)
    c.get("/api/form/human_input/khongco", expect=None)
    c.step("v1:upload")
    if emailed:
        up = c.post(f"/api/form/human_input/{emailed}/upload-token", json={}, expect=None)
        upload_token = (up.json() or {}).get("upload_token") if up.headers.get("content-type", "").startswith("application/json") else None
        c.post("/api/human-input-forms/files", files={"file": ("ghi-chu.txt", "ghi chú".encode(), "text/plain")},
               headers={"X-Upload-Token": upload_token or ""}, expect=None)
        c.post("/api/human-input-forms/files", files={"file": ("ghi-chu.txt", b"x", "text/plain")}, expect=None)

    c.step("v1:submit")
    target = emailed or token
    c.post(f"/api/form/human_input/{target}", json={"inputs": {"note": "đồng ý qua mail"}, "action": "approve"}, expect=None)
    c.post(f"/api/form/human_input/{target}", json={"inputs": {"note": "lần hai"}, "action": "approve"}, expect=None)
    c.post(f"/console/api/form/human_input/{token}", json={"inputs": {"note": "x"}, "action": "approve"}, expect=None)
    c.step("v1:resumed")
    c.poll(f"/console/api/apps/{app}/workflow-runs/{run_id}", lambda d: d.get("status") not in ("running", "paused"), interval=1, timeout=120)
    wf.inspect_run(c, app, run_id)
    c.get(f"/console/api/workflow/{run_id}/events", expect=None)
    c.get(f"/console/api/workflow/{run_id}/pause-details")
    c.state("v1:resumed", rows=form_rows(app) + form_children([form_id] if form_id else []))

    c.step("v1:timeout")
    jobs.mail_reset(c)
    late = draft.run({"name": "Minh"})
    late_run, late_form = wf.run_id(late), first_event(late, "human_input_required").get("form_id")
    c.action("mail-wait", {"count": 1})
    mail_wait({"count": 1})
    jobs.sql(c, f"update human_input_forms set expiration_time = now() at time zone 'utc' - interval '1 minute' where workflow_run_id = '{late_run}'")
    jobs.job(c, TIMEOUT_JOB)
    c.poll(f"/console/api/apps/{app}/workflow-runs/{late_run}", lambda d: d.get("status") not in ("running", "paused"), interval=1, timeout=120,
           expect=None)
    wf.inspect_run(c, app, late_run)
    c.state("v1:timed-out", rows=form_rows(app) + form_children([late_form] if late_form else []), mail=[mail_box(ctx)])
    c.post(f"/api/form/human_input/{mail_token(ctx) or 'khongco'}", json={"inputs": {"note": "muộn"}, "action": "approve"}, expect=None)

    c.step("v1:message-template")
    body = {"inputs": {"hi.#start.name#": "Lan"}, "delivery_method_id": "22222222-2222-4222-8222-222222222222"}
    c.post(f"{draft.base}/human-input/nodes/hi/message-template/test", json=body, expect=None)
    c.post(f"{draft.base}/human-input/nodes/hi/delivery-test", json=body, expect=None)
    c.action("mail-wait", {"count": 1})
    mail_wait({"count": 1}, timeout=10)
    c.state("v1:test-mail", mail=[mail_box(ctx)])


class Visitor:
    """A web app visitor: own cookies, the app code and passport on every request (as in flow v)."""

    def __init__(self, c, code: str):
        self.parent, self.code, self.token = c, code, None
        self.client = c.as_actor("visitor")

    def headers(self) -> dict:
        return {"X-App-Code": self.code, **({"X-App-Passport": self.token} if self.token else {})}

    def call(self, method: str, path: str, **kw):
        self.client.step_name = self.parent.step_name
        return self.client.request(method, path, headers=self.headers(), expect=kw.pop("expect", None), **kw)

    def passport(self):
        resp = self.call("GET", "/api/passport")
        if resp.status_code == 200:
            self.token = resp.json().get("access_token")


def v2_app(c, ctx, apps: list):
    c.step("v2:create")
    app = wf.create_app(c, f"parity ye v2 {ctx.nonce}", "workflow")
    apps.append(app)
    draft = wf.Draft(c, app)
    draft.sync(v2_graph())
    toolsteps.publish(c, app)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    auth = {"Authorization": f"Bearer {key}"}
    visitor = Visitor(c, c.get(f"/console/api/apps/{app}").json()["site"]["code"])
    visitor.passport()

    c.step("v2:web-run")
    paused = visitor.call("POST", "/api/workflows/run", json={"inputs": {"name": "Hoa"}, "files": []})
    required = first_event(paused, "human_input_required")
    token, run_id = required.get("form_token"), wf.run_id(paused)
    c.state("v2:paused", rows=form_rows(app))
    c.get(f"/console/api/workflow/{run_id}/pause-details", expect=None)
    c.step("v2:forms")
    if token:
        visitor.call("GET", f"/api/form/human-input/v2/{token}")
        visitor.call("POST", f"/api/form/human-input/v2/{token}/upload-token", json={})
        c.get(f"/api/form/human-input/v2/{token}", expect=None)  # without the visitor's passport
        c.get(f"/api/form/human-input/v2/public/{token}", expect=None)
        c.post(f"/api/form/human-input/v2/public/{token}/access-request", json={"email": "x@hcc.test"}, expect=None)
        c.post(f"/api/form/human-input/v2/public/{token}/upload-token", json={}, expect=None)
        c.get(f"/console/api/form/human-input/v2/{token}", expect=None)
        c.get(f"/v1/form/human_input/{token}", headers=auth, expect=None)
    visitor.call("POST", "/api/human-input/v2/files", files={"file": ("a.txt", b"x", "text/plain")})
    visitor.call("POST", "/api/human-input/v2/files/remote", json={"url": f"{toolsteps.FAKE_HTTP}/text"})
    visitor.call("GET", "/api/form/human-input/v2/khongco")
    c.step("v2:submit")
    if token:
        visitor.call("POST", f"/api/form/human-input/v2/{token}", json={"inputs": {"note": "ok v2"}, "action": "approve"})
        visitor.call("POST", f"/api/form/human-input/v2/{token}", json={"inputs": {"note": "lần hai"}, "action": "approve"})
    c.step("v2:resumed")
    if run_id:
        c.poll(f"/console/api/apps/{app}/workflow-runs/{run_id}", lambda d: d.get("status") not in ("running", "paused"), interval=1,
               timeout=120, expect=None)
        visitor.call("GET", f"/api/workflow/{run_id}/events")
    c.state("v2:resumed", rows=form_rows(app))

    c.step("v2:service-run")
    service = c.post("/v1/workflows/run", json={"inputs": {"name": "Lan"}, "response_mode": "blocking", "user": f"parity-{ctx.nonce}"},
                     headers=auth, expect=None)
    data = (service.json() or {}).get("data") or {} if service.headers.get("content-type", "").startswith("application/json") else {}
    service_run = data.get("id")
    c.get(f"/v1/workflows/run/{service_run}", headers=auth, expect=None)
    c.state("v2:service-paused", rows=form_rows(app))

    c.step("v2:chatflow-template")
    chat = wf.create_app(c, f"parity ye chat {ctx.nonce}", "advanced-chat")
    apps.append(chat)
    base = f"/console/api/apps/{chat}/advanced-chat/workflows/draft"
    c.post(f"{base}/human-input/nodes/hi/message-template/test", json={"inputs": {}}, expect=None)


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    apps: list[str] = []
    try:
        workspace_settings(c)
        v1_app(c, ctx, apps)
        v2_app(c, ctx, apps)
    finally:
        c.step("delete:apps")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
