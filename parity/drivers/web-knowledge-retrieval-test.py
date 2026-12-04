"""web-knowledge-retrieval-test: the retrieval test page of a knowledge base (spec-05c §5).

Knowledge base: "GPLX (parity, model-proxy)" of the baseline (parent-child, hybrid search with a rerank
model; its records hold the queries of earlier tests). A query over 200 characters is refused on the page.
Test a query with the knowledge base's own setting, open a retrieved chunk; change the test's setting to
full-text search with top K 3 and test again; change it to hybrid search with weighted scores and test
again (the setting of the test is not saved to the knowledge base). Reuse a query from the records, sort
the records by time, open the next page of records.
"""

import re

DATASET = "cc058ac4-afed-4ae0-85b2-e0704d190ae0"
QUERY = "Hạng A1 được lái xe gì?"
EARLIER = "Hồ sơ đổi giấy phép lái xe gồm những gì?"


def _test(page, runs: int):
    """Run the test; the records reload and show the query once more."""
    page.get_by_role("button", name="Test", exact=True).click()
    page.get_by_role("heading", name=re.compile(r"^\d+ Retrieved Chunks$")).wait_for()
    page.get_by_role("cell", name=QUERY, exact=True).nth(runs - 1).wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    source = page.get_by_role("textbox", name="Source text")
    with w.step("open"):
        w.goto(f"/datasets/{DATASET}/hitTesting")
        page.get_by_role("heading", name="Records").wait_for()
        page.get_by_role("cell", name=EARLIER, exact=True).wait_for()
    w.shot("page")
    with w.step("query:too-long"):
        source.fill("Hạng A1 " * 30)
        page.get_by_role("alert").filter(has_text="Up to 200 characters.").wait_for()
    with w.step("test:default", timeout=60):
        source.fill(QUERY)
        _test(page, 1)
    w.shot("result")
    detail = page.get_by_role("dialog", name="Chunk Detail")
    with w.step("result:detail"):
        page.get_by_text(re.compile(r"^Parent-Chunk-\d+")).first.click()
        detail.wait_for()
    w.shot("chunk-detail")
    with w.step("result:detail-close"):
        detail.get_by_role("button", name="Close").click()
        detail.wait_for(state="hidden")

    setting = page.get_by_role("dialog", name="Retrieval Setting")
    with w.step("setting:open"):
        page.get_by_role("button", name="Hybrid Search").click()
        setting.get_by_role("button", name="Save").wait_for()
    w.shot("setting")
    with w.step("setting:full-text"):
        setting.get_by_role("radio", name=re.compile("^Full-Text Search")).click()
        setting.get_by_role("textbox", name="Top K").fill("3")
        setting.get_by_role("button", name="Save").click()
        page.get_by_role("button", name="Full-Text Search").wait_for()
    with w.step("test:full-text", timeout=60):
        _test(page, 2)
    with w.step("setting:weighted"):
        page.get_by_role("button", name="Full-Text Search").click()
        setting.get_by_role("radio", name=re.compile("^Hybrid Search")).click()
        setting.get_by_role("radio", name=re.compile("^Weighted Score")).click()
        setting.get_by_role("slider", name="Semantic").wait_for()
        w.shot("setting-weighted")
        setting.get_by_role("button", name="Save").click()
        page.get_by_role("button", name="Hybrid Search").wait_for()
    with w.step("test:weighted", timeout=60):
        _test(page, 3)

    with w.step("records:reuse"):
        page.get_by_role("cell", name=EARLIER, exact=True).click()
        page.get_by_role("textbox", name="Source text").filter(has_text=EARLIER).wait_for()
    with w.step("records:sort"):
        page.get_by_role("button", name="Time", exact=True).click()
    with w.step("records:next"):
        page.get_by_role("button", name="Next page").click()
        page.get_by_role("button", name="Page 2, current page").wait_for()
