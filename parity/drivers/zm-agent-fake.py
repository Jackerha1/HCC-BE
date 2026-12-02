"""Flow (zm): an agent app with AGENT_BACKEND_USE_FAKE=true (recorded with `PARITY_AGENT_BACKEND_USE_FAKE=true parity sides up`,
replayed into HCC-BE started with AGENT_BACKEND_USE_FAKE=true), in workspace B: runs answered by the API's own fake
agent backend (scenario AGENT_BACKEND_FAKE_SCENARIO, `success` by default) instead of the agent backend."""

from paritylib import jobs, toolsteps
from paritylib.agentsteps import chat, published_agent, register_model, settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents: list = []
    try:
        c.step("create")
        base, auth = published_agent(c, ctx, f"parity zm {ctx.nonce}", "Bạn là trợ lý hành chính công.", agents)
        c.step("run")
        user = f"parity-{ctx.nonce}"
        _message, conversation = chat(c, auth, user, "Xin chào")
        settle()
        chat(c, auth, user, "Lệ phí cấp giấy phép lái xe là bao nhiêu?", conversation)
        settle()
        chat(c, auth, user, "Cảm ơn", None, mode="blocking")
        settle()
        c.step("after")
        if conversation:
            c.get(f"{base}/logs/{conversation}/messages", params={"page": 1, "limit": 20}, **E)
        c.get(f"{base}/logs", params={"page": 1, "limit": 20}, **E)
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"/console/api/agent/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
