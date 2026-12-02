"""Flow (zd): runs of a published `agent` app through the Service API in workspace B. The agent has the built-in
`time` tool, a keyword knowledge base and configuration files; it answers with the tool, writes and reads a
file in its sandbox, searches the knowledge base, answers in blocking mode, and is stopped mid-run while the
console reads its sandbox. Each run goes through Dify's agent backend: execution binding, sandbox jobs, and the
inner API it calls back (model, tool, knowledge, configuration, files) on the recorder side ports 5020-5024."""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.agentsteps import MODEL, chat, register_model, settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
D = "/console/api/datasets"
DOC = ("Điều 1. Lệ phí cấp giấy phép lái xe\n\nLệ phí cấp mới giấy phép lái xe là 135.000 đồng.\n\n"
       "Điều 2. Thời hạn\n\nGiấy phép lái xe hạng B có thời hạn 10 năm.\n")
TIME_TOOL = {"enabled": True, "provider_type": "builtin", "provider": "time", "provider_id": "time", "tool_name": "current_time",
             "name": "current_time", "description": "Lấy thời gian hiện tại", "credential_type": "unauthorized", "runtime_parameters": {}}


def knowledge_base(c, ctx) -> str | None:
    c.step("knowledge")
    # a fixed name: the agent reads it in its search results, and the model answers are cached by prompt
    ds = c.post(D, json={"name": "parity zd kho GPLX"}).json()["id"]
    f = c.post("/console/api/files/upload", files={"file": ("le-phi.txt", DOC.encode(), "text/plain")}).json()
    batch = c.post(f"{D}/{ds}/documents", json={
        "data_source": {"type": "upload_file", "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": [f["id"]]}}},
        "indexing_technique": "economy", "process_rule": {"mode": "automatic"}, "doc_form": "text_model", "doc_language": "Vietnamese",
        "retrieval_model": {"search_method": "keyword_search", "top_k": 3, "score_threshold_enabled": False, "reranking_enable": False}}
    ).json().get("batch")
    c.poll(f"{D}/{ds}/batch/{batch}/indexing-status",
           lambda d: d.get("data") and all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=2)
    return ds


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents, datasets = [], []
    try:
        ds = knowledge_base(c, ctx)
        datasets.append(ds)

        c.step("create")
        agent = c.post(AG, json={"name": f"parity zd {ctx.nonce}", "description": "Trợ lý chạy thử"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        c.get(f"{base}/composer/candidates", **E)
        soul = c.get(f"{base}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = ("Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt. Khi được hỏi giờ, "
                                          "dùng công cụ current_time. Khi được hỏi về lệ phí hay thời hạn giấy phép lái xe, "
                                          "tra kho tri thức.")
        soul["model"] = MODEL
        soul["tools"]["dify_tools"] = [TIME_TOOL]
        soul["knowledge"]["sets"] = [{"id": "gplx", "name": "Giấy phép lái xe", "description": "Lệ phí và thời hạn GPLX",
                                      "datasets": [{"id": ds, "name": "parity zd kho GPLX"}], "query": {"mode": "generated_query"},
                                      "retrieval": {"mode": "multiple", "top_k": 3, "reranking_enable": False,
                                                    "reranking_mode": "weighted_score"}}]
        c.post(f"{base}/composer/validate", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul},
               **E)
        c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}, **E)
        c.get(f"{base}/composer")
        c.post(f"{base}/publish", json={})
        c.post(f"{base}/api-enable", json={"enable_api": True})
        key = c.post(f"{base}/api-keys", json={}).json()
        auth = {"Authorization": f"Bearer {key['token']}"}
        user = f"parity-{ctx.nonce}"

        c.step("run:tool")
        message, conversation = chat(c, auth, user, "Bây giờ là mấy giờ (múi giờ Asia/Ho_Chi_Minh)?")
        settle()
        c.step("run:sandbox-file")
        chat(c, auth, user, "Ghi một tệp ghi-chu.txt trong thư mục làm việc với nội dung 'Hồ sơ GPLX đã nộp', rồi đọc lại tệp đó.",
             conversation)
        settle()
        c.step("run:knowledge")
        chat(c, auth, user, "Lệ phí cấp mới giấy phép lái xe là bao nhiêu?", conversation)
        settle()
        c.step("run:produce-file")
        chat(c, auth, user, "Tạo tệp tom-tat-gplx.txt gồm 3 bước của thủ tục cấp giấy phép lái xe, rồi gửi tôi đường dẫn tải tệp đó.",
             conversation)
        settle()
        c.step("run:input-file")
        time.sleep(1.1)
        up = c.post("/v1/files/upload", data={"user": user}, headers=auth, csrf=False,
                    files={"file": ("ho-so.txt", "Hồ sơ gồm: đơn đề nghị, giấy khám sức khỏe, ảnh 3x4.\n".encode(), "text/plain")}, **E)
        upload_id = (up.json() if up.status_code < 300 else {}).get("id")
        chat(c, auth, user, "Đọc tệp đính kèm và cho biết hồ sơ gồm những gì.", None,
             files=[{"type": "document", "transfer_method": "local_file", "upload_file_id": upload_id}] if upload_id else [])
        settle()
        c.step("run:blocking")
        chat(c, auth, user, "Giấy phép lái xe hạng B có thời hạn bao lâu?", None, mode="blocking")
        settle()

        c.step("run:stop")
        time.sleep(1.1)
        running = c.start_async("stop:run", "POST", "/v1/chat-messages", headers=auth,
                                json={"inputs": {}, "query": "Chạy lệnh `sleep 20` trong shell, đợi nó xong rồi trả lời 'xong'.",
                                      "user": user, "response_mode": "streaming"}).wait_first()
        first = wf.sse_events(type("R", (), {"text": "\n".join(running.lines)})())
        task = next((e.get("task_id") for e in first if e.get("task_id")), None)
        c.post(f"/v1/chat-messages/{task}/stop", json={"user": user}, headers=auth, csrf=False, wait="stop:run", **E)
        running.join()
        settle()
        c.post("/v1/chat-messages/khong-co-task/stop", json={"user": user}, headers=auth, csrf=False, **E)

        c.step("build-sandbox")
        # the sandbox routes read the binding of the console preview or of the build chat; this edition has neither
        # (console preview 403), so they answer that the caller has no binding
        c.post(f"{base}/build-draft/checkout", json={}, **E)
        c.get(f"{base}/sandbox", params={"caller_type": "build_draft", "caller_id": agent["id"]}, **E)
        c.delete(f"{base}/build-draft", **E)

        c.step("after")
        c.get(f"{base}/logs", params={"page": 1, "limit": 20}, **E)
        if conversation:
            c.get(f"{base}/logs/{conversation}/messages", params={"page": 1, "limit": 20}, **E)
            c.get(f"{base}/sandbox", params={"caller_type": "conversation", "caller_id": conversation}, **E)
            c.get(f"{base}/sandbox/files", params={"caller_type": "conversation", "caller_id": conversation, "path": "."}, **E)
            c.get(f"{base}/sandbox/files/read", params={"caller_type": "conversation", "caller_id": conversation,
                                                        "path": "ghi-chu.txt"}, **E)
            c.post(f"{base}/sandbox/files/download", json={"caller_type": "conversation", "caller_id": conversation,
                                                            "path": "ghi-chu.txt"}, **E)
        if message:
            c.get(f"{base}/messages/{message}", **E)
        c.get(f"{base}/statistics/summary", **E)
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
        for d in datasets:
            c.delete(f"{D}/{d}", **E)
        settle()
        toolsteps.cleanup_b(c)
