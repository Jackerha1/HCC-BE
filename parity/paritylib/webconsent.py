"""OAuth consent pages for the web flows. The browser resolves only localhost, while the consent pages of the
fake MCP server (MCP OAuth and the OAuth app of the harness's probe plugins) sit at the address Dify's
containers use (`FAKE_MCP`). `forward` serves them from the fake server directly (not recorded) and sends
its redirect back to the console through the recorder; `consent` clicks a button that opens one in a popup
and waits until the console's callback page has closed it."""

from urllib.parse import urlsplit

import httpx

from paritylib.toolsteps import FAKE_MCP, FAKE_MCP_DIRECT
from paritylib.webdriver import RECORDER


def _serve(route):
    resp = httpx.get(route.request.url.replace(FAKE_MCP, FAKE_MCP_DIRECT), follow_redirects=False, timeout=30)
    location = resp.headers.get("location", "")
    if location:
        parts = urlsplit(location)
        if parts.path.startswith("/console/"):
            location = RECORDER + parts.path + (f"?{parts.query}" if parts.query else "")
    route.fulfill(status=resp.status_code, headers={"location": location} if location else {}, body=resp.content)


def forward(context):
    """Reset the fake server (the same OAuth client ids every run) and route its address to it."""
    httpx.post(f"{FAKE_MCP_DIRECT}/__fake__/reset", timeout=10)
    context.route(f"{FAKE_MCP}/**", _serve)


def consent(page, button):
    with page.expect_popup() as popup:
        button.click()
    popup.value.wait_for_event("close", timeout=60_000)
