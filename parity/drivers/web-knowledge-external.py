"""web-knowledge-external: external knowledge APIs and external knowledge bases (spec-05c §8).

Needs the parity external knowledge server (`bin/parity up external-kb`, port 8092; Dify's SSRF proxy lets
the api reach host.docker.internal in sides mode). Register an external knowledge API: a wrong key is
refused (Dify checks the connection when the API is added), the right key is saved; rename it. Connect two
external knowledge bases through it: one with a knowledge ID the server does not know (connecting does not
check the ID; its retrieval test then fails), one with `gplx-luat36` and top K 3. Test retrieval on the
second (the test page starts from top K 4, not the knowledge base's 3), open a result, lower top K to 2
for the test and test again; change its settings. Edit the API while it is linked (the editor lists the
linked knowledge bases and asks to confirm), start deleting it and cancel; delete both knowledge bases,
then the API.
"""

import re

ENDPOINT = "http://host.docker.internal:8092"
API_KEY = "parity-external-kb-key"
API_NAME, API_RENAMED = "Kho GPLX ngoài", "Kho GPLX bên ngoài"
BAD_KB, KB = "Kho ngoài sai ID", "Luật 36 (ngoài)"


def _card(page, name: str):
    return page.get_by_role("list", name="Knowledge").get_by_role("listitem").filter(has_text=name)


def _api_button(page, action: str):
    return page.get_by_role("button", name=re.compile(f"^{action} {API_RENAMED} "))


def _close_panel(page):
    """The panel's close button sits right before its add button, under the page header that takes the
    pointer: send it the click directly."""
    add = page.get_by_role("button", name="Add an External Knowledge API")
    add.locator("xpath=preceding::button[1]").dispatch_event("click")
    add.wait_for(state="detached")


def _connect(page, w, name: str, knowledge_id: str, lower_top_k: bool = False, description: str = ""):
    page.get_by_role("textbox", name="External Knowledge Name").fill(name)
    if description:
        page.get_by_role("textbox", name="Knowledge Description").fill(description)
    page.get_by_role("textbox", name="External Knowledge ID").fill(knowledge_id)
    if lower_top_k:  # 4 -> 3 (typing into the number box does not reach the form on this page)
        page.get_by_role("group", name="Top K").get_by_role("button", name="Decrement value").click()
        page.wait_for_function("() => [...document.querySelectorAll('input')].some(i => i.value === '3')")
    page.get_by_role("button", name="Connect", exact=True).click()
    page.get_by_role("region", name="Notifications").get_by_text(
        "External Knowledge Base Connected Successfully").wait_for()
    w.wait_path("/datasets")


def _open_connect(page, w):
    page.get_by_role("button", name="Create", exact=True).click()
    page.get_by_role("menuitem", name="Connect to an External Knowledge Base").click()
    w.wait_path("/datasets/connect")
    page.get_by_role("main").get_by_role("button", name="External Knowledge API").filter(has_text=API_RENAMED).wait_for()


def _test(page, count: int):
    page.get_by_role("button", name="Test", exact=True).click()
    page.get_by_role("heading", name=f"{count} Retrieved Chunks").wait_for()


def run(w, ctx):
    page = w.page
    w.login()
    with w.step("list"):
        w.goto("/datasets")
        page.get_by_role("button", name="External Knowledge API", exact=True).wait_for()

    # ---- the external knowledge API
    add = page.get_by_role("dialog", name="Add an External Knowledge API")
    with w.step("api:panel"):
        page.get_by_role("button", name="External Knowledge API", exact=True).click()
        page.get_by_role("button", name="Add an External Knowledge API").wait_for()
    w.shot("api-panel-empty")
    with w.step("api:add-open"):
        page.get_by_role("button", name="Add an External Knowledge API").click()
        add.wait_for()
    with w.step("api:add-bad-key"):
        add.get_by_role("textbox", name="Name*").fill(API_NAME)
        add.get_by_role("textbox", name="API Endpoint*").fill(ENDPOINT)
        add.get_by_role("textbox", name="API Key*").fill("khoa-sai")
        add.get_by_role("button", name="Save").click()
        page.get_by_role("region", name="Notifications").get_by_text("Action failed").wait_for()
    w.shot("api-add-refused")
    with w.step("api:add"):
        add.get_by_role("textbox", name="API Key*").fill(API_KEY)
        add.get_by_role("button", name="Save").click()
        add.wait_for(state="hidden")
        page.get_by_role("button", name=f"Edit {API_NAME} {ENDPOINT}").wait_for()
    edit = page.get_by_role("dialog", name="Edit the External Knowledge API")
    with w.step("api:edit"):
        page.get_by_role("button", name=re.compile(f"^Edit {API_NAME} ")).click()
        edit.get_by_role("textbox", name="Name*").fill(API_RENAMED)
        edit.get_by_role("button", name="Save").click()
        edit.wait_for(state="hidden")
        _api_button(page, "Edit").wait_for()
    w.shot("api-panel")
    with w.step("api:panel-close"):
        _close_panel(page)

    # ---- connect two external knowledge bases
    with w.step("connect:open"):
        _open_connect(page, w)
    w.shot("connect", full_page=True)
    with w.step("connect:unknown-id"):
        _connect(page, w, BAD_KB, "khong-co")
    with w.step("connect:open-again"):
        _open_connect(page, w)
    with w.step("connect", timeout=60):
        _connect(page, w, KB, "gplx-luat36", lower_top_k=True, description="Điều 57 Luật 36/2024/QH15 ở kho ngoài.")
    with w.step("list:reload"):
        w.goto("/datasets")
        _card(page, KB).wait_for()
        _card(page, BAD_KB).wait_for()

    # ---- retrieval tests
    source = page.get_by_role("textbox", name="Source text")
    with w.step("unknown-id:open"):
        _card(page, BAD_KB).get_by_role("link").first.click()
        w.wait_path("/datasets/*/hitTesting")
        source.wait_for()
    with w.step("unknown-id:test-fails"):
        source.fill("Hồ sơ đổi giấy phép lái xe")
        page.get_by_role("button", name="Test", exact=True).click()
        page.get_by_role("region", name="Notifications").get_by_text(re.compile("internal error")).first.wait_for()
    with w.step("kb:open"):
        w.goto("/datasets")
        _card(page, KB).get_by_role("link").first.click()
        w.wait_path("/datasets/*/hitTesting")
        source.wait_for()
    w.shot("external-test-page")
    with w.step("test", timeout=60):
        source.fill("Hạng B1")
        _test(page, 4)  # the test page starts from its own top K 4, not the knowledge base's 3
    w.shot("external-result")
    detail = page.get_by_role("dialog", name="Chunk Detail")
    with w.step("result:detail"):
        page.get_by_role("button", name=re.compile("^Open luat36-dieu-57.md")).first.click()
        detail.wait_for()
    with w.step("result:detail-close"):
        detail.get_by_role("button", name="Close").click()
        detail.wait_for(state="hidden")
    with w.step("test:setting"):
        page.get_by_role("button", name="Retrieval Setting").click()
        page.get_by_role("textbox", name="Top K").fill("2")
        page.keyboard.press("Tab")
        w.shot("external-test-setting")
        page.get_by_role("button", name="Save").click()
        page.get_by_role("button", name="Save").wait_for(state="hidden")
    with w.step("test:top-k-2", timeout=60):
        _test(page, 2)
    with w.step("settings:open"):
        page.get_by_role("link", name="Settings").click()
        w.wait_path("/datasets/*/settings")
        page.get_by_text("External Knowledge ID").wait_for()
    w.shot("external-settings", full_page=True)
    with w.step("settings:save"):
        page.get_by_role("textbox", name="Top K").fill("5")
        page.keyboard.press("Tab")
        page.get_by_role("switch", name="Score Threshold").click()
        page.get_by_role("main").get_by_role("button", name="Save").click()
        page.get_by_role("region", name="Notifications").get_by_text(re.compile("success", re.I)).first.wait_for()

    # ---- the API while it is linked, then clean up
    confirm = page.get_by_role("alertdialog")
    with w.step("api:panel-again"):
        w.goto("/datasets")
        page.get_by_role("button", name="External Knowledge API", exact=True).click()
        _api_button(page, "Edit").wait_for()
    with w.step("api:edit-linked"):
        _api_button(page, "Edit").click()
        edit.get_by_role("button", name="LINKED KNOWLEDGE").click()
        page.get_by_role("dialog", name="2 LINKED KNOWLEDGE").wait_for()
        w.shot("api-linked")
        edit.get_by_role("button", name="Save").click()
        confirm.get_by_role("button", name="Confirm").click()
        edit.wait_for(state="hidden")
    with w.step("api:delete-linked-cancel"):
        _api_button(page, "Delete").click()
        confirm.wait_for()
        w.shot("api-delete-linked")
        confirm.get_by_role("button", name="Cancel").click()
        confirm.wait_for(state="hidden")
    with w.step("api:panel-close-again"):
        _close_panel(page)
    for step, name in (("kb:delete-unknown-id", BAD_KB), ("kb:delete", KB)):
        with w.step(step):
            _card(page, name).hover()
            _card(page, name).get_by_role("button", name="More").click()
            page.get_by_role("menuitem", name="Delete").click()
            confirm.get_by_role("button", name="Confirm").click()
            _card(page, name).wait_for(state="detached")
    with w.step("api:delete"):
        page.get_by_role("button", name="External Knowledge API", exact=True).click()
        _api_button(page, "Delete").click()
        confirm.get_by_role("button", name="Confirm").click()
        _api_button(page, "Delete").wait_for(state="detached")
