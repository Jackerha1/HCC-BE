"""web-knowledge-metadata: the metadata of a knowledge base (spec-05c §6).

Knowledge base: "Hành chính công - Giấy phép lái xe" of the baseline (six documents, no metadata field,
built-in fields off). In the metadata drawer of the documents page: switch the built-in fields on, add a
string, a number and a time field, rename the time field, remove it. Select two documents and edit their
metadata in one go: add both fields with values for all selected documents, save; change a value, save;
delete a field from them, save; open the drawer from the editor's field picker; switch the built-in fields
off.
"""

DATASET = "c996d17c-dbf7-47ee-a316-49932bba2ca3"
DOC_A = "Thông tư 12/2025/TT-BCA - Sát hạch, cấp giấy phép lái xe"
DOC_B = "Nghị định 94/2026/NĐ-CP - Đào tạo và sát hạch lái xe"


def _new_field(page, drawer, kind: str, name: str):
    drawer.get_by_role("button", name="Add Metadata").click()
    page.get_by_role("radio", name=kind).click()
    page.get_by_role("textbox", name="Name").fill(name)
    page.get_by_role("button", name="Save").click()
    drawer.get_by_text(name, exact=True).wait_for()


def _open_editor(page, editor):
    page.get_by_role("button", name="Metadata").last.click()
    editor.wait_for()


def _save_editor(page, editor):
    editor.get_by_role("button", name="Save").click()
    editor.wait_for(state="hidden")


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(f"/datasets/{DATASET}/documents")
        page.get_by_role("checkbox", name=DOC_A, exact=True).wait_for()

    # ---- the metadata fields of the knowledge base
    drawer = page.get_by_role("dialog", name="Metadata")
    with w.step("drawer:open"):
        page.get_by_role("button", name="Metadata").click()
        drawer.wait_for()
    w.shot("drawer")
    with w.step("built-in:enable"):
        drawer.get_by_role("switch", name="Built-in").click()
        drawer.get_by_role("switch", name="Built-in", checked=True).wait_for()
    with w.step("field:add-string"):
        _new_field(page, drawer, "String", "so_hieu")
    with w.step("field:add-number"):
        _new_field(page, drawer, "Number", "nam_ban_hanh")
    with w.step("field:add-time"):
        drawer.get_by_role("button", name="Add Metadata").click()
        page.get_by_role("radio", name="Time").click()
        page.get_by_role("textbox", name="Name").fill("ngay_hieu_luc")
        w.shot("new-field")
        page.get_by_role("button", name="Save").click()
        drawer.get_by_text("ngay_hieu_luc", exact=True).wait_for()
    rename = page.get_by_role("dialog", name="Rename")
    with w.step("field:rename"):
        drawer.get_by_role("button", name="Edit").nth(2).click()
        rename.get_by_role("textbox", name="Name").fill("hieu_luc")
        rename.get_by_role("button", name="Save").click()
        drawer.get_by_text("hieu_luc", exact=True).wait_for()
    confirm = page.get_by_role("alertdialog", name="Confirm to delete")
    with w.step("field:remove"):
        drawer.get_by_role("button", name="Remove").nth(2).click()
        confirm.wait_for()
        w.shot("remove-field")
        confirm.get_by_role("button", name="Confirm").click()
        drawer.get_by_text("hieu_luc", exact=True).wait_for(state="detached")
    w.shot("fields")
    with w.step("drawer:close"):
        drawer.get_by_role("button", name="Close").click()
        drawer.wait_for(state="hidden")

    # ---- edit the metadata of two documents at once
    editor = page.get_by_role("dialog", name="Edit Metadata")
    with w.step("bulk:select"):
        page.get_by_role("checkbox", name=DOC_A, exact=True).click()
        page.get_by_role("checkbox", name=DOC_B, exact=True).click()
        page.get_by_role("status").filter(has_text="2 documents selected").wait_for(state="attached")
    with w.step("batch:open"):
        _open_editor(page, editor)
    with w.step("batch:add-fields"):
        for name in ("so_hieu", "nam_ban_hanh"):
            editor.get_by_role("button", name="Add Metadata").click()
            page.get_by_role("option", name=f"{name} ").click()
            editor.get_by_role("button", name=f"Remove {name}").wait_for()
        editor.get_by_role("textbox", name="so_hieu").fill("GPLX-2026")
        editor.get_by_role("textbox", name="nam_ban_hanh").fill("2026")
        editor.get_by_role("checkbox", name="Apply to all selected documents").click()
        w.shot("batch-edit")
    with w.step("batch:save"):
        _save_editor(page, editor)
    with w.step("batch:change"):
        _open_editor(page, editor)
        editor.get_by_role("textbox", name="so_hieu").fill("GPLX-2026-01")
        _save_editor(page, editor)
    with w.step("batch:delete-field"):
        _open_editor(page, editor)
        editor.get_by_role("button", name="Delete so_hieu").click()
        editor.get_by_role("button", name="Reset so_hieu").wait_for()
        w.shot("batch-delete-field")
        _save_editor(page, editor)
    with w.step("batch:manage"):
        _open_editor(page, editor)
        editor.get_by_role("button", name="Add Metadata").click()
        page.get_by_role("button", name="Manage").click()
        drawer.wait_for()
        drawer.get_by_text("2 Values", exact=True).wait_for()
    with w.step("built-in:disable"):
        drawer.get_by_role("switch", name="Built-in").click()
        drawer.get_by_role("switch", name="Built-in", checked=False).wait_for()
