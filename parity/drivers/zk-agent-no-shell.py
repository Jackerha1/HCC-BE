"""Flow (zk): an agent app with AGENT_SHELL_ENABLED=false (recorded with `PARITY_AGENT_SHELL_ENABLED=false parity sides up`,
replayed into HCC-BE started with AGENT_SHELL_ENABLED=false), in workspace B: what the console shows and what a run
sends to the agent backend when agents get no shell."""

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
        base, auth = published_agent(c, ctx, f"parity zk {ctx.nonce}", "Bạn là trợ lý hành chính công. Trả lời ngắn gọn.", agents)
        c.get(f"{base}/composer", **E)
        c.get(f"{base}/composer/candidates", **E)
        c.get(f"{base}/config/manifest", **E)
        c.step("run")
        chat(c, auth, f"parity-{ctx.nonce}", "Xin chào, bạn làm được gì?")
        settle()
        chat(c, auth, f"parity-{ctx.nonce}", "Chạy lệnh `ls` trong shell rồi cho tôi biết kết quả.")
        settle()
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"/console/api/agent/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
