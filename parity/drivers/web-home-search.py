"""web-home-search: the console home page, templates, quick search and the help menu (spec-05 §2.4).

Home lists recent apps and the sample app templates (filter by category, search); a template opens a
create dialog and creates an app from it. The templates are the copy built into Dify (`sides up` sets
HOSTED_FETCH_APP_TEMPLATES_MODE=builtin): categories Agent, Workflow, HR, Programming, Writing, Assistant.
Learn Dify on the same page shows three of them again, so the template buttons are looked up in the
Templates region. The built-in templates name the model provider `openai`, whose plugin is not installed:
after the import the canvas opens an "Install Integration" dialog for it, which cannot load the plugin
without the marketplace ("Integration load error") and is closed. The quick search (button or Cmd+K) searches apps, knowledge,
skills and agents as the user types and opens the chosen item. The help menu lists links and an About
dialog with the version.
"""


def run(w, ctx):
    page = w.page
    w.login()
    w.shot("home")
    templates = page.get_by_role("region", name="Templates")
    with w.step("templates:filter"):
        page.get_by_role("radio", name="Programming").click()
        templates.get_by_role("button", name="Python bug fixer").wait_for()
    with w.step("templates:search"):
        page.get_by_role("searchbox", name="Search all templates...").fill("chat")
        page.wait_for_timeout(800)
    w.shot("templates-search")
    with w.step("templates:clear"):
        page.get_by_role("searchbox", name="Search all templates...").fill("")
        page.get_by_role("radio", name="All").click()
    dialog = page.get_by_role("dialog", name="Create app from Workflow Planning Assistant")
    with w.step("template:open"):
        templates.get_by_role("button", name="Workflow Planning Assistant").click()
        dialog.wait_for()
    w.shot("template-create-dialog")
    with w.step("template:create"):
        dialog.get_by_role("textbox", name="App name").fill("web home template app")
        dialog.get_by_role("button", name="Create").click()
        w.wait_path("/app/*/workflow")
        missing = page.get_by_role("dialog", name="Install Integration")
        missing.get_by_text("Integration load error").wait_for()
    w.shot("template-missing-plugin")
    with w.step("template:missing-plugin-close"):
        missing.get_by_role("button", name="Close").click()
        missing.wait_for(state="hidden")
    with w.step("home:back"):
        page.get_by_role("link", name="Home").first.click()
        w.wait_path("/")
        page.get_by_role("heading", name="Recents").wait_for()
    with w.step("search:open"):
        page.get_by_role("button", name="Search for anything").click()
        page.get_by_role("dialog", name="Search for anything").wait_for()
    with w.step("search:type"):
        page.get_by_role("combobox", name="Search for anything").fill("Tr")
        page.get_by_role("option", name="Trợ lý Hành chính công (parity, model-proxy)").first.wait_for()
    w.shot("search-results")
    with w.step("search:open-app"):
        page.get_by_role("option", name="Trợ lý Hành chính công (parity, model-proxy)").first.click()
        w.wait_path("/app/*/workflow")
    with w.step("help:about"):
        page.get_by_role("button", name="Open help menu").click()
        page.get_by_role("menuitem", name="About").click()
        page.get_by_role("dialog").wait_for()
    w.shot("help-about")
    with w.step("help:close"):
        page.keyboard.press("Escape")
