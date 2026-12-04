"""web-signin: the sign-in page (spec-05 §2.1).

Wrong credentials show an error and stay on the page; correct credentials open the console home; logging
out from the account menu returns to the sign-in page. Mail is not set up (Dify's default), so the
"forgot password" entry is plain text: the mail-dependent screens are in web-mail-auth.
"""


def run(w, ctx):
    page = w.page
    with w.step("open"):
        w.goto("/signin")
        page.get_by_role("textbox", name="Email address").wait_for()
    w.shot("signin")
    with w.step("wrong-password"):
        page.get_by_role("textbox", name="Email address").fill("nobody@example.com")
        page.get_by_role("textbox", name="Password").fill("wrong-password-1")
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("dialog", name="Invalid email or password.").wait_for()
    w.shot("signin-error")
    with w.step("sign-in"):
        page.get_by_role("textbox", name="Email address").fill(w.secrets["console_email"])
        page.get_by_role("textbox", name="Password").fill(w.secrets["console_password"])
        page.get_by_role("button", name="Sign in").click()
        w.wait_path("/")
        page.get_by_role("heading", level=1).wait_for()
    w.shot("home-after-signin")
    with w.step("log-out"):
        page.get_by_role("button", name="Admin Account").click()
        page.get_by_role("menuitem", name="Log out").click()
        w.wait_path("/signin")
        page.get_by_role("textbox", name="Email address").wait_for()
