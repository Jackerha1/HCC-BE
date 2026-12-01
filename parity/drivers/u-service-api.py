"""Flow (u): the Service API (/v1, app keys) of every app type: app info, chat and completion
messages (blocking, streaming, stop), conversations (list, rename, variables, delete), messages,
feedback, suggested questions, files, end users, the speech routes without a speech model, and the
workflow routes (run, run detail, events, a given version, logs, stop), and where workflow and
chatflow streams put their keep-alive pings. See flows/u-service-api.md."""

import importlib.util
import time
from pathlib import Path

from paritylib import wf
from paritylib.wf import FAKE_HTTP, Graph, end_outputs, var

_spec = importlib.util.spec_from_file_location("t_basic_apps", Path(__file__).with_name("t-basic-apps.py"))
basic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(basic)  # type: ignore[union-attr]

THINK_TIME = 1.5
SLOW = basic.SLOW
NO_ID = "00000000-0000-0000-0000-000000000000"
CONVERSATION_VARIABLES = [
    {"id": "11111111-1111-4111-8111-111111111111", "name": "topic", "value_type": "string", "value": "chưa rõ", "description": "Chủ đề",
     "selector": ["conversation", "topic"]},
    {"id": "22222222-2222-4222-8222-222222222222", "name": "turns", "value_type": "number", "value": 0, "description": "",
     "selector": ["conversation", "turns"]},
]
FEATURES = {"opening_statement": "Chào bạn", "suggested_questions": ["Hỏi gì?"], "suggested_questions_after_answer": {"enabled": False},
            "text_to_speech": {"enabled": False, "voice": "", "language": ""}, "speech_to_text": {"enabled": False},
            "retriever_resource": {"enabled": False}, "sensitive_word_avoidance": {"enabled": False},
            "file_upload": {"enabled": False}}


def chatflow_graph() -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("tone", "select", required=False, options=["ngắn", "dài"])])
    g.node("assign", "assigner", "Ghi chủ đề", version="2", items=[
        {"variable_selector": ["conversation", "topic"], "input_type": "variable", "operation": "over-write", "value": ["sys", "query"]},
    ])
    g.node("answer", "answer", "Trả lời", variables=[], answer="Chủ đề: {{#conversation.topic#}} (lượt {{#sys.dialogue_count#}})")
    g.chain("start", "assign", "answer")
    return g.build()


def workflow_graph(slow: bool = False) -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("name")])
    if slow:
        g.node("slow", "http-request", "Chậm", method="get", url=f"{FAKE_HTTP}/slow?seconds=4",
               authorization={"type": "no-auth", "config": None}, headers="", params="", body={"type": "none", "data": []},
               timeout={"connect": 10, "read": 60, "write": 20})
    g.node("tpl", "template-transform", "Lời chào", template="Chào {{ name }}", variables=[wf.sel("start", "name")])
    g.node("end", "end", "Kết thúc", outputs=end_outputs(("greeting", "tpl", "output")))
    g.chain(*(["start", "slow", "tpl", "end"] if slow else ["start", "tpl", "end"]))
    return g.build()


TICK_SECONDS = 6  # four nodes of 6 s each: a run of 24 s that never goes 10 s without an event
SILENT_SECONDS = 25  # one node that answers after 25 s: two 10 s marks without any event


def wait_node(g: Graph, node: str, seconds: float):
    g.node(node, "http-request", "Chờ", method="get", url=f"{FAKE_HTTP}/slow?seconds={seconds:g}",
           authorization={"type": "no-auth", "config": None}, headers="", params="", body={"type": "none", "data": []},
           timeout={"connect": 10, "read": 60, "write": 20})


def ping_workflow_graph(ticks: int = 0, silent: float = 0) -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("name")])
    waits = [f"tick{i}" for i in range(ticks)] if ticks else ["wait"]
    for node in waits:
        wait_node(g, node, TICK_SECONDS if ticks else silent)
    g.node("end", "end", "Kết thúc", outputs=end_outputs(("status", waits[-1], "status_code")))
    g.chain("start", *waits, "end")
    return g.build()


def ping_chatflow_graph() -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[])
    wait_node(g, "wait", SILENT_SECONDS)
    g.node("answer", "answer", "Trả lời", variables=[], answer="Xong ({{#wait.status_code#}})")
    g.chain("start", "wait", "answer")
    return g.build()


def sse_text(lines: list[str]):
    return type("R", (), {"text": "\n".join(lines)})()


def app_key(c, app: str) -> dict:
    return {"Authorization": f"Bearer {c.post(f'/console/api/apps/{app}/api-keys').json()['token']}"}


def setup_apps(c, ctx, apps: list) -> dict:
    c.step("setup:chat")
    chat = wf.create_app(c, f"parity u {ctx.nonce} chat", "chat")
    apps.append(chat)
    c.post(f"/console/api/apps/{chat}/model-config", json=basic.chat_config())
    c.step("setup:completion")
    completion = wf.create_app(c, f"parity u {ctx.nonce} completion", "completion")
    apps.append(completion)
    c.post(f"/console/api/apps/{completion}/model-config", json=basic.chat_config(
        pre_prompt="Dịch sang tiếng Anh, chỉ trả lời bản dịch: {{query}}", opening_statement="", suggested_questions=[],
        suggested_questions_after_answer={"enabled": False}, more_like_this={"enabled": True},
        user_input_form=[{"paragraph": {"label": "Câu cần dịch", "variable": "query", "required": True, "max_length": 500, "default": ""}}]))
    c.step("setup:chatflow")
    chatflow = wf.create_app(c, f"parity u {ctx.nonce} chatflow", "advanced-chat")
    apps.append(chatflow)
    draft = wf.Draft(c, chatflow)
    draft.sync(chatflow_graph(), FEATURES, conversation_variables=CONVERSATION_VARIABLES)
    c.post(f"/console/api/apps/{chatflow}/workflows/publish", json={})
    c.step("setup:workflow")
    workflow = wf.create_app(c, f"parity u {ctx.nonce} workflow", "workflow")
    apps.append(workflow)
    wdraft = wf.Draft(c, workflow)
    wdraft.sync(workflow_graph(), {})
    c.post(f"/console/api/apps/{workflow}/workflows/publish", json={"marked_name": "v1"})
    first_version = c.get(f"/console/api/apps/{workflow}/workflows/publish").json()["id"]
    wdraft.read()
    wdraft.sync(workflow_graph(slow=True), {})
    c.post(f"/console/api/apps/{workflow}/workflows/publish", json={"marked_name": "v2 chậm"})
    c.step("setup:keys")
    return {"chat": (chat, app_key(c, chat)), "completion": (completion, app_key(c, completion)),
            "chatflow": (chatflow, app_key(c, chatflow)), "workflow": (workflow, app_key(c, workflow)), "first_version": first_version}


def app_info(c, auth: dict, chat: str):
    c.step("info")
    c.get("/v1/")
    c.get("/v1/info", headers=auth)
    c.get("/v1/parameters", headers=auth)
    c.get("/v1/meta", headers=auth)
    c.get("/v1/site", headers=auth)
    c.get("/v1/info", expect=(401,))
    c.get("/v1/info", headers={"Authorization": "Bearer app-notarealkeynotarealkey00"}, expect=(401,))
    c.get("/v1/info", headers={"Authorization": "Basic abc"}, expect=(401,))
    c.step("api-disabled")
    c.post(f"/console/api/apps/{chat}/api-enable", json={"enable_api": False})
    c.get("/v1/info", headers=auth, expect=(403,))
    c.post(f"/console/api/apps/{chat}/api-enable", json={"enable_api": True})


def send(c, auth: dict, path: str, body: dict, expect=(200,)):
    time.sleep(THINK_TIME)  # conversations sort on whole seconds (flow t)
    return c.post(path, json=body, headers=auth, expect=expect)


def chat_messages(c, ctx, auth: dict) -> dict:
    user, other = f"parity-{ctx.nonce}", f"parity-{ctx.nonce}-b"
    c.step("chat:send")
    first = send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "query": "Xin chào", "response_mode": "blocking", "user": user,
                                                 "conversation_id": ""}).json()
    conversation = first.get("conversation_id", "")
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "query": "Bạn tên gì?", "response_mode": "streaming", "user": user,
                                        "conversation_id": conversation})
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "Bình"}, "query": "Xin chào", "response_mode": "streaming", "user": other})
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "Chi"}, "query": "Chào buổi sáng", "response_mode": "blocking", "user": user,
                                        "auto_generate_name": False})
    c.step("chat:errors")
    send(c, auth, "/v1/chat-messages", {"inputs": {}, "query": "Xin chào", "response_mode": "blocking", "user": user}, expect=(400,))
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "response_mode": "blocking", "user": user}, expect=(400, 422))
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "query": "x", "response_mode": "blocking", "user": user,
                                        "conversation_id": NO_ID}, expect=(404,))
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "query": "x", "response_mode": "blocking", "user": other,
                                        "conversation_id": conversation}, expect=(404,))  # another user's conversation
    send(c, auth, "/v1/chat-messages", {"inputs": {"name": "An"}, "query": "x", "response_mode": "nonsense", "user": user}, expect=(400, 422))
    send(c, auth, "/v1/completion-messages", {"inputs": {"name": "An"}, "response_mode": "blocking", "user": user}, expect=(400,))
    c.step("chat:stop")
    time.sleep(THINK_TIME)
    running = c.start_async("slow-chat", "POST", "/v1/chat-messages", headers=auth, json={
        "inputs": {"name": "An"}, "query": f"Kể chuyện {SLOW}", "response_mode": "streaming", "user": user}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    c.post(f"/v1/chat-messages/{task}/stop", json={"user": user}, headers=auth, wait="slow-chat")
    running.join()
    c.post(f"/v1/chat-messages/{task}/stop", json={"user": user}, headers=auth)
    c.post(f"/v1/chat-messages/{task}/stop", json={}, headers=auth, expect=(400, 422))
    return {"user": user, "other": other, "conversation": conversation, "message": first.get("message_id")}


def conversations(c, auth: dict, chat: dict):
    user = chat["user"]
    c.step("conversations:list")
    listed = c.get("/v1/conversations", params={"user": user, "limit": 20}, headers=auth).json()
    c.get("/v1/conversations", params={"user": user, "limit": 1}, headers=auth)
    rows = listed.get("data", [])
    if rows:
        c.get("/v1/conversations", params={"user": user, "limit": 2, "last_id": rows[0]["id"]}, headers=auth)
    for sort in ("created_at", "-created_at", "updated_at", "-updated_at"):
        c.get("/v1/conversations", params={"user": user, "sort_by": sort}, headers=auth)
    c.get("/v1/conversations", params={"user": user, "sort_by": "name"}, headers=auth, expect=(400, 422))
    c.get("/v1/conversations", params={"user": user, "last_id": NO_ID}, headers=auth, expect=(404,))
    c.get("/v1/conversations", params={"user": user, "limit": 101}, headers=auth, expect=(400, 422))
    c.get("/v1/conversations", params={"user": chat["other"]}, headers=auth)
    c.get("/v1/conversations", params={"user": "nobody-yet"}, headers=auth)

    c.step("conversations:rename")
    conversation = chat["conversation"]
    c.post(f"/v1/conversations/{conversation}/name", json={"name": "Hội thoại đầu", "user": user}, headers=auth)
    c.post(f"/v1/conversations/{conversation}/name", json={"auto_generate": True, "user": user}, headers=auth, expect=(200, 400))
    c.post(f"/v1/conversations/{conversation}/name", json={"user": user}, headers=auth, expect=(400, 422))
    c.post(f"/v1/conversations/{NO_ID}/name", json={"name": "x", "user": user}, headers=auth, expect=(404,))
    c.get(f"/v1/conversations/{conversation}/variables", params={"user": user}, headers=auth, expect=(200, 400))

    c.step("messages")
    page = c.get("/v1/messages", params={"user": user, "conversation_id": conversation, "limit": 1}, headers=auth).json()
    messages = page.get("data", [])
    if messages:
        c.get("/v1/messages", params={"user": user, "conversation_id": conversation, "limit": 20, "first_id": messages[0]["id"]},
              headers=auth)
    c.get("/v1/messages", params={"user": user, "conversation_id": NO_ID}, headers=auth, expect=(404,))
    c.get("/v1/messages", params={"user": user}, headers=auth, expect=(400, 422))
    c.get("/v1/messages", params={"user": user, "conversation_id": conversation, "first_id": NO_ID}, headers=auth, expect=(404,))

    c.step("feedback")
    message = chat["message"]
    c.post(f"/v1/messages/{message}/feedbacks", json={"rating": "like", "user": user, "content": "hay"}, headers=auth)
    c.post(f"/v1/messages/{message}/feedbacks", json={"rating": "dislike", "user": user}, headers=auth)
    feedbacks = c.get("/v1/app/feedbacks", headers=auth).json().get("data") or [{}]
    c.get("/v1/app/feedbacks", params={"page": 1, "limit": 1}, headers=auth)
    c.post(f"/v1/messages/{message}/feedbacks", json={"rating": None, "user": user}, headers=auth)
    c.post(f"/v1/messages/{message}/feedbacks", json={"rating": "like", "user": chat["other"]}, headers=auth, expect=(404,))
    c.post(f"/v1/messages/{NO_ID}/feedbacks", json={"rating": "like", "user": user}, headers=auth, expect=(404,))
    c.get("/v1/app/feedbacks", headers=auth)

    c.step("suggested")
    c.get(f"/v1/messages/{message}/suggested", params={"user": user}, headers=auth)
    c.get(f"/v1/messages/{NO_ID}/suggested", params={"user": user}, headers=auth, expect=(404,))

    c.step("end-user")
    if feedbacks[0].get("from_end_user_id"):  # the Service API shows end user ids only on feedback rows
        c.get(f"/v1/end-users/{feedbacks[0]['from_end_user_id']}", headers=auth)
    c.get(f"/v1/end-users/{NO_ID}", headers=auth, expect=(404,))

    c.step("conversations:delete")
    others = [row["id"] for row in rows if row["id"] != conversation]
    if others:
        c.delete(f"/v1/conversations/{others[-1]}", json={"user": user}, headers=auth, expect=(200, 204))
    c.delete(f"/v1/conversations/{NO_ID}", json={"user": user}, headers=auth, expect=(404,))
    c.get("/v1/conversations", params={"user": user}, headers=auth)


def files_and_speech(c, auth: dict, user: str):
    c.step("files")
    text = c.post("/v1/files/upload", files={"file": ("ghi-chu.txt", "Ghi chú thử.".encode(), "text/plain")}, data={"user": user},
                  headers=auth, expect=(200, 201)).json()
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\r"
           b"IDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")
    image = c.post("/v1/files/upload", files={"file": ("diem.png", png, "image/png")}, data={"user": user}, headers=auth,
                   expect=(200, 201)).json()
    c.post("/v1/files/upload", data={"user": user}, headers=auth, expect=(400,))
    c.post("/v1/files/upload", files={"file": ("x.exe", b"MZ", "application/octet-stream")}, data={"user": user}, headers=auth,
           expect=(201,))  # the Service API takes any extension
    for uploaded in (text, image):
        if uploaded.get("id"):
            c.get(f"/v1/files/{uploaded['id']}/preview", headers=auth, expect=(200, 403, 404))
            c.get(f"/v1/files/{uploaded['id']}/preview", params={"as_attachment": "true"}, headers=auth, expect=(200, 403, 404))
    c.get(f"/v1/files/{NO_ID}/preview", headers=auth, expect=(404,))
    c.step("speech")
    c.post("/v1/text-to-audio", json={"text": "Xin chào", "user": user}, headers=auth, expect=(200, 400, 500))
    c.post("/v1/audio-to-text", files={"file": ("a.mp3", b"ID3\x00\x00\x00", "audio/mpeg")}, data={"user": user}, headers=auth,
           expect=(200, 400, 413, 415, 500))


def completion(c, ctx, auth: dict):
    user = f"parity-{ctx.nonce}"
    c.step("completion:send")
    blocking = send(c, auth, "/v1/completion-messages", {"inputs": {"query": "Xin chào"}, "response_mode": "blocking", "user": user}).json()
    send(c, auth, "/v1/completion-messages", {"inputs": {"query": "Cảm ơn"}, "response_mode": "streaming", "user": user})
    send(c, auth, "/v1/completion-messages", {"inputs": {}, "response_mode": "blocking", "user": user}, expect=(400,))
    send(c, auth, "/v1/chat-messages", {"inputs": {"query": "x"}, "query": "x", "response_mode": "blocking", "user": user}, expect=(400,))
    c.step("completion:stop")
    time.sleep(THINK_TIME)
    running = c.start_async("slow-completion", "POST", "/v1/completion-messages", headers=auth, json={
        "inputs": {"query": f"Kể chuyện {SLOW}"}, "response_mode": "streaming", "user": user}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    c.post(f"/v1/completion-messages/{task}/stop", json={"user": user}, headers=auth, wait="slow-completion")
    running.join()
    c.step("completion:history")
    message = blocking.get("message_id")
    if message:
        c.post(f"/v1/messages/{message}/feedbacks", json={"rating": "like", "user": user}, headers=auth)
        c.get(f"/v1/messages/{message}/suggested", params={"user": user}, headers=auth, expect=(200, 400))
    c.get("/v1/conversations", params={"user": user}, headers=auth, expect=(200, 400))
    c.get("/v1/messages", params={"user": user, "conversation_id": NO_ID}, headers=auth, expect=(400, 404))
    c.get("/v1/parameters", headers=auth)
    c.get("/v1/info", headers=auth)


def chatflow(c, ctx, app: str, auth: dict):
    user = f"parity-{ctx.nonce}"
    c.step("chatflow:send")
    first = send(c, auth, "/v1/chat-messages", {"inputs": {"tone": "ngắn"}, "query": "Giấy phép", "response_mode": "blocking",
                                                 "user": user, "conversation_id": ""}).json()
    conversation = first.get("conversation_id", "")
    send(c, auth, "/v1/chat-messages", {"inputs": {}, "query": "Học lái", "response_mode": "streaming", "user": user,
                                        "conversation_id": conversation})
    workflow_id = c.get(f"/console/api/apps/{app}/workflows/publish").json()["id"]
    send(c, auth, "/v1/chat-messages", {"inputs": {}, "query": "Theo phiên bản", "response_mode": "blocking", "user": user,
                                        "workflow_id": workflow_id})
    send(c, auth, "/v1/chat-messages", {"inputs": {}, "query": "x", "response_mode": "blocking", "user": user, "workflow_id": NO_ID},
         expect=(400, 404))
    c.step("chatflow:variables")
    c.get(f"/v1/conversations/{conversation}/variables", params={"user": user}, headers=auth)
    c.get(f"/v1/conversations/{conversation}/variables", params={"user": user, "limit": 1}, headers=auth)
    c.get(f"/v1/conversations/{conversation}/variables", params={"user": user, "variable_name": "turns"}, headers=auth)
    topic = CONVERSATION_VARIABLES[0]["id"]
    turns = CONVERSATION_VARIABLES[1]["id"]
    c.put(f"/v1/conversations/{conversation}/variables/{topic}", json={"value": "Đổi chủ đề", "user": user}, headers=auth)
    c.put(f"/v1/conversations/{conversation}/variables/{turns}", json={"value": "không phải số", "user": user}, headers=auth,
          expect=(400,))
    c.put(f"/v1/conversations/{conversation}/variables/{NO_ID}", json={"value": "x", "user": user}, headers=auth, expect=(404,))
    c.get(f"/v1/conversations/{conversation}/variables", params={"user": user}, headers=auth)
    c.get(f"/v1/conversations/{NO_ID}/variables", params={"user": user}, headers=auth, expect=(404,))
    send(c, auth, "/v1/chat-messages", {"inputs": {}, "query": "Sau khi sửa", "response_mode": "blocking", "user": user,
                                        "conversation_id": conversation})
    c.step("chatflow:console")
    c.get(f"/console/api/apps/{app}/conversation-variables", params={"conversation_id": conversation})
    c.get(f"/console/api/apps/{app}/chat-conversations", params={"page": 1, "limit": 10})
    c.get(f"/console/api/apps/{app}/chat-messages", params={"conversation_id": conversation, "limit": 10})
    c.get("/v1/meta", headers=auth)
    c.get("/v1/parameters", headers=auth)


def workflow(c, ctx, app: str, auth: dict, first_version: str):
    user = f"parity-{ctx.nonce}"
    c.step("workflow:run")
    first = c.post("/v1/workflows/run", json={"inputs": {"name": "Bảo"}, "response_mode": "streaming", "user": user}, headers=auth)
    run = wf.run_id(first)
    c.get(f"/v1/workflows/run/{run}", headers=auth)
    c.get(f"/v1/workflow/{run}/events", params={"user": user}, headers=auth, expect=(200, 400, 404))
    c.get(f"/v1/workflows/run/{NO_ID}", headers=auth, expect=(404,))
    time.sleep(1.1)
    c.post(f"/v1/workflows/{first_version}/run", json={"inputs": {"name": "Cúc"}, "response_mode": "blocking", "user": user}, headers=auth)
    c.post(f"/v1/workflows/{NO_ID}/run", json={"inputs": {"name": "x"}, "response_mode": "blocking", "user": user}, headers=auth,
           expect=(400, 404))
    c.post("/v1/workflows/run", json={"inputs": {"name": "x"}, "response_mode": "blocking"}, headers=auth, expect=(200, 400, 422))
    c.step("workflow:stop")
    time.sleep(1.1)  # app logs sort on whole seconds: keep the stopped run apart from the previous one
    running = c.start_async("slow-workflow", "POST", "/v1/workflows/run", headers=auth, json={
        "inputs": {"name": "Dũng"}, "response_mode": "streaming", "user": user}).wait_first()
    task = next((e.get("task_id") for e in wf.sse_events(sse_text(running.lines)) if e.get("task_id")), "none")
    time.sleep(1)
    c.post(f"/v1/workflows/tasks/{task}/stop", json={"user": user}, headers=auth, wait="slow-workflow")
    stopped = running.join()
    stopped_run = next((e.get("workflow_run_id") for e in wf.sse_events(sse_text(stopped.splitlines())) if e.get("workflow_run_id")), None)
    if stopped_run:  # the run is marked stopped just after the stream ends
        c.poll(f"/v1/workflows/run/{stopped_run}", lambda body: body.get("status") != "running", interval=0.5, timeout=30, headers=auth)
    c.post(f"/v1/workflows/tasks/{task}/stop", json={"user": user}, headers=auth)
    c.step("workflow:logs")
    c.get("/v1/workflows/logs", headers=auth)
    c.get("/v1/workflows/logs", params={"page": 1, "limit": 1}, headers=auth)
    c.get("/v1/workflows/logs", params={"status": "succeeded"}, headers=auth)
    c.get("/v1/workflows/logs", params={"status": "stopped"}, headers=auth)
    c.get("/v1/workflows/logs", params={"created_by_end_user_session_id": user}, headers=auth)
    c.get("/v1/workflows/logs", params={"keyword": "Bao"}, headers=auth)
    c.step("workflow:mode-errors")
    c.post("/v1/chat-messages", json={"inputs": {}, "query": "x", "response_mode": "blocking", "user": user}, headers=auth, expect=(400,))
    c.get("/v1/conversations", params={"user": user}, headers=auth, expect=(400, 404))
    c.get("/v1/parameters", headers=auth)
    c.get("/v1/site", headers=auth)


def pings(c, ctx, apps: list):
    """Streams that run past 20 s: where the workflow and chatflow streams put their keep-alive pings."""
    user = f"parity-{ctx.nonce}"
    c.step("ping:setup")
    workflow = wf.create_app(c, f"parity u {ctx.nonce} ping workflow", "workflow")
    apps.append(workflow)
    draft = wf.Draft(c, workflow)
    draft.sync(ping_workflow_graph(ticks=4), {})
    c.post(f"/console/api/apps/{workflow}/workflows/publish", json={"marked_name": "nhịp đều"})
    ticking = c.get(f"/console/api/apps/{workflow}/workflows/publish").json()["id"]
    draft.read()
    draft.sync(ping_workflow_graph(silent=SILENT_SECONDS), {})
    c.post(f"/console/api/apps/{workflow}/workflows/publish", json={"marked_name": "im lặng"})
    chatflow = wf.create_app(c, f"parity u {ctx.nonce} ping chatflow", "advanced-chat")
    apps.append(chatflow)
    wf.Draft(c, chatflow).sync(ping_chatflow_graph(), FEATURES)
    c.post(f"/console/api/apps/{chatflow}/workflows/publish", json={})
    workflow_auth, chatflow_auth = app_key(c, workflow), app_key(c, chatflow)
    c.step("ping:workflow")
    c.post("/v1/workflows/run", json={"inputs": {"name": "Én"}, "response_mode": "streaming", "user": user}, headers=workflow_auth)
    time.sleep(THINK_TIME)
    c.post(f"/v1/workflows/{ticking}/run", json={"inputs": {"name": "Én"}, "response_mode": "streaming", "user": user},
           headers=workflow_auth)
    c.step("ping:chatflow")
    c.post("/v1/chat-messages", json={"inputs": {}, "query": "Chờ một chút", "response_mode": "streaming", "user": user},
           headers=chatflow_auth)


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        setup = setup_apps(c, ctx, apps)
        chat_app, chat_auth = setup["chat"]
        app_info(c, chat_auth, chat_app)
        chat = chat_messages(c, ctx, chat_auth)
        conversations(c, chat_auth, chat)
        files_and_speech(c, chat_auth, chat["user"])
        completion(c, ctx, setup["completion"][1])
        chatflow(c, ctx, *setup["chatflow"])
        workflow(c, ctx, setup["workflow"][0], setup["workflow"][1], setup["first_version"])
        pings(c, ctx, apps)
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
