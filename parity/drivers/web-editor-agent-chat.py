"""web-editor-agent-chat: the configuration page of a legacy agent app (agent-chat) (spec-05g §3).

The deprecation notice, the agent settings (maximum iterations), the instructions, a tool of an MCP server (add, its
information), the debug chat (the agent calls the tool once, then answers; the tool call's request and response; the
log detail with its tracing) and publishing.

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM (given tools it
calls the first one with sample values, then answers once the tool's result came back), the MCP server "MCP thử" of
fake-mcp (tools echo, add, cities, fail) and a new agent-chat app.
"""

import re

from paritylib import webseed

APP = "Agent cũ thử"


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
    webseed.mcp_provider(w)
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": APP, "mode": "agent-chat", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]

    with w.step("open"):
        w.goto(f"/app/{app_id}/configuration")
        _main(w).get_by_role("heading", name="Tools").wait_for()
        page.get_by_role("textbox", name="Talk to Bot").wait_for()
    w.shot("editor")
    notice = page.get_by_role("dialog").filter(has_text="legacy Agent app type is deprecated")
    with w.step("legacy"):
        _main(w).get_by_role("button", name="Legacy Agent").click()
        notice.wait_for()
    w.shot("legacy", locator=notice)
    with w.step("legacy:close"):
        page.keyboard.press("Escape")
        notice.wait_for(state="detached")

    settings = page.get_by_role("dialog", name="Agent Settings")
    with w.step("agent:settings"):
        _main(w).get_by_role("button", name="Agent Settings").click()
        settings.get_by_role("spinbutton", name="Maximum Iterations").fill("5")
    w.shot("agent-settings", locator=settings)
    with w.step("agent:save"):
        settings.get_by_role("button", name="Save").click()
        settings.wait_for(state="detached")
    with w.step("prompt"):
        page.get_by_role("textbox", name="Instructions").click()
        page.keyboard.type("Bạn là trợ lý thủ tục hành chính. Dùng tool khi cần.")

    # ---- a tool of an MCP server
    picker = page.get_by_role("dialog", name="Add tool")
    with w.step("tools:open"):
        _add_button(w, "Tools").click()
        picker.get_by_role("button", name="MCP thử").wait_for()
    w.shot("tool-picker", locator=picker)
    with w.step("tools:provider"):
        picker.get_by_role("button", name="MCP thử").click()
        picker.get_by_role("button", name="echo", exact=True).wait_for()
    with w.step("tools:add"):
        picker.get_by_role("button", name="echo", exact=True).click()
        _main(w).get_by_text("1/1 Enabled").wait_for()
    with w.step("tools:close"):
        page.keyboard.press("Escape")
        picker.wait_for(state="detached")
    info = page.get_by_role("dialog", name="echo")
    with w.step("tools:info"):
        _main(w).get_by_role("button", name="echo", exact=True).hover()  # the row's buttons show on hover
        _main(w).get_by_role("button", name="Info & Settings").click()
        info.get_by_role("heading", name="echo").wait_for()
    w.shot("tool-info", locator=info)
    with w.step("tools:info-close"):
        info.get_by_role("button", name="Close").click()
        info.wait_for(state="detached")
    w.shot("configured")

    # ---- debug chat: the agent calls the tool
    with w.step("debug:send", quiet=1.5, timeout=90):
        page.get_by_role("textbox", name="Talk to Bot").fill("Nhắc lại giúp tôi: hồ sơ đổi bằng lái")
        page.get_by_role("button", name="Send").click()
        _main(w).get_by_role("button", name="Used echo").wait_for(timeout=60_000)
        _main(w).get_by_text(re.compile("Token spent")).wait_for(timeout=60_000)
    with w.step("debug:tool"):
        _main(w).get_by_role("button", name="Used echo").click()
        _main(w).get_by_text("Response").first.wait_for()
    w.shot("debug-tool")
    log = page.get_by_text("Log Detail", exact=True)
    with w.step("debug:log"):
        _main(w).get_by_text("Hồ sơ cấp đổi giấy phép lái xe").first.hover()
        _main(w).get_by_role("button", name="Log").click()
        log.wait_for()
    w.shot("log-detail")
    with w.step("debug:tracing"):
        page.get_by_text("TRACING", exact=True).click()
    w.shot("log-tracing")
    with w.step("debug:log-close"):
        log.locator("xpath=following::button[@aria-label='Close'][1]").click()
        log.wait_for(state="detached")

    # ---- publish
    with w.step("publish:menu"):
        _main(w).get_by_role("button", name="Publish", exact=True).click()
        _publish_menu(w).wait_for()
    with w.step("publish"):
        _publish_menu(w).get_by_role("button", name="Publish Update").click()
        w.wait_request("POST", f"/console/api/apps/{app_id}/model-config")
        _publish_menu(w).get_by_text("Up to date").wait_for()
    w.shot("published", locator=_publish_menu(w))
    with w.step("publish:close"):
        page.keyboard.press("Escape")
