"""web-webapp-completion: the public web app of a text generator app, /completion/<code> (spec-05g §6).

Run once (an answer read aloud, liked, saved, more like this), the saved answers (open, delete), a batch run from a CSV
file and About.

Prepared after signing in to the console (not recorded): the model-proxy's scripted canvas model and its speech models,
and a completion app on them with the input `chu_de` ("Chủ đề"), More like this and text to speech.
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

APP = "Soạn thông báo"


def _answer(page, nth: int = 0):
    return page.get_by_text("Hồ sơ cấp đổi giấy phép lái xe gồm").nth(nth)


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    w.login()
    webseed.canvas_model(w)
    webseed.speech_models(w)
    app_id = webseed.canvas_app(
        w, "completion", APP, "📝", "#FEF3C7", "Soạn câu thông báo ngắn",
        pre_prompt="Viết một câu thông báo ngắn về {{chu_de}}.",
        user_input_form=[{"text-input": {"variable": "chu_de", "label": "Chủ đề", "required": True, "max_length": 64,
                                         "default": ""}}],
        more_like_this={"enabled": True},
        text_to_speech={"enabled": True, "voice": "alloy", "language": "vi-VN", "autoPlay": "disabled"})
    code = webseed.site_code(w, app_id)

    with w.step("open"):
        w.goto(f"/completion/{code}")
        page.get_by_role("textbox", name="Chủ đề").wait_for()
    w.shot("run-once")
    with w.step("run", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="Chủ đề").fill("lịch tiếp dân")
        page.get_by_role("button", name="Execute").click()
        _answer(page).wait_for(timeout=60_000)
    with w.step("play"):
        _answer(page).hover()
        page.get_by_role("button", name="Play").first.click()
        page.get_by_role("button", name="Pause").or_(page.get_by_role("button", name="Play")).first.wait_for()
    with w.step("like"):
        _answer(page).hover()
        page.get_by_role("button", name="like", exact=True).click()
    with w.step("save"):
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("tab", name=re.compile(r"^Saved\s*1$")).wait_for()
    with w.step("more-like-this", quiet=1.5, timeout=90):
        page.get_by_role("button", name="More like this").click()
        _answer(page, 1).wait_for(timeout=60_000)
    w.shot("answers")
    with w.step("saved"):
        page.get_by_role("tab", name=re.compile("^Saved")).click()
        page.get_by_role("tabpanel").get_by_role("button", name="Delete").wait_for()
    w.shot("saved")
    with w.step("saved:delete"):
        page.get_by_role("tabpanel").get_by_role("button", name="Delete").click()
        page.get_by_text("You haven't saved a result yet!", exact=False).wait_for()

    csv = folder / "thong-bao.csv"
    csv.write_text("Chủ đề\nlịch tiếp dân\nnghỉ lễ\n", encoding="utf-8")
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
