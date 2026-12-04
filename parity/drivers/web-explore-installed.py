"""web-explore-installed: the workspace's web apps as installed apps, and the Learn Dify part of home (spec-05e §6).

Every app of the workspace is also an installed app, listed under "Web apps" in the sidebar and opened at
`/installed/<id>` in the console's own session. The flow hides the Learn Dify cards of home (after opening one), searches
the web apps, chats with a chatbot (voice input, feedback, an answer read aloud, regenerate, a question edited,
conversations pinned, renamed, deleted), pins an app in the sidebar, runs a text generator (read aloud, save, more like
this, batch from CSV) and a workflow (once and in batch). The apps use the model-proxy's scripted models (chat, text to
speech, speech to text), so nothing comes from the upstream; the browser's fake microphone records a test tone.

Not recordable on a self-hosted Community edition: the trial apps of Explore (`ENABLE_TRIAL_APP` is off and no product
path creates a `trial_apps` row; the backend routes are covered by the HTTP flows), and the explore page itself, which
the console merged into home (`/explore/apps` goes to `/`; "View more" opens the marketplace).
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

CHAT, COMPLETION, WORKFLOW = "Hỏi đáp GPLX", "Soạn thông báo", "Tra cứu mã hồ sơ"
FIRST_Q, SECOND_Q = "Hồ sơ đổi GPLX gồm gì?", "Hạng A1 là gì?"
EDITED = "Hồ sơ đổi GPLX cần những giấy tờ gì?"
TRANSCRIPT = "Hạng A1 là gì?"  # the scripted speech-to-text answer (model-proxy/server.py)
SPEECH = {"text_to_speech": {"enabled": True, "voice": "alloy", "language": "en-US", "autoPlay": "disabled"}}
RENAMED = "Đổi GPLX"
ANSWER = "Trợ lý thử"  # the scripted model's answer to a request without tools (model-proxy/server.py)
LEARN_CARD = "Knowledge Retrieval + Chatbot"


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    w.login()
    w.context.grant_permissions(["microphone"])
    webseed.agent_model(w)
    webseed.speech_models(w)
    _scripted_app(w, "chat", CHAT, "🚗", "#E0F2FE", "Hỏi đáp thủ tục giấy phép lái xe",
                  opening_statement="Xin chào! Tôi trả lời câu hỏi về giấy phép lái xe.",
                  suggested_questions=[SECOND_Q], suggested_questions_after_answer={"enabled": True},
                  user_input_form=[], pre_prompt="Bạn là trợ lý hỏi đáp giấy phép lái xe.",
                  speech_to_text={"enabled": True}, **SPEECH)
    _scripted_app(w, "completion", COMPLETION, "📝", "#FEF3C7", "",
                  opening_statement="", suggested_questions=[], more_like_this={"enabled": True}, **SPEECH,
                  pre_prompt="Viết một câu thông báo ngắn về {{topic}}.",
                  user_input_form=[{"text-input": {"variable": "topic", "label": "Chủ đề", "required": True,
                                                   "max_length": 64, "default": ""}}])
    webseed.workflow_app(w, WORKFLOW)
    _home(page, w)
    _search(page, w)
    _chat(page, w)
    _conversations(page, w)
    _sidebar_pin(page, w)
    _completion(page, w, folder)
    _workflow(page, w, folder)


def _scripted_app(w, mode: str, name: str, icon: str, background: str, description: str, **config) -> str:
    """An app of `mode` with the baseline chatbot's settings, the scripted model and `config` on top."""
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": name, "mode": mode, "icon_type": "emoji", "icon": icon, "icon_background": background,
        "description": description})["id"]
    base = w.seed("GET", f"/console/api/apps/{webseed.CHATBOT}")["model_config"]
    model_config = {k: v for k, v in base.items() if k not in ("created_at", "created_by", "updated_at", "updated_by")}
    model_config["model"] = {"provider": webseed.AGENT_PROVIDER, "name": webseed.AGENT_MODEL, "mode": "chat",
                             "completion_params": {}}
    model_config.update(config)
    w.seed("POST", f"/console/api/apps/{app_id}/model-config", json=model_config)
    return app_id


def _until(page, check, timeout: float = 30):
    for _ in range(int(timeout * 10)):
        if check():
            return
        page.wait_for_timeout(100)
    raise TimeoutError("condition not met")


def _main(page):
    return page.get_by_role("main")


def _web_apps(page):
    return page.get_by_role("navigation", name="Web apps")


def _home(page, w):
    with w.step("home:open"):  # again, so that the sidebar lists the apps made after signing in
        w.goto("/")
        page.get_by_role("region", name="Learn Dify").wait_for()
        _web_apps(page).get_by_role("link", name=WORKFLOW).wait_for()
    w.shot("home")
    learn = page.get_by_role("region", name="Learn Dify")
    with w.step("learn:open"):
        learn.get_by_role("button", name=LEARN_CARD).click()
        page.get_by_role("dialog", name=f"Create app from {LEARN_CARD}").wait_for()
    with w.step("learn:cancel"):
        page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        page.get_by_role("dialog").wait_for(state="hidden")
    with w.step("learn:hide"):
        learn.get_by_role("button", name="Hide").click()
        learn.wait_for(state="hidden")


def _search(page, w):
    box = page.get_by_role("searchbox", name="Search web apps")
    with w.step("apps:search-open"):
        page.get_by_role("complementary").get_by_role("button", name="Search", exact=True).click()
        box.wait_for()
    with w.step("apps:search"):
        box.fill("gplx")
        _web_apps(page).get_by_role("link", name=COMPLETION).wait_for(state="hidden")
        _web_apps(page).get_by_role("link", name=CHAT).wait_for()
    w.shot("web-apps-search")
    with w.step("apps:search-none"):
        box.fill("zzz")
        _web_apps(page).get_by_text("No web apps found").first.wait_for()
    with w.step("apps:search-clear"):
        box.fill("")
        _web_apps(page).get_by_role("link", name=COMPLETION).wait_for()


def _answer(page, nth: int = 0):
    return _main(page).get_by_text(ANSWER, exact=True).nth(nth)


def _rate(page, name: str, pressed: bool | None = None):
    _answer(page).hover()
    if pressed is None:
        return _main(page).get_by_role("button", name=f"User Rate: {name}")
    return _main(page).get_by_role("button", name=f"User Rate: {name}", pressed=pressed)


def _chat(page, w):
    with w.step("chat:open"):
        _web_apps(page).get_by_role("link", name=CHAT).click()
        w.wait_path("/installed/*")
        page.get_by_role("textbox", name=f"Talk to {CHAT}").wait_for()
    box = page.get_by_role("textbox", name=f"Talk to {CHAT}")
    with w.step("chat:voice-start"):
        page.get_by_role("button", name="Voice input").click()
        page.get_by_role("button", name="Stop recording").wait_for()
        page.wait_for_timeout(1500)  # a second and a half of the fake microphone's tone
    w.shot("voice-input")
    with w.step("chat:voice-stop"):
        page.get_by_role("button", name="Stop recording").click()
        _until(page, lambda: box.input_value() == TRANSCRIPT)
    with w.step("chat:send"):
        box.fill(FIRST_Q)
        page.get_by_role("button", name="Send").click()
        _answer(page).wait_for()
    with w.step("chat:like"):
        _rate(page, "like").click()
        _rate(page, "like", pressed=True).wait_for()
    with w.step("chat:unlike"):
        _rate(page, "like").click()
        _rate(page, "like", pressed=False).wait_for()
    with w.step("chat:dislike-open"):
        _rate(page, "dislike").click()
        page.get_by_role("dialog", name="Provide Feedback").wait_for()
    dialog = page.get_by_role("dialog", name="Provide Feedback")
    dialog.get_by_role("textbox", name="Feedback Content").fill("Thiếu danh sách giấy tờ cần nộp")
    w.shot("feedback")
    with w.step("chat:dislike"):
        dialog.get_by_role("button", name="Submit").click()
        dialog.wait_for(state="hidden")
        _rate(page, "dislike", pressed=True).wait_for()
    with w.step("chat:play"):
        _answer(page).hover()
        _main(page).get_by_role("button", name="Play").click()
        _main(page).get_by_role("button", name="Pause").or_(_main(page).get_by_role("button", name="Play")).first.wait_for()
    with w.step("chat:regenerate"):
        _answer(page).hover()
        _main(page).get_by_role("button", name="Regenerate").click()
        _main(page).get_by_text(re.compile(r"^2\s*/\s*2$")).wait_for()
    with w.step("chat:previous"):
        _main(page).get_by_role("button", name="Previous").click()
        _main(page).get_by_text(re.compile(r"^1\s*/\s*2$")).wait_for()
    with w.step("chat:edit-open"):
        _main(page).get_by_text(FIRST_Q, exact=True).last.hover()
        _main(page).get_by_role("button", name="Edit").click()
        _main(page).get_by_role("button", name="Save").wait_for()
    with w.step("chat:edit"):
        _main(page).locator("textarea").first.fill(EDITED)
        _main(page).get_by_role("button", name="Save").click()
        _main(page).get_by_text(EDITED, exact=True).wait_for()
        _answer(page).wait_for()


def _conversation_menu(page, name: str, item: str):
    row = _main(page).get_by_role("button", name=name, exact=True).first  # the list comes before the chat
    row.hover()
    row.locator("xpath=..").get_by_role("button", name="More").click()
    page.get_by_role("menuitem", name=item).click()


def _conversations(page, w):
    main = _main(page)
    with w.step("conv:pin"):
        _conversation_menu(page, re.compile("^" + re.escape(FIRST_Q[:12])), "Pin")
        main.get_by_text("Pinned", exact=True).wait_for()
    with w.step("conv:rename-open"):
        _conversation_menu(page, re.compile("^" + re.escape(FIRST_Q[:12])), "Rename")
        page.get_by_role("dialog", name="Rename Conversation").wait_for()
    with w.step("conv:rename"):
        dialog = page.get_by_role("dialog", name="Rename Conversation")
        dialog.get_by_role("textbox", name="Conversation name").fill(RENAMED)
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
    with w.step("conv:new"):
        main.get_by_role("button", name="Start New chat").click()
        main.get_by_role("button", name="New conversation").wait_for()
    with w.step("conv:send"):
        main.get_by_role("button", name=SECOND_Q, exact=True).click()  # the opening statement's question
        _answer(page).wait_for()
        main.get_by_role("button", name=RENAMED, exact=True).wait_for()  # the list read again shows the new name
    with w.step("conv:switch"):
        main.get_by_role("button", name=RENAMED, exact=True).click()
        main.get_by_text(EDITED, exact=True).wait_for()  # the history shows the latest branch: the edited question
    w.shot("conversations")
    with w.step("conv:unpin"):
        _conversation_menu(page, RENAMED, "Unpin")
        main.get_by_text("Pinned", exact=True).wait_for(state="hidden")
    with w.step("conv:delete-open"):
        _conversation_menu(page, SECOND_Q, "Delete")
        page.get_by_role("alertdialog", name="Delete conversation").wait_for()
    with w.step("conv:delete"):
        page.get_by_role("alertdialog", name="Delete conversation").get_by_role("button", name="Confirm").click()
        page.get_by_role("alertdialog").wait_for(state="hidden")
        _until(page, lambda: main.get_by_role("button", name=SECOND_Q, exact=True).count() == 1)  # the greeting's
    with w.step("conv:reset"):
        main.get_by_role("button", name="Reset conversation").click()
        main.get_by_role("button", name="New conversation").wait_for()
    with w.step("chat:collapse"):
        main.get_by_role("button", name="Collapse Sidebar").click()
        main.get_by_role("button", name="Expand Sidebar").last.wait_for()
    with w.step("chat:expand"):
        main.get_by_role("button", name="Expand Sidebar").last.click()
        main.get_by_role("button", name="Collapse Sidebar").wait_for()
    with w.step("chat:about"):
        main.get_by_role("button", name="More").last.click()  # the settings button under the list
        page.get_by_role("menuitem", name="About").click()
        page.get_by_role("dialog", name=CHAT).wait_for()
    with w.step("chat:about-close"):
        page.get_by_role("dialog", name=CHAT).get_by_role("button", name="Close").click()
        page.get_by_role("dialog", name=CHAT).wait_for(state="hidden")


def _sidebar_pin(page, w):
    def menu(item: str):
        _web_apps(page).get_by_role("link", name=CHAT).hover()
        page.get_by_role("button", name=f"More actions for {CHAT}").click()
        page.get_by_role("menuitem", name=item).click()

    with w.step("app:pin"):
        menu("Pin")
        page.get_by_text("Success", exact=True).first.wait_for()
    w.shot("web-app-pinned")
    with w.step("app:unpin"):
        menu("Unpin")


def _batch(page, w, prefix: str, csv: Path):
    with w.step(f"{prefix}:batch-tab"):
        page.get_by_role("tab", name="Run Batch").click()
        page.get_by_text("Download the template here").wait_for()
    with w.step(f"{prefix}:batch-file"):
        with page.expect_file_chooser() as chooser:
            page.get_by_text("browse", exact=True).click()
        chooser.value.set_files(str(csv))
        page.get_by_role("tabpanel").get_by_role("button", name=re.compile("execute", re.I)).and_(
            page.locator(":enabled")).wait_for()
    with w.step(f"{prefix}:batch"):
        page.get_by_role("tabpanel").get_by_role("button", name=re.compile("execute", re.I)).click()
        _main(page).get_by_text(re.compile(r"^2 runs$", re.I)).wait_for()


def _completion(page, w, folder: Path):
    main = _main(page)
    with w.step("completion:open"):
        _web_apps(page).get_by_role("link", name=COMPLETION).click()
        page.get_by_role("textbox", name="Chủ đề").wait_for()
    with w.step("completion:run"):
        page.get_by_role("textbox", name="Chủ đề").fill("lịch tiếp dân")
        main.get_by_role("button", name="Execute").click()
        _answer(page).wait_for()
    with w.step("completion:play"):
        _answer(page).hover()
        main.get_by_role("button", name="Play").click()
        main.get_by_role("button", name="Pause").or_(main.get_by_role("button", name="Play")).first.wait_for()
    with w.step("completion:like"):
        _answer(page).hover()
        main.get_by_role("button", name="like", exact=True).click()
    with w.step("completion:save"):
        main.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("tab", name=re.compile(r"^Saved\s*1$")).wait_for()
    with w.step("completion:more"):
        main.get_by_role("button", name="More like this").click()
        _answer(page, 1).wait_for()
    w.shot("completion")
    with w.step("completion:saved"):
        page.get_by_role("tab", name=re.compile("^Saved")).click()
        page.get_by_role("tabpanel").get_by_role("button", name="Delete").wait_for()
    w.shot("completion-saved")
    with w.step("completion:saved-delete"):
        page.get_by_role("tabpanel").get_by_role("button", name="Delete").click()
        page.get_by_text("You haven't saved a result yet!", exact=False).wait_for()
    csv = folder / "thong-bao.csv"
    csv.write_text("Chủ đề\nlịch tiếp dân\nnghỉ lễ\n", encoding="utf-8")
    _batch(page, w, "completion", csv)
    w.shot("batch")


def _workflow(page, w, folder: Path):
    main = _main(page)
    with w.step("workflow:open"):
        _web_apps(page).get_by_role("link", name=WORKFLOW).click()
        page.get_by_role("textbox", name="q", exact=True).wait_for()
    with w.step("workflow:run"):
        page.get_by_role("textbox", name="q", exact=True).fill("HS-2026-001")
        main.get_by_role("button", name="Execute").click()
        main.get_by_role("img", name="Workflow Process succeeded").wait_for()
    with w.step("workflow:detail"):
        main.get_by_text("DETAIL", exact=True).click()
        main.get_by_text("JSON OUTPUT", exact=True).wait_for()
    w.shot("workflow")
    csv = folder / "ma-ho-so.csv"
    csv.write_text("q\nHS-2026-001\nHS-2026-002\n", encoding="utf-8")
    _batch(page, w, "workflow", csv)
