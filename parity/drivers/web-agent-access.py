"""web-agent-access: an agent's Access Point, Logs and Monitoring pages (spec-05e §2).

Prepared after signing in (not recorded): the model-proxy's scripted agent model (webseed.agent_model); an agent
with that model, published once; a Service API key of the agent and two messages sent with it, so the agent has
two conversations. The browser's clock stays at the flow's start while the conversations are made now, so the
Logs page first widens its period to all time.

Access Point: web app branding settings, embed code, custom frontend, QR code, a new access URL, the web app and
the Service API switched off and on, a Service API key created and deleted. Logs: period, search, source, sort,
a conversation's messages, a dislike with feedback and a like. Monitoring: period and source of the statistics;
tracing with two providers (the harness's fake Langfuse and Phoenix on fake-http), switched, turned off and on,
edited, removed.
"""

import re

from paritylib import webseed

NAME = "Trợ lý tra cứu"
FIRST, SECOND = "Cho tôi hỏi thủ tục đổi GPLX", "Hồ sơ cấp lại GPLX bị mất"
ANSWER = "Bạn đang ở tỉnh nào"  # the scripted agent's answer to a message that does not ask for a prompt change
FAKE = "http://host.docker.internal:8093/trace"


def run(w, ctx):
    page = w.page
    w.login()
    webseed.agent_model(w)
    agent = webseed.published_agent(w, NAME, "Tra cứu GPLX", "Bạn là trợ lý tra cứu thủ tục hành chính.")
    token = w.seed("POST", f"/console/api/agent/{agent}/api-keys")["token"]
    for query in (FIRST, SECOND):
        webseed.agent_chat(token, query)
    _access_point(page, w, agent)
    _logs(page, w)
    _monitoring(page, w)


def _access_point(page, w, agent: str):
    main = page.get_by_role("main")
    with w.step("access:open"):
        w.goto(f"/agents/{agent}/access")
        main.get_by_role("heading", name="Access Point", level=2).wait_for()
    w.shot("access-point")
    web = main.get_by_role("region", name="Web App")
    branding = page.get_by_role("dialog", name="Branding")
    with w.step("webapp:settings-open"):
        web.get_by_role("button", name="Settings").click()
        branding.get_by_role("textbox", name="Web App Name").wait_for()
    w.shot("webapp-settings")
    with w.step("webapp:settings-save"):
        branding.get_by_role("textbox", name="Web App Description").fill("Trợ lý tra cứu GPLX")
        branding.get_by_role("textbox", name="Input placeholder").fill("Nhập câu hỏi")
        branding.get_by_role("button", name="Save").click()
        branding.wait_for(state="detached")
    embed = page.get_by_role("dialog", name="Embed on website")
    with w.step("webapp:embed"):
        web.get_by_role("button", name="Embed Into Site").click()
        embed.get_by_role("tab").nth(1).click()
    w.shot("webapp-embed")
    with w.step("webapp:embed-close"):
        page.keyboard.press("Escape")
        embed.wait_for(state="detached")
    custom = page.get_by_role("dialog", name="Custom Frontend")
    with w.step("webapp:custom-frontend"):
        web.get_by_role("button", name="Custom Frontend").click()
        custom.wait_for()
        page.keyboard.press("Escape")
        custom.wait_for(state="detached")
    qr = page.get_by_role("dialog", name="Show QR code")
    with w.step("webapp:qr"):
        web.get_by_role("button", name="Show QR code").click()
        qr.get_by_role("button", name="Download QR Code").wait_for()
        page.keyboard.press("Escape")
        qr.wait_for(state="detached")
    with w.step("webapp:refresh-url"):
        with page.expect_response(lambda r: r.url.endswith("/site/access-token-reset")):
            web.get_by_role("button", name="Refresh access URL").click()
    switch = web.get_by_role("switch", name="Toggle Web App access")
    with w.step("webapp:disable"):
        switch.click()
        web.get_by_text("Out of service").wait_for()
    with w.step("webapp:enable"):
        switch.click()
        web.get_by_text("In service").wait_for()

    api = main.get_by_role("region", name="Backend Service API")
    keys = page.get_by_role("dialog", name="API Key")
    with w.step("api:keys-open"):
        api.get_by_role("button", name="API Key 1").click()
        keys.get_by_role("button", name="Create new Secret key").wait_for()
    created = page.get_by_role("dialog", name="API key created")
    with w.step("api:key-create"):
        keys.get_by_role("button", name="Create new Secret key").click()
        created.wait_for()
    with w.step("api:key-created-close"):
        created.get_by_role("button", name="I have saved this key").click()
        created.wait_for(state="detached")
    delete = keys.get_by_role("button", name=re.compile("^Delete"))
    with w.step("api:key-delete"):
        delete.last.click()
        page.get_by_role("alertdialog", name="Delete this secret key?").get_by_role("button", name="Delete").click()
        delete.nth(1).wait_for(state="detached")
    with w.step("api:keys-close"):
        keys.get_by_role("button", name="Close").click()
        keys.wait_for(state="detached")
    api_switch = api.get_by_role("switch", name="Toggle Backend Service API access")
    with w.step("api:disable"):
        api_switch.click()
        api.get_by_text("Out of service").wait_for()
    with w.step("api:enable"):
        api_switch.click()
        api.get_by_text("In service").wait_for()


def _logs(page, w):
    main = page.get_by_role("main")
    rows = main.get_by_role("region", name="Logs").get_by_role("table")
    first = rows.get_by_role("button", name=FIRST)
    with w.step("logs:open"):
        page.get_by_role("link", name="Logs").click()
        w.wait_path("/agents/*/logs")
        main.get_by_role("searchbox", name="Search logs").wait_for()
    with w.step("logs:period-all"):
        main.get_by_role("combobox", name="Last 7 days").click()
        page.get_by_role("option", name="All time").click()
        first.wait_for()
    w.shot("logs")
    search = main.get_by_role("searchbox", name="Search logs")
    with w.step("logs:search"):
        search.fill("cấp lại")
        first.wait_for(state="detached")
    with w.step("logs:search-clear"):
        search.fill("")
        first.wait_for()
    with w.step("logs:source"):
        main.get_by_role("combobox", name="Log source").click()
        page.get_by_role("option", name=NAME).click()
        first.wait_for()
    with w.step("logs:sort-field"):
        main.get_by_role("button", name="Sort by: Last Created time").click()
        page.get_by_role("menuitemradio", name="Last Updated time").click()
        first.wait_for()
    with w.step("logs:sort-order"):
        main.get_by_role("button", name="Sort ascending").click()
        first.wait_for()
    detail = page.get_by_role("dialog", name=FIRST)
    with w.step("logs:detail"):
        first.click()
        detail.get_by_text(ANSWER).wait_for()
    w.shot("log-detail")
    feedback = page.get_by_role("dialog", name="Provide Feedback")
    with w.step("logs:dislike"):
        detail.get_by_text(ANSWER).hover()
        detail.get_by_role("button", name="Op. Rate: dislike").click()
        feedback.get_by_role("textbox", name="Feedback Content").fill("Chưa nêu hồ sơ cụ thể")
        w.shot("log-feedback")
        feedback.get_by_role("button", name="Submit").click()
        detail.get_by_role("button", name="Op. Rate: dislike", pressed=True).wait_for()
    with w.step("logs:detail-close"):
        detail.get_by_role("button", name="Close").click()
        detail.wait_for(state="detached")
    second = page.get_by_role("dialog", name=SECOND)
    with w.step("logs:detail-2"):
        rows.get_by_role("button", name=SECOND).click()
        second.get_by_text(ANSWER).wait_for()
    with w.step("logs:like"):
        second.get_by_text(ANSWER).hover()
        second.get_by_role("button", name="Op. Rate: like").click()
        second.get_by_role("button", name="Op. Rate: like", pressed=True).wait_for()
    with w.step("logs:detail-2-close"):
        second.get_by_role("button", name="Close").click()
        second.wait_for(state="detached")


def _monitoring(page, w):
    main = page.get_by_role("main")
    with w.step("monitoring:open"):
        page.get_by_role("link", name="Monitoring").click()
        w.wait_path("/agents/*/monitoring")
        main.get_by_role("heading", name="Total Messages").wait_for()
    w.shot("monitoring")
    with w.step("monitoring:period"):
        main.get_by_role("combobox", name="Time range").click()
        page.get_by_role("option", name="Last 30 days").click()
    with w.step("monitoring:source"):
        main.get_by_role("combobox", name="Source All").click()
        page.get_by_role("option", name=NAME).click()

    panel = page.get_by_role("dialog", name="Tracing")

    def open_panel():
        if not panel.is_visible():
            main.get_by_role("button", name="Tracing app performance").click()
            panel.wait_for()

    def config(provider: str):
        open_panel()
        panel.get_by_role("group", name=provider).get_by_role("button", name="Config").click()
        dialog = page.get_by_role("dialog", name=f"Config {provider}")
        dialog.wait_for()
        return dialog

    with w.step("tracing:open"):
        open_panel()
    w.shot("tracing-providers")
    with w.step("tracing:langfuse-save"):
        dialog = config("Langfuse")
        dialog.get_by_role("textbox", name="Secret Key").fill("sk-lf-parity")
        dialog.get_by_role("textbox", name="Public Key").fill("pk-lf-parity")
        dialog.get_by_role("textbox", name="Host").fill(f"{FAKE}/langfuse")
        dialog.get_by_role("button", name="Save & Enable").click()
        dialog.wait_for(state="detached")
    w.shot("tracing-in-service")
    with w.step("tracing:phoenix-save"):
        dialog = config("Phoenix")
        dialog.get_by_role("textbox", name="API Key").fill("phoenix-parity")
        dialog.get_by_role("textbox", name="Project").fill("parity")
        dialog.get_by_role("textbox", name="Endpoint").fill(f"{FAKE}/phoenix")
        dialog.get_by_role("button", name="Save & Enable").click()
        dialog.wait_for(state="detached")
    with w.step("tracing:use-langfuse"):
        open_panel()
        panel.get_by_role("radio", name="Langfuse").click()
    with w.step("tracing:disable"):
        open_panel()
        panel.get_by_role("switch", name="Tracing").click()
    with w.step("tracing:enable"):
        open_panel()
        panel.get_by_role("switch", name="Tracing").click()
    with w.step("tracing:langfuse-edit"):
        dialog = config("Langfuse")
        dialog.get_by_role("textbox", name="Public Key").fill("pk-lf-parity-2")
        dialog.get_by_role("button", name="Save", exact=True).click()
        dialog.wait_for(state="detached")
    with w.step("tracing:phoenix-remove"):
        dialog = config("Phoenix")
        dialog.get_by_role("button", name="Remove").click()
        confirm = page.get_by_role("alertdialog")
        if confirm.count():
            confirm.get_by_role("button").last.click()
        dialog.wait_for(state="detached")
    with w.step("tracing:close"):
        page.keyboard.press("Escape")
        panel.wait_for(state="detached")
