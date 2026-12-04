"""web-trigger-integrations: the trigger page of the integrations and trigger subscriptions (spec-05d §5).

The baseline has no trigger plugin and the browser has no marketplace, so the flow attaches the harness's trigger
probe (probe-trigger-plugin/: one event, subscriptions made by hand or by the plugin with an API key or OAuth)
through the daemon's remote debugging port and stops it at the end. Its OAuth consent page is the fake MCP
server's, served to the browser by paritylib.webconsent. The test webhook goes to Dify's callback URL directly
(not through the recorder): it is what another service would send, not something the page asks for.

Search and the tag filter (both asked of the server); the plugin's detail and its event; a subscription by hand
(callback URL, a received request in its logs, a webhook secret), renamed; a wrong API key, then a subscription
with an API key, edited after verifying the stored key again; an OAuth client with consent in a popup, a
subscription with OAuth, deleted; the OAuth client saved without authorizing, then removed; the plugin's menu.
"""

import httpx
from paritylib import debugplugin, webconsent
from paritylib.config import ROOT

PROBE, PROBE_ID = "probe_trigger", "parity/probe_trigger"
MANUAL, API, OAUTH = "Phòng thủ công", "Phòng khóa API", "Phòng OAuth"


def _new(page, option: str):
    page.get_by_role("button", name="New subscription").click()
    page.get_by_role("option", name=option).click()


def _row(page, name: str, button: str):
    """The Edit and Delete buttons of a subscription show while the pointer is on it."""
    page.get_by_text(name, exact=True).hover()
    page.get_by_role("button", name=button).click()


def _client_settings(page):
    page.get_by_role("button", name="New subscription").click()
    page.get_by_role("button", name="OAuth Client Settings").click()


def run(w, ctx):
    page = w.page
    w.login()
    webconsent.forward(page.context)
    debugplugin.attach(w, PROBE, ROOT / "probe-trigger-plugin", PROBE_ID)
    try:
        _flow(page, w)
    finally:
        debugplugin.stop(PROBE)


def _flow(page, w):
    main = page.get_by_role("main")
    card = page.get_by_role("region", name="Trigger").get_by_role("button", name="Parity trigger probe")
    with w.step("open"):
        w.goto("/integrations/trigger")
        card.wait_for()
    w.shot("trigger", full_page=True)
    search = main.get_by_role("searchbox", name="Search")
    with w.step("search"):
        search.fill("github")
        main.get_by_role("status").filter(has_text="0 results").wait_for()
        search.fill("")
        card.wait_for()
    with w.step("tags"):
        main.get_by_role("button", name="Tags").click()
        page.get_by_role("checkbox", name="RAG").click()
        main.get_by_role("status").filter(has_text="0 results").wait_for()
        page.keyboard.press("Escape")
        main.get_by_role("button", name="Clear selected tags: RAG").click()
        card.wait_for()

    drawer = page.get_by_role("dialog").filter(has_text="A trigger with manual, API key and OAuth subscriptions")
    with w.step("detail"):
        card.click()
        drawer.get_by_role("button", name="New subscription").wait_for()
    w.shot("detail")
    with w.step("event"):
        drawer.get_by_role("button", name="New message").click()
        page.get_by_text("Only messages containing this word").wait_for()
        w.shot("event")
        page.get_by_role("button", name="Back").click()
        drawer.get_by_role("button", name="New subscription").wait_for()

    # ---- a subscription made by hand: the other service is given the callback URL
    manual = page.get_by_role("dialog", name="Manual Setup")
    callback = manual.get_by_role("textbox", name="Callback URL")
    with w.step("manual:open"):
        _new(page, "Paste URL to create a new subscription")
        page.wait_for_function("el => el.value.includes('/triggers/plugin/')", arg=callback.element_handle(), timeout=30_000)
    with w.step("manual:log", timeout=60):
        hook = httpx.post(callback.input_value(), json={"text": "xin chào"}, headers={"User-Agent": "parity-webhook"}, timeout=30)
        hook.raise_for_status()
        manual.get_by_role("button", name="Request #1").click()
        manual.locator(".view-lines").first.filter(has_text="parity-webhook").wait_for()  # the request, in a code view
        w.shot("manual-log")
    with w.step("manual:create"):
        manual.get_by_role("textbox", name="Subscription Name").fill(MANUAL)
        manual.get_by_role("textbox", name="Webhook Secret").fill("bi-mat-thu")
        manual.get_by_role("button", name="Create").click()
        manual.wait_for(state="hidden")
        drawer.get_by_text(MANUAL, exact=True).wait_for()
    edit = page.get_by_role("dialog", name="Edit Subscription")
    with w.step("manual:edit"):
        _row(page, MANUAL, "Edit")
        edit.get_by_role("textbox", name="Subscription Name").fill(f"{MANUAL} (sửa)")
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        drawer.get_by_text(f"{MANUAL} (sửa)", exact=True).wait_for()

    # ---- a subscription the plugin makes with an API key
    api = page.get_by_role("dialog", name="Create with API Key")
    with w.step("api:wrong"):
        _new(page, "Create with API Key")
        api.get_by_role("textbox", name="API Key").fill("sai-khoa")
        api.get_by_role("button", name="Verify").click()
        api.get_by_text("API key is not valid").wait_for()
        w.shot("api-wrong")
    with w.step("api:verify"):
        api.get_by_role("textbox", name="API Key").fill("parity-trigger-key")
        api.get_by_role("button", name="Verify").click()
        api.get_by_role("textbox", name="Room").wait_for()
    with w.step("api:create"):
        api.get_by_role("textbox", name="Subscription Name").fill(API)
        api.get_by_role("textbox", name="Room").fill("phong-1")
        w.shot("api-config")
        api.get_by_role("button", name="Create").click()
        api.wait_for(state="hidden")
        drawer.get_by_text(API, exact=True).wait_for()
    with w.step("api:edit"):
        _row(page, API, "Edit")
        edit.get_by_role("button", name="Verify").click()  # the stored key, shown masked
        edit.get_by_role("textbox", name="Room").wait_for()
        edit.get_by_role("textbox", name="Subscription Name").fill(f"{API} (sửa)")
        edit.get_by_role("textbox", name="Room").fill("phong-2")
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        drawer.get_by_text(f"{API} (sửa)", exact=True).wait_for()

    # ---- OAuth: the client, then a subscription the plugin makes with the token
    oauth = page.get_by_role("dialog", name="Create with OAuth")
    with w.step("oauth:authorize", timeout=90):
        _client_settings(page)
        oauth.get_by_role("textbox", name="Client ID").fill("parity-app")
        oauth.get_by_role("textbox", name="Client Secret").fill("parity-app-secret")
        w.shot("oauth-client")
        webconsent.consent(page, oauth.get_by_role("button", name="Save and Authorize"))
        oauth.get_by_role("textbox", name="Room").wait_for()
    with w.step("oauth:create"):
        oauth.get_by_role("textbox", name="Subscription Name").fill(OAUTH)
        oauth.get_by_role("textbox", name="Room").fill("phong-3")
        oauth.get_by_role("button", name="Create").click()
        oauth.wait_for(state="hidden")
        drawer.get_by_text(OAUTH, exact=True).wait_for()
    w.shot("subscriptions")
    with w.step("oauth:delete"):
        _row(page, OAUTH, "Delete")
        page.get_by_role("alertdialog", name=f"Delete {OAUTH}?").get_by_role("button", name="Confirm Delete").click()
        drawer.get_by_text(OAUTH, exact=True).wait_for(state="detached")
    with w.step("client:save"):
        _client_settings(page)
        oauth.get_by_role("textbox", name="Client ID").fill("parity-app-2")
        oauth.get_by_role("button", name="Save only").click()
        oauth.wait_for(state="hidden")
    with w.step("client:remove"):
        _client_settings(page)
        oauth.get_by_role("button", name="Remove").click()
        oauth.wait_for(state="hidden")
    with w.step("plugin-menu"):
        drawer.get_by_role("button", name="More actions").click()
        page.get_by_role("menu", name="More actions").get_by_role("menuitem", name="View README").wait_for()
        page.keyboard.press("Escape")
