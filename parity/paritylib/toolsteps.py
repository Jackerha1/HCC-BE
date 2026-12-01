"""Steps shared by the tool, MCP, agent, trigger and human input flow drivers.

The tool and agent flows run in workspace B like flows h, i, j: they start without plugins, install
what they need from packages (no marketplace) and leave the workspace as they found it, so workspace
A and the fixtures of earlier phases are not touched.

Packages of Phase 7 come from HCC/plugin-packages: built from dify-official-plugins (Apache-2.0) and
signed with the harness key, which both daemons trust through THIRD_PARTY_SIGNATURE_VERIFICATION
(docker/workflow-sides.yaml for Dify, docker/compose.dev.yaml for HCC-BE).
"""

import os
import subprocess
import time

from .client import FlowError
from .config import ROOT
from .flowsteps import OAI_ID, OAI_PROVIDER, OAI_UID, P, W, install, login_b, plugins, register_proxy_models, remove_models, require_clean

PACKAGE_DIR = ROOT.parents[1] / "plugin-packages"
AGENT_PACKAGE = "langgenius-agent_0.0.52.signed.difypkg"
JSON_PACKAGE = "langgenius-json_process_0.0.14.signed.difypkg"
AGENT_ID = "langgenius/agent"
JSON_ID = "langgenius/json_process"
JSON_PROVIDER = "langgenius/json_process/json_process"
AGENT_PROVIDER = "langgenius/agent/agent"
T = f"{W}/tool-provider"
# Addresses as Dify's containers (and HCC-BE's SSRF proxy) reach the fake servers: recorder side ports.
FAKE_HTTP = "http://host.docker.internal:5018"
FAKE_MCP = "http://host.docker.internal:5019"
FAKE_MCP_DIRECT = "http://127.0.0.1:8094"  # the driver's own way in (OAuth consent), not recorded
# Model of workspace B after register_proxy_models (model-proxy behind the OpenAI-API-compatible plugin).
LLM_B = {"provider": OAI_PROVIDER, "name": "google/gemma-4-31b-it", "mode": "chat", "completion_params": {"temperature": 0, "max_tokens": 512}}


def install_file(c, filename: str, step: str) -> str:
    """Upload a package file from plugin-packages, install it, wait for the task; returns its identifier."""
    c.step(f"{step}-upload")
    data = (PACKAGE_DIR / filename).read_bytes()
    up = c.post(f"{P}/upload/pkg", files={"pkg": (filename, data, "application/octet-stream")}).json()
    uid = up.get("unique_identifier")
    if not uid:
        raise FlowError(f"upload of {filename} returned {up}")
    c.step(step)
    task = c.post(f"{P}/install/pkg", json={"plugin_unique_identifiers": [uid]}).json()
    if not task.get("all_installed"):
        c.step(f"{step}-wait")
        done = c.poll(f"{P}/tasks/{task['task_id']}", lambda d: d.get("task", {}).get("status") in ("success", "failed"), interval=1,
                      timeout=1200)
        if done.json()["task"]["status"] != "success":
            raise FlowError(f"install of {filename} failed: {done.text[:400]}")
    # The daemon starts the plugin's runtime some seconds after the install task reports success
    # (longer right after the same plugin was uninstalled); a call made before it is up fails with
    # "no plugin available nodes found" (ya rec-2). The wait is recorded as an action, so the replay
    # waits for its own daemon the same way.
    c.action("wait-runtime", {"plugin_unique_identifier": uid})
    wait_runtime({"plugin_unique_identifier": uid})
    return uid


STABLE_SECONDS = 15
DAEMONS = {"dify": "docker-plugin_daemon-1", "hcc": "hcc-dev-plugin_daemon-1"}


def wait_runtime(args: dict, runner=None, timeout: float = 180):
    """Action `wait-runtime`: wait until the target's plugin daemon reports the plugin's local runtime
    ready and it stays up. Right after the same plugin was uninstalled, the daemon stops the new
    runtime about 10 s after it became ready and starts it again (Dify's daemon log, ya rec-2:
    ready 05:30:52, stop 05:31:01, ready 05:31:06), so the runtime must stay ready for STABLE_SECONDS."""
    profile = getattr(runner, "state_profile", None) or os.environ.get("PARITY_STATE_PROFILE", "dify")
    uid = args["plugin_unique_identifier"]
    started, ready_since = time.time(), None
    while time.time() - started < timeout:
        logs = subprocess.run(["docker", "logs", "--since", "10m", DAEMONS[profile]], capture_output=True, text=True)
        state = None
        for line in (logs.stdout + logs.stderr).splitlines():
            if f"plugin={uid}" not in line:
                continue
            if "local runtime ready" in line:
                state = "ready"
            elif "local runtime stop" in line or "local runtime starting" in line:
                state = "down"
        if state == "ready":
            ready_since = ready_since or time.time()
            if time.time() - ready_since >= STABLE_SECONDS:
                return
        else:
            ready_since = None
        time.sleep(1)
    raise FlowError(f"plugin runtime {uid} did not stay up within {timeout:.0f} s")


ACTIONS = {"wait-runtime": wait_runtime}


def require_no_tools(c):
    """Workspace B must also start without tool providers of its own (api, workflow, MCP): a provider
    left by a broken run shows up in every list of the next one."""
    c.step("start-tools")
    for kind in ("api", "workflow", "mcp"):
        if c.get(f"{W}/tools/{kind}").json():
            raise FlowError(f"workspace B has {kind} tool providers left; delete them before recording")


def prepare_b(c, ctx, packages=(), models=True):
    """Log in to workspace B (must start without plugins), install the OpenAI-API-compatible plugin with
    the three model-proxy models when asked, then the given package files."""
    login_b(c, ctx)
    require_clean(c)
    require_no_tools(c)
    if models:
        install(c, OAI_UID, step="install-oai")
        register_proxy_models(c, ctx)
    for filename in packages:
        install_file(c, filename, step="install-" + filename.split("_")[0].split("-", 1)[1])


def cleanup_b(c, models=True):
    """Remove every plugin of workspace B (and the proxy models first), leaving the start state."""
    if models:
        try:
            remove_models(c, OAI_PROVIDER)
        except FlowError:
            pass
    c.step("uninstall-all")
    for item in plugins(c):
        c.post(f"{P}/uninstall", json={"plugin_installation_id": item["id"]})
    c.step("end-state")
    c.get(f"{P}/list", params={"page": 1, "page_size": 100})
    c.post(f"{P}/tasks/delete_all")


def publish(c, app_id: str, name: str = ""):
    c.post(f"/console/api/apps/{app_id}/workflows/publish", json={"marked_name": name, "marked_comment": ""})


__all__ = ["require_no_tools", "ACTIONS", "wait_runtime", "install_file", "prepare_b", "cleanup_b", "publish", "AGENT_PACKAGE", "JSON_PACKAGE", "AGENT_ID", "JSON_ID", "JSON_PROVIDER",
           "AGENT_PROVIDER", "T", "W", "P", "FAKE_HTTP", "FAKE_MCP", "FAKE_MCP_DIRECT", "LLM_B", "OAI_ID", "OAI_PROVIDER"]
