"""web-knowledge-pipeline-console: knowledge pipeline templates, knowledge bases made from a pipeline, and
converting an old knowledge base to a pipeline (spec-05c §9). The pipeline canvas itself is web-canvas-rag-pipeline.

The built-in templates use plugins the baseline does not have (no marketplace): every knowledge base made
from a template or a template's DSL opens its pipeline with the "Install Integration" dialog listing load
errors, which is closed. Seeded after signing in: the DSL of the built-in template "General Mode-ECO", read
from Dify and written to a temporary file for the import. Open the template page; preview a template and
use it; choose another template from its card; make a blank pipeline; import the DSL file (the URL tab is
only looked at); convert the baseline's spare knowledge base "dsx 1796216704" to a pipeline; open the
publish menu of its pipeline.
"""

import tempfile
from pathlib import Path

TEMPLATE_ECO = "9f5ea5a7-7796-49f3-9e9a-ae2d8e84cfa3"  # built-in "General Mode-ECO"
LEGACY = "57fb9d19-311e-40a4-90d0-bb0456960487"


def _card_button(page, title: str, button: str):
    card = page.get_by_text(title, exact=True).locator(
        f"xpath=ancestor::div[.//button[normalize-space()='{button}']][1]")
    card.hover()
    return card.get_by_role("button", name=button)


def _pipeline_opened(page, w, deps: bool = True):
    """A knowledge base made from a pipeline opens on its pipeline canvas; a template's plugins are missing."""
    w.wait_path("/datasets/*/pipeline")
    if deps:  # the dialog hides the canvas from the accessibility tree until it is closed
        install = page.get_by_role("dialog", name="Install Integration")
        install.wait_for()
        install.get_by_role("button", name="Install", disabled=True).wait_for()
    else:
        page.get_by_role("button", name="Input Field").first.wait_for()


def _close_deps(page):
    install = page.get_by_role("dialog", name="Install Integration")
    install.get_by_role("button", name="Close").click()
    install.wait_for(state="hidden")
    page.get_by_role("button", name="Input Field").first.wait_for()


def _templates(page, w):
    w.goto("/datasets/create-from-pipeline")
    page.get_by_text("Blank knowledge pipeline").wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    dsl = w.seed("GET", f"/console/api/rag/pipeline/templates/{TEMPLATE_ECO}?type=built-in")["export_data"]
    dsl_file = Path(tempfile.mkdtemp()) / "pipeline-gplx.yml"
    dsl_file.write_text(dsl)

    with w.step("list"):
        w.goto("/datasets")
        page.get_by_role("button", name="Create", exact=True).wait_for()
    with w.step("templates:open"):
        page.get_by_role("button", name="Create", exact=True).click()
        page.get_by_role("menuitem", name="Build a custom knowledge base").click()
        w.wait_path("/datasets/create-from-pipeline")
        page.get_by_text("Blank knowledge pipeline").wait_for()
    w.shot("templates", full_page=True)

    # ---- a built-in template
    details = page.get_by_role("dialog", name="General Mode-ECO")
    with w.step("template:details"):
        _card_button(page, "General Mode-ECO", "Details").click()
        details.get_by_role("button", name="Use this Knowledge Pipeline").wait_for()
    w.shot("template-details")
    with w.step("template:use", timeout=60):
        details.get_by_role("button", name="Use this Knowledge Pipeline").click()
        _pipeline_opened(page, w)
    w.shot("install-integration")
    with w.step("deps:close"):
        _close_deps(page)
    with w.step("templates:again"):
        _templates(page, w)
    with w.step("template:choose", timeout=60):
        _card_button(page, "Parent-child-HQ", "Choose").click()
        _pipeline_opened(page, w)
        _close_deps(page)

    # ---- a blank pipeline
    with w.step("blank:templates"):
        _templates(page, w)
    with w.step("blank", timeout=60):
        page.get_by_text("Blank knowledge pipeline").click()
        _pipeline_opened(page, w, deps=False)
    w.shot("blank-pipeline")

    # ---- import a DSL file
    importer = page.get_by_role("dialog", name="Import from DSL")
    with w.step("import:templates"):
        _templates(page, w)
    with w.step("import:open"):
        page.get_by_role("button", name="Import from a DSL file").click()
        importer.wait_for()
    with w.step("import:url-tab"):
        importer.get_by_role("tab", name="From URL").click()
        w.shot("import-url")
        importer.get_by_role("tab", name="From DSL file").click()
        importer.get_by_role("button", name="Browse").wait_for()
    with w.step("import", timeout=60):
        with page.expect_file_chooser() as chooser:
            importer.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(dsl_file))
        importer.get_by_role("button", name="Import").click()
        _pipeline_opened(page, w)
        _close_deps(page)

    # ---- convert an old knowledge base
    confirm = page.get_by_role("alertdialog", name="Confirmation")
    with w.step("convert:open"):
        w.goto(f"/datasets/{LEGACY}/pipeline")
        page.get_by_role("button", name="Convert").wait_for()
    w.shot("convert")
    with w.step("convert:confirm-open"):
        page.get_by_role("button", name="Convert").click()
        confirm.wait_for()
    with w.step("convert", timeout=60):
        confirm.get_by_role("button", name="Confirm").click()
        page.get_by_role("button", name="Input Field").first.wait_for(timeout=60_000)
        page.get_by_text("Published", exact=False).first.wait_for()
    w.shot("converted")
    with w.step("publish:menu"):
        page.get_by_role("button", name="Publish", exact=True).click()
        page.get_by_role("button", name="Publish as a Knowledge Pipeline").wait_for()
    w.shot("publish-menu")
