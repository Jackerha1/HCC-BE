"""Give a fresh plugin daemon the plugins Dify's daemon runs (not recorded).

Dify's daemon has the OpenAI-API-compatible and OpenRouter plugins installed for workspace A (the
live chatbot). The flows of workspace B rely on that state: installing a package another workspace
already runs reuses its runtime, and install/github needs the package's declaration the daemon keeps
from that install. This installs the same two packages for workspace A on the replay target.
"""

from paritylib.flowsteps import OAI_ID, OAI_UID, OPENROUTER_ID, OPENROUTER_UID, install, plugins


def run(c, ctx):
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    present = {p["plugin_id"] for p in plugins(c)}
    # in Dify's install order (OpenRouter on 2026-11-28, then OpenAI-API-compatible): the daemon lists a workspace's
    # providers in that order, and the console's model lists follow it
    for plugin_id, uid in ((OPENROUTER_ID, OPENROUTER_UID), (OAI_ID, OAI_UID)):
        if plugin_id in present:
            ctx.log(f"{plugin_id} already installed")
            continue
        install(c, uid)
        ctx.log(f"installed {uid}")
