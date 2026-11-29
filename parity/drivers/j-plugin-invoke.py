"""Flow j-plugin-invoke: remote debugging, endpoints and every backwards invocation of the plugin daemon.

The daemon calls the backend's inner API (/inner/api/...) only when a plugin asks it to. The
harness's own probe plugin (probe-plugin/) runs on this machine and attaches to the daemon through
the remote debugging port with workspace B's debugging key; its endpoint turns each HTTP call
/e/<hook>/invoke/<kind> into one backwards invocation. So one client request here produces the
side traffic client -> daemon -> plugin -> daemon -> inner API -> (daemon -> model plugin ->
model-proxy), which the recorder keeps under that request.

Starting and stopping the probe are recorded as actions (ACTIONS below), so the replay starts the
probe again with the debugging key the target hands out. Models are the three model-proxy models
on the OpenAI-API-compatible provider, installed and removed by the flow like in flow i.
"""

import os
import signal
import subprocess
import time

from paritylib.client import FlowError
from paritylib.config import ROOT, STATE
from paritylib.flowsteps import (
    OAI_ID,
    OAI_PROVIDER,
    OAI_UID,
    PROXY_MODELS,
    P,
    W,
    install,
    login_b,
    plugins,
    register_proxy_models,
    remove_models,
    require_clean,
    uninstall,
)

PROBE_DIR = ROOT / "probe-plugin"
PROBE_ID = "parity/probe"
PROBE_TOOL_PROVIDER = "parity/probe/probe"
SDK = "dify-plugin==0.11.1"
FILES_BASE = "http://localhost:5016"  # recorder side port in front of the backend's /files URL
LLM, EMBED, RERANK = (m[0] for m in PROXY_MODELS)


# ---------------------------------------------------------------- probe process (also replay actions)


def stop_probe(args=None, runner=None):
    pidfile = STATE / "probe.pid"
    if not pidfile.exists():
        return
    pid = int(pidfile.read_text())
    try:
        os.killpg(pid, signal.SIGTERM)
        for _ in range(40):
            os.killpg(pid, 0)
            time.sleep(0.25)
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
    pidfile.unlink(missing_ok=True)


def start_probe(args, runner=None):
    """Attach the probe to the daemon's debugging port with the given key; wait until it registered."""
    stop_probe()
    STATE.mkdir(parents=True, exist_ok=True)
    log_path = STATE / "probe.log"
    env = dict(os.environ, INSTALL_METHOD="remote", REMOTE_INSTALL_URL=f"{args['host']}:{args['port']}", REMOTE_INSTALL_KEY=args["key"])
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            ["uv", "run", "--no-project", "--python", "3.12", "--with", SDK, "python", "-m", "main"],
            cwd=PROBE_DIR,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    (STATE / "probe.pid").write_text(str(proc.pid))
    deadline = time.time() + 180
    while time.time() < deadline:
        text = log_path.read_text(errors="replace")
        if "Installed endpoint" in text:
            return
        if proc.poll() is not None:
            raise FlowError(f"probe plugin exited: {text[-500:]}")
        time.sleep(0.5)
    raise FlowError("probe plugin did not register within 180 s (see .state/probe.log)")


ACTIONS = {"start-probe": start_probe, "stop-probe": stop_probe}


# ---------------------------------------------------------------- flow


def invoke(c, hook, kind, **args):
    return c.post(f"/e/{hook}/invoke/{kind}", json=args)


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    install(c, OAI_UID, step="install-oai")
    register_proxy_models(c, ctx)

    c.step("attach-probe")
    debug = c.get(f"{P}/debugging-key").json()
    args = {"key": debug["key"], "host": debug["host"], "port": debug["port"]}
    c.action("start-probe", args)
    start_probe(args)
    c.poll(f"{P}/list", lambda d: any(p["plugin_id"] == PROBE_ID for p in d["plugins"]), params={"page": 1, "page_size": 100}, interval=1)
    probe = next(p for p in plugins(c) if p["plugin_id"] == PROBE_ID)
    uid = probe["plugin_unique_identifier"]
    c.get(f"{P}/tool/list", params={"page": 1, "page_size": 100})
    c.get(f"{P}/installed-ids", params={"category": "tool"})
    c.get(f"{P}/fetch-manifest", params={"plugin_unique_identifier": uid}, expect=None)

    c.step("dynamic-options")
    options = {"plugin_id": PROBE_ID, "provider": PROBE_TOOL_PROVIDER, "action": "echo", "parameter": "color", "provider_type": "tool"}
    c.get(f"{P}/parameters/dynamic-options", params=options, expect=None)
    c.get(f"{P}/parameters/dynamic-options", params={**options, "parameter": "nope"}, expect=None)
    c.get(f"{P}/parameters/dynamic-options", params={"plugin_id": PROBE_ID}, expect=None)
    c.post(f"{P}/parameters/dynamic-options-with-credentials", json={**options, "credential_id": "", "credentials": {}}, expect=None)
    c.post(f"{P}/parameters/dynamic-options-with-credentials", json={}, expect=None)

    c.step("endpoints")
    c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100})
    c.get(f"{W}/endpoints/list/plugin", params={"plugin_id": PROBE_ID, "page": 1, "page_size": 100})
    c.post(
        f"{W}/endpoints/create",
        json={"plugin_unique_identifier": uid, "settings": {"label": "probe", "secret": "probe-secret-1"}, "name": "probe-endpoint"},
    )
    c.post(
        f"{W}/endpoints", json={"plugin_unique_identifier": uid, "settings": {"label": "second"}, "name": "probe-endpoint-2"}, expect=None
    )
    c.post(
        f"{W}/endpoints/create",
        json={"plugin_unique_identifier": "parity/nope:0.0.1@" + "0" * 64, "settings": {}, "name": "x"},
        expect=None,
    )
    c.post(f"{W}/endpoints/create", json={}, expect=None)
    listing = c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100}).json()["endpoints"]
    c.get(f"{W}/endpoints/list/plugin", params={"plugin_id": PROBE_ID, "page": 1, "page_size": 100})
    first = next(e for e in listing if e["name"] == "probe-endpoint")
    others = [e for e in listing if e["name"] != "probe-endpoint"]
    hook = first["hook_id"]
    c.post(
        f"{W}/endpoints/update",
        json={"endpoint_id": first["id"], "name": "probe-endpoint", "settings": {"label": "probe-1", "secret": "[__HIDDEN__]"}},
    )
    c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100})
    if others:
        c.patch(f"{W}/endpoints/{others[0]['id']}", json={"name": "probe-endpoint-2b", "settings": {"label": "second-b"}}, expect=None)
        c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100})
    c.post(f"{W}/endpoints/update", json={"endpoint_id": "00000000-0000-0000-0000-000000000000", "name": "x", "settings": {}}, expect=None)

    c.step("endpoint-settings")
    invoke(c, hook, "settings")
    c.post(f"/e/{hook}/nope", json={}, expect=None)
    c.post("/e/parity0000000000/invoke/settings", json={}, expect=None)

    c.step("disable-enable")
    c.post(f"{W}/endpoints/disable", json={"endpoint_id": first["id"]})
    c.post(f"/e/{hook}/invoke/settings", json={}, expect=None)
    c.post(f"{W}/endpoints/enable", json={"endpoint_id": first["id"]})
    invoke(c, hook, "settings")
    c.post(f"{W}/endpoints/enable", json={"endpoint_id": "00000000-0000-0000-0000-000000000000"}, expect=None)

    model = {"provider": OAI_PROVIDER}
    c.step("invoke-llm")
    invoke(
        c,
        hook,
        "llm",
        **model,
        model=LLM,
        prompt="Trả lời đúng một từ: Thủ đô của Việt Nam là gì?",
        params={"temperature": 0, "max_tokens": 16},
    )
    invoke(
        c,
        hook,
        "llm",
        **model,
        model=LLM,
        system="Bạn là trợ lý hành chính công. Trả lời ngắn gọn.",
        prompt="Hồ sơ đổi giấy phép lái xe cần những gì? Trả lời tối đa 2 câu.",
        params={"temperature": 0, "max_tokens": 120},
    )
    invoke(
        c, hook, "llm-blocking", **model, model=LLM, prompt="Viết số 7 bằng chữ tiếng Việt.", params={"temperature": 0, "max_tokens": 16}
    )
    invoke(
        c,
        hook,
        "llm-structured",
        **model,
        model=LLM,
        prompt="Thành phố Huế thuộc tỉnh nào trước năm 2025? Trả về JSON.",
        params={"temperature": 0, "max_tokens": 200},
        schema={"type": "object", "properties": {"province": {"type": "string"}}, "required": ["province"]},
    )
    invoke(c, hook, "llm", **model, model="parity/not-a-model", prompt="x", params={"max_tokens": 4})
    invoke(c, hook, "llm", provider="langgenius/nope/nope", model=LLM, prompt="x")

    tenant_id = next(w for w in c.get("/console/api/workspaces").json()["workspaces"] if w.get("current"))["id"]
    c.step("invoke-embedding-rerank")
    invoke(c, hook, "embed", **model, model=EMBED, texts=["giấy phép lái xe", "hạng B1"])
    invoke(c, hook, "embed", **model, model="parity/not-a-model", texts=["x"])
    invoke(
        c,
        hook,
        "embed-multimodal",
        **model,
        model=EMBED,
        documents=[{"content": "giấy phép", "content_type": "text"}],
        config={"tenant_id": tenant_id},
    )
    invoke(
        c,
        hook,
        "rerank",
        **model,
        model=RERANK,
        query="đổi giấy phép lái xe",
        top_n=2,
        docs=["Đổi giấy phép lái xe quá hạn", "Đăng ký kết hôn", "Cấp lại hộ chiếu"],
    )
    invoke(
        c,
        hook,
        "rerank",
        **model,
        model=RERANK,
        query="đổi giấy phép lái xe",
        score_threshold=0.5,
        docs=["Đổi giấy phép lái xe quá hạn", "Đăng ký kết hôn"],
    )
    invoke(
        c,
        hook,
        "rerank-multimodal",
        **model,
        model=RERANK,
        query={"content": "giấy phép", "content_type": "text"},
        docs=[{"content": "Đổi giấy phép", "content_type": "text"}],
    )

    c.step("invoke-audio-moderation")
    invoke(c, hook, "tts", **model, model="parity/tts", text="xin chào")
    invoke(c, hook, "stt", **model, model="parity/stt", audio="UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=")
    invoke(c, hook, "moderation", **model, model="parity/moderation", text="xin chào")
    invoke(
        c,
        hook,
        "summary",
        text="Giấy phép lái xe hạng B cấp cho người lái xe ô tô chở người đến 8 chỗ. " * 3,
        instruction="Tóm tắt trong một câu.",
        min_length=0,
    )

    c.step("invoke-tool")
    invoke(c, hook, "tool", provider=PROBE_TOOL_PROVIDER, tool="echo", parameters={"text": "xin chào"})
    invoke(c, hook, "tool", provider=PROBE_TOOL_PROVIDER, tool="nope", parameters={})
    invoke(c, hook, "tool", provider="langgenius/nope/nope", tool="echo", parameters={})

    c.step("invoke-app")
    app_id = ctx.state.get("tenant_b_app_id", "00000000-0000-0000-0000-000000000000")
    invoke(c, hook, "app-info", app_id=app_id)
    invoke(c, hook, "app-info", app_id="00000000-0000-0000-0000-000000000000")
    invoke(c, hook, "app-chat", app_id=app_id, query="xin chào")
    invoke(c, hook, "app-chat", app_id="00000000-0000-0000-0000-000000000000", query="xin chào")

    c.step("invoke-nodes")
    invoke(
        c,
        hook,
        "parameter-extractor",
        **model,
        model=LLM,
        params={"temperature": 0},
        query="Tôi tên Nguyễn Văn An, sinh năm 1990, muốn đổi giấy phép lái xe hạng B.",
        parameters=[
            {"name": "ho_ten", "type": "string", "description": "Họ và tên", "required": True},
            {"name": "nam_sinh", "type": "number", "description": "Năm sinh", "required": True},
        ],
    )
    invoke(
        c,
        hook,
        "question-classifier",
        **model,
        model=LLM,
        params={"temperature": 0},
        query="Làm sao để đổi giấy phép lái xe quá hạn?",
        classes=[{"id": "gplx", "name": "Giấy phép lái xe"}, {"id": "ho_tich", "name": "Hộ tịch"}],
    )

    c.step("upload")
    invoke(c, hook, "upload", filename="probe.txt", text="nội dung tệp thử", mimetype="text/plain", files_base=FILES_BASE)
    workspace = next(w for w in c.get("/console/api/workspaces").json()["workspaces"] if w.get("current"))
    c.post(
        "/files/upload/for-plugin",
        params={
            "timestamp": "1",
            "nonce": "parity",
            "sign": "bad",
            "tenant_id": workspace["id"],
            "user_id": "00000000-0000-0000-0000-000000000000",
        },
        files={"file": ("x.txt", b"x", "text/plain")},
        expect=None,
    )
    c.post("/files/upload/for-plugin", files={"file": ("x.txt", b"x", "text/plain")}, expect=None)

    c.step("remove-endpoints")
    for endpoint in c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100}).json()["endpoints"]:
        if endpoint["id"] == first["id"]:
            c.post(f"{W}/endpoints/delete", json={"endpoint_id": endpoint["id"]})
        else:
            c.delete(f"{W}/endpoints/{endpoint['id']}", expect=None)
    c.post(f"{W}/endpoints/delete", json={"endpoint_id": first["id"]}, expect=None)
    c.get(f"{W}/endpoints/list", params={"page": 1, "page_size": 100})

    c.step("detach-probe")
    c.action("stop-probe", {})
    stop_probe()
    c.poll(
        f"{P}/list", lambda d: not any(p["plugin_id"] == PROBE_ID for p in d["plugins"]), params={"page": 1, "page_size": 100}, interval=1
    )

    remove_models(c, OAI_PROVIDER)
    uninstall(c, OAI_ID)
    c.step("end-state")
    c.get(f"{P}/list", params={"page": 1, "page_size": 100})
    c.post(f"{P}/tasks/delete_all")
