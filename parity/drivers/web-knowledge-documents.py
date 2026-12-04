"""web-knowledge-documents: the documents of a knowledge base (spec-05c §3).

Knowledge base: the baseline's spare "dsx 1796216704" (one document, a.txt). Add two small GPLX files
through the add-file wizard and wait for their indexing; search, filter by status, sort by retrieval count
and flip the order. Bulk actions on two selected documents: disable, enable, generate a summary (refused:
the knowledge base has no summary index), download as zip, clear the selection. One document: rename,
switch off and on, download, archive, unarchive, change its chunk settings (re-processed, the page polls
its indexing). Bulk archive the two added documents and delete them; delete the last document from its menu.
"""

import re
from pathlib import Path

DATASET = "57fb9d19-311e-40a4-90d0-bb0456960487"
DOCS = Path(__file__).resolve().parents[1] / "fixtures" / "docs"
ADDED = ["tt12-doi-gplx.html", "hang-gplx.csv"]
FIRST, RENAMED = "a.txt", "ghi-chu-a.txt"


def _row(page, name: str):
    return page.get_by_role("region", name="Documents").get_by_role("row").filter(has_text=name)


def _row_menu(page, name: str, item: str):
    _row(page, name).get_by_role("button", name="More").click()
    page.get_by_role("menuitem", name=item).click()


def _select(page, *names):
    for name in names:
        page.get_by_role("checkbox", name=name, exact=True).click()
    page.get_by_role("status").filter(has_text=f"{len(names)} documents selected").wait_for(state="attached")


def _switch(page, name: str, checked: bool):
    page.get_by_role("switch", name=f"Enabled: {name}", checked=checked).wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(f"/datasets/{DATASET}/documents")
        _row(page, FIRST).wait_for()
    w.shot("documents")

    # ---- add files to the knowledge base
    with w.step("add:open"):
        page.get_by_role("button", name="Add file").first.click()
        w.wait_path(f"/datasets/{DATASET}/documents/create")
        page.get_by_role("button", name="Browse").wait_for()
    with w.step("add:upload"):
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Browse").click()
        chooser.value.set_files([str(DOCS / name) for name in ADDED])
        page.get_by_role("status").filter(has_text=f"{ADDED[-1]}: Upload complete").wait_for(timeout=60_000)
    with w.step("add:next"):
        page.get_by_role("button", name="Next").click()
        page.get_by_role("button", name="Save & Process").wait_for()
    w.shot("add-settings", full_page=True)
    with w.step("add:preview"):
        page.get_by_role("button", name="Preview Chunk").click()
        page.get_by_text(re.compile(r"^\d+ Estimated chunks$")).wait_for()
    with w.step("add:process", timeout=180):
        page.get_by_role("button", name="Save & Process").click()
        page.get_by_role("heading", name=re.compile("Document uploaded")).wait_for()
        page.get_by_role("status").filter(has_text=re.compile("^Embedding completed$")).wait_for(timeout=180_000)
    w.shot("add-done")
    with w.step("add:go-to-documents"):
        page.get_by_role("link", name="Go to document").click()
        w.wait_path(f"/datasets/{DATASET}/documents")
        _row(page, ADDED[1]).wait_for()

    # ---- search, filter, sort
    with w.step("search"):
        page.get_by_role("searchbox", name="Search").fill("gplx")
        _row(page, FIRST).wait_for(state="detached")
    with w.step("search-clear"):
        page.get_by_role("searchbox", name="Search").fill("")
        _row(page, FIRST).wait_for()
    with w.step("filter:status"):
        page.get_by_role("combobox", name="STATUS").click()
        page.get_by_role("option", name="Available").click()
        page.get_by_role("button", name="Clear Available").wait_for()
    with w.step("filter:status-clear"):
        page.get_by_role("button", name="Clear Available").click()
        page.get_by_role("button", name="Clear All").wait_for()
    with w.step("sort:retrieval-count"):
        page.get_by_role("button", name="Sort by: Upload Time").click()
        page.get_by_role("menuitemradio", name="Retrieval Count").click()
        page.get_by_role("button", name="Sort by: Retrieval Count").wait_for()
    with w.step("sort:order"):
        page.get_by_role("button", name="Sort ascending").click()
        page.get_by_role("button", name="Sort descending").wait_for()
    w.shot("sorted")

    # ---- bulk actions
    with w.step("bulk:select"):
        _select(page, ADDED[1], FIRST)
    w.shot("bulk-bar")
    with w.step("bulk:disable"):
        page.get_by_role("button", name="Disable", exact=True).click()
        _switch(page, ADDED[1], False)
    with w.step("bulk:enable"):
        page.get_by_role("button", name="Enable", exact=True).click()
        _switch(page, ADDED[1], True)
    with w.step("bulk:summary-refused"):
        page.get_by_role("button", name="Generate summary").click()
        page.get_by_role("dialog", name=re.compile("^Summary index is not enabled")).wait_for()
    with w.step("bulk:download"):
        with page.expect_download():
            page.get_by_role("button", name="Download").click()
    with w.step("bulk:cancel"):
        page.get_by_role("button", name="Cancel").click()
        page.get_by_text("0 documents selected").wait_for(state="attached")

    # ---- one document
    rename = page.get_by_role("dialog", name="Rename")
    with w.step("row:rename"):
        _row_menu(page, FIRST, "Rename")
        rename.get_by_role("textbox", name="Name").fill(RENAMED)
        rename.get_by_role("button", name="Save").click()
        _row(page, RENAMED).wait_for()
    with w.step("row:disable"):
        _row(page, RENAMED).get_by_role("switch").click()
        _switch(page, RENAMED, False)
    with w.step("row:enable"):
        _row(page, RENAMED).get_by_role("switch").click()
        _switch(page, RENAMED, True)
    with w.step("row:download"):
        with page.expect_download():
            _row_menu(page, RENAMED, "Download")
    with w.step("row:archive"):
        _row_menu(page, RENAMED, "Archive")
        _row(page, RENAMED).filter(has_text="Archived").wait_for()
    with w.step("row:unarchive"):
        _row_menu(page, RENAMED, "Unarchive")
        _row(page, RENAMED).filter(has_text="Available").wait_for()
    with w.step("row:chunk-settings"):
        _row_menu(page, RENAMED, "Chunking Settings")
        w.wait_path(f"/datasets/{DATASET}/documents/*/settings")
        page.get_by_role("button", name="Save & Process").wait_for()
    with w.step("row:chunk-preview"):
        page.get_by_role("textbox", name="Maximum chunk length").fill("300")
        page.get_by_role("button", name="Preview Chunk").click()
        page.get_by_text(re.compile(r"^\d+ Estimated chunks$")).wait_for()
    with w.step("row:chunk-save", timeout=120):
        page.get_by_role("button", name="Save & Process").click()
        w.wait_path(f"/datasets/{DATASET}/documents/*")
        page.get_by_role("switch", name="Available").wait_for(timeout=120_000)
    w.shot("reprocessed")
    with w.step("row:back"):
        page.get_by_role("button", name="Back").click()
        w.wait_path(f"/datasets/{DATASET}/documents")
        _row(page, RENAMED).wait_for()

    # ---- bulk archive and delete the added documents, delete the last one from its menu
    with w.step("bulk:select-added"):
        _select(page, *ADDED)
    with w.step("bulk:archive"):
        page.get_by_role("button", name="Archive").click()
        _row(page, ADDED[0]).filter(has_text="Archived").wait_for()
    confirm = page.get_by_role("alertdialog", name="Are you sure Delete?")
    with w.step("bulk:delete"):
        page.get_by_role("button", name="Delete").click()
        confirm.get_by_role("button", name="I'm sure").click()
        _row(page, ADDED[0]).wait_for(state="detached")
    with w.step("row:delete"):
        _row_menu(page, RENAMED, "Delete")
        w.shot("delete-confirm")
        confirm.get_by_role("button", name="I'm sure").click()
        page.get_by_text("There is no documentation yet").wait_for()
