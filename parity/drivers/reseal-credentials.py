"""Re-enter the model-proxy credentials of workspace A on the target (HCC-BE after `import-state`).

Credentials copied from Dify stay in Dify's encryption, which HCC-BE does not read (credentials
are entered again after a migration, not decrypted), so HCC-BE would hand the plugin the
sealed text. Replays served from the model-proxy cache never notice; a replay that reaches
OpenRouter (flow w, model-proxy in record mode) needs the real key. This keeps each credential's
other fields as stored and puts the OpenRouter key from .secrets.yaml back, through the target's own
credentials API. Run: bin/parity reseal-credentials --target http://localhost:8000
"""

import runpy
from pathlib import Path

setup = runpy.run_path(str(Path(__file__).with_name("setup-proxy-clones.py")))


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    c.step("credentials")
    base = f"/console/api/workspaces/current/model-providers/{setup['PROVIDER']}/models/credentials"
    for model, model_type, extra in setup["MODELS"]:
        current = c.get(base, params={"model": model, "model_type": model_type}).json()
        for item in current.get("available_credentials") or []:
            credentials = {"endpoint_url": setup["PROXY_URL"], "api_key": ctx.secret("openrouter_api_key"), **extra}
            c.put(base, json={"model": model, "model_type": model_type, "credential_id": item["credential_id"],
                              "name": item.get("credential_name") or "model-proxy", "credentials": credentials})
            ctx.log(f"re-entered {model} ({model_type})")
