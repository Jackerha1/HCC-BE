"""Flow (ze): workspace skills in workspace B. A skill is created, its draft file tree edited (text files,
folders, an uploaded file), published as versions, restored, exported, imported back, duplicated and discussed
with the skill assistant (which needs the workspace's default chat model); it is then bound to a published
agent, whose run downloads its configuration package through the inner API (recorder side ports 5020-5024).
Everything is deleted at the end."""

import io
import time
import zipfile

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
SK = "/console/api/workspaces/current/skills"
AG = "/console/api/agent"
MODEL = {"plugin_id": "langgenius/openai_api_compatible", "model_provider": "openai_api_compatible", "model": "google/gemma-4-31b-it"}
SKILL_MD = ("---\nname: thu-tuc-gplx\ndescription: Hướng dẫn thủ tục cấp giấy phép lái xe.\n---\n\n"
            "# Thủ tục GPLX\n\nKhi được hỏi về giấy phép lái xe, đọc references/buoc.md rồi trả lời theo các bước trong đó.\n")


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


W = "/console/api/workspaces/current"


def default_models(c) -> list[dict]:
    """The workspace's default models other than the chat model (saving the defaults replaces the whole list)."""
    keep = []
    for model_type in ("text-embedding", "rerank", "speech2text", "tts"):
        data = (c.get(f"{W}/default-model", params={"model_type": model_type}, **E).json() or {}).get("data") or {}
        provider = data.get("provider")
        if data.get("model") and provider:
            keep.append({"model_type": model_type, "provider": provider.get("provider") if isinstance(provider, dict) else provider,
                         "model": data["model"]})
    return keep


def import_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("le-phi-gplx/SKILL.md",
                   "---\nname: le-phi-gplx\ndescription: Lệ phí giấy phép lái xe.\n---\n\nLệ phí cấp mới 135.000 đồng.\n")
    return buf.getvalue()


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    skills, agents = [], []
    try:
        c.step("create")
        c.get(f"{SK}/tags")
        c.get(SK, params={"page": 1, "limit": 20})
        c.post(SK, json={"name": "Tên Không Hợp Lệ!"}, **E)
        skill = c.post(SK, json={"name": "thu-tuc-gplx", "display_name": "Thủ tục GPLX", "icon": "🚗", "tags": ["gplx", "thu-tuc"]}).json()
        sid = skill.get("id")
        skills.append(sid)
        base = f"{SK}/{sid}"
        c.post(SK, json={"name": "thu-tuc-gplx"}, **E)
        c.get(base)
        c.patch(base, json={"display_name": "Thủ tục giấy phép lái xe", "tags": ["gplx"]}, **E)
        c.patch(base, json={"display_name": "Cũ", "expected_updated_at": 1}, **E)
        c.get(f"{SK}/tags")
        c.get(SK, params={"page": 1, "limit": 20, "tag": "gplx"})
        c.get(SK, params={"page": 1, "limit": 20, "keyword": "khong-co"})

        c.step("files")
        c.patch(f"{base}/files", json={"operation": "upsert_text", "path": "SKILL.md", "content": SKILL_MD}, **E)
        c.patch(f"{base}/files", json={"operation": "mkdir", "path": "references"}, **E)
        c.patch(f"{base}/files", json={"operation": "upsert_text", "path": "references/buoc-tam.md",
                                       "content": "1. Nộp hồ sơ\n2. Sát hạch\n3. Nhận giấy phép\n"}, **E)
        c.patch(f"{base}/files", json={"operation": "rename", "path": "references/buoc-tam.md", "target_path": "references/buoc.md"}, **E)
        c.patch(f"{base}/files", json={"operation": "upsert_text", "path": "nhap.md", "content": "Bản nháp\n"}, **E)
        c.patch(f"{base}/files", json={"operation": "delete", "path": "nhap.md"}, **E)
        c.patch(f"{base}/files", json={"operation": "delete", "path": "khong-co.md"}, **E)
        c.post(f"{base}/files/check",
               json={"files": [{"filename": "mau-don.txt", "path": "assets", "size": 20, "mime_type": "text/plain"}]},
               **E)
        up = c.post(f"{SK}/files/upload", files={"file": ("mau-don.txt", "Mẫu đơn đề nghị.\n".encode(), "text/plain")}, **E)
        tool_file = (up.json() if up.status_code < 300 else {}).get("id") or (up.json() if up.status_code < 300 else {}).get("tool_file_id")
        if tool_file:
            c.patch(f"{base}/files", json={"operation": "upsert_tool_file", "path": "assets/mau-don.txt", "tool_file_id": tool_file}, **E)
        c.get(base)
        c.get(f"{base}/files/preview", params={"path": "SKILL.md"}, **E)
        c.get(f"{base}/files/preview", params={"path": "references/buoc.md"}, **E)
        c.get(f"{base}/files/content", params={"path": "references/buoc.md"}, **E)
        c.get(f"{base}/files/content", params={"path": "references/buoc.md", "download": "true"}, **E)
        c.get(f"{base}/files/preview", params={"path": "khong-co.md"}, **E)

        c.step("versions")
        c.get(f"{base}/versions")
        c.post(f"{base}/publish", json={"publish_note": "Bản đầu", "version_name": "v1"}, **E)
        c.patch(f"{base}/files", json={"operation": "upsert_text", "path": "references/le-phi.md", "content": "Lệ phí 135.000 đồng.\n"},
                **E)
        c.post(f"{base}/publish", json={"publish_note": "Thêm lệ phí", "version_name": "v2"}, **E)
        versions = c.get(f"{base}/versions").json()
        items = versions.get("data") if isinstance(versions, dict) else versions
        if items:
            first, last = items[-1].get("id"), items[0].get("id")
            c.get(f"{base}/versions/{first}", **E)
            c.patch(f"{base}/versions/{first}", json={"publish_note": "Bản đầu (sửa ghi chú)", "version_name": "v1"}, **E)
            c.get(f"{base}/files/preview", params={"path": "SKILL.md", "version_id": first}, **E)
            c.post(f"{base}/restore", json={"version_id": first, "publish_note": "Khôi phục v1", "version_name": "v1-khoi-phuc"}, **E)
            c.get(f"{base}/versions")
            c.delete(f"{base}/versions/{last}", **E)
        c.get(f"{base}/versions/00000000-0000-0000-0000-000000000000", **E)
        c.get(f"{base}/versions")

        c.step("export-import")
        c.get(f"{base}/export", **E)
        imported = c.post(f"{SK}/import", files={"file": ("le-phi-gplx.zip", import_zip(), "application/zip")}, **E)
        if imported.status_code < 300:
            skills.append((imported.json() or {}).get("id"))
        c.post(f"{SK}/import", files={"file": ("hong.zip", b"not a zip", "application/zip")}, **E)
        copy = c.post(f"{base}/duplicate", json={}, **E)
        if copy.status_code < 300:
            skills.append((copy.json() or {}).get("id"))
        c.get(SK, params={"page": 1, "limit": 20})

        c.step("assist")
        c.post(f"{base}/assist/messages", json={"message": "Viết thêm một bước kiểm tra giấy tờ vào SKILL.md."}, **E)
        keep = default_models(c)  # the assistant needs the workspace's default reasoning model
        c.post(f"{W}/default-model", json={"model_settings": [{"model_type": "llm", "provider": OAI_PROVIDER, "model": MODEL["model"]},
                                                              *keep]})
        c.post(f"{base}/assist/messages", json={"message": "Viết thêm một bước kiểm tra giấy tờ vào SKILL.md."}, **E)
        c.get(base)
        c.post(f"{W}/default-model", json={"model_settings": keep}, **E)

        c.step("agent")
        agent = c.post(AG, json={"name": f"parity ze {ctx.nonce}"}).json()
        agents.append(agent["id"])
        abase = f"{AG}/{agent['id']}"
        soul = c.get(f"{abase}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = ("Bạn là trợ lý hành chính công. Dùng các skill có sẵn khi phù hợp. "
                                          "Trả lời ngắn gọn bằng tiếng Việt.")
        soul["model"] = MODEL
        c.put(f"{abase}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul})
        c.get(f"/console/api/workspaces/current/agents/{agent['id']}/skills", **E)
        c.put(f"/console/api/workspaces/current/agents/{agent['id']}/skills", json={"skill_ids": [sid]}, **E)
        c.get(f"/console/api/workspaces/current/agents/{agent['id']}/skills", **E)
        c.get(f"{base}/references", **E)
        c.get(f"{abase}/composer/candidates", **E)
        c.post(f"{abase}/publish", json={})
        c.post(f"{abase}/api-enable", json={"enable_api": True})
        key = c.post(f"{abase}/api-keys", json={}).json()
        time.sleep(1.1)
        resp = c.post("/v1/chat-messages", json={"inputs": {}, "query": "Thủ tục cấp giấy phép lái xe gồm những bước nào?",
                                                 "user": f"parity-{ctx.nonce}", "response_mode": "streaming"},
                      headers={"Authorization": f"Bearer {key['token']}"}, csrf=False, **E)
        _ = wf.sse_events(resp) if resp.status_code == 200 else []
        settle()
        c.put(f"/console/api/workspaces/current/agents/{agent['id']}/skills", json={"skill_ids": []}, **E)

        c.step("delete-skill")
        c.delete(base, json={"confirmation_name": "ten-sai"}, **E)
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
            settle()
        for s in skills:
            if s:
                detail = c.get(f"{SK}/{s}", **E)
                name = (detail.json() if detail.status_code < 300 else {}).get("name")
                c.delete(f"{SK}/{s}", json={"confirmation_name": name}, **E)
        c.get(SK, params={"page": 1, "limit": 20})
        toolsteps.cleanup_b(c)
