"""web-skills: the workspace Skill library and the skill editor (spec-05e §3).

Prepared after signing in (not recorded): the model-proxy's scripted model (webseed.agent_model), which also answers
as the Skill Authoring assistant with one fixed SKILL.md draft (model-proxy SKILL_ANSWER), and a published agent
that later adds the skill from the library.

Skill editor: create a skill; the Skill Builder (model picked, one message, its draft applied to the description;
restart, close); files (new folder, new file, typed content, a reference to the file typed with "/", metadata, the
source view, rename, upload with its review dialog, cut and paste into a folder, copy, paste, delete); a tag; publish
twice; the version history (name a version, view it, restore it, delete it); rename the skill and edit its name
field. The agent adds the published skill from the library. Library: duplicate, export, delete, import the exported
package, tag filter, search, tags on a card, the delete warning of a skill an agent uses.
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

MODEL_LABEL = webseed.AGENT_MODEL_LABEL
AGENT = "Trợ lý tra cứu"
SCENARIO = "Kỹ năng tra cứu hồ sơ cấp đổi giấy phép lái xe"
REPLY = "Đã soạn SKILL.md"  # the scripted Skill Authoring answer (model-proxy SKILL_ANSWER)
DESCRIPTION = "Tra cứu hồ sơ và lệ phí cấp đổi giấy phép lái xe."
DISPLAY, RENAMED = "Tra cứu GPLX", "Tra cứu giấy phép lái xe"
UPLOAD = "mau-don.md"
BODY_PLACEHOLDER = "Write instructions for the agent. Type / to reference files."


def _files(folder: Path) -> Path:
    doc = folder / UPLOAD
    doc.write_text("# Mẫu đơn\n\nĐơn đề nghị cấp đổi GPLX (mẫu số 01).\n", encoding="utf-8")
    return doc


SKILL_PATH = r"/skills/[0-9a-f-]{36}$"  # the skill itself (metadata: name, tags)


def _saved(page, action, method: str = "PATCH", path: str = r"/files$"):
    """Run an edit and wait for the save it causes (the draft's files by default)."""
    with page.expect_response(lambda r: r.request.method == method and re.search(path, r.url.split("?")[0]),
                              timeout=30_000):
        action()


def _enter(box, value: str):
    """Type a value into a field and commit it with Enter on that field."""
    box.fill(value)
    box.press("Enter")


def _focus(page, editor):
    """Click into a file's editor and wait until it holds the focus (it takes it a moment after the click, and keys sent
    before that go to the file tree's button)."""
    editor.click()
    page.wait_for_function("label => document.activeElement?.getAttribute('aria-label') === label", arg=BODY_PLACEHOLDER)
    page.keyboard.press("Meta+ArrowDown")
    page.keyboard.press("End")


def _tree(page):
    return page.get_by_role("main").get_by_role("region", name=re.compile(r"^\d+ files?$"))


def _row_menu(page, name: str, item):
    """A file tree row's More menu shows while the pointer is on the row."""
    row = _tree(page).get_by_role("button", name=name, exact=True).first
    row.hover()
    row.locator("xpath=..").get_by_role("button", name="More").click()
    page.get_by_role("menuitem", name=item).click()


def _skill_menu(page, item: str):
    page.get_by_role("button", name=re.compile("^More actions for")).first.click()
    page.get_by_role("menuitem", name=item).click()


def run(w, ctx):
    page = w.page
    w.login()
    webseed.agent_model(w)
    agent = webseed.published_agent(w, AGENT, "Tra cứu GPLX", "Bạn là trợ lý tra cứu thủ tục hành chính.")
    folder = Path(tempfile.mkdtemp())
    doc = _files(folder)
    _create_and_build(page, w)
    _files_tree(page, w, doc)
    _publish_and_versions(page, w)
    _identity(page, w, doc)
    _agent_library(page, w, agent)
    _library(page, w, folder)


def _create_and_build(page, w):
    main = page.get_by_role("main")
    with w.step("list:open"):
        w.goto("/skills")
        main.get_by_role("heading", name="No skills yet").wait_for()
    w.shot("skills-empty")
    builder = page.get_by_role("region", name="Skill Builder")
    with w.step("create"):
        main.get_by_role("button", name="Create", exact=True).click()
        w.wait_path("/skills/*")
        builder.get_by_role("textbox", name="Describe the scenario...").wait_for()
    w.shot("editor-new")
    models = page.get_by_role("dialog", name="Configure model")
    with w.step("builder:model"):
        builder.get_by_role("button", name="Auto Router").click()
        models.get_by_role("searchbox", name="Search model").fill("agent")
        models.get_by_role("button", name=MODEL_LABEL).click()
        builder.get_by_role("button", name=MODEL_LABEL).wait_for()
    with w.step("builder:send", timeout=120):
        builder.get_by_role("textbox", name="Describe the scenario...").fill(SCENARIO)
        builder.get_by_role("button", name="Send message").click()
        builder.get_by_text(REPLY).wait_for(timeout=90_000)
        page.get_by_role("textbox", name="description value").get_by_text(DESCRIPTION).wait_for()
    w.shot("builder")
    with w.step("builder:restart"):
        builder.get_by_role("button", name="Restart builder").click()
        builder.get_by_text(REPLY).wait_for(state="detached")
    with w.step("builder:close"):
        builder.get_by_role("button", name="Close Skill Builder").click()
        builder.wait_for(state="hidden")


def _files_tree(page, w, doc: Path):
    main = page.get_by_role("main")
    add = main.get_by_role("button", name="Add", exact=True)
    with w.step("folder:new"):
        add.click()
        page.get_by_role("menuitem", name="New folder...").click()
        _saved(page, lambda: _enter(main.get_by_role("textbox", name="New folder"), "references"))
        main.get_by_role("button", name="references", exact=True).wait_for()
    body = page.get_by_role("textbox", name=BODY_PLACEHOLDER)
    with w.step("file:new"):
        add.click()
        page.get_by_role("menuitem", name="New file...").click()
        _saved(page, lambda: _enter(main.get_by_role("textbox", name="New file"), "references/le-phi.md"))
        page.get_by_role("button", name="Close references/le-phi.md").wait_for()
    with w.step("file:edit"):
        _saved(page, lambda: (_focus(page, body), page.keyboard.insert_text("Lệ phí cấp đổi GPLX: 135.000 đồng.")))
    skill_tab = page.get_by_role("button", name="SKILL.md", exact=True).last
    with w.step("body:edit"):
        skill_tab.click()
        page.get_by_role("textbox", name="description value").wait_for()
        _saved(page, lambda: (_focus(page, body), page.keyboard.insert_text("Hỏi tỉnh của người dùng. Xem lệ phí ở ")))
    with w.step("body:reference"):
        def reference():
            _focus(page, body)
            page.keyboard.type("/")
            page.get_by_text("Reference files").wait_for()
            page.keyboard.press("Enter")
            page.get_by_text("le-phi.md", exact=True).last.wait_for()
            page.keyboard.press("Enter")
        _saved(page, reference)
        body.get_by_role("button", name="le-phi.md").wait_for()
    with w.step("metadata:add"):
        main.get_by_role("button", name="Add metadata").click()
        main.get_by_role("textbox", name="name", exact=True).fill("linh-vuc")
        _saved(page, lambda: _enter(main.get_by_role("textbox", name="value", exact=True), "giao-thong"))
        main.get_by_role("button", name="Remove linh-vuc").wait_for()
    with w.step("view:source"):
        page.get_by_role("radio", name="Source editor").click()
        page.get_by_role("textbox", name="Source editor").wait_for()
    w.shot("source")
    with w.step("view:preview"):
        page.get_by_role("radio", name="Live preview").click()
        body.wait_for()
    tags = page.get_by_role("combobox", name="Add tag")
    with w.step("tag:create"):
        tags.click()
        page.get_by_role("combobox", name="Type to search or create").fill("GPLX")
        page.get_by_role("option", name="Create 'GPLX'").click()
        page.get_by_role("option", name="GPLX", exact=True).wait_for()
        _saved(page, lambda: page.keyboard.press("Escape"), path=SKILL_PATH)


def _publish_and_versions(page, w):
    body = page.get_by_role("textbox", name=BODY_PLACEHOLDER)
    with w.step("publish"):
        _saved(page, lambda: page.get_by_role("button", name="Publish", exact=True).click(), "POST", "/publish$")
        page.get_by_role("dialog", name="Skill published.").wait_for()
    w.shot("published")
    with w.step("file:edit-2"):
        _tree(page).get_by_role("button", name="le-phi.md", exact=True).click()
        page.get_by_role("button", name="Close references/le-phi.md").wait_for()
        _saved(page, lambda: (_focus(page, body), page.keyboard.insert_text(" Nộp tại Sở GTVT.")))
    with w.step("publish:update"):
        _saved(page, lambda: page.get_by_role("button", name="Publish update").click(), "POST", "/publish$")
        page.get_by_role("status", name=re.compile("^Up to date")).wait_for()
    versions = page.get_by_role("region", name="Versions")
    with w.step("versions:open"):
        page.get_by_role("button", name="Open version history").click()
        versions.get_by_role("button", name=re.compile("^#2 Latest")).wait_for()
    named = page.get_by_role("dialog", name="Name this version")
    with w.step("versions:name"):
        row = versions.get_by_role("listitem").filter(has=page.get_by_role("button", name=re.compile("^#1 ")))
        row.hover()
        row.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name="Name this version").click()
        named.get_by_role("textbox", name="Title").fill("Bản đầu")
        named.get_by_role("textbox", name="Release notes").fill("Hồ sơ cơ bản")
        named.get_by_role("button", name="Publish").click()
        versions.get_by_role("button", name=re.compile("^Bản đầu")).wait_for()
    with w.step("versions:view"):
        versions.get_by_role("button", name=re.compile("^Bản đầu")).click()
        page.get_by_text("View only").wait_for()
    w.shot("versions")
    restore = page.get_by_role("alertdialog", name="Restore this version?")
    with w.step("versions:restore"):
        page.get_by_role("button", name="Restore", exact=True).click()
        restore.get_by_role("button", name="Restore").click()
        page.get_by_role("status", name=re.compile("^Unpublished changes")).wait_for()
    remove = page.get_by_role("alertdialog", name="Delete this version?")
    with w.step("versions:delete"):
        page.get_by_role("button", name="Open version history").click()
        row = versions.get_by_role("listitem").filter(has_text="Bản đầu")
        row.hover()
        row.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name="Delete").click()
        remove.get_by_role("button", name="Delete").click()
        versions.get_by_role("button", name=re.compile("^Bản đầu")).wait_for(state="detached")
    with w.step("versions:close"):
        versions.get_by_role("button", name="Close versions").click()
        versions.wait_for(state="detached")


def _identity(page, w, doc: Path):
    main = page.get_by_role("main")
    with w.step("file:rename"):
        _row_menu(page, "le-phi.md", "Rename...")
        box = _tree(page).get_by_role("textbox")  # the row being renamed
        _saved(page, lambda: _enter(box, "le-phi-gplx.md"))
        _tree(page).get_by_role("button", name="le-phi-gplx.md", exact=True).wait_for()
    review = page.get_by_role("dialog", name="Review before uploading")
    with w.step("upload:check"):
        main.get_by_role("button", name="Add", exact=True).click()
        with page.expect_file_chooser() as chooser:
            page.get_by_role("menuitem", name="Upload files...").click()
        chooser.value.set_files(str(doc))
        review.get_by_text("1 ready").wait_for()
    w.shot("upload-review")
    with w.step("upload"):
        _saved(page, lambda: review.get_by_role("button", name="Upload 1 files").click())
        _tree(page).get_by_role("button", name=UPLOAD, exact=True).wait_for()
    folder = _tree(page).get_by_role("button", name="references", exact=True)
    with w.step("file:move"):
        _row_menu(page, UPLOAD, re.compile("^Cut"))
        folder.click()
        _saved(page, lambda: page.keyboard.press("Meta+v"))
        inside = page.get_by_role("button", name="references", exact=True)
        _tree(page).get_by_role("listitem").filter(has=inside).get_by_role("button", name=UPLOAD, exact=True).wait_for()
    copies = _tree(page).get_by_role("button", name="le-phi-gplx.md", exact=True)
    with w.step("file:copy"):
        _row_menu(page, "le-phi-gplx.md", re.compile("^Copy"))
        _tree(page).get_by_role("button", name="SKILL.md", exact=True).click()
        _saved(page, lambda: page.keyboard.press("Meta+v"))
        copies.nth(1).wait_for()
    remove = page.get_by_role("alertdialog", name="Delete this file?")
    with w.step("file:delete"):
        _row_menu(page, "le-phi-gplx.md", "Delete")
        _saved(page, lambda: remove.get_by_role("button", name="Delete").click())
        copies.nth(1).wait_for(state="detached")
    with w.step("rename"):
        _skill_menu(page, "Rename")
        _saved(page, lambda: _enter(main.get_by_role("textbox", name="Rename"), RENAMED),
               path=SKILL_PATH)
        main.get_by_role("button", name="Rename").get_by_text(RENAMED).wait_for()
    with w.step("name:edit"):
        _tree(page).get_by_role("button", name="SKILL.md", exact=True).click()
        name = page.get_by_role("textbox", name="name value")
        _saved(page, lambda: (name.click(), page.keyboard.press("Meta+a"), page.keyboard.insert_text("tra-cuu-gplx")))


def _agent_library(page, w, agent: str):
    main = page.get_by_role("main")
    skills = main.get_by_role("region", name="Skills")
    library = page.get_by_role("dialog").filter(has=page.get_by_role("link", name="Manage in Skills"))
    with w.step("agent:open"):
        w.goto(f"/agents/{agent}/configure")
        skills.get_by_role("button", name="Add skill").wait_for()
    with w.step("agent:library"):
        skills.get_by_role("button", name="Add skill").click()
        page.get_by_role("button", name=re.compile("^Add from library")).click()
        library.get_by_role("button", name=RENAMED).wait_for()
    w.shot("agent-library")
    with w.step("agent:add"):
        _saved(page, lambda: library.get_by_role("button", name=RENAMED).click(), "PUT", "/skills$")
        skills.get_by_role("link", name=re.compile(f"^{DISPLAY}")).wait_for()


def _library(page, w, folder: Path):
    main = page.get_by_role("main")
    cards = main.get_by_role("region", name="Workspace skills").get_by_role("listitem")
    copy = f"{RENAMED} (copy)"
    with w.step("list:back"):
        w.goto("/skills")
        cards.filter(has_text=re.compile(r"\b1 agents?\b")).wait_for()
    w.shot("skills")
    with w.step("duplicate"):
        card = main.get_by_role("listitem", name=RENAMED, exact=True)
        card.hover()
        card.get_by_role("button", name=re.compile("^More actions")).click()
        page.get_by_role("menuitem", name="Duplicate").click()
        main.get_by_role("textbox", name="Rename").wait_for()
    exported = folder / "skill.zip"
    with w.step("export"):
        page.keyboard.press("Escape")
        with page.expect_download() as download:
            _skill_menu(page, "Export")
        download.value.save_as(exported)
    remove = page.get_by_role("alertdialog", name=f"Delete {copy}?")
    with w.step("delete"):
        _skill_menu(page, "Delete")
        remove.get_by_role("button", name="Delete").click()
        w.wait_path("/skills")
        main.get_by_role("listitem", name=copy).wait_for(state="detached")
    importer = page.get_by_role("dialog", name="Import skill")
    with w.step("import"):
        main.get_by_role("button", name="Import").click()
        with page.expect_file_chooser() as chooser:
            importer.get_by_role("button", name="Browse").click()
        chooser.value.set_files(str(exported))
        importer.get_by_role("button", name="Import").click()
        w.wait_path("/skills/*")
        main.get_by_role("button", name="Rename").get_by_text(copy).wait_for()
    with w.step("list:after-import"):
        w.goto("/skills")
        main.get_by_role("listitem", name=copy).wait_for()
    tags = page.get_by_role("dialog", name="Tags")
    with w.step("filter:tag"):
        main.get_by_text("Tags", exact=True).click()
        tags.get_by_role("option", name="GPLX").click()
        page.keyboard.press("Escape")
        main.get_by_role("listitem", name=copy).wait_for(state="detached")
    with w.step("filter:clear"):
        main.get_by_role("button", name="Clear", exact=True).click()
        main.get_by_role("listitem", name=copy).wait_for()
    search = main.get_by_role("searchbox", name="Search skills")
    with w.step("search"):
        search.fill("copy")
        main.get_by_role("listitem", name=RENAMED, exact=True).wait_for(state="detached")
    with w.step("search:clear"):
        search.fill("")
        main.get_by_role("listitem", name=RENAMED, exact=True).wait_for()
    with w.step("card:tag"):
        card = main.get_by_role("listitem", name=copy)
        card.get_by_role("combobox", name="Add tags").click()
        page.get_by_role("option", name="GPLX", exact=True).click()
        page.keyboard.press("Escape")
        card.get_by_role("combobox", name="GPLX").wait_for()
    in_use = page.get_by_role("alertdialog", name=f"Delete {RENAMED}?")
    with w.step("delete:in-use"):
        card = main.get_by_role("listitem", name=RENAMED, exact=True)
        card.hover()
        card.get_by_role("button", name=re.compile("^More actions")).click()
        page.get_by_role("menuitem", name="Delete").click()
        in_use.wait_for()
    w.shot("delete-in-use")
    with w.step("delete:cancel"):
        in_use.get_by_role("button", name="Cancel").click()
        in_use.wait_for(state="detached")
