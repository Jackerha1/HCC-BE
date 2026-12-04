"""web-knowledge-chunks: the chunks of a document and the document's metadata (spec-05c §4).

General document: a.txt of the baseline's spare knowledge base "dsx 1796216704" (4 chunks). Add a chunk,
open it, edit its content and summary, switch it off and on; batch-add two chunks from a CSV (the page polls
the import job); filter by status, search; select the two imported chunks, switch them off and on, delete
them; delete the added chunk; 25 chunks a page; switch the document off and on; label the document with a
new metadata field. Parent-child document: 94_2026_ND-CP.txt of "GPLX (parity, model-proxy)". Expand the
child chunks of the first parent, add a child chunk, edit it, remove it; next page; switch to another
document with the document picker.
"""

import re
import tempfile
from pathlib import Path

GENERAL = "/datasets/57fb9d19-311e-40a4-90d0-bb0456960487/documents/54a60946-b32d-4c5f-b9fa-d41733485825"
PARENT_CHILD = "/datasets/cc058ac4-afed-4ae0-85b2-e0704d190ae0/documents/b27771c5-79cb-4d59-8e51-38effc7c0f8a"
NEW_CHUNK = "Đoạn mới: hạng C cấp cho người lái xe tải trên 7.500 kg."
EDITED_CHUNK = "Đoạn mới (đã sửa): hạng C cấp cho người lái xe tải trên 7.500 kg."
IMPORTED = ["Hạng D1: xe chở người từ 8 đến 16 chỗ.", "Hạng D2: xe chở người từ 16 đến 29 chỗ."]
CHILD, CHILD_EDITED = "Đoạn con mới về đào tạo lái xe.", "Đoạn con mới (đã sửa) về đào tạo lái xe."


def _chunk_actions(page, label: str):
    """The edit, delete and switch controls of a chunk show while the pointer is over it."""
    page.get_by_role("button", name=f"{label} Chunk Detail").hover()


def _count(page, n: int):
    page.get_by_text(f"{n} CHUNKS", exact=True).wait_for()


def _save(page):
    page.get_by_role("button", name="Save ⌘ S").click()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(GENERAL)
        _count(page, 4)
    w.shot("chunks")

    # ---- one chunk
    content = page.get_by_role("textbox", name="Add content here")
    with w.step("chunk:add-open"):
        page.get_by_role("button", name="Add chunk").click()
        content.wait_for()
    w.shot("add-chunk")
    with w.step("chunk:add"):
        content.fill(NEW_CHUNK)
        page.get_by_role("checkbox", name="Add another").click()
        _save(page)
        _count(page, 5)
    with w.step("chunk:detail"):
        page.get_by_role("button", name="Chunk-05 Chunk Detail").click()
        page.get_by_role("textbox", name="SUMMARY").wait_for()
    w.shot("edit-chunk")
    with w.step("chunk:edit"):
        content.fill(EDITED_CHUNK)
        page.get_by_role("textbox", name="SUMMARY").fill("Hạng C: xe tải lớn.")
        _save(page)
        page.get_by_text(EDITED_CHUNK).first.wait_for()
        page.get_by_role("textbox", name="SUMMARY").wait_for(state="detached")
    with w.step("chunk:disable"):
        _chunk_actions(page, "Chunk-05")
        page.get_by_role("switch", name="Enable", checked=True).click()
        page.get_by_role("switch", name="Enable", checked=False).wait_for()
    with w.step("chunk:enable"):
        _chunk_actions(page, "Chunk-05")
        page.get_by_role("switch", name="Enable", checked=False).click()
        page.get_by_role("switch", name="Enable", checked=True).wait_for()

    # ---- batch add from a CSV
    batch = page.get_by_role("dialog", name="Batch add chunks")
    with w.step("batch:open"):
        page.get_by_role("button", name="Batch add").click()
        page.get_by_role("menuitem", name="Batch add").click()
        batch.wait_for()
    with w.step("batch:run", timeout=120):
        csv = Path(tempfile.mkdtemp()) / "doan-gplx.csv"
        csv.write_text("chunk content\n" + "".join(f'"{line}"\n' for line in IMPORTED))
        with page.expect_file_chooser() as chooser:
            batch.get_by_role("button", name="browse").click()
        chooser.value.set_files(str(csv))
        w.shot("batch-add")
        batch.get_by_role("button", name="Run Batch").click()
        _count(page, 7)

    # ---- filter and search
    status = page.get_by_role("combobox", name="Filter segments by status")
    with w.step("filter:disabled"):
        status.click()
        page.get_by_role("option", name="Disabled").click()
        page.get_by_text("No Chunk found").wait_for()
    with w.step("filter:all"):
        status.click()
        page.get_by_role("option", name="All").click()
        _count(page, 7)
    with w.step("search"):
        page.get_by_role("searchbox", name="Search").fill("Hạng D")
        page.get_by_text(re.compile(r"^2 RESULTS?$")).wait_for()
    with w.step("search-clear"):
        page.get_by_role("searchbox", name="Search").fill("")
        _count(page, 7)

    # ---- bulk actions on the imported chunks
    with w.step("bulk:select"):
        page.get_by_role("checkbox", name="Chunk 6").click()
        page.get_by_role("checkbox", name="Chunk 7").click()
        page.get_by_role("checkbox", name="Chunk 7", checked=True).wait_for()
        page.get_by_role("button", name="Disable", exact=True).wait_for()
    with w.step("bulk:disable"):
        page.get_by_role("button", name="Disable", exact=True).click()
        page.locator("span:text-is('Disabled')").first.wait_for()
    with w.step("bulk:enable"):
        page.get_by_role("button", name="Enable", exact=True).click()
        page.locator("span:text-is('Disabled')").first.wait_for(state="detached")
    confirm = page.get_by_role("alertdialog")
    with w.step("bulk:delete"):
        page.get_by_role("button", name="Delete", exact=True).click()
        confirm.get_by_role("button", name="I'm sure").click()
        _count(page, 5)
    with w.step("chunk:delete"):
        _chunk_actions(page, "Chunk-05")
        page.get_by_role("button", name="Delete", exact=True).click()
        w.shot("delete-chunk")
        confirm.get_by_role("button", name="I'm sure").click()
        _count(page, 4)
        # the click on the chunk's delete button also opens the chunk's detail panel: close it
        panel = page.get_by_role("dialog").filter(has=page.get_by_role("textbox", name="Add content here"))
        if panel.is_visible():
            panel.get_by_role("button", name="Close").click()
            panel.wait_for(state="hidden")
    with w.step("page-size"):
        page.get_by_role("radio", name="25").click()
        page.get_by_role("radio", name="25", checked=True).wait_for()

    # ---- the document
    with w.step("document:disable"):
        page.get_by_role("switch", name="Available").click()
        page.get_by_role("switch", name="Disabled", checked=False).wait_for()
    with w.step("document:enable"):
        page.get_by_role("switch", name="Disabled").click()
        page.get_by_role("switch", name="Available", checked=True).wait_for()
    add_meta = page.get_by_role("dialog", name="Add Metadata")
    with w.step("metadata:start"):
        page.get_by_role("button", name="Start labeling").click()
        page.get_by_role("button", name="Add Metadata").wait_for()
    with w.step("metadata:new-field"):
        page.get_by_role("button", name="Add Metadata").click()
        add_meta.get_by_role("button", name="New Metadata").click()
        add_meta.get_by_role("textbox", name="Name").fill("co_quan")
        w.shot("metadata-new-field")
        add_meta.get_by_role("button", name="Save").click()
        page.get_by_role("option", name="co_quan string").wait_for()
    with w.step("metadata:pick"):
        page.get_by_role("option", name="co_quan string").click()
        page.get_by_role("textbox", name="co_quan").wait_for()
    with w.step("metadata:save"):
        page.get_by_role("textbox", name="co_quan").fill("Sở Xây dựng")
        page.get_by_role("main").get_by_role("button", name="Save", exact=True).last.click()
        page.get_by_text("Sở Xây dựng", exact=True).wait_for()
    w.shot("metadata-labelled")

    # ---- child chunks of a parent-child document
    with w.step("child:open"):
        w.goto(PARENT_CHILD)
        page.get_by_text("75 PARENT CHUNKS", exact=True).wait_for()
    with w.step("child:expand"):
        page.get_by_text("10 CHILD CHUNKS").click()
        page.get_by_text("C-10").wait_for()
    w.shot("child-chunks")
    with w.step("child:add-open"):
        page.get_by_role("button", name="Add", exact=True).first.click()
        content.wait_for()
    with w.step("child:add"):
        content.fill(CHILD)
        page.get_by_role("checkbox", name="Add another").click()
        _save(page)
        page.get_by_text("11 CHILD CHUNKS").wait_for()
    with w.step("child:edit-open"):
        page.get_by_text(CHILD).first.click()
        page.mouse.move(1100, 500)  # the pointer over a child chunk opens its remove popover, which hides the panel
        content.wait_for()
    with w.step("child:edit"):
        content.fill(CHILD_EDITED)
        _save(page)
        page.get_by_text(CHILD_EDITED).first.wait_for()
        content.wait_for(state="detached")
    with w.step("child:remove"):
        page.get_by_text(CHILD_EDITED).first.hover()
        page.get_by_role("button", name="Remove").click()
        page.get_by_text("10 CHILD CHUNKS").wait_for()
    with w.step("page:next"):
        page.get_by_role("button", name="Next page").click()
        page.get_by_role("button", name="Page 2, current page").wait_for()
    with w.step("document:switch"):
        page.get_by_role("button", name="94_2026_ND-CP.txt").click()
        page.get_by_role("menuitem", name="36_2024_QH15.txt").click()
        page.get_by_role("button", name="36_2024_QH15.txt").wait_for()
