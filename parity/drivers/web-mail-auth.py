"""web-mail-auth: sign-in with a mailed code and the forgotten-password reset (spec-05a §3).

Needs mail (`parity sides up`, codes caught by the fake SMTP server) and code sign-in
(PARITY_ENABLE_EMAIL_CODE_LOGIN=true). Sign in with a code (a wrong code first), sign out; forgot password:
send a code, ask for it again after the countdown, verify, set a new password; sign in with it.
"""

import re

from paritylib import webseed

NEW_PASSWORD = "HccMatKhau2026"


def run(w, ctx):
    page = w.page
    email = w.secrets["console_email"]
    webseed.reset_mail()
    with w.step("open"):
        w.goto("/signin")
        page.get_by_role("button", name="Use Verification Code").wait_for()
    w.shot("signin")

    # ---- sign in with a mailed code
    with w.step("code:switch"):
        page.get_by_role("button", name="Use Verification Code").click()
        page.get_by_role("button", name="Continue with verification code").wait_for()
    with w.step("code:send"):
        page.get_by_role("textbox", name="Email address").fill(email)
        page.get_by_role("button", name="Continue with verification code").click()
        w.wait_path("/signin/check-code")
        page.get_by_role("heading", name="Check your email").wait_for()
    w.shot("check-code")
    with w.step("code:wrong"):
        page.get_by_role("textbox", name="Verification code").fill("000000")
        page.get_by_role("button", name="Verify").click()
        page.wait_for_timeout(800)
    with w.step("code:verify"):
        page.get_by_role("textbox", name="Verification code").fill(webseed.mail_code(email))
        page.get_by_role("button", name="Verify").click()
        w.wait_path("/")
    with w.step("logout"):
        page.get_by_role("button", name=re.compile(r" Account$")).click()
        page.get_by_role("menuitem", name="Log out").click()
        w.wait_path("/signin")

    # ---- forgotten password
    webseed.reset_mail()
    with w.step("forgot:open"):
        page.get_by_role("link", name="Forgot your password?").click()
        w.wait_path("/reset-password")
        page.get_by_role("heading", name="Reset Password").wait_for()
    w.shot("reset-password")
    with w.step("forgot:send"):
        page.get_by_role("textbox", name="Email address").fill(email)
        page.get_by_role("button", name="Send Verification Code").click()
        w.wait_path("/reset-password/check-code")
    with w.step("forgot:resend"):
        resend = page.get_by_role("button", name=re.compile("resend", re.I))
        resend.wait_for(timeout=75_000)  # offered once the 60-second countdown ends
        resend.click()
        page.wait_for_timeout(800)
    with w.step("forgot:verify"):
        page.get_by_role("textbox", name="Verification code").fill(webseed.mail_code(email))
        page.get_by_role("button", name="Verify").click()
        w.wait_path("/reset-password/set-password")
        page.get_by_role("heading", name="Set a password").wait_for()
    w.shot("set-password")
    with w.step("forgot:set"):
        page.get_by_role("textbox", name="New password").fill(NEW_PASSWORD)
        page.get_by_role("textbox", name="Confirm password").fill(NEW_PASSWORD)
        page.get_by_role("button", name="Set a password").click()
        page.wait_for_timeout(1500)
    w.shot("password-set")
    w.login(step="login-new", password=NEW_PASSWORD)
