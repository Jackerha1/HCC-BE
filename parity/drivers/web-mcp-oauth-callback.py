"""web-mcp-oauth-callback: the OAuth callback page of an MCP server's authorization (spec-05g §11).

An MCP server behind OAuth (fake-mcp): Add & Authorize opens the consent in a popup; the authorization server approves
at once and sends the popup to the console API's callback, which saves the tokens and redirects to the web page
/oauth-callback; that page tells the console and closes the popup, and the console loads the server's tools. Then the
server's "Authorized" button: with valid tokens the authorization succeeds at once, without a popup. Last,
/oauth-callback opened in a tab of its own (no window waiting for it).

Prepared (not recorded): fake-mcp reset (the same OAuth client ids every run); the browser reaches fake-mcp's consent
pages through the driver (paritylib/webconsent.py).
"""

from paritylib import webconsent
from paritylib.toolsteps import FAKE_MCP

NAME, IDENT = "MCP OAuth", "mcp-oauth"


def run(w, ctx):
    page = w.page
    w.login()
    for left in [x for x in w.seed("GET", "/console/api/workspaces/current/tools/mcp") if x.get("name") == NAME]:
        # a trial run without a baseline restore: the server of the previous run is in the way
        w.seed("DELETE", "/console/api/workspaces/current/tool-provider/mcp", json={"provider_id": left["id"]})
    webconsent.forward(w.context)
    add = page.get_by_role("dialog", name="Add MCP Server (HTTP)")
    server = page.get_by_role("dialog").filter(has_text=IDENT)

    with w.step("mcp:open"):
        w.goto("/integrations/tools/mcp")
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.wait_for()
    with w.step("mcp:form"):
        page.get_by_role("button", name="Add MCP Server (HTTP)").first.click()
        add.get_by_role("textbox", name="Server URL").fill(f"{FAKE_MCP}/oauth/mcp")
        add.get_by_role("textbox", name="Name & Icon").fill(NAME)
        add.get_by_role("textbox", name="Server Identifier").fill(IDENT)
    w.shot("add", locator=add)
    with w.step("mcp:authorize", timeout=90):
        webconsent.consent(page, add.get_by_role("button", name="Add & Authorize"))  # the popup closes itself
        server.get_by_text("4 tools included").wait_for()
    w.shot("authorized")
    with w.step("mcp:reauthorize", timeout=90):
        # the tokens are still valid: the server answers the authorization at once, no popup
        server.get_by_role("button", name="Authorized").click()
        w.wait_request("GET", "/console/api/workspaces/current/tool-provider/mcp/tools/*")
        server.get_by_text("4 tools included").wait_for()
    with w.step("mcp:close"):
        server.get_by_role("button", name="Close").click()
        server.wait_for(state="hidden")

    tab = w.context.new_page()
    with w.step("callback:direct"):
        tab.goto(f"{page.url.split('/integrations')[0]}/oauth-callback")
        tab.get_by_role("heading", name="Authorization complete").wait_for()
    w.shot("callback", page=tab)
    tab.close()
