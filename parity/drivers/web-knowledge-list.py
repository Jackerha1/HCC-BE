"""web-knowledge-list: the knowledge list, its tags and the knowledge Service API keys (spec-05c §1).

Service API panel: open the key list, make a key limited to one knowledge base, close the one-time view,
delete it. Card menu: edit the name, icon and description of the baseline's spare knowledge base
"dsx 1796216704". Tags: create one from a card and bind it, filter by tag, by creator, by keyword and
"all knowledge", manage tags (add, rename, remove an unused one, start removing a used one and cancel),
unbind. Delete the edited knowledge base; open the delete confirmation of one used by an app and cancel.
"""

import re

SPARE = "dsx 1796216704"
RENAMED = "Kho thử nghiệm"
IN_USE = "GPLX (parity, model-proxy)"
SCOPED_TO = "Hành chính công - Giấy phép lái xe"
TAG, TAG_RENAMED, TAG_UNUSED = "Giao thông", "Giao thông vận tải", "Hộ tịch"


def _card(page, name: str):
    return page.get_by_role("list", name="Knowledge").get_by_role("listitem").filter(has_text=name)


def _card_menu(page, name: str, item: str):
    card = _card(page, name)
    card.hover()
    card.get_by_role("button", name="More").click()
    page.get_by_role("menuitem", name=item).click()


def _card_tags(page, name: str):
    _card(page, name).get_by_role("combobox").first.click()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto("/datasets")
        _card(page, SPARE).wait_for()
    w.shot("list")

    # ---- Service API keys of the knowledge bases
    keys = page.get_by_role("dialog", name="API Key")
    add = page.get_by_role("dialog", name="Add API Key")
    with w.step("service-api:open"):
        page.get_by_role("button", name="Service API").click()
        page.get_by_role("button", name="API Key").wait_for()
    w.shot("service-api")
    with w.step("keys:open"):
        page.get_by_role("button", name="API Key").click()
        keys.wait_for()
    with w.step("key:create-open"):
        keys.get_by_role("button", name="Create new Secret key").click()
        add.wait_for()
    with w.step("key:scope"):
        add.get_by_role("radio", name=re.compile("^Specific Knowledge Bases")).click()
        add.get_by_role("combobox", name="Add").click()
        page.get_by_role("option", name=SCOPED_TO).click()
        page.keyboard.press("Escape")
        add.get_by_role("button", name=f"Remove {SCOPED_TO}").wait_for()
    w.shot("key-scope")
    created = page.get_by_role("dialog", name="API key created")
    with w.step("key:create"):
        add.get_by_role("button", name="Create").click()
        created.wait_for()
    with w.step("key:created-close"):
        created.get_by_role("button", name="I have saved this key").click()
        created.wait_for(state="hidden")
    row = keys.get_by_role("row").filter(has_text="1 knowledge bases")
    with w.step("key:delete"):
        row.get_by_role("button", name=re.compile("^Delete ")).click()
        page.get_by_role("alertdialog", name="Delete this secret key?").get_by_role("button", name="Delete").click()
        row.wait_for(state="detached")
    with w.step("keys:close"):
        keys.get_by_role("button", name="Close").click()
        keys.wait_for(state="hidden")

    # ---- edit a knowledge base from its card
    settings = page.get_by_role("dialog", name="Knowledge settings")
    with w.step("edit:open"):
        _card_menu(page, SPARE, "Edit")
        settings.wait_for()
    with w.step("edit:icon"):
        settings.get_by_role("button", name="Edit Name & Icon").click()
        icons = page.get_by_role("dialog", name="Choose icon")
        icons.get_by_role("gridcell", name="Nerd face").first.click()
        icons.get_by_role("button", name="OK").click()
        icons.wait_for(state="hidden")
    with w.step("edit:save"):
        settings.get_by_role("textbox", name="Knowledge Name").fill(RENAMED)
        settings.get_by_role("textbox", name="Description").fill("Kho dùng để thử giao diện.")
        w.shot("edit")
        settings.get_by_role("button", name="Save").click()
        settings.wait_for(state="hidden")
        _card(page, RENAMED).wait_for()

    # ---- tags on a card
    with w.step("tag:create"):
        _card_tags(page, RENAMED)
        page.get_by_role("combobox", name="Type to search or create").fill(TAG)
        page.get_by_role("option", name=f"Create '{TAG}'").click()
        page.get_by_role("option", name=TAG, exact=True).wait_for()
    with w.step("tag:bind"):
        page.get_by_role("option", name=TAG, exact=True).click()
        page.keyboard.press("Escape")
        _card(page, RENAMED).get_by_role("combobox", name=TAG).wait_for()

    # ---- filters
    with w.step("filter:tag"):
        page.get_by_role("combobox", name="Tags", exact=True).click()
        page.get_by_role("dialog", name="Tags").get_by_role("option", name=TAG).click()
        page.keyboard.press("Escape")
    w.shot("filter-tag")
    with w.step("filter:tag-clear"):
        page.get_by_role("main").get_by_role("button", name="Clear").click()
        _card(page, IN_USE).wait_for()
    with w.step("filter:creator"):
        page.get_by_role("combobox", name="Creators").click()
        page.get_by_role("option", name=re.compile(" You$")).click()
        page.keyboard.press("Escape")
        page.get_by_role("button", name="Reset").wait_for()
    with w.step("filter:creator-reset"):
        page.get_by_role("button", name="Reset").click()
        page.get_by_role("combobox", name="Creators", exact=True).wait_for()
    with w.step("search"):
        page.get_by_role("searchbox", name="Search").fill("GPLX")
        _card(page, RENAMED).wait_for(state="detached")
    with w.step("search-clear"):
        page.get_by_role("searchbox", name="Search").fill("")
        _card(page, RENAMED).wait_for()
    with w.step("filter:all"):
        page.get_by_role("checkbox", name="All Knowledge").click()
    with w.step("filter:all-off"):
        page.get_by_role("checkbox", name="All Knowledge").click()

    # ---- manage tags
    manage = page.get_by_role("dialog", name="Manage Tags")
    with w.step("tags:manage-open"):
        page.get_by_role("combobox", name="Tags", exact=True).click()
        page.get_by_role("dialog", name="Tags").get_by_role("button", name="Manage Tags").click()
        manage.wait_for()
    with w.step("tags:add"):
        manage.get_by_role("textbox", name="Add new tag").fill(TAG_UNUSED)
        page.keyboard.press("Enter")
        manage.get_by_role("button", name=f"Edit {TAG_UNUSED}").wait_for()
    with w.step("tags:rename"):
        manage.get_by_role("button", name=f"Edit {TAG}").click()
        manage.get_by_role("textbox", name=f"Rename {TAG}").fill(TAG_RENAMED)
        page.keyboard.press("Enter")
        manage.get_by_role("button", name=f"Edit {TAG_RENAMED}").wait_for()
    w.shot("manage-tags")
    with w.step("tags:remove-unused"):
        manage.get_by_role("button", name=f"Remove {TAG_UNUSED}").click()
        manage.get_by_role("button", name=f"Remove {TAG_UNUSED}").wait_for(state="detached")
    with w.step("tags:remove-used-cancel"):
        manage.get_by_role("button", name=f"Remove {TAG_RENAMED}").click()
        confirm = page.get_by_role("alertdialog", name=f'Delete tag "{TAG_RENAMED}"')
        w.shot("remove-used-tag")
        confirm.get_by_role("button", name="Cancel").click()
        confirm.wait_for(state="hidden")
    with w.step("tags:close"):
        manage.get_by_role("button", name="Close").click()
        manage.wait_for(state="hidden")
    with w.step("tag:unbind"):
        _card_tags(page, RENAMED)
        page.get_by_role("option", name=TAG_RENAMED).click()
        page.keyboard.press("Escape")
        _card(page, RENAMED).get_by_role("combobox", name="Add tags").wait_for()

    # ---- delete
    confirm = page.get_by_role("alertdialog", name="Delete this Knowledge?")
    with w.step("delete:in-use-open"):
        _card_menu(page, IN_USE, "Delete")
        confirm.wait_for()
    w.shot("delete-in-use")
    with w.step("delete:in-use-cancel"):
        confirm.get_by_role("button", name="Cancel").click()
        confirm.wait_for(state="hidden")
    with w.step("delete:open"):
        _card_menu(page, RENAMED, "Delete")
        confirm.wait_for()
    with w.step("delete"):
        confirm.get_by_role("button", name="Confirm").click()
        _card(page, RENAMED).wait_for(state="detached")
