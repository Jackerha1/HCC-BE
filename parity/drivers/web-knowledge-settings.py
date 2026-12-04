"""web-knowledge-settings: the settings page of a knowledge base (spec-05c §7).

Knowledge base: the baseline's spare "dsx 1796216704" (general, high quality, vector search, only me). Seeded
after signing in: a pending member invited to the workspace, so the partial-members picker has someone to
pick. An empty name is refused on the page. Upload an image as the icon, rename, describe; give access to
some members (the invited one); open the embedding model picker and leave it; dismiss the multimodal
guidance; switch the automatic summaries on with a summary model and instructions; hybrid search with top
K 5 and a score threshold; save. Then give access to all team members, switch the summaries off, vector
search with a rerank model; save.
"""

import re
import tempfile
from pathlib import Path

from paritylib import webseed

DATASET = "57fb9d19-311e-40a4-90d0-bb0456960487"
MEMBER = "can-bo@hcc.test"


def _save(page):
    page.get_by_role("main").get_by_role("button", name="Save").last.click()


def run(w, ctx):
    page = w.page
    w.login()
    w.seed("POST", "/console/api/workspaces/current/members/invite-email",
           json={"emails": [MEMBER], "role": "normal", "language": "en-US"})
    name = page.get_by_role("textbox", name="Knowledge Name")
    with w.step("open"):
        w.goto(f"/datasets/{DATASET}/settings")
        name.wait_for()
    w.shot("settings", full_page=True)
    with w.step("name:empty-refused"):
        name.fill("")
        _save(page)
        page.get_by_role("dialog", name="Name cannot be empty").wait_for()

    # ---- name, icon, description
    icon = page.get_by_role("dialog", name="Choose icon")
    with w.step("icon:open"):
        page.get_by_role("button", name="Change knowledge icon").click()
        icon.wait_for()
    with w.step("icon:image"):
        icon.get_by_role("tab", name="Image").click()
        png = Path(tempfile.mkdtemp()) / "bieu-tuong.png"
        webseed.png_file(png)
        with page.expect_file_chooser() as chooser:
            icon.get_by_role("button", name="browse").click()
        chooser.value.set_files(str(png))
        icon.get_by_role("slider", name="Zoom").wait_for()
        w.shot("icon-crop")
        icon.get_by_role("button", name="OK").click()
        icon.wait_for(state="hidden")
    with w.step("details"):
        name.fill("Kho GPLX thử nghiệm")
        page.get_by_role("textbox", name="Description").fill("Kho thử nghiệm các văn bản về giấy phép lái xe.")

    # ---- permissions
    permissions = page.get_by_role("dialog", name="Permissions")
    with w.step("permission:partial"):
        page.get_by_role("button", name=re.compile("^Permissions")).click()
        permissions.get_by_role("radio", name="Partial team members").click()
        permissions.get_by_role("button", name=f"can-bo {MEMBER}").click()
        permissions.get_by_role("button", name=f"can-bo {MEMBER}", pressed=True).wait_for()
        w.shot("permission-partial")
        page.keyboard.press("Escape")
        page.get_by_role("button", name="Permissions Admin, can-bo").wait_for()

    # ---- models and retrieval
    picker = page.get_by_role("dialog", name="Configure model")
    with w.step("embedding:picker"):
        # the first model picker to open loads the speech2text and tts model lists a moment later: wait for them
        with page.expect_response(lambda r: r.url.endswith("/model-types/speech2text")), \
                page.expect_response(lambda r: r.url.endswith("/model-types/tts")):
            page.get_by_role("button", name="Embedding Model baai/bge-m3").click()
            picker.wait_for()
        w.shot("embedding-picker")
        page.keyboard.press("Escape")
        picker.wait_for(state="hidden")
    with w.step("guidance:dismiss"):
        page.get_by_role("button", name="Dismiss guidance").click()
        page.get_by_role("button", name="Dismiss guidance").wait_for(state="detached")
    with w.step("summary:enable"):
        page.get_by_role("switch", name="Summary Auto-Gen").click()
        page.get_by_role("button", name="Summary Model Configure model").click()
        picker.get_by_role("region", name="OpenAI-API-compatible").get_by_role(
            "button", name="google/gemma-4-31b-it").click()
        page.get_by_role("button", name="Summary Model google/gemma-4-31b-it CHAT").wait_for()
        page.get_by_role("textbox", name="Instructions").fill("Tóm tắt ngắn gọn bằng tiếng Việt.")
    with w.step("retrieval:hybrid"):
        page.get_by_role("radio", name=re.compile("^Hybrid Search")).click()
        page.get_by_role("slider", name="Semantic").wait_for()
        page.get_by_role("textbox", name="Top K").fill("5")
        page.get_by_role("switch", name="Score Threshold").click()
    w.shot("before-save", full_page=True)
    with w.step("save"):
        _save(page)
        page.get_by_text("Kho GPLX thử nghiệm").first.wait_for()

    # ---- a second save
    with w.step("permission:all-team"):
        page.get_by_role("button", name=re.compile("^Permissions")).click()
        permissions.get_by_role("radio", name="All team members").click()
        page.keyboard.press("Escape")
        page.get_by_role("button", name="Permissions All team members").wait_for()
    with w.step("summary:disable"):
        page.get_by_role("switch", name="Summary Auto-Gen").click()
        page.get_by_role("button", name=re.compile("^Summary Model")).wait_for(state="detached")
    with w.step("retrieval:vector-rerank"):
        page.get_by_role("radio", name=re.compile("^Vector Search")).click()
        rerank = page.get_by_role("main").get_by_role("switch", name="Rerank Model")
        rerank.click()
        rerank.locator("xpath=following::button[2]").click()
        picker.get_by_role("button", name="Cohere Rerank v3.5").click()
        page.get_by_role("main").get_by_role("button", name="Cohere Rerank v3.5").wait_for()
    w.shot("vector-rerank", full_page=True)
    with w.step("save:second"):
        _save(page)
        page.get_by_role("button", name="Permissions All team members").wait_for()
