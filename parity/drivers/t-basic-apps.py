"""Flow (t): apps configured without a workflow (chat, completion, agent-chat) in the console: create,
edit, star, list, model configuration, the debugger (chat and completion, streaming and blocking,
moderation, stop), conversations and messages, feedback, statistics, site and API switches, copy,
DSL export/import, tracing switch, prompt templates and the speech routes without a speech model.
See flows/t-basic-apps.md."""

import time

from paritylib import apppkg, wf

LONG = "[[parity:long-stream]]"  # model-proxy: a synthetic answer of about 980 characters in 10 chunks
LONG_FLAGGED = "[[parity:long-stream-flagged]]"  # the same with "cấm" in the 6th chunk
LONG_FLAGGED_TAIL = "[[parity:long-stream-flagged-tail]]"  # the same with "cấm" in the last (10th) chunk
THINK_TIME = 1.5  # Dify mixes up history for turns < 1 s apart (flow c)
# Apps are listed by created_at in whole seconds; Dify fills it from the database clock on one path
# and from the application clock on another, so two apps made within a second come back in either
# order (t replay into HCC-BE: "pending" before "completion"). Each app gets a second of its own.
APART = 1.1
MODEL = {"provider": wf.PROVIDER, "name": "google/gemma-4-31b-it", "mode": "chat",
         "completion_params": {"temperature": 0, "max_tokens": 128}}
SLOW = "[[parity:slow-stream]]"  # model-proxy answers this one slowly (see model-proxy/server.py)
TICK = "[[parity:tick-stream]]"  # five chunks 6 s apart: over 20 s, never 10 s of silence
SILENT = "[[parity:silent-stream]]"  # two chunks 22 s apart
STATS = ("daily-conversations", "daily-end-users", "daily-messages", "token-costs", "average-session-interactions",
         "user-satisfaction-rate", "average-response-time", "tokens-per-second")


def chat_config(**over) -> dict:
    """A model configuration as the console's app editor saves it [Hợp đồng: field names]."""
    cfg = {
        "pre_prompt": "Bạn là trợ lý của {{name}}. Trả lời ngắn trong một câu.",
        "prompt_type": "simple", "chat_prompt_config": {}, "completion_prompt_config": {},
        "user_input_form": [{"text-input": {"label": "Tên", "variable": "name", "required": True, "max_length": 48, "default": ""}}],
        "dataset_query_variable": "", "opening_statement": "Xin chào {{name}}", "suggested_questions": ["Hạng A1 là gì?"],
        "more_like_this": {"enabled": False}, "suggested_questions_after_answer": {"enabled": True},
        "speech_to_text": {"enabled": False}, "text_to_speech": {"enabled": False, "voice": "", "language": ""},
        "retriever_resource": {"enabled": True},
        "sensitive_word_avoidance": {"enabled": False, "type": "", "config": {}},
        "agent_mode": {"enabled": False, "max_iteration": 5, "strategy": "function_call", "tools": []},
        "model": MODEL,
        "dataset_configs": {"retrieval_model": "multiple", "top_k": 4, "reranking_enable": False, "datasets": {"datasets": []}},
        "file_upload": {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}},
        "external_data_tools": [],
    }
    cfg.update(over)
    return cfg


MODERATION = {"enabled": True, "type": "keywords", "config": {
    "keywords": "cấm\nbadword", "inputs_config": {"enabled": True, "preset_response": "Câu hỏi bị chặn"},
    "outputs_config": {"enabled": True, "preset_response": "Câu trả lời bị chặn"}}}


def debug_chat(c, base: str, cfg: dict, query: str, inputs: dict, conversation: str = "", parent=None, mode="streaming", expect=(200,)):
    # Conversations keep created_at/updated_at in whole seconds and lists sort on them, so two made in
    # the same second come back in either order: keep every turn in a second of its own.
    time.sleep(THINK_TIME)
    body = {"response_mode": mode, "conversation_id": conversation, "query": query, "inputs": inputs, "model_config": cfg,
            "parent_message_id": parent, "files": []}
    return c.post(f"{base}/chat-messages", json=body, expect=expect)


def first_event(resp) -> dict:
    events = wf.sse_events(resp)
    return events[0] if events else {}


def end_event(resp) -> dict:
    return next((e for e in wf.sse_events(resp) if e.get("event") == "message_end"), {})


def chat_app(c, ctx, apps: list) -> str:
    c.step("chat:create")
    app = wf.create_app(c, f"parity t {ctx.nonce} chat", "chat")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    c.get(base)

    c.step("chat:edit")
    c.put(base, json={"name": f"parity t {ctx.nonce} chat 2", "description": "Ứng dụng chat thử", "icon_type": "emoji", "icon": "🤖",
                      "icon_background": "#FFEAD5", "use_icon_as_answer_icon": True})
    c.post(f"{base}/name", json={"name": f"parity t {ctx.nonce} chat"})
    c.post(f"{base}/icon", json={"icon": "🦊", "icon_background": "#D5F5F6"})
    c.put(base, json={"name": "", "description": ""}, expect=(422,))  # an app needs a name

    c.step("chat:star")
    c.post(f"{base}/star")
    c.get("/console/api/apps/starred")
    c.post(f"{base}/star")  # starring twice
    c.delete(f"{base}/star")
    c.get("/console/api/apps/starred")

    c.step("chat:model-config")
    c.post(f"{base}/model-config", json={"pre_prompt": "x"}, expect=(400,))  # no model
    cfg = chat_config()
    c.post(f"{base}/model-config", json=cfg)
    c.get(base)

    c.step("chat:debug")
    first = debug_chat(c, base, cfg, "Xin chào", {"name": "An"})
    conversation, message = first_event(first).get("conversation_id", ""), end_event(first).get("id")
    second = debug_chat(c, base, cfg, "Bạn tên gì?", {"name": "An"}, conversation, message)
    debug_chat(c, base, cfg, "Xin chào", {"name": "Bình"}, mode="blocking")
    debug_chat(c, base, cfg, "Xin chào", {}, expect=(400,))  # required input missing
    debug_chat(c, base, cfg, "Xin chào", {"name": "An"}, conversation="00000000-0000-0000-0000-000000000000", expect=(404,))
    c.post(f"{base}/completion-messages", json={"response_mode": "streaming", "inputs": {}, "model_config": cfg}, expect=(404,))

    c.step("chat:moderation")
    moderated = chat_config(sensitive_word_avoidance=MODERATION)
    debug_chat(c, base, moderated, "Câu hỏi này bị cấm", {"name": "An"})
    debug_chat(c, base, moderated, "Xin chào", {"name": "An"})  # output moderation holds the answer back, then sends it whole
    debug_chat(c, base, moderated, "Câu hỏi này bị cấm", {"name": "An"}, mode="blocking")

    c.step("chat:moderation-long")
    # an answer longer than the output moderation buffer (MODERATION_BUFFER_SIZE, 300 characters), clean and
    # with a blocked word after the first buffer
    debug_chat(c, base, moderated, f"Kể dài {LONG}", {"name": "An"})
    flagged = debug_chat(c, base, moderated, f"Kể dài {LONG_FLAGGED}", {"name": "An"})
    tail = debug_chat(c, base, moderated, f"Kể dài {LONG_FLAGGED_TAIL}", {"name": "An"})
    debug_chat(c, base, moderated, f"Kể dài {LONG_FLAGGED}", {"name": "An"}, mode="blocking")
    for resp in (flagged, tail):  # what is kept of an answer replaced while it streamed
        if conversation_id := first_event(resp).get("conversation_id"):
            c.get(f"{base}/chat-messages", params={"conversation_id": conversation_id, "limit": 10})

    c.step("chat:stop")
    time.sleep(THINK_TIME)
    running = c.start_async("slow-chat", "POST", f"{base}/chat-messages", json={
        "response_mode": "streaming", "conversation_id": "", "query": f"Kể chuyện {SLOW}", "inputs": {"name": "An"}, "model_config": cfg,
        "parent_message_id": None, "files": []}).wait_first()
    task = next((line for line in running.lines if line.startswith("data:")), "")
    task_id = wf.json.loads(task[5:]).get("task_id") if task else "none"
    c.post(f"{base}/chat-messages/{task_id}/stop", wait="slow-chat")
    running.join()
    c.post(f"{base}/chat-messages/{task_id}/stop")  # the task has ended
    c.post(f"{base}/chat-messages/unknown-task/stop")

    c.step("chat:rate-limit")
    # one answer at a time (max_active_requests 1): a second request while the first one streams, from
    # the debugger and from the Service API
    edit = {"name": f"parity t {ctx.nonce} chat", "description": "Ứng dụng chat thử", "icon_type": "emoji", "icon": "🦊",
            "icon_background": "#D5F5F6", "use_icon_as_answer_icon": True}
    c.put(base, json={**edit, "max_active_requests": 1})
    key = {"Authorization": f"Bearer {c.post(f'{base}/api-keys').json()['token']}"}
    time.sleep(THINK_TIME)
    running = c.start_async("slow-limited", "POST", f"{base}/chat-messages", json={
        "response_mode": "streaming", "conversation_id": "", "query": f"Kể chuyện {SLOW}", "inputs": {"name": "An"}, "model_config": cfg,
        "parent_message_id": None, "files": []}).wait_first()
    task = next((line for line in running.lines if line.startswith("data:")), "")
    task_id = wf.json.loads(task[5:]).get("task_id") if task else "none"
    c.post(f"{base}/chat-messages", wait="slow-limited", expect=None, json={
        "response_mode": "streaming", "conversation_id": "", "query": "Xin chào", "inputs": {"name": "An"}, "model_config": cfg,
        "parent_message_id": None, "files": []})
    c.post("/v1/chat-messages", headers=key, wait="slow-limited", expect=None, json={
        "response_mode": "blocking", "conversation_id": "", "query": "Xin chào", "inputs": {"name": "An"}, "user": f"parity-t-{ctx.nonce}"})
    c.post(f"{base}/chat-messages/{task_id}/stop", wait="slow-limited")
    running.join()
    c.put(base, json={**edit, "max_active_requests": 0})

    c.step("chat:ping")
    # answers that stream for more than 20 s: where Dify puts its keep-alive pings
    debug_chat(c, base, cfg, f"Đếm chậm {TICK}", {"name": "An"})
    debug_chat(c, base, cfg, f"Chờ lâu {SILENT}", {"name": "An"})

    c.step("chat:disconnect")
    # the client goes away while the answer streams (a closed browser tab): what is kept afterwards
    user = f"parity-t-{ctx.nonce}"
    time.sleep(THINK_TIME)
    gone = c.start_async("slow-gone", "POST", f"{base}/chat-messages", disconnect=True, json={
        "response_mode": "streaming", "conversation_id": "", "query": f"Kể chuyện bỏ dở {SLOW}", "inputs": {"name": "An"},
        "model_config": cfg, "parent_message_id": None, "files": []})
    gone.join()
    time.sleep(THINK_TIME)
    api_gone = c.start_async("slow-gone-api", "POST", "/v1/chat-messages", headers=key, disconnect=True, json={
        "response_mode": "streaming", "conversation_id": "", "query": f"Kể chuyện bỏ dở {SLOW}", "inputs": {"name": "An"}, "user": user})
    api_gone.join()
    time.sleep(10)  # the slow answer (3 chunks, 4 s apart) has ended by now if it went on
    first = next((wf.json.loads(line[5:]) for line in gone.lines if line.startswith("data:")), {})
    if first.get("conversation_id"):
        c.get(f"{base}/chat-conversations/{first['conversation_id']}")
        c.get(f"{base}/chat-messages", params={"conversation_id": first["conversation_id"], "limit": 10})
    first = next((wf.json.loads(line[5:]) for line in api_gone.lines if line.startswith("data:")), {})
    if first.get("conversation_id"):
        c.get("/v1/messages", headers=key, params={"conversation_id": first["conversation_id"], "user": user, "limit": 10})

    c.step("chat:conversations")
    params = {"page": 1, "limit": 10, "sort_by": "-created_at", "annotation_status": "all"}
    listed = c.get(f"{base}/chat-conversations", params=params).json()
    c.get(f"{base}/chat-conversations", params={**params, "keyword": "Bạn tên"})
    c.get(f"{base}/chat-conversations", params={**params, "sort_by": "created_at", "limit": 2})
    c.get(f"{base}/chat-conversations", params={**params, "annotation_status": "annotated"})
    c.get(f"{base}/chat-conversations", params={**params, "start": "2020-01-01 00:00", "end": "2099-12-31 23:59"})
    c.get(f"{base}/chat-conversations/{conversation}")
    c.get(f"{base}/chat-conversations/00000000-0000-0000-0000-000000000000", expect=(404,))

    c.step("chat:messages")
    page = c.get(f"{base}/chat-messages", params={"conversation_id": conversation, "limit": 1}).json()
    if page.get("data"):
        c.get(f"{base}/chat-messages", params={"conversation_id": conversation, "limit": 10, "first_id": page["data"][0]["id"]})
    c.get(f"{base}/chat-messages", params={"conversation_id": "00000000-0000-0000-0000-000000000000"}, expect=(404,))
    second_end = end_event(second).get("id")
    c.get(f"{base}/messages/{second_end}")
    c.get(f"{base}/messages/00000000-0000-0000-0000-000000000000", expect=(404,))
    c.get(f"{base}/chat-messages/{second_end}/suggested-questions")

    c.step("chat:feedback")
    c.post(f"{base}/feedbacks", json={"message_id": second_end, "rating": "like"})
    c.get(f"{base}/messages/{second_end}")
    c.post(f"{base}/feedbacks", json={"message_id": second_end, "rating": "dislike", "content": "chưa đúng"})
    c.get(f"{base}/chat-conversations", params=params)
    c.post(f"{base}/feedbacks", json={"message_id": second_end, "rating": None})
    c.get(f"{base}/messages/{second_end}")
    c.post(f"{base}/feedbacks", json={"message_id": "00000000-0000-0000-0000-000000000000", "rating": "like"}, expect=(404,))

    c.step("chat:statistics")
    window = {"start": "2020-01-01 00:00", "end": "2099-12-31 23:59"}
    for name in STATS:  # average-response-time is a completion-app statistic: 404 for a chat app
        c.get(f"{base}/statistics/{name}", params=window, expect=(200, 404))
    c.get(f"{base}/statistics/daily-messages")

    c.step("chat:delete-conversation")
    others = [row["id"] for row in listed.get("data", []) if row["id"] != conversation]
    if others:
        c.delete(f"{base}/chat-conversations/{others[-1]}")
    c.delete(f"{base}/chat-conversations/00000000-0000-0000-0000-000000000000", expect=(404,))
    c.get(f"{base}/chat-conversations", params=params)
    return app


def site_and_switches(c, app: str):
    base = f"/console/api/apps/{app}"
    c.step("site")
    c.post(f"{base}/site", json={"title": "Trợ lý thử", "icon_type": "emoji", "icon": "🦊", "icon_background": "#D5F5F6",
                                 "description": "Mô tả web app", "default_language": "vi-VN", "chat_color_theme": "#1C64F2",
                                 "chat_color_theme_inverted": True, "copyright": "HCC", "privacy_policy": "https://example.com/privacy",
                                 "custom_disclaimer": "Chỉ để tham khảo", "customize_token_strategy": "not_allow", "prompt_public": False,
                                 "show_workflow_steps": False, "use_icon_as_answer_icon": True, "input_placeholder": "Nhập câu hỏi"})
    c.post(f"{base}/site", json={"default_language": "xx-XX"}, expect=(422,))
    c.post(f"{base}/site/access-token-reset")
    c.get(base)
    c.step("switches")
    c.post(f"{base}/site-enable", json={"enable_site": False})
    c.post(f"{base}/api-enable", json={"enable_api": False})
    c.get(base)
    c.post(f"{base}/site-enable", json={"enable_site": True})
    c.post(f"{base}/api-enable", json={"enable_api": True})
    c.step("trace")
    c.get(f"{base}/trace")
    c.post(f"{base}/trace", json={"enabled": True, "tracing_provider": "langfuse"}, expect=(404,))  # no langfuse config saved
    c.get(f"{base}/trace")
    c.post(f"{base}/trace", json={"enabled": False, "tracing_provider": None})
    c.step("speech")
    c.get(f"{base}/text-to-audio/voices", params={"language": "vi-VN"}, expect=(200, 400, 500))
    c.post(f"{base}/text-to-audio", json={"text": "Xin chào", "voice": "alloy"}, expect=(200, 400, 500))
    c.post(f"{base}/audio-to-text", files={"file": ("a.mp3", b"ID3\x00\x00\x00", "audio/mpeg")}, expect=(200, 400, 413, 415, 500))
    c.step("misc")
    c.get("/console/api/app/prompt-templates", params={"app_mode": "chat", "model_mode": "chat", "has_context": "true"}, expect=(422,))
    for app_mode, model_mode, context in (("chat", "chat", "true"), ("chat", "completion", "true"), ("completion", "completion", "false"),
                                          ("completion", "chat", "false")):
        c.get("/console/api/app/prompt-templates", params={"app_mode": app_mode, "model_mode": model_mode, "has_context": context,
                                                            "model_name": MODEL["name"]})
    c.get(f"{base}/conversation-variables", params={"conversation_id": "00000000-0000-0000-0000-000000000000"}, expect=(200, 400, 404))
    c.post(f"{base}/advanced-chat/workflows/draft/conversations/workspaces/retire", json={}, expect=(200, 400, 403, 404))


def copy_export_import(c, ctx, app: str, apps: list):
    base = f"/console/api/apps/{app}"
    c.step("copy")
    time.sleep(APART)
    copied = c.post(f"{base}/copy", json={"name": f"parity t {ctx.nonce} copy", "description": "bản sao", "mode": "chat", "icon_type": "emoji",
                                          "icon": "📋", "icon_background": "#E0F2FE"}, expect=(200, 201)).json()
    apps.append(copied["id"])
    c.get(f"/console/api/apps/{copied['id']}")
    c.step("export")
    yaml_text = apppkg.app_yaml(apppkg.export_package(c, app))
    c.step("import")
    time.sleep(APART)
    imported = c.post("/console/api/apps/imports", json={"mode": "yaml-content", "yaml_content": yaml_text,
                                                         "name": f"parity t {ctx.nonce} imported"}, expect=apppkg.IMPORT_OK).json()
    if imported.get("app_id"):
        apps.append(imported["app_id"])
        c.get(f"/console/api/apps/imports/{imported['app_id']}/check-dependencies")
    newer = yaml_text.replace("version: 0.", "version: 9.", 1)  # a DSL from a newer Dify waits for confirmation
    time.sleep(APART)
    pending = c.post("/console/api/apps/imports", json={"mode": "yaml-content", "yaml_content": newer,
                                                        "name": f"parity t {ctx.nonce} pending"}, expect=(200, 202, 400)).json()
    if pending.get("id") and pending.get("status") == "pending":
        confirmed = c.post(f"/console/api/apps/imports/{pending['id']}/confirm").json()
        if confirmed.get("app_id"):
            apps.append(confirmed["app_id"])
    c.post("/console/api/apps/imports/unknown-import/confirm", expect=(400, 404))


def list_apps(c, ctx):
    c.step("list")
    name = f"parity t {ctx.nonce}"
    c.get("/console/api/apps", params={"page": 1, "limit": 30, "name": name})
    c.get("/console/api/apps", params={"page": 1, "limit": 30, "name": name, "mode": "chat"})
    c.get("/console/api/apps", params={"page": 1, "limit": 2, "name": name})
    c.get("/console/api/apps", params={"page": 2, "limit": 2, "name": name})
    c.get("/console/api/apps", params={"page": 1, "limit": 30, "name": name, "is_created_by_me": "true"})
    c.get("/console/api/apps", params={"page": 1, "limit": 30, "name": name, "mode": "agent-chat"})
    c.get("/console/api/apps", params={"page": 1, "limit": 30, "mode": "nonsense"}, expect=(400, 422))
    c.get("/console/api/apps/recent")


def completion_app(c, ctx, apps: list):
    c.step("completion:create")
    time.sleep(APART)
    app = wf.create_app(c, f"parity t {ctx.nonce} completion", "completion")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    c.get(base)
    c.step("completion:model-config")
    cfg = chat_config(pre_prompt="Dịch sang tiếng Anh, chỉ trả lời bản dịch: {{query}}", opening_statement="", suggested_questions=[],
                      suggested_questions_after_answer={"enabled": False}, more_like_this={"enabled": True},
                      user_input_form=[{"paragraph": {"label": "Câu cần dịch", "variable": "query", "required": True, "max_length": 500,
                                                      "default": ""}}])
    c.post(f"{base}/model-config", json=cfg)
    c.step("completion:debug")
    time.sleep(THINK_TIME)
    streamed = c.post(f"{base}/completion-messages", json={"response_mode": "streaming", "inputs": {"query": "Xin chào"}, "model_config": cfg,
                                                           "files": []})
    time.sleep(THINK_TIME)
    c.post(f"{base}/completion-messages", json={"response_mode": "blocking", "inputs": {"query": "Cảm ơn"}, "model_config": cfg})
    c.post(f"{base}/completion-messages", json={"response_mode": "streaming", "inputs": {}, "model_config": cfg}, expect=(400,))
    c.post(f"{base}/chat-messages", json={"response_mode": "streaming", "query": "x", "inputs": {"query": "x"}, "model_config": cfg},
           expect=(400, 404))
    c.step("completion:stop")
    time.sleep(THINK_TIME)
    running = c.start_async("slow-completion", "POST", f"{base}/completion-messages", json={
        "response_mode": "streaming", "inputs": {"query": f"Kể chuyện {SLOW}"}, "model_config": cfg, "files": []}).wait_first()
    line = next((x for x in running.lines if x.startswith("data:")), "")
    task_id = wf.json.loads(line[5:]).get("task_id") if line else "none"
    c.post(f"{base}/completion-messages/{task_id}/stop", wait="slow-completion")
    running.join()
    c.step("completion:conversations")
    params = {"page": 1, "limit": 10, "annotation_status": "all"}
    listed = c.get(f"{base}/completion-conversations", params=params).json()
    c.get(f"{base}/completion-conversations", params={**params, "keyword": "Cảm ơn"})
    message = end_event(streamed).get("id")
    if listed.get("data"):
        conversation = listed["data"][-1]["id"]
        c.get(f"{base}/completion-conversations/{conversation}")
        if message:
            c.get(f"{base}/messages/{message}")
            c.post(f"{base}/feedbacks", json={"message_id": message, "rating": "like"})
        c.delete(f"{base}/completion-conversations/{conversation}")
        c.get(f"{base}/completion-conversations", params=params)
    c.get(f"{base}/completion-conversations/00000000-0000-0000-0000-000000000000", expect=(404,))
    c.step("completion:statistics")
    for name in ("daily-messages", "token-costs", "daily-end-users"):
        c.get(f"{base}/statistics/{name}", params={"start": "2020-01-01 00:00", "end": "2099-12-31 23:59"})


def agent_app(c, ctx, apps: list):
    c.step("agent:create")
    time.sleep(APART)
    app = wf.create_app(c, f"parity t {ctx.nonce} agent", "agent-chat")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    c.get(base)
    c.step("agent:model-config")
    cfg = chat_config(pre_prompt="Bạn là trợ lý. Trả lời ngắn.", user_input_form=[], opening_statement="",
                      suggested_questions_after_answer={"enabled": False},
                      agent_mode={"enabled": True, "max_iteration": 3, "strategy": "function_call", "tools": []})
    c.post(f"{base}/model-config", json=cfg)
    c.get(base)
    c.step("agent:debug")
    answered = debug_chat(c, base, cfg, "Xin chào", {})
    message = end_event(answered).get("id")
    conversation = first_event(answered).get("conversation_id", "")
    if message:
        c.get(f"{base}/messages/{message}")
        c.get(f"{base}/chat-messages", params={"conversation_id": conversation, "limit": 10})


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        chat = chat_app(c, ctx, apps)
        site_and_switches(c, chat)
        copy_export_import(c, ctx, chat, apps)
        completion_app(c, ctx, apps)
        agent_app(c, ctx, apps)
        list_apps(c, ctx)
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
