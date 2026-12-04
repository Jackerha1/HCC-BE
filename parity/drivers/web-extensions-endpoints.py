"""web-extensions-endpoints: the Agent Strategy, Extension and Custom Endpoint pages of the integrations (spec-05d §6).

Prepared after signing in (not recorded):
- the agent strategy plugin langgenius/agent 0.0.52 is installed from HCC/plugin-packages (the baseline has none);
- the harness's endpoint probe (probe-endpoint-plugin/: endpoints only, so the console counts it as an extension) is
  attached through the daemon's remote debugging port and stopped at the end.
A custom endpoint (API-based extension) points at fake-http's /extension, which answers the ping with "pong", and
at /extension-bad, which does not. The call on a plugin endpoint's URL goes to Dify directly: it is what another
service would send, not something the page asks for.

Agent Strategy: search, the plugin's strategies and a strategy's parameters. Extension: the plugin's detail, set up
an endpoint, call it, disable and enable it, edit it and call it again (the secret setting, sent back masked, is
kept), remove it. Custom Endpoint: a ping that fails, then a working one; search; edit; delete.
"""

import httpx
from paritylib import debugplugin
from paritylib.client import FlowError
from paritylib.config import ROOT
from paritylib.toolsteps import AGENT_PACKAGE, PACKAGE_DIR

PROBE, PROBE_ID = "probe_endpoint", "parity/probe_endpoint"
PLUGIN = "/console/api/workspaces/current/plugin"
EXTENSION = "http://host.docker.internal:8093/extension"
API_NAME, ENDPOINT_NAME = "Kiểm duyệt ngoài", "Lời chào thử"


def _install_agent(w, page):
    """Upload and install the agent strategy package the way the install dialog does, and wait for its task."""
    data = (PACKAGE_DIR / AGENT_PACKAGE).read_bytes()
    pkg = {"name": AGENT_PACKAGE, "mimeType": "application/octet-stream", "buffer": data}
    uid = w.seed("POST", f"{PLUGIN}/upload/pkg", multipart={"pkg": pkg})["unique_identifier"]
    task = w.seed("POST", f"{PLUGIN}/install/pkg", json={"plugin_unique_identifiers": [uid]})
    if task.get("all_installed"):
        return
    for _ in range(300):
        status = w.seed("GET", f"{PLUGIN}/tasks/{task['task_id']}")["task"]["status"]
        if status == "success":
            return
        if status == "failed":
            raise FlowError("the agent strategy plugin did not install")
        page.wait_for_timeout(1000)
    raise FlowError("the agent strategy plugin did not install within 300 s")


def _nav(page, w, link: str, path: str):
    page.get_by_role("navigation", name="Integrations").get_by_role("link", name=link).click()
    w.wait_path(path)


def _row(page, name: str, button: str):
    """The Edit and Delete buttons of a row show while the pointer is on it."""
    page.get_by_text(name, exact=True).hover()
    page.get_by_role("button", name=f"{button} {name}").click()


def run(w, ctx):
    page = w.page
    w.login()
    _install_agent(w, page)
    debugplugin.attach(w, PROBE, ROOT / "probe-endpoint-plugin", PROBE_ID)
    try:
        _agent_strategy(page, w)
        _extension(page, w)
        _custom_endpoint(page, w)
    finally:
        debugplugin.stop(PROBE)


def _agent_strategy(page, w):
    main = page.get_by_role("main")
    card = page.get_by_role("region", name="Agent Strategy").get_by_role("button", name="Dify Agent Strategies")
    with w.step("strategy:open"):
        w.goto("/integrations/agent-strategy")
        card.wait_for()
    w.shot("agent-strategy")
    search = main.get_by_role("searchbox", name="Search")
    with w.step("strategy:search"):
        search.fill("react")
        main.get_by_role("status").filter(has_text="0 results").wait_for()
        search.fill("")
        card.wait_for()
    drawer = page.get_by_role("dialog").filter(has_text="Dify official Agent strategies collection")
    with w.step("strategy:detail"):
        card.click()
        drawer.get_by_role("button", name="FunctionCalling").wait_for()
    with w.step("strategy:parameters"):
        drawer.get_by_role("button", name="FunctionCalling").click()
        strategy = page.get_by_role("dialog", name="FunctionCalling")
        strategy.get_by_text("Maximum Iterations").wait_for()
        w.shot("strategy")
        strategy.get_by_role("button", name="Back").click()
        drawer.get_by_role("button", name="ReAct").wait_for()
        page.keyboard.press("Escape")


def _extension(page, w):
    card = page.get_by_role("region", name="Extension").get_by_role("button", name="Parity endpoint probe")
    with w.step("extension:open"):
        _nav(page, w, "Extension", "/integrations/extension")
        card.wait_for()
    drawer = page.get_by_role("dialog").filter(has_text="An endpoint that answers a fixed greeting")
    with w.step("extension:detail"):
        card.click()
        drawer.get_by_role("button", name="Setup endpoint").wait_for()
    setup = page.get_by_role("dialog", name="Setup endpoint")
    switch = drawer.get_by_role("switch", name=ENDPOINT_NAME)
    with w.step("endpoint:add"):
        drawer.get_by_role("button", name="Setup endpoint").click()
        setup.get_by_role("textbox", name="Endpoint Name").fill(ENDPOINT_NAME)
        setup.get_by_role("textbox", name="Greeting").fill("Xin chào HCC")
        setup.get_by_role("textbox", name="Token").fill("ma-thu")
        w.shot("endpoint-setup")
        setup.get_by_role("button", name="Save").click()
        setup.wait_for(state="hidden")
        switch.wait_for()
    w.shot("endpoint")
    copy = drawer.get_by_role("button", name="Copy http")
    with w.step("endpoint:call"):
        url = (copy.get_attribute("aria-label") or copy.get_attribute("title") or "").removeprefix("Copy ")
        answer = httpx.get(url, timeout=30).json()
        if answer != {"greeting": "Xin chào HCC", "token": "ma-thu"}:
            raise FlowError(f"the endpoint answered {answer}")
    with w.step("endpoint:disable"):
        switch.click()
        page.get_by_role("alertdialog", name="Disable Endpoint").get_by_role("button", name="Confirm").click()
        drawer.get_by_role("switch", name=ENDPOINT_NAME, checked=False).wait_for()
    with w.step("endpoint:enable"):
        switch.click()
        drawer.get_by_role("switch", name=ENDPOINT_NAME, checked=True).wait_for()
    with w.step("endpoint:edit"):
        _row(page, ENDPOINT_NAME, "Edit")
        setup.get_by_role("textbox", name="Greeting").fill("Chào bạn")  # the token stays masked: sent back as it is
        setup.get_by_role("button", name="Save").click()
        setup.wait_for(state="hidden")
    with w.step("endpoint:call-again"):
        answer = httpx.get(url, timeout=30).json()
        if answer != {"greeting": "Chào bạn", "token": "ma-thu"}:
            raise FlowError(f"the edited endpoint answered {answer}")
    with w.step("endpoint:delete"):
        _row(page, ENDPOINT_NAME, "Delete")
        page.get_by_role("alertdialog", name="Remove Endpoint").get_by_role("button", name="Confirm").click()
        switch.wait_for(state="detached")
        page.keyboard.press("Escape")


def _custom_endpoint(page, w):
    main = page.get_by_role("main")
    rows = page.get_by_role("region", name="Custom Endpoint")
    with w.step("custom:open"):
        _nav(page, w, "Custom Endpoint", "/integrations/custom-endpoint")
        main.get_by_role("button", name="Add Custom Endpoint").wait_for()
    add = page.get_by_role("dialog", name="Add Custom Endpoint")
    with w.step("custom:ping-fails"):
        main.get_by_role("button", name="Add Custom Endpoint").click()
        add.get_by_role("textbox", name="Name").fill(API_NAME)
        add.get_by_role("textbox", name="API Endpoint").fill(EXTENSION + "-bad")
        add.get_by_role("textbox", name="API-key").fill("parity-ext-key")
        add.get_by_role("button", name="Save").click()
        page.get_by_role("region", name="Notifications").get_by_role("dialog").filter(has_text="not pong").wait_for()
        w.shot("custom-ping-fails")
    with w.step("custom:add"):
        add.get_by_role("textbox", name="API Endpoint").fill(EXTENSION)
        add.get_by_role("button", name="Save").click()
        add.wait_for(state="hidden")
        rows.get_by_text(API_NAME, exact=True).wait_for()
    w.shot("custom-endpoints")
    search = main.get_by_role("searchbox", name="Search")
    with w.step("custom:search"):
        search.fill("khong-co")
        rows.get_by_role("status").filter(has_text="No search results").wait_for()
        search.fill("")
        rows.get_by_text(API_NAME, exact=True).wait_for()
    edit = page.get_by_role("dialog", name="Edit Custom Endpoint")
    with w.step("custom:edit"):
        _row(page, API_NAME, "Edit")
        edit.get_by_role("textbox", name="Name").fill(f"{API_NAME} (sửa)")  # the API key stays masked: kept as it is
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        rows.get_by_text(f"{API_NAME} (sửa)", exact=True).wait_for()
    with w.step("custom:delete"):
        _row(page, f"{API_NAME} (sửa)", "Delete")
        page.get_by_role("alertdialog").get_by_role("button", name="Delete").click()
        rows.get_by_text(f"{API_NAME} (sửa)", exact=True).wait_for(state="detached")
