"""web-canvas-basics: the canvas of a workflow app (spec-05f §1).

A blank workflow app (made before the flow, not recorded) is opened in the canvas: first draft, start node, adding
nodes from the picker, a node's handle and an edge, removing and drawing an edge, copy and paste, duplicate, delete,
undo and redo, the change history, organize, zoom, sticky note, change node, image export, the minimap, a draft saved
meanwhile by someone else (409), leaving the canvas. Every change is saved as a draft about 5 s later; each step that
changes the graph or the viewport waits for that save (paritylib/webcanvas.py).
"""

import re
import tempfile
from pathlib import Path

from paritylib import webcanvas as cv

APP = "Canvas cơ bản"


def run(w, ctx):
    page = w.page
    w.login()
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "workflow", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    # ---- first open: the page makes the first draft, then asks for a start node
    with cv.edit(w, "open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.panel(w, "Workflow start").wait_for()
    w.shot("start-picker")
    with cv.edit(w, "start:user-input"):
        cv.panel(w, "Workflow start").get_by_role("button", name="User Input").click()
        cv.picker(w).wait_for()  # the picker of the next node opens by itself
    w.shot("next-node-picker")
    with cv.edit(w, "add:llm"):
        cv.pick(w, "LLM")
        cv.panel(w, "LLM").wait_for()
    with w.step("panel:close"):
        cv.close_panel(w)
    with cv.edit(w, "add:output"):
        cv.add_after(w, "LLM", "Output")
        cv.panel(w, "Output").wait_for()
    with cv.edit(w, "view:fit"):
        cv.close_panel(w)
        cv.zoom(w, "Zoom to Fit")

    # ---- edges: insert a node on an edge, remove an edge, draw it again
    with cv.edit(w, "insert:template"):
        cv.insert_on_edge(w, "User Input", "LLM", "Template")
        cv.panel(w, "Template").wait_for()
        cv.close_panel(w)
        cv.zoom(w, "Zoom to Fit")
    with cv.edit(w, "edge:delete"):
        cv.select_edge(w, "Template", "LLM")
        page.keyboard.press("Delete")
        cv.wait_edges(w, lambda e: "Connection from Template to LLM" not in e)
    with cv.edit(w, "edge:connect"):
        cv.connect(w, "Template", "LLM")
        cv.wait_edges(w, lambda e: "Connection from Template to LLM" in e)
    w.shot("connected")

    # ---- copy and paste, duplicate, delete, undo, redo, change history
    with cv.edit(w, "copy-paste"):
        cv.node_menu(w, "Template", "Copy")
        page.mouse.click(760, 700)  # an empty spot of the canvas: the copy lands under the pointer
        page.keyboard.press("Meta+v")
        cv.node(w, "Template (1)").wait_for()
    with cv.edit(w, "duplicate"):
        cv.node_menu(w, "Template (1)", "Duplicate")
        cv.node(w, "Template (2)").wait_for()
    with cv.edit(w, "delete"):
        cv.node_menu(w, "Template (1)", "Delete")
        cv.node(w, "Template (1)").wait_for(state="detached")
    # undo, redo and going back in the change history change the graph without a save: the next change saves them
    with w.step("undo"):
        page.get_by_role("button", name="Undo").click()
        cv.node(w, "Template (1)").wait_for()
    with w.step("redo"):
        page.get_by_role("button", name="Redo").click()
        cv.node(w, "Template (1)").wait_for(state="detached")
    with w.step("history:open"):
        page.get_by_role("button", name="Change History").click()
        page.get_by_role("dialog").filter(has_text="Change History").wait_for()
    w.shot("change-history")
    with w.step("history:restore"):
        # back to the state before the deletion: Template (1) is there again
        page.get_by_role("dialog").filter(has_text="Change History").get_by_role(
            "button", name=re.compile(r"\(1 step backward\)$")).click()
        cv.node(w, "Template (1)").wait_for()
        page.keyboard.press("Escape")

    # ---- organize, sticky note, change node
    with cv.edit(w, "organize"):
        page.get_by_role("button", name="Organize nodes").click()
        cv.zoom(w, "Zoom to Fit")
    with cv.edit(w, "note:add"):
        page.get_by_role("button", name="Add Note").click()
        page.mouse.move(700, 760, steps=3)
        page.mouse.click(700, 760)
        cv.canvas(w).get_by_role("textbox", name="Note content").wait_for()
    with cv.edit(w, "note:text"):
        cv.canvas(w).get_by_role("textbox", name="Note content").click()
        page.keyboard.type("Ghi chú: bước kiểm tra hồ sơ")
    w.shot("note")
    with w.step("change-node:open"):
        page.mouse.click(400, 820)  # leave the note
        cv.node_menu(w, "Template (2)", "Change Node")
        cv.picker(w, "Change Node").wait_for()
    with cv.edit(w, "change-node"):
        cv.pick(w, "Code", name="Change Node")
        cv.node(w, "Code").wait_for()

    # ---- image export (made in the browser), minimap
    with w.step("export-image"):
        cv.close_panel(w)
        page.get_by_role("button", name="Export Image").click()
        with page.expect_download() as info:
            page.get_by_role("group", name="Current Workflow").get_by_role("menuitem", name="Export as PNG").click()
        info.value.save_as(Path(tempfile.mkdtemp()) / "canvas.png")
        page.get_by_role("dialog", name=f"{APP}-whole-workflow.png").wait_for()  # a preview of the whole workflow
    w.shot("export-image")
    with w.step("export-image:close"):
        page.get_by_role("dialog", name=f"{APP}-whole-workflow.png").get_by_role("button", name="Cancel").click()
    with cv.edit(w, "minimap"):
        box = page.get_by_role("img", name="React Flow mini map").bounding_box()
        page.mouse.click(box["x"] + 8, box["y"] + 8)  # the viewport jumps to that spot of the map
        page.wait_for_timeout(500)
        cv.zoom(w, "Zoom to Fit")  # back to the whole graph (one save for both moves)

    # ---- someone else saves the draft meanwhile: the next save gets 409, the page reloads the draft's hash
    with cv.edit(w, "conflict:edit"):
        draft = w.seed("GET", f"/console/api/apps/{app_id}/workflows/draft")
        graph = draft["graph"]
        start = next(n for n in graph["nodes"] if n["data"].get("type") == "start")
        start["data"]["desc"] = "sửa ở nơi khác"
        w.seed("POST", f"/console/api/apps/{app_id}/workflows/draft",
               json={"graph": graph, "features": draft["features"], "hash": draft["hash"]})
        cv.node(w, "LLM").click()
        cv.panel(w, "LLM").get_by_role("textbox", name="Description").fill("trả lời câu hỏi")
        w.wait_request("GET", "*/workflows/draft")
    with cv.edit(w, "conflict:edit-again"):
        cv.panel(w, "LLM").get_by_role("textbox", name="Description").fill("trả lời câu hỏi về GPLX")

    # ---- leave the canvas
    with w.step("leave"):
        page.get_by_role("navigation", name="Studio").get_by_role("link", name="Studio").click()
        w.wait_path("/apps")
