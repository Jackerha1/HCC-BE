"""Flow i-model-providers: model providers of workspace B (credentials, models, defaults, load balancing).

Workspace B starts without plugins. The flow installs two model plugins from their .difypkg files:
  OpenRouter              provider-level credentials (one api_key for every model)
  OpenAI-API-compatible   per-model credentials; its three models point at model-proxy, so every
                          validation call (llm, text-embedding, rerank) is cached and repeatable
and removes everything again at the end (credentials, models, defaults are reset, plugins
uninstalled), so each recording starts from the same state. Workspace A is never touched.

Covers the console provider pages (list, summary, credits, icons, parameter rules, model types,
default models, preferred provider type, enable/disable, load balancing), the Service API model
list, and the error branches Dify answers for bad input.
"""

from paritylib.flowsteps import (
    OAI_ID,
    OAI_PROVIDER,
    OAI_UID,
    OPENROUTER_ID,
    OPENROUTER_PROVIDER,
    OPENROUTER_UID,
    PROXY_MODELS,
    PROXY_URL,
    W,
    install,
    login_b,
    provider_credentials,
    register_proxy_models,
    remove_models,
    require_clean,
    uninstall,
)

LLM, EMBED, RERANK = (m[0] for m in PROXY_MODELS)
MODEL_TYPES = ["llm", "text-embedding", "rerank", "speech2text", "tts", "moderation"]


def run(c, ctx):
    key = ctx.secret("openrouter_api_key")
    login_b(c, ctx)
    require_clean(c)
    c.step("empty-providers")
    c.get(f"{W}/model-providers")
    c.get(f"{W}/default-model", params={"model_type": "llm"})
    c.get(f"{W}/models/model-types/llm")

    install(c, OAI_UID, step="install-oai")
    install(c, OPENROUTER_UID, step="install-openrouter")
    tenant_id = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w.get("current"))

    c.step("providers")
    c.get(f"{W}/model-providers")
    c.get(f"{W}/model-providers", params={"model_type": "rerank"})
    c.get(f"{W}/model-providers", params={"model_type": "nope"}, expect=None)
    c.get(f"{W}/model-providers/summary")
    c.get(f"{W}/model-providers/credits")
    for provider in (OAI_PROVIDER, OPENROUTER_PROVIDER):
        c.get(f"/console/api/workspaces/{tenant_id}/model-providers/{provider}/icon_small/en_US", expect=None)
        c.get(f"/console/api/workspaces/{tenant_id}/model-providers/{provider}/icon_small/vi_VN", expect=None)
    c.get(f"/console/api/workspaces/{tenant_id}/model-providers/langgenius/nope/nope/icon_small/en_US", expect=None)
    c.get(f"{W}/model-providers/{OPENROUTER_PROVIDER}/checkout-url", expect=None)
    c.get(f"{W}/model-providers/{OPENROUTER_PROVIDER}/models")

    # ---------------------------------------------------------------- provider-level credentials
    base = f"{W}/model-providers/{OPENROUTER_PROVIDER}"
    c.step("provider-credentials")
    c.get(f"{base}/credentials")
    c.post(f"{base}/credentials/validate", json={"credentials": {"api_key": "sk-or-parity-invalid"}}, expect=None)
    c.post(f"{base}/credentials/validate", json={"credentials": {"api_key": key}})
    c.post(f"{base}/credentials/validate", json={}, expect=None)
    c.post(f"{base}/credentials", json={"credentials": {"api_key": key}, "name": "openrouter-a"})
    c.post(f"{base}/credentials", json={"credentials": {"api_key": key}, "name": "openrouter-a"}, expect=None)  # same name
    c.post(f"{base}/credentials", json={"credentials": {"api_key": "sk-or-parity-invalid"}, "name": "bad"}, expect=None)
    c.get(f"{base}/credentials")
    c.post(f"{base}/credentials", json={"credentials": {"api_key": key}, "name": "openrouter-b"})
    ids = provider_credentials(c, OPENROUTER_PROVIDER)
    c.get(f"{base}/credentials", params={"credential_id": ids["openrouter-a"]})
    c.put(f"{base}/credentials", json={"credential_id": ids["openrouter-b"], "credentials": {"api_key": key}, "name": "openrouter-b2"})
    c.post(f"{base}/credentials/switch", json={"credential_id": ids["openrouter-b"]})
    c.get(f"{base}/credentials")
    c.post(f"{base}/credentials/switch", json={"credential_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.get(f"{W}/model-providers")
    c.get(f"{base}/models")
    c.get(f"{base}/models/parameter-rules", params={"model": LLM})
    c.post(f"{W}/model-providers/{OPENROUTER_PROVIDER}/preferred-provider-type", json={"preferred_provider_type": "custom"})
    c.post(f"{W}/model-providers/{OPENROUTER_PROVIDER}/preferred-provider-type", json={"preferred_provider_type": "nope"}, expect=None)
    c.get(f"{W}/model-providers/summary")
    c.delete(f"{base}/credentials", json={"credential_id": ids["openrouter-a"]})
    c.get(f"{base}/credentials", params={"credential_id": ids["openrouter-a"]}, expect=None)
    c.get(f"{W}/model-providers")

    # ---------------------------------------------------------------- per-model credentials
    oai = f"{W}/model-providers/{OAI_PROVIDER}"
    c.step("model-credentials")
    c.get(f"{oai}/credentials")
    c.post(f"{oai}/credentials/validate", json={"credentials": {"api_key": key}}, expect=None)
    for model, model_type, extra in PROXY_MODELS:
        creds = {"endpoint_url": PROXY_URL, "api_key": key, **extra}
        c.post(f"{oai}/models/credentials/validate", json={"model": model, "model_type": model_type, "credentials": creds})
    bad = {"endpoint_url": PROXY_URL, "api_key": key, "mode": "chat", "context_size": "4096", "max_tokens_to_sample": "64"}
    c.post(f"{oai}/models/credentials/validate", json={"model": "parity/not-a-model", "model_type": "llm", "credentials": bad}, expect=None)
    c.post(f"{oai}/models/credentials/validate", json={"model": LLM, "model_type": "nope", "credentials": bad}, expect=None)
    register_proxy_models(c, ctx)
    c.step("model-credentials")
    c.get(f"{oai}/models")
    llm = c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm"}).json()
    first_id = (llm.get("available_credentials") or [{}])[0].get("credential_id")
    creds = {"endpoint_url": PROXY_URL, "api_key": key, **PROXY_MODELS[0][2]}
    c.post(f"{oai}/models/credentials", json={"model": LLM, "model_type": "llm", "name": "model-proxy", "credentials": creds}, expect=None)
    c.post(f"{oai}/models/credentials", json={"model": LLM, "model_type": "llm", "name": "model-proxy-2", "credentials": creds})
    llm = c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm"}).json()
    second_id = next(x["credential_id"] for x in llm["available_credentials"] if x["credential_name"] == "model-proxy-2")
    c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm", "credential_id": second_id})
    c.put(f"{oai}/models/credentials", json={"model": LLM, "model_type": "llm", "credential_id": second_id, "name": "model-proxy-2b",
                                             "credentials": creds})
    c.post(f"{oai}/models/credentials/switch", json={"model": LLM, "model_type": "llm", "credential_id": second_id})
    c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm"})
    c.post(f"{oai}/models/credentials/switch", json={"model": LLM, "model_type": "llm", "credential_id": first_id})
    c.delete(f"{oai}/models/credentials", json={"model": LLM, "model_type": "llm", "credential_id": second_id})
    c.delete(f"{oai}/models/credentials", json={"model": LLM, "model_type": "llm", "credential_id": second_id}, expect=None)
    c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm"})
    c.get(f"{oai}/models/parameter-rules", params={"model": LLM})
    c.get(f"{oai}/models/parameter-rules", params={"model": "parity/not-a-model"}, expect=None)
    c.get(f"{oai}/models/parameter-rules", expect=None)

    c.step("enable-disable")
    c.patch(f"{oai}/models/disable", json={"model": EMBED, "model_type": "text-embedding"})
    c.get(f"{oai}/models")
    c.get(f"{W}/models/model-types/text-embedding")
    c.patch(f"{oai}/models/enable", json={"model": EMBED, "model_type": "text-embedding"})
    c.get(f"{oai}/models")
    c.patch(f"{oai}/models/disable", json={"model": "parity/not-a-model", "model_type": "llm"}, expect=None)

    c.step("load-balancing")
    lb_cred = {"endpoint_url": PROXY_URL, "api_key": key, **PROXY_MODELS[0][2]}
    c.post(f"{oai}/models/load-balancing-configs/credentials-validate", json={"model": LLM, "model_type": "llm", "credentials": lb_cred},
           expect=None)
    c.post(f"{oai}/models/load-balancing-configs/00000000-0000-0000-0000-000000000000/credentials-validate",
           json={"model": LLM, "model_type": "llm", "credentials": lb_cred}, expect=None)
    c.post(f"{oai}/models", json={"model": LLM, "model_type": "llm", "load_balancing": {"enabled": True, "configs": [
        {"name": "__inherit__", "credentials": {}, "enabled": True},
        {"name": "lb-proxy", "credentials": lb_cred, "enabled": True},
    ]}}, expect=None)
    c.get(f"{oai}/models/credentials", params={"model": LLM, "model_type": "llm"})
    c.post(f"{oai}/models", json={"model": LLM, "model_type": "llm", "load_balancing": {"enabled": False, "configs": []}}, expect=None)
    c.post(f"{oai}/models", json={"model": LLM, "model_type": "llm", "config_from": "custom-model", "credential_id": first_id}, expect=None)
    c.post(f"{oai}/models", json={}, expect=None)

    c.step("default-models")
    for model_type in MODEL_TYPES:
        c.get(f"{W}/default-model", params={"model_type": model_type})
    c.get(f"{W}/default-model", expect=None)
    c.post(f"{W}/default-model", json={"model_settings": [
        {"model_type": "llm", "provider": OAI_PROVIDER, "model": LLM},
        {"model_type": "text-embedding", "provider": OAI_PROVIDER, "model": EMBED},
        {"model_type": "rerank", "provider": OAI_PROVIDER, "model": RERANK},
    ]})
    for model_type in ("llm", "text-embedding", "rerank"):
        c.get(f"{W}/default-model", params={"model_type": model_type})
    c.post(f"{W}/default-model", json={"model_settings": [{"model_type": "llm", "provider": OAI_PROVIDER, "model": "parity/not-a-model"}]},
           expect=None)
    c.post(f"{W}/default-model", json={"model_settings": [{"model_type": "nope", "provider": OAI_PROVIDER, "model": LLM}]}, expect=None)
    c.post(f"{W}/default-model", json={"model_settings": [{"model_type": "llm", "provider": OPENROUTER_PROVIDER, "model": LLM}]})
    c.get(f"{W}/default-model", params={"model_type": "llm"})
    c.get(f"{W}/default-model", params={"model_type": "text-embedding"})

    c.step("model-types")
    for model_type in MODEL_TYPES:
        c.get(f"{W}/models/model-types/{model_type}")
    c.get(f"{W}/models/model-types/nope", expect=None)

    c.step("service-api")
    key_row = c.post("/console/api/datasets/api-keys").json()
    for model_type in ("text-embedding", "rerank", "llm"):
        c.get(f"/v1/workspaces/current/models/model-types/{model_type}", headers={"Authorization": f"Bearer {key_row['token']}"})
    c.get("/v1/workspaces/current/models/model-types/text-embedding", headers={"Authorization": "Bearer ds-parity-invalid"}, expect=None)
    c.get("/v1/workspaces/current/models/model-types/text-embedding", expect=None)
    c.delete(f"/console/api/datasets/api-keys/{key_row['id']}")

    # ---------------------------------------------------------------- cleanup
    c.step("cleanup")
    c.post(f"{W}/default-model", json={"model_settings": []}, expect=None)
    for model_type in ("llm", "text-embedding", "rerank"):
        c.get(f"{W}/default-model", params={"model_type": model_type})
    remove_models(c, OAI_PROVIDER)
    c.step("cleanup")
    for credential_id in provider_credentials(c, OPENROUTER_PROVIDER).values():
        c.delete(f"{base}/credentials", json={"credential_id": credential_id})
    c.delete(f"{base}/credentials", json={"credential_id": "00000000-0000-0000-0000-000000000000"}, expect=None)
    c.post(f"{W}/model-providers/{OPENROUTER_PROVIDER}/preferred-provider-type", json={"preferred_provider_type": "system"})
    c.get(f"{W}/model-providers")
    uninstall(c, OPENROUTER_ID, step="uninstall-openrouter")
    uninstall(c, OAI_ID, step="uninstall-oai")
    c.step("end-state")
    c.get(f"{W}/model-providers")
    c.get(f"{W}/default-model", params={"model_type": "llm"})
    c.post("/console/api/workspaces/current/plugin/tasks/delete_all")
