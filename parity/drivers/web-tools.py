"""web-tools: the tool pages of the integrations (spec-05d §3): tool plugins, Swagger API as Tool, Workflow as
Tool and MCP.

Nothing leaves the machine. The browser resolves only localhost, so the consent pages on the fake MCP
server's address (`FAKE_MCP`, as Dify's containers reach it) are fetched from the fake server directly
(paritylib.webconsent) and its redirect back to the console goes through the recorder. Started by the flow:
- the auth probe (probe-auth-plugin/, harness code): a tool plugin attached through the daemon's remote
  debugging port whose provider takes an API key or OAuth, since none of the built-in tools has
  credentials and there is no marketplace; stopped at the end;
- seeded after signing in (not recorded): a workflow app "Tra cứu thử" (Start -> End) and its published
  version, which the flow turns into a tool from the canvas's publish menu.

Tool plugins: filter by tag and search; a built-in tool's actions; the probe's credentials: a wrong API key,
an API key visible only to me, an OAuth client and an OAuth credential (consent in a popup), make it the
default, rename it, edit the API key, delete the OAuth credential, remove the OAuth client. Swagger API: the
examples menu, import a schema from the fake HTTP server, test an action, Bearer auth, a tag, save; its
actions; edit; delete. Workflow as Tool: create from the canvas, its detail, edit its tags, delete. MCP: a
server without authentication, one with a header key (its tools, update, edit, delete) and one with OAuth.
"""

import re

from paritylib import debugplugin, webconsent
from paritylib.config import ROOT
from paritylib.toolsteps import FAKE_HTTP, FAKE_MCP

PROBE, PROBE_ID = "probe_auth", "parity/probe_auth"
SCHEMA_URL = f"{FAKE_HTTP}/openapi/parity.json"
API_TOOL, WF_TOOL = "Thời tiết thử", "Tra cứu thử"
START_END = {
    "nodes": [
        {
            "id": "start",
            "type": "custom",
            "position": {"x": 0, "y": 0},
            "data": {
                "type": "start",
                "title": "Start",
                "desc": "",
                "variables": [
                    {"variable": "cau_hoi", "label": "cau_hoi", "type": "text-input", "required": True, "options": [], "max_length": 256}
                ],
            },
        },
        {
            "id": "end",
            "type": "custom",
            "position": {"x": 320, "y": 0},
            "data": {
                "type": "end",
                "title": "End",
                "desc": "",
                "outputs": [{"variable": "tra_loi", "value_selector": ["start", "cau_hoi"]}],
            },
        },
    ],
    "edges": [
        {
            "id": "start-source-end-target",
            "source": "start",
            "sourceHandle": "source",
            "target": "end",
            "targetHandle": "target",
            "type": "custom",
            "data": {"sourceType": "start", "targetType": "end"},
        }
    ],
    "viewport": {"x": 0, "y": 0, "zoom": 1},
}


def _seed_workflow(w) -> str:
    app = w.seed(
        "POST",
        "/console/api/apps",
        json={"name": WF_TOOL, "mode": "workflow", "icon_type": "emoji", "icon": "🧪", "icon_background": "#E0F2FE", "description": ""},
    )["id"]
    w.seed(
        "POST",
        f"/console/api/apps/{app}/workflows/draft",  # a new app has no draft yet
        json={"graph": START_END, "features": {}, "hash": None, "conversation_variables": []},
    )
    w.seed("POST", f"/console/api/apps/{app}/workflows/publish", json={"marked_name": "", "marked_comment": ""})
    return app


def _nav(page, w, link: str, path: str):
    page.get_by_role("navigation", name="Integrations").get_by_role("link", name=link).click()
    w.wait_path(path)


def _results(page, count: int):
    page.get_by_role("status").filter(has_text=re.compile(rf"^{count} results?$")).wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    webconsent.forward(page.context)
    app = _seed_workflow(w)
    debugplugin.attach(w, PROBE, ROOT / "probe-auth-plugin", PROBE_ID)
    try:
        _tool_plugins(page, w)
        _probe_credentials(page, w)
        _api_tool(page, w)
        _workflow_tool(page, w, app)
        _mcp(page, w)
    finally:
        debugplugin.stop(PROBE)


def _tool_plugins(page, w):
    with w.step("open"):
        w.goto("/integrations/tools/built-in")
        _results(page, 5)  # the four built-in tools and the auth probe
    w.shot("tool-plugins", full_page=True)
    search = page.get_by_role("main").get_by_role("searchbox", name="Search")
    with w.step("tags"):
        page.get_by_role("button", name="Tags").click()
        page.get_by_role("group", name="All Tags").get_by_role("checkbox", name="Utilities").click()
        _results(page, 2)  # Audio and CurrentTime (the probe's tag is not used by the filter)
        w.shot("tags")
        page.keyboard.press("Escape")
    with w.step("search"):
        search.fill("time")
        _results(page, 1)
    with w.step("filters:clear"):
        search.fill("")
        page.get_by_role("button", name="Clear selected tags: Utilities").click()
        _results(page, 5)
    drawer = page.get_by_role("dialog").filter(has_text="A tool for getting the current time.")
    with w.step("builtin:detail"):
        page.get_by_role("region", name="Tool").get_by_role("button", name=re.compile(r"^CurrentTime ")).click()
        drawer.get_by_role("button", name="Weekday Calculator").wait_for()
    w.shot("builtin-detail")
    action = page.get_by_role("dialog", name="Weekday Calculator")
    with w.step("builtin:action"):
        drawer.get_by_role("button", name="Weekday Calculator").click()
        action.get_by_role("button", name="Back").wait_for()
        w.shot("builtin-action")
        action.get_by_role("button", name="Back").click()
        drawer.get_by_role("button", name="Close").click()
        drawer.wait_for(state="hidden")


def _authorizations(page, drawer, count: str):
    """The credential list of the probe, opened if it is not (it can stay open across a dialog)."""
    listing = page.get_by_role("dialog", name="Authorizations")
    if not listing.is_visible():
        drawer.get_by_role("button", name=count).click()
    listing.get_by_role("button", name="Add API Key").wait_for()
    return listing


def _probe_credentials(page, w):
    drawer = page.get_by_role("dialog").filter(has_text="A tool provider with API key and OAuth credentials")
    key_form = page.get_by_role("dialog", name="API Key Authorization Configuration")
    with w.step("probe:open"):
        page.get_by_role("region", name="Tool").get_by_role("button", name="Parity auth probe", exact=True).click()
        drawer.get_by_role("button", name="Add API Key").wait_for()
    w.shot("probe-detail")
    with w.step("probe:key-wrong"):
        drawer.get_by_role("button", name="Add API Key").click()
        key_form.get_by_role("textbox", name="Authorization Name").fill("Khóa sai")
        key_form.get_by_role("textbox", name="API Key").fill("sai-khoa")
        key_form.get_by_role("button", name="Save").click()
        error = page.get_by_role("region", name="Notifications").get_by_role("dialog").filter(has_text="API key is not valid")
        error.wait_for()
        # the message carries the plugin's whole traceback (paths of this machine): let it go before any screenshot
        error.wait_for(state="detached")
    with w.step("probe:key"):
        key_form.get_by_role("textbox", name="Authorization Name").fill("Khóa thử")
        key_form.get_by_role("textbox", name="API Key").fill("parity-tool-key")
        key_form.get_by_role("button", name=re.compile("^Who can use")).click()
        page.get_by_role("menuitemradio", name="Only me").click()
        key_form.get_by_role("button", name="Who can use: Only me").wait_for()
        w.shot("probe-key")
        key_form.get_by_role("button", name="Save").click()
        key_form.wait_for(state="hidden")
        drawer.get_by_role("button", name="1 Authorization").wait_for()

    authorizations = page.get_by_role("dialog", name="Authorizations")
    client = page.get_by_role("dialog", name="OAuth Client Settings")
    visibility = page.get_by_role("dialog", name="Who can use")
    with w.step("probe:oauth-client"):
        _authorizations(page, drawer, "1 Authorization").get_by_role("button", name="Setup OAuth Client").click()
        client.get_by_role("textbox").first.fill("parity-app")
        client.get_by_role("textbox", name="Client Secret", exact=True).fill("parity-app-secret")
        w.shot("probe-oauth-client")
        client.get_by_role("button", name="Save and Authorize").click()
        visibility.get_by_role("button", name="Authorize").wait_for()
    w.shot("probe-visibility")
    with w.step("probe:oauth", timeout=90):
        webconsent.consent(page, visibility.get_by_role("button", name="Authorize"))
        drawer.get_by_role("button", name="2 Authorizations").wait_for()
    with w.step("probe:default"):
        _authorizations(page, drawer, "2 Authorizations")
        with page.expect_response(lambda r: r.url.endswith("/credential/info")):
            authorizations.get_by_role("button", name="Set as default").click()
        w.shot("probe-authorizations")
    with w.step("probe:rename"):
        authorizations.get_by_role("button", name="Rename").click()
        authorizations.get_by_role("textbox", name="Rename").fill("OAuth thử")
        with page.expect_response(lambda r: r.url.endswith("/credential/info")):
            authorizations.get_by_role("button", name="Save").click()
        authorizations.get_by_text("OAuth thử").wait_for()
    with w.step("probe:key-edit"):
        authorizations.get_by_role("button", name="Edit").click()
        key_form.get_by_role("textbox", name="Authorization Name").fill("Khóa thử (sửa)")
        key_form.get_by_role("button", name="Save").click()
        key_form.wait_for(state="hidden")
        authorizations.wait_for(state="hidden")  # saving closes the list too, so the next step opens it again
    with w.step("probe:oauth-delete"):
        # the OAuth credential comes first
        _authorizations(page, drawer, "2 Authorizations").get_by_role("button", name="Delete").first.click()
        page.get_by_role("alertdialog", name="Are you sure Delete?").get_by_role("button", name="Confirm").click()
        drawer.get_by_role("button", name="1 Authorization").wait_for()
    with w.step("probe:client-remove"):
        _authorizations(page, drawer, "1 Authorization").get_by_role("button", name="OAuth Client Settings").click()
        client.get_by_role("button", name="Remove").click()
        client.wait_for(state="hidden")
        page.keyboard.press("Escape")
        drawer.get_by_role("button", name="Close").click()
        drawer.wait_for(state="hidden")


def _api_tool(page, w):
    create = page.get_by_role("dialog", name="Create Custom Tool")
    with w.step("api:open"):
        _nav(page, w, "Swagger API as Tool", "/integrations/tools/api")
        page.get_by_role("button", name="Create a Swagger API as Tool").wait_for()
    with w.step("api:create-open"):
        page.get_by_role("button", name="Create a Swagger API as Tool").click()
        create.get_by_role("button", name="Import from URL").wait_for()
    with w.step("api:examples"):
        create.get_by_role("button", name="Examples").click()
        page.get_by_role("menu", name="Examples").get_by_role("menuitem", name="Weather(JSON)").wait_for()
        page.keyboard.press("Escape")
        page.get_by_role("menu", name="Examples").wait_for(state="hidden")
    with w.step("api:import"):
        create.get_by_role("button", name="Import from URL").click()
        importer = page.get_by_role("dialog", name="Import from URL")
        importer.get_by_role("textbox").fill(SCHEMA_URL)
        importer.get_by_role("button", name="OK").click()
        create.get_by_role("row", name=re.compile("^getWeather ")).wait_for()
    test = page.get_by_role("dialog", name="Test getWeather")
    with w.step("api:test"):
        create.get_by_role("row", name=re.compile("^getWeather ")).get_by_role("button", name="Test").click()
        test.get_by_role("textbox", name="city").fill("Huế")
        test.get_by_role("button", name="Test").click()
        test.get_by_role("status").filter(has_text="temperature").wait_for()
        w.shot("api-test")
        test.get_by_role("button", name="Close").click()
        test.wait_for(state="hidden")
    auth = page.get_by_role("dialog", name="Authorization method")
    with w.step("api:auth"):
        create.get_by_role("button", name="None").click()
        auth.get_by_role("radio", name="Header").click()
        auth.get_by_role("radio", name="Bearer").click()
        auth.get_by_role("textbox", name="Value").fill("parity-api-key")
        w.shot("api-auth")
        auth.get_by_role("button", name="Save").click()
        auth.wait_for(state="hidden")
    with w.step("api:tags"):
        create.get_by_role("button", name="Choose tags(optional)").click()
        page.get_by_role("checkbox", name="Weather").click()
        page.keyboard.press("Escape")
        create.get_by_role("button", name="Weather").wait_for()
    tools = page.get_by_role("region", name="Tools")
    with w.step("api:create"):
        create.get_by_role("textbox", name="Name *").fill(API_TOOL)
        create.get_by_role("textbox", name="Privacy policy").fill("https://example.test/privacy")
        w.shot("api-create", full_page=True)
        create.get_by_role("button", name="Save").click()
        create.wait_for(state="hidden")
        tools.get_by_role("button", name=re.compile(f"^{API_TOOL} ")).wait_for()
    drawer = page.get_by_role("dialog").filter(has_text="API mẫu cho tool loại api.")  # the schema description
    action = page.get_by_role("dialog", name="getWeather")
    with w.step("api:detail"):
        tools.get_by_role("button", name=re.compile(f"^{API_TOOL} ")).click()
        drawer.get_by_role("button", name="Configure").wait_for()
    w.shot("api-detail")
    with w.step("api:action"):
        drawer.get_by_role("button", name="getWeather").click()
        action.get_by_role("button", name="Back").click()
        drawer.get_by_role("button", name="Configure").wait_for()
    edit = page.get_by_role("dialog", name="Edit Custom Tool")
    with w.step("api:edit"):
        drawer.get_by_role("button", name="Configure").click()
        edit.get_by_role("textbox", name="Custom disclaimer").fill("Chỉ dùng thử.")
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
    with w.step("api:delete"):
        drawer.get_by_role("button", name="Configure").click()
        edit.get_by_role("button", name="Delete").click()
        page.get_by_role("alertdialog", name="Delete this Tool?").get_by_role("button", name="Confirm").click()
        tools.get_by_role("button", name=re.compile(f"^{API_TOOL} ")).wait_for(state="detached")


def _workflow_tool(page, w, app: str):
    form = page.get_by_role("dialog", name="Workflow as Tool")
    with w.step("wf:canvas"):
        w.goto(f"/app/{app}/workflow")
        page.get_by_role("button", name="Publish", exact=True).wait_for()
    with w.step("wf:publish-menu"):
        page.get_by_role("button", name="Publish", exact=True).click()
        page.get_by_role("button", name=re.compile("^Workflow as Tool")).wait_for()
    with w.step("wf:tool-open"):
        page.get_by_role("button", name=re.compile("^Workflow as Tool")).click()
        form.get_by_role("textbox", name="Tool call name").wait_for()
    with w.step("wf:tool-create"):
        form.get_by_role("button", name="Parameter").click()
        page.get_by_role("button", name="Parameter LLM fills during inference").click()
        form.get_by_role("textbox", name="Tool call name").fill("tra_cuu_thu")
        form.get_by_role("textbox", name="Description", exact=True).fill("Trả lại câu hỏi đã nhận.")
        form.get_by_role("textbox", name="cau_hoi Description").fill("Câu hỏi cần tra cứu")
        w.shot("wf-tool", full_page=True)
        form.get_by_role("button", name="Save").click()
        form.wait_for(state="hidden")
    tools = page.get_by_role("region", name="Tools")
    drawer = page.get_by_role("dialog").filter(has_text="TOOL INPUT")
    with w.step("wf:list"):
        w.goto("/integrations/tools/workflow")
        tools.get_by_role("button", name=re.compile(f"^{WF_TOOL} ")).wait_for()
    with w.step("wf:detail"):
        tools.get_by_role("button", name=re.compile(f"^{WF_TOOL} ")).click()
        drawer.get_by_role("button", name="Configure").wait_for()
    w.shot("wf-detail")
    confirm = page.get_by_role("dialog", name="Confirm to save ?")
    with w.step("wf:edit"):
        drawer.get_by_role("button", name="Configure").click()
        form.get_by_role("button", name="Choose tags(optional)").click()
        page.get_by_role("checkbox", name="Search").click()
        page.keyboard.press("Escape")
        form.get_by_role("button", name="Save").click()
        confirm.get_by_role("button", name="Confirm").click()
        form.wait_for(state="hidden")
    with w.step("wf:delete"):
        drawer.get_by_role("button", name="Configure").click()
        form.get_by_role("button", name="Delete").click()
        page.get_by_role("alertdialog", name="Delete this Tool?").get_by_role("button", name="Confirm").click()
        tools.get_by_role("button", name=re.compile(f"^{WF_TOOL} ")).wait_for(state="detached")


def _mcp_form(form, url: str, name: str, ident: str):
    form.get_by_role("textbox", name="Server URL").fill(url)
    form.get_by_role("textbox", name="Name & Icon").fill(name)
    form.get_by_role("textbox", name="Server Identifier").fill(ident)


def _mcp(page, w):
    add = page.get_by_role("dialog", name="Add MCP Server (HTTP)")
    tools = page.get_by_role("region", name="Tools")
    with w.step("mcp:open"):
        _nav(page, w, "MCP", "/integrations/tools/mcp")
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.wait_for()
    w.shot("mcp")
    opened = page.get_by_role("dialog").filter(has_text="mcp-thu")
    with w.step("mcp:add", timeout=60):
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.click()
        _mcp_form(add, f"{FAKE_MCP}/mcp", "MCP thử", "mcp-thu")
        w.shot("mcp-add")
        add.get_by_role("button", name="Add & Authorize").click()
        opened.get_by_text("4 tools included").wait_for()
        opened.get_by_role("button", name="Close").click()
        opened.wait_for(state="hidden")

    keyed = page.get_by_role("dialog").filter(has_text="mcp-khoa")
    with w.step("mcp:add-header", timeout=60):
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.click()
        _mcp_form(add, f"{FAKE_MCP}/key/mcp", "MCP khóa", "mcp-khoa")
        add.get_by_role("radio", name="Headers").click()
        add.get_by_role("button", name="Add Header").click()
        add.get_by_role("textbox", name="Header Name").fill("X-Parity-Key")
        add.get_by_role("textbox", name="Header Value").fill("parity-mcp-key")
        w.shot("mcp-headers")
        add.get_by_role("button", name="Add & Authorize").click()
        keyed.get_by_text("4 tools included").wait_for()
    w.shot("mcp-detail")
    with w.step("mcp:tool"):
        keyed.get_by_role("button", name="echo").click()
        page.get_by_role("listitem").filter(has_text="text(string)").wait_for()
        page.keyboard.press("Escape")
    update = page.get_by_role("alertdialog", name="Update Tool List")
    with w.step("mcp:update"):
        keyed.get_by_role("button", name="Update").click()
        update.get_by_role("button", name="Confirm").click()
        update.wait_for(state="hidden")
        keyed.get_by_text("4 tools included").wait_for()
    edit = page.get_by_role("dialog", name="Edit MCP Server (HTTP)")
    with w.step("mcp:edit", timeout=60):
        keyed.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name="Edit").click()
        edit.get_by_role("radio", name="Configurations").click()
        edit.get_by_role("textbox", name="Timeout", exact=True).fill("60")
        edit.get_by_role("textbox", name="Name & Icon").fill("MCP khóa (sửa)")
        w.shot("mcp-edit")
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        keyed.get_by_text("MCP khóa (sửa)").wait_for()
    with w.step("mcp:delete"):
        keyed.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name="Delete").click()
        page.get_by_role("alertdialog", name="Delete MCP Server").get_by_role("button", name="Confirm").click()
        tools.get_by_text("mcp-khoa", exact=True).wait_for(state="detached")

    oauth = page.get_by_role("dialog").filter(has_text="mcp-oauth")
    with w.step("mcp:add-oauth", timeout=90):
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.click()
        _mcp_form(add, f"{FAKE_MCP}/oauth/mcp", "MCP OAuth", "mcp-oauth")
        webconsent.consent(page, add.get_by_role("button", name="Add & Authorize"))
        oauth.get_by_text("4 tools included").wait_for()
    w.shot("mcp-oauth")
