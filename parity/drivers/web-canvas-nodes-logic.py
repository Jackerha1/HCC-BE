"""web-canvas-nodes-logic: the panels of the logic and transform nodes (spec-05f §3).

A blank workflow app is built through the node panels: User Input (a question and a file list), Doc Extractor, Question
Classifier (two classes, instruction), Parameter Extractor (two parameters, instruction) on the first class, List
Operator (filter, item, top N, order) on the second, Iteration over the list with a Template inside, Loop with a loop
variable, termination condition and a Variable Assigner (+=) inside, Variable Aggregator of both branches, Output.
Every change is saved as a draft about 5 s later; each step waits for that save (paritylib/webcanvas.py).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM and a blank
workflow app.
"""

import re

from paritylib import webcanvas as cv
from paritylib import webseed

APP = "Node logic"


def _field(w, kind: str, name: str, label: str):
    dialog = w.page.get_by_role("dialog", name="Add Input Field")
    cv.settings(w, "User Input").get_by_role("button", name="Add Input Field").click()
    dialog.get_by_role("combobox", name="Field Type").click()
    w.page.get_by_role("option", name=kind).click()
    dialog.get_by_role("textbox", name="Variable Name").fill(name)
    dialog.get_by_role("textbox", name="Variable Name").press("Tab")
    dialog.get_by_role("textbox", name="Label Name").fill(label)
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="hidden")


def _inner_start(w, container: str):
    """The outgoing handle of the start node inside an Iteration or Loop container."""
    return cv.canvas(w).locator(f'[data-nodeid="{cv.node_id(w, container)}start"][data-handlepos="right"]')


def _fit(w):
    cv.close_panel(w)
    cv.zoom(w, "Zoom to Fit")
    w.page.wait_for_timeout(500)


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "workflow", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    with cv.edit(w, "open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.panel(w, "Workflow start").wait_for()
    with cv.edit(w, "start:user-input"):
        cv.panel(w, "Workflow start").get_by_role("button", name="User Input").click()
        cv.picker(w).wait_for()
        page.keyboard.press("Escape")
    with cv.edit(w, "start:fields"):
        _field(w, "Short Text string", "cau_hoi", "Câu hỏi")
        _field(w, "File List array[file]", "tai_lieu", "Tài liệu")

    # ---- Doc Extractor
    with cv.edit(w, "doc:add"):
        cv.next_step(w, "User Input", "Doc Extractor")
        cv.panel(w, "Doc Extractor").wait_for()
    with cv.edit(w, "doc:input"):
        cv.settings(w, "Doc Extractor").get_by_role("button", name=re.compile("^Set variable")).click()
        cv.pick_variable(w, "tai_lieu array[file]")
    w.shot("doc-extractor")

    # ---- Question Classifier
    with cv.edit(w, "classifier:add"):
        cv.next_step(w, "Doc Extractor", "Question Classifier")
        cv.panel(w, "Question Classifier").wait_for()
    with cv.edit(w, "classifier:input"):
        cv.settings(w, "Question Classifier").get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "cau_hoi string")
    with cv.edit(w, "classifier:classes"):
        tab = cv.settings(w, "Question Classifier")
        tab.get_by_role("group", name="CLASS 1").get_by_role("textbox").click()
        page.keyboard.type("Hồ sơ cần nộp")
        tab.get_by_role("group", name="CLASS 2").get_by_role("textbox").click()
        page.keyboard.type("Danh sách văn bản")
    with cv.edit(w, "classifier:add-class"):
        tab = cv.settings(w, "Question Classifier")
        tab.get_by_role("button", name="Add Class").click()
        tab.get_by_role("group", name="CLASS 3").get_by_role("textbox").click()
        page.keyboard.type("Câu hỏi khác")
    with cv.edit(w, "classifier:remove-class"):
        cv.settings(w, "Question Classifier").get_by_role("group", name="CLASS 3").get_by_role("button", name="Remove").click()
        cv.settings(w, "Question Classifier").get_by_role("group", name="CLASS 3").wait_for(state="detached")
    with cv.edit(w, "classifier:instruction"):
        tab = cv.settings(w, "Question Classifier")
        tab.get_by_role("button", name="Advanced Setting").click()
        tab.locator('xpath=.//*[normalize-space(text())="Instruction"]/following::*[@role="textbox"][1]').click()
        page.keyboard.type("Phân loại theo ý chính của câu hỏi.")
    w.shot("question-classifier")

    # ---- Parameter Extractor on class 1
    with cv.edit(w, "extractor:add"):
        cv.next_step(w, "Question Classifier", "Parameter Extractor", branch=0)
        cv.panel(w, "Parameter Extractor").wait_for()
    with cv.edit(w, "extractor:input"):
        cv.settings(w, "Parameter Extractor").get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "cau_hoi string")
    with cv.edit(w, "extractor:param"):
        cv.settings(w, "Parameter Extractor").get_by_role("button", name="Add Extract Parameter").click()
        dialog = page.get_by_role("dialog", name="Add Extract Parameter")
        dialog.get_by_role("textbox", name="Name").fill("tinh")
        dialog.get_by_role("textbox", name="Description").fill("Tỉnh nộp hồ sơ")
        dialog.get_by_role("switch", name="Required").click()
        w.shot("extract-parameter", locator=dialog)
        dialog.get_by_role("button", name="Add").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "extractor:param-number"):
        cv.settings(w, "Parameter Extractor").get_by_role("button", name="Add Extract Parameter").click()
        dialog = page.get_by_role("dialog", name="Add Extract Parameter")
        dialog.get_by_role("textbox", name="Name").fill("so_ban")
        dialog.get_by_role("combobox", name="Type").click()
        page.get_by_role("option", name="number", exact=True).click()
        dialog.get_by_role("textbox", name="Description").fill("Số bản sao")
        dialog.get_by_role("button", name="Add").click()
        dialog.wait_for(state="hidden")
    with cv.edit(w, "extractor:instruction"):
        tab = cv.settings(w, "Parameter Extractor")
        tab.locator('xpath=.//*[normalize-space(text())="Instruction"]/following::*[@role="textbox"][1]').click()
        page.keyboard.type("Lấy tên tỉnh và số bản sao trong câu hỏi.")
    with cv.edit(w, "extractor:reasoning"):
        tab = cv.settings(w, "Parameter Extractor")
        tab.get_by_role("button", name="Advanced Setting").click()
        tab.get_by_role("button", name="Function/Tool Calling").click()
    w.shot("parameter-extractor")

    # ---- List Operator on class 2
    with cv.edit(w, "list:add"):
        _fit(w)
        cv.node(w, "Question Classifier").click()
        cv.next_step(w, "Question Classifier", "List Operator", branch=-1)
        cv.panel(w, "List Operator").wait_for()
    with cv.edit(w, "list:input"):
        cv.settings(w, "List Operator").get_by_role("button", name=re.compile("^Set variable")).click()
        cv.pick_variable(w, "text array[string]")
    with cv.edit(w, "list:filter"):
        tab = cv.settings(w, "List Operator")
        cv.switch_after(tab, "Filter Condition").click()
        tab.get_by_role("button", name="contains").wait_for()
        tab.locator('xpath=.//button[normalize-space(.)="contains"]/following::*[@role="textbox"][1]').click()
        page.keyboard.type("GPLX")
    with cv.edit(w, "list:options"):
        tab = cv.settings(w, "List Operator")
        cv.switch_after(tab, "Top N").click()
        tab.get_by_role("spinbutton", name="Top N").fill("5")
        cv.switch_after(tab, "Order by").click()
        tab.get_by_role("button", name="DESC").click()
    w.shot("list-operator")

    # ---- Iteration over the list, a Template inside
    with cv.edit(w, "iteration:add"):
        cv.next_step(w, "List Operator", "Iteration")
        cv.panel(w, "Iteration").wait_for()
    with cv.edit(w, "iteration:input"):
        cv.settings(w, "Iteration").get_by_role("button", name="Set variable 0").first.click()
        cv.pick_variable(w, "result array[string]")
    with cv.edit(w, "iteration:inner"):
        _fit(w)
        _inner_start(w, "Iteration").click()
        cv.pick(w, "Template")
        cv.panel(w, "Template").wait_for()
    with cv.edit(w, "iteration:inner-edit"):
        tab = cv.settings(w, "Template")
        tab.get_by_role("textbox", name="Variable name").fill("muc")
        tab.get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "item string")
        cv.set_code(w, tab, "- {{ muc }}")
    with cv.edit(w, "iteration:output"):
        cv.close_panel(w)
        cv.node(w, "Iteration").click(position={"x": 30, "y": 15})
        tab = cv.settings(w, "Iteration")
        tab.get_by_role("button", name="Set variable 0").last.click()
        cv.pick_variable(w, "output string")
    with cv.edit(w, "iteration:options"):
        tab = cv.settings(w, "Iteration")
        cv.switch_after(tab, "Parallel Mode").click()
        tab.get_by_role("combobox", name="Error response method").click()
        page.get_by_role("option", name=re.compile("^Continue")).click()
    w.shot("iteration")

    # ---- Loop with a loop variable, a Variable Assigner inside
    with cv.edit(w, "loop:add"):
        cv.next_step(w, "Iteration", "Loop")
        cv.panel(w, "Loop").wait_for()
    with cv.edit(w, "loop:variable"):
        tab = cv.settings(w, "Loop")
        tab.locator('xpath=.//*[normalize-space(text())="Loop Variables"]/following::*[name()="svg"][1]').click()
        tab.get_by_role("textbox", name="Variable Name").fill("dem")
        tab.get_by_role("combobox").first.click()
        page.get_by_role("option", name="Number", exact=True).click()
        tab.get_by_role("spinbutton", name="dem").fill("0")
    with cv.edit(w, "loop:condition"):
        tab = cv.settings(w, "Loop")
        tab.get_by_role("button", name="Add Condition").click()
        cv.pick_variable(w, "dem number")
        tab.get_by_role("button", name="=", exact=True).click()
        page.get_by_role("menuitemradio", name="≥").click()
        tab.get_by_role("spinbutton", name="Enter value").fill("3")
        tab.get_by_role("spinbutton", name="Maximum Loop Count").fill("5")
    with cv.edit(w, "loop:inner"):
        _fit(w)
        _inner_start(w, "Loop").click()
        cv.pick(w, "Variable Assigner")
        cv.panel(w, "Variable Assigner").wait_for()
    with cv.edit(w, "loop:assign"):
        tab = cv.settings(w, "Variable Assigner")
        tab.get_by_role("button", name="Add").click()
        tab.get_by_role("button", name=re.compile("^Select assigned variable")).click()
        cv.pick_variable(w, "dem number")
        tab.get_by_role("button", name="Overwrite").click()
        page.get_by_role("menuitemradio", name="+=").click()
        tab.get_by_placeholder("Enter number value...").fill("1")
    w.shot("loop")

    # ---- Variable Aggregator of both branches, Output
    with cv.edit(w, "aggregator:add"):
        _fit(w)
        cv.add_after(w, "Loop", "Variable Aggregator")
        cv.panel(w, "Variable Aggregator").wait_for()
    with cv.edit(w, "aggregator:connect"):
        _fit(w)
        cv.connect(w, "Parameter Extractor", "Variable Aggregator")
        cv.wait_edges(w, lambda e: "Connection from Parameter Extractor to Variable Aggregator" in e)
        cv.node(w, "Variable Aggregator").click()  # its variables can come from both branches now
    with cv.edit(w, "aggregator:vars"):
        tab = cv.settings(w, "Variable Aggregator")
        tab.get_by_role("button", name="Add", exact=True).click()
        cv.pick_variable(w, "first_record string")
        tab.get_by_role("button", name="Add", exact=True).click()
        cv.pick_variable(w, "tinh string")
    with cv.edit(w, "aggregator:group"):
        cv.switch_after(cv.settings(w, "Variable Aggregator"), "Aggregation Group").click()
    w.shot("aggregator")
    with cv.edit(w, "end:add"):
        cv.next_step(w, "Variable Aggregator", "Output")
        cv.panel(w, "Output").wait_for()
    with cv.edit(w, "end:vars"):
        tab = cv.settings(w, "Output")
        tab.get_by_role("button", name="Add output variable").click()
        tab.get_by_role("textbox", name="Variable name").fill("ket_qua")
        tab.get_by_role("button", name="Set variable 0").click()
        page.get_by_role("dialog").filter(has=page.get_by_role("searchbox", name="Search variable"), visible=True).last.get_by_role(
            "button").first.click()
    with cv.edit(w, "end:fit"):
        _fit(w)
    w.shot("workflow")
