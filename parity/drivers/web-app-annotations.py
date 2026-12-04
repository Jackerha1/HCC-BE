"""web-app-annotations: an app's annotation replies (spec-05b §4).

Add, search, view and edit an annotation (question and answer, hit history), turn annotation reply on
(score threshold and embedding model; the backend embeds in a job the page polls), change its setup,
bulk import from CSV, bulk export as CSV and JSONL, remove one, delete the selected ones, delete all,
turn annotation reply off. App: the baseline chatflow "Trợ lý Hành chính công".
"""

import tempfile
from pathlib import Path

APP = "30b9e1c9-6d24-4d4b-8c34-b72f5585dbd6"
FIRST_Q = "Thủ tục cấp đổi GPLX cần gì?"
IMPORTED = [("Lệ phí cấp đổi GPLX là bao nhiêu?", "Theo biểu phí hiện hành."),
            ("Cấp đổi GPLX mất bao lâu?", "Không quá 5 ngày làm việc."),
            ("Nộp hồ sơ GPLX ở đâu?", "Tại Sở Xây dựng hoặc cổng dịch vụ công.")]


def _alert(page, name: str, button: str):
    page.get_by_role("alertdialog", name=name).get_by_role("button", name=button, exact=True).click()


def _more(page, item: str):
    page.get_by_role("main").get_by_role("button", name="More", exact=True).click()
    page.get_by_role("menuitem", name=item).click()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("open"):
        w.goto(f"/app/{APP}/annotations")
        page.get_by_role("heading", name="Annotations", level=1).wait_for()
    w.shot("annotations-empty")

    # ---- add, search
    with w.step("add:open"):
        page.get_by_role("button", name="Add Annotation").click()
        page.get_by_role("dialog", name="Add Annotation Reply").wait_for()
    w.shot("add")
    with w.step("add"):
        dialog = page.get_by_role("dialog", name="Add Annotation Reply")
        dialog.get_by_role("textbox", name="Question").fill(FIRST_Q)
        dialog.get_by_role("textbox", name="Answer").fill("Đơn đề nghị và GPLX cũ.")
        dialog.get_by_role("button", name="Add", exact=True).click()
        page.get_by_role("button", name=FIRST_Q).wait_for()
    with w.step("search"):
        page.get_by_role("searchbox", name="Search").fill("GPLX")
        page.wait_for_timeout(800)
    with w.step("search:clear"):
        page.get_by_role("searchbox", name="Search").fill("")
        page.wait_for_timeout(800)

    # ---- one annotation: edit the question and the answer, hit history
    with w.step("detail:open"):
        page.get_by_role("button", name="Edit annotation").first.click()
        page.get_by_role("dialog", name="Annotation Reply").wait_for()
    w.shot("detail")
    detail = page.get_by_role("dialog", name="Annotation Reply")
    with w.step("detail:edit-query"):
        detail.get_by_role("region", name="User Query").get_by_role("button", name="Edit").click()
        detail.get_by_role("textbox").first.fill("Thủ tục cấp đổi giấy phép lái xe cần gì?")
        detail.get_by_role("button", name="Save").click()
        page.wait_for_timeout(500)
    with w.step("detail:edit-answer"):
        detail.get_by_role("tabpanel").get_by_role("region").nth(1).get_by_role("button", name="Edit").click()
        detail.get_by_role("textbox", name="Your Answer").fill("Đơn đề nghị, GPLX cũ và giấy khám sức khỏe.")
        detail.get_by_role("button", name="Save").click()
        page.wait_for_timeout(500)
    with w.step("detail:hit-history"):
        detail.get_by_role("tab", name="Hit History").click()
        detail.get_by_role("tabpanel", name="Hit History").wait_for()
    with w.step("detail:close"):
        detail.get_by_role("button", name="Close").click()
        detail.wait_for(state="detached")

    # ---- annotation reply: on, setup
    with w.step("reply:enable-open"):
        page.get_by_role("main").get_by_role("switch").click()
        page.get_by_role("dialog", name="Annotation Reply Initial Setup").wait_for()
    w.shot("reply-initial-setup")
    with w.step("reply:model-pick"):
        # A page loaded fresh shows no embedding model here even with a workspace default; Save asks for one.
        dialog = page.get_by_role("dialog", name="Annotation Reply Initial Setup")
        dialog.get_by_role("button", name="Configure model").click()
        picker = page.get_by_role("dialog", name="Configure model")
        picker.get_by_role("region", name="OpenRouter").get_by_role("button", name="baai/bge-m3").click()
        picker.wait_for(state="detached")
    with w.step("reply:enable"):
        dialog.get_by_role("button", name="Save & Enable").click()
        page.get_by_role("button", name="Annotation Reply Setup").wait_for(timeout=60_000)
    with w.step("reply:setup-open"):
        page.get_by_role("button", name="Annotation Reply Setup").click()
        page.get_by_role("dialog", name="Annotation Reply Setup").wait_for()
    with w.step("reply:setup-save"):
        dialog = page.get_by_role("dialog", name="Annotation Reply Setup")
        dialog.get_by_role("slider", name="Score Threshold").focus()
        for _ in range(5):
            page.keyboard.press("ArrowLeft")  # 0.90 -> 0.85
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="detached")

    # ---- bulk import, bulk export
    csv = Path(tempfile.mkdtemp()) / "annotations.csv"
    csv.write_text("question,answer\n" + "".join(f'"{q}","{a}"\n' for q, a in IMPORTED), encoding="utf-8")
    with w.step("import:open"):
        _more(page, "Bulk Import")
        page.get_by_role("dialog", name="Bulk Import").wait_for()
    with w.step("import:run"):
        dialog = page.get_by_role("dialog", name="Bulk Import")
        with page.expect_file_chooser() as chooser:
            dialog.get_by_text("browse", exact=True).click()
        chooser.value.set_files(str(csv))
        dialog.get_by_role("button", name="Run Batch").click()
        page.get_by_role("button", name=IMPORTED[-1][0]).wait_for(timeout=90_000)
    w.shot("after-import")
    for kind in ("CSV", "JSONL"):
        with w.step(f"export:{kind.lower()}"):
            with page.expect_download():
                page.get_by_role("main").get_by_role("button", name="More", exact=True).click()
                page.get_by_role("menuitem", name="Bulk Export").hover()
                page.get_by_role("menuitem", name=kind, exact=True).click()
            page.keyboard.press("Escape")

    # ---- delete: one row, the selected rows, all
    with w.step("remove"):
        page.get_by_role("row").filter(has_text=IMPORTED[0][0]).get_by_role("button", name="Remove").click()
        _alert(page, "Delete this annotation ?", "Confirm")
        page.get_by_role("button", name=IMPORTED[0][0]).wait_for(state="detached")
    with w.step("delete-selected"):
        page.get_by_role("checkbox", name=IMPORTED[1][0]).click()
        page.get_by_role("main").get_by_role("button", name="Delete", exact=True).click()
        _alert(page, "Are you sure Delete?", "Delete")
        page.get_by_role("button", name=IMPORTED[1][0]).wait_for(state="detached")
    with w.step("delete-all"):
        _more(page, "Delete All")
        page.get_by_role("alertdialog").get_by_role("button").last.click()
        page.get_by_role("button", name=IMPORTED[2][0]).wait_for(state="detached")

    with w.step("reply:disable"):
        page.get_by_role("main").get_by_role("switch").click()
        page.get_by_role("button", name="Annotation Reply Setup").wait_for(state="detached", timeout=60_000)
