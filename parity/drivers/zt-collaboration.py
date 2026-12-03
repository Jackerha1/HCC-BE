"""Flow (zt): realtime collaboration on a workflow and workflow comments, in workspace B.

  comments   comment routes of a workflow app: mention candidates, create (validation errors), read, edit (content,
             position, mentions), replies (add, edit, delete), resolve, delete; a mentioned member gets the mention mail
             (send_workflow_comment_mention_email_task), compared by recipient and the names it carries
  sockets    socket.io (`/socket.io/`, console session cookie): a socket without a session is refused; user_connect
             (missing, unknown and own workflow); presence (online_users, status with the leader); every relayed
             collaboration_event type, sync_request, graph_resync_request to the leader, graph_event; avatars; the
             leader leaving hands leadership over
The member invited for the mention is removed at the end; the app is deleted.
"""

import csv
import re
import time

from paritylib import jobs, sockets, toolsteps, wf
from paritylib.config import ROOT
from paritylib.flowsteps import login_b

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS, **sockets.ACTIONS}
E = {"expect": None}
NO_ID = "00000000-0000-0000-0000-000000000000"
MEMBER = "parity-zt-member@example.com"


def app_graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[wf.var("ten")])
    g.node("end", "end", "Kết thúc", outputs=wf.end_outputs(("ten", "start", "ten")))
    g.chain("start", "end")
    return g.build()


def comments(c, app: str, member: str, owner: str):
    C = f"/console/api/apps/{app}/workflow/comments"
    c.step("comments")
    c.get(C)
    c.get(f"{C}/mention-users")
    for body in ({}, {"content": "x"}, {"content": "x", "position_x": "trái", "position_y": 1}):
        c.post(C, json=body, **E)
    jobs.mail_reset(c)
    first = c.post(C, json={"content": "Xem lại bước này @Thành viên", "position_x": 120.5, "position_y": 80,
                            "mentioned_user_ids": [member]}).json()
    c.state("comments:mention-mail", mail=[MEMBER], mail_values=["Parity B", "Xem lại bước này", f"/app/{app}/workflow"])
    second = c.post(C, json={"content": "Ghi chú thứ hai", "position_x": 10, "position_y": 20, "mentioned_user_ids": [owner]}).json()
    c.post(C, json={"content": "Nhắc người lạ", "position_x": 1, "position_y": 1, "mentioned_user_ids": [NO_ID]}, **E)
    cid, sid = first.get("id", NO_ID), second.get("id", NO_ID)
    c.get(C)
    c.get(f"{C}/{cid}")
    c.get(f"{C}/{NO_ID}", **E)
    jobs.mail_reset(c)
    c.put(f"{C}/{cid}", json={"content": "Đã sửa nội dung", "position_x": 200, "position_y": 90, "mentioned_user_ids": [member, owner]})
    c.put(f"{C}/{cid}", json={"content": "Chỉ sửa chữ"})
    c.put(f"{C}/{cid}", json={}, **E)
    c.put(f"{C}/{NO_ID}", json={"content": "x"}, **E)
    c.state("comments:edit-mail", mail=[MEMBER], mail_values=["Parity B", "Đã sửa nội dung"])
    c.step("replies")
    jobs.mail_reset(c)
    reply = c.post(f"{C}/{cid}/replies", json={"content": "Trả lời @Thành viên", "mentioned_user_ids": [member]}).json()
    time.sleep(1.1)  # replies are listed by creation second: two of one second come back in either order
    c.post(f"{C}/{cid}/replies", json={"content": "Trả lời thứ hai"})
    c.post(f"{C}/{cid}/replies", json={}, **E)
    c.post(f"{C}/{NO_ID}/replies", json={"content": "x"}, **E)
    rid = reply.get("id", NO_ID)
    c.state("replies:mention-mail", mail=[MEMBER], mail_values=["Parity B", "Trả lời"])
    c.put(f"{C}/{cid}/replies/{rid}", json={"content": "Trả lời đã sửa", "mentioned_user_ids": []})
    c.put(f"{C}/{cid}/replies/{rid}", json={}, **E)
    c.put(f"{C}/{cid}/replies/{NO_ID}", json={"content": "x"}, **E)
    c.get(f"{C}/{cid}")
    c.delete(f"{C}/{cid}/replies/{rid}")
    c.delete(f"{C}/{cid}/replies/{rid}", **E)
    c.get(f"{C}/{cid}")
    c.step("resolve")
    c.post(f"{C}/{sid}/resolve")
    c.post(f"{C}/{sid}/resolve", **E)
    c.post(f"{C}/{NO_ID}/resolve", **E)
    c.get(C)
    c.delete(f"{C}/{sid}")
    c.delete(f"{C}/{sid}", **E)
    c.get(f"{C}/{sid}", **E)
    c.get(C)
    rows = [{"table": "workflow_comments", "column": "app_id", "ids": [app],
             "columns": ["content", "position_x", "position_y", "resolved", "resolved_by"]},
            {"table": "workflow_comment_replies", "column": "comment_id", "ids": [cid], "columns": ["content"]},
            {"table": "workflow_comment_mentions", "column": "comment_id", "ids": [cid, sid], "columns": ["reply_id", "mentioned_user_id"]}]
    c.state("comments:rows", rows=rows)


def realtime(c, app: str, other_app: str):
    c.step("sockets")
    S = {"": c}
    sockets.script(c, "anonymous", [("connect-anonymous", "x"), ("call", "x", "user_connect", {"workflow_id": app})], S)
    sockets.script(c, "join", [
        ("connect", "a"),
        ("call", "a", "user_connect", {}),
        ("call", "a", "user_connect", {"workflow_id": NO_ID}),
        ("call", "a", "user_connect", {"workflow_id": other_app}),
        ("call", "a", "user_connect", {"workflow_id": app}),
        ("connect", "b"),
        ("call", "b", "user_connect", {"workflow_id": app}),
        ("call", "a", "get_online_user_avatars", {"workflow_ids": [app]}),
        ("call", "b", "get_online_user_avatars", {}),
    ], S)
    events = [("call", "a", "collaboration_event", {"type": kind, "data": {"x": 1, "y": 2}})
              for kind in ("mouse_move", "vars_and_features_update", "app_state_update", "app_meta_update", "mcp_server_update",
                           "workflow_update", "comments_update", "node_panel_presence", "app_publish_update", "loai-tu-dat")]
    sockets.script(c, "relay", [
        ("connect", "a"), ("call", "a", "user_connect", {"workflow_id": app}),
        ("connect", "b"), ("call", "b", "user_connect", {"workflow_id": app}),
        *events,
        ("call", "a", "collaboration_event", {"type": "mouse_move"}),
        ("call", "a", "collaboration_event", {"x": 1}),
        ("call", "a", "collaboration_event", {"type": "sync_request"}),
        ("call", "a", "collaboration_event", {"type": "sync_request", "data": {"k": 1}}),
        ("call", "b", "collaboration_event", {"type": "graph_resync_request", "data": {"reason": "lệch"}}),
        ("call", "a", "collaboration_event", {"type": "graph_resync_request"}),
        ("call", "a", "graph_event", {"update": [1, 2, 3]}),
        ("call", "b", "graph_event", "chuoi"),
        ("call", "a", "graph_event", None),
    ], S)
    # Dify hands leadership to one of the sockets left at random (zt rec-1 / rec-2 picked different ones of two), so
    # each handover here leaves exactly one socket
    sockets.script(c, "leader", [
        ("connect", "a"), ("call", "a", "user_connect", {"workflow_id": app}),
        ("connect", "b"), ("call", "b", "user_connect", {"workflow_id": app}),
        ("disconnect", "a"),
        ("connect", "c"), ("call", "c", "user_connect", {"workflow_id": app}),
        ("call", "b", "collaboration_event", {"type": "mouse_move", "data": {"x": 5}}),
        ("disconnect", "b"),
        ("wait", 1.0),
        ("call", "c", "collaboration_event", {"type": "graph_resync_request"}),
        ("disconnect", "c"),
    ], S)
    sockets.script(c, "not-joined", [
        ("connect", "a"),
        ("call", "a", "collaboration_event", {"type": "mouse_move", "data": {}}),
        ("call", "a", "graph_event", {"update": [1]}),
        ("call", "a", "get_online_user_avatars", {"workflow_ids": [app]}),
    ], S)


def sweep(c, anon, app: str):
    c.step("sweep:anonymous")
    with open(ROOT / "matrix.csv", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["surface"] == "http" and r["module"] == "collaboration"]
    for row in sorted(rows, key=lambda r: (r["path"], r["method"])):
        path = row["path"].replace("<uuid:app_id>", app)
        path = re.sub(r"<(\w+):(\w+)>", lambda m: NO_ID, path)
        anon.request(row["method"], path, json=None if row["method"] in ("GET", "DELETE") else {}, csrf=False, **E)


def run(c, ctx):
    login_b(c, ctx)
    owner = c.get("/console/api/account/profile").json()["id"]
    apps = []
    member = None
    try:
        c.step("setup")
        app = wf.create_app(c, f"parity zt {ctx.nonce}", "workflow")
        apps.append(app)
        wf.Draft(c, app).sync(app_graph())
        other = wf.create_app(c, f"parity zt chat {ctx.nonce}", "advanced-chat")
        apps.append(other)
        c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [MEMBER], "role": "editor", "language": "en-US"})
        member = next(m for m in c.get("/console/api/workspaces/current/members").json()["accounts"] if m["email"] == MEMBER)["id"]
        time.sleep(1)
        comments(c, app, member, owner)
        realtime(c, app, other)
        sweep(c, c.as_actor("anonymous"), app)
    finally:
        c.step("cleanup")
        if member:
            c.delete(f"/console/api/workspaces/current/members/{member}", expect=None)
        for app_id in apps:
            c.delete(f"/console/api/apps/{app_id}", expect=(204, 404))
