"""web-knowledge-create: the knowledge creation wizard (spec-05c §2).

Step 1: the Notion and website sources are not connected in the baseline (their states only); upload three
small GPLX files, remove one, preview a file. Step 2: general chunking with a shorter chunk length and the
URL/e-mail rule, preview, preview the other file; parent-child chunking, preview; hybrid retrieval with
top K 5 and a score threshold. Save & process; step 3 polls the indexing until both files are embedded
(the embedding model answers through the model proxy); open the documents. Then create an empty
knowledge base.
"""

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "fixtures" / "docs"
FILES = ["tt12-dieu-1-3-19-20.txt", "luat36-dieu-57.md", "hang-gplx.csv"]


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("list"):
        w.goto("/datasets")
        page.get_by_role("button", name="Create").wait_for()
    with w.step("open"):
        page.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Create a ready-to-use knowledge base").click()
        w.wait_path("/datasets/create")
        page.get_by_role("button", name="Browse").wait_for()

    # ---- step 1: data source
    with w.step("source:notion"):
        page.get_by_role("radio", name="Sync from Notion").click()
        page.get_by_role("button", name="Go to connect").wait_for()
    w.shot("source-notion")
    with w.step("source:website"):
        page.get_by_role("radio", name="Sync from website").click()
        page.get_by_role("radiogroup", name="Select a provider").wait_for()
    w.shot("source-website")
    with w.step("source:file"):
        page.get_by_role("radio", name="Import from file").click()
        page.get_by_role("button", name="Browse").wait_for()
    with w.step("upload"):
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Browse").click()
        chooser.value.set_files([str(DOCS / name) for name in FILES])
        for name in FILES:
            page.get_by_role("button", name=f"Remove {name}").wait_for()
        page.get_by_role("status").filter(has_text=f"{FILES[-1]}: Upload complete").wait_for(timeout=60_000)
    with w.step("upload:remove"):
        page.get_by_role("button", name=f"Remove {FILES[2]}").click()
        page.get_by_role("button", name=f"Remove {FILES[2]}").wait_for(state="detached")
    w.shot("uploaded")
    preview = page.get_by_role("region", name="File Preview")
    with w.step("file-preview"):
        page.get_by_role("button", name=f"File Preview {FILES[1]}").click()
        preview.get_by_role("status").filter(has_text="Success").wait_for()
    w.shot("file-preview")
    with w.step("file-preview:close"):
        preview.get_by_role("button", name="Close").click()
        preview.wait_for(state="hidden")

    # ---- step 2: document processing
    with w.step("next"):
        page.get_by_role("button", name="Next").click()
        page.get_by_role("heading", name="Chunk Settings").wait_for()
        page.get_by_role("button", name="Save & Process").wait_for()
    with w.step("chunk:general-preview"):
        page.get_by_role("textbox", name="Maximum chunk length").fill("500")
        page.get_by_role("checkbox", name="Delete all URLs and email addresses").click()
        page.get_by_role("button", name="Preview Chunk").click()
        page.get_by_text(re.compile(r"^\d+ Estimated chunks$")).wait_for()
        page.get_by_text("Chunk-1", exact=False).first.wait_for()
    w.shot("chunk-general", full_page=True)
    with w.step("chunk:preview-other"):
        page.get_by_role("button", name=FILES[0]).click()
        page.get_by_role("button", name=FILES[1]).last.click()
        page.get_by_text("Luật Trật tự, an toàn giao thông đường bộ 2024").first.wait_for()
    with w.step("chunk:parent-child"):
        page.get_by_role("radio", name=re.compile("^Parent-child")).click()
        page.get_by_role("radiogroup", name="Parent-chunk for Context").wait_for()
    with w.step("chunk:parent-child-preview"):
        page.get_by_role("button", name="Preview Chunk").click()
        page.get_by_text(re.compile(r"^C-1")).first.wait_for()
    w.shot("chunk-parent-child", full_page=True)
    with w.step("retrieval:hybrid"):
        page.get_by_role("radio", name=re.compile("^Hybrid Search")).click()
        page.get_by_role("textbox", name="Top K").fill("5")
        page.get_by_role("switch", name="Score Threshold").click()
    w.shot("retrieval-hybrid", full_page=True)

    # ---- step 3: execute and finish
    with w.step("process", timeout=180):
        page.get_by_role("button", name="Save & Process").click()
        page.get_by_role("heading", name=re.compile("Knowledge created")).wait_for()
        page.get_by_role("status").filter(has_text=re.compile("^Embedding completed$")).wait_for(timeout=180_000)
    w.shot("created")
    with w.step("go-to-documents"):
        page.get_by_role("link", name="Go to document").click()
        w.wait_path("/datasets/*/documents")
        page.get_by_role("heading", name="Documents").wait_for()

    # ---- an empty knowledge base
    empty = page.get_by_role("dialog", name="Create an empty Knowledge")
    with w.step("empty:open"):
        w.goto("/datasets/create")
        page.get_by_role("button", name="I want to create an empty Knowledge").click()
        empty.wait_for()
    w.shot("empty")
    with w.step("empty:create"):
        empty.get_by_role("textbox", name="Knowledge name").fill("Kho trống HCC")
        empty.get_by_role("button", name="Create").click()
        w.wait_path("/datasets/*/documents")
        page.get_by_text("There is no documentation yet").wait_for()
