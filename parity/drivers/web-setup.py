"""web-setup: first set-up of a new installation (spec-05a §1).

Dify on an empty database: the console sends any page to /install; a too-weak password is refused; the
admin account is created; the console signs in and opens.
"""

BASELINE = "empty"
EMAIL, NAME, PASSWORD = "quan-tri@hcc.test", "Quản trị", "HccQuanTri2026"


def run(w, ctx):
    page = w.page
    with w.step("open"):
        w.goto("/apps")
        w.wait_path("/install")
        page.get_by_role("heading", name="Setting up an admin account").wait_for()
    w.shot("install")
    with w.step("weak-password"):
        page.get_by_role("textbox", name="Email address").fill(EMAIL)
        page.get_by_role("textbox", name="Username").fill(NAME)
        page.get_by_role("textbox", name="Password").fill("12345678")
        page.get_by_role("button", name="Set up").click()
        page.wait_for_timeout(800)
    w.shot("install-weak-password")
    with w.step("setup"):
        page.get_by_role("textbox", name="Password").fill(PASSWORD)
        page.get_by_role("button", name="Set up").click()
        page.wait_for_url(lambda url: "/install" not in url, timeout=60_000)
        page.wait_for_timeout(1500)
    w.shot("after-setup")
