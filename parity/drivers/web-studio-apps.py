"""web-studio-apps: the Studio app list and the actions on an app (spec-05b §1).

Filters (type, tag, creator, sort, name), creating blank apps (workflow; a basic chatbot), exporting an
app package and importing it back, and the card actions: edit info, duplicate, star, tags (create, bind,
filter), switch a chat app to a workflow, open it in the sidebar web apps, delete.
"""

import tempfile
from pathlib import Path

# A chatbot of the baseline with a prompt: a basic app converts to a workflow only when it has one (an empty
# chatbot's conversion fails in Dify with HTTP 500 "Simple prompt template is required").
SOURCE = "parity v nb18deb72a4 chat"


def _card_menu(w, name: str, item: str):
    page = w.page
    main = page.get_by_role("region", name="Studio")
    # Newest first (the list is sorted by creation time in this flow): an imported copy keeps the source's name.
    main.get_by_role("link", name=name, exact=True).first.hover()
    main.get_by_role("button", name=f"More actions for {name}", exact=True).first.click()
    page.get_by_role("menuitem", name=item).click()


def _back_to_studio(w):
    w.goto("/apps")
    w.page.get_by_role("heading", name="Studio", level=1).wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        page.get_by_role("link", name="Studio").first.click()
        w.wait_path("/apps")
        page.get_by_role("heading", name="Studio", level=1).wait_for()
    w.shot("studio")

    # ---- filters
    with w.step("filter:type"):
        page.get_by_role("combobox", name="Types").click()
        page.get_by_role("option", name="Chatflow").click()
    with w.step("filter:type-clear"):
        page.get_by_role("combobox", name="Types").click()
        page.get_by_role("option", name="All").click()
    with w.step("filter:sort"):
        page.get_by_role("combobox", name="Sort by").click()
        page.get_by_role("option", name="Recently created").click()
    with w.step("filter:search"):
        page.get_by_role("searchbox", name="Search Applications").fill("Trợ lý")
    with w.step("filter:search-clear"):
        page.get_by_role("searchbox", name="Search Applications").fill("")

    # ---- create from blank: a workflow, then a basic chatbot
    with w.step("create:blank-open"):
        page.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Create from Blank").click()
        page.get_by_role("dialog", name="Create from Blank").wait_for()
    w.shot("create-blank")
    with w.step("create:workflow"):
        dialog = page.get_by_role("dialog", name="Create from Blank")
        dialog.get_by_role("button", name="Workflow").first.click()
        dialog.get_by_role("textbox", name="App name").fill("web studio workflow")
        dialog.get_by_role("textbox", name="Description").fill("tạo từ Studio")
        dialog.get_by_role("button", name="Create").click()
        w.wait_path("/app/*/workflow")
    with w.step("create:back"):
        _back_to_studio(w)
    with w.step("create:chatbot"):
        page.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Create from Blank").click()
        dialog = page.get_by_role("dialog", name="Create from Blank")
        dialog.get_by_role("button", name="More basic app types").click()
        dialog.get_by_role("button", name="Chatbot").first.click()
        w.shot("create-basic-types")
        dialog.get_by_role("textbox", name="App name").fill("web studio chatbot")
        dialog.get_by_role("button", name="Create").click()
        w.wait_path("/app/*/configuration")
    with w.step("create:back-2"):
        _back_to_studio(w)

    # ---- export a chatbot that has a prompt as an app package, import it back
    with w.step("export"):
        with page.expect_download() as info:
            _card_menu(w, SOURCE, "Export App")
        package = Path(tempfile.mkdtemp()) / "web-studio-chatbot.ifpkg"
        info.value.save_as(package)
        page.get_by_role("dialog").wait_for()
    with w.step("export:close"):
        page.keyboard.press("Escape")
    with w.step("import:open"):
        page.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Import App App package or DSL file").click()
        page.get_by_role("dialog", name="Import App").wait_for()
    with w.step("import:file"):
        dialog = page.get_by_role("dialog", name="Import App")
        with page.expect_file_chooser() as chooser:
            dialog.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(package))
        page.wait_for_timeout(500)
    w.shot("import-file")
    with w.step("import:create"):
        page.get_by_role("dialog", name="Import App").get_by_role("button", name="Create").click()
        w.wait_path("/app/*/configuration")
    with w.step("import:back"):
        _back_to_studio(w)

    # ---- card actions on the imported copy
    with w.step("edit-info:open"):
        _card_menu(w, SOURCE, "Edit Info")  # the imported copy: newest, so first of the two with this name
        page.get_by_role("dialog").wait_for()
    w.shot("edit-info")
    with w.step("edit-info:save"):
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("textbox", name="App name").fill("web studio chatbot sửa")
        dialog.get_by_role("button", name="Save").click()
        page.get_by_role("link", name="web studio chatbot sửa", exact=True).wait_for()
    with w.step("duplicate"):
        _card_menu(w, "web studio chatbot sửa", "Duplicate")
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("textbox", name="App name").fill("web studio chatbot bản sao")
        dialog.get_by_role("button", name="Duplicate").click()
        w.wait_path("/app/*/configuration")
    with w.step("duplicate:back"):
        _back_to_studio(w)
    with w.step("star"):
        main = page.get_by_role("region", name="Studio")
        main.get_by_role("link", name="web studio chatbot sửa", exact=True).hover()
        main.get_by_role("button", name="Star app: web studio chatbot sửa", exact=True).click()

    # ---- tags
    with w.step("tag:create-bind"):
        main = page.get_by_role("region", name="Studio")
        main.get_by_role("combobox", name="Add tags: web studio chatbot sửa").click()
        page.get_by_role("combobox", name="Type to search or create").fill("hcc-tag")
        page.get_by_role("option", name="Create 'hcc-tag'").click()
        page.wait_for_timeout(500)
    with w.step("tag:close"):
        page.keyboard.press("Escape")
    with w.step("tag:filter"):
        page.get_by_role("combobox", name="Tags", exact=True).click()
        page.get_by_role("option", name="hcc-tag").click()
    w.shot("tag-filter")
    with w.step("tag:filter-clear"):
        page.keyboard.press("Escape")
        page.get_by_role("combobox", name="hcc-tag", exact=True).click()  # the filter shows the chosen tag's name
        page.get_by_role("option", name="hcc-tag").click()
        page.keyboard.press("Escape")

    # ---- switch the duplicate to a workflow app, sidebar web app, delete
    with w.step("switch:open"):
        _card_menu(w, "web studio chatbot bản sao", "Switch to Workflow Orchestrate")
        page.get_by_role("dialog").wait_for()
    w.shot("switch-to-workflow")
    with w.step("switch:confirm"):
        page.get_by_role("dialog").get_by_role("button", name="Start switch").click()
        w.wait_path("/app/*/workflow")
    with w.step("switch:back"):
        _back_to_studio(w)
    with w.step("sidebar-web-app"):
        with w.context.expect_page() as opened:
            _card_menu(w, "web studio chatbot sửa", "Open Sidebar Web App")
        tab = opened.value  # the app opens in a new tab as a web app installed in the sidebar
        tab.wait_for_load_state()
        w.settle()
        tab.close()
    with w.step("delete:open"):
        _back_to_studio(w)
        _card_menu(w, "web studio workflow", "Delete")
        page.get_by_role("alertdialog", name="Delete this app?").wait_for()
    w.shot("delete-confirm")
    with w.step("delete:confirm"):
        dialog = page.get_by_role("alertdialog", name="Delete this app?")
        dialog.get_by_role("textbox").fill("web studio workflow")  # the app name, typed to confirm
        dialog.get_by_role("button", name="Confirm").click()
        page.get_by_role("link", name="web studio workflow", exact=True).wait_for(state="detached")
