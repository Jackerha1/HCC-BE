"""web-widget-embed: the chatbot embedded in another site with the embed code of the Access Point (spec-05g §9).

The embed code is the contract: the driver copies both codes of the "Embed on website" dialog as they are (the iframe,
and the script with window.difyChatbotConfig that adds a chat bubble at the bottom right) into two host pages that
fake-http serves on its own origin (http://localhost:8093/host/<name>), then chats through each of them.

Prepared after signing in to the console (not recorded): the model-proxy's scripted canvas model and a chat app on it
with an opener and follow-up questions.
"""

import httpx

from paritylib import webseed

APP = "Trợ lý cổng dịch vụ công"
OPENER = "Xin chào! Tôi trả lời về giấy phép lái xe."
QUESTION = "Hồ sơ đổi giấy phép lái xe gồm gì?"
HOST = "http://localhost:8093/host"  # fake-http (FAKE_HTTP_PORT): another origin than the web app's


def _host_page(name: str, title: str, embed_code: str) -> str:
    html = (f"<!doctype html><html lang='vi'><head><meta charset='utf-8'><title>{title}</title></head>"
            f"<body><h1>{title}</h1><p>Trang thử nhúng chatbot.</p>\n{embed_code}\n</body></html>")
    httpx.put(f"{HOST}/{name}", content=html.encode(), timeout=10).raise_for_status()
    return f"{HOST}/{name}"


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = webseed.canvas_app(w, "chat", APP, "💬", "#E0F2FE", "", opening_statement=OPENER,
                                suggested_questions_after_answer={"enabled": True})

    # ---- the embed codes of the Access Point
    dialog = page.get_by_role("dialog", name="Embed on website")
    with w.step("access:open"):
        w.goto(f"/app/{app_id}/access-point")
        page.get_by_role("button", name="Embed Into Site").wait_for()
    with w.step("embed:open"):
        page.get_by_role("button", name="Embed Into Site").click()
        dialog.get_by_role("tabpanel").get_by_role("region").wait_for()
    iframe_code = dialog.get_by_role("tabpanel").get_by_role("region").inner_text()
    w.shot("embed-iframe", locator=dialog)
    with w.step("embed:script"):
        dialog.get_by_role("tab").nth(1).click()
        dialog.get_by_role("tabpanel").get_by_text("difyChatbotConfig").wait_for()
    script_code = dialog.get_by_role("tabpanel").get_by_role("region").inner_text()
    w.shot("embed-script", locator=dialog)
    with w.step("embed:extension"):
        dialog.get_by_role("tab").nth(2).click()
    w.shot("embed-extension", locator=dialog)
    with w.step("embed:close"):
        dialog.get_by_role("button", name="Close").click()
        dialog.wait_for(state="hidden")
    iframe_page = _host_page("iframe.html", "Cổng dịch vụ công (iframe)", iframe_code)
    widget_page = _host_page("widget.html", "Cổng dịch vụ công", script_code)

    # ---- the iframe code: the chat inside the host page
    frame = page.frame_locator("iframe").first
    with w.step("iframe:open"):
        page.goto(iframe_page)
        frame.get_by_text(OPENER).wait_for()
    w.shot("iframe")
    with w.step("iframe:send", quiet=1.5, timeout=90):
        frame.get_by_role("textbox", name=f"Talk to {APP}").fill(QUESTION)
        frame.get_by_role("button", name="Send").click()
        frame.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)

    # ---- the script code: a chat bubble, its window
    bubble = page.locator("#dify-chatbot-bubble-button")
    window = page.locator("#dify-chatbot-bubble-window")
    chat = page.frame_locator("#dify-chatbot-bubble-window")
    with w.step("widget:open"):
        page.goto(widget_page)
        bubble.wait_for()  # the window's frame loads hidden right away
        chat.get_by_text(OPENER).wait_for(state="attached")  # loaded, not shown yet
    w.shot("widget-bubble")
    with w.step("widget:bubble"):
        bubble.click()
        window.wait_for()
    w.shot("widget-window")
    with w.step("widget:send", quiet=1.5, timeout=90):
        chat.get_by_role("textbox", name=f"Talk to {APP}").fill(QUESTION)
        chat.get_by_role("button", name="Send").click()
        chat.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)
    w.shot("widget-answer")
    with w.step("widget:expand"):
        chat.get_by_role("button", name="Expand").click()
    w.shot("widget-expanded")
    with w.step("widget:close"):
        bubble.click()
        window.wait_for(state="hidden")
