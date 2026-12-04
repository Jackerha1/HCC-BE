"""web-app-features: content moderation, an API-based variable (external data tool) and a custom endpoint
(API-based extension) made from inside an app (spec-05b §6).

App: the baseline chatbot "parity v nb18deb72a4 chat" (a prompt with input `name`). Features panel: turn content moderation on with a
keyword list, then switch it to a custom endpoint: add one that answers the ping wrongly (refused), add a
working one (fake-http /extension), moderate input and output through it. Add an API-based variable that
queries the same endpoint. Publish, then chat in the debug panel: a question with "cấm" is answered by the
endpoint's preset reply, a plain question by the model.

Needs fake-http (`parity up fake-http`) and `parity sides up` (the SSRF proxy reaches host.docker.internal).
"""

import re

APP = "e360be9d-056b-4a26-9f0a-b979a1dededc"
ENDPOINT = "http://host.docker.internal:8093/extension"
ENDPOINT_NAME = "Kiểm duyệt HCC"
ENDPOINT_KEY = "parity-ext-key"


def _endpoint_pick(page, dialog):
    dialog.get_by_role("button", name="Please select Custom Endpoint").click()
    page.get_by_role("button", name=re.compile("^" + ENDPOINT_NAME)).click()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(f"/app/{APP}/configuration")
        page.get_by_role("heading", name="Orchestrate").wait_for()
    with w.step("features:open"):
        page.get_by_role("button", name="Manage").click()
        page.get_by_role("dialog", name="Features").wait_for()
    w.shot("features")
    features = page.get_by_role("dialog", name="Features")

    # ---- moderation with a keyword list
    settings = page.get_by_role("dialog", name="Content moderation settings")
    with w.step("moderation:enable"):
        features.get_by_role("switch", name="Content moderation").click()
        settings.wait_for()
    with w.step("moderation:keywords"):
        settings.get_by_role("textbox", name="Keywords").fill("cấm\nbí mật")
        settings.get_by_role("textbox", name="Preset replies").fill("Câu hỏi có từ không được phép.")
    w.shot("moderation-keywords")
    with w.step("moderation:keywords-save"):
        settings.get_by_role("button", name="Save").click()
        settings.wait_for(state="hidden")

    # ---- moderation through a custom endpoint
    with w.step("moderation:settings-open"):
        features.get_by_role("button", name="Settings").last.click()
        settings.wait_for()
    with w.step("moderation:api"):
        settings.get_by_role("button", name="Custom Endpoint").click()
        settings.get_by_role("button", name="Please select Custom Endpoint").wait_for()
    add = page.get_by_role("dialog", name="Add Custom Endpoint")
    with w.step("endpoint:add-open"):
        settings.get_by_role("button", name="Please select Custom Endpoint").click()
        page.get_by_role("button", name="Add", exact=True).last.click()
        add.wait_for()
    with w.step("endpoint:ping-fails"):
        add.get_by_role("textbox", name="Name").fill(ENDPOINT_NAME)
        add.get_by_role("textbox", name="API Endpoint").fill(ENDPOINT + "-bad")
        add.get_by_role("textbox", name="API-key").fill(ENDPOINT_KEY)
        add.get_by_role("button", name="Save").click()
        page.get_by_role("dialog", name=re.compile("^connection error")).wait_for()
    w.shot("endpoint-error")
    with w.step("endpoint:save"):
        add.get_by_role("textbox", name="API Endpoint").fill(ENDPOINT)
        add.get_by_role("button", name="Save").click()
        add.wait_for(state="hidden")
    with w.step("moderation:api-pick"):
        _endpoint_pick(page, settings)
        settings.get_by_role("switch", name="Moderate INPUT Content").click()
        settings.get_by_role("switch", name="Moderate OUTPUT Content").click()
    w.shot("moderation-api")
    with w.step("moderation:api-save"):
        settings.get_by_role("button", name="Save").click()
        settings.wait_for(state="hidden")
    with w.step("features:close"):
        features.get_by_role("button", name="Close").click()
        features.wait_for(state="hidden")

    # ---- API-based variable (external data tool)
    variable = page.get_by_role("dialog", name="Add API-based Variable")
    with w.step("variable:api-open"):
        page.get_by_role("button", name="Add").first.click()
        page.get_by_role("menuitem", name="API-based Variable").click()
        variable.wait_for()
    with w.step("variable:api-save"):
        variable.get_by_role("textbox", name="Name", exact=True).fill("Tra cứu hồ sơ")
        variable.get_by_role("textbox", name="Variable Name").fill("ho_so")
        _endpoint_pick(page, variable)
        w.shot("api-variable")
        variable.get_by_role("button", name="Save").click()
        variable.wait_for(state="hidden")
        page.get_by_text("ho_so·Tra cứu hồ sơ").wait_for()

    # ---- publish, then chat in the debug panel
    with w.step("publish"):
        page.get_by_role("button", name="Publish", exact=True).click()
        page.get_by_role("button", name="Publish Update").click()
        page.wait_for_timeout(1000)
    page.keyboard.press("Escape")
    with w.step("chat:blocked"):
        page.get_by_role("textbox", name="Tên").fill("Sở Tư pháp")
        page.get_by_role("textbox", name="Talk to Bot").fill("Câu này bị cấm")
        page.keyboard.press("Enter")
        page.get_by_text("API chặn câu hỏi này.").wait_for(timeout=60_000)
    w.shot("chat-blocked")
    with w.step("chat:answer"):
        page.get_by_role("textbox", name="Talk to Bot").fill("Hạng A1 là gì?")
        page.keyboard.press("Enter")
        page.get_by_text("Hạng A1 là gì?").last.wait_for()
        page.get_by_role("textbox", name="Talk to Bot").wait_for()
