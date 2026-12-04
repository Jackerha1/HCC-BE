"""web-canvas-chatflow: a chatflow's canvas (spec-05f §9).

The LLM's memory window; conversation variables (add, edit, delete); a Variable Assigner that writes one; the chatflow's
features (conversation opener with an opening question, follow-up questions); the preview chat (the opener, a first
question and its follow-up questions, the run's details, a second question in the same conversation, restart).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM (it answers the
follow-up questions prompt with three questions) and a new chatflow app (start -> LLM -> Answer on first open).
"""

import re

from paritylib import webcanvas as cv
from paritylib import webseed

APP = "Chatflow thử"


def _convvar_dialog(w):
    return w.page.get_by_role("dialog").filter(has_text=re.compile("(Add|Edit) Conversation Variable"))


def _preview(w):
    return w.page.get_by_role("separator", name="Preview").locator("xpath=..")


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "advanced-chat", "icon_type": "emoji", "icon": "💬", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    # the first open makes the draft; the LLM fills in its memory's role prefixes once it has its model's parameter
    # rules, and saves again (as in web-canvas-nodes-core): wait for that save
    with w.step("open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "Answer").wait_for()
        cv.node(w, "LLM").click()
        w.wait_request("GET", "*/models/parameter-rules")
        w.answered.clear()
        w.wait_request("POST", f"/console/api/apps/{app_id}/workflows/draft")
    w.shot("chatflow")
    with cv.edit(w, "llm:memory"):
        tab = cv.settings(w, "LLM")
        tab.locator('xpath=.//*[normalize-space(text())="Memory"]/following::*[@role="switch"][2]').click()
        tab.get_by_role("textbox", name="Window Size").fill("5")
    w.shot("llm-memory")
    with w.step("llm:close"):
        cv.close_panel(w)

    # ---- conversation variables
    with w.step("convvar:open"):
        page.get_by_role("button", name="Conversation Variables").click()
        page.get_by_role("button", name="Add Variable").wait_for()
    with w.step("convvar:add"):
        page.get_by_role("button", name="Add Variable").click()
        dialog = _convvar_dialog(w)
        dialog.get_by_role("textbox", name="Name").fill("tinh")
        dialog.get_by_role("textbox", name="Default value, leave blank to not set").fill("Hà Nội")
        dialog.get_by_role("textbox", name="Describe the variable").fill("Tỉnh người hỏi")
        w.shot("convvar-add", locator=dialog)
        dialog.get_by_role("button", name="Save").click()
        w.wait_request("POST", "*/workflows/draft/conversation-variables")
    with w.step("convvar:add-2"):
        page.get_by_role("button", name="Add Variable").click()
        dialog = _convvar_dialog(w)
        dialog.get_by_role("textbox", name="Name").fill("tam")
        dialog.get_by_role("button", name="Save").click()
        w.wait_request("POST", "*/workflows/draft/conversation-variables")
    w.shot("convvars")
    with w.step("convvar:edit"):
        _convvar_icon(w, "tam", 0).click()
        dialog = _convvar_dialog(w)
        dialog.get_by_role("textbox", name="Default value, leave blank to not set").fill("tạm")
        dialog.get_by_role("button", name="Save").click()
        w.wait_request("POST", "*/workflows/draft/conversation-variables")
    with w.step("convvar:delete"):
        _convvar_icon(w, "tam", 1).click()
        confirm = page.get_by_role("alertdialog")
        if confirm.count():
            confirm.get_by_role("button", name=re.compile("^(Delete|Confirm)$")).click()
        w.wait_request("POST", "*/workflows/draft/conversation-variables")
    with w.step("convvar:close"):
        page.get_by_role("button", name="Tips").locator("xpath=following::button[@aria-label='Close'][1]").click()
        page.get_by_role("button", name="Add Variable").wait_for(state="detached")

    # ---- a Variable Assigner writes the conversation variable
    with cv.edit(w, "assigner:add"):
        cv.zoom(w, "Zoom to Fit")
        page.wait_for_timeout(500)
        cv.insert_on_edge(w, "LLM", "Answer", "Variable Assigner")
        cv.panel(w, "Variable Assigner").wait_for()
    with cv.edit(w, "assigner:config"):
        tab = cv.settings(w, "Variable Assigner")
        tab.get_by_role("button", name="Add", exact=True).click()
        tab.get_by_role("button", name=re.compile("^Select assigned variable")).click()
        cv.pick_variable(w, "tinh string")
        tab.get_by_role("button", name=re.compile("^Set parameter")).click()
        cv.pick_variable(w, "text string")
    w.shot("assigner")
    with w.step("assigner:close"):
        cv.close_panel(w)

    # ---- features of the chatflow
    features = page.get_by_role("dialog", name="Features")
    with w.step("features:open"):
        page.get_by_role("button", name="Features").click()
        features.wait_for()
    w.shot("features")
    with w.step("features:opener"):
        features.get_by_role("switch", name="Conversation Opener").click()
        w.wait_request("POST", "*/workflows/draft/features")
    with w.step("features:opener-edit"):
        features.get_by_role("button", name="Edit opener").click()
        opener = page.get_by_role("dialog", name="Conversation Opener")
        opener.get_by_role("textbox").first.click()
        page.keyboard.type("Xin chào! Tôi trả lời về giấy phép lái xe.")
        opener.get_by_text("Add option", exact=True).click()
        opener.get_by_role("textbox").last.fill("Hồ sơ đổi giấy phép lái xe gồm gì?")
        w.shot("opener", locator=opener)
        opener.get_by_role("button", name="Save").click()
        w.wait_request("POST", "*/workflows/draft/features")
    with w.step("features:follow-up"):
        features.get_by_role("switch", name="Follow-up").click()
        w.wait_request("POST", "*/workflows/draft/features")
    with w.step("features:close"):
        features.get_by_role("button", name="Close").click()

    # ---- preview chat
    with w.step("preview:open"):
        page.get_by_role("button", name="Preview", exact=True).click()
        page.get_by_role("textbox", name="Talk to Bot").wait_for()
    w.shot("preview-opener")
    with w.step("preview:send", quiet=1.5):
        page.get_by_role("textbox", name="Talk to Bot").fill("Hồ sơ đổi giấy phép lái xe gồm gì?")
        page.get_by_role("button", name="Send").click()
        page.get_by_text("Lệ phí bao nhiêu?").first.wait_for(timeout=60_000)  # the follow-up questions
    w.shot("preview-answer")
    with w.step("preview:process"):
        page.get_by_role("button", name="Workflow Process succeeded Answer").first.click()
    w.shot("preview-process")
    with w.step("preview:send-2", quiet=1.5):
        page.get_by_role("button", name="Lệ phí bao nhiêu?").first.click()  # a follow-up question sends itself
        page.get_by_role("img", name="Workflow Process succeeded").nth(1).wait_for(timeout=60_000)  # the second answer
        page.get_by_text("Try to ask").wait_for()
    with w.step("preview:restart"):
        page.get_by_role("button", name="Restart").click()
        page.get_by_text("Xin chào! Tôi trả lời về giấy phép lái xe.").first.wait_for()
    with w.step("preview:close"):
        page.get_by_role("separator", name="Preview").locator("xpath=following::button[@aria-label='Close'][1]").click()


def _convvar_icon(w, name: str, index: int):
    """The edit (0) and delete (1) icons of a conversation variable's row (no accessible names)."""
    row = w.page.get_by_text(name, exact=True).first.locator("xpath=../..")
    row.hover()
    return row.locator("svg").nth(index).locator("xpath=..")
