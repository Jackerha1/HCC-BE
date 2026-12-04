"""web-canvas-snippet: a snippet's canvas, then the snippet inserted into a workflow (spec-05f §11).

On the snippet's page: input variables (add, edit, remove), a Template node that uses one, a test run, publishing and
the version list. Then in a workflow: the node picker's Snippets tab on the edge Start -> End inserts the published
snippet's nodes there; the inserted node still points at the snippet's input variable (as a Start variable), which is
repointed to the workflow's own input.

Prepared after signing in (not recorded): the snippet with its first draft (what opening a new snippet saves, see
web-snippets) and a workflow app Start -> End with the input `q`.
"""

import re

from paritylib import webcanvas as cv
from paritylib import webseed

SNIPPET = "Tra cứu hồ sơ"
APP = "Dùng snippet"
EMPTY = {"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}


def _field_dialog(w):
    return w.page.get_by_role("dialog").filter(has_text=re.compile("(Add|Edit) Input Field"))


def _field_row(w, name: str):
    row = w.page.get_by_text(name, exact=True).first.locator("xpath=../..")
    row.hover()
    return row


def run(w, ctx):
    page = w.page
    w.login()
    snippet_id = w.seed("POST", "/console/api/workspaces/current/customized-snippets",
                        json={"name": SNIPPET, "description": "", "graph": EMPTY})["id"]
    w.seed("POST", f"/console/api/snippets/{snippet_id}/workflows/draft", json={"graph": EMPTY})
    app_id = webseed.workflow_app(w, APP, publish=False)

    with w.step("open"):
        w.goto(f"/snippets/{snippet_id}/orchestrate")
        page.get_by_role("button", name="Add Input Variables").wait_for()
        cv.canvas(w).wait_for()
    w.shot("snippet")

    # ---- input variables
    with w.step("inputs:open"):
        page.get_by_role("button", name="Add Input Variables").click()
        _field_dialog(w).wait_for()
    w.shot("input-field", locator=_field_dialog(w))
    with cv.edit(w, "inputs:add"):
        dialog = _field_dialog(w)
        dialog.get_by_role("textbox", name="Variable Name").fill("ma_ho_so")
        dialog.get_by_role("textbox", name="Label Name").fill("Mã hồ sơ")
        dialog.get_by_role("button", name="Save").click()
        page.get_by_text("ma_ho_so", exact=True).first.wait_for()
    with cv.edit(w, "inputs:add-2"):
        page.get_by_role("button", name="Add Input Variables").click()
        dialog = _field_dialog(w)
        dialog.get_by_role("textbox", name="Variable Name").fill("ghi_chu")
        dialog.get_by_role("button", name="Save").click()
        page.get_by_text("ghi_chu", exact=True).first.wait_for()
    with cv.edit(w, "inputs:edit"):
        _field_row(w, "ghi_chu").get_by_role("button", name="Edit").click()
        dialog = _field_dialog(w)
        dialog.get_by_role("textbox", name="Label Name").fill("Ghi chú")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    w.shot("inputs")
    with cv.edit(w, "inputs:remove"):
        _field_row(w, "ghi_chu").get_by_role("button", name="Remove").click()
        page.get_by_text("ghi_chu", exact=True).wait_for(state="detached")

    # ---- a node that uses the input variable
    # adding a node to a snippet does not save the draft by itself (a move, a zoom or a node setting does)
    with w.step("node:add"):
        page.get_by_role("button", name="Add Node").first.click()
        cv.pick(w, "Template")
        page.mouse.move(700, 450, steps=3)
        page.mouse.click(700, 450)
        cv.node(w, "Template").wait_for()
    with w.step("node:open"):
        cv.node(w, "Template").click()
        cv.panel(w, "Template").wait_for()
    with cv.edit(w, "node:config"):
        tab = cv.settings(w, "Template")
        tab.get_by_role("textbox", name="Variable name").fill("ma")
        tab.get_by_role("button", name="Set variable 0").click()
        cv.pick_variable(w, "ma_ho_so string")
        cv.set_code(w, tab, "Mã hồ sơ: {{ ma }}")
    w.shot("template")
    with w.step("node:close"):
        cv.close_panel(w)

    # ---- test run
    with w.step("run:open"):
        page.get_by_role("button", name=re.compile("^Test run")).click()
        page.get_by_role("textbox", name="ma_ho_so").wait_for()
    w.shot("run-input")
    with w.step("run", quiet=1.5):
        page.get_by_role("textbox", name="ma_ho_so").fill("HS-002")
        page.get_by_role("button", name="Start Run", exact=True).click()
        page.get_by_role("tab", name="RESULT", selected=True).wait_for(timeout=60_000)
    with w.step("run:detail"):
        page.get_by_role("tab", name="DETAIL").click()
    w.shot("run-detail")
    with w.step("run:close"):
        page.get_by_role("separator", name="Test Run").locator("xpath=following::button[@aria-label='Close'][1]").click()

    # ---- publish and versions
    with w.step("publish"):
        page.get_by_role("button", name="Publish", exact=True).click()
        w.wait_request("POST", "*/workflows/publish")
        page.get_by_text("Snippet published").first.wait_for()
    w.shot("published")
    with w.step("versions:open"):
        page.get_by_role("button", name="Version History").click()
        page.get_by_role("button", name="Exit Versions").wait_for()
    w.shot("versions")
    with w.step("versions:close"):
        page.get_by_role("button", name="Exit Versions").click()
        page.get_by_role("button", name="Exit Versions").wait_for(state="detached")

    # ---- insert the snippet into a workflow
    with w.step("workflow:open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "End").wait_for()
    with cv.edit(w, "workflow:fit"):
        cv.zoom(w, "Zoom to Fit")
    with w.step("workflow:snippets"):
        x, y = cv._edge_point(w, "Start", "End", 0.5)
        page.mouse.move(x, y)
        buttons = page.locator(".react-flow__edgelabel-renderer").get_by_role("button", name="Add Node")
        buttons.first.click()
        cv.picker(w).get_by_role("tab", name="Snippets").click()
        cv.picker(w).get_by_role("button", name=SNIPPET).wait_for()
    w.shot("snippets-tab", locator=cv.picker(w))
    with cv.edit(w, "workflow:insert"):
        cv.picker(w).get_by_role("button", name=SNIPPET).click()
        cv.wait_edges(w, lambda edges: "Connection from Template to End" in edges)
    with w.step("workflow:node"):
        cv.node(w, "Template").click()
        cv.panel(w, "Template").wait_for()
    w.shot("inserted")
    with cv.edit(w, "workflow:repoint"):
        cv.settings(w, "Template").get_by_role("button", name=re.compile("^Start ma_ho_so")).click()
        cv.pick_variable(w, "q string")
    with w.step("workflow:close"):
        cv.close_panel(w)
