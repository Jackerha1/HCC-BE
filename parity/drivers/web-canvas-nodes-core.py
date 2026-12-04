"""web-canvas-nodes-core: the panels of the core nodes (spec-05f §2).

A blank workflow app is built through the node panels: User Input with input fields of several types, Knowledge
Retrieval (query variable, knowledge base, retrieval settings, metadata filtering), LLM (model, model settings,
context, prompt with variables, a second message, structured output, retry, default value on error), IF/ELSE (two
conditions, AND/OR, ELIF), Code (inputs, language, editor), HTTP Request (cURL import, JSON body with a variable,
bearer key, timeout), Template, Output. Then the Answer node of a chatflow. Every change is saved as a draft about 5 s
later; each step waits for that save (paritylib/webcanvas.py).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM, a blank
workflow app and a chatflow app.
"""

import re

from paritylib import webcanvas as cv
from paritylib import webseed

APP, CHATFLOW = "Node cơ bản", "Node trả lời"
CURL = ("curl -X POST 'http://host.docker.internal:8093/json' -H 'X-Nguon: hcc' "
        "-H 'Content-Type: application/json' -d '{\"a\": 1}'")


def _app(w, name: str, mode: str) -> str:
    return w.seed("POST", "/console/api/apps", json={
        "name": name, "mode": mode, "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]


def _field(w, kind: str, name: str, label: str, extra=None):
    """Add Input Field dialog of User Input: type, variable name, label (filled after the name, which fills it)."""
    dialog = w.page.get_by_role("dialog", name="Add Input Field")
    cv.settings(w, "User Input").get_by_role("button", name="Add Input Field").click()
    dialog.get_by_role("combobox", name="Field Type").click()
    w.page.get_by_role("option", name=kind).click()
    dialog.get_by_role("textbox", name="Variable Name").fill(name)
    dialog.get_by_role("textbox", name="Variable Name").press("Tab")
    dialog.get_by_role("textbox", name="Label Name").fill(label)
    if extra:
        extra(dialog)
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="hidden")


def _field_row(w, label: str):
    return cv.settings(w, "User Input").locator("div.handle").filter(has_text=label)


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = _app(w, APP, "workflow")
    chatflow_id = _app(w, CHATFLOW, "advanced-chat")

    with cv.edit(w, "open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.panel(w, "Workflow start").wait_for()
    with cv.edit(w, "start:user-input"):
        cv.panel(w, "Workflow start").get_by_role("button", name="User Input").click()
        cv.picker(w).wait_for()
        page.keyboard.press("Escape")  # no next node yet: the User Input panel stays

    # ---- User Input: input fields
    with w.step("start:field-open"):
        cv.settings(w, "User Input").get_by_role("button", name="Add Input Field").click()
        page.get_by_role("dialog", name="Add Input Field").get_by_role("combobox", name="Field Type").click()
        page.get_by_role("listbox").wait_for()
    w.shot("field-types")
    with w.step("start:field-close"):
        page.keyboard.press("Escape")
        page.get_by_role("dialog", name="Add Input Field").get_by_role("button", name="Cancel").click()
    with cv.edit(w, "start:field-text"):
        _field(w, "Short Text string", "cau_hoi", "Câu hỏi")

    def options(dialog):
        dialog.get_by_role("button", name="Add option").click()
        dialog.get_by_role("textbox", name="Options 1").fill("A1")
        dialog.get_by_role("button", name="Add option").click()
        dialog.get_by_role("textbox", name="Options 2").fill("B")

    with cv.edit(w, "start:field-select"):
        _field(w, "Select string", "hang", "Hạng", options)

    def document(dialog):
        dialog.get_by_role("checkbox", name="Document").click()
        dialog.get_by_role("checkbox", name="Image").click()
        dialog.get_by_role("radio", name="Local Upload").click()
        w.shot("field-file", locator=dialog)

    with cv.edit(w, "start:field-file"):
        _field(w, "Single File file", "ho_so", "Hồ sơ", document)
    with cv.edit(w, "start:field-number"):
        _field(w, "Number number", "tuoi", "Tuổi")
    with cv.edit(w, "start:field-edit"):
        row = _field_row(w, "Hạng")
        row.hover()
        row.get_by_role("button", name="Edit").click()
        dialog = page.get_by_role("dialog", name="Edit Input Field")
        dialog.get_by_role("textbox", name="Label Name").fill("Hạng giấy phép")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "start:field-remove"):
        row = _field_row(w, "Tuổi")
        row.hover()
        row.get_by_role("button", name="Remove").click()
        row.wait_for(state="detached")
    w.shot("user-input")

    # ---- Knowledge Retrieval
    with cv.edit(w, "knowledge:add"):
        cv.next_step(w, "User Input", "Knowledge Retrieval")
        cv.panel(w, "Knowledge Retrieval").wait_for()
    with cv.edit(w, "knowledge:query"):
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "cau_hoi string")
    with w.step("knowledge:dataset-open"):
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Add Knowledge Base").click()
        page.get_by_role("dialog", name="Select reference Knowledge").wait_for()
    w.shot("knowledge-select")
    with cv.edit(w, "knowledge:dataset"):
        dialog = page.get_by_role("dialog", name="Select reference Knowledge")
        dialog.get_by_role("button", name=re.compile(r"^GPLX \(parity, model-proxy\)")).click()
        dialog.get_by_role("button", name="Add").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "knowledge:retrieval"):
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Retrieval Setting").click()
        popup = page.get_by_role("dialog").filter(has_text="Multi-path retrieval")
        popup.get_by_role("textbox", name="Top K").fill("3")
        popup.get_by_role("switch", name="Score Threshold").click()
        w.shot("knowledge-retrieval", locator=popup)
        page.keyboard.press("Escape")
    with cv.edit(w, "knowledge:metadata"):
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Disabled").click()
        page.get_by_role("menuitemradio", name=re.compile("^Manual")).click()
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Conditions 0").wait_for()
    with w.step("knowledge:conditions"):
        cv.settings(w, "Knowledge Retrieval").get_by_role("button", name="Conditions 0").click()
        page.get_by_role("dialog").filter(has_text="Metadata Filter Conditions").wait_for()
        page.keyboard.press("Escape")

    # ---- LLM
    with cv.edit(w, "llm:add"):
        cv.next_step(w, "Knowledge Retrieval", "LLM")
        cv.panel(w, "LLM").wait_for()
    with w.step("llm:model-open"):
        cv.settings(w, "LLM").get_by_role("button", name="Canvas thử (proxy)").click()
        page.get_by_role("dialog", name="Configure model").wait_for()
    w.shot("model-select")
    with cv.edit(w, "llm:model"):
        dialog = page.get_by_role("dialog", name="Configure model")
        dialog.get_by_role("searchbox", name="Search model").fill("gemma")
        dialog.get_by_role("button", name="google/gemma-4-31b-it").click()
        cv.settings(w, "LLM").get_by_role("button", name="google/gemma-4-31b-it").wait_for()
    with cv.edit(w, "llm:model-back"):
        cv.settings(w, "LLM").get_by_role("button", name="google/gemma-4-31b-it").click()
        dialog = page.get_by_role("dialog", name="Configure model")
        dialog.get_by_role("searchbox", name="Search model").fill("canvas")
        dialog.get_by_role("button", name="Canvas thử (proxy)").click()
        cv.settings(w, "LLM").get_by_role("button", name="Canvas thử (proxy)").wait_for()
    with cv.edit(w, "llm:settings"):
        cv.settings(w, "LLM").get_by_role("button", name="Model Settings").click()
        dialog = page.get_by_role("dialog", name="Model Settings")
        dialog.get_by_role("spinbutton", name="Temperature").fill("0.2")
        dialog.get_by_role("switch", name="Max Tokens").click()
        w.shot("model-settings", locator=dialog)
        dialog.get_by_role("button", name="Close").click()
    with cv.edit(w, "llm:context"):
        cv.settings(w, "LLM").get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "result array[object]")
    with cv.edit(w, "llm:prompt"):
        cv.settings(w, "LLM").get_by_role("textbox").filter(has=page.locator("p")).first.click()
        page.keyboard.type("Bạn là trợ lý giấy phép lái xe. Ngữ cảnh: ")
        page.keyboard.type("{")
        page.get_by_role("listbox", name="Typeahead menu").filter(has=page.get_by_role("searchbox"), visible=True).last.get_by_text(
            "Context", exact=True).click()
        page.keyboard.type(" Câu hỏi: ")
        cv.type_variable(w, "cau_hoi string")
    w.shot("llm-prompt")
    with cv.edit(w, "llm:message"):
        cv.settings(w, "LLM").get_by_role("button", name="Add Message").click()
        cv.settings(w, "LLM").get_by_role("textbox").filter(has=page.locator("p")).nth(1).click()
        page.keyboard.type("Trả lời ngắn gọn.")
    with cv.edit(w, "llm:structured"):
        cv.switch_after(cv.settings(w, "LLM"), "Structured").click()
        cv.settings(w, "LLM").get_by_role("button", name="Configure", exact=True).click()
        dialog = page.get_by_role("dialog", name="Structured Output Schema")
        dialog.get_by_role("button", name="Add Field").click()
        dialog.get_by_role("textbox", name="Field Name").fill("tra_loi")
        dialog.get_by_role("textbox", name="Add description").fill("Câu trả lời ngắn")
        dialog.get_by_role("button", name=re.compile("^Confirm")).click()
        w.shot("structured-output", locator=dialog)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "llm:retry"):
        cv.settings(w, "LLM").get_by_role("switch", name="retry on failure").click()
        cv.settings(w, "LLM").get_by_role("textbox", name="max retries").fill("2")
    with cv.edit(w, "llm:error"):
        cv.settings(w, "LLM").get_by_role("button", name="None").click()
        page.get_by_role("menuitemradio", name=re.compile("^Default Value")).click()
        cv.settings(w, "LLM").get_by_role("textbox", name="text").fill("Chưa trả lời được.")
    w.shot("llm")

    # ---- IF/ELSE
    with cv.edit(w, "ifelse:add"):
        cv.next_step(w, "LLM", "IF/ELSE")
        cv.panel(w, "IF/ELSE").wait_for()
    with cv.edit(w, "ifelse:condition"):
        tab = cv.settings(w, "IF/ELSE")
        tab.get_by_role("button", name="Add Condition").click()
        cv.pick_variable(w, "hang string")
        tab.get_by_role("button", name="contains").click()
        page.get_by_role("menuitemradio", name="is", exact=True).click()
        page.wait_for_timeout(300)
        tab.get_by_role("textbox").first.click()
        page.keyboard.type("A1")
    with cv.edit(w, "ifelse:and"):
        tab = cv.settings(w, "IF/ELSE")
        tab.get_by_role("button", name="Add Condition").click()
        cv.pick_variable(w, "text string")
        tab.get_by_role("button", name="contains").click()
        page.get_by_role("menuitemradio", name="is not empty").click()
        tab.get_by_text("AND", exact=True).click()  # AND -> OR
        tab.get_by_text("OR", exact=True).wait_for()
    with cv.edit(w, "ifelse:elif"):
        cv.settings(w, "IF/ELSE").get_by_role("button", name="ELIF").click()
        cv.settings(w, "IF/ELSE").get_by_text("CASE 2", exact=True).wait_for()
    w.shot("if-else")

    # ---- Code on CASE 1
    with cv.edit(w, "code:add"):
        cv.next_step(w, "IF/ELSE", "Code", branch=0)
        cv.panel(w, "Code").wait_for()
    # switching the language loads that language's default code and input variables: switch first
    with cv.edit(w, "code:javascript"):
        cv.settings(w, "Code").get_by_text("Python3", exact=True).locator("xpath=..").click()
        page.get_by_text("JavaScript", exact=True).click()
        cv.settings(w, "Code").get_by_text("JavaScript", exact=True).wait_for()
    with cv.edit(w, "code:python"):
        cv.settings(w, "Code").get_by_text("JavaScript", exact=True).locator("xpath=..").click()
        page.get_by_text("Python3", exact=True).last.click()
        cv.settings(w, "Code").get_by_text("Python3", exact=True).wait_for()
    with cv.edit(w, "code:inputs"):
        tab = cv.settings(w, "Code")
        tab.get_by_role("button", name="Set variable 0").first.click()
        cv.pick_variable(w, "cau_hoi string")
        tab.get_by_role("textbox", name="Variable name").nth(1).locator("xpath=following::button[@aria-label='Remove'][1]").click()
    with cv.edit(w, "code:edit"):
        cv.set_code(w, cv.settings(w, "Code"), 'def main(arg1: str) -> dict:\n    return {"result": arg1.upper()}\n')
    w.shot("code")

    # ---- HTTP Request after Code
    with cv.edit(w, "http:add"):
        cv.next_step(w, "Code", "HTTP Request")
        cv.panel(w, "HTTP Request").wait_for()
    with cv.edit(w, "http:curl"):
        cv.panel(w, "HTTP Request").get_by_role("button", name="Import from cURL").click()
        dialog = page.get_by_role("dialog", name="Import from cURL")
        dialog.get_by_role("textbox").fill(CURL)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "http:body"):
        tab = cv.settings(w, "HTTP Request")
        tab.get_by_role("radio", name="JSON").click()
        tab.locator('xpath=.//button[@aria-label="Expand"]/following::*[@role="textbox"][1]').click()
        page.keyboard.press("Meta+a")
        page.keyboard.press("Delete")
        page.keyboard.insert_text('{"ket_qua": "')  # pasted text: a typed "{" would open the variable menu
        cv.type_variable(w, "result string")
        page.keyboard.insert_text('"}')
    with cv.edit(w, "http:auth"):
        cv.panel(w, "HTTP Request").get_by_role("button", name=re.compile("^Authorization")).click()
        dialog = page.get_by_role("dialog", name="Authorization")
        dialog.get_by_role("button", name="API-Key").click()
        dialog.get_by_role("button", name="Bearer").click()
        dialog.get_by_role("textbox").click()
        page.keyboard.type("khoa-thu-nghiem")
        w.shot("http-auth", locator=dialog)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "http:timeout"):
        tab = cv.settings(w, "HTTP Request")
        tab.get_by_role("button", name="Timeout").click()
        tab.get_by_role("textbox", name="Connection Timeout").fill("10")
    w.shot("http")

    # ---- Template on ELSE, Output after HTTP
    with cv.edit(w, "template:add"):
        cv.close_panel(w)
        cv.zoom(w, "Zoom to Fit")
        page.wait_for_timeout(500)
        cv.node(w, "IF/ELSE").click()
        cv.next_step(w, "IF/ELSE", "Template", branch=-1)  # ELSE: the last branch without a next node
        cv.panel(w, "Template").wait_for()
    with cv.edit(w, "template:edit"):
        tab = cv.settings(w, "Template")
        tab.get_by_role("textbox", name="Variable name").fill("cau")
        tab.get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "cau_hoi string")
        cv.set_code(w, tab, "Chưa có hướng dẫn cho câu hỏi: {{ cau }}")
    with cv.edit(w, "end:add"):
        cv.close_panel(w)
        cv.node(w, "HTTP Request").click()
        cv.next_step(w, "HTTP Request", "Output")
        cv.panel(w, "Output").wait_for()
    with cv.edit(w, "end:vars"):
        tab = cv.settings(w, "Output")
        tab.get_by_role("button", name="Add output variable").click()
        tab.get_by_role("textbox", name="Variable name").fill("ket_qua")
        tab.get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "body string")
    with cv.edit(w, "end:connect"):
        cv.close_panel(w)
        cv.zoom(w, "Zoom to Fit")
        page.wait_for_timeout(500)
        cv.connect(w, "Template", "Output")
        cv.wait_edges(w, lambda e: "Connection from Template to Output" in e)
    w.shot("workflow")

    # ---- Answer node of a chatflow (start -> LLM -> Answer when made)
    # Leaving a canvas by loading another page saves its draft twice; the second save gets 409 (both runs).
    # The chatflow's LLM node fills in its memory's role prefixes once it has loaded its model's parameter rules (when
    # the node is on screen or its panel opens), which saves the draft again: open the panel and wait for that save.
    with w.step("answer:open"):
        w.goto(f"/app/{chatflow_id}/workflow")
        cv.node(w, "Answer").wait_for()
        cv.node(w, "LLM").click()
        w.wait_request("GET", "*/models/parameter-rules")
        w.answered.clear()
        w.wait_request("POST", f"/console/api/apps/{chatflow_id}/workflows/draft")
    with cv.edit(w, "answer:edit"):
        cv.close_panel(w)
        cv.node(w, "Answer").click()
        editor = cv.settings(w, "Answer").get_by_role("textbox").first
        editor.click()
        page.keyboard.press("End")
        page.keyboard.type(" — ")
        cv.type_variable(w, "query string")
    w.shot("answer")
