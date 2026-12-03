"""Flow (zq): Explore on the console, in workspace A (its models go through model-proxy).

  installed  the apps installed in the workspace (each app of the workspace is), one installed app read, pinned
             and unpinned, filtered by app id
  chat       a chat app through its installed app: meta, parameters, chat messages (streaming, blocking, stop),
             conversations (pin, rename, delete), messages, feedback, suggested questions, speech
  completion a completion app: completion messages (stop), more like this, saved messages
  workflow   a workflow app: run, stop
  recommend  recommended apps from the built-in copy (HOSTED_FETCH_APP_TEMPLATES_MODE=builtin), one app's
             detail, learn-dify, banners (their wording is each backend's own: see normalize-rules)
  trial      the trial-app routes (Community has no trial apps)
  sweep      every route without a session
"""

import csv
import importlib.util
import re
import time
from pathlib import Path

from paritylib import jobs, toolsteps, wf
from paritylib.config import ROOT

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
_here = Path(__file__).parent
NO_ID = "00000000-0000-0000-0000-000000000000"
THINK = 1.5


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), _here / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


web = _load("v-web-app")
service = web.service
SLOW = web.SLOW


def send(c, path, body, expect=(200,)):
    time.sleep(THINK)  # conversations sort on whole seconds
    return c.post(path, json=body, expect=expect)


def installed(c, apps: dict) -> dict:
    """Each app's installed app, read through the app filter (the whole list holds every app of the workspace, in an
    order that changes with use)."""
    c.step("installed")
    ids = {}
    for kind, (app, _code) in apps.items():
        rows = c.get("/console/api/installed-apps", params={"app_id": app}).json()["installed_apps"]
        if rows:
            ids[kind] = rows[0]["id"]
    c.get("/console/api/installed-apps", params={"app_id": NO_ID})
    chat = ids.get("chat", NO_ID)
    c.get(f"/console/api/installed-apps/{chat}", **E)
    for body in ({"is_pinned": True}, {"is_pinned": False}, {}, {"is_pinned": "x"}):
        c.patch(f"/console/api/installed-apps/{chat}", json=body, **E)
        c.get("/console/api/installed-apps", params={"app_id": apps["chat"][0]})
    c.get(f"/console/api/installed-apps/{NO_ID}", **E)
    c.patch(f"/console/api/installed-apps/{NO_ID}", json={"is_pinned": True}, **E)
    return ids


def chat(c, iid: str):
    B = f"/console/api/installed-apps/{iid}"
    c.step("chat:info")
    c.get(f"{B}/meta")
    c.get(f"{B}/parameters")
    c.step("chat:send")
    first = send(c, f"{B}/chat-messages", {"inputs": {"name": "An"}, "query": "Xin chào", "response_mode": "streaming",
                                            "conversation_id": "", "files": []})
    events = wf.sse_events(first)
    conversation = next((e.get("conversation_id") for e in events if e.get("conversation_id")), "")
    message = next((e.get("id") for e in events if e.get("event") == "message_end"), None)
    send(c, f"{B}/chat-messages", {"inputs": {"name": "An"}, "query": "Bạn tên gì?", "response_mode": "streaming",
                                   "conversation_id": conversation, "parent_message_id": message})
    send(c, f"{B}/chat-messages", {"inputs": {"name": "Bình"}, "query": "Chào buổi sáng", "response_mode": "blocking",
                                   "conversation_id": ""})
    send(c, f"{B}/chat-messages", {"inputs": {}, "query": "x", "response_mode": "streaming"}, expect=None)
    send(c, f"{B}/chat-messages", {"inputs": {"name": "An"}, "query": "x", "response_mode": "streaming", "conversation_id": NO_ID},
         expect=None)
    send(c, f"{B}/completion-messages", {"inputs": {"name": "An"}, "response_mode": "streaming"}, expect=None)
    c.step("chat:stop")
    time.sleep(THINK)
    running = c.start_async("slow-chat", "POST", f"{B}/chat-messages", json={
        "inputs": {"name": "An"}, "query": f"Kể chuyện {SLOW}", "response_mode": "streaming", "conversation_id": ""}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    c.post(f"{B}/chat-messages/{task}/stop", wait="slow-chat")
    running.join()
    c.post(f"{B}/chat-messages/{task}/stop", **E)

    c.step("chat:conversations")
    listed = c.get(f"{B}/conversations", params={"limit": 20}).json()
    rows = listed.get("data", [])
    c.get(f"{B}/conversations", params={"limit": 1})
    if rows:
        c.get(f"{B}/conversations", params={"limit": 20, "last_id": rows[0]["id"]})
    c.patch(f"{B}/conversations/{conversation}/pin", **E)
    c.get(f"{B}/conversations", params={"limit": 20, "pinned": "true"})
    c.get(f"{B}/conversations", params={"limit": 20, "pinned": "false"})
    c.patch(f"{B}/conversations/{conversation}/unpin", **E)
    c.patch(f"{B}/conversations/{NO_ID}/pin", **E)
    c.post(f"{B}/conversations/{conversation}/name", json={"name": "Đổi tên"})
    c.post(f"{B}/conversations/{NO_ID}/name", json={"name": "x"}, **E)

    c.step("chat:messages")
    page = c.get(f"{B}/messages", params={"conversation_id": conversation, "limit": 1}).json()
    if page.get("data"):
        c.get(f"{B}/messages", params={"conversation_id": conversation, "limit": 20, "first_id": page["data"][0]["id"]})
    c.get(f"{B}/messages", params={"conversation_id": NO_ID}, **E)
    c.get(f"{B}/messages", **E)
    if message:
        c.post(f"{B}/messages/{message}/feedbacks", json={"rating": "like", "content": "tốt"})
        c.post(f"{B}/messages/{message}/feedbacks", json={"rating": None})
        c.get(f"{B}/messages/{message}/suggested-questions", **E)
        c.get(f"{B}/messages/{message}/more-like-this", params={"response_mode": "blocking"}, **E)
        c.post(f"{B}/saved-messages", json={"message_id": message}, **E)
    c.post(f"{B}/messages/{NO_ID}/feedbacks", json={"rating": "like"}, **E)
    c.get(f"{B}/messages/{NO_ID}/suggested-questions", **E)

    c.step("chat:speech")
    c.post(f"{B}/text-to-audio", json={"text": "Xin chào"}, **E)
    c.post(f"{B}/audio-to-text", files={"file": ("a.mp3", b"ID3\x00\x00\x00", "audio/mpeg")}, **E)
    c.post(f"{B}/audio-to-text", **E)

    c.step("chat:delete")
    others = [row["id"] for row in rows if row["id"] != conversation]
    if others:
        c.delete(f"{B}/conversations/{others[-1]}", **E)
    c.delete(f"{B}/conversations/{NO_ID}", **E)
    c.get(f"{B}/conversations", params={"limit": 20})
    c.post(f"{B}/workflows/run", json={"inputs": {}}, **E)
    c.get(f"{B}/saved-messages", **E)


def completion(c, iid: str):
    B = f"/console/api/installed-apps/{iid}"
    c.step("completion:send")
    c.get(f"{B}/parameters")
    first = send(c, f"{B}/completion-messages", {"inputs": {"query": "Xin chào"}, "response_mode": "streaming", "files": []})
    message = next((e.get("id") for e in wf.sse_events(first) if e.get("event") == "message_end"), None)
    send(c, f"{B}/completion-messages", {"inputs": {"query": "Cảm ơn"}, "response_mode": "blocking"})
    send(c, f"{B}/completion-messages", {"inputs": {}, "response_mode": "blocking"}, expect=None)
    send(c, f"{B}/chat-messages", {"inputs": {"query": "x"}, "query": "x", "response_mode": "blocking"}, expect=None)
    c.step("completion:stop")
    time.sleep(THINK)
    running = c.start_async("slow-completion", "POST", f"{B}/completion-messages", json={
        "inputs": {"query": f"Kể chuyện {SLOW}"}, "response_mode": "streaming"}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    c.post(f"{B}/completion-messages/{task}/stop", wait="slow-completion")
    running.join()
    c.step("completion:more-like-this")
    if message:
        time.sleep(THINK)
        c.get(f"{B}/messages/{message}/more-like-this", params={"response_mode": "blocking"})
        time.sleep(THINK)
        c.get(f"{B}/messages/{message}/more-like-this", params={"response_mode": "streaming"})
        c.get(f"{B}/messages/{message}/more-like-this", params={"response_mode": "nonsense"}, **E)
    c.get(f"{B}/messages/{NO_ID}/more-like-this", params={"response_mode": "blocking"}, **E)
    c.step("completion:saved")
    if message:
        c.post(f"{B}/saved-messages", json={"message_id": message})
        c.post(f"{B}/saved-messages", json={"message_id": message})
        c.get(f"{B}/saved-messages", params={"limit": 20})
        c.get(f"{B}/saved-messages", params={"limit": 20, "last_id": message})
        c.post(f"{B}/messages/{message}/feedbacks", json={"rating": "dislike"})
        c.delete(f"{B}/saved-messages/{message}", **E)
        c.get(f"{B}/saved-messages", params={"limit": 20})
    c.post(f"{B}/saved-messages", json={"message_id": NO_ID}, **E)
    c.delete(f"{B}/saved-messages/{NO_ID}", **E)
    c.get(f"{B}/conversations", **E)
    c.get(f"{B}/messages/{message or NO_ID}/suggested-questions", **E)


def workflow(c, iid: str):
    B = f"/console/api/installed-apps/{iid}"
    c.step("workflow:run")
    c.get(f"{B}/parameters")
    c.get(f"{B}/meta", **E)
    time.sleep(1.1)
    running = c.start_async("slow-workflow", "POST", f"{B}/workflows/run", json={"inputs": {"name": "Bảo"}, "files": []}).wait_first()
    started = wf.sse_events(service.sse_text(running.lines))
    task = next((e.get("task_id") for e in started if e.get("task_id")), "none")
    time.sleep(1)  # the slow node's HTTP call has started: it belongs to the run, not to the next request
    c.post(f"{B}/workflows/tasks/{task}/stop", wait="slow-workflow")
    running.join()
    c.post(f"{B}/workflows/tasks/{task}/stop", **E)
    time.sleep(1.1)
    c.post(f"{B}/workflows/run", json={"inputs": {"name": "Cúc"}})
    c.post(f"{B}/workflows/run", json={"inputs": {}}, **E)
    c.post(f"{B}/chat-messages", json={"inputs": {}, "query": "x", "response_mode": "blocking"}, **E)
    c.post(f"{B}/completion-messages", json={"inputs": {}, "response_mode": "blocking"}, **E)


def recommend(c):
    c.step("recommend")
    listed = c.get("/console/api/explore/apps").json()
    for language in ("en-US", "vi-VN", "zh-Hans", "ja-JP"):
        c.get("/console/api/explore/apps", params={"language": language})
    first = (listed.get("recommended_apps") or [{}])[0].get("app_id")
    if first:
        c.get(f"/console/api/explore/apps/{first}")
    c.get(f"/console/api/explore/apps/{NO_ID}", **E)
    c.get("/console/api/explore/apps/learn-dify")
    c.get("/console/api/explore/apps/learn-dify", params={"language": "vi-VN"})
    c.get("/console/api/explore/banners")
    c.get("/console/api/explore/banners", params={"language": "vi-VN"})


def trial(c, app: str):
    c.step("trial")
    T = f"/console/api/trial-apps/{app}"
    for method, sub, body in (("GET", "", None), ("GET", "/agent-composer", None), ("POST", "/audio-to-text", None),
                              ("POST", "/chat-messages", {"inputs": {}, "query": "x", "response_mode": "blocking"}),
                              ("POST", "/chat-messages/t1/stop", {}),
                              ("POST", "/completion-messages", {"inputs": {}, "response_mode": "blocking"}),
                              ("GET", "/datasets", None), ("GET", "/export", None), ("POST", "/files/upload", None),
                              ("GET", f"/messages/{NO_ID}/suggested-questions", None), ("GET", "/parameters", None),
                              ("POST", "/remote-files/upload", {"url": "http://example.com/a.png"}), ("GET", "/site", None),
                              ("POST", "/text-to-audio", {"text": "x"}), ("GET", "/workflows", None),
                              ("POST", "/workflows/run", {"inputs": {}}), ("POST", "/workflows/tasks/t1/stop", {})):
        c.request(method, f"{T}{sub}", json=body, **E)
        c.request(method, f"/console/api/trial-apps/{NO_ID}{sub}", json=body, **E)


def sweep(c, anon, iid: str, app: str):
    c.step("sweep:anonymous")
    with open(ROOT / "matrix.csv", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["surface"] == "http" and r["module"] == "explore"]
    for row in sorted(rows, key=lambda r: (r["path"], r["method"])):
        path = re.sub(r"<uuid:installed_app_id>", iid, row["path"])
        path = re.sub(r"<uuid:app_id>", app, path)
        path = re.sub(r"<(\w+):(\w+)>", lambda m: NO_ID if m.group(1) == "uuid" else "t1", path)
        anon.request(row["method"], path, json=None if row["method"] == "GET" else {}, csrf=False, **E)


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        made = web.setup(c, ctx, apps)
        ids = installed(c, made)
        chat(c, ids.get("chat", NO_ID))
        completion(c, ids.get("completion", NO_ID))
        workflow(c, ids.get("workflow", NO_ID))
        recommend(c)
        trial(c, made["chat"][0])
        sweep(c, c.as_actor("anonymous"), ids.get("chat", NO_ID), made["chat"][0])
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
