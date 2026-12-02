"""Flow (zc): console routes of `agent` apps in workspace B. An agent is created and configured in the composer
(model-proxy chat model), edited through a build draft, versioned, published and opened to the Service API; its
configuration files and skills are managed under the agent and under its backing app; one Service API answer
feeds the logs, messages, feedback and statistics; trace settings and audio routes are exercised up to their
answers on this edition. The run itself goes through the agent backend and its sandbox (recorder side ports
5020-5024); runs in depth are flow zd."""

import io
import json
import time
import zipfile

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": "openai_api_compatible", "model": "google/gemma-4-31b-it"}
NOTE = "Quy trình cấp giấy phép lái xe: nộp hồ sơ, sát hạch, nhận giấy phép.\n"
SKILL_MD = ("---\nname: tra-cuu-gplx\ndescription: Tra cứu thủ tục cấp giấy phép lái xe.\n---\n\n"
            "# Tra cứu GPLX\n\nTrả lời ngắn gọn các bước của thủ tục cấp giấy phép lái xe.\n")


def register_models(c, ctx):
    c.step("register-models")
    base = f"/console/api/workspaces/current/model-providers/{OAI_PROVIDER}/models/credentials"
    from paritylib.flowsteps import PROXY_URL

    llm = {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192", "function_calling_type": "tool_call",
           "stream_function_calling": "supported"}
    credentials = {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **llm}
    c.post(base, json={"model": MODEL["model"], "model_type": "llm", "name": "model-proxy", "credentials": credentials})


def skill_zip(name: str = "tra-cuu-gplx") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{name}/SKILL.md", SKILL_MD)
        z.writestr(f"{name}/references/buoc.md", "1. Nộp hồ sơ\n2. Sát hạch\n3. Nhận giấy phép\n")
    return buf.getvalue()


def settle(seconds: float = 4.0):
    """Quiet time for the agent resource job (`collect_agent_resources`, queued after a run, an applied build draft
    or a deleted agent): it destroys the execution binding or the home snapshot through the agent backend. With no
    request in flight its calls are background traffic on both sides, not tied to the next request."""
    time.sleep(seconds)


def upload(c, name: str, text: str) -> dict:
    return c.post("/console/api/files/upload", files={"file": (name, text.encode(), "text/plain")}).json()


def composer(c, base: str, prompt: str, strategy: str = "save_to_current_version", **extra):
    soul = c.get(f"{base}/composer").json()["agent_soul"]
    soul["prompt"]["system_prompt"] = prompt
    soul["model"] = MODEL
    return c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": strategy, "agent_soul": soul, **extra}, **E)


def config_routes(c, base: str, label: str):
    """Configuration files and skills under one route base (the agent, or its backing app)."""
    c.step(f"config-files:{label}")
    f1, f2, f3 = upload(c, f"ghi-chu-{label}.md", NOTE), upload(c, "phi.txt", "Lệ phí 135.000 đồng.\n"), upload(c, "mau.txt", "Mẫu đơn.\n")
    c.get(f"{base}/config/manifest", **E)
    c.post(f"{base}/config/files", json={"upload_file_id": f1.get("id")}, **E)
    c.post(f"{base}/config/files/batch", json={"upload_file_ids": [f2.get("id"), f3.get("id")]}, **E)
    c.post(f"{base}/config/files", json={"upload_file_id": "00000000-0000-0000-0000-000000000000"}, **E)
    c.get(f"{base}/config/files", **E)
    c.get(f"{base}/config/files/ghi-chu-{label}.md/preview", **E)
    c.get(f"{base}/config/files/ghi-chu-{label}.md/download", **E)
    c.get(f"{base}/config/files/khong-co.md/preview", **E)
    c.delete(f"{base}/config/files/mau.txt", **E)
    c.get(f"{base}/config/files", **E)
    c.get(f"{base}/config/manifest", **E)
    c.step(f"config-skills:{label}")
    c.post(f"{base}/config/skills/upload", files={"file": ("tra-cuu-gplx.zip", skill_zip(), "application/zip")}, **E)
    c.post(f"{base}/config/skills/upload", files={"file": ("hong.zip", b"not a zip", "application/zip")}, **E)
    c.get(f"{base}/config/skills", **E)
    c.get(f"{base}/config/skills/tra-cuu-gplx/inspect", **E)
    c.get(f"{base}/config/skills/tra-cuu-gplx/files/content", params={"path": "SKILL.md"}, **E)
    c.get(f"{base}/config/skills/tra-cuu-gplx/files/preview", params={"path": "references/buoc.md"}, **E)
    c.get(f"{base}/config/skills/tra-cuu-gplx/files/download", params={"path": "SKILL.md"}, **E)
    c.get(f"{base}/config/skills/tra-cuu-gplx/download", **E)
    c.get(f"{base}/config/skills/khong-co/inspect", **E)
    c.get(f"{base}/config/manifest", **E)


def chat(c, auth: dict, user: str, query: str, conversation: str | None = None) -> tuple[str | None, str | None]:
    time.sleep(1.1)
    resp = c.post("/v1/chat-messages", json={"inputs": {}, "query": query, "user": user, "conversation_id": conversation,
                                             "response_mode": "streaming"}, headers=auth, csrf=False, **E)
    events = wf.sse_events(resp) if resp.status_code == 200 else []
    end = next((e for e in reversed(events) if e.get("event") == "message_end"), {})
    first = next((e for e in events if e.get("conversation_id")), {})
    return end.get("message_id") or end.get("id"), first.get("conversation_id")


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_models(c, ctx)
    agents = []
    try:
        c.step("create")
        c.post(AG, json={}, **E)
        agent = c.post(AG, json={"name": f"parity zc {ctx.nonce}", "description": "Trợ lý thử", "role": "Trợ lý hành chính",
                                 "icon_type": "emoji", "icon": "🤖", "icon_background": "#E0F2FE"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        app_id = agent.get("app_id") or agent.get("backing_app_id")
        c.get(AG, params={"page": 1, "limit": 20})
        c.get(AG, params={"page": 1, "limit": 20, "keyword": "khong-co-ten-nay"})
        c.get(base)
        c.get(f"{AG}/00000000-0000-0000-0000-000000000000", **E)
        c.put(base, json={"name": f"parity zc {ctx.nonce} sửa", "description": "Trợ lý thử đã sửa", "role": "Trợ lý",
                          "max_active_requests": 5}, **E)
        c.get(f"{AG}/invite-options", params={"page": 1, "limit": 20}, **E)

        c.step("composer")
        c.get(f"{base}/composer")
        c.get(f"{base}/composer/candidates", **E)
        soul = c.get(f"{base}/composer").json()["agent_soul"]
        c.post(f"{base}/composer/validate", json={"variant": "agent_app", "save_strategy": "save_to_current_version",
                                                   "agent_soul": {**soul, "model": MODEL}}, **E)
        c.post(f"{base}/composer/validate", json={"variant": "agent_app", "save_strategy": "nope"}, **E)
        composer(c, base, "Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt.")
        c.get(f"{base}/versions", **E)

        c.step("build-draft")
        c.get(f"{base}/build-draft", **E)
        c.post(f"{base}/build-draft/checkout", json={}, **E)
        c.get(f"{base}/build-draft", **E)
        draft_soul = (c.get(f"{base}/build-draft", **E).json() or {}).get("agent_soul") or soul
        draft_soul = {**draft_soul, "model": MODEL, "prompt": {"system_prompt": "Bạn là trợ lý hành chính công (bản nháp)."}}
        c.put(f"{base}/build-draft", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": draft_soul},
              **E)
        c.post(f"{base}/build-draft/checkout", json={"force": False}, **E)
        c.post(f"{base}/build-chat/finalize", json={}, **E)
        c.post(f"{base}/build-draft/apply", json={}, **E)
        settle()
        c.get(f"{base}/composer")
        c.post(f"{base}/build-draft/checkout", json={"force": True}, **E)
        c.delete(f"{base}/build-draft", **E)
        c.get(f"{base}/build-draft", **E)

        config_routes(c, base, "agent")
        if app_id:  # the app routes take workflow and chatflow apps (agent nodes, flow zf), not an agent's own app
            c.step("config:app-of-agent")
            c.get(f"/console/api/apps/{app_id}/agent/config/manifest", **E)
            c.get(f"/console/api/apps/{app_id}/agent/config/skills", **E)

        c.step("features")
        c.post(f"{base}/features", json={"opening_statement": "Xin chào, tôi hỗ trợ thủ tục hành chính.",
                                         "suggested_questions": ["Cấp giấy phép lái xe cần gì?"],
                                         "suggested_questions_after_answer": {"enabled": False}}, **E)
        c.post(f"{base}/features", json={"suggested_questions": "khong-phai-danh-sach"}, **E)
        c.get(f"{base}/composer")
        c.post(f"{base}/debug-conversation/refresh", json={}, **E)

        c.step("copy")
        copied = c.post(f"{base}/copy", json={"name": f"parity zc {ctx.nonce} bản sao"}, **E)
        if copied.status_code == 201:
            agents.append(copied.json().get("id"))
        c.get(AG, params={"page": 1, "limit": 20})

        c.step("publish")
        c.post(f"{base}/chat-messages", json={"inputs": {}, "query": "Xin chào", "response_mode": "streaming"}, **E)
        c.post(f"{base}/publish", json={})

        c.step("versions")
        composer(c, base, "Bạn là trợ lý hành chính công, phiên bản 2.", "save_as_new_version", version_note="Phiên bản 2")
        composer(c, base, "Bạn là trợ lý hành chính công, phiên bản 2.")
        c.post(f"{base}/publish", json={})
        versions = c.get(f"{base}/versions", **E).json()
        items = versions.get("data") if isinstance(versions, dict) else versions
        if items:
            first = items[-1].get("id")
            c.get(f"{base}/versions/{first}", **E)
            c.post(f"{base}/versions/{first}/restore", json={}, **E)
        c.get(f"{base}/versions/00000000-0000-0000-0000-000000000000", **E)
        c.get(f"{base}/composer")
        c.get(f"{base}/versions", **E)

        c.step("api")
        c.get(f"{base}/api-access", **E)
        c.post(f"{base}/api-enable", json={"enable_api": True})
        c.get(f"{base}/api-access", **E)
        c.get(f"{base}/api-keys", **E)
        key = c.post(f"{base}/api-keys", json={}).json()
        spare = c.post(f"{base}/api-keys", json={}, **E).json()
        c.delete(f"{base}/api-keys/{spare.get('id')}", **E)
        c.get(f"{base}/api-keys", **E)
        auth = {"Authorization": f"Bearer {key['token']}"}

        c.step("service:chat")
        user = f"parity-{ctx.nonce}"
        message, conversation = chat(c, auth, user, "Cấp giấy phép lái xe cần những bước nào?")
        settle()

        c.step("logs")
        c.get(f"{base}/log-sources", **E)
        c.get(f"{base}/logs", params={"page": 1, "limit": 20}, **E)
        c.get(f"{base}/logs", params={"page": 1, "limit": 20, "keyword": "giấy phép"}, **E)
        if conversation:
            c.get(f"{base}/logs/{conversation}/messages", params={"page": 1, "limit": 20}, **E)
            c.get(f"{base}/chat-messages", params={"conversation_id": conversation, "limit": 20}, **E)
        c.get(f"{base}/chat-messages", params={"limit": 20}, **E)
        if message:
            c.get(f"{base}/messages/{message}", **E)
            c.post(f"{base}/feedbacks", json={"message_id": message, "rating": "like", "content": "Hữu ích"}, **E)
            c.get(f"{base}/messages/{message}", **E)
            c.post(f"{base}/feedbacks", json={"message_id": message, "rating": None}, **E)
            c.get(f"{base}/chat-messages/{message}/suggested-questions", **E)
        c.post(f"{base}/feedbacks", json={"message_id": "00000000-0000-0000-0000-000000000000", "rating": "like"}, **E)
        c.post(f"{base}/chat-messages/khong-co-task/stop", json={}, **E)
        c.get(f"{base}/statistics/summary", **E)
        c.get(f"{base}/statistics/summary", params={"source": "api"}, **E)
        c.get(f"{base}/referencing-workflows", **E)

        c.step("trace")
        c.get(f"{base}/trace", **E)
        c.get(f"{base}/trace-capabilities", **E)
        c.get(f"{base}/trace-capabilities", params={"tracing_provider": "langfuse"}, **E)
        c.get(f"{base}/trace-config", params={"tracing_provider": "langfuse"}, **E)
        c.get(f"{base}/trace-config", params={"tracing_provider": "khong-co"}, **E)
        c.post(f"{base}/trace-config", json={"tracing_provider": "langfuse", "tracing_config": {"public_key": "pk", "secret_key": "sk",
                                                                                              "host": "http://127.0.0.1:9"}}, **E)
        c.patch(f"{base}/trace-config", json={"tracing_provider": "langfuse", "tracing_config": {"host": "http://127.0.0.1:9"}}, **E)
        c.post(f"{base}/trace", json={"enabled": False}, **E)
        c.delete(f"{base}/trace-config", params={"tracing_provider": "langfuse"}, **E)
        if message:
            c.get(f"{base}/trace-runs/{message}", **E)
            c.post(f"{base}/trace-runs/{message}/retry", json={}, **E)
        if app_id:
            c.get(f"/console/api/apps/{app_id}/trace-capabilities", **E)

        c.step("audio")
        c.get(f"{base}/text-to-audio/voices", params={"language": "vi-VN"}, **E)
        c.post(f"{base}/text-to-audio", json={"text": "Xin chào"}, **E)
        c.post(f"{base}/audio-to-text", files={"file": ("a.mp3", b"ID3", "audio/mpeg")}, **E)

        c.step("console:after")
        c.get(base)
        c.get(AG, params={"page": 1, "limit": 20})
    finally:
        c.step("delete")
        for a in agents:
            if a:
                c.delete(f"{AG}/{a}", json={}, **E)
                settle()
        c.get(AG, params={"page": 1, "limit": 20})
        toolsteps.cleanup_b(c)
    _ = json
