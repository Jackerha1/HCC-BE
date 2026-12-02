"""Flow (zc): `agent` apps in workspace B (exploration draft). An agent built in the composer with the
model-proxy chat model, chatted with in the console; the API runs it on the agent backend, which
drives the local sandbox and calls the inner API back (recorder side ports 5020-5024)."""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": "openai_api_compatible", "model": "google/gemma-4-31b-it"}


def register_models(c, ctx):
    c.step("register-models")
    base = f"/console/api/workspaces/current/model-providers/{OAI_PROVIDER}/models/credentials"
    from paritylib.flowsteps import PROXY_URL
    llm = {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192", "function_calling_type": "tool_call",
           "stream_function_calling": "supported"}
    for model, model_type, extra in (("google/gemma-4-31b-it", "llm", llm), ("baai/bge-m3", "text-embedding", {"context_size": "8192",
                                                                                                         "max_chunks": "32"})):
        credentials = {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **extra}
        c.post(base, json={"model": model, "model_type": model_type, "name": "model-proxy", "credentials": credentials})


def chat(c, base: str, query: str, conversation: str = ""):
    time.sleep(1.1)
    resp = c.post(f"{base}/chat-messages", json={"inputs": {}, "query": query, "conversation_id": conversation or None,
                                                 "response_mode": "streaming", "files": []}, **E)
    events = wf.sse_events(resp) if resp.status_code == 200 else []
    end = next((e for e in reversed(events) if e.get("event") == "message_end"), {})
    first = next((e for e in events if e.get("conversation_id")), {})
    return end.get("message_id") or end.get("id"), first.get("conversation_id", "")


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_models(c, ctx)
    agents = []
    try:
        c.step("create")
        agent = c.post(AG, json={"name": f"parity zc {ctx.nonce}", "description": "Trợ lý thử"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        comp = c.get(f"{base}/composer").json()
        soul = comp["agent_soul"]
        soul["prompt"]["system_prompt"] = "Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt."
        soul["model"] = MODEL
        c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul})
        c.step("chat:console")
        chat(c, base, "Xin chào, bạn giúp được gì?")  # the console preview is closed on this edition (403)
        c.step("publish")
        c.post(f"{base}/publish", json={})
        c.post(f"{base}/api-enable", json={"enable_api": True})
        key = c.post(f"{base}/api-keys", json={}).json()["token"]
        auth = {"Authorization": f"Bearer {key}"}
        c.step("service:chat")
        time.sleep(1.1)
        resp = c.post("/v1/chat-messages", json={"inputs": {}, "query": "Xin chào, bạn giúp được gì?", "user": f"parity-{ctx.nonce}",
                                                "response_mode": "streaming"}, headers=auth, csrf=False, **E)
        events = wf.sse_events(resp) if resp.status_code == 200 else []
        conversation = next((e.get("conversation_id") for e in events if e.get("conversation_id")), None)
        c.step("service:second")
        time.sleep(1.1)
        c.post("/v1/chat-messages", json={"inputs": {}, "query": "Ghi tóm tắt thủ tục cấp giấy phép lái xe vào file ghi-chu.txt rồi đọc lại.",
                                          "user": f"parity-{ctx.nonce}", "conversation_id": conversation, "response_mode": "streaming"},
               headers=auth, csrf=False, **E)
        c.step("console:after")
        c.get(f"{base}/logs", **E)
        if conversation:
            c.get(f"{base}/sandbox", params={"caller_type": "conversation", "caller_id": conversation}, **E)
            c.get(f"{base}/sandbox/files", params={"caller_type": "conversation", "caller_id": conversation, "path": "."}, **E)
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
        toolsteps.cleanup_b(c)
