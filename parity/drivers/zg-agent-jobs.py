"""Flow (zg): background jobs of agent apps checked through their effect on the data, in workspace B. A published
`agent` app answers one Service API chat (its conversation gets a workspace and an execution binding on the agent
backend), then the build chat of the agent is finalized and applied (a home snapshot of the build workspace); a state
snapshot after each shows the rows. Then:
  collect_agent_sandbox_usage          the sandbox metering job (beat), run by name
  collect_agent_resources              enqueued when the agent is deleted: its bindings and workspaces are retired, its
                                       home snapshots deleted on the agent backend
The agent backend calls of the deletion job are background traffic; the state snapshot after it compares the rows."""

from paritylib import jobs, toolsteps
from paritylib.agentsteps import MODEL, chat, register_model, settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
SANDBOX_TABLES = ("agent_sandbox_executions", "agent_sandbox_usage_events")


def agent_rows(agent: str, tenant: str) -> list:
    """The agent's rows, and every workspace and binding of the workspace (a build chat's binding belongs to the
    account's build draft, not to an app's conversation)."""
    return [
        {"table": "agent_workspaces", "column": "tenant_id", "ids": [tenant],
         "columns": ["id", "app_id", "owner_type", "owner_id", "status", "active_guard", "retired_at"]},
        {"table": "agent_workspace_bindings", "column": "tenant_id", "ids": [tenant],
         "columns": ["id", "agent_id", "workspace_id", "agent_config_version_kind", "agent_config_version_id", "base_home_snapshot_id",
                     "status", "retired_at"]},
        {"table": "agent_home_snapshots", "column": "agent_id", "ids": [agent], "columns": ["id", "status", "retired_at"]},
        {"table": "agent_config_drafts", "column": "agent_id", "ids": [agent],
         "columns": ["id", "draft_type", "account_id", "base_snapshot_id", "agent_workspace_binding_id", "home_snapshot_id"]},
        {"table": "agent_config_snapshots", "column": "agent_id", "ids": [agent], "columns": ["id", "version", "home_snapshot_id"]},
        *({"table": t, "column": "agent_id", "ids": [agent], "count": True} for t in SANDBOX_TABLES),
    ]


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents = []
    try:
        c.step("create")
        agent = c.post(AG, json={"name": f"parity zg {ctx.nonce}", "description": "Trợ lý kiểm tra job"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        tenant = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w.get("current"))
        soul = c.get(f"{base}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = "Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt, không dùng công cụ."
        soul["model"] = MODEL
        c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}, **E)
        c.post(f"{base}/publish", json={})
        c.post(f"{base}/api-enable", json={"enable_api": True})
        key = c.post(f"{base}/api-keys", json={}).json()
        auth = {"Authorization": f"Bearer {key['token']}"}

        c.step("run")
        chat(c, auth, f"parity-{ctx.nonce}", "Xin chào, bạn giúp được gì?")
        settle()
        c.state("agent:chat", rows=agent_rows(agent["id"], tenant))

        c.step("build")
        c.post(f"{base}/build-draft/checkout", json={}, **E)
        c.post(f"{base}/build-chat/finalize", json={}, **E)
        settle()
        c.state("agent:build-finalized", rows=agent_rows(agent["id"], tenant))
        c.post(f"{base}/build-draft/apply", json={}, **E)
        settle()
        c.state("agent:build-applied", rows=agent_rows(agent["id"], tenant))

        c.step("job:sandbox-usage")
        jobs.job(c, "schedule.collect_agent_sandbox_usage.collect_agent_sandbox_usage")
        c.state("job:sandbox-usage", rows=agent_rows(agent["id"], tenant))

        c.step("delete")
        c.delete(base, json={}, **E)
        agents.remove(agent["id"])
        settle(8.0)
        c.state("job:agent-resources", rows=agent_rows(agent["id"], tenant))
    finally:
        c.step("cleanup")
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
