"""web-human-input-form: the human input forms of a paused run, by token (spec-05g §10).

Version 1 (a human-input node that delivers its form in the web app and by mail): the form inside the public workflow
web app, submitted there; a second run whose form is opened from the mail's link (/form/<token>) in another tab and
answered there, the web app's run going on by itself; the link opened again once answered. Version 2 (a one-time email
recipient): the mail's link (/form-v2/<token>) opens the public form, which asks for a code sent by mail, then the run
goes on.

Prepared after signing in to the console (not recorded): the two published workflows; fake-smtp emptied. Dify runs with
APP_WEB_URL (PARITY_APP_WEB_URL=http://localhost:8090 parity sides up), which the links of the mails use. The paused
run's event stream (GET /api/workflow/<run>/events) stays open while the page waits.
"""

from paritylib import webseed
from paritylib.wf import Graph, end_outputs, var

V1, V2 = "Duyệt hồ sơ", "Duyệt hồ sơ qua mail"
MAIL_V1, MAIL_V2 = "nguoi-duyet@example.com", "nguoi-duyet-2@example.com"
NOTE = {"type": "paragraph", "output_variable_name": "ghi_chu", "default": {"type": "constant", "value": "", "selector": []}}
ACTIONS = [{"id": "dong_y", "title": "Đồng ý", "button_style": "primary"},
           {"id": "tu_choi", "title": "Từ chối", "button_style": "default"}]
APP_WEB = "http://localhost:8090"  # APP_WEB_URL of the recording


def _graph(version: str) -> dict:
    g = Graph()
    g.node("start", "start", "User Input", variables=[var("ma_ho_so", label="Mã hồ sơ")])
    if version == "1":
        methods = [{"id": "11111111-1111-4111-8111-111111111111", "type": "webapp", "enabled": True},
                   {"id": "22222222-2222-4222-8222-222222222222", "type": "email", "enabled": True,
                    "config": {"recipients": {"whole_workspace": False, "items": [{"type": "external", "email": MAIL_V1}]},
                               "subject": "Hồ sơ cần duyệt", "body": "Mở biểu mẫu: {{#url#}}", "debug_mode": False}}]
        g.node("duyet", "human-input", V1, version="1",
               form_content="Hồ sơ {{#start.ma_ho_so#}} cần duyệt.\n\nGhi chú: {{#$output.ghi_chu#}}",
               inputs=[NOTE], user_actions=ACTIONS, delivery_methods=methods, timeout=1, timeout_unit="day")
    else:
        g.node("duyet", "human-input", V2, version="2",
               form_content="Hồ sơ {{#start.ma_ho_so#}} cần duyệt. Ghi chú:\n{{#$output.ghi_chu#}}",
               inputs=[NOTE], user_actions=ACTIONS, recipients_spec=[{"type": "onetime_email", "email": MAIL_V2}],
               message_template={"subject": "Hồ sơ cần duyệt", "body": "Mở biểu mẫu: {{#url#}}"},
               debug_mode={"enabled": False, "channels": []}, timeout=1, timeout_unit="day")
    g.node("dong_y", "template-transform", "Đã duyệt", template="Đã duyệt: {{ ghi_chu }}",
           variables=[{"variable": "ghi_chu", "value_selector": ["duyet", "ghi_chu"]}])
    g.node("tu_choi", "template-transform", "Từ chối", template="Không duyệt: {{ ghi_chu }}",
           variables=[{"variable": "ghi_chu", "value_selector": ["duyet", "ghi_chu"]}])
    g.node("end", "end", "Output", outputs=end_outputs(("ket_qua", "dong_y", "output"), ("tu_choi", "tu_choi", "output")))
    g.edge("start", "duyet")
    g.edge("duyet", "dong_y", "dong_y")
    g.edge("duyet", "tu_choi", "tu_choi")
    g.edge("dong_y", "end")
    g.edge("tu_choi", "end")
    return g.build()


def _published(w, name: str, version: str) -> str:
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": name, "mode": "workflow", "icon_type": "emoji", "icon": "✅", "icon_background": "#E0F2FE",
        "description": ""})["id"]
    w.seed("POST", f"/console/api/apps/{app_id}/workflows/draft",
           json={"graph": _graph(version), "features": {}, "conversation_variables": []})
    w.seed("POST", f"/console/api/apps/{app_id}/workflows/publish", json={})
    return webseed.site_code(w, app_id)


def run(w, ctx):
    page = w.page
    w.login()
    code_v1, code_v2 = _published(w, V1, "1"), _published(w, V2, "2")
    webseed.reset_mail()
    w.ignore_settle.append("/api/workflow/*/events")  # a paused run's event stream stays open
    box = page.get_by_role("textbox", name="Mã hồ sơ")

    # ---- version 1: the form inside the web app
    with w.step("v1:open"):
        w.goto(f"/workflow/{code_v1}")
        box.wait_for()
    with w.step("v1:run", quiet=1.5, timeout=90):
        box.fill("HS-001")
        page.get_by_role("button", name="Execute").click()
        page.get_by_role("img", name="Workflow Process paused").wait_for(timeout=60_000)
        page.get_by_role("button", name="Đồng ý").wait_for()
    w.shot("v1-webapp-form")
    with w.step("v1:submit", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="ghi_chu").fill("Đủ giấy tờ")
        page.get_by_role("button", name="Đồng ý").click()
        page.get_by_text("Đã duyệt: Đủ giấy tờ").wait_for(timeout=60_000)
    w.shot("v1-webapp-done")

    # ---- version 1: the mail's link, in another tab
    with w.step("v1:run-2", quiet=1.5, timeout=90):
        page.get_by_role("button", name="Clear").click()
        box.fill("HS-002")
        page.get_by_role("button", name="Execute").click()
        page.get_by_role("img", name="Workflow Process paused").wait_for(timeout=60_000)
    link_v1 = webseed.mail_link(MAIL_V1, f"{APP_WEB}/form/", count=2)  # the second run's mail
    form = w.context.new_page()
    with w.step("form:open"):
        form.goto(link_v1)
        form.get_by_role("button", name="Từ chối").wait_for()
    w.shot("form-v1", page=form)
    with w.step("form:reject", quiet=1.5, timeout=90):
        form.get_by_role("textbox", name="Ghi chú:").fill("Thiếu giấy khám sức khỏe")
        form.get_by_role("button", name="Từ chối").click()
        form.get_by_role("heading", name="Thanks!").wait_for()
        page.get_by_text("Không duyệt: Thiếu giấy khám sức khỏe").wait_for(timeout=60_000)  # the web app's run went on
    w.shot("form-v1-done", page=form)
    w.shot("v1-webapp-resumed")
    with w.step("form:again"):
        form.reload()
        form.get_by_role("heading", name="Sorry!").wait_for()
    w.shot("form-v1-again", page=form)

    # ---- version 2: a one-time email recipient, a code by mail
    with w.step("v2:open"):
        w.goto(f"/workflow/{code_v2}")
        box.wait_for()
    with w.step("v2:run", quiet=1.5, timeout=90):
        box.fill("HS-003")
        page.get_by_role("button", name="Execute").click()
        page.get_by_role("img", name="Workflow Process paused").wait_for(timeout=60_000)
    link_v2 = webseed.mail_link(MAIL_V2, f"{APP_WEB}/form-v2/")
    with w.step("form-v2:open"):
        form.goto(link_v2)
        form.get_by_role("textbox", name="Email verification code").wait_for()
    w.shot("form-v2", page=form)
    code = webseed.mail_code(MAIL_V2)
    with w.step("form-v2:submit", quiet=1.5, timeout=90):
        form.get_by_role("textbox").first.fill("Hợp lệ")
        form.get_by_role("textbox", name="Email verification code").fill(code)
        form.get_by_role("button", name="Đồng ý").click()
        form.get_by_role("heading", name="Thanks!").wait_for()
        page.get_by_text("Đã duyệt: Hợp lệ").wait_for(timeout=60_000)
    w.shot("form-v2-done", page=form)
    form.close()
