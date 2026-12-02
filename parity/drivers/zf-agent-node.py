"""Flow (zf): the `agent_v2` node of a workflow in workspace B. A workflow app gets a start node, an agent node
and an end node; the agent node is configured through its composer (job, declared outputs, soul), validated,
checked for impact, copied from a roster agent and saved back to the roster. This edition (Dify 1.20.0
Community) has no runner for `agent_v2`: every run of a graph holding one fails before the first node ("No class
mapping found for node type: agent_v2"), so the run, single-node run, Service API runs and the run's agent-node
sandbox routes record those failures. The node's configuration files and skills are edited through the app's
agent configuration routes (`node_id`), and the trial-app routes are read.
Everything is deleted at the end."""

import io
import time
import zipfile

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": "openai_api_compatible", "model": "google/gemma-4-31b-it"}
SYSTEM = "Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt."
JOB = ("Trả lời câu hỏi của người dân về thủ tục cấp giấy phép lái xe. Ghi câu trả lời vào tệp tra-loi.txt trong thư mục "
       "làm việc, rồi trả về câu trả lời và số bước của thủ tục.")


def settle(seconds: float = 4.0):
    """Quiet time for `collect_agent_resources` after a run (its agent backend calls are background traffic)."""
    time.sleep(seconds)


def register_model(c, ctx):
    c.step("register-models")
    from paritylib.flowsteps import PROXY_URL

    base = f"/console/api/workspaces/current/model-providers/{OAI_PROVIDER}/models/credentials"
    llm = {"mode": "chat", "context_size": "131072", "max_tokens_to_sample": "8192", "function_calling_type": "tool_call",
           "stream_function_calling": "supported"}
    c.post(base, json={"model": MODEL["model"], "model_type": "llm", "name": "model-proxy",
                       "credentials": {"endpoint_url": PROXY_URL, "api_key": ctx.secret("openrouter_api_key"), **llm}})


def graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[wf.var("cau_hoi", "paragraph")])
    g.node("agent1", "agent_v2", "Trợ lý GPLX")
    g.node("end", "end", "Kết thúc", outputs=wf.end_outputs(("tra_loi", "agent1", "tra_loi"), ("so_buoc", "agent1", "so_buoc")))
    g.chain("start", "agent1", "end")
    return g.build()


def declared_outputs() -> list[dict]:
    return [{"name": "tra_loi", "type": "string", "description": "Câu trả lời cho người dân", "required": True},
            {"name": "so_buoc", "type": "number", "description": "Số bước của thủ tục", "required": True}]


def skill_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("le-phi-gplx/SKILL.md",
                   "---\nname: le-phi-gplx\ndescription: Lệ phí giấy phép lái xe.\n---\n\nLệ phí cấp mới 135.000 đồng.\n")
    return buf.getvalue()


def collect_agents(c, agents: list):
    """Roster agents the node's composer created (save to roster, save as new agent), for deletion."""
    listed = c.get(AG, params={"page": 1, "limit": 30}, **E)
    for item in (listed.json() if listed.status_code == 200 else {}).get("data") or []:
        if item.get("id") not in agents and str(item.get("name", "")).startswith("parity zf"):
            agents.append(item["id"])


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents, apps = [], []
    try:
        c.step("roster-agent")
        roster = c.post(AG, json={"name": f"parity zf {ctx.nonce}", "description": "Agent mẫu cho node"}).json()
        agents.append(roster["id"])
        soul = c.get(f"{AG}/{roster['id']}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = SYSTEM
        soul["model"] = MODEL
        c.put(f"{AG}/{roster['id']}/composer",
              json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul})
        published = c.post(f"{AG}/{roster['id']}/publish", json={}).json()

        c.step("create")
        app = wf.create_app(c, f"parity zf {ctx.nonce}", "workflow")
        apps.append(app)
        draft = wf.Draft(c, app)
        draft.sync(graph())
        node = f"{draft.base}/nodes/agent1/agent-composer"
        c.get(f"{draft.base}/nodes/khong-co/agent-composer", **E)
        composer = c.get(node).json()
        candidates = c.get(f"{node}/candidates").json()
        refs = (candidates.get("allowed_node_job_candidates") or {}).get("previous_node_outputs") or []

        c.step("composer")
        job = {**composer["node_job"], "workflow_prompt": JOB, "previous_node_output_refs": refs, "declared_outputs": declared_outputs()}
        soul = {**composer["agent_soul"], "prompt": {"system_prompt": SYSTEM}}
        c.post(f"{node}/validate", json={"variant": "workflow", "save_strategy": "node_job_only", "agent_soul": soul, "node_job": job},
               **E)
        soul["model"] = MODEL
        payload = {"variant": "workflow", "save_strategy": "node_job_only", "soul_lock": {"locked": False}, "agent_soul": soul,
                   "node_job": job}
        c.post(f"{node}/validate", json=payload, **E)
        c.post(f"{node}/impact", json=payload, **E)
        bad_job = {**job, "declared_outputs": [{"name": "1sai", "type": "string"}]}
        c.put(node, json={**payload, "node_job": bad_job}, **E)
        c.put(node, json=payload, **E)
        c.get(node, **E)
        c.get(draft.base)

        c.step("run")
        resp = draft.run({"cau_hoi": "Thủ tục cấp giấy phép lái xe gồm những bước nào?"}, expect=None)
        run_id = wf.run_id(resp) if resp.status_code == 200 else None
        settle()
        if run_id:
            base = f"/console/api/apps/{app}/workflow-runs/{run_id}"
            c.get(base, **E)
            listed = c.get(f"{base}/node-executions", **E)
            executions = (listed.json() if listed.status_code == 200 else {}).get("data") or []
            execution = next((e["id"] for e in executions if e.get("node_id") == "agent1"), "11111111-1111-1111-1111-111111111111")
            files = f"{base}/agent-nodes/agent1/sandbox/files"
            c.get(files, params={"node_execution_id": execution, "path": "."}, **E)
            c.get(f"{files}/read", params={"node_execution_id": execution, "path": "tra-loi.txt"}, **E)
            c.post(f"{files}/download", json={"node_execution_id": execution, "path": "tra-loi.txt"}, **E)
            c.get(f"{files}/read", params={"node_execution_id": execution, "path": "khong-co.txt"}, **E)
            c.get(files, params={"node_execution_id": "00000000-0000-0000-0000-000000000000", "path": "."}, **E)
            c.get(f"/console/api/apps/{app}/workflow-runs/{run_id}/agent-nodes/start/sandbox/files",
                  params={"node_execution_id": execution, "path": "."}, **E)

        c.step("node-run")
        draft.node_run("agent1", {"agent1.#start.cau_hoi#": "Giấy phép lái xe hạng B có thời hạn bao lâu?"}, expect=None)
        settle()
        c.get(f"{draft.base}/nodes/agent1/last-run", **E)

        c.step("config")
        cfg = f"/console/api/apps/{app}/agent/config"
        q = {"node_id": "agent1"}
        c.get(f"{cfg}/manifest", **E)
        c.get(f"{cfg}/manifest", params=q, **E)
        c.get(f"{cfg}/files", params=q, **E)
        up = c.post("/console/api/files/upload", files={"file": ("mau-don.txt", "Mẫu đơn đề nghị cấp giấy phép lái xe.\n".encode(),
                                                                 "text/plain")}, **E)
        upload = (up.json() if up.status_code < 300 else {}).get("id")
        c.post(f"{cfg}/files", params=q, json={"upload_file_id": upload}, **E)
        c.post(f"{cfg}/files", params=q, json={"upload_file_id": "00000000-0000-0000-0000-000000000000"}, **E)
        c.get(f"{cfg}/files", params=q, **E)
        c.get(f"{cfg}/files/mau-don.txt/preview", params=q, **E)
        c.get(f"{cfg}/files/mau-don.txt/download", params=q, **E)
        c.get(f"{cfg}/files/khong-co.txt/preview", params=q, **E)
        c.post(f"{cfg}/skills/upload", params=q, files={"file": ("le-phi-gplx.zip", skill_zip(), "application/zip")}, **E)
        c.get(f"{cfg}/skills", params=q, **E)
        c.get(f"{cfg}/skills/le-phi-gplx/inspect", params=q, **E)
        c.get(f"{cfg}/skills/le-phi-gplx/files/preview", params={**q, "path": "SKILL.md"}, **E)
        c.get(f"{cfg}/skills/le-phi-gplx/files/download", params={**q, "path": "SKILL.md"}, **E)
        c.get(f"{cfg}/skills/le-phi-gplx/download", params=q, **E)
        c.get(f"{cfg}/manifest", params=q, **E)
        c.get(node, **E)
        c.delete(f"{cfg}/skills/le-phi-gplx", params=q, **E)
        c.delete(f"{cfg}/files/mau-don.txt", params=q, **E)
        c.get(f"{cfg}/files", params=q, **E)

        c.step("roster")
        c.post(f"{node}/copy-from-roster", json={"source_agent_id": roster["id"]}, **E)
        # a binding sent with node_job_only is not applied: the node stays on its workflow-only agent
        binding = {"binding_type": "roster_agent", "agent_id": roster["id"],
                   "current_snapshot_id": published.get("active_config_snapshot_id")}
        c.put(node, json={"variant": "workflow", "save_strategy": "node_job_only", "binding": binding, "soul_lock": {"locked": True},
                          "node_job": job}, **E)
        current = c.get(node).json()
        c.post(f"{node}/save-to-roster", json={
            "variant": "workflow", "save_strategy": "save_to_roster", "soul_lock": {"locked": False}, "agent_soul": current["agent_soul"],
            "node_job": current["node_job"], "new_agent_name": f"parity zf luu {ctx.nonce}"}, **E)
        collect_agents(c, agents)
        current = c.get(node).json()
        c.post(f"{node}/copy-from-roster", json={"source_agent_id": "00000000-0000-0000-0000-000000000000"}, **E)
        c.post(f"{node}/copy-from-roster", json={"source_agent_id": roster["id"]}, **E)  # not the agent the node is bound to
        current = c.get(node).json()
        locked = {"variant": "workflow", "binding": current.get("binding"), "agent_soul": current["agent_soul"],
                  "node_job": current["node_job"]}
        c.post(f"{node}/impact", json={**locked, "save_strategy": "save_to_current_version", "soul_lock": {"locked": True}}, **E)
        c.put(node, json={**locked, "save_strategy": "save_to_current_version", "soul_lock": {"locked": True}}, **E)
        soul2 = {**current["agent_soul"], "prompt": {"system_prompt": SYSTEM + " Luôn nêu căn cứ pháp lý."}}
        c.put(node, json={**locked, "agent_soul": soul2, "save_strategy": "save_as_new_version", "soul_lock": {"locked": False},
                          "version_note": "Thêm căn cứ"}, **E)
        current = c.get(node).json()
        snapshot = (current.get("binding") or {}).get("current_snapshot_id")
        c.get(node, params={"snapshot_id": snapshot}, **E)
        c.get(node, params={"snapshot_id": "khong-co"}, **E)
        c.put(node, json={**locked, "binding": current.get("binding"), "agent_soul": soul2, "save_strategy": "save_as_new_agent",
                          "soul_lock": {"locked": False}, "new_agent_name": f"parity zf moi {ctx.nonce}",
                          "description": "Tách từ node"}, **E)
        collect_agents(c, agents)
        bound = (c.get(node).json().get("binding") or {}).get("agent_id")
        c.post(f"{node}/copy-from-roster", json={"source_agent_id": bound, "idempotency_key": f"zf-{ctx.nonce}"}, **E)
        c.post(f"{node}/copy-from-roster", json={"source_agent_id": bound, "idempotency_key": f"zf-{ctx.nonce}"}, **E)
        c.get(node, **E)
        collect_agents(c, agents)

        c.step("publish")
        c.post(f"/console/api/apps/{app}/workflows/publish", json={"marked_name": "", "marked_comment": ""}, **E)
        c.post(f"/console/api/apps/{app}/api-enable", json={"enable_api": True}, **E)
        key = c.post(f"/console/api/apps/{app}/api-keys", json={}).json()
        auth = {"Authorization": f"Bearer {key['token']}"}
        time.sleep(1.1)
        c.post("/v1/workflows/run", json={"inputs": {"cau_hoi": "Lệ phí cấp mới giấy phép lái xe là bao nhiêu?"},
                                          "user": f"parity-{ctx.nonce}", "response_mode": "blocking"}, headers=auth, csrf=False, **E)
        settle()
        time.sleep(1.1)
        c.post("/v1/workflows/run", json={"inputs": {"cau_hoi": "Cần những giấy tờ gì để thi giấy phép lái xe?"},
                                          "user": f"parity-{ctx.nonce}", "response_mode": "streaming"}, headers=auth, csrf=False, **E)
        settle()
        c.get(f"/console/api/apps/{app}/workflow-app-logs", params={"page": 1, "limit": 20}, **E)

        c.step("trial")
        c.get(f"/console/api/trial-apps/{app}", **E)
        c.get(f"/console/api/trial-apps/{app}/agent-composer", **E)
        c.get(f"/console/api/trial-apps/{app}/agent/config/files", **E)
        c.get("/console/api/trial-models", **E)
    finally:
        c.step("delete")
        for a in apps:
            c.delete(f"/console/api/apps/{a}", **E)
            settle()
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
            settle()
        toolsteps.cleanup_b(c)
