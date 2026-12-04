"""Setup data of the browser UI flows (`web-*`), made by calling Dify directly through `WebFlow.seed`
(not through the recorder, so none of it is part of a recorded flow)."""

import textwrap

CHATBOT = "e360be9d-056b-4a26-9f0a-b979a1dededc"  # web baseline: "parity v nb18deb72a4 chat", a prompt with input `name`

# A workflow without model or code: start (input q) -> end (result = q). Runs without any external service.
WORKFLOW_DSL = textwrap.dedent("""\
    app:
      description: ''
      icon: 🤖
      icon_background: '#FFEAD5'
      mode: workflow
      name: {name}
      use_icon_as_answer_icon: false
    kind: app
    version: 0.7.0
    workflow:
      conversation_variables: []
      environment_variables: []
      features: {{}}
      graph:
        edges:
        - data: {{sourceType: start, targetType: end}}
          id: start-source-end-target
          source: start
          sourceHandle: source
          target: end
          targetHandle: target
          type: custom
        nodes:
        - data:
            type: start
            title: Start
            variables:
            - {{variable: q, label: q, type: text-input, required: true, max_length: 256, options: []}}
          id: start
          position: {{x: 80, y: 280}}
          type: custom
        - data:
            type: end
            title: End
            outputs:
            - {{variable: result, value_selector: [start, q]}}
          id: end
          position: {{x: 400, y: 280}}
          type: custom
    """)


def api_key(w, app_id: str) -> str:
    return w.seed("POST", f"/console/api/apps/{app_id}/api-keys")["token"]


def workflow_app(w, name: str, publish: bool = True) -> str:
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": WORKFLOW_DSL.format(name=name)})["app_id"]
    if publish:
        w.seed("POST", f"/console/api/apps/{app_id}/workflows/publish", json={})
    return app_id


def run_workflow(w, app_id: str, q: str = "Xin chào"):
    w.seed("POST", "/v1/workflows/run", token=api_key(w, app_id),
           json={"inputs": {"q": q}, "response_mode": "blocking", "user": "parity-web"})


def chat_once(w, app_id: str = CHATBOT, query: str = "Xin chào", inputs: dict | None = None):
    w.seed("POST", "/v1/chat-messages", token=api_key(w, app_id), json={
        "inputs": inputs if inputs is not None else {"name": "An"}, "query": query,
        "response_mode": "blocking", "user": "parity-web"})


def completion_app(w, name: str) -> str:
    """A text generator with the baseline chatbot's model and a prompt with input `topic`."""
    chatbot = w.seed("GET", f"/console/api/apps/{CHATBOT}")
    app_id = w.seed("POST", "/console/api/apps", json={
        "name": name, "mode": "completion", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5",
        "description": ""})["id"]
    config = {k: v for k, v in chatbot["model_config"].items() if k not in ("created_at", "created_by", "updated_at", "updated_by")}
    config["pre_prompt"] = "Viết một câu ngắn về {{topic}}."
    config["user_input_form"] = [{"text-input": {"variable": "topic", "label": "topic", "required": True,
                                                 "max_length": 64, "default": ""}}]
    w.seed("POST", f"/console/api/apps/{app_id}/model-config", json=config)
    return app_id


def complete_once(w, app_id: str, topic: str = "giấy phép lái xe"):
    w.seed("POST", "/v1/completion-messages", token=api_key(w, app_id), json={
        "inputs": {"topic": topic}, "response_mode": "blocking", "user": "parity-web"})


AGENT_PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
AGENT_MODEL, AGENT_MODEL_LABEL = "parity/agent-web", "Agent thử (proxy)"


def agent_model(w):
    """The model-proxy's scripted agent model (model-proxy/server.py AGENT_MODEL) as a model of the
    OpenAI-API-compatible provider, with tool calls."""
    credentials = {
        "mode": "chat", "endpoint_url": "http://host.docker.internal:8091/v1", "api_key": "parity-agent",
        "display_name": AGENT_MODEL_LABEL, "context_size": "32768", "max_tokens_to_sample": "4096",
        "function_calling_type": "tool_call", "stream_function_calling": "supported",
        "agent_thought_support": "supported", "stream_include_usage": "enabled", "compatibility_mode": "strict",
        "api_type": "chat_completions", "vision_support": "no_support", "structured_output_support": "not_supported",
    }
    provider = AGENT_PROVIDER.replace("/", "%2F")
    w.seed("POST", f"/console/api/workspaces/current/model-providers/{provider}/models/credentials",
           json={"model": AGENT_MODEL, "model_type": "llm", "name": "Agent thử", "credentials": credentials})


SPEECH_MODELS = {"tts": ("parity/tts-web", "Đọc thử (proxy)"), "speech2text": ("parity/stt-web", "Nghe thử (proxy)")}
DEFAULT_MODEL_TYPES = ("llm", "text-embedding", "rerank", "speech2text", "moderation", "tts")


def speech_models(w):
    """The model-proxy's scripted text-to-speech and speech-to-text models (model-proxy/server.py SPEECH_FILE and
    TRANSCRIPT) as models of the OpenAI-API-compatible provider, made the workspace's default ones. Dify replaces all
    default models at once and drops the types a request leaves out, so the other types' defaults go back unchanged."""
    provider = AGENT_PROVIDER.replace("/", "%2F")
    for model_type, (model, label) in SPEECH_MODELS.items():
        credentials = {"endpoint_url": "http://host.docker.internal:8091/v1", "api_key": "parity-speech",
                       "display_name": label}
        if model_type == "tts":
            credentials |= {"voices": "alloy", "tts_api_format": "openai"}
        w.seed("POST", f"/console/api/workspaces/current/model-providers/{provider}/models/credentials",
               json={"model": model, "model_type": model_type, "name": label, "credentials": credentials})
    settings = []
    for model_type in DEFAULT_MODEL_TYPES:
        if model_type in SPEECH_MODELS:
            settings.append({"model_type": model_type, "provider": AGENT_PROVIDER, "model": SPEECH_MODELS[model_type][0]})
            continue
        current = w.seed("GET", f"/console/api/workspaces/current/default-model?model_type={model_type}").get("data")
        if current:
            settings.append({"model_type": model_type, "provider": current["provider"]["provider"],
                             "model": current["model"]})
    w.seed("POST", "/console/api/workspaces/current/default-model", json={"model_settings": settings})


def published_agent(w, name: str, role: str, prompt: str) -> str:
    """An agent of the roster with the scripted agent model and a prompt, published once."""
    agent_id = w.seed("POST", "/console/api/agent", json={
        "name": name, "role": role, "description": "", "icon_type": "emoji", "icon": "🧸",
        "icon_background": "#F5F3FF"})["id"]
    soul = w.seed("GET", f"/console/api/agent/{agent_id}/composer")["agent_soul"]
    soul["model"] = {"plugin_id": AGENT_PROVIDER.rsplit("/", 1)[0], "model_provider": AGENT_PROVIDER,
                     "model": AGENT_MODEL, "credential_ref": None,
                     "model_settings": soul["model"].get("model_settings") or {}}
    soul["prompt"]["system_prompt"] = prompt
    soul.pop("config_files", None)  # absent: the draft keeps its files
    w.seed("PUT", f"/console/api/agent/{agent_id}/composer",
           json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul})
    w.seed("POST", f"/console/api/agent/{agent_id}/publish", json={})
    return agent_id


def agent_chat(token: str, query: str, user: str = "parity-web"):
    """One message to an agent through its service API, which only streams."""
    import httpx

    from paritylib.webdriver import DIFY

    with httpx.stream("POST", f"{DIFY}/v1/chat-messages", headers={"Authorization": f"Bearer {token}"}, timeout=180,
                      json={"inputs": {}, "query": query, "user": user, "response_mode": "streaming"}) as response:
        response.raise_for_status()
        if not any('"message_end"' in line for line in response.iter_lines()):
            raise RuntimeError(f"the agent did not finish its answer to {query!r}")


MAIL = "http://127.0.0.1:8095"  # fake-smtp's HTTP side: the mail Dify sent (`parity sides up` routes Dify's mail there)


def reset_mail():
    import httpx

    httpx.post(f"{MAIL}/reset", timeout=10)


def mail_code(to: str | None = None, timeout: float = 30) -> str:
    """The 6-digit code of the newest mail (to `to`, if given) the fake SMTP server caught."""
    import html as htmllib
    import re
    import time

    import httpx

    deadline = time.time() + timeout
    while time.time() < deadline:
        for message in reversed(httpx.get(f"{MAIL}/messages", timeout=10).json()):
            if to and to not in message.get("to", []):
                continue
            text = message.get("text") or ""
            if not text:
                body = re.sub(r"<style.*?</style>", " ", message.get("html") or "", flags=re.S)
                text = htmllib.unescape(re.sub(r"<[^>]+>", " ", body))
            codes = re.findall(r"\b\d{6}\b", text)
            if codes:
                return codes[-1]
            break
        time.sleep(0.5)
    raise RuntimeError(f"no mail with a code (to {to})")


def png_file(path, size: int = 64, rgb=(30, 64, 175)):
    """Write a plain one-colour PNG (an avatar or icon to upload)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    from pathlib import Path

    Path(path).write_bytes(data)
    return path
