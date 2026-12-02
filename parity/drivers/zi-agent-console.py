"""Flow (zi): console routes of agent apps the other agent flows do not reach, in workspace B.
  configuration through the backing app (`apps/<id>/agent/config/*`): files in a batch, a skill file's content
  a configuration skill deleted through the agent
  trial apps (`trial-apps/<id>/agent/config/*`): files, skills, their previews and downloads
  trace runs of an app's message (`apps/<id>/trace-runs/message/<id>`, retry)
  a workspace skill's whole draft tree replaced (`PUT skills/<id>/files`)
  the sandbox of a build chat (`agent/<id>/sandbox*` with caller build_draft): after the build chat is finalized the
  console reads its workspace through the agent backend (`execution-bindings/files/list|read|download`)."""

import io
import zipfile

from paritylib import jobs, toolsteps
from paritylib.agentsteps import MODEL, chat, register_model, settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
SK = "/console/api/workspaces/current/skills"


def skill_zip(name: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{name}/SKILL.md", f"---\nname: {name}\ndescription: Hướng dẫn thủ tục.\n---\n\nBước 1. Nộp hồ sơ.\n")
        z.writestr(f"{name}/references/le-phi.md", "Lệ phí 135.000 đồng.\n")
    return buf.getvalue()


def upload(c, name: str, text: str) -> str:
    return c.post("/console/api/files/upload", files={"file": (name, text.encode(), "text/plain")}).json()["id"]


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents, skills = [], []
    try:
        c.step("create")
        agent = c.post(AG, json={"name": f"parity zi {ctx.nonce}", "description": "Trợ lý kiểm tra console"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        app = c.get(base).json()["app_id"]
        soul = c.get(f"{base}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = "Bạn là trợ lý hành chính công. Trả lời ngắn gọn bằng tiếng Việt."
        soul["model"] = MODEL
        c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}, **E)

        c.step("app-config")
        cfg = f"/console/api/apps/{app}/agent/config"
        ids = [upload(c, "mau-don.txt", "Mẫu đơn đề nghị."), upload(c, "giay-to.txt", "Giấy khám sức khỏe, ảnh 3x4.")]
        c.post(f"{cfg}/files/batch", json={"upload_file_ids": ids}, **E)
        c.post(f"{base}/config/skills/upload", files={"file": ("thu-tuc.zip", skill_zip("thu-tuc"), "application/zip")}, **E)
        c.post(f"{base}/config/skills/upload", files={"file": ("tam-thoi.zip", skill_zip("tam-thoi"), "application/zip")}, **E)
        c.get(f"{cfg}/skills/thu-tuc/files/content", params={"path": "references/le-phi.md"}, **E)
        c.get(f"{cfg}/skills/thu-tuc/files/content", params={"path": "khong-co.md"}, **E)
        c.delete(f"{base}/config/skills/tam-thoi", **E)
        c.delete(f"{base}/config/skills/khong-co", **E)
        c.get(f"{base}/config/manifest", **E)
        c.post(f"{base}/publish", json={})

        c.step("trial-apps")
        trial = f"/console/api/trial-apps/{app}/agent/config"
        for path in ("/skills", "/files/mau-don.txt/preview", "/files/mau-don.txt/download", "/skills/thu-tuc/inspect",
                     "/skills/thu-tuc/download", "/skills/thu-tuc/files/preview?path=SKILL.md",
                     "/skills/thu-tuc/files/download?path=SKILL.md", "/skills/thu-tuc/files/content?path=SKILL.md"):
            c.get(trial + path, **E)

        c.step("trace-runs")
        c.post(f"{base}/api-enable", json={"enable_api": True})
        key = c.post(f"{base}/api-keys", json={}).json()
        message, _conversation = chat(c, {"Authorization": f"Bearer {key['token']}"}, f"parity-{ctx.nonce}", "Xin chào")
        settle()
        if message:
            c.get(f"/console/api/apps/{app}/trace-runs/message/{message}", **E)
            c.post(f"/console/api/apps/{app}/trace-runs/message/{message}/retry", json={"acknowledge_possible_duplicates": True}, **E)
        c.get(f"/console/api/apps/{app}/trace-runs/message/00000000-0000-0000-0000-000000000000", **E)

        c.step("build-sandbox")
        draft = (c.post(f"{base}/build-draft/checkout", json={}).json().get("draft") or {}).get("id")
        c.post(f"{base}/build-chat/finalize", json={}, **E)
        settle()
        c.get(f"{base}/sandbox", params={"caller_type": "build_draft", "caller_id": agent["id"]}, **E)
        caller = {"caller_type": "build_draft", "caller_id": draft}
        c.get(f"{base}/sandbox", params=caller, **E)
        c.get(f"{base}/sandbox/files", params={**caller, "path": "."}, **E)
        c.get(f"{base}/sandbox/files", params={**caller, "path": "khong-co"}, **E)
        c.get(f"{base}/sandbox/files/read", params={**caller, "path": ".dify_conf/files/mau-don.txt"}, **E)
        c.get(f"{base}/sandbox/files/read", params={**caller, "path": "khong-co.txt"}, **E)
        c.post(f"{base}/sandbox/files/download", json={**caller, "path": ".dify_conf/files/mau-don.txt"}, **E)
        c.delete(f"{base}/build-draft", **E)
        settle()

        c.step("skill-tree")
        skill = c.post(SK, json={"name": f"cay-{ctx.nonce}", "display_name": "Cây tệp", "icon": "📄", "tags": []}).json()
        skills.append(skill["id"])
        tree = {"files": [
            {"path": "SKILL.md", "kind": "file", "content": f"---\nname: cay-{ctx.nonce}\ndescription: Cây tệp.\n---\n\nNội dung.\n"},
            {"path": "references", "kind": "directory"},
            {"path": "references/buoc.md", "kind": "file", "content": "1. Nộp hồ sơ\n"},
        ]}
        c.put(f"{SK}/{skill['id']}/files", json=tree, **E)
        c.get(f"{SK}/{skill['id']}", **E)
        c.put(f"{SK}/{skill['id']}/files", json={"files": [{"path": "../ngoai.md", "kind": "file", "content": "x"}]}, **E)
        c.put(f"{SK}/{skill['id']}/files", json={**tree, "expected_updated_at": 1}, **E)
    finally:
        c.step("delete")
        for s in skills:
            c.delete(f"{SK}/{s}", json={"confirmation_name": f"cay-{ctx.nonce}"}, **E)
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
