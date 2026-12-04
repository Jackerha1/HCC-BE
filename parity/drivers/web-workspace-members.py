"""web-workspace-members: the workspace and its members (spec-05a §6).

Settings dialog, members: rename the workspace, invite two people with a role (the invitation links show
at once; mail goes to the fake SMTP server), change a pending member's role, remove one; open the
ownership transfer and cancel it (never sent: transferring the owner is not recorded); channels: the
providers, a provider's configuration opened and cancelled (its test would call the provider). Then the
invited person activates the account from the link, and the owner changes that member's role and removes
the member.
"""

import re

ACCOUNT_MENU = re.compile(r" Account$")
A, B = "can-bo-a@hcc.test", "can-bo-b@hcc.test"


def _settings(w, section: str):
    page = w.page
    page.get_by_role("button", name=ACCOUNT_MENU).click()
    page.get_by_role("menuitem", name="Preferences").click()
    settings = page.get_by_role("dialog", name="Settings")
    settings.get_by_role("button", name=section, exact=True).click()
    return settings


def _member_action(w, settings, name: str, item: str):
    settings.get_by_role("button", name=f"Member actions: {name}").click()
    w.page.get_by_role("menuitem", name=item).click()


def _pick_role(page, description: str):
    dialog = page.get_by_role("dialog", name="Edit Role")
    dialog.get_by_role("listbox", name="Workspace Roles").get_by_role("option").filter(has_text=description).click()
    dialog.get_by_role("button", name="Confirm").click()
    dialog.wait_for(state="detached")


def _log_out(w):
    w.page.get_by_role("button", name=ACCOUNT_MENU).click()
    w.page.get_by_role("menuitem", name="Log out").click()
    w.wait_path("/signin")


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("members:open"):
        w.goto("/apps")
        settings = _settings(w, "Members")
        settings.get_by_role("heading", name="Members").wait_for()
    w.shot("members")
    with w.step("workspace:rename"):
        settings.get_by_role("button", name="Edit Workspace Info").click()
        dialog = page.get_by_role("dialog", name="Edit Workspace Info")
        dialog.get_by_role("textbox", name="Workspace Name").fill("Trung tâm Hành chính công")
        dialog.get_by_role("button", name="Save").click()
        w.wait_path("/")  # saving reloads the console on its home page
        page.get_by_role("heading", name=re.compile("^Welcome back")).wait_for()

    # ---- invitations
    with w.step("members:open-again"):
        settings = _settings(w, "Members")
        settings.get_by_role("heading", name="Members").wait_for()
    with w.step("invite:open"):
        settings.get_by_role("button", name="Add", exact=True).click()
        page.get_by_role("dialog", name="Add team member").wait_for()
    with w.step("invite:send"):
        dialog = page.get_by_role("dialog", name="Add team member")
        for email in (A, B):
            dialog.get_by_role("textbox", name="Email addresses").fill(email)
            page.keyboard.press("Enter")
        dialog.get_by_role("combobox", name="Role").click()
        page.get_by_role("option").filter(has_text="Can build & edit apps").click()
        dialog.get_by_role("button", name="Send 2 invitations").click()
        page.get_by_role("dialog", name="Invitation sent").wait_for()
    w.shot("invitation-sent")
    sent = page.get_by_role("dialog", name="Invitation sent")
    link = sent.get_by_role("button", name=re.compile(r"activate\?email=can-bo-a")).inner_text().strip()
    with w.step("invite:close"):
        sent.get_by_role("button", name="OK", exact=True).click()
    with w.step("role:pending"):
        _member_action(w, settings, "can-bo-b", "Edit Role")
        _pick_role(page, "Only can use apps")
    with w.step("remove:pending"):
        _member_action(w, settings, "can-bo-b", "Remove from team")
        confirm = page.get_by_role("alertdialog")
        confirm.get_by_role("button").last.click()
        settings.get_by_role("button", name="Member actions: can-bo-b").wait_for(state="detached")
    with w.step("owner-transfer:open"):
        _member_action(w, settings, "Admin", "Transfer Ownership")
        page.get_by_role("dialog", name="Transfer workspace ownership").wait_for()
    w.shot("owner-transfer")
    with w.step("owner-transfer:cancel"):
        page.get_by_role("dialog", name="Transfer workspace ownership").get_by_role("button", name="Cancel").click()

    # ---- channels
    with w.step("channels:open"):
        settings.get_by_role("button", name="Channels", exact=True).click()
        settings.get_by_role("heading", name="Channels").wait_for()
    w.shot("channels")
    with w.step("channels:slack-open"):
        settings.get_by_role("button", name="Slack — Connect").click()
        page.get_by_role("dialog", name="Configure Slack").wait_for()
    w.shot("channel-slack")
    with w.step("channels:slack-cancel"):
        page.get_by_role("dialog", name="Configure Slack").get_by_role("button", name="Cancel").click()
    with w.step("settings:close"):
        settings.get_by_role("button", name="Close").first.click()

    # ---- the invited person activates the account
    with w.step("logout"):
        _log_out(w)
    with w.step("activate:open"):
        w.goto(link)  # the link checks the token, then opens the sign-in page for the invited email
        page.get_by_role("heading", name=re.compile("^Join ")).wait_for()
    w.shot("activate")
    with w.step("activate:sign-in"):
        page.get_by_role("textbox", name="Password").fill("HccCanBoA2026")  # an invited account's first password
        page.get_by_role("button", name="Sign in").click()
        w.wait_path("/signin/invite-settings")
        page.get_by_role("heading", name="Set Your Account").wait_for()
    w.shot("invite-settings")
    with w.step("activate:settings"):
        page.get_by_role("textbox", name="Username").fill("Cán bộ A")
        page.get_by_role("combobox", name="Time zone").click()
        page.get_by_role("option").filter(has_text="Ho Chi Minh").first.click()
        page.get_by_role("button", name=re.compile("^Join ")).click()
        w.wait_path("/")
    with w.step("member:logout"):
        page.wait_for_timeout(1000)
        _log_out(w)

    # ---- the owner manages the new member
    w.login(step="login-owner")
    with w.step("members:reopen"):
        w.goto("/apps")
        settings = _settings(w, "Members")
        settings.get_by_role("button", name="Member actions: Cán bộ A").or_(
            settings.get_by_role("button", name="Member actions: can-bo-a")).first.wait_for()
    member = settings.get_by_role("button", name="Member actions: Cán bộ A").or_(
        settings.get_by_role("button", name="Member actions: can-bo-a")).first
    with w.step("role:admin"):
        member.click()
        page.get_by_role("menuitem", name="Edit Role").click()
        _pick_role(page, "Can build apps & manage team settings")
    with w.step("remove:member"):
        member.click()
        page.get_by_role("menuitem", name="Remove from team").click()
        page.get_by_role("alertdialog").get_by_role("button").last.click()
        member.wait_for(state="detached")
