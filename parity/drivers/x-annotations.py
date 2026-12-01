"""Flow (x): annotations of a chat app, in the console and through the Service API: the reply switch
(an indexing job with its status), the score setting, adding (free and from a message), editing,
listing, counting, exporting, batch import from CSV, the reply a matching question gets, hit
histories, and deleting. See flows/x-annotations.md."""

import importlib.util
import time
from pathlib import Path

from paritylib import wf

_spec = importlib.util.spec_from_file_location("t_basic_apps", Path(__file__).with_name("t-basic-apps.py"))
basic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(basic)  # type: ignore[union-attr]

THINK_TIME = 1.5
NO_ID = "00000000-0000-0000-0000-000000000000"
EMBEDDING = {"embedding_provider_name": wf.PROVIDER, "embedding_model_name": "baai/bge-m3"}
# One row: rows of one import share their created_at second, and Dify lists ties in any order.
CSV = "question,answer\nHạng B lái xe gì?,Ô tô chở người đến 8 chỗ\n"


def wait_job(c, path: str):
    """Poll an annotation job until it leaves the waiting/processing states."""
    return c.poll(path, lambda body: body.get("job_status") not in ("waiting", "processing"), interval=1, timeout=120)


def chat(c, base: str, cfg: dict, query: str):
    time.sleep(THINK_TIME)
    return c.post(f"{base}/chat-messages", json={"response_mode": "streaming", "conversation_id": "", "query": query, "inputs": {"name": "An"},
                                                 "model_config": cfg, "parent_message_id": None, "files": []})


def console(c, ctx, app: str) -> dict:
    base = f"/console/api/apps/{app}"
    cfg = basic.chat_config()
    c.step("console:empty")
    c.get(f"{base}/annotation-setting")
    c.get(f"{base}/annotations", params={"page": 1, "limit": 20})
    c.get(f"{base}/annotations/count")
    c.post(f"{base}/annotation-reply/nonsense", json={"score_threshold": 0.9, **EMBEDDING}, expect=(400, 404))

    c.step("console:enable")
    job = c.post(f"{base}/annotation-reply/enable", json={"score_threshold": 0.9, **EMBEDDING}).json()
    wait_job(c, f"{base}/annotation-reply/enable/status/{job['job_id']}")
    c.get(f"{base}/annotation-reply/enable/status/{NO_ID}", expect=(400, 404))
    setting = c.get(f"{base}/annotation-setting").json()
    c.get(base)
    if setting.get("id"):
        c.post(f"{base}/annotation-settings/{setting['id']}", json={"score_threshold": 0.85})
    c.post(f"{base}/annotation-settings/{NO_ID}", json={"score_threshold": 0.85}, expect=(400, 404))
    c.get(f"{base}/annotation-setting")

    c.step("console:add")
    first = c.post(f"{base}/annotations", json={"question": "Giấy phép hạng A1 lái xe gì?", "answer": "Xe mô tô đến 125 cm3"}).json()
    time.sleep(1.1)  # annotations are listed newest first by whole seconds
    c.post(f"{base}/annotations", json={"question": "Học lái ở đâu?", "answer": "Tại cơ sở đào tạo"})
    c.post(f"{base}/annotations", json={"question": "", "answer": "x"}, expect=(400, 422))
    answered = chat(c, base, cfg, "Xin chào")
    message = next((e.get("id") for e in wf.sse_events(answered) if e.get("event") == "message_end"), None)
    if message:
        c.post(f"{base}/annotations", json={"message_id": message, "question": "Xin chào", "answer": "Chào anh/chị (đã sửa)"})
        c.get(f"{base}/messages/{message}")
    time.sleep(2)  # annotations are indexed by a background job

    c.step("console:list")
    c.get(f"{base}/annotations", params={"page": 1, "limit": 20})
    c.get(f"{base}/annotations", params={"page": 1, "limit": 1})
    c.get(f"{base}/annotations", params={"page": 1, "limit": 20, "keyword": "Học lái"})
    c.get(f"{base}/annotations/count")
    c.get(f"/console/api/apps/{app}/chat-conversations", params={"page": 1, "limit": 10, "annotation_status": "annotated"})
    c.get(f"/console/api/apps/{app}/chat-conversations", params={"page": 1, "limit": 10, "annotation_status": "not_annotated"})

    c.step("console:edit")
    c.post(f"{base}/annotations/{first['id']}", json={"question": "Giấy phép hạng A1 lái xe gì?", "answer": "Xe mô tô đến 125 cm3 (sửa)"})
    c.post(f"{base}/annotations/{NO_ID}", json={"question": "x", "answer": "y"}, expect=(400, 404))
    time.sleep(2)

    c.step("console:reply")
    hit = chat(c, base, cfg, "Giấy phép hạng A1 lái xe gì?")
    hit_message = next((e.get("id") for e in wf.sse_events(hit) if e.get("event") == "message_end"), None)
    chat(c, base, cfg, "Thời tiết hôm nay thế nào?")  # no annotation close enough: the model answers
    c.get(f"{base}/annotations/{first['id']}/hit-histories", params={"page": 1, "limit": 20})
    c.get(f"{base}/annotations/{NO_ID}/hit-histories", params={"page": 1, "limit": 20}, expect=(200, 404))
    if hit_message:
        c.get(f"{base}/messages/{hit_message}")
    c.get(f"{base}/annotations", params={"page": 1, "limit": 20})

    c.step("console:export-import")
    c.get(f"{base}/annotations/export")
    time.sleep(1.1)
    imported = c.post(f"{base}/annotations/batch-import", files={"file": ("annotations.csv", CSV.encode(), "text/csv")}).json()
    if imported.get("job_id"):
        wait_job(c, f"{base}/annotations/batch-import-status/{imported['job_id']}")
    c.post(f"{base}/annotations/batch-import", files={"file": ("x.txt", b"x", "text/plain")}, expect=(400, 415))
    c.get(f"{base}/annotations/batch-import-status/{NO_ID}", expect=(200, 400, 404))
    c.get(f"{base}/annotations", params={"page": 1, "limit": 20})
    c.get(f"{base}/annotations/count")
    return {"first": first["id"]}


def service(c, ctx, app: str, auth: dict, first: str):
    c.step("service:list")
    c.get("/v1/apps/annotations", params={"page": 1, "limit": 20}, headers=auth)
    c.get("/v1/apps/annotations", params={"page": 1, "limit": 20, "keyword": "Hạng B"}, headers=auth)
    c.step("service:add-edit")
    time.sleep(1.1)
    added = c.post("/v1/apps/annotations", json={"question": "Đổi bằng ở đâu?", "answer": "Tại cơ quan công an"}, headers=auth,
                   expect=(200, 201)).json()
    c.put(f"/v1/apps/annotations/{added['id']}", json={"question": "Đổi bằng ở đâu?", "answer": "Tại cơ quan công an cấp tỉnh"},
          headers=auth)
    c.put(f"/v1/apps/annotations/{NO_ID}", json={"question": "x", "answer": "y"}, headers=auth, expect=(400, 404))
    c.post("/v1/apps/annotations", json={"question": "x"}, headers=auth, expect=(400, 422))
    time.sleep(2)
    c.step("service:reply")
    time.sleep(THINK_TIME)
    c.post("/v1/chat-messages", json={"inputs": {"name": "An"}, "query": "Đổi bằng ở đâu?", "response_mode": "blocking",
                                      "user": f"parity-{ctx.nonce}"}, headers=auth)
    time.sleep(THINK_TIME)
    c.post("/v1/chat-messages", json={"inputs": {"name": "An"}, "query": "Hạng B lái xe gì?", "response_mode": "streaming",
                                      "user": f"parity-{ctx.nonce}"}, headers=auth)
    c.step("service:delete")
    c.delete(f"/v1/apps/annotations/{added['id']}", headers=auth, expect=(200, 204))
    c.delete(f"/v1/apps/annotations/{NO_ID}", headers=auth, expect=(400, 404))
    c.get("/v1/apps/annotations", params={"page": 1, "limit": 20}, headers=auth)

    c.step("service:switch")
    c.post("/v1/apps/annotation-reply/disable", json={}, headers=auth, expect=(422,))  # the switch body is required either way
    job = c.post("/v1/apps/annotation-reply/disable", json={"score_threshold": 0.9, **EMBEDDING}, headers=auth).json()
    if job.get("job_id"):
        c.poll(f"/v1/apps/annotation-reply/disable/status/{job['job_id']}", lambda b: b.get("job_status") not in ("waiting", "processing"),
               interval=1, timeout=120, headers=auth)
    job = c.post("/v1/apps/annotation-reply/enable", json={"score_threshold": 0.9, **EMBEDDING}, headers=auth).json()
    if job.get("job_id"):
        c.poll(f"/v1/apps/annotation-reply/enable/status/{job['job_id']}", lambda b: b.get("job_status") not in ("waiting", "processing"),
               interval=1, timeout=120, headers=auth)
    c.get(f"/v1/apps/annotation-reply/enable/status/{NO_ID}", headers=auth, expect=(400, 404))
    c.post("/v1/apps/annotation-reply/nonsense", json={"score_threshold": 0.9, **EMBEDDING}, headers=auth, expect=(400, 404, 422))


def cleanup_annotations(c, app: str, first: str):
    base = f"/console/api/apps/{app}"
    c.step("console:delete")
    c.delete(f"{base}/annotations/{first}", expect=(200, 204))
    c.delete(f"{base}/annotations/{NO_ID}", expect=(200, 204, 404))
    rows = c.get(f"{base}/annotations", params={"page": 1, "limit": 20}).json().get("data", [])
    if len(rows) > 1:
        c.delete(f"{base}/annotations", params={"annotation_id": rows[0]["id"]}, expect=(200, 204))
    c.get(f"{base}/annotations/count")
    c.delete(f"{base}/annotations", expect=(200, 204))
    c.get(f"{base}/annotations/count")
    c.step("console:disable")
    c.post(f"{base}/annotation-reply/disable", json={}, expect=(422,))
    job = c.post(f"{base}/annotation-reply/disable", json={"score_threshold": 0.9, **EMBEDDING}).json()
    if job.get("job_id"):
        wait_job(c, f"{base}/annotation-reply/disable/status/{job['job_id']}")
    c.get(f"{base}/annotation-setting")
    again = c.post(f"{base}/annotation-reply/disable", json={"score_threshold": 0.9, **EMBEDDING}).json()  # already off
    if again.get("job_id"):  # Dify queues no job then: its status stays "waiting" (polled 120 s once)
        time.sleep(2)
        c.get(f"{base}/annotation-reply/disable/status/{again['job_id']}")
    time.sleep(THINK_TIME)
    c.post(f"/console/api/apps/{app}/chat-messages", json={"response_mode": "streaming", "conversation_id": "", "query": "Xin chào",
                                                           "inputs": {"name": "An"}, "model_config": basic.chat_config(), "files": []})


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        c.step("setup")
        app = wf.create_app(c, f"parity x {ctx.nonce} chat", "chat")
        apps.append(app)
        c.post(f"/console/api/apps/{app}/model-config", json=basic.chat_config())
        auth = {"Authorization": f"Bearer {c.post(f'/console/api/apps/{app}/api-keys').json()['token']}"}
        ids = console(c, ctx, app)
        service(c, ctx, app, auth, ids["first"])
        cleanup_annotations(c, app, ids["first"])
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
