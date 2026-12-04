"""web-editor-chat: the configuration page of a chat app (Chatbot) (spec-05g §1).

Model settings, the prompt generator, prompt variables (add, edit, delete) and the prompt with a variable, a knowledge
base with its retrieval settings, the chat features (conversation opener with an opening question, follow-up questions),
the debug chat (an answer with citations and follow-up questions, a follow-up question, restart), debugging with two
models side by side, publishing the configuration, and the prompt generator (its prompt replaces the current one; the
debug area then asks to restart).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM (a fixed answer,
three follow-up questions, the prompt generator's output) and a new chat app. The knowledge base "GPLX (parity,
model-proxy)" is in the baseline (its embeddings go through the model-proxy).

The configuration page does not save by itself: the configuration goes with every debug message (`model_config`) and is
saved only by publishing (`POST /apps/<id>/model-config`).
"""

import re

from paritylib import webseed

APP = "Chatbot thử"
KNOWLEDGE = "GPLX (parity, model-proxy)"
QUESTION = "Hồ sơ đổi giấy phép lái xe gồm gì?"
OPENER = "Xin chào! Tôi trả lời về giấy phép lái xe."


def _main(w):
    return w.page.get_by_role("main")


def _add_button(w, section: str):
    """The Add button of a section ("Variables", "Knowledge")."""
    return _main(w).get_by_role("heading", name=section).locator("xpath=following::button[contains(., 'Add')][1]")


def _field_dialog(w):
    return w.page.get_by_role("dialog", name=re.compile("^(Add|Edit) Input Field$"))


def _publish_menu(w):
    return w.page.get_by_role("dialog").filter(has_text="Latest Published")


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "chat", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    with w.step("open"):
        w.goto(f"/app/{app_id}/configuration")
        _main(w).get_by_role("heading", name="Orchestrate").wait_for()
        page.get_by_role("textbox", name="Talk to Bot").wait_for()
    w.shot("editor")

    # ---- model settings
    settings = page.get_by_role("dialog", name="Model Settings")
    with w.step("model:settings"):
        page.get_by_role("button", name="Model Settings").click()
        settings.get_by_role("spinbutton", name="Temperature").fill("0.3")
    w.shot("model-settings", locator=settings)
    with w.step("model:close"):
        settings.get_by_role("button", name="Close").click()
        settings.wait_for(state="detached")

    # ---- variables
    with w.step("var:add"):
        _add_button(w, "Variables").click()
        page.get_by_role("menuitem", name="Short Text").click()
    with w.step("var:edit"):
        _main(w).get_by_role("button", name="Edit").last.click()  # the new row (its name still empty)
        dialog = _field_dialog(w)
        dialog.get_by_role("textbox", name="Variable Name").fill("tinh")
        dialog.get_by_role("textbox", name="Variable Name").press("Tab")  # leaving the name fills the label from it
        dialog.get_by_role("textbox", name="Label Name").fill("Tỉnh")
        w.shot("variable", locator=dialog)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    with w.step("var:add-2"):
        _add_button(w, "Variables").click()
        page.get_by_role("menuitem", name="Paragraph").click()
    with w.step("var:delete"):
        _main(w).get_by_role("button", name="Delete").last.click()
        _main(w).get_by_role("button", name="Delete").nth(1).wait_for(state="detached")

    # ---- the prompt, with the variable
    with w.step("prompt"):
        page.get_by_role("textbox", name="Instructions").click()
        page.keyboard.type("Bạn là trợ lý thủ tục hành chính của ")
        page.keyboard.type("{")
        page.get_by_role("listbox", name="Typeahead menu").filter(visible=True).get_by_role(
            "option", name="tinh").click()
        page.keyboard.type(". Trả lời ngắn gọn.")

    # ---- knowledge
    picker = page.get_by_role("dialog", name="Select reference Knowledge")
    with w.step("knowledge:open"):
        _add_button(w, "Knowledge").click()
        picker.get_by_role("button", name=re.compile("^" + re.escape(KNOWLEDGE))).wait_for()
    w.shot("knowledge-picker", locator=picker)
    with w.step("knowledge:add"):
        picker.get_by_role("button", name=re.compile("^" + re.escape(KNOWLEDGE))).click()
        picker.get_by_role("button", name="Add").click()
        picker.wait_for(state="detached")
    retrieval = page.get_by_role("dialog").filter(has_text="Multi-path retrieval")
    with w.step("retrieval:open"):
        _main(w).get_by_role("button", name="Retrieval Setting").click()
        retrieval.wait_for()
    w.shot("retrieval", locator=retrieval)
    with w.step("retrieval"):
        retrieval.get_by_role("textbox", name="Top K").fill("3")
        retrieval.get_by_role("button", name="Save").click()
        retrieval.wait_for(state="detached")

    # ---- features
    features = page.get_by_role("dialog", name="Features")
    with w.step("features:open"):
        page.get_by_role("button", name="Manage").click()
        features.wait_for()
    w.shot("features", locator=features)
    with w.step("features:opener"):
        features.get_by_role("switch", name="Conversation Opener").click()
        features.get_by_role("button", name="Edit opener").click()
        opener = page.get_by_role("dialog", name="Conversation Opener")
        opener.get_by_role("textbox").first.click()
        page.keyboard.type(OPENER)
        opener.get_by_text("Add option", exact=True).click()
        opener.get_by_role("textbox").last.fill(QUESTION)
        w.shot("opener", locator=opener)
        opener.get_by_role("button", name="Save").click()
        opener.wait_for(state="detached")
    with w.step("features:follow-up"):
        features.get_by_role("switch", name="Follow-up").click()
    with w.step("features:close"):
        features.get_by_role("button", name="Close").click()
        features.wait_for(state="detached")
    w.shot("configured")

    # ---- debug chat
    # turning follow-up on once the opener shows in the debug area is a format change: it asks to restart
    with w.step("debug:formatting"):
        page.get_by_text("Formatting changed").wait_for()
        w.shot("formatting-changed")
        _main(w).get_by_role("button", name="Restart", exact=True).filter(visible=True).last.click()
        page.get_by_text("Formatting changed").wait_for(state="detached")
    with w.step("debug:send", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="Tỉnh", exact=True).fill("Hà Nội")
        page.get_by_role("textbox", name="Talk to Bot").fill(QUESTION)
        page.get_by_role("button", name="Send").click()
        page.get_by_role("button", name="Lệ phí bao nhiêu?").first.wait_for(timeout=60_000)
    w.shot("debug-answer")
    with w.step("debug:citation"):
        _main(w).get_by_role("button", name=re.compile(r"\.txt$")).first.click()
        page.get_by_role("dialog").filter(has_text="Thông tư").first.wait_for()
    w.shot("citation")
    with w.step("debug:citation-close"):
        page.keyboard.press("Escape")
    with w.step("debug:follow-up", quiet=1.5, timeout=90):
        page.get_by_role("button", name="Lệ phí bao nhiêu?").first.click()  # sends itself
        page.get_by_text("CITATIONS").nth(1).wait_for(timeout=60_000)  # the second answer
        page.get_by_text("Try to ask").wait_for()
    with w.step("debug:restart"):
        page.get_by_role("button", name="Restart").click()
        page.get_by_role("button", name="Regenerate").first.wait_for(state="detached")

    # ---- two models side by side
    with w.step("multi:on"):
        page.get_by_role("button", name="Model Settings").click()
        settings.get_by_role("button", name="Debug as Multiple Models").click()
        _main(w).get_by_role("button", name="Select your model").wait_for()
    with w.step("multi:model"):
        _main(w).get_by_role("button", name="Select your model").click()
        settings.get_by_role("button", name="Configure model").click()
        models = page.get_by_role("dialog", name="Configure model")
        models.get_by_role("searchbox", name="Search model").fill("canvas")
        models.get_by_role("button", name="Canvas thử (proxy)").click()
        settings.get_by_role("button", name="Close").click()
        settings.wait_for(state="detached")
    with w.step("multi:send", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="Talk to Bot").fill("Lệ phí bao nhiêu?")
        page.get_by_role("button", name="Send").click()
        page.get_by_text("Try to ask").nth(1).wait_for(timeout=60_000)  # both columns answered
    w.shot("multi")

    # ---- publish
    with w.step("publish:menu"):
        _main(w).get_by_role("button", name="Publish", exact=True).click()
        _publish_menu(w).wait_for()
    w.shot("publish-menu", locator=_publish_menu(w))
    with w.step("publish"):
        _publish_menu(w).get_by_role("button", name="Publish", exact=True).click()
        page.get_by_role("menuitem", name=re.compile("^#1 ")).click()  # with two models: publish which one
        w.wait_request("POST", f"/console/api/apps/{app_id}/model-config")
        _publish_menu(w).get_by_text("Up to date").wait_for()
    with w.step("publish:close"):
        page.keyboard.press("Escape")
    with w.step("multi:off"):
        _main(w).get_by_text("#2", exact=True).locator("xpath=following::button[@aria-label='More'][1]").click()
        page.get_by_role("menuitem", name="Debug as Single Model").click()
        _main(w).get_by_text("#2", exact=True).wait_for(state="detached")

    # ---- prompt generator
    generator = page.get_by_role("dialog", name="Prompt Generator")
    with w.step("generate:open"):
        _main(w).get_by_role("button", name="Generate", exact=True).click()
        generator.wait_for()
    with w.step("generate", timeout=60):
        generator.get_by_role("textbox", name="Instructions").click()
        page.keyboard.type("Trả lời lịch sự, ngắn gọn, bằng tiếng Việt.")
        generator.get_by_role("button", name="Generate", exact=True).click()
        generator.get_by_role("button", name="Apply").wait_for(timeout=60_000)
    w.shot("generator", locator=generator)
    with w.step("generate:apply"):
        generator.get_by_role("button", name="Apply").click()
        confirm = page.get_by_role("alertdialog", name="Override existing configuration?")
        w.shot("generator-confirm", locator=confirm)
        confirm.get_by_role("button", name="Confirm").click()
        page.get_by_role("heading", name="Prompt Generator").wait_for(state="detached")
        # a changed prompt after the debug chat has run: the debug area asks to restart
        page.get_by_text("Formatting changed").wait_for()
    w.shot("formatting-changed")
    with w.step("generate:restart"):
        _main(w).get_by_role("button", name="Restart", exact=True).filter(visible=True).last.click()
        page.get_by_text("Formatting changed").wait_for(state="detached")
