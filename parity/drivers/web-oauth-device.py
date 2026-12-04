"""web-oauth-device: the console pages that let another program sign in with a Dify account (spec-05e §7).

Two pages, both outside the console's sidebar layout:
  - `/device`: a command-line client (`difyctl`) shows a one-time code in the terminal; the user types it on this page
    and authorizes or cancels (RFC 8628 device flow). The flow enters an unknown code, approves one code, cancels
    another, opens the page from a link that carries the code (`?user_code=`, the lookup is skipped), and comes to the
    page signed out (sign in first, then open the link again).
  - `/account/oauth/authorize`: "Connect to <app>", the consent page of Dify as an OAuth provider. The flow continues
    to the app's callback, cancels, switches account, opens the page signed out, opens it for an unknown client and
    for a callback the app does not list, and opens it for an app that authorizes without asking.

The command-line side (asking for a code, polling for the token) is not part of the UI: the driver calls Dify directly,
like the CLI would, and checks the outcome. Community has no page to register an OAuth app, so the driver inserts the
`oauth_provider_apps` row itself (as HTTP flow zy does) and deletes it at the end. The approve limit (10 an hour) is
keyed on the Flask session, which the console never has: every approval shares the bucket `session:anon`, so the driver
clears the rate-limit windows before it starts.
"""

import json

import httpx
from paritylib import state
from paritylib.webdriver import DIFY

CLI = "difyctl"
UNKNOWN_CODE = "ABCD-3456"  # well-formed (the code alphabet has no 0, 1, 2, I, O, Z) and never issued
TYPED, TYPED_SHOWN = "abcd1234", "ABCD-34"  # characters outside the alphabet are dropped as they are typed

CLIENT, SECRET = "parity-web-client", "parity-web-secret"
CALLBACK = "http://localhost:8093/echo/oauth-callback"  # fake-http: answers any path with 200
LABEL = "Cổng dịch vụ công"
ICON = ("data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 8 8%22%3E"
        "%3Crect width=%228%22 height=%228%22 rx=%222%22 fill=%22%23DC2626%22/%3E"
        "%3Ccircle cx=%224%22 cy=%224%22 r=%222%22 fill=%22%23FACC15%22/%3E%3C/svg%3E")


def run(w, ctx):
    page = w.page
    state.clear_keys("dify", ["rl:session:*", "rl:ip:*"])
    _oauth_app()
    try:
        w.login()
        _device_form(w, page)
        _device_link(w, page)
        _device_signed_out(w, page)
        _oauth(w, page)
    finally:
        state.execute("dify", f"delete from oauth_provider_apps where client_id = '{CLIENT}'")


# ------------------------------------------------------------------ device flow
def _device_form(w, page):
    code = _issue_code("difyctl trên máy thử")
    box = page.get_by_role("textbox", name="one-time code")
    with w.step("device:open"):
        w.goto("/device")
        box.wait_for()
    w.shot("device-code")
    with w.step("device:type"):
        box.press_sequentially(TYPED)
        _until(page, lambda: box.input_value() == TYPED_SHOWN)
        assert page.get_by_role("button", name="Continue").is_disabled()
    with w.step("device:unknown"):
        box.fill(UNKNOWN_CODE)
        page.get_by_role("button", name="Continue").click()
        page.get_by_role("heading", name="Code no longer valid").wait_for()
    w.shot("device-invalid")
    with w.step("device:retry"):
        page.get_by_role("button", name="Try a different code").click()
        box.wait_for()
    with w.step("device:lookup"):
        box.fill(code["user_code"])
        page.get_by_role("button", name="Continue").click()
        page.get_by_role("button", name="Authorize").wait_for()
    w.shot("device-authorize")
    with w.step("device:approve"):
        page.get_by_role("button", name="Authorize").click()
        page.get_by_role("heading", name="You're signed in").wait_for()
    w.shot("device-done")
    token = _poll(code)
    assert "token" in token and token.get("account"), sorted(token)
    with w.step("device:console"):
        page.get_by_role("link", name="Go to Dify console").click()
        w.wait_path("/")
        page.get_by_role("heading", name="Recents").wait_for()


def _device_link(w, page):
    code = _issue_code("difyctl bị hủy")
    with w.step("device:link-open"):
        w.goto(f"/device?user_code={code['user_code']}")
        page.get_by_role("button", name="Cancel").wait_for()
    with w.step("device:deny"):
        page.get_by_role("button", name="Cancel").click()
        page.get_by_role("heading", name="Code no longer valid").wait_for()
    assert _poll(code) == {"error": "access_denied"}
    with w.step("device:link-unknown"):
        w.goto(f"/device?user_code={UNKNOWN_CODE}")
        page.get_by_role("button", name="Authorize").wait_for()
    with w.step("device:link-approve"):
        page.get_by_role("button", name="Authorize").click()
        page.get_by_text("This code is no longer valid.").wait_for()
    w.shot("device-link-invalid")


def _device_signed_out(w, page):
    code = _issue_code("difyctl khi chưa đăng nhập")
    w.context.clear_cookies()
    box = page.get_by_role("textbox", name="one-time code")
    with w.step("signed-out:open"):
        w.goto("/device")
        box.wait_for()
    with w.step("signed-out:lookup"):
        box.fill(code["user_code"])
        page.get_by_role("button", name="Continue").click()
        page.get_by_role("heading", name="Sign in to authorize").wait_for()
    w.shot("device-signin")
    with w.step("signed-out:signin-open"):
        page.get_by_role("link", name="Sign in with Dify account").click()
        w.wait_path("/signin")
        page.get_by_role("textbox", name="Email address").wait_for()
    with w.step("signed-out:signin"):
        _sign_in(w, page)
        w.wait_path("/")  # the console opens home, not the device page
        page.get_by_role("heading", name="Recents").wait_for()
    with w.step("signed-out:reopen"):
        w.goto(f"/device?user_code={code['user_code']}")
        page.get_by_role("button", name="Authorize").wait_for()
    with w.step("signed-out:approve"):
        page.get_by_role("button", name="Authorize").click()
        page.get_by_role("heading", name="You're signed in").wait_for()
    assert "token" in _poll(code)


def _issue_code(label: str) -> dict:
    """What `difyctl auth login` does first: ask Dify for a device code and a user code."""
    answer = httpx.post(DIFY + "/openapi/v1/oauth/device/code", json={"client_id": CLI, "device_label": label})
    answer.raise_for_status()
    return answer.json()


def _poll(code: dict) -> dict:
    """The CLI's poll for the token, once (the code's own interval is 5 s and the flow polls each code once)."""
    answer = httpx.post(DIFY + "/openapi/v1/oauth/device/token",
                        json={"client_id": CLI, "device_code": code["device_code"]})
    return answer.json()


# ------------------------------------------------------------------ OAuth provider
def _oauth_app():
    state.execute("dify", f"delete from oauth_provider_apps where client_id = '{CLIENT}'")
    label = json.dumps({"en-US": LABEL, "vi-VN": LABEL}, ensure_ascii=False)
    state.execute("dify", "insert into oauth_provider_apps (app_icon, app_label, client_id, client_secret, redirect_uris) "
                          f"values ('{ICON}', '{label}', '{CLIENT}', '{SECRET}', '[\"{CALLBACK}\"]')")


def _authorize_path(client: str = CLIENT, callback: str = CALLBACK) -> str:
    query = httpx.QueryParams({"client_id": client, "redirect_uri": callback, "response_type": "code"})
    return f"/account/oauth/authorize?{query}"


def _oauth(w, page):
    consent = page.get_by_role("button", name="Continue")
    with w.step("oauth:open"):
        w.goto(_authorize_path())
        consent.wait_for()
    w.shot("oauth-authorize")
    with w.step("oauth:continue"):
        consent.click()
        w.wait_path("/echo/oauth-callback")
    with w.step("oauth:cancel-open"):
        w.goto(_authorize_path())
        consent.wait_for()
    with w.step("oauth:cancel"):
        page.get_by_role("link", name="Cancel").click()
        w.wait_path("/apps")
    with w.step("oauth:switch-open"):
        w.goto(_authorize_path())
        consent.wait_for()
    with w.step("oauth:switch"):
        page.get_by_role("button", name="Switch Account").click()
        w.wait_path("/signin")
        page.get_by_role("textbox", name="Email address").wait_for()
    with w.step("oauth:signed-out"):
        w.goto(_authorize_path())
        w.wait_path("/signin")
        page.get_by_role("textbox", name="Email address").wait_for()
    with w.step("oauth:signin"):
        _sign_in(w, page)
        w.wait_path("/account/oauth/authorize")
        consent.wait_for()
    # The page asks again after 1, 2 and 4 s when Dify refuses the app, then keeps its loading mark: wait past the
    # last try so all four requests stay in their step.
    with w.step("oauth:unknown-client", quiet=5):
        w.goto(_authorize_path(client="khong-co-app"))
        page.get_by_role("progressbar", name="Loading").wait_for()
    with w.step("oauth:wrong-callback", quiet=5):
        w.goto(_authorize_path(callback="http://localhost:8093/echo/khac"))
        page.get_by_role("progressbar", name="Loading").wait_for()
    state.execute("dify", f"update oauth_provider_apps set auto_authorize = true where client_id = '{CLIENT}'")
    with w.step("oauth:auto"):
        w.goto(_authorize_path())
        w.wait_path("/echo/oauth-callback")


# ------------------------------------------------------------------ helpers
def _sign_in(w, page):
    page.get_by_role("textbox", name="Email address").fill(w.secrets["console_email"])
    page.get_by_role("textbox", name="Password").fill(w.secrets["console_password"])
    page.get_by_role("button", name="Sign in").click()


def _until(page, check, timeout: float = 15):
    for _ in range(int(timeout * 10)):
        if check():
            return
        page.wait_for_timeout(100)
    raise TimeoutError("condition not met")
