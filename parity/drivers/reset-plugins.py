"""Put workspace B back to the start state of flows h, i and j (not recorded).

Removes what an interrupted recording may have left: default models, model credentials and
custom models, provider credentials, endpoints, installed plugins and their install tasks.
"""

from paritylib.flowsteps import OAI_PROVIDER, OPENROUTER_PROVIDER, P, W, login_b, plugins, provider_credentials, remove_models, uninstall


def run(c, ctx):
    login_b(c, ctx)
    c.post(f"{W}/default-model", json={"model_settings": []}, expect=None)
    names = {p["plugin_id"] for p in plugins(c)}
    for provider in (OAI_PROVIDER, OPENROUTER_PROVIDER):
        if provider.rsplit("/", 1)[0] not in names:
            continue
        remove_models(c, provider)
        base = f"{W}/model-providers/{provider}"
        for credential_id in provider_credentials(c, provider).values():
            c.delete(f"{base}/credentials", json={"credential_id": credential_id})
        c.post(f"{base}/preferred-provider-type", json={"preferred_provider_type": "system"}, expect=None)
    for endpoint in c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100}).json().get("endpoints") or []:
        c.post(f"{W}/endpoints/delete", json={"endpoint_id": endpoint["id"]})
    for name in names:
        uninstall(c, name)
    c.post(f"{P}/tasks/delete_all")
    ctx.log(f"workspace B reset; plugins left: {[p['plugin_id'] for p in plugins(c)]}")
