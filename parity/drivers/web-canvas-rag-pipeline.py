"""web-canvas-rag-pipeline: the canvas of a knowledge pipeline (spec-05f §10).

A knowledge base made from the built-in template "General Mode-ECO" (its File source only) opens on its pipeline canvas:
the user input fields (a field of the File source), the File data source and the Knowledge Base node, a test run (upload a file, the processing parameters, process: chunk preview, details, tracing) and
publishing the pipeline.

Prepared after signing in (not recorded): the template's chunker and extractor plugins (general_chunker 0.0.16,
dify_extractor 0.1.5 from HCC/plugin-packages; the baseline has none) and the knowledge base made from the template
(`POST /rag/pipeline/dataset`) without the template's online sources (Notion, Google Drive, Jina Reader, Firecrawl:
plugins the baseline does not have, which the checklist reports and which block publishing). The Dify Extractor cannot read the uploaded file (Dify's FILES_URL is empty in the
recorded configuration), so the preview's chunk is its error text: the same on every run.
"""

import re
import tempfile
from pathlib import Path

import yaml

from paritylib import webcanvas as cv
from paritylib import webseed

TEMPLATE_ECO = "9f5ea5a7-7796-49f3-9e9a-ae2d8e84cfa3"  # built-in "General Mode-ECO"
PACKAGES = ("langgenius-general_chunker_0.0.16.signed.difypkg", "langgenius-dify_extractor_0.1.5.signed.difypkg")
DOCUMENT = "Hồ sơ đổi giấy phép lái xe gồm đơn đề nghị, giấy khám sức khỏe và bản sao giấy phép lái xe cũ.\n\n" \
           "Lệ phí đổi giấy phép lái xe là 135.000 đồng.\n"


def _local_file_only(dsl: str) -> str:
    """The template without its online sources (their plugins are missing: the checklist would block publishing):
    their nodes, edges, pipeline variables and the aggregators' references to them."""
    data = yaml.safe_load(dsl)
    graph = data["workflow"]["graph"]
    gone = {n["id"] for n in graph["nodes"]
            if n["data"].get("type") == "datasource" and n["data"].get("plugin_id") != "langgenius/file"}
    graph["nodes"] = [n for n in graph["nodes"] if n["id"] not in gone]
    graph["edges"] = [e for e in graph["edges"] if e["source"] not in gone and e["target"] not in gone]
    for node in graph["nodes"]:
        if node["data"].get("type") == "variable-aggregator":
            node["data"]["variables"] = [v for v in node["data"].get("variables", []) if v[0] not in gone]
    variables = data["workflow"].get("rag_pipeline_variables") or []
    data["workflow"]["rag_pipeline_variables"] = [v for v in variables if v.get("belong_to_node_id") not in gone]
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _run_panel(w):
    """The pipeline's test run panel (titled "Test Run"; its controls are unique on the page)."""
    return w.page.locator("main")


def run(w, ctx):
    page = w.page
    w.login()
    for package in PACKAGES:
        webseed.install_package(w, package)
    dsl = w.seed("GET", f"/console/api/rag/pipeline/templates/{TEMPLATE_ECO}?type=built-in")["export_data"]
    dataset_id = w.seed("POST", "/console/api/rag/pipeline/dataset",
                        json={"yaml_content": _local_file_only(dsl)})["dataset_id"]
    document = Path(tempfile.mkdtemp()) / "ho-so.txt"
    document.write_text(DOCUMENT)

    with w.step("open"):
        w.goto(f"/datasets/{dataset_id}/pipeline")
        cv.node(w, "Knowledge Base").wait_for()
        page.get_by_text("This pipeline has not yet been published").wait_for()
    w.shot("pipeline")
    with w.step("notice:close"):
        page.get_by_text("This pipeline has not yet been published").locator(
            "xpath=following::button[@aria-label='Close'][1]").click()

    # ---- user input fields of the pipeline
    with w.step("inputs:open"):
        page.get_by_role("button", name="Input Field", exact=True).click()
        page.get_by_text("User Input Fields", exact=True).wait_for()
    w.shot("input-fields")
    with cv.edit(w, "inputs:add"):
        page.get_by_text("File", exact=True).first.locator("xpath=../..").locator("xpath=following-sibling::button[1]").click()
        # the "Add Input Field" form opens beside the list (a panel, not a dialog)
        page.get_by_role("textbox", name="Variable Name").fill("ghi_chu")
        page.get_by_role("textbox", name="Display Name").fill("Ghi chú")
        page.get_by_role("textbox", name="Max Length").fill("256")
        w.shot("input-field-add")
        page.get_by_role("button", name="Submit").click()
        page.get_by_role("textbox", name="Variable Name").wait_for(state="detached")
    with w.step("inputs:close"):
        page.get_by_text("User Input Fields", exact=True).locator("xpath=following::button[@aria-label='Close'][1]").click()

    # ---- data sources and the knowledge base node
    with w.step("source:open"):
        cv.node(w, "File").click()
        cv.panel(w, "File").wait_for()
    w.shot("file-source")
    with w.step("source:close"):
        cv.close_panel(w)
    with w.step("kb:open"):
        cv.node(w, "Knowledge Base").click()
        cv.panel(w, "Knowledge Base").wait_for()
    w.shot("knowledge-base")
    with cv.edit(w, "kb:top-k"):
        cv.settings(w, "Knowledge Base").get_by_role("textbox", name="Top K").fill("3")
    with w.step("kb:close"):
        cv.close_panel(w)

    # ---- a test run with one uploaded file
    with w.step("run:open"):
        page.get_by_role("button", name=re.compile("^Test Run")).click()
        _run_panel(w).get_by_role("button", name="Browse").wait_for()
    w.shot("run-source")
    with w.step("run:upload"):
        with page.expect_file_chooser() as chooser:
            _run_panel(w).get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(document))
        _run_panel(w).get_by_text("ho-so.txt").wait_for()
    with w.step("run:next"):
        _run_panel(w).get_by_role("button", name="Next").click()
        _run_panel(w).get_by_role("button", name="Process", exact=True).wait_for()
    w.shot("run-processing")
    with w.step("run:process", timeout=120):
        # the field added above (required) comes first among the processing parameters
        _run_panel(w).get_by_text("Delete all URLs and email addresses.").wait_for()
        page.locator('xpath=//*[contains(normalize-space(.), "Ghi chú") and not(*)]/following::input[1]').fill("Hồ sơ thử")
        _run_panel(w).get_by_role("button", name="Process", exact=True).click()
        _run_panel(w).get_by_text("Chunk-01").wait_for(timeout=120_000)
    w.shot("run-result")
    with w.step("run:detail"):
        _run_panel(w).get_by_role("tab", name="DETAIL").click()
        _run_panel(w).get_by_text("METADATA").first.wait_for()
    with w.step("run:tracing"):
        _run_panel(w).get_by_role("tab", name="TRACING").click()
    w.shot("run-tracing")
    with w.step("run:close"):
        page.get_by_text("Test Run", exact=True).locator("xpath=following::button[@aria-label='Close'][1]").click()

    # ---- publish the pipeline
    with w.step("publish:menu"):
        page.get_by_role("button", name="Publish", exact=True).click()
        page.get_by_role("button", name=re.compile("^Publish Update")).wait_for()
    w.shot("publish-menu")
    with w.step("publish"):
        page.get_by_role("button", name=re.compile("^Publish Update")).click()
        confirm = page.get_by_role("alertdialog")
        page.wait_for_timeout(800)
        if confirm.count():
            w.shot("publish-confirm", locator=confirm)
            confirm.get_by_role("button", name=re.compile("^(Confirm|Publish)$")).click()
        w.wait_request("POST", "*/workflows/publish")
        page.get_by_text("Latest Published", exact=False).first.wait_for()  # the menu stays open, its links enabled
    w.shot("published")
    with w.step("publish:close"):
        page.keyboard.press("Escape")
