"""web-agents: the Agents roster and an agent's Configure page (spec-05e §1).

Prepared after signing in (not recorded): the model-proxy's scripted agent model (parity/agent-web, see
model-proxy/server.py) is added to the OpenAI-API-compatible provider. Asked in the Build chat to change the prompt,
it calls the sandbox's shell tool once (`dify-agent config prompt push`) and then says so; it never reaches the
internet, so the build is the same on every run.

Roster: create from blank. Configure: model, prompt and model settings (autosaved into the draft), a Build chat that
is applied and one that is discarded, files (upload, preview, remove), an embedded skill (upload, inspect, download,
delete), a tool, a knowledge retrieval (add, rename), an environment variable, chat features. Publish, publish a
change, open the version history, restore version 1, export it. Edit the agent's info, export, duplicate, publish
again. Back on the roster: publication filters, search, created-by-me, sort, import the exported package, delete the
duplicate.
"""

import tempfile
import zipfile
from pathlib import Path

from paritylib import webseed
from paritylib.client import FlowError

MODEL_LABEL = webseed.AGENT_MODEL_LABEL
NAME, COPY = "Trợ lý thử", "Trợ lý bản sao"
PROMPT = "Bạn là trợ lý tra cứu thủ tục hành chính. Trả lời ngắn gọn bằng tiếng Việt."
ASK = "Thêm vào prompt: luôn hỏi người dùng đang ở tỉnh nào trước khi trả lời."
DONE = "Đã cập nhật prompt"  # the scripted agent's answer once its tool call has run (model-proxy AGENT_DONE)
FILE, SKILL = "huong-dan-gplx.md", "tra-cuu-gplx"
KNOWLEDGE = "GPLX (parity, model-proxy)"


def _files(folder: Path) -> tuple[Path, Path]:
    doc = folder / FILE
    doc.write_text("# Thủ tục cấp đổi GPLX\n\nHồ sơ gồm: đơn đề nghị, giấy khám sức khỏe, bản sao GPLX cũ.\n",
                   encoding="utf-8")
    package = folder / f"{SKILL}.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(f"{SKILL}/SKILL.md", f"---\nname: {SKILL}\ndescription: Tra cứu hồ sơ cấp đổi giấy phép lái xe."
                         "\n---\n\n# Tra cứu GPLX\n\nKhi người dùng hỏi về cấp đổi GPLX, liệt kê hồ sơ cần nộp.\n")
    return doc, package


def _saved(page, action):
    """Run an edit of the configuration and wait for the draft's autosave it causes."""
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/composer"), timeout=30_000):
        action()


def _browse(page, dialog, button: str, path: Path):
    with page.expect_file_chooser() as chooser:
        dialog.get_by_role("button", name=button).click()
    chooser.value.set_files(str(path))


def _hover_click(page, row, button: str):
    """Row buttons (remove, edit, more actions) show while the pointer is on the row."""
    row.hover()
    page.get_by_role("button", name=button).click()


def run(w, ctx):
    page = w.page
    w.login()
    webseed.agent_model(w)
    folder = Path(tempfile.mkdtemp())
    doc, package = _files(folder)
    _create(page, w)
    _composer(page, w)
    _build(page, w)
    _files_and_skills(page, w, doc, package)
    _tools_and_knowledge(page, w)
    exported = _publish_and_versions(page, w, folder)
    _agent_menu(page, w, folder)
    _roster(page, w, exported)


def _create(page, w):
    main = page.get_by_role("main")
    with w.step("list:open"):
        w.goto("/agents")
        main.get_by_role("heading", name="Agents", level=1).wait_for()
    w.shot("agents-empty")
    dialog = page.get_by_role("dialog", name="Create agent")
    with w.step("create:open"):
        main.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Create from Blank").click()
        dialog.get_by_role("textbox", name="Name").wait_for()
    with w.step("create"):
        dialog.get_by_role("textbox", name="Name").fill(NAME)
        dialog.get_by_role("textbox", name="Role(optional)").fill("Tra cứu thủ tục")
        dialog.get_by_role("textbox", name="Description(optional)").fill("Trả lời câu hỏi về thủ tục hành chính")
        w.shot("create")
        dialog.get_by_role("button", name="Create", exact=True).click()
        w.wait_path("/agents/*/configure")
        page.get_by_role("region", name="Configure").get_by_role("group", name="Model").wait_for()


def _composer(page, w):
    model = page.get_by_role("group", name="Model")
    picker = page.get_by_role("dialog", name="Configure model")
    with w.step("model"):
        model.get_by_role("button").first.click()
        picker.get_by_role("searchbox", name="Search model").fill("agent")
        _saved(page, lambda: picker.get_by_role("button", name=MODEL_LABEL).click())
        model.get_by_role("button", name=MODEL_LABEL).wait_for()
    with w.step("prompt"):
        _saved(page, lambda: page.get_by_role("textbox", name="Prompt").fill(PROMPT))
    w.shot("configure")
    settings = page.get_by_role("dialog", name="Model Settings")
    with w.step("model-settings"):
        model.get_by_role("button", name="Model Settings").click()
        settings.get_by_role("switch", name="Temperature").click()
        settings.get_by_role("spinbutton", name="Temperature").fill("0.3")
        w.shot("model-settings")
        _saved(page, lambda: settings.get_by_role("button", name="Close").click())


def _build_chat(page, w):
    page.get_by_role("textbox", name="Describe what your agent should do").fill(ASK)
    page.get_by_role("button", name="Start build").click()
    page.get_by_text(DONE).wait_for(timeout=120_000)
    page.get_by_role("group", name="Build draft").wait_for()


def _build(page, w):
    draft = page.get_by_role("group", name="Build draft")
    with w.step("build:send", timeout=180):
        _build_chat(page, w)
    w.shot("build-chat")
    with w.step("build:changes"):
        draft.get_by_role("button", name="change to apply").click()
        draft.get_by_text("build_note.md").wait_for()
    w.shot("build-draft")
    with w.step("build:apply"):
        draft.get_by_role("button", name="Apply", exact=True).click()
        draft.wait_for(state="detached")
        page.get_by_role("textbox", name="Prompt").get_by_text("Luôn hỏi người dùng đang ở tỉnh nào").wait_for()
    with w.step("build:send-again", timeout=180):
        _build_chat(page, w)
    confirm = page.get_by_role("alertdialog", name="Clear session and discard changes?")
    with w.step("build:discard"):
        draft.get_by_role("button", name="Discard").click()
        confirm.get_by_role("button", name="Confirm").click()
        draft.wait_for(state="detached")
        page.get_by_role("button", name="Start build").wait_for()


def _files_and_skills(page, w, doc: Path, package: Path):
    files = page.get_by_role("region", name="Agent files")
    upload = page.get_by_role("dialog", name="Upload files")
    with w.step("files:upload"):
        page.get_by_role("button", name="Add file").click()
        _browse(page, upload, "browse", doc)
        upload.get_by_role("listitem").filter(has_text=FILE).wait_for()
        upload.get_by_role("button", name="Upload", exact=True).click()
        files.get_by_role("button", name=FILE, exact=True).wait_for()
    preview = page.get_by_role("dialog", name=FILE)
    with w.step("files:preview"):
        files.get_by_role("button", name=FILE, exact=True).click()
        preview.get_by_text("# Thủ tục cấp đổi GPLX").wait_for()
        w.shot("file-preview")
        preview.get_by_role("button", name="Close").click()
    skill_upload = page.get_by_role("dialog", name="Upload skill")
    skill = page.get_by_role("button", name=SKILL, exact=True)
    with w.step("skills:upload"):
        page.get_by_role("button", name="Add skill").click()
        page.get_by_role("button", name="Upload skill.zip").click()
        _browse(page, skill_upload, "browse", package)
        skill_upload.get_by_role("button", name="Upload", exact=True).click()
        skill.wait_for()
    inspect = page.get_by_role("dialog", name="SKILL.md")
    with w.step("skills:inspect"):
        skill.click()
        inspect.get_by_text("Khi người dùng hỏi về cấp đổi GPLX").wait_for()
        w.shot("skill-inspect")
        inspect.get_by_role("button", name="Close").click()
    with w.step("skills:download"):
        _hover_click(page, skill, f"More actions for {SKILL}")
        with page.expect_download():
            page.get_by_role("menuitem", name="Download").click()


def _tools_and_knowledge(page, w):
    tools = page.get_by_role("region", name="Tools")
    with w.step("tools:add"):
        page.get_by_role("button", name="Add tool").click()
        page.get_by_role("button", name="CurrentTime Dify").click()
        _saved(page, lambda: page.get_by_role("button", name="Current Time", exact=True).click())
        page.keyboard.press("Escape")
        tools.get_by_role("button", name="CurrentTime").wait_for()
    picker = page.get_by_role("dialog", name="Knowledge Retrieval · Agent decide")
    knowledge = page.get_by_role("region", name="Knowledge Retrieval")
    with w.step("knowledge:add"):
        page.get_by_role("button", name="Add knowledge retrieval").click()
        picker.get_by_role("option", name=KNOWLEDGE).click()
        _saved(page, lambda: picker.get_by_role("button", name="Confirm").click())
        knowledge.get_by_text(KNOWLEDGE).wait_for()
    with w.step("knowledge:edit"):
        _hover_click(page, knowledge.get_by_text(KNOWLEDGE), f"Edit {KNOWLEDGE}")
        picker.get_by_role("button", name="Advanced Settings").click()
        picker.get_by_role("textbox", name="Knowledge retrieval name").fill("Tra cứu GPLX")
        w.shot("knowledge-settings")
        _saved(page, lambda: picker.get_by_role("button", name="Confirm").click())
        knowledge.get_by_text("Tra cứu GPLX", exact=True).wait_for()
    env = page.get_by_role("table", name="Env Editor")
    with w.step("env:add"):
        page.get_by_role("button", name="Advanced Settings").click()
        env.get_by_role("textbox", name="Key").fill("TINH_MAC_DINH")
        _saved(page, lambda: env.get_by_role("textbox", name="Value").fill("Hà Nội"))
    w.shot("configured")
    features = page.get_by_role("dialog", name="Chat Features")
    with w.step("features"):
        page.get_by_role("button", name="Chat Features", exact=True).click()
        features.get_by_role("switch", name="Citations and Attributions").click()
        w.shot("chat-features")
        _saved(page, lambda: features.get_by_role("button", name="Close").click())


def _publish_and_versions(page, w, folder: Path) -> Path:
    published = page.get_by_role("status").filter(has_text="Published successfully")
    with w.step("publish"):
        page.get_by_role("button", name="Publish update").click()
        published.first.wait_for()
    w.shot("published")
    files = page.get_by_role("region", name="Agent files")
    with w.step("files:remove"):
        page.get_by_role("button", name="Dismiss publish guidance").click()
        _hover_click(page, files.get_by_role("button", name=FILE, exact=True), f"Remove {FILE}")
        page.get_by_text("No files yet").wait_for()
    with w.step("publish:update"):
        page.get_by_role("button", name="Publish update").click()
        page.get_by_role("status").filter(has_text="Changes published").first.wait_for()
        page.get_by_role("button", name="Dismiss publish guidance").click()
    versions = page.get_by_role("complementary").filter(has=page.get_by_role("heading", name="Versions"))
    with w.step("versions:open"):
        page.get_by_role("button", name="Open version history").click()
        versions.get_by_text("Version 2", exact=True).wait_for()
    w.shot("versions")
    with w.step("versions:restore"):
        versions.get_by_role("button", name="More actions for Version 1").click()
        page.get_by_role("menuitem", name="Restore").click()
        page.get_by_role("alertdialog", name="Restore Version 1").get_by_role("button", name="Restore").click()
        files.get_by_role("button", name=FILE, exact=True).wait_for()
    exported = folder / "tro-ly-thu.ifpkg"
    with w.step("versions:export"):
        versions.get_by_role("button", name="More actions for Version 1").click()
        with page.expect_download() as download:
            page.get_by_role("menuitem", name="Export Agent").click()
        download.value.save_as(exported)
        versions.get_by_role("button", name="Close").click()
    return exported


def _agent_menu(page, w, folder: Path):
    more = page.get_by_role("button", name=f"More actions for {NAME}")
    edit = page.get_by_role("dialog", name="Edit agent")
    with w.step("info:edit"):
        more.click()
        page.get_by_role("menuitem", name="Edit Info").click()
        edit.get_by_role("textbox", name="Role(optional)").fill("Tra cứu GPLX")
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        page.get_by_text("Tra cứu GPLX", exact=True).first.wait_for()
    with w.step("info:export"):
        more.click()
        with page.expect_download() as download:
            page.get_by_role("menuitem", name="Export Agent").click()
        download.value.save_as(folder / "latest.ifpkg")
    duplicate = page.get_by_role("dialog", name="Duplicate agent")
    with w.step("duplicate"):
        more.click()
        page.get_by_role("menuitem", name="Duplicate").click()
        duplicate.get_by_role("textbox", name="Name").fill(COPY)
        duplicate.get_by_role("button", name="Duplicate", exact=True).click()
        duplicate.wait_for(state="hidden")
    skill = page.get_by_role("button", name=SKILL, exact=True)
    with w.step("skills:delete"):
        _hover_click(page, skill, f"More actions for {SKILL}")
        page.get_by_role("menuitem", name="Delete").click()
        skill.wait_for(state="detached")
    with w.step("publish:final"):  # the roster counts an agent as published only while its draft is the published one
        page.get_by_role("button", name="Publish update").click()
        page.get_by_role("status").filter(has_text="Changes published").first.wait_for()


def _roster(page, w, exported: Path):
    main = page.get_by_role("main")
    cards = page.get_by_role("list", name="Agent list")
    with w.step("list:back"):
        w.goto("/agents")
        cards.get_by_role("listitem", name=COPY).wait_for()
    w.shot("agents")
    filters = main.get_by_role("radiogroup", name="Agent filters")
    with w.step("filter:published"):
        filters.get_by_role("radio", name="Published").click()
        cards.get_by_role("listitem", name=NAME).wait_for()
        cards.get_by_role("listitem", name=COPY).wait_for(state="detached")
    with w.step("filter:drafts"):
        filters.get_by_role("radio", name="Drafts").click()
        cards.get_by_role("listitem", name=COPY).wait_for()
        cards.get_by_role("listitem", name=NAME).wait_for(state="detached")
    with w.step("filter:all"):
        filters.get_by_role("radio", name="All").click()
        cards.get_by_role("listitem", name=NAME).wait_for()
    search = main.get_by_role("searchbox", name="Search agents")
    with w.step("search"):
        search.fill("bản sao")
        cards.get_by_role("listitem", name=NAME).wait_for(state="detached")
    with w.step("search:clear"):
        search.fill("")
        cards.get_by_role("listitem", name=NAME).wait_for()
    mine = main.get_by_role("checkbox", name="Created by me")
    with w.step("filter:mine"):
        mine.click()
        cards.get_by_role("listitem", name=NAME).wait_for()
    with w.step("filter:mine-off"):
        mine.click()
        cards.get_by_role("listitem", name=NAME).wait_for()
    with w.step("sort"):
        main.get_by_role("combobox", name="Sort by").click()
        page.get_by_role("option", name="Earliest created").click()
        w.wait_path("/agents")
        cards.get_by_role("listitem").first.filter(has_text=NAME).wait_for()
    importer = page.get_by_role("dialog", name="Import App")
    with w.step("import"):
        main.get_by_role("button", name="Create").click()
        page.get_by_role("menuitem", name="Import App").click()
        _browse(page, importer, "Browse", exported)
        importer.get_by_role("button", name="Create").click()
        w.wait_path("/agents/*/configure")
        page.get_by_role("region", name="Configure").get_by_role("group", name="Model").wait_for()
    with w.step("list:after-import"):
        w.goto("/agents")
        cards.get_by_role("listitem", name=COPY).wait_for()
    confirm = page.get_by_role("alertdialog", name=f"Delete {COPY}?")
    with w.step("delete"):
        _hover_click(page, cards.get_by_role("listitem", name=COPY), f"More actions for {COPY}")
        page.get_by_role("menuitem", name="Delete").click()
        confirm.get_by_role("textbox").fill(COPY)
        confirm.get_by_role("button", name="Confirm").click()
        cards.get_by_role("listitem", name=COPY).wait_for(state="detached")
    if cards.get_by_role("listitem").count() != 2:
        raise FlowError("the roster should keep the agent and the imported one")
