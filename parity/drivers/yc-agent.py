"""Flow (yc): agents in workspace B. Agent strategy providers (the `langgenius/agent` plugin, installed
from a signed package), an `agent-chat` app whose model calls tools (function calling and ReAct, the
iteration cap, the agent log of a message), and workflow `agent` nodes that run the plugin's
strategies with built-in, API and plugin tools. Models are the model-proxy models of flow i, the chat
model registered with tool calling. See flows/yc-agent.md."""

import time

from paritylib import toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER, OAI_UID, PROXY_URL, install, login_b, plugins, remove_models, require_clean
from paritylib.toolsteps import AGENT_PACKAGE, AGENT_PROVIDER, FAKE_HTTP, JSON_PACKAGE, JSON_PROVIDER, LLM_B, T, W, install_file
from paritylib.wf import Graph, end_outputs, var

ACTIONS = dict(toolsteps.ACTIONS)
MODEL_NAME = "google/gemma-4-31b-it"
APART = 1.1  # conversations and messages sort on whole seconds: keep turns apart


def register_models(c, ctx):
    """The three model-proxy models; the chat model declares tool calling, so agents call tools natively."""
    c.step("register-models")
    base = f"{W}/model-providers/{OAI_PROVIDER}/models/credentials"
    llm = {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192", "function_calling_type": "tool_call",
           "stream_function_calling": "supported"}
    for model, model_type, extra in ((MODEL_NAME, "llm", llm), ("baai/bge-m3", "text-embedding", {"context_size": "8192", "max_chunks": "32"}),
                                     ("cohere/rerank-v3.5", "rerank", {"context_size": "4096"})):
        credentials = {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **extra}
        c.post(base, json={"model": model, "model_type": model_type, "name": "model-proxy", "credentials": credentials})


def api_tool(c, ctx) -> str:
    c.step("api-tool")
    schema = c.get(f"{T}/api/remote", params={"url": f"{FAKE_HTTP}/openapi/parity.json"}).json()["schema"]
    name = f"parity yc api {ctx.nonce}"
    c.post(f"{T}/api/add", json={"provider": name, "credentials": {"auth_type": "none"}, "schema_type": "openapi", "schema": schema,
                                 "icon": {"content": "🌦️", "background": "#FEF7C3"}, "privacy_policy": "", "custom_disclaimer": "",
                                 "labels": []})
    provider_id = next(p["id"] for p in c.get(f"{W}/tools/api").json() if p.get("name") == name)
    return name, provider_id


def app_tools(api: tuple) -> list:
    """Tools of an agent-chat app as the app editor saves them [Hợp đồng: agent_mode.tools]."""
    # Built-in tools are left out of what the model sees: HCC-BE writes its own descriptions for them
    # (clean-room), so the tool schema sent to the model would differ from Dify's. API tools take their
    # descriptions from the OpenAPI document and plugin tools from the plugin package: the same on both.
    return [
        {"provider_id": JSON_PROVIDER, "provider_type": "builtin", "provider_name": JSON_PROVIDER, "tool_name": "parse",
         "tool_label": "JSON Parse", "tool_parameters": {"ensure_ascii": False}, "enabled": True, "notAuthor": False},
        {"provider_id": api[1], "provider_type": "api", "provider_name": api[0], "tool_name": "getWeather", "tool_label": "getWeather",
         "tool_parameters": {}, "enabled": True, "notAuthor": False},
        {"provider_id": "time", "provider_type": "builtin", "provider_name": "time", "tool_name": "current_time", "tool_label": "Time",
         "tool_parameters": {}, "enabled": False, "notAuthor": False},
    ]


def agent_config(strategy: str, tools: list, max_iteration: int = 5, prompt: str = "") -> dict:
    return {
        "pre_prompt": prompt or "Bạn là trợ lý. Dùng công cụ khi cần, trả lời ngắn bằng tiếng Việt.",
        "prompt_type": "simple", "chat_prompt_config": {}, "completion_prompt_config": {}, "user_input_form": [],
        "dataset_query_variable": "", "opening_statement": "", "suggested_questions": [], "more_like_this": {"enabled": False},
        "suggested_questions_after_answer": {"enabled": False}, "speech_to_text": {"enabled": False},
        "text_to_speech": {"enabled": False, "voice": "", "language": ""}, "retriever_resource": {"enabled": False},
        "sensitive_word_avoidance": {"enabled": False, "type": "", "config": {}},
        "agent_mode": {"enabled": True, "max_iteration": max_iteration, "strategy": strategy, "tools": tools},
        "model": {**LLM_B, "completion_params": {"temperature": 0, "max_tokens": 512}},
        "dataset_configs": {"retrieval_model": "multiple", "top_k": 4, "reranking_enable": False, "datasets": {"datasets": []}},
        "file_upload": {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}},
        "external_data_tools": [],
    }


def chat(c, base: str, cfg: dict, query: str, conversation: str = ""):
    time.sleep(APART)
    body = {"response_mode": "streaming", "conversation_id": conversation, "query": query, "inputs": {}, "model_config": cfg,
            "parent_message_id": None, "files": []}
    resp = c.post(f"{base}/chat-messages", json=body)
    events = wf.sse_events(resp)
    end = next((e for e in reversed(events) if e.get("event") == "message_end"), {})
    first = next((e for e in events if e.get("conversation_id")), {})
    return end.get("message_id") or end.get("id"), first.get("conversation_id", "")


def agent_chat_app(c, ctx, api: tuple, apps: list):
    c.step("chat:create")
    app = wf.create_app(c, f"parity yc chat {ctx.nonce}", "agent-chat")
    apps.append(app)
    base = f"/console/api/apps/{app}"
    c.step("chat:function-call")
    cfg = agent_config("function_call", app_tools(api))
    c.post(f"{base}/model-config", json=cfg)
    c.get(base)
    message, conversation = chat(c, base, cfg, 'Lấy trường "name" của {"name": "Huế", "id": 3} bằng công cụ JSON, rồi cho biết thời tiết ở đó.')
    c.step("chat:logs")
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation, "message_id": message}, expect=None)
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation, "message_id": "00000000-0000-0000-0000-000000000000"},
          expect=None)
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation}, expect=None)
    c.get(f"{base}/chat-messages", params={"conversation_id": conversation, "limit": 10})
    c.step("chat:second-turn")
    second, _ = chat(c, base, cfg, "Còn ở Cần Thơ thì sao?", conversation)
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation, "message_id": second}, expect=None)
    c.step("chat:react")
    react = agent_config("react", app_tools(api))
    c.post(f"{base}/model-config", json=react)
    message, conversation = chat(c, base, react, "Thời tiết ở Hà Nội thế nào?")
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation, "message_id": message}, expect=None)
    c.step("chat:max-iteration")
    capped = agent_config("function_call", app_tools(api), max_iteration=1)
    c.post(f"{base}/model-config", json=capped)
    message, conversation = chat(c, base, capped, "Hỏi thời tiết lần lượt ở Hà Nội, Huế và Cần Thơ rồi so sánh.")
    c.get(f"{base}/agent/logs", params={"conversation_id": conversation, "message_id": message}, expect=None)
    c.step("chat:invalid")
    c.post(f"{base}/model-config", json=agent_config("function_call", app_tools(api), max_iteration=100), expect=None)
    c.post(f"{base}/model-config", json=agent_config("unknown", app_tools(api)), expect=None)
    bad_tool = [{"provider_id": "time", "provider_type": "builtin", "provider_name": "time", "tool_name": "khong_co",
                 "tool_parameters": {}, "enabled": True}]
    c.post(f"{base}/model-config", json=agent_config("function_call", bad_tool), expect=None)
    c.step("chat:service-api")
    c.post(f"{base}/model-config", json=cfg)
    key = c.post(f"{base}/api-keys").json()["token"]
    time.sleep(APART)
    c.post("/v1/chat-messages", json={"inputs": {}, "query": "Thời tiết Hà Nội?", "response_mode": "blocking", "user": f"parity-{ctx.nonce}"},
           headers={"Authorization": f"Bearer {key}"}, expect=None)
    time.sleep(APART)
    c.post("/v1/chat-messages", json={"inputs": {}, "query": "Thời tiết Huế?", "response_mode": "streaming", "user": f"parity-{ctx.nonce}"},
           headers={"Authorization": f"Bearer {key}"}, expect=None)


def agent_tools(api: tuple) -> list:
    """The `tools` parameter of an agent node as the canvas saves it [Hợp đồng: agent_parameters.tools]."""
    return [
        {"enabled": True, "provider_name": api[1], "provider_show_name": api[0], "type": "api", "tool_name": "getWeather",
         "tool_label": "getWeather", "tool_description": "Nhiệt độ của một thành phố", "settings": {},
         "parameters": {"city": {"auto": 1, "value": None}}, "extra": {"description": "Nhiệt độ của một thành phố"}},
        {"enabled": True, "provider_name": JSON_PROVIDER, "provider_show_name": "json_process", "type": "builtin", "tool_name": "parse",
         "tool_label": "JSON Parse", "tool_description": "Parse JSON", "settings": {},
         "parameters": {"content": {"auto": 1, "value": None}, "json_filter": {"auto": 1, "value": None},
                        "ensure_ascii": {"auto": 0, "value": {"type": "constant", "value": False}}},
         "extra": {"description": "Trích một trường của JSON"}},
    ]


def agent_node(g: Graph, node_id: str, strategy: str, label: str, uid: str, api: tuple, query: str, iterations: int = 5):
    model = {**LLM_B, "model": MODEL_NAME, "model_type": "llm", "type": "model-selector",
             "completion_params": {"temperature": 0, "max_tokens": 512}}
    model.pop("name", None)
    g.node(node_id, "agent", label, agent_strategy_provider_name=AGENT_PROVIDER, agent_strategy_name=strategy,
           agent_strategy_label=label, plugin_unique_identifier=uid, output_schema=None, tool_node_version="2",
           agent_parameters={"model": {"type": "constant", "value": model},
                             "tools": {"type": "constant", "value": agent_tools(api)},
                             "instruction": {"type": "constant", "value": "Bạn là trợ lý. Dùng công cụ khi cần, trả lời ngắn."},
                             "query": {"type": "constant", "value": query},
                             "maximum_iterations": {"type": "constant", "value": iterations}})


def agent_workflow(c, ctx, uid: str, api: tuple, apps: list):
    c.step("node:sync")
    app = wf.create_app(c, f"parity yc wf {ctx.nonce}", "workflow")
    apps.append(app)
    draft = wf.Draft(c, app)
    g = Graph()
    g.node("start", "start", variables=[var("city")])
    agent_node(g, "fc", "function_calling", "FunctionCalling", uid, api, "Thời tiết ở {{#start.city#}} thế nào? Trả lời một câu.")
    agent_node(g, "react", "ReAct", "ReAct", uid, api,
               'Dùng công cụ JSON để lấy trường "name" của {"name": "Hội An", "id": 7}, rồi trả lời tên đó.')
    agent_node(g, "capped", "function_calling", "FunctionCalling", uid, api,
               "Hỏi thời tiết lần lượt ở Hà Nội, Huế và Cần Thơ rồi so sánh.", iterations=1)
    g.node("end", "end", outputs=end_outputs(("fc", "fc", "text"), ("react", "react", "text"), ("capped", "capped", "text"),
                                             ("fc_json", "fc", "json")))
    g.chain("start", "fc", "react", "capped", "end")
    draft.sync(g.build())
    c.step("node:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"city": "Huế"})))
    c.step("node:single")
    draft.node_run("fc", {"fc.#start.city#": "Cần Thơ"})
    c.step("node:errors")
    g2 = Graph()
    g2.node("start", "start", variables=[])
    g2.node("missing", "agent", "Thiếu", agent_strategy_provider_name="langgenius/khong_co/khong_co", agent_strategy_name="x",
            agent_strategy_label="x", agent_parameters={}, tool_node_version="2")
    g2.node("end", "end", outputs=[])
    g2.chain("start", "missing", "end")
    draft.sync(g2.build())
    draft.run({}, expect=None)


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    install(c, OAI_UID, step="install-oai")
    register_models(c, ctx)
    uid = install_file(c, AGENT_PACKAGE, step="install-agent")
    install_file(c, JSON_PACKAGE, step="install-json")
    apps: list[str] = []
    api = None
    try:
        c.step("strategies")
        c.get(f"{W}/agent-providers")
        c.get(f"{W}/agent-provider/{AGENT_PROVIDER}")
        c.get(f"{W}/agent-provider/langgenius/khong_co/khong_co", expect=None)
        c.get(f"{W}/agent-provider/khong_co", expect=None)
        api = api_tool(c, ctx)
        agent_chat_app(c, ctx, api, apps)
        agent_workflow(c, ctx, uid, api, apps)
    finally:
        c.step("delete:apps")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
        if api:
            c.step("delete:api")
            c.post(f"{T}/api/delete", json={"provider": api[0]}, expect=None)
        remove_models(c, OAI_PROVIDER)
        c.step("uninstall-all")
        for item in plugins(c):
            c.post(f"{toolsteps.P}/uninstall", json={"plugin_installation_id": item["id"]})
        c.step("end-state")
        c.get(f"{toolsteps.P}/list", params={"page": 1, "page_size": 100})
        c.post(f"{toolsteps.P}/tasks/delete_all")
