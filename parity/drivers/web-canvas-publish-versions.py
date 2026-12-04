"""web-canvas-publish-versions: checklist, publishing, versions, app DSL from the canvas (spec-05f §5).

The checklist (an unconnected node: its issue, going to the node, removing it, nothing left); publishing and the publish
menu; a second published version; the version history (name a version, only named versions, view an old version,
restore it, export it); exporting the app from the canvas and importing it back over the same app.

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM and the workflow
app of web-canvas-run-debug imported from DSL, with one more Template node that nothing connects to.
"""

import importlib.util
import re
import tempfile
from pathlib import Path

from paritylib import webcanvas as cv
from paritylib import webseed

APP = "Xuất bản canvas"
_spec = importlib.util.spec_from_file_location("run_debug", Path(__file__).with_name("web-canvas-run-debug.py"))
_run_debug = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_run_debug)
# the run-debug workflow plus a Template node nothing connects to (an issue of the checklist)
DSL = _run_debug.DSL + """\
    - data:
        type: template-transform
        title: Template
        template: ''
        variables: []
      id: rieng
      position: {{x: 380, y: 480}}
      type: custom
"""


def _publish_popup(w):
    """The publish menu once the app is published: its Access Point item is a link opening a new tab."""
    return w.page.get_by_role("dialog").filter(has=w.page.locator('a[target="_blank"][href$="/access-point"]'))


def _versions(w):
    """The version list panel (its title is "Versions")."""
    return w.page.get_by_role("button", name="Current Draft")


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": DSL.format(name=APP)})["app_id"]

    with w.step("open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "Template").wait_for()

    # ---- checklist
    with w.step("checklist:open"):
        page.get_by_role("button", name=re.compile("^Checklist")).click()
        page.get_by_role("dialog", name="Checklist(1)").wait_for()  # one node with two issues
    w.shot("checklist")
    with w.step("checklist:go"):
        page.get_by_role("dialog", name="Checklist(1)").get_by_role(
            "button", name="This step is not connected to anything Go to fix").click()
        cv.panel(w, "Template").wait_for()
    with cv.edit(w, "checklist:fix"):
        cv.close_panel(w)
        cv.node_menu(w, "Template", "Delete")
        cv.node(w, "Template").wait_for(state="detached")
    with w.step("checklist:ok"):
        page.get_by_role("button", name=re.compile("^Checklist")).click()
        page.get_by_role("dialog", name="Checklist").get_by_text("All issues are resolved").wait_for()
        page.keyboard.press("Escape")

    # ---- publish, publish menu
    with w.step("publish:menu"):
        page.get_by_role("button", name="Publish", exact=True).click()
        page.get_by_text("Not published yet", exact=True).wait_for()
    w.shot("publish-menu")
    with w.step("publish"):
        page.get_by_role("dialog").filter(has=page.get_by_text("Not published yet", exact=True)).get_by_role(
            "button", name="Publish", exact=True).click()
        w.wait_request("POST", "*/workflows/publish")
        _publish_popup(w).wait_for()
    w.shot("published")
    with w.step("publish:close"):
        page.keyboard.press("Escape")
    with cv.edit(w, "edit"):
        cv.node(w, "LLM").click()
        cv.panel(w, "LLM").get_by_role("textbox", name="Description").fill("Trả lời câu hỏi về giấy phép lái xe")
    with w.step("publish:update"):
        cv.close_panel(w)
        page.get_by_role("button", name="Publish", exact=True).click()
        _publish_popup(w).get_by_role("button", name=re.compile("^Publish")).first.click()
        w.wait_request("POST", "*/workflows/publish")
    with w.step("publish:update-close"):
        page.keyboard.press("Escape")

    # ---- version history
    with w.step("versions:open"):
        page.get_by_role("button", name="Version History").click()
        _versions(w).wait_for()
    w.shot("versions")
    with w.step("versions:name"):
        _row_menu(w, "# 2", "Name this version")
        dialog = page.get_by_role("dialog").last
        w.shot("version-name", locator=dialog)
        dialog.get_by_role("textbox").first.fill("Bản có mô tả")
        dialog.get_by_role("textbox").nth(1).fill("Thêm mô tả cho node LLM")
        dialog.get_by_role("button", name=re.compile("^(Publish|Save|Confirm)$")).click()
        w.wait_request("PATCH", "*/workflows/*")
    with w.step("versions:filter-named"):
        _filter(w).click()
        page.get_by_role("dialog").filter(has_text="Only show named versions").get_by_role("switch").click()
        w.wait_request("GET", "*/workflows")
    with w.step("versions:filter-mine"):
        page.get_by_role("dialog").filter(has_text="Only show named versions").get_by_role("button", name="Only yours").click()
        w.wait_request("GET", "*/workflows")
    w.shot("versions-filter")
    with w.step("versions:filter-reset"):
        filters = page.get_by_role("dialog").filter(has_text="Only show named versions")
        filters.get_by_role("button", name="All").click()
        filters.get_by_role("switch").click()
        _filter(w).click()  # close the filter menu (Escape would leave the versions)
        _versions(w).wait_for()
    with w.step("versions:view"):
        page.get_by_role("button", name="# 1").click()
        page.get_by_role("button", name="Restore").wait_for()
    w.shot("version-view")
    with w.step("versions:restore"):
        page.get_by_role("button", name="Restore", exact=True).click()  # no confirmation; the versions close
        w.wait_request("POST", "*/workflows/*/restore")
        page.get_by_role("button", name="Version History").wait_for()
    with w.step("versions:reopen"):
        page.get_by_role("button", name="Version History").click()
        _versions(w).wait_for()
    with w.step("versions:export"):
        with page.expect_download() as info:
            _row_menu(w, "# 1", "Export App")
        info.value.save_as(Path(tempfile.mkdtemp()) / "phien-ban-1.ifpkg")
    with w.step("versions:delete-open"):
        _row_menu(w, "# 1", "Delete")
        page.get_by_role("alertdialog").wait_for()
    w.shot("version-delete")
    with w.step("versions:delete"):
        page.get_by_role("alertdialog").get_by_role("button", name=re.compile("^(Delete|Confirm)$")).click()
        w.wait_request("DELETE", "*/workflows/*")
    with w.step("versions:exit"):
        page.get_by_role("button", name="Exit Versions").click()
        page.get_by_role("button", name="Version History").wait_for()

    # ---- the app package from the canvas: export the saved version, import it back over this app
    package = Path(tempfile.mkdtemp()) / "xuat-ban-canvas.ifpkg"
    with w.step("app:export-open"):
        page.get_by_role("button", name=f"More actions for {APP}").click()
        page.get_by_role("menuitem", name="Export App").click()
        page.get_by_role("alertdialog").filter(has_text="Export Current Saved Version").wait_for()
    w.shot("export-confirm")
    with w.step("app:export"):
        with page.expect_download() as info:
            page.get_by_role("alertdialog").get_by_role("button", name="Confirm").click()
        info.value.save_as(package)
    with w.step("app:import-open"):
        page.get_by_role("button", name=f"More actions for {APP}").click()
        page.get_by_role("menuitem", name="Import App").click()
        page.get_by_role("dialog", name="Import App").wait_for()
    w.shot("import-app")
    with w.step("app:import"):
        dialog = page.get_by_role("dialog", name="Import App")
        with page.expect_file_chooser() as chooser:
            dialog.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(package))
        dialog.get_by_role("button", name="Overwrite and Import").click()
        w.wait_request("POST", "*/apps/imports*")
        dialog.wait_for(state="hidden")


def _row(w, name: str):
    """A version of the list (its button is named by the version's name or number)."""
    return w.page.get_by_role("button", name=name, exact=True).locator("xpath=..")


def _row_menu(w, name: str, item: str):
    row = _row(w, name)
    row.hover()
    row.get_by_role("button", name="More").click()
    w.page.get_by_role("menuitem", name=re.compile("^" + re.escape(item))).click()


def _filter(w):
    """The filter button next to the title "Versions" (no accessible name)."""
    return w.page.get_by_text("Versions", exact=True).locator("xpath=following-sibling::*[@role='button'][1]")
