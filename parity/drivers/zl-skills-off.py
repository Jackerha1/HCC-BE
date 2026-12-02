"""Flow (zl): workspace skills with ENABLE_SKILL=false (recorded with `PARITY_ENABLE_SKILL=false parity sides up`, replayed
into HCC-BE started with ENABLE_SKILL=false), in workspace B: the skill routes, an agent's skill bindings and its
configuration skills when skills are switched off."""

import io
import zipfile

from paritylib import jobs, toolsteps
from paritylib.agentsteps import settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
SK = "/console/api/workspaces/current/skills"


def skill_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("tra-cuu/SKILL.md", "---\nname: tra-cuu\ndescription: Tra cứu thủ tục.\n---\n\nTra cứu lệ phí.\n")
    return buf.getvalue()


def run(c, ctx):
    from paritylib.flowsteps import login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    agents = []
    try:
        c.step("skills")
        c.get(SK, params={"page": 1, "limit": 20}, **E)
        c.get(f"{SK}/tags", **E)
        c.post(SK, json={"name": f"tat-{ctx.nonce}", "display_name": "Tắt", "icon": "📄", "tags": []}, **E)
        c.post(f"{SK}/import", files={"file": ("tra-cuu.zip", skill_zip(), "application/zip")}, **E)
        c.step("agent")
        agent = c.post("/console/api/agent", json={"name": f"parity zl {ctx.nonce}", "description": "Trợ lý"}).json()
        agents.append(agent["id"])
        base = f"/console/api/agent/{agent['id']}"
        c.get(f"/console/api/workspaces/current/agents/{agent['id']}/skills", **E)
        c.put(f"/console/api/workspaces/current/agents/{agent['id']}/skills", json={"skill_ids": []}, **E)
        c.get(f"{base}/composer/candidates", **E)
        c.post(f"{base}/config/skills/upload", files={"file": ("tra-cuu.zip", skill_zip(), "application/zip")}, **E)
        c.get(f"{base}/config/skills", **E)
        c.get(f"{base}/config/manifest", **E)
    finally:
        c.step("delete")
        listed = c.get(SK, params={"page": 1, "limit": 50}, **E)
        for s in (listed.json() if listed.status_code == 200 else {}).get("data") or []:
            c.delete(f"{SK}/{s['id']}", json={"confirmation_name": s["name"]}, **E)
        for a in agents:
            c.delete(f"/console/api/agent/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
