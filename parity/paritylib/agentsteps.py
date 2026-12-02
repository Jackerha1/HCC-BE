"""Steps the agent flows share: the chat model the agents use (through the model-proxy), a chat with a published agent
app through the Service API, and the quiet time after a run."""

import time

from . import wf
from .flowsteps import OAI_PROVIDER

E = {"expect": None}
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": "openai_api_compatible", "model": "google/gemma-4-31b-it"}


def settle(seconds: float = 4.0):
    """Quiet time for `collect_agent_resources` (queued after each run): its agent backend calls are background."""
    time.sleep(seconds)


def register_model(c, ctx):
    c.step("register-models")
    from .flowsteps import PROXY_URL

    base = f"/console/api/workspaces/current/model-providers/{OAI_PROVIDER}/models/credentials"
    llm = {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192", "function_calling_type": "tool_call",
           "stream_function_calling": "supported"}
    c.post(base, json={"model": MODEL["model"], "model_type": "llm", "name": "model-proxy",
                       "credentials": {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **llm}})


def chat(c, auth: dict, user: str, query: str, conversation: str | None = None, mode: str = "streaming", files: list | None = None):
    time.sleep(1.1)
    resp = c.post("/v1/chat-messages", json={"inputs": {}, "query": query, "user": user, "conversation_id": conversation,
                                             "response_mode": mode, "files": files or []}, headers=auth, csrf=False, **E)
    if mode == "blocking":
        body = resp.json() if resp.status_code == 200 else {}
        return body.get("message_id") or body.get("id"), body.get("conversation_id") or conversation
    events = wf.sse_events(resp) if resp.status_code == 200 else []
    end = next((e for e in reversed(events) if e.get("event") == "message_end"), {})
    first = next((e for e in events if e.get("conversation_id")), {})
    return end.get("message_id") or end.get("id"), first.get("conversation_id") or conversation


def published_agent(c, ctx, name: str, prompt: str, agents: list) -> tuple[str, dict]:
    """A roster agent with the proxy model and a prompt, published, with a Service API key: (console base, auth)."""
    agent = c.post("/console/api/agent", json={"name": name, "description": "Trợ lý kiểm tra"}).json()
    agents.append(agent["id"])
    base = f"/console/api/agent/{agent['id']}"
    soul = c.get(f"{base}/composer").json()["agent_soul"]
    soul["prompt"]["system_prompt"] = prompt
    soul["model"] = MODEL
    c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}, **E)
    c.post(f"{base}/publish", json={})
    c.post(f"{base}/api-enable", json={"enable_api": True})
    key = c.post(f"{base}/api-keys", json={}).json()
    return base, {"Authorization": f"Bearer {key['token']}"}
