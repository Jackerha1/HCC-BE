"""web-account: the signed-in account (spec-05a §5).

Account page: name, avatar, password, personal access tokens (create with selected resources, edit,
duplicate, delete), the account's data; settings dialog, preferences: appearance, display language, time
zone; the account menu's appearance switch; changing the account's email with the codes mailed to the old
and the new address (the fake SMTP server catches them), which signs the account out; signing in again
with the new email and password.
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

NEW_PASSWORD = "HccParity2026"
NEW_EMAIL = "admin-moi@hcc.test"
ACCOUNT_MENU = re.compile(r" Account$")  # "<account name> Account"; the flow renames the account


def _menu(page, item: str):
    page.get_by_role("button", name=ACCOUNT_MENU).click()
    page.get_by_role("menuitem", name=item).click()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        _menu(page, "Account")
        w.wait_path("/account")
        page.get_by_role("heading", name="My Account").wait_for()
    w.shot("account")

    # ---- profile
    with w.step("name:save"):
        page.get_by_role("button", name="Edit", exact=True).first.click()
        dialog = page.get_by_role("dialog", name="Edit Name")
        dialog.get_by_role("textbox", name="Name").fill("Quản trị HCC")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    avatar = webseed.png_file(Path(tempfile.mkdtemp()) / "avatar.png")
    with w.step("avatar:save"):
        page.get_by_role("button", name="Edit Avatar").click()
        dialog = page.get_by_role("dialog", name="Edit Avatar")
        with page.expect_file_chooser() as chooser:
            dialog.get_by_role("button", name="browse").click()
        chooser.value.set_files(str(avatar))
        dialog.get_by_role("button", name="OK").click()
        dialog.wait_for(state="detached")
    with w.step("password:open"):
        page.get_by_role("button", name="Reset password").click()
        page.get_by_role("dialog", name="Reset password").wait_for()
    w.shot("password")
    with w.step("password:reset"):
        dialog = page.get_by_role("dialog", name="Reset password")
        dialog.get_by_role("textbox", name="Current password").fill(w.secrets["console_password"])
        dialog.get_by_role("textbox", name="New password").fill(NEW_PASSWORD)
        dialog.get_by_role("textbox", name="Confirm password").fill(NEW_PASSWORD)
        dialog.get_by_role("button", name="Reset").click()
        dialog.wait_for(state="detached")

    # ---- personal access tokens
    with w.step("token:create-open"):
        page.get_by_role("button", name="Create token").click()
        page.get_by_role("dialog", name="Create personal access token").wait_for()
    with w.step("token:resources"):
        dialog = page.get_by_role("dialog", name="Create personal access token")
        dialog.get_by_role("radiogroup", name="Resources").get_by_role("radio", name="Selected").click()
        dialog.get_by_role("checkbox", name="Built-in").first.wait_for()
    w.shot("token-create")
    with w.step("token:create"):
        dialog.get_by_role("checkbox", name="Built-in").first.click()
        dialog.get_by_role("textbox", name="Name").fill("hcc-cli")
        dialog.get_by_role("combobox", name="Expiration").click()
        page.get_by_role("option", name="30 days").click()
        dialog.get_by_role("button", name="Create").click()
        page.get_by_role("dialog", name="Token created").wait_for()
    w.shot("token-created")
    with w.step("token:created-close"):
        page.get_by_role("dialog", name="Token created").get_by_role("button", name="Done").click()
    tokens = page.get_by_role("region", name="Personal access tokens")
    with w.step("token:edit"):
        tokens.get_by_role("row").filter(has_text="hcc-cli").get_by_role("button", name="Edit").click()
        dialog = page.get_by_role("dialog", name="Edit personal access token")
        dialog.get_by_role("textbox", name="Name").fill("hcc-cli-2")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")
    with w.step("token:duplicate"):
        tokens.get_by_role("row").filter(has_text="hcc-cli-2").get_by_role("button", name="Duplicate").click()
        dialog = page.get_by_role("dialog").last
        dialog.get_by_role("button", name="Create").click()
        page.get_by_role("dialog", name="Token created").get_by_role("button", name="Done").click()
    with w.step("token:delete"):
        tokens.get_by_role("row").filter(has_text="hcc-cli-2").first.get_by_role("button", name="Delete").click()
        page.get_by_role("alertdialog").get_by_role("button").last.click()
        page.wait_for_timeout(500)
    with w.step("data:apps"):
        page.get_by_role("button", name=re.compile(r"^Show \d+ apps$")).click()
    w.shot("account-data")

    # ---- preferences, appearance
    with w.step("prefs:open"):
        w.goto("/apps")
        _menu(page, "Preferences")
        page.get_by_role("dialog", name="Settings").wait_for()
    w.shot("preferences")
    settings = page.get_by_role("dialog", name="Settings")
    with w.step("prefs:timezone"):
        settings.get_by_role("combobox", name="Time Zone").click()
        page.get_by_role("option").filter(has_text="Ho Chi Minh").first.click()
    with w.step("prefs:language"):
        settings.get_by_role("combobox", name="Display Language").click()
        page.get_by_role("option", name="Tiếng Việt").click()
    with w.step("prefs:language-back"):
        settings = page.get_by_role("dialog").first
        settings.get_by_role("combobox").nth(1).click()
        page.get_by_role("option", name="English (United States)").click()
    with w.step("prefs:appearance"):
        settings = page.get_by_role("dialog", name="Settings")
        settings.get_by_role("combobox", name="Appearance").click()
        page.get_by_role("option", name="Dark").click()
    with w.step("prefs:close"):
        settings.get_by_role("button", name="Close").click()
    with w.step("menu:appearance"):
        page.get_by_role("button", name=ACCOUNT_MENU).click()
        page.get_by_role("menuitem", name="Appearance").hover()
        page.get_by_role("menuitemradio", name="Light").click()

    # ---- change the email (signs out), sign in with the new email and password
    webseed.reset_mail()
    with w.step("email:open"):
        w.goto("/account")
        page.get_by_role("button", name="Change").click()
        page.get_by_role("dialog", name="Change Email").wait_for()
    with w.step("email:send-current"):
        page.get_by_role("dialog", name="Change Email").get_by_role("button", name="Send verification code").click()
        page.get_by_role("dialog", name="Verify your current email").wait_for()
    w.shot("email-verify-current")
    with w.step("email:verify-current"):
        dialog = page.get_by_role("dialog", name="Verify your current email")
        dialog.get_by_role("textbox", name="Verification code").fill(webseed.mail_code(w.secrets["console_email"]))
        dialog.get_by_role("button", name="Continue").click()
        page.get_by_role("dialog", name="Set up a new email address").wait_for()
    with w.step("email:send-new"):
        dialog = page.get_by_role("dialog", name="Set up a new email address")
        dialog.get_by_role("textbox", name="New email").fill(NEW_EMAIL)
        dialog.get_by_role("button", name="Send verification code").click()
        page.get_by_role("dialog", name="Verify your new email").wait_for()
    with w.step("email:change"):
        dialog = page.get_by_role("dialog", name="Verify your new email")
        dialog.get_by_role("textbox", name="Verification code").fill(webseed.mail_code(NEW_EMAIL))
        dialog.get_by_role("button", name=f"Change to {NEW_EMAIL}").click()
        w.wait_path("/signin")
    w.login(step="login-new", email=NEW_EMAIL, password=NEW_PASSWORD)
