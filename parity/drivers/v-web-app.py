"""Flow (v): the web app API (/api) a public chat, completion or workflow page uses: passport, app
settings, access mode, chat and completion messages (with stop), conversations (pin, rename,
delete), messages, feedback, suggested questions, more like this, saved messages, workflow runs
(with stop and events), file upload (local and remote URL), and the sign-in routes of web apps.
See flows/v-web-app.md."""

import importlib.util
import time
from pathlib import Path

from paritylib import wf
from paritylib.wf import FAKE_HTTP

_here = Path(__file__).parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), _here / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


basic = _load("t-basic-apps")
service = _load("u-service-api")
THINK_TIME = 1.5
SLOW = basic.SLOW
NO_ID = service.NO_ID


class WebApp:
    """One visitor's browser on a web app: its own cookies (no console session), and the app code and
    passport token on every request (X-App-Code, X-App-Passport [Hợp đồng])."""

    count = 0

    def __init__(self, c, code: str):
        WebApp.count += 1
        self.parent, self.code, self.token = c, code, None
        self._client = c.as_actor(f"visitor-{WebApp.count}")

    @property
    def c(self):
        self._client.step_name = self.parent.step_name  # requests carry the flow's current step
        return self._client

    def headers(self) -> dict:
        out = {"X-App-Code": self.code}
        if self.token:
            out["X-App-Passport"] = self.token
        return out

    def passport(self, **params):
        resp = self.c.get("/api/passport", params=params or None, headers={"X-App-Code": self.code}, expect=(200, 401, 403, 404))
        if resp.status_code == 200:
            self.token = resp.json().get("access_token")
        return resp

    def get(self, path, **kw):
        return self.c.get(path, headers=self.headers(), **kw)

    def post(self, path, **kw):
        return self.c.post(path, headers=self.headers(), **kw)

    def patch(self, path, **kw):
        return self.c.patch(path, headers=self.headers(), **kw)

    def delete(self, path, **kw):
        return self.c.delete(path, headers=self.headers(), **kw)

    def send(self, path, body, expect=(200,)):
        time.sleep(THINK_TIME)  # conversations sort on whole seconds (flow t)
        return self.post(path, json=body, expect=expect)


def site_code(c, app: str) -> str:
    return c.get(f"/console/api/apps/{app}").json()["site"]["code"]


def setup(c, ctx, apps: list) -> dict:
    c.step("setup:chat")
    chat = wf.create_app(c, f"parity v {ctx.nonce} chat", "chat")
    apps.append(chat)
    c.post(f"/console/api/apps/{chat}/model-config", json=basic.chat_config(
        file_upload={"image": {"enabled": True, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}}))
    c.step("setup:completion")
    completion = wf.create_app(c, f"parity v {ctx.nonce} completion", "completion")
    apps.append(completion)
    c.post(f"/console/api/apps/{completion}/model-config", json=basic.chat_config(
        pre_prompt="Dịch sang tiếng Anh, chỉ trả lời bản dịch: {{query}}", opening_statement="", suggested_questions=[],
        suggested_questions_after_answer={"enabled": False}, more_like_this={"enabled": True},
        user_input_form=[{"paragraph": {"label": "Câu cần dịch", "variable": "query", "required": True, "max_length": 500, "default": ""}}]))
    c.step("setup:workflow")
    workflow = wf.create_app(c, f"parity v {ctx.nonce} workflow", "workflow")
    apps.append(workflow)
    draft = wf.Draft(c, workflow)
    draft.sync(service.workflow_graph(slow=True), {})
    c.post(f"/console/api/apps/{workflow}/workflows/publish", json={})
    return {"chat": (chat, site_code(c, chat)), "completion": (completion, site_code(c, completion)),
            "workflow": (workflow, site_code(c, workflow))}


def public_info(c, web: WebApp, app: str):
    c.step("passport")
    WebApp(c, "notarealcode0000").passport()
    c.get("/api/site", expect=(401,))
    c.get("/api/site", headers={"X-App-Code": web.code}, expect=(401,))
    c.get("/api/site", headers={"X-App-Code": web.code, "Authorization": "Bearer x"}, expect=(401,))
    web.passport()
    c.step("app-info")
    web.get("/api/site")
    web.get("/api/parameters")
    web.get("/api/meta")
    c.get("/api/system-features")
    c.get("/api/webapp/access-mode", params={"appCode": web.code})
    c.get("/api/webapp/access-mode", params={"appId": app})
    c.get("/api/webapp/access-mode")
    web.get("/api/webapp/permission", params={"appId": app}, expect=(503,))  # no enterprise web app access service
    c.get("/api/login/status", params={"app_code": web.code})
    web.get("/api/login/status", params={"app_code": web.code})
    c.step("site-disabled")
    c.post(f"/console/api/apps/{app}/site-enable", json={"enable_site": False})
    web.get("/api/site", expect=(401, 403, 404))
    WebApp(c, web.code).passport()
    c.post(f"/console/api/apps/{app}/site-enable", json={"enable_site": True})


def chat(c, web: WebApp):
    c.step("chat:send")
    first = web.send("/api/chat-messages", {"inputs": {"name": "An"}, "query": "Xin chào", "response_mode": "streaming",
                                            "conversation_id": "", "files": []})
    events = wf.sse_events(first)
    conversation = next((e.get("conversation_id") for e in events if e.get("conversation_id")), "")
    message = next((e.get("id") for e in events if e.get("event") == "message_end"), None)
    web.send("/api/chat-messages", {"inputs": {"name": "An"}, "query": "Bạn tên gì?", "response_mode": "streaming",
                                    "conversation_id": conversation, "parent_message_id": message})
    web.send("/api/chat-messages", {"inputs": {"name": "Bình"}, "query": "Chào buổi sáng", "response_mode": "blocking",
                                    "conversation_id": ""})
    web.send("/api/chat-messages", {"inputs": {}, "query": "x", "response_mode": "streaming"}, expect=(400,))
    web.send("/api/chat-messages", {"inputs": {"name": "An"}, "query": "x", "response_mode": "streaming", "conversation_id": NO_ID},
             expect=(404,))
    web.send("/api/completion-messages", {"inputs": {"name": "An"}, "response_mode": "streaming"}, expect=(400,))
    c.step("chat:stop")
    time.sleep(THINK_TIME)
    running = web.c.start_async("slow-chat", "POST", "/api/chat-messages", headers=web.headers(), json={
        "inputs": {"name": "An"}, "query": f"Kể chuyện {SLOW}", "response_mode": "streaming", "conversation_id": ""}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    web.post(f"/api/chat-messages/{task}/stop", wait="slow-chat")
    running.join()
    web.post(f"/api/chat-messages/{task}/stop")

    c.step("conversations")
    listed = web.get("/api/conversations", params={"limit": 20}).json()
    web.get("/api/conversations", params={"limit": 1})
    rows = listed.get("data", [])
    if rows:
        web.get("/api/conversations", params={"limit": 20, "last_id": rows[0]["id"]})
    web.patch(f"/api/conversations/{conversation}/pin")
    web.get("/api/conversations", params={"limit": 20, "pinned": "true"})
    web.get("/api/conversations", params={"limit": 20, "pinned": "false"})
    web.patch(f"/api/conversations/{conversation}/pin")  # pinning twice
    web.patch(f"/api/conversations/{conversation}/unpin")
    web.patch(f"/api/conversations/{NO_ID}/pin", expect=(404,))
    web.post(f"/api/conversations/{conversation}/name", json={"name": "Đổi tên"})
    web.post(f"/api/conversations/{conversation}/name", json={"auto_generate": True}, expect=(200, 400))
    web.post(f"/api/conversations/{NO_ID}/name", json={"name": "x"}, expect=(404,))
    for sort in ("-updated_at", "created_at"):
        web.get("/api/conversations", params={"limit": 20, "sort_by": sort})

    c.step("messages")
    page = web.get("/api/messages", params={"conversation_id": conversation, "limit": 1}).json()
    if page.get("data"):
        web.get("/api/messages", params={"conversation_id": conversation, "limit": 20, "first_id": page["data"][0]["id"]})
    web.get("/api/messages", params={"conversation_id": NO_ID}, expect=(404,))
    c.step("feedback")
    if message:
        web.post(f"/api/messages/{message}/feedbacks", json={"rating": "like", "content": "tốt"})
        web.post(f"/api/messages/{message}/feedbacks", json={"rating": None})
        web.get(f"/api/messages/{message}/suggested-questions")
        web.get(f"/api/messages/{message}/more-like-this", params={"response_mode": "blocking"}, expect=(400, 403))
        web.post("/api/saved-messages", json={"message_id": message}, expect=(400, 403))
    web.post(f"/api/messages/{NO_ID}/feedbacks", json={"rating": "like"}, expect=(404,))
    web.get(f"/api/messages/{NO_ID}/suggested-questions", expect=(404,))

    c.step("another-browser")
    other = WebApp(c, web.code)
    other.passport()
    other.get("/api/conversations", params={"limit": 20})
    other.get("/api/messages", params={"conversation_id": conversation}, expect=(404,))
    other.post(f"/api/conversations/{conversation}/name", json={"name": "x"}, expect=(404,))

    c.step("files")
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\r"
           b"IDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")
    local = web.post("/api/files/upload", files={"file": ("diem.png", png, "image/png")}, expect=(200, 201)).json()
    web.post("/api/files/upload", expect=(400,))
    web.post("/api/remote-files/upload", json={"url": f"{FAKE_HTTP}/files/pixel.png"}, expect=(200, 201, 400))
    web.get(f"/api/remote-files/{FAKE_HTTP}/files/report.txt", expect=(200, 400))
    web.post("/api/remote-files/upload", json={"url": "not a url"}, expect=(400, 422))
    if local.get("id"):
        web.send("/api/chat-messages", {"inputs": {"name": "An"}, "query": "Ảnh này là gì?", "response_mode": "blocking",
                                        "files": [{"type": "image", "transfer_method": "local_file", "upload_file_id": local["id"]}]},
                 expect=(200, 400))

    c.step("speech")
    web.post("/api/text-to-audio", json={"text": "Xin chào"}, expect=(200, 400, 500))
    web.post("/api/audio-to-text", files={"file": ("a.mp3", b"ID3\x00\x00\x00", "audio/mpeg")}, expect=(200, 400, 413, 415, 500))

    c.step("conversations:delete")
    others = [row["id"] for row in rows if row["id"] != conversation]
    if others:
        web.delete(f"/api/conversations/{others[-1]}", expect=(200, 204))
    web.delete(f"/api/conversations/{NO_ID}", expect=(404,))
    web.get("/api/conversations", params={"limit": 20})


def completion(c, web: WebApp):
    c.step("completion:passport")
    web.passport()
    web.get("/api/parameters")
    c.step("completion:send")
    first = web.send("/api/completion-messages", {"inputs": {"query": "Xin chào"}, "response_mode": "streaming", "files": []})
    message = next((e.get("id") for e in wf.sse_events(first) if e.get("event") == "message_end"), None)
    web.send("/api/completion-messages", {"inputs": {"query": "Cảm ơn"}, "response_mode": "blocking"})
    web.send("/api/completion-messages", {"inputs": {}, "response_mode": "blocking"}, expect=(400,))
    web.send("/api/chat-messages", {"inputs": {"query": "x"}, "query": "x", "response_mode": "blocking"}, expect=(400,))
    c.step("completion:stop")
    time.sleep(THINK_TIME)
    running = web.c.start_async("slow-completion", "POST", "/api/completion-messages", headers=web.headers(), json={
        "inputs": {"query": f"Kể chuyện {SLOW}"}, "response_mode": "streaming"}).wait_first()
    task = next((wf.json.loads(x[5:]).get("task_id") for x in running.lines if x.startswith("data:")), "none")
    web.post(f"/api/completion-messages/{task}/stop", wait="slow-completion")
    running.join()
    c.step("completion:more-like-this")
    if message:
        time.sleep(THINK_TIME)
        web.get(f"/api/messages/{message}/more-like-this", params={"response_mode": "blocking"})
        time.sleep(THINK_TIME)
        web.get(f"/api/messages/{message}/more-like-this", params={"response_mode": "streaming"})
        web.get(f"/api/messages/{message}/more-like-this", params={"response_mode": "nonsense"}, expect=(400, 422))
    web.get(f"/api/messages/{NO_ID}/more-like-this", params={"response_mode": "blocking"}, expect=(404,))
    c.step("completion:saved")
    if message:
        web.post("/api/saved-messages", json={"message_id": message})
        web.post("/api/saved-messages", json={"message_id": message})  # saving twice
        web.get("/api/saved-messages", params={"limit": 20})
        web.get("/api/saved-messages", params={"limit": 20, "last_id": message})
        web.post(f"/api/messages/{message}/feedbacks", json={"rating": "dislike"})
        web.get("/api/saved-messages", params={"limit": 20})
        web.delete(f"/api/saved-messages/{message}", expect=(200, 204))
        web.get("/api/saved-messages", params={"limit": 20})
    web.post("/api/saved-messages", json={"message_id": NO_ID}, expect=(404,))
    web.get("/api/saved-messages", params={"limit": 20, "last_id": NO_ID})
    web.get("/api/conversations", expect=(400, 404))
    web.get(f"/api/messages/{message or NO_ID}/suggested-questions", expect=(400, 404))


def workflow(c, web: WebApp):
    c.step("workflow:passport")
    web.passport()
    web.get("/api/parameters")
    web.get("/api/site")
    c.step("workflow:run")
    time.sleep(1.1)
    running = web.c.start_async("slow-workflow", "POST", "/api/workflows/run", headers=web.headers(), json={
        "inputs": {"name": "Bảo"}, "files": []}).wait_first()
    started = wf.sse_events(service.sse_text(running.lines))
    task = next((e.get("task_id") for e in started if e.get("task_id")), "none")
    run = next((e.get("workflow_run_id") for e in started if e.get("workflow_run_id")), "none")
    time.sleep(1)  # the slow node's HTTP call has started: it belongs to the run, not to the next request
    web.get(f"/api/workflow/{task}/events", expect=(404,))  # the route takes the run id, not the task id
    web.post(f"/api/workflows/tasks/{task}/stop", wait="slow-workflow")
    running.join()
    web.post(f"/api/workflows/tasks/{task}/stop")
    time.sleep(1)  # the run is marked stopped just after the stream ends
    web.get(f"/api/workflow/{run}/events")
    time.sleep(1.1)
    web.post("/api/workflows/run", json={"inputs": {"name": "Cúc"}})
    web.post("/api/workflows/run", json={"inputs": {}}, expect=(200, 400))
    web.post("/api/chat-messages", json={"inputs": {}, "query": "x", "response_mode": "blocking"}, expect=(400,))
    web.get("/api/conversations", expect=(400, 404))


def sign_in(c, web: WebApp):
    c.step("sign-in")
    c.post("/api/login", json={"email": "nobody@example.com", "password": "eA==", "app_code": web.code}, expect=(400, 401, 403, 404))
    c.post("/api/email-code-login", json={"email": "nobody@example.com", "language": "en-US"}, expect=(200, 400, 401, 403, 404))
    c.post("/api/email-code-login/validity", json={"email": "nobody@example.com", "code": "123456", "token": "x"},
           expect=(400, 401, 403, 404))
    c.post("/api/forgot-password", json={"email": "nobody@example.com", "language": "en-US"}, expect=(200, 400, 401, 403, 404))
    c.post("/api/forgot-password/validity", json={"email": "nobody@example.com", "code": "123456", "token": "x"},
           expect=(400, 401, 403, 404))
    c.post("/api/forgot-password/resets", json={"token": "x", "new_password": "Abc12345", "password_confirm": "Abc12345"},
           expect=(400, 401, 403, 404))
    web.post("/api/logout", expect=(200, 401))


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        apps_ = setup(c, ctx, apps)
        chat_app, chat_code = apps_["chat"]
        web = WebApp(c, chat_code)
        public_info(c, web, chat_app)
        chat(c, web)
        completion(c, WebApp(c, apps_["completion"][1]))
        workflow(c, WebApp(c, apps_["workflow"][1]))
        sign_in(c, web)
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
