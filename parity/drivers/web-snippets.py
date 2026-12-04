"""web-snippets: the workspace's snippet library (Studio → Snippets, spec-05e §5).

Prepared after signing in (not recorded): one snippet with an End node, published, so the Published filter has a row.

Snippet pages: create a blank snippet, edit its info, export its DSL, go back. Imports: a DSL file (version 0.2.0), a URL
that answers 404, a URL that answers a snippet DSL (fake-http /dsl/snippet.yml, reached through the SSRF proxy), a DSL
of a newer version (0.3.0: the version warning, then confirm). Cards: a new tag, tags bound and unbound, edit info,
delete; a snippet deleted from its own page. Filters: tag, published or draft, creator, search.
"""

import re
import tempfile
from pathlib import Path

W = "/console/api/workspaces/current/customized-snippets"
FAKE_HTTP = "http://host.docker.internal:5018"
PUBLISHED, CREATED, RENAMED = "Kết quả tra cứu", "Kiểm tra hồ sơ", "Kiểm tra hồ sơ GPLX"
FROM_FILE, FROM_URL, NEWER = "Hồ sơ nhập từ file", "Tra cứu lệ phí", "Bản mới hơn"
TAG = "Giao thông"
FIELDS = [{"variable": "ten", "label": "Tên", "type": "text-input", "required": True}]
END_NODE = {"type": "end", "title": "Kết thúc", "outputs": [{"variable": "ten", "value_selector": ["start", "ten"]}]}
END_GRAPH = {"nodes": [{"id": "ket", "type": "custom", "position": {"x": 0, "y": 0}, "data": END_NODE}],
             "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}


def _dsl(version: str, name: str, description: str) -> str:
    return (f"version: {version}\nkind: snippet\ndependencies: []\n"
            f"snippet:\n  name: {name}\n  description: {description}\n  type: node\n  icon_info: {{}}\n  input_fields: []\n"
            "workflow:\n  conversation_variables: []\n  environment_variables: []\n  features: {}\n  rag_pipeline_variables: []\n"
            "  graph:\n    edges: []\n    nodes: []\n    viewport: {x: 0, y: 0, zoom: 1}\n")


def _files(folder: Path) -> tuple[Path, Path]:
    current = folder / "ho-so.yml"
    current.write_text(_dsl("0.2.0", FROM_FILE, "Snippet nhập từ file DSL"), encoding="utf-8")
    newer = folder / "ban-moi.yml"
    newer.write_text(_dsl("0.3.0", NEWER, "DSL phiên bản mới hơn"), encoding="utf-8")
    return current, newer


def run(w, ctx):
    page = w.page
    folder = Path(tempfile.mkdtemp())
    current, newer = _files(folder)
    w.login()
    snippet = w.seed("POST", W, json={"name": PUBLISHED, "description": "Snippet đã xuất bản", "type": "node", "input_fields": FIELDS})
    w.seed("POST", f"/console/api/snippets/{snippet['id']}/workflows/draft", json={"graph": END_GRAPH, "input_fields": FIELDS})
    w.seed("POST", f"/console/api/snippets/{snippet['id']}/workflows/publish", json={})
    _create(page, w, folder)
    _imports(page, w, current, newer)
    _cards(page, w)
    _filters(page, w)


def _main(page):
    return page.get_by_role("main")


def _card(page, name: str):
    return _main(page).get_by_role("article").filter(has_text=name)


def _card_menu(page, name: str, item: str):
    """A card's More button shows while the pointer is on the card."""
    _card(page, name).hover()
    page.get_by_role("button", name=f"More actions for {name}").click()
    page.get_by_role("menuitem", name=item).click()


def _page_menu(page, item: str):
    page.get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name=item).click()


def _opened(page, w, name: str):
    w.wait_path("/snippets/*/orchestrate")
    page.get_by_role("status", name="Workflow save status").wait_for()
    page.get_by_text(name, exact=True).first.wait_for()


def _back(page, w):
    page.get_by_role("navigation", name="Snippets").get_by_role("link", name="Snippets").click()
    w.wait_path("/snippets")
    _card(page, PUBLISHED).wait_for()


def _create_from(page, item: str):
    _main(page).get_by_role("button", name="CREATE SNIPPET").click()
    page.get_by_role("dialog", name="CREATE FROM").get_by_role("button", name=item).click()


def _create(page, w, folder: Path):
    with w.step("list:open"):
        w.goto("/snippets")
        _card(page, PUBLISHED).wait_for()
    w.shot("snippets")
    with w.step("create:menu"):
        _main(page).get_by_role("button", name="CREATE SNIPPET").click()
        page.get_by_role("dialog", name="CREATE FROM").wait_for()
    w.shot("create-from")
    dialog = page.get_by_role("dialog", name="Create Snippet")
    with w.step("create:open"):
        page.get_by_role("dialog", name="CREATE FROM").get_by_role("button", name="Create from blank").click()
        dialog.wait_for()
    with w.step("create"):
        dialog.get_by_role("textbox", name="Snippet Name").fill(CREATED)
        dialog.get_by_role("textbox", name="Description (Optional)").fill("Đoạn kiểm tra hồ sơ GPLX")
        dialog.get_by_role("button", name="Confirm").click()
        _opened(page, w, CREATED)
    w.shot("snippet-page")
    info = page.get_by_role("dialog", name="Edit Snippet Info")
    with w.step("info:open"):
        _page_menu(page, "Edit Info")
        info.wait_for()
    with w.step("info:save"):
        info.get_by_role("textbox", name="Snippet Name").fill(RENAMED)
        info.get_by_role("button", name="Save").click()
        info.wait_for(state="detached")
        page.get_by_text(RENAMED, exact=True).first.wait_for()
    with w.step("export"):
        with page.expect_download() as download:
            _page_menu(page, "Export Snippet")
        download.value.save_as(str(folder / "exported.yml"))
    with w.step("back"):
        _back(page, w)


def _imports(page, w, current: Path, newer: Path):
    dialog = page.get_by_role("dialog", name="Import Snippet")
    with w.step("import:open"):
        _create_from(page, "Import DSL file")
        dialog.get_by_role("button", name="Browse").wait_for()
    w.shot("import")
    with w.step("import:file"):
        with page.expect_file_chooser() as chooser:
            dialog.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(current))
        dialog.get_by_role("button", name="Create").click()
        _opened(page, w, FROM_FILE)
    with w.step("import:back"):
        _back(page, w)
    with w.step("import:url-tab"):
        _create_from(page, "Import DSL file")
        dialog.get_by_role("tab", name="From URL").click()
        dialog.get_by_role("textbox", name="DSL URL").wait_for()
    with w.step("import:url-fail"):
        dialog.get_by_role("textbox", name="DSL URL").fill(f"{FAKE_HTTP}/status/404")
        dialog.get_by_role("button", name="Create").click()
        page.get_by_text("Failed to fetch YAML from URL: 404").first.wait_for()
    w.shot("import-url-fail")
    with w.step("import:url"):
        dialog.get_by_role("textbox", name="DSL URL").fill(f"{FAKE_HTTP}/dsl/snippet.yml")
        dialog.get_by_role("button", name="Create").click()
        _opened(page, w, FROM_URL)
    with w.step("import:url-back"):
        _back(page, w)
    alert = page.get_by_role("alertdialog", name="Version Incompatibility")
    with w.step("import:newer"):
        _create_from(page, "Import DSL file")
        with page.expect_file_chooser() as chooser:
            dialog.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(newer))
        dialog.get_by_role("button", name="Create").click()
        alert.wait_for()
    w.shot("import-newer")
    with w.step("import:confirm"):
        alert.get_by_role("button", name="Confirm").click()
        _opened(page, w, NEWER)
    with w.step("import:newer-back"):
        _back(page, w)


def _tags(page, name: str):
    return _card(page, name).get_by_role("combobox", name=re.compile(f": {re.escape(name)}$"))


def _cards(page, w):
    picker = page.get_by_role("dialog", name=re.compile(f": {FROM_URL}$"))
    with w.step("tag:create"):
        _tags(page, FROM_URL).click()
        picker.get_by_role("combobox", name="Type to search or create").fill(TAG)
        page.get_by_role("option", name=f"Create '{TAG}'").click()
        page.get_by_role("option", name=TAG, exact=True).wait_for()
    w.shot("tags")
    with w.step("tag:bind"):
        page.get_by_role("option", name=TAG, exact=True).click()
        page.keyboard.press("Escape")
        _card(page, FROM_URL).get_by_role("combobox", name=f"{TAG}: {FROM_URL}").wait_for()
    with w.step("tag:bind-2"):
        _tags(page, RENAMED).click()
        page.get_by_role("option", name=TAG, exact=True).click()
        page.keyboard.press("Escape")
        _card(page, RENAMED).get_by_role("combobox", name=f"{TAG}: {RENAMED}").wait_for()
    with w.step("tag:unbind"):
        _tags(page, FROM_URL).click()
        page.get_by_role("option", name=TAG, exact=True).click()
        page.keyboard.press("Escape")
        _card(page, FROM_URL).get_by_role("combobox", name=f"Add tags: {FROM_URL}").wait_for()
    info = page.get_by_role("dialog", name="Edit Snippet Info")
    with w.step("card:info-open"):
        _card_menu(page, FROM_FILE, "Edit Info")
        info.wait_for()
    with w.step("card:info-save"):
        info.get_by_role("textbox", name="Description (Optional)").fill("Mô tả sửa từ thẻ")
        info.get_by_role("button", name="Save").click()
        info.wait_for(state="detached")
        _card(page, FROM_FILE).get_by_text("Mô tả sửa từ thẻ").wait_for()
    alert = page.get_by_role("alertdialog", name="Delete Snippet?")
    with w.step("card:delete-open"):
        _card_menu(page, NEWER, "Delete")
        alert.wait_for()
    w.shot("delete")
    with w.step("card:delete"):
        alert.get_by_role("button", name="Delete").click()
        _card(page, NEWER).wait_for(state="detached")
    with w.step("page:open"):
        _card(page, FROM_FILE).get_by_role("link").click()
        _opened(page, w, FROM_FILE)
    with w.step("page:delete-open"):
        _page_menu(page, "Delete")
        alert.wait_for()
    with w.step("page:delete"):
        alert.get_by_role("button", name="Delete").click()
        w.wait_path("/snippets")
        _card(page, PUBLISHED).wait_for()
        _card(page, FROM_FILE).wait_for(state="detached")


def _filters(page, w):
    main = _main(page)
    with w.step("filter:tag"):
        main.get_by_role("combobox", name="Tags", exact=True).click()
        page.get_by_role("dialog", name="Tags").get_by_role("option", name=TAG).click()
        page.keyboard.press("Escape")
        main.get_by_role("status").filter(has_text="Find 1 Snippets").wait_for()
    with w.step("filter:tag-clear"):
        main.get_by_role("button", name="Clear", exact=True).click()
        main.get_by_role("status").filter(has_text="Find 3 Snippets").wait_for()
    status = main.get_by_role("button", name=re.compile(r"^(Published \/ Draft|Published|Draft)$"))  # "/" escaped for the selector
    with w.step("filter:published"):
        status.click()
        page.get_by_role("menuitemradio", name="Published").click()
        main.get_by_role("status").filter(has_text="Find 1 Snippets").wait_for()
    w.shot("published")
    with w.step("filter:draft"):
        status.click()
        page.get_by_role("menuitemradio", name="Draft").click()
        main.get_by_role("status").filter(has_text="Find 2 Snippets").wait_for()
    with w.step("filter:all"):
        status.click()
        page.get_by_role("menuitemradio", name="All").click()
        main.get_by_role("status").filter(has_text="Find 3 Snippets").wait_for()
    with w.step("filter:creator"):
        main.get_by_role("combobox", name="Creators").click()
        page.get_by_role("dialog", name="Creators").get_by_role("option").first.click()
        page.keyboard.press("Escape")
        page.get_by_role("dialog", name="Creators").wait_for(state="detached")
        main.get_by_role("status").filter(has_text="Find 3 Snippets").wait_for()
    with w.step("search"):
        main.get_by_role("searchbox", name="Search snippets...").fill("tra cứu")
        main.get_by_role("status").filter(has_text="Find 2 Snippets").wait_for()
