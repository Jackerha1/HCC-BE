"""Flow (zh): the `dify-agent` command of the agent sandbox, in workspace B. A published `agent` app (a configuration
file, a configuration skill, a note) is told to run one command per message, exactly as sent; each command goes from
the sandbox to the agent backend's stub and on to the API's inner routes:
  config manifest | prompt pull | note pull | files pull | skills pull     read the run's configuration version
  config note push | prompt push | env push | files push/delete | skills push/delete
                                                                           write it (a published version is read-only)
  file upload | file public-url                                            a file the agent made, a link for it
  connect --json                                                           one stub connection
  curl .../config/skills/<name>/inspect                                    a configuration skill, through the stub
  knowledge spaces | capabilities | ls | search                            the agent knowledge base commands
The stub and inner calls of each command are compared in full on replay (the model only picks the command it was
sent); the model calls themselves are not."""

import io
import zipfile

from paritylib import jobs, toolsteps
from paritylib.agentsteps import MODEL, chat, register_model, settle

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
AG = "/console/api/agent"
PROMPT = ("Bạn là công cụ chạy lệnh trong shell. Mỗi tin nhắn là đúng một lệnh shell: chạy nguyên văn lệnh đó đúng một lần "
          "bằng shell_run (không sửa, không thêm lệnh khác, không gọi công cụ khác), rồi trả lời bằng kết quả của lệnh.")
COMMANDS = [
    ("cli:manifest", "dify-agent config manifest"),
    ("cli:prompt-pull", "dify-agent config prompt pull && cat .dify_conf/prompt.md"),
    ("cli:note-pull", "dify-agent config note pull && cat .dify_conf/note.md"),
    ("cli:files-pull", "dify-agent config files pull && ls .dify_conf/files"),
    ("cli:skills-pull", "dify-agent config skills pull && ls -R .dify_conf/skills"),
    ("cli:note-push", "printf 'Ghi chú mới' | dify-agent config note push"),
    ("cli:prompt-push", "printf 'Lời nhắc mới' | dify-agent config prompt push"),
    ("cli:env-push", "printf 'MA_SO=123\\n' | dify-agent config env push -"),
    ("cli:files-push", "printf 'Nội dung' > them.txt && dify-agent config files push them.txt"),
    ("cli:files-delete", "dify-agent config files delete phi.txt"),
    ("cli:skills-push", "mkdir -p ky-nang && printf -- '---\\nname: ky-nang\\ndescription: Thử.\\n---\\nNội dung' > ky-nang/SKILL.md "
                        "&& dify-agent config skills push ky-nang"),
    ("cli:skills-delete", "dify-agent config skills delete tra-cuu"),
    ("cli:upload", "printf 'Kết quả' > ket-qua.txt && dify-agent file upload ket-qua.txt"),
    ("cli:public-url", "REF=$(dify-agent file upload ket-qua.txt | sed 's/.*\"reference\":\"\\([^\"]*\\)\".*/\\1/') "
                       "&& dify-agent file public-url \"$REF\""),
    ("cli:connect", "dify-agent connect --json"),
    ("cli:skill-inspect", 'curl -s -H "Authorization: Bearer $DIFY_AGENT_STUB_AUTH_JWE" '
                          '"$DIFY_AGENT_STUB_API_BASE_URL/config/skills/tra-cuu/inspect"'),
    ("cli:knowledge-spaces", "dify-agent knowledge spaces"),
    ("cli:knowledge-capabilities", "dify-agent knowledge capabilities"),
    ("cli:knowledge-ls", "dify-agent knowledge ls /knowledge"),
    ("cli:knowledge-search", "dify-agent knowledge search 'lệ phí'"),
]


def skill_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("tra-cuu/SKILL.md", "---\nname: tra-cuu\ndescription: Tra cứu thủ tục.\n---\n\nTra cứu lệ phí.\n")
    return buf.getvalue()


def run(c, ctx):
    from paritylib.flowsteps import OAI_UID, install, login_b, require_clean

    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_model(c, ctx)
    agents = []
    try:
        c.step("create")
        agent = c.post(AG, json={"name": f"parity zh {ctx.nonce}", "description": "Trợ lý chạy lệnh"}).json()
        agents.append(agent["id"])
        base = f"{AG}/{agent['id']}"
        soul = c.get(f"{base}/composer").json()["agent_soul"]
        soul["prompt"]["system_prompt"] = PROMPT
        soul["model"] = MODEL
        c.put(f"{base}/composer", json={"variant": "agent_app", "save_strategy": "save_to_current_version", "agent_soul": soul}, **E)
        up = c.post("/console/api/files/upload", files={"file": ("phi.txt", "Lệ phí 135.000 đồng.".encode(), "text/plain")}).json()
        c.post(f"{base}/config/files", json={"upload_file_id": up["id"]}, **E)
        c.post(f"{base}/config/skills/upload", files={"file": ("tra-cuu.zip", skill_zip(), "application/zip")}, **E)
        c.post(f"{base}/publish", json={})
        c.post(f"{base}/api-enable", json={"enable_api": True})
        key = c.post(f"{base}/api-keys", json={}).json()
        auth = {"Authorization": f"Bearer {key['token']}"}
        user = f"parity-{ctx.nonce}"

        conversation = None
        for step, command in COMMANDS:
            c.step(step)
            _message, conversation = chat(c, auth, user, command, conversation)
            settle()
    finally:
        c.step("delete")
        for a in agents:
            c.delete(f"{AG}/{a}", json={}, **E)
        settle()
        toolsteps.cleanup_b(c)
