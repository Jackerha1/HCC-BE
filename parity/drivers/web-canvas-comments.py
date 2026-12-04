"""web-canvas-comments: comments on the canvas and realtime collaboration (spec-05f §6).

The flow's page (the workspace owner) and a second member in another browser (not recorded: it calls Dify directly)
open the same canvas. The flow records the requests of its page and the socket.io frames it sends and receives
(`<recording>.sockets.json`, paritylib/webframes.py): joining, the other member's pointer and graph change, comments.
Comments: comment mode, a comment with a mention, the thread, a reply, editing both, deleting the reply, resolving,
a second comment deleted with its thread; the other member leaves.

Prepared after signing in (not recorded): the workflow of web-canvas-run-debug imported from DSL; the workspace B account
invited to this workspace as an editor, signed in and joined in the second browser (activation link).
"""

import importlib.util
import re
from pathlib import Path
from urllib.parse import quote

from paritylib import webcanvas as cv
from paritylib.webdriver import DIFY, VIEWPORT

APP = "Bình luận canvas"
SOCKETS = True  # the page's socket.io frames are recorded and compared (rec-<n>.sockets.json)
MEMBER = "Parity B"
_spec = importlib.util.spec_from_file_location("run_debug", Path(__file__).with_name("web-canvas-run-debug.py"))
_run_debug = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_run_debug)


def _member_page(w):
    """The second member: workspace B's account, invited here, signed in and joined in its own browser context."""
    invite = w.seed("POST", "/console/api/workspaces/current/members/invite-email",
                    json={"emails": [w.secrets["tenant_b_email"]], "role": "editor", "language": "en-US"})
    link = invite["invitation_results"][0]["url"]
    context = w.context.browser.new_context(viewport=VIEWPORT, locale="en-US", timezone_id="Asia/Ho_Chi_Minh")
    page = context.new_page()
    page.goto(DIFY + "/signin")
    page.get_by_role("textbox", name="Email address").fill(w.secrets["tenant_b_email"])
    page.get_by_role("textbox", name="Password").fill(w.secrets["tenant_b_password"])
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(DIFY + "/")
    page.goto(DIFY + link)
    page.get_by_role("button", name=re.compile("^Join ")).click()
    page.wait_for_url(DIFY + "/")
    return context, page


def _mention(w):
    """The member in the mention list (its name is also on the member's cursor and note: pick it by its email)."""
    return w.page.get_by_text(w.secrets["tenant_b_email"], exact=True).locator("xpath=..")


def _thread(w):
    return w.page.get_by_role("button", name="Comment actions").locator("xpath=ancestor::*[.//button[@aria-label='Resolve']][1]")


def run(w, ctx):
    page = w.page
    w.login()
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": _run_debug.DSL.format(name=APP)})["app_id"]
    member_context, member = _member_page(w)
    try:
        _run(w, app_id, member)
    finally:
        member_context.close()


def _run(w, app_id: str, member):
    page = w.page
    with w.step("open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "Output").wait_for()
        w.wait_frame("<- event status")  # alone on the canvas: this page leads the collaboration

    # ---- the other member joins, points, changes the graph
    with w.step("collab:join", quiet=1.5):
        member.goto(f"{DIFY}/app/{app_id}/workflow")
        w.wait_frame("event collaboration_update graph_resync_request")
        w.wait_frame("-> <binary>")  # the leader sends its document to the new member
        page.get_by_role("button", name=MEMBER, exact=True).wait_for()  # the member's avatar at the top of the canvas
    w.shot("collaborators")
    with w.step("collab:cursor", quiet=1.5):
        member.mouse.move(600, 500)
        member.mouse.move(700, 550, steps=5)
        w.wait_frame("<- event collaboration_update mouse_move")
    w.shot("collaborator-cursor")
    with w.step("collab:edit", quiet=1.5):
        member.get_by_role("button", name="Add Note").click()
        member.mouse.move(640, 640, steps=3)
        member.mouse.click(640, 640)
        w.wait_frame("<- event graph_update")  # the member's change, as a Loro update
        cv.canvas(w).get_by_role("textbox", name="Note content").wait_for()  # the member's note appears here
        w.wait_frame("<- event collaboration_update sync_request")  # the member asks the leader to save the draft
        w.wait_frame("-> ack [hash,success,updatedAt]")  # this page (the leader) saved it and answers
    w.shot("collaborator-note")

    # ---- comments
    with w.step("comment:mode"):
        page.get_by_role("button", name="Comment Mode").click()
        page.get_by_text("No comments yet").wait_for()
    with w.step("comment:place"):
        page.mouse.click(450, 680)  # an empty spot (the member's note is further right)
        page.get_by_placeholder("Add a comment").wait_for()
    with w.step("comment:mention"):
        page.get_by_placeholder("Add a comment").click()
        page.keyboard.type("Kiểm tra lại bước này ")
        page.keyboard.type("@")
        _mention(w).wait_for()
    w.shot("comment-mention")
    with w.step("comment:add"):
        _mention(w).click()
        page.get_by_role("button", name="Send").click()
        w.wait_request("POST", "*/workflow/comments")
    with w.step("comment:open"):
        page.get_by_text("Kiểm tra lại bước này").first.click()
        page.get_by_role("textbox", name="Reply").wait_for()
    with w.step("comment:reply"):
        page.get_by_role("textbox", name="Reply").click()
        page.keyboard.type("Đã kiểm tra hồ sơ")
        page.get_by_role("button", name="Send").last.click()
        w.wait_request("POST", "*/workflow/comments/*/replies")
    w.shot("comment-thread")
    with w.step("comment:reply-edit"):
        page.get_by_role("button", name="Reply actions").click()
        page.get_by_role("menuitem", name="Edit reply").click()
        editor = page.get_by_role("textbox", name="Edit reply")
        editor.click()
        page.keyboard.press("End")
        page.keyboard.type(" xong")
        page.get_by_role("button", name="Save").click()
        w.wait_request("PUT", "*/workflow/comments/*/replies/*")
    with w.step("comment:edit"):
        page.get_by_role("button", name="Comment actions").click()
        page.get_by_role("menuitem", name="Edit comment").click()
        editor = page.get_by_role("textbox", name="Edit comment")
        editor.click()
        page.keyboard.press("End")
        page.keyboard.type(" giúp em")
        page.get_by_role("button", name="Save").click()
        w.wait_request("PUT", "*/workflow/comments/*")
    with w.step("comment:reply-delete"):
        page.get_by_role("button", name="Reply actions").click()
        page.get_by_role("menuitem", name="Delete reply").click()
        confirm = page.get_by_role("alertdialog")
        if confirm.count():
            confirm.get_by_role("button", name=re.compile("^(Delete|Confirm)$")).click()
        w.wait_request("DELETE", "*/workflow/comments/*/replies/*")
    with w.step("comment:resolve"):
        page.get_by_role("button", name="Resolve").click()
        w.wait_request("POST", "*/workflow/comments/*/resolve")
    with w.step("comment:add-2"):
        page.get_by_role("button", name="Comment Mode").click()
        page.mouse.click(900, 260)
        page.get_by_placeholder("Add a comment").click()
        page.keyboard.type("Bình luận tạm")
        page.get_by_role("button", name="Send").click()
        w.wait_request("POST", "*/workflow/comments")
    with w.step("comment:delete-open"):
        page.get_by_text("Bình luận tạm").first.click()
        page.get_by_role("button", name="Delete thread").click()
        page.get_by_role("alertdialog").wait_for()
    w.shot("comment-delete")
    with w.step("comment:delete"):
        page.get_by_role("alertdialog").get_by_role("button", name=re.compile("^(Delete|Confirm)$")).click()
        w.wait_request("DELETE", "*/workflow/comments/*")

    # ---- the other member leaves
    with w.step("collab:leave", quiet=1.5):
        member.goto(f"{DIFY}/apps")
        w.wait_frame("<- event online_users")
        page.get_by_role("button", name=MEMBER, exact=True).wait_for(state="detached")
