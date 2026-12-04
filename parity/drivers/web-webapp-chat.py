"""web-webapp-chat: the public web app of a chat app, /chat/<code> (spec-05g §5).

The page opens without a console session of its own (a passport for the app code); the conversation's inputs; voice
input; an answer with citations, follow-up questions and a conversation name made by the model; rating (like, undo,
dislike with feedback); reading the answer aloud; regenerating; a follow-up question; stopping a streaming answer; the
conversation list (pin, rename, a new conversation, switching, unpin, delete); the chat settings, reset, About.

Prepared after signing in to the console (not recorded): the model-proxy's scripted canvas model and its speech models
(the scripted transcript "Hạng A1 là gì?" for any recording), and a chat app on them with an input `tinh`, an opener
with an opening question, follow-up questions, citations, speech to text, text to speech and the knowledge base
"GPLX (parity, model-proxy)". The browser's fake microphone records a test tone.
"""

import re

from paritylib import webseed

APP = "Hỏi đáp GPLX"
OPENER = "Xin chào! Tôi trả lời về giấy phép lái xe."
FIRST_Q = "Hồ sơ đổi giấy phép lái xe gồm gì?"
TITLE = "Hồ sơ đổi giấy phép lái xe"  # the scripted model's conversation name (model-proxy/server.py CANVAS_TITLE)
TRANSCRIPT = "Hạng A1 là gì?"  # the scripted speech-to-text answer
SLOW = "[[parity:slow-stream]]"  # model-proxy streams this answer slowly (model-proxy/server.py SLOW_MARKER)
RENAMED = "Đổi GPLX ở Hà Nội"


def _box(page):
    return page.get_by_role("textbox", name=f"Talk to {APP}")


def _rate(page, name: str, pressed: bool | None = None):
    if pressed is None:
        return page.get_by_role("button", name=f"User Rate: {name}")
    return page.get_by_role("button", name=f"User Rate: {name}", pressed=pressed)


def _answer(page, nth: int = 0):
    return page.get_by_text("Hồ sơ cấp đổi giấy phép lái xe gồm").nth(nth)


def _conversation_menu(page, name, item: str):
    row = page.get_by_role("button", name=name, exact=True).first  # the list comes before the chat
    row.hover()
    row.locator("xpath=..").get_by_role("button", name="More").click()
    page.get_by_role("menuitem", name=item).click()


def run(w, ctx):
    page = w.page
    w.login()
    w.context.grant_permissions(["microphone"])
    webseed.canvas_model(w)
    webseed.speech_models(w)
    app_id = webseed.canvas_app(
        w, "chat", APP, "🚗", "#E0F2FE", "Hỏi đáp thủ tục giấy phép lái xe",
        pre_prompt="Bạn là trợ lý thủ tục hành chính của {{tinh}}.",
        user_input_form=[{"text-input": {"variable": "tinh", "label": "Tỉnh", "required": True, "max_length": 48,
                                         "default": ""}}],
        opening_statement=OPENER, suggested_questions=[FIRST_Q], suggested_questions_after_answer={"enabled": True},
        retriever_resource={"enabled": True}, speech_to_text={"enabled": True},
        text_to_speech={"enabled": True, "voice": "alloy", "language": "vi-VN", "autoPlay": "disabled"},
        dataset_configs=webseed.knowledge_config(w))
    code = webseed.site_code(w, app_id)

    with w.step("open"):
        w.goto(f"/chat/{code}")
        page.get_by_role("textbox", name="Tỉnh").wait_for()
    w.shot("inputs")
    with w.step("start"):
        page.get_by_role("textbox", name="Tỉnh").fill("Hà Nội")
        page.get_by_role("button", name="Start Chat").click()
        page.get_by_text(OPENER).wait_for()
    w.shot("opener")

    # ---- voice input
    with w.step("voice:start"):
        page.get_by_role("button", name="Voice input").click()
        page.get_by_role("button", name="Stop recording").wait_for()
        page.wait_for_timeout(1500)  # a second and a half of the fake microphone's tone
    w.shot("voice")
    with w.step("voice:stop"):
        page.get_by_role("button", name="Stop recording").click()
        page.wait_for_function("([name, text]) => [...document.querySelectorAll('textarea')].some("
                               "t => t.value === text)", arg=[APP, TRANSCRIPT])

    # ---- an answer: citations, follow-up questions, the conversation's name
    with w.step("send", quiet=1.5, timeout=90):
        page.get_by_role("button", name=FIRST_Q, exact=True).click()  # the opening question sends itself
        page.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)
        page.get_by_role("button", name=TITLE, exact=True).wait_for()  # the list shows the generated name
    w.shot("answer")
    with w.step("citation"):
        page.get_by_role("button", name=re.compile(r"\.txt$")).first.click()
        page.get_by_role("dialog").filter(has_text="Thông tư").first.wait_for()
    w.shot("citation")
    with w.step("citation:close"):
        page.keyboard.press("Escape")

    # ---- rating, reading aloud, regenerating
    with w.step("like"):
        _rate(page, "like").click()
        _rate(page, "like", pressed=True).wait_for()
    with w.step("unlike"):
        _rate(page, "like").click()
        _rate(page, "like", pressed=False).wait_for()
    dialog = page.get_by_role("dialog", name="Provide Feedback")
    with w.step("dislike:open"):
        _rate(page, "dislike").click()
        dialog.wait_for()
    dialog.get_by_role("textbox", name="Feedback Content").fill("Thiếu lệ phí")
    w.shot("feedback", locator=dialog)
    with w.step("dislike"):
        dialog.get_by_role("button", name="Submit").click()
        dialog.wait_for(state="hidden")
        _rate(page, "dislike", pressed=True).wait_for()
    with w.step("play"):
        _answer(page).hover()
        page.get_by_role("button", name="Play").first.click()
        page.get_by_role("button", name="Pause").or_(page.get_by_role("button", name="Play")).first.wait_for()
    with w.step("regenerate", quiet=1.5, timeout=90):
        _answer(page).hover()
        page.get_by_role("button", name="Regenerate").click()
        page.get_by_text(re.compile(r"^2\s*/\s*2$")).wait_for(timeout=60_000)
    with w.step("previous"):
        page.get_by_role("button", name="Previous").click()
        page.get_by_text(re.compile(r"^1\s*/\s*2$")).wait_for()

    # ---- a follow-up question, then a streaming answer stopped
    with w.step("follow-up", quiet=1.5, timeout=90):
        page.get_by_role("button", name="Lệ phí bao nhiêu?").first.click()
        page.get_by_text("Lệ phí bao nhiêu?", exact=True).last.wait_for()
        page.get_by_text("CITATIONS").nth(1).wait_for(timeout=60_000)
    with w.step("stop", quiet=1.5, timeout=90):
        _box(page).fill(f"Kể chi tiết {SLOW}")
        page.get_by_role("button", name="Send").click()
        page.get_by_text("Phần một.").last.wait_for(timeout=60_000)  # the first part: the task is known
        w.shot("streaming")
        page.get_by_role("button", name="Stop responding").click()
        page.get_by_role("button", name="Stop responding").wait_for(state="detached")
    w.shot("stopped")

    # ---- the conversation list
    with w.step("conv:pin"):
        _conversation_menu(page, TITLE, "Pin")
        page.get_by_text("Pinned", exact=True).wait_for()
    rename = page.get_by_role("dialog", name="Rename Conversation")
    with w.step("conv:rename-open"):
        _conversation_menu(page, TITLE, "Rename")
        rename.wait_for()
    with w.step("conv:rename"):
        rename.get_by_role("textbox", name="Conversation name").fill(RENAMED)
        rename.get_by_role("button", name="Save").click()
        rename.wait_for(state="hidden")  # the list keeps the old name until it is read again (the next answer)
    with w.step("conv:new"):
        page.get_by_role("button", name="Start New chat").click()
        page.get_by_role("button", name="New conversation").wait_for()
        page.get_by_role("button", name="Edit").first.wait_for()  # the inputs collapsed, empty: the box is disabled
    w.shot("new-chat")
    with w.step("conv:inputs"):
        page.get_by_role("button", name="Edit").first.click()
        page.get_by_role("textbox", name="Tỉnh").fill("Đà Nẵng")
    with w.step("conv:start"):
        page.get_by_role("button", name="Start Chat").click()
        page.get_by_text(OPENER).wait_for()
    with w.step("conv:send", quiet=1.5, timeout=90):
        page.get_by_role("button", name=FIRST_Q, exact=True).click()
        page.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)
        page.get_by_role("button", name=RENAMED, exact=True).wait_for()  # the list read again: the new name
        page.get_by_role("button", name=TITLE, exact=True).wait_for()  # and the new conversation's name
    w.shot("conversations")
    with w.step("conv:switch"):
        page.get_by_role("button", name=RENAMED, exact=True).click()
        # its history opens on the latest branch: the regenerated answer (2 / 2), not the branch asked further
        page.get_by_text(re.compile(r"^2\s*/\s*2$")).wait_for()
    with w.step("conv:unpin"):
        _conversation_menu(page, RENAMED, "Unpin")
        page.get_by_text("Pinned", exact=True).wait_for(state="hidden")
    delete = page.get_by_role("alertdialog", name="Delete conversation")
    with w.step("conv:delete-open"):
        _conversation_menu(page, TITLE, "Delete")
        delete.wait_for()
    with w.step("conv:delete"):
        delete.get_by_role("button", name="Confirm").click()
        delete.wait_for(state="hidden")
        page.get_by_role("button", name=TITLE, exact=True).wait_for(state="detached")

    # ---- settings of the conversation, reset, About
    with w.step("settings"):
        page.get_by_role("button", name="View chat settings").click()
        page.get_by_role("dialog").filter(has_text="New chat setup").wait_for()
    w.shot("settings")
    with w.step("settings:close"):
        page.keyboard.press("Escape")
    with w.step("reset"):
        page.get_by_role("button", name="Reset conversation").click()
        page.get_by_role("button", name="Start Chat").wait_for()
    about = page.get_by_role("dialog", name=APP)
    with w.step("about"):
        page.get_by_role("button", name="More").last.click()  # the settings button under the list
        page.get_by_role("menuitem", name="About").click()
        about.wait_for()
    w.shot("about", locator=about)
    with w.step("about:close"):
        about.get_by_role("button", name="Close").click()
        about.wait_for(state="hidden")
