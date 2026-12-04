"""web-webapp-workflow: the public web app of a workflow app, /workflow/<code> (spec-05g §7).

Run once (the workflow's progress, result and details), a run stopped while its LLM streams, a batch run from a CSV
file and About.

Prepared after signing in to the console (not recorded): the model-proxy's scripted canvas model and the published
workflow of web-canvas-run-debug (User Input `cau_hoi` -> LLM -> Code -> Output).
"""

import importlib.util
import re
import tempfile
from pathlib import Path

from paritylib import webseed

_spec = importlib.util.spec_from_file_location("run_debug", Path(__file__).with_name("web-canvas-run-debug.py"))
_run_debug = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_run_debug)

APP = "Tra cứu thủ tục"
QUESTION = "Hồ sơ đổi giấy phép lái xe gồm gì?"
SLOW = "[[parity:slow-stream]]"  # model-proxy streams this answer slowly (model-proxy/server.py SLOW_MARKER)


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": _run_debug.DSL.format(name=APP)})["app_id"]
    w.seed("POST", f"/console/api/apps/{app_id}/workflows/publish", json={})
    code = webseed.site_code(w, app_id)
    box = page.get_by_role("textbox", name="Câu hỏi")

    with w.step("open"):
        w.goto(f"/workflow/{code}")
        box.wait_for()
    with w.step("run", quiet=1.5, timeout=90):
        box.fill(QUESTION)
        page.get_by_role("button", name="Execute").click()
        page.get_by_role("img", name="Workflow Process succeeded").wait_for(timeout=60_000)
    w.shot("result")
    with w.step("detail"):
        page.get_by_text("DETAIL", exact=True).click()
        page.get_by_text("JSON OUTPUT", exact=True).wait_for()
    w.shot("detail")
    with w.step("result"):
        page.get_by_text("RESULT", exact=True).click()
    with w.step("process"):
        page.get_by_role("button", name=re.compile("^Workflow Process")).click()  # folds the node list
    with w.step("clear"):
        page.get_by_role("button", name="Clear").click()

    with w.step("stop", quiet=1.5, timeout=90):
        box.fill(f"Kể chi tiết {SLOW}")
        page.get_by_role("button", name="Execute").click()
        page.get_by_text("Phần một.").last.wait_for(timeout=60_000)  # the LLM streams: the task is known
        page.get_by_role("button", name="Stop Run").click()
        page.get_by_text("Aborted: User requested stop").wait_for()
    w.shot("stopped")

    csv = folder / "cau-hoi.csv"
    csv.write_text(f"Câu hỏi\n{QUESTION}\nLệ phí bao nhiêu?\n", encoding="utf-8")
    with w.step("batch:tab"):
        page.get_by_role("tab", name="Run Batch").click()
        page.get_by_text("Download the template here").wait_for()
    w.shot("batch-tab")
    with w.step("batch:file"):
        with page.expect_file_chooser() as chooser:
            page.get_by_text("browse", exact=True).click()
        chooser.value.set_files(str(csv))
        page.get_by_role("tabpanel").get_by_role("button", name="Execute").and_(page.locator(":enabled")).wait_for()
    with w.step("batch", quiet=1.5, timeout=120):
        page.get_by_role("tabpanel").get_by_role("button", name="Execute").click()
        page.get_by_text(re.compile(r"^2 runs$", re.I)).wait_for(timeout=90_000)
    w.shot("batch")

    about = page.get_by_role("dialog", name=APP)
    with w.step("about"):
        page.get_by_role("button", name="More").first.click()
        page.get_by_role("menuitem", name="About").click()
        about.wait_for()
    with w.step("about:close"):
        about.get_by_role("button", name="Close").click()
        about.wait_for(state="hidden")
