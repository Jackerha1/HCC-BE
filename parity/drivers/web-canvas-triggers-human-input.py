"""web-canvas-triggers-human-input: trigger start nodes and the human input node (spec-05f §8).

Start nodes of a blank workflow: Schedule Trigger (weekly, then a cron expression), a Webhook Trigger beside it (method,
a query parameter), the event of a trigger plugin (the harness's trigger probe, attached through the plugin daemon's
remote debugging port: the baseline has no trigger plugin). A Human Input node after the schedule: a recipient by email,
the form's content with an input field, a user action, the timeout. Then a test run of a workflow that waits at its human
input: the run pauses and the page keeps listening to the run's events (the form goes to the recipient by mail; its page
is web-human-input-form).

Prepared after signing in (not recorded): the trigger probe attached; a blank workflow app; the workflow `Duyệt hồ sơ`
imported from DSL (User Input -> Human Input to an email recipient, two actions -> Output). Dify runs with
APP_WEB_URL (PARITY_APP_WEB_URL=http://localhost:8090 parity sides up): a human input sends its form's link by mail.
"""

import re
import textwrap

from paritylib import debugplugin
from paritylib import webcanvas as cv
from paritylib.config import ROOT

APP, REVIEW = "Trigger và human input", "Duyệt hồ sơ"
PROBE, PROBE_ID = "probe_trigger", "parity/probe_trigger"
REVIEW_DSL = textwrap.dedent("""\
    app:
      description: ''
      icon: ✅
      icon_background: '#E0F2FE'
      mode: workflow
      name: {name}
      use_icon_as_answer_icon: false
    kind: app
    version: 0.7.0
    workflow:
      conversation_variables: []
      environment_variables: []
      features: {{}}
      graph:
        edges:
        - {{data: {{sourceType: start, targetType: human-input}}, id: start-duyet, source: start, sourceHandle: source, target: duyet, targetHandle: target, type: custom}}
        - {{data: {{sourceType: human-input, targetType: end}}, id: duyet-end, source: duyet, sourceHandle: dong_y, target: end, targetHandle: target, type: custom}}
        nodes:
        - data:
            type: start
            title: User Input
            variables:
            - {{variable: ma_ho_so, label: Mã hồ sơ, type: text-input, required: true, max_length: 64, options: []}}
          id: start
          position: {{x: 80, y: 280}}
          type: custom
        - data:
            type: human-input
            version: '2'
            title: Duyệt hồ sơ
            recipients_spec:
            - {{type: onetime_email, email: nguoi-duyet@example.com}}
            message_template: {{subject: Hồ sơ cần duyệt, body: 'Mở biểu mẫu: {{{{#url#}}}}'}}
            debug_mode: {{enabled: false, channels: []}}
            form_content: "Hồ sơ {{{{#start.ma_ho_so#}}}} cần duyệt. Ghi chú:\n{{{{#$output.ghi_chu#}}}}\n"
            inputs:
            - {{type: paragraph, output_variable_name: ghi_chu, default: {{type: constant, selector: [], value: ''}}}}
            user_actions:
            - {{id: dong_y, title: Đồng ý, button_style: primary}}
            - {{id: tu_choi, title: Từ chối, button_style: default}}
            timeout: 1
            timeout_unit: day
          id: duyet
          position: {{x: 380, y: 280}}
          type: custom
        - data:
            type: end
            title: Output
            outputs:
            - {{variable: ghi_chu, value_selector: [duyet, ghi_chu]}}
          id: end
          position: {{x: 680, y: 280}}
          type: custom
    """)


def _start_tab(w):
    """The toolbar's Add Node, tab Start (triggers can be added beside an existing trigger)."""
    w.page.get_by_role("button", name="Add Node").first.click()
    cv.picker(w).get_by_role("tab", name="Start").click()
    return cv.picker(w).get_by_role("tabpanel", name="Start")


def _place(w, x: int, y: int):
    w.page.mouse.move(x, y, steps=3)
    w.page.mouse.click(x, y)


def run(w, ctx):
    page = w.page
    w.login()
    debugplugin.attach(w, PROBE, ROOT / "probe-trigger-plugin", PROBE_ID)
    try:
        _run(w)
    finally:
        debugplugin.stop(PROBE)


def _run(w):
    page = w.page
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "workflow", "icon_type": "emoji", "icon": "⏰", "icon_background": "#FFEAD5",
        "description": ""})["id"]
    review_id = w.seed("POST", "/console/api/apps/imports",
                       json={"mode": "yaml-content", "yaml_content": REVIEW_DSL.format(name=REVIEW)})["app_id"]

    with cv.edit(w, "open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.panel(w, "Workflow start").wait_for()
    w.shot("start-triggers")

    # ---- Schedule Trigger
    with cv.edit(w, "schedule:add"):
        cv.panel(w, "Workflow start").get_by_role("button", name="Schedule Trigger").click()
        cv.picker(w).wait_for()
        page.keyboard.press("Escape")
        cv.panel(w, "Schedule Trigger").wait_for()
    with cv.edit(w, "schedule:weekly"):
        tab = cv.settings(w, "Schedule Trigger")
        tab.get_by_role("combobox", name="Frequency").click()
        page.get_by_role("option", name="Weekly").click()
        tab.get_by_role("button", name="Mon").click()
    w.shot("schedule")
    with cv.edit(w, "schedule:cron"):
        tab = cv.settings(w, "Schedule Trigger")
        tab.get_by_role("button", name="Use cron expression").click()
        tab.get_by_role("textbox", name="Cron expression").fill("0 8 * * 1-5")
    with cv.edit(w, "schedule:close"):
        cv.close_panel(w)
        cv.zoom(w, "50%")  # room for the triggers placed beside it

    # ---- Webhook Trigger beside it
    with w.step("webhook:picker"):
        tab = _start_tab(w)
        tab.get_by_role("button", name="Webhook Trigger").wait_for()
    w.shot("start-tab")
    with cv.edit(w, "webhook:add"):
        cv.picker(w).get_by_role("tabpanel", name="Start").get_by_role("button", name="Webhook Trigger").click()
        _place(w, 640, 640)
        cv.node(w, "Webhook Trigger").wait_for()
    with w.step("webhook:open"):
        cv.node(w, "Webhook Trigger").click()
        cv.panel(w, "Webhook Trigger").get_by_role("textbox", name="Webhook URL").wait_for()
    w.shot("webhook")
    with cv.edit(w, "webhook:config"):
        tab = cv.settings(w, "Webhook Trigger")
        tab.get_by_role("textbox", name="Variable name").first.fill("ma_ho_so")
        tab.get_by_role("checkbox", name="Required").first.click()
    with w.step("webhook:close"):
        cv.close_panel(w)

    # ---- the trigger plugin's event
    with w.step("plugin:picker"):
        tab = _start_tab(w)
        tab.get_by_role("button", name="Trigger probe parity").click()  # its label and the author
    w.shot("plugin-trigger-picker")
    with cv.edit(w, "plugin:add"):
        cv.picker(w).get_by_role("tabpanel", name="Start").get_by_role("button", name=re.compile("^(New message|message)")).first.click()
        _place(w, 640, 800)
        cv.node(w, "New message").wait_for()
    with cv.edit(w, "plugin:open"):
        cv.zoom(w, "Zoom to Fit")
        page.wait_for_timeout(500)
        cv.node(w, "New message").click()
        cv.panel(w, "New message").wait_for()
    w.shot("plugin-trigger")
    with w.step("plugin:close"):
        cv.close_panel(w)

    # ---- Human Input after the schedule
    with cv.edit(w, "human:add"):
        cv.add_after(w, "Schedule Trigger", "Human Input")
        cv.panel(w, "Human Input").wait_for()
    with cv.edit(w, "human:recipient"):
        tab = cv.settings(w, "Human Input")
        tab.get_by_role("combobox", name="Search contacts or add emails").fill("nguoi-duyet@example.com")
        page.wait_for_timeout(500)
        page.keyboard.press("Enter")
        tab.get_by_role("button", name="Remove nguoi-duyet@example.com").wait_for()
    with cv.edit(w, "human:form"):
        tab = cv.settings(w, "Human Input")
        tab.locator('xpath=.//button[@aria-label="Expand"]/following::*[@role="textbox"][1]').click(force=True)
        page.keyboard.type("Vui lòng xác nhận hồ sơ. Ghi chú:")
        page.keyboard.press("Meta+/")
        page.get_by_placeholder("Name this variable for later reference").fill("ghi_chu")
        w.shot("human-input-field")
        page.keyboard.press("Meta+Enter")
    with cv.edit(w, "human:action"):
        tab = cv.settings(w, "Human Input")
        tab.get_by_role("button", name="Add", exact=True).click()
        tab.get_by_role("textbox", name="Action Name").fill("dong_y")
        tab.get_by_role("textbox", name="Action Value").fill("Đồng ý")
    with cv.edit(w, "human:timeout"):
        tab = cv.settings(w, "Human Input")
        tab.get_by_role("textbox", name="Timeout").fill("2")
        tab.get_by_role("radio", name="Days").click()
    w.shot("human-input")

    # ---- a run that waits at its human input
    w.ignore_settle.append("/console/api/workflow/*/events")  # the paused run's event stream stays open
    with w.step("review:open"):
        w.goto(f"/app/{review_id}/workflow")
        cv.node(w, REVIEW).wait_for()
    with w.step("review:run"):
        page.get_by_role("button", name=re.compile("^Test Run")).click()
        page.get_by_role("textbox", name="Mã hồ sơ").fill("HS-001")
        page.get_by_role("button", name="Start Run", exact=True).click()
        page.get_by_text("Test Run (Paused)").wait_for(timeout=60_000)
    w.shot("review-paused")
    with w.step("review:node"):
        page.get_by_role("separator", name="Test Run").locator("xpath=following::button[@aria-label='Close'][1]").click()
        cv.node(w, REVIEW).click()
        cv.panel(w, REVIEW).wait_for()
    w.shot("review-node")
