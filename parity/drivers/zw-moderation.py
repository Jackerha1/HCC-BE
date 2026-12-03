"""Flow (zw): content moderation of an app through an API-based extension and through a plugin model, and an external
data tool, in workspace B (model-proxy models through the OpenAI-API-compatible plugin):

  extension   an API-based extension on the fake HTTP server (its documented protocol: ping, app.moderation.input,
              app.moderation.output, app.external_data_tool.query)
  api         a chat app moderated by the extension: a clean question, a blocked question (direct output), a rewritten
              question (overridden), a blocked answer (model-proxy's long flagged stream); a chatflow with the same
              moderation feature; the extension failing
  external    an external data tool on the extension: Dify 1.20.0 refuses every run of an app with an enabled one
              (400 "model is required", chat and completion alike, measured 2026-12-02), runs with a disabled one, and
              refuses an unknown tool type when saving and running
  plugin      the OpenAI plugin (langgenius/openai 1.2.1) with its API base on model-proxy (credential check and
              /v1/moderations answer synthetically): moderation type openai_moderation on the chat app
Workspace B ends as it started (no plugins, no extensions).
"""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER
from paritylib.toolsteps import LLM_B

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
EXT = "http://host.docker.internal:5018"
OPENAI_PACKAGE = "langgenius-openai_1.2.1.signed.difypkg"
OPENAI_PROVIDER = "langgenius/openai/openai"
MODEL_PROXY_BASE = "http://host.docker.internal:8091"
THINK = 1.5
FLAGGED = "[[parity:long-stream-flagged]]"


def config(moderation: dict, external: list | None = None) -> dict:
    return {
        "pre_prompt": "Bạn là trợ lý. Dữ liệu ngoài: {{ngoai}}. Trả lời ngắn trong một câu.",
        "prompt_type": "simple", "chat_prompt_config": {}, "completion_prompt_config": {},
        "user_input_form": [{"text-input": {"label": "Tên", "variable": "name", "required": False, "max_length": 48, "default": ""}},
                            {"external_data_tool": {"label": "Ngoài", "variable": "ngoai", "type": "api", "enabled": True}}]
        if external else [{"text-input": {"label": "Tên", "variable": "name", "required": False, "max_length": 48, "default": ""}}],
        "dataset_query_variable": "", "opening_statement": "", "suggested_questions": [],
        "more_like_this": {"enabled": False}, "suggested_questions_after_answer": {"enabled": False},
        "speech_to_text": {"enabled": False}, "text_to_speech": {"enabled": False, "voice": "", "language": ""},
        "retriever_resource": {"enabled": False}, "sensitive_word_avoidance": moderation,
        "agent_mode": {"enabled": False, "max_iteration": 5, "strategy": "function_call", "tools": []},
        "model": LLM_B,
        "dataset_configs": {"retrieval_model": "multiple", "top_k": 4, "reranking_enable": False, "datasets": {"datasets": []}},
        "file_upload": {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}},
        "external_data_tools": external or [],
    }


def ask(c, app: str, cfg: dict, query: str, inputs=None, mode="streaming"):
    time.sleep(THINK)
    return c.post(f"/console/api/apps/{app}/chat-messages", json={"response_mode": mode, "conversation_id": "", "query": query,
                                                                  "inputs": inputs or {"name": "An"}, "model_config": cfg,
                                                                  "parent_message_id": None, "files": []}, **E)


def api_moderation(c, ctx, ext: str, apps: list):
    c.step("api:app")
    app = wf.create_app(c, f"parity zw {ctx.nonce}", "chat")
    apps.append(app)
    moderation = {"enabled": True, "type": "api", "config": {
        "api_based_extension_id": ext, "inputs_config": {"enabled": True, "preset_response": "Câu hỏi bị chặn (cấu hình)"},
        "outputs_config": {"enabled": True, "preset_response": "Câu trả lời bị chặn (cấu hình)"}}}
    external = [{"enabled": True, "type": "api", "label": "Ngoài", "variable": "ngoai", "icon": "", "icon_background": "",
                 "config": {"api_based_extension_id": ext}}]
    cfg = config(moderation)
    c.post(f"/console/api/apps/{app}/model-config", json=cfg, **E)
    c.post(f"/console/api/apps/{app}/model-config", json=config({**moderation, "config": {"inputs_config": {"enabled": True}}}), **E)
    c.post(f"/console/api/apps/{app}/model-config", json=config({**moderation, "config": {**moderation["config"],
                                                                                           "api_based_extension_id": "khong-co"}}), **E)
    c.get(f"/console/api/apps/{app}")
    c.step("api:ask")
    for query in ("Xin chào", "Từ cấm ở đây", "Hãy sửa câu này", FLAGGED):
        ask(c, app, cfg, query)
    ask(c, app, cfg, "Từ cấm ở đây", mode="blocking")
    ask(c, app, cfg, FLAGGED, mode="blocking")
    c.step("api:inputs-only")
    only_inputs = config({"enabled": True, "type": "api", "config": {"api_based_extension_id": ext,
                                                                    "inputs_config": {"enabled": True, "preset_response": ""},
                                                                    "outputs_config": {"enabled": False}}})
    ask(c, app, only_inputs, "Từ cấm ở đây")
    ask(c, app, only_inputs, FLAGGED)
    ask(c, app, only_inputs, "Xin chào", inputs={"name": "cấm"})
    c.step("api:failing")
    broken = c.post("/console/api/api-based-extension", json={"name": f"parity zw hỏng {ctx.nonce}",
                                                              "api_endpoint": f"{EXT}/extension", "api_key": "parity-ext-key"}).json()
    jobs.sql(c, f"update api_based_extensions set api_endpoint = '{EXT}/extension-500' where id = '{broken['id']}'")
    failing = config({"enabled": True, "type": "api", "config": {"api_based_extension_id": broken["id"],
                                                                "inputs_config": {"enabled": True, "preset_response": "x"},
                                                                "outputs_config": {"enabled": False}}})
    ask(c, app, failing, "Xin chào")
    ask(c, app, failing, "Xin chào", mode="blocking")
    c.delete(f"/console/api/api-based-extension/{broken['id']}", **E)

    c.step("external")
    off = config({"enabled": False}, [{**external[0], "enabled": False}])
    ask(c, app, config({"enabled": False}, external), "Xin chào")
    ask(c, app, config(moderation, external), "Xin chào", mode="blocking")
    ask(c, app, off, "Xin chào", mode="blocking")
    other = config({"enabled": False}, [{**external[0], "type": "khong-co"}])
    c.post(f"/console/api/apps/{app}/model-config", json=other, **E)
    ask(c, app, other, "Xin chào", mode="blocking")
    c.post(f"/console/api/apps/{app}/model-config", json=config(moderation, external), **E)
    c.get(f"/console/api/apps/{app}")

    c.step("api:published")
    c.post(f"/console/api/apps/{app}/model-config", json=cfg, **E)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    auth = {"Authorization": f"Bearer {key}"}
    for query in ("Xin chào", "Từ cấm ở đây", FLAGGED):
        time.sleep(THINK)
        c.post("/v1/chat-messages", json={"inputs": {"name": "An"}, "query": query, "response_mode": "blocking", "user": f"zw-{ctx.nonce}"},
               headers=auth, **E)

    c.step("api:chatflow")
    flow = wf.create_app(c, f"parity zw chatflow {ctx.nonce}", "advanced-chat")
    apps.append(flow)
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[])
    wf.llm_node(g, "llm", "Trả lời ngắn.", "{{#sys.query#}}")
    g.node("answer", "answer", "Trả lời", answer="{{#llm.text#}}")
    g.chain("start", "llm", "answer")
    draft = wf.Draft(c, flow)
    draft.sync(g.build(), {"sensitive_word_avoidance": moderation})
    for query in ("Xin chào", "Từ cấm ở đây", FLAGGED):
        time.sleep(THINK)
        c.post(f"/console/api/apps/{flow}/advanced-chat/workflows/draft/run", json={"query": query, "inputs": {}, "conversation_id": "",
                                                                                     "files": []}, **E)
    return app


def plugin_moderation(c, ctx, app: str):
    c.step("plugin:install")
    toolsteps.install_file(c, OPENAI_PACKAGE, step="install-openai")
    P = f"/console/api/workspaces/current/model-providers/{OPENAI_PROVIDER}"
    c.get(P, **E)
    c.post(f"{P}/credentials", json={"credentials": {"openai_api_key": "parity-khong-dung", "openai_api_base": "http://127.0.0.1:9"}}, **E)
    c.post(f"{P}/credentials", json={"credentials": {"openai_api_key": ctx.secret("openrouter_api_key"),
                                                     "openai_api_base": MODEL_PROXY_BASE}, "name": "proxy zw"})
    c.get(f"{P}/credentials", **E)
    c.get("/console/api/workspaces/current/models/model-types/moderation", **E)
    c.step("plugin:ask")
    moderation = {"enabled": True, "type": "openai_moderation", "config": {
        "inputs_config": {"enabled": True, "preset_response": "OpenAI chặn câu hỏi"},
        "outputs_config": {"enabled": True, "preset_response": "OpenAI chặn câu trả lời"}}}
    cfg = config(moderation)
    c.post(f"/console/api/apps/{app}/model-config", json=cfg, **E)
    for query in ("Xin chào", "Từ cấm ở đây", FLAGGED):
        ask(c, app, cfg, query)
    ask(c, app, cfg, "Từ cấm ở đây", mode="blocking")


def run(c, ctx):
    toolsteps.prepare_b(c, ctx)
    apps: list[str] = []
    ext = None
    try:
        c.step("extension")
        ext = c.post("/console/api/api-based-extension", json={"name": f"parity zw {ctx.nonce}", "api_endpoint": f"{EXT}/extension",
                                                                "api_key": "parity-ext-key"}).json()["id"]
        app = api_moderation(c, ctx, ext, apps)
        plugin_moderation(c, ctx, app)
    finally:
        c.step("cleanup")
        for app_id in apps:
            c.delete(f"/console/api/apps/{app_id}", expect=(204, 404))
        if ext:
            c.delete(f"/console/api/api-based-extension/{ext}", expect=None)
        for item in c.get("/console/api/api-based-extension").json() or []:
            c.delete(f"/console/api/api-based-extension/{item['id']}", expect=None)
        toolsteps.cleanup_b(c)
