"""web-datasource-integrations: the data source page of the integrations and datasource credentials (spec-05d §4).

The baseline has no datasource plugin, and the ones in the daemon's store check their credentials against real
services (Notion, Firecrawl, GitLab, Azure). So the flow attaches the harness's datasource probe
(probe-datasource-plugin/: an online-document datasource taking an API key or OAuth) through the daemon's remote
debugging port and stops it at the end. Its OAuth consent page is the fake MCP server's, served to the browser by
paritylib.webconsent.

Search the page; a wrong API key; an API key visible only to me; an OAuth client and an OAuth credential (consent
in a popup); make it the default; rename it; authorize it again ("Change authorized pages"); edit the API key;
remove the OAuth credential; remove the OAuth client; the plugin's menu.
"""

from paritylib import debugplugin, webconsent
from paritylib.config import ROOT

PROBE, PROBE_ID = "probe_datasource", "parity/probe_datasource"
KEY, OAUTH = "Khóa nguồn", "Parity workspace"  # OAUTH: the name the probe gives its OAuth credential
RENAMED = "Không gian thử"


def _menu(page, credential: str, item: str):
    page.get_by_role("button", name=f"More {credential}").click()
    page.get_by_role("menu", name=f"More {credential}").get_by_role("menuitem", name=item).click()


def _configure(page):
    page.get_by_role("button", name="Configure Datasource probe").click()


def run(w, ctx):
    page = w.page
    w.login()
    webconsent.forward(page.context)
    debugplugin.attach(w, PROBE, ROOT / "probe-datasource-plugin", PROBE_ID)
    try:
        _flow(page, w)
    finally:
        debugplugin.stop(PROBE)


def _flow(page, w):
    sources = page.get_by_role("region", name="Data Source")
    with w.step("open"):
        w.goto("/integrations/data-source")
        sources.get_by_role("button", name="Configure Datasource probe").wait_for()
    w.shot("data-source", full_page=True)
    search = page.get_by_role("main").get_by_role("searchbox", name="Search")
    with w.step("search"):
        search.fill("notion")
        sources.get_by_role("status").filter(has_text="Data Sources: 0 results").wait_for()
        search.fill("")
        sources.get_by_role("button", name="Configure Datasource probe").wait_for()

    key_form = page.get_by_role("dialog", name="API Key Authorization Configuration")
    with w.step("key-wrong"):
        _configure(page)
        page.get_by_role("button", name="Add API Key").click()
        key_form.get_by_role("textbox", name="Authorization Name").fill("Khóa sai")
        key_form.get_by_role("textbox", name="API Key").fill("sai-khoa")
        key_form.get_by_role("button", name="Save").click()
        error = page.get_by_role("region", name="Notifications").get_by_role("dialog").filter(has_text="API key is not valid")
        error.wait_for()
        # the message carries the plugin's whole traceback (paths of this machine): let it go before any screenshot
        error.wait_for(state="detached")
    with w.step("key"):
        key_form.get_by_role("textbox", name="Authorization Name").fill(KEY)
        key_form.get_by_role("textbox", name="API Key").fill("parity-datasource-key")
        key_form.get_by_role("button", name="Who can use: All team members").click()
        page.get_by_role("menuitemradio", name="Only me").click()
        key_form.get_by_role("button", name="Who can use: Only me").wait_for()
        w.shot("key")
        key_form.get_by_role("button", name="Save").click()
        key_form.wait_for(state="hidden")
        sources.get_by_role("button", name=f"More {KEY}").wait_for()

    client = page.get_by_role("dialog", name="OAuth Client Settings")
    visibility = page.get_by_role("dialog", name="Who can use")
    with w.step("oauth-client"):
        _configure(page)
        page.get_by_role("button", name="Setup OAuth Client").click()
        client.get_by_role("textbox").first.fill("parity-app")
        client.get_by_role("textbox", name="Client Secret", exact=True).fill("parity-app-secret")
        w.shot("oauth-client")
        client.get_by_role("button", name="Save and Authorize").click()
        visibility.get_by_role("button", name="Authorize").wait_for()
    with w.step("oauth", timeout=90):
        webconsent.consent(page, visibility.get_by_role("button", name="Authorize"))
        sources.get_by_role("button", name=f"More {OAUTH}").wait_for()
    w.shot("connected")
    with w.step("default"):
        with page.expect_response(lambda r: "/auth/plugin/datasource/list" in r.url):
            _menu(page, OAUTH, "Set as default")
    with w.step("rename"):
        _menu(page, OAUTH, "Rename")
        sources.get_by_role("textbox", name=f"Rename {OAUTH}").fill(RENAMED)
        sources.get_by_role("button", name="Save").click()
        sources.get_by_role("button", name=f"More {RENAMED}").wait_for()
    with w.step("reauthorize", timeout=90):
        page.get_by_role("button", name=f"More {RENAMED}").click()
        webconsent.consent(page, page.get_by_role("menuitem", name="Change authorized pages"))
        sources.get_by_role("button", name=f"More {RENAMED}").wait_for()
    with w.step("key-edit"):
        _menu(page, KEY, "Edit")
        key_form.get_by_role("textbox", name="Authorization Name").fill(f"{KEY} (sửa)")
        key_form.get_by_role("button", name="Save").click()
        key_form.wait_for(state="hidden")
        sources.get_by_role("button", name=f"More {KEY} (sửa)").wait_for()
    remove = page.get_by_role("alertdialog", name="Are you sure Delete?")
    with w.step("remove"):
        _menu(page, RENAMED, "Remove")
        remove.get_by_role("button", name="Confirm").click()
        sources.get_by_role("button", name=f"More {RENAMED}").wait_for(state="detached")
    with w.step("client-remove"):
        _configure(page)
        page.get_by_role("button", name="OAuth Client Settings").click()
        client.get_by_role("button", name="Remove").click()
        client.wait_for(state="hidden")
    with w.step("plugin-menu"):
        page.keyboard.press("Escape")
        sources.get_by_role("button", name="More actions for Parity datasource probe").click()
        page.get_by_role("menu", name="More actions for Parity datasource probe").get_by_role("menuitem", name="View README").wait_for()
        w.shot("plugin-menu")
        page.keyboard.press("Escape")
