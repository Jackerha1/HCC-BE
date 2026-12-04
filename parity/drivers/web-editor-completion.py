"""web-editor-completion: the configuration page of a text generator app (completion) (spec-05g §2).

A select variable used in the prefix prompt, a knowledge base with its query variable, the features of a text generator
(More like this, Text to Speech with its voice settings), a debug run and its prompt log, publishing, and restoring the
published configuration after a change.

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM, its speech models
as the default text-to-speech and speech-to-text models (Text to Speech only shows with a default TTS model), and a new
completion app (its prefix prompt is `{{query}}` with the paragraph variable `query`).
"""

import re

from paritylib import webseed

APP = "Soạn văn bản thử"
KNOWLEDGE = "GPLX (parity, model-proxy)"
QUERY = "Hồ sơ đổi giấy phép lái xe gồm gì?"


def _main(w):
    return w.page.get_by_role("main")


def _add_button(w, section: str):
    return _main(w).get_by_role("heading", name=section).locator("xpath=following::button[contains(., 'Add')][1]")


def _publish_menu(w):
    return w.page.get_by_role("dialog").filter(has_text="Latest Published")


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    webseed.speech_models(w)
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "completion", "icon_type": "emoji", "icon": "📝", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    with w.step("open"):
        w.goto(f"/app/{app_id}/configuration")
        _main(w).get_by_role("heading", name="Prefix Prompt").wait_for()
        page.get_by_role("button", name="RUN").wait_for()
    w.shot("editor")

    # ---- a select variable, used in the prefix prompt
    with w.step("var:add"):
        _add_button(w, "Variables").click()
        page.get_by_role("menuitem", name="Select").click()
    with w.step("var:edit"):
        _main(w).get_by_role("button", name="Edit").last.click()
        dialog = page.get_by_role("dialog", name="Edit Input Field")
        dialog.get_by_role("textbox", name="Variable Name").fill("loai")
        dialog.get_by_role("textbox", name="Variable Name").press("Tab")  # leaving the name fills the label from it
        dialog.get_by_role("textbox", name="Label Name").fill("Loại thủ tục")
        dialog.get_by_role("button", name="Add option").click()
        dialog.get_by_role("textbox", name="Options 1").fill("Đổi")
        dialog.get_by_role("button", name="Add option").click()
        dialog.get_by_role("textbox", name="Options 2").fill("Cấp lại")
        w.shot("select-variable", locator=dialog)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    with w.step("prompt"):
        page.get_by_role("textbox", name="Prefix Prompt").click()
        page.keyboard.press("Meta+ArrowDown")
        page.keyboard.press("Enter")
        page.keyboard.type("Thủ tục: ")
        page.keyboard.type("{")
        page.get_by_role("listbox", name="Typeahead menu").filter(visible=True).get_by_role(
            "option", name="loai").click()
        page.keyboard.type(". Trả lời ngắn gọn.")

    # ---- knowledge, queried with a variable
    picker = page.get_by_role("dialog", name="Select reference Knowledge")
    with w.step("knowledge:add"):
        _add_button(w, "Knowledge").click()
        picker.get_by_role("button", name=re.compile("^" + re.escape(KNOWLEDGE))).click()
        picker.get_by_role("button", name="Add").click()
        picker.wait_for(state="detached")
        _main(w).get_by_role("button", name="Choose query variable").wait_for()
    with w.step("knowledge:query"):
        _main(w).get_by_role("button", name="Choose query variable").click()
        page.get_by_role("dialog").last.get_by_text(re.compile(r"\bquery\b")).first.click()  # the app's variables
        _main(w).get_by_role("button", name=re.compile(r"\bquery\b")).wait_for()
    w.shot("knowledge")

    # ---- features
    features = page.get_by_role("dialog", name="Features")
    with w.step("features:open"):
        page.get_by_role("button", name="Enable feature to enhance web app user experience").click()
        features.wait_for()
    w.shot("features", locator=features)
    with w.step("features:more-like-this"):
        features.get_by_role("switch", name="More like this").click()
    with w.step("features:tts"):
        features.get_by_role("switch", name="Text to Speech").click()
    voice = page.get_by_role("dialog").filter(has_text="Voice Settings").last
    with w.step("voice:open"):
        features.get_by_role("button", name="Voice Settings").click()
        voice.get_by_role("combobox", name="Language").wait_for()
    with w.step("voice:language"):
        voice.get_by_role("combobox", name="Language").click()
        page.get_by_role("listbox").last.get_by_role("option", name="Vietnamese").click()
        voice.get_by_role("combobox", name="Language").filter(has_text="Vietnamese").wait_for()
    w.shot("voice", locator=voice)
    with w.step("voice:close"):
        voice.get_by_role("button", name="Close").click()
    with w.step("features:close"):
        features.get_by_role("button", name="Close").click()
        features.wait_for(state="detached")
    w.shot("configured")

    # ---- a debug run
    with w.step("run", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="Query", exact=True).fill(QUERY)
        page.get_by_role("combobox", name="Loại thủ tục").click()
        page.get_by_role("option", name="Đổi").click()
        page.get_by_role("button", name="RUN").click()
        page.get_by_text(re.compile(r"^\d+ chars$")).wait_for(timeout=60_000)
    w.shot("run")
    with w.step("run:log"):
        _main(w).get_by_role("button", name="Log").click()
        page.get_by_text("PROMPT LOG").wait_for()
    w.shot("prompt-log")
    with w.step("run:log-close"):
        page.get_by_text("PROMPT LOG").locator("xpath=following::button[@aria-label='Close'][1]").click()
        page.get_by_text("PROMPT LOG").wait_for(state="detached")
    with w.step("run:clear"):
        page.get_by_role("button", name="Clear").click()

    # ---- publish, then restore the published configuration after a change
    with w.step("publish:menu"):
        _main(w).get_by_role("button", name="Publish", exact=True).click()
        _publish_menu(w).wait_for()
    w.shot("publish-menu", locator=_publish_menu(w))
    with w.step("publish"):
        _publish_menu(w).get_by_role("button", name="Publish Update").click()
        w.wait_request("POST", f"/console/api/apps/{app_id}/model-config")
        _publish_menu(w).get_by_text("Up to date").wait_for()
    with w.step("publish:close"):
        page.keyboard.press("Escape")
    with w.step("change"):
        _main(w).get_by_role("button", name="Delete").last.click()  # the variable `loai`
        _main(w).get_by_text("Loại thủ tục").first.wait_for(state="detached")
    with w.step("restore:open"):
        _main(w).get_by_role("button", name="Publish", exact=True).click()
        _publish_menu(w).get_by_role("button", name="Restore").click()
        page.get_by_role("alertdialog", name="Confirm reset?").wait_for()
    w.shot("restore-confirm", locator=page.get_by_role("alertdialog", name="Confirm reset?"))
    with w.step("restore"):
        page.get_by_role("alertdialog", name="Confirm reset?").get_by_role("button", name="Confirm").click()
        _main(w).get_by_text("Loại thủ tục").first.wait_for()
