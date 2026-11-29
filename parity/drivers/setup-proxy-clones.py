"""One-time, idempotent setup in Dify for deterministic parity runs (not recorded).

1. Install the OpenAI-API-compatible model provider plugin (pinned version) from the marketplace.
2. Register three models on it, all pointing at model-proxy (http://host.docker.internal:8091/v1):
   LLM google/gemma-4-31b-it, embedding baai/bge-m3, rerank cohere/rerank-v3.5 - the same
   upstream models the original chatflow uses through the OpenRouter plugin.
3. Clone the GPLX knowledge base (same process rule and retrieval settings, same 6 files)
   with embedding and rerank through the proxy.
4. Clone the "Trợ lý Hành chính công" chatflow from its DSL (.ifpkg app.yaml), swapping the model
   provider; point its knowledge retrieval at the cloned dataset (the DSL holds dataset ids
   encrypted, so this is done on the draft), publish it and create a Service API key for it.
Ids are saved to .state/ids.yaml. Dify code is not modified; only data created through its API.
"""

import re
import time

import httpx

from paritylib import apppkg

ORIGINAL_DATASET_ID = "c996d17c-dbf7-47ee-a316-49932bba2ca3"
ORIGINAL_APP_NAME = "Trợ lý Hành chính công"
PLUGIN_ID = "langgenius/openai_api_compatible"
PLUGIN_IDENTIFIER = "langgenius/openai_api_compatible:0.0.87@f91aff12eb99ddf7a35c82403f25f086fd65391914c3f5d48ce6f702bc7274ef"
PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
ORIGINAL_PROVIDER = "langgenius/openrouter/openrouter"
PROXY_URL = "http://host.docker.internal:8091/v1"
CLONE_DATASET_NAME = "GPLX (parity, model-proxy)"
CLONE_APP_NAME = "Trợ lý Hành chính công (parity, model-proxy)"

MODELS = [
    ("google/gemma-4-31b-it", "llm", {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192"}),
    ("baai/bge-m3", "text-embedding", {"context_size": "8192", "max_chunks": "32"}),
    ("cohere/rerank-v3.5", "rerank", {"context_size": "4096"}),
]


def install_plugin(c, ctx):
    c.step("plugin")
    plugins = c.get("/console/api/workspaces/current/plugin/list", params={"page": 1, "page_size": 256}).json().get("plugins", [])
    if any(p.get("plugin_id") == PLUGIN_ID for p in plugins):
        ctx.log("plugin already installed")
        return
    task = c.post("/console/api/workspaces/current/plugin/install/marketplace", json={"plugin_unique_identifiers": [PLUGIN_IDENTIFIER]}).json()
    if task.get("all_installed"):
        return
    c.poll(f"/console/api/workspaces/current/plugin/tasks/{task['task_id']}",
           lambda d: d.get("task", {}).get("status") in ("success", "failed"), interval=3)
    status = c.get(f"/console/api/workspaces/current/plugin/tasks/{task['task_id']}").json()["task"]
    if status["status"] != "success":
        raise RuntimeError(f"plugin install failed: {status}")
    ctx.log(f"installed {PLUGIN_IDENTIFIER}")


def register_models(c, ctx):
    c.step("models")
    api_key = ctx.secret("openrouter_api_key")
    base = f"/console/api/workspaces/current/model-providers/{PROVIDER}/models/credentials"
    for model, model_type, extra in MODELS:
        current = c.get(base, params={"model": model, "model_type": model_type}).json()
        if current.get("available_credentials"):
            ctx.log(f"model {model} ({model_type}) already registered")
            continue
        credentials = {"endpoint_url": PROXY_URL, "api_key": api_key, **extra}
        c.post(base, json={"model": model, "model_type": model_type, "name": "model-proxy", "credentials": credentials})
        ctx.log(f"registered {model} ({model_type}) -> {PROXY_URL}")


def ensure_default_models(c, ctx):
    """POST /datasets/indexing-estimate uses the workspace default embedding model, so set it if unset.

    Only text-embedding: a default LLM would also drive conversation naming of every app in the
    workspace (including the original one). Note POST default-model replaces the whole list of
    defaults with the one sent, so the current defaults are sent back together with the new one.
    """
    c.step("default-models")
    current = {}
    for model_type in ("llm", "text-embedding", "rerank", "speech2text", "tts", "moderation"):
        data = c.get("/console/api/workspaces/current/default-model", params={"model_type": model_type}).json().get("data")
        if data:
            current[model_type] = {"model_type": model_type, "provider": data["provider"]["provider"], "model": data["model"]}
    if "text-embedding" in current:
        ctx.log(f"default text-embedding already set to {current['text-embedding']['model']}")
        return
    current["text-embedding"] = {"model_type": "text-embedding", "provider": PROVIDER, "model": "baai/bge-m3"}
    c.post("/console/api/workspaces/current/default-model", json={"model_settings": list(current.values())})
    ctx.log("default text-embedding set to baai/bge-m3 (model-proxy)")


def _find_dataset(c, name):
    data = c.get("/console/api/datasets", params={"page": 1, "limit": 100, "keyword": name}).json().get("data", [])
    return next((d for d in data if d["name"] == name), None)


def clone_dataset(c, ctx) -> str:
    c.step("dataset")
    existing = _find_dataset(c, CLONE_DATASET_NAME)
    if existing:
        ctx.log(f"dataset clone exists: {existing['id']}")
        return existing["id"]
    original = c.get(f"/console/api/datasets/{ORIGINAL_DATASET_ID}").json()
    docs = c.get(f"/console/api/datasets/{ORIGINAL_DATASET_ID}/documents", params={"page": 1, "limit": 100}).json()["data"]
    rule = c.get("/console/api/datasets/process-rule", params={"document_id": docs[0]["id"]}).json()
    retrieval = dict(original["retrieval_model_dict"])
    if retrieval.get("reranking_model", {}).get("reranking_provider_name"):
        retrieval["reranking_model"] = {**retrieval["reranking_model"], "reranking_provider_name": PROVIDER}

    file_ids = []
    for path in sorted(ctx.kb_docs.glob("*.txt")):
        with open(path, "rb") as fh:
            uploaded = c.post("/console/api/files/upload", files={"file": (path.name, fh, "text/plain")}, data={"source": "datasets"}).json()
        file_ids.append(uploaded["id"])
    ctx.log(f"uploaded {len(file_ids)} files")

    body = {
        "data_source": {"type": "upload_file", "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": file_ids}}},
        "indexing_technique": original["indexing_technique"],
        "process_rule": {"mode": rule["mode"], "rules": rule["rules"]},
        "doc_form": original.get("doc_form") or docs[0].get("doc_form") or "text_model",
        "doc_language": docs[0].get("doc_language") or "Vietnamese",
        "embedding_model": "baai/bge-m3",
        "embedding_model_provider": PROVIDER,
        "retrieval_model": retrieval,
    }
    created = c.post("/console/api/datasets/init", json=body).json()
    dataset_id, batch = created["dataset"]["id"], created["batch"]
    c.patch(f"/console/api/datasets/{dataset_id}", json={"name": CLONE_DATASET_NAME, "permission": original.get("permission", "only_me")})
    ctx.log(f"indexing {len(file_ids)} documents into {dataset_id} (batch {batch})")
    c.poll(f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status",
           lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=10, timeout=7200)
    status = c.get(f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status").json()["data"]
    errors = [x for x in status if x["indexing_status"] != "completed"]
    if errors:
        raise RuntimeError(f"indexing failed for {len(errors)} documents: {[e.get('error') for e in errors]}")
    ctx.log(f"indexed: {sum(x.get('completed_segments', 0) for x in status)} segments")
    return dataset_id


def _find_app(c, name):
    data = c.get("/console/api/apps", params={"page": 1, "limit": 100, "name": name}).json().get("data", [])
    return next((a for a in data if a["name"] == name), None)


def point_app_at_dataset(c, ctx, app_id, dataset_id):
    """The DSL carries dataset ids encrypted per workspace, so the import keeps the original dataset.
    Rewrite knowledge-retrieval nodes in the draft to the clone dataset, then publish again."""
    draft = c.get(f"/console/api/apps/{app_id}/workflows/draft").json()
    changed = 0
    for node in draft["graph"]["nodes"]:
        if node["data"].get("type") == "knowledge-retrieval" and node["data"].get("dataset_ids") != [dataset_id]:
            node["data"]["dataset_ids"] = [dataset_id]
            changed += 1
    if not changed:
        return False
    c.post(f"/console/api/apps/{app_id}/workflows/draft", json={
        "graph": draft["graph"], "features": draft["features"], "hash": draft["hash"],
        "conversation_variables": draft.get("conversation_variables", [])})
    c.post(f"/console/api/apps/{app_id}/workflows/publish", json={"marked_name": "parity baseline", "marked_comment": "model-proxy clone"})
    ctx.log(f"knowledge retrieval of {app_id} now reads dataset {dataset_id}; republished")
    return True


def clone_app(c, ctx, dataset_id) -> str:
    c.step("app")
    existing = _find_app(c, CLONE_APP_NAME)
    if existing:
        ctx.log(f"app clone exists: {existing['id']}")
        point_app_at_dataset(c, ctx, existing["id"], dataset_id)
        return existing["id"]
    original = _find_app(c, ORIGINAL_APP_NAME)
    if not original:
        raise RuntimeError(f"original app '{ORIGINAL_APP_NAME}' not found")
    dsl = apppkg.app_yaml(apppkg.export_package(c, original["id"]))
    dsl = dsl.replace(ORIGINAL_PROVIDER, PROVIDER)
    # Plugin dependency of the DSL: point it at the provider the clone really uses.
    dsl = re.sub(r"langgenius/openrouter:[^\s'\"]+", PLUGIN_IDENTIFIER, dsl)
    app_id = apppkg.import_yaml(c, dsl, CLONE_APP_NAME)
    if not point_app_at_dataset(c, ctx, app_id, dataset_id):
        c.post(f"/console/api/apps/{app_id}/workflows/publish", json={"marked_name": "parity baseline", "marked_comment": "model-proxy clone"})
    ctx.log(f"imported and published app clone {app_id}")
    return app_id


def ensure_api_key(c, ctx, app_id) -> str:
    c.step("api-key")
    key = ctx.state.get("proxy_app_api_key")
    keys = c.get(f"/console/api/apps/{app_id}/api-keys").json().get("data", [])
    if key and any(k.get("token") == key for k in keys):
        return key
    return c.post(f"/console/api/apps/{app_id}/api-keys").json()["token"]


def check_proxy(ctx):
    try:
        stats = httpx.get("http://127.0.0.1:8091/__proxy__/stats", timeout=3).json()
    except httpx.HTTPError as exc:
        raise RuntimeError("model-proxy is not running on :8091 (run `parity up`)") from exc
    if stats["mode"] == "replay":
        raise RuntimeError("model-proxy is in replay mode; setup needs record mode")


def run(c, ctx):
    from paritylib import config

    check_proxy(ctx)
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    install_plugin(c, ctx)
    register_models(c, ctx)
    ensure_default_models(c, ctx)
    dataset_id = clone_dataset(c, ctx)
    app_id = clone_app(c, ctx, dataset_id)
    key = ensure_api_key(c, ctx, app_id)
    config.save_state({"proxy_dataset_id": dataset_id, "proxy_app_id": app_id, "proxy_app_api_key": key,
                       "original_dataset_id": ORIGINAL_DATASET_ID, "setup_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    ctx.log(f"state saved: dataset {dataset_id}, app {app_id}")
