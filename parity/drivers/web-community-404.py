"""web-community-404: what a self-hosted Community console shows for onboarding and for pages that do not exist
(spec-05e §8).

Onboarding on Community is the Learn Dify part of home, which the help menu turns off and on again (the setup page
`/install` belongs to web-signin). The Step-by-step Tour of the backend (`/console/api/onboarding/step-by-step-tour/state`)
is off by default, Dify's compose files do not pass its variables, and the console of this version never asks for it
even with the tour switched on, so there is nothing of it to record.

Pages that do not exist: an unknown path (top level and inside a section), and the pages of an app, an installed web
app, a snippet, a skill, a knowledge base and an agent whose id does not exist. Each answers differently: Next.js's
bare 404 page, an error toast over a page that keeps loading (after the fourth try the app page goes to the app list
and the skill page says it failed to load), a 404 page of its own, or a redirect to the list.
"""

MISSING = "11111111-2222-3333-4444-555555555555"  # an id no record has


def run(w, ctx):
    page = w.page
    w.login()
    _learn_dify(w, page)
    _not_found(w, page)


def _learn_dify(w, page):
    learn = page.get_by_role("region", name="Learn Dify")
    toggle = page.get_by_role("menuitemcheckbox", name="Learn Dify")
    learn.wait_for()
    with w.step("learn:menu"):
        page.get_by_role("button", name="Open help menu").click()
        toggle.wait_for()
    with w.step("learn:off"):
        toggle.click()
        learn.wait_for(state="detached")
    w.shot("help-menu")
    with w.step("learn:on"):
        toggle.click()
        learn.wait_for()
    page.keyboard.press("Escape")


def _not_found(w, page):
    bare = page.get_by_role("heading", name="This page could not be found.")
    with w.step("404:unknown"):
        w.goto("/khong-co-trang")
        bare.wait_for()
    w.shot("page-404")
    with w.step("404:in-section"):
        w.goto("/tools/khong-co")
        bare.wait_for()
    # The pages below ask again for the missing record after a pause: a longer quiet time keeps every try in its step.
    with w.step("app:missing", quiet=5):  # after the fourth try (7 s) the console goes to the app list
        w.goto(f"/app/{MISSING}/overview")
        page.get_by_text("App not found.").first.wait_for()
        w.shot("app-not-found")
        w.wait_path("/apps", timeout=30)
    with w.step("installed:missing", quiet=5):
        w.goto(f"/installed/{MISSING}")
        page.get_by_role("heading", name="This app doesn").wait_for()
    w.shot("installed-app-not-found")
    with w.step("snippet:missing", quiet=5):
        w.goto(f"/snippets/{MISSING}/orchestrate")
        page.get_by_text("Snippet not found").first.wait_for()
    w.shot("snippet-not-found")
    with w.step("skill:missing", quiet=5):
        w.goto(f"/skills/{MISSING}")
        page.get_by_text("skill not found").first.wait_for()
    w.shot("skill-not-found")
    with w.step("dataset:missing", quiet=5):
        w.goto(f"/datasets/{MISSING}/documents")
        w.wait_path("/datasets")
        page.get_by_role("heading", name="Knowledge", exact=True).wait_for()
    with w.step("agent:missing", quiet=5):
        w.goto(f"/agents/{MISSING}")
        w.wait_path("/agents")
        page.get_by_role("heading", name="Agents", exact=True).wait_for()
