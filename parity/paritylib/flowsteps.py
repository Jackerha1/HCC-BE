"""Steps shared by the plugin and model flow drivers (h-plugins, i-model-providers, j-plugin-invoke).

All three run in workspace B, which starts and ends without plugins, so the live chatbot in
workspace A is never touched. Packages come from the files Dify's daemon already stores
(dify/docker/volumes/plugin_daemon/plugin_packages): no marketplace. Installing a package that
workspace A already runs reuses its runtime, so no new Python environment is created.
"""


from .client import FlowError
from .config import ROOT

PACKAGES = ROOT.parents[1] / "dify" / "docker" / "volumes" / "plugin_daemon" / "plugin_packages"
P = "/console/api/workspaces/current/plugin"
W = "/console/api/workspaces/current"
OAI_ID = "langgenius/openai_api_compatible"
OAI_UID = "langgenius/openai_api_compatible:0.0.87@f91aff12eb99ddf7a35c82403f25f086fd65391914c3f5d48ce6f702bc7274ef"
OAI_PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
OPENROUTER_ID = "langgenius/openrouter"
OPENROUTER_UID = "langgenius/openrouter:0.4.0@6404d205167ead103a11fc6ee3ad01e522e34fc59127c534c3a43e5b0ee1c99b"
OPENROUTER_PROVIDER = "langgenius/openrouter/openrouter"
PROXY_URL = "http://host.docker.internal:8091/v1"  # model-proxy as Dify's containers (and the daemon) reach it
# The three models of the chatbot, served through model-proxy (same names as `parity setup`).
PROXY_MODELS = [
    ("google/gemma-4-31b-it", "llm", {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192"}),
    ("baai/bge-m3", "text-embedding", {"context_size": "8192", "max_chunks": "32"}),
    ("cohere/rerank-v3.5", "rerank", {"context_size": "4096"}),
]


def package_bytes(uid: str) -> bytes:
    author, rest = uid.split("/", 1)
    return (PACKAGES / author / rest).read_bytes()


def login_b(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("tenant_b_email"), ctx.secret("tenant_b_password"))


def plugins(c) -> list:
    return c.get(f"{P}/list", params={"page": 1, "page_size": 100}).json()["plugins"]


def require_clean(c):
    c.step("start-state")
    if plugins(c):
        raise FlowError("workspace B must start without plugins (run the flow's cleanup or uninstall them)")


def install(c, uid=OAI_UID, step="install"):
    """Upload the package, install it and wait for the task; returns the task id."""
    c.step(f"{step}-upload")
    name = uid.split("/", 1)[1].split("@")[0].replace(":", "-") + ".difypkg"
    up = c.post(f"{P}/upload/pkg", files={"pkg": (name, package_bytes(uid), "application/octet-stream")}).json()
    if up.get("unique_identifier") != uid:
        raise FlowError(f"upload returned {up.get('unique_identifier')}")
    c.step(step)
    task = c.post(f"{P}/install/pkg", json={"plugin_unique_identifiers": [uid]}).json()
    if not task.get("all_installed"):
        c.step(f"{step}-wait")
        done = c.poll(f"{P}/tasks/{task['task_id']}", lambda d: d.get("task", {}).get("status") in ("success", "failed"), interval=1)
        if done.json()["task"]["status"] != "success":
            raise FlowError(f"install failed: {done.text[:300]}")
    return task.get("task_id")


def uninstall(c, plugin_id=OAI_ID, step="uninstall"):
    c.step(step)
    installation = next(p["id"] for p in plugins(c) if p["plugin_id"] == plugin_id)
    c.post(f"{P}/uninstall", json={"plugin_installation_id": installation})


def register_proxy_models(c, ctx, step="register-models"):
    """Add the three model-proxy models to the OpenAI-API-compatible provider of workspace B."""
    c.step(step)
    base = f"{W}/model-providers/{OAI_PROVIDER}/models/credentials"
    for model, model_type, extra in PROXY_MODELS:
        credentials = {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **extra}
        c.post(base, json={"model": model, "model_type": model_type, "name": "model-proxy", "credentials": credentials})


def remove_models(c, provider=OAI_PROVIDER, step="remove-models"):
    """Delete every model credential and custom model of a provider (leaves no provider rows)."""
    c.step(step)
    base = f"{W}/model-providers/{provider}"
    for model in c.get(f"{base}/models").json()["data"]:
        name, model_type = model["model"], model["model_type"]
        creds = c.get(f"{base}/models/credentials", params={"model": name, "model_type": model_type}).json()
        for cred in creds.get("available_credentials") or []:
            c.delete(f"{base}/models/credentials", json={"model": name, "model_type": model_type, "credential_id": cred["credential_id"]})
        c.delete(f"{base}/models", json={"model": name, "model_type": model_type}, expect=None)


def provider_credentials(c, provider) -> dict:
    """Provider-level credentials of a provider: {name: credential_id} (from the provider list)."""
    for item in c.get(f"{W}/model-providers").json()["data"]:
        if item["provider"] == provider:
            creds = (item.get("custom_configuration") or {}).get("available_credentials") or []
            return {cred["credential_name"]: cred["credential_id"] for cred in creds}
    return {}
