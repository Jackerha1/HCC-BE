"""The harness's own plugins (probe-plugin/, probe-auth-plugin/) run on this machine and attach to the
plugin daemon through its remote debugging port with a workspace's debugging key (host, port, key as
`GET /console/api/workspaces/current/plugin/debugging-key` gives them). One process per plugin, kept in
.state/<name>.pid with its output in .state/<name>.log."""

import os
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from paritylib.client import FlowError
from paritylib.config import STATE

SDK = "dify-plugin==0.11.1"


def stop(name: str):
    pidfile = STATE / f"{name}.pid"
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


def start(name: str, folder: Path, args: dict, ready: str | Callable[[], bool], timeout: float = 180):
    """Attach the plugin in `folder` with the debugging key in `args` (key, host, port); returns once it
    registered: its log shows `ready` (the SDK logs the tools and endpoints it registered), or `ready()` is
    true (a datasource or trigger registers without a log line, so the caller asks the backend)."""
    stop(name)
    STATE.mkdir(parents=True, exist_ok=True)
    log_path = STATE / f"{name}.log"
    env = dict(os.environ, INSTALL_METHOD="remote", REMOTE_INSTALL_URL=f"{args['host']}:{args['port']}", REMOTE_INSTALL_KEY=args["key"])
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            ["uv", "run", "--no-project", "--python", "3.12", "--with", SDK, "python", "-m", "main"],
            cwd=folder,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    (STATE / f"{name}.pid").write_text(str(proc.pid))
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = log_path.read_text(errors="replace")
        if ready() if callable(ready) else ready in text:
            return
        if proc.poll() is not None:
            raise FlowError(f"{name} plugin exited: {text[-500:]}")
        time.sleep(0.5)
    stop(name)
    raise FlowError(f"{name} plugin did not register within {timeout:.0f} s (see .state/{name}.log)")


def attach(w, name: str, folder: Path, plugin_id: str):
    """Attach a plugin for a web flow: the debugging key comes from the signed-in console, and the plugin is
    ready once the console lists it (both calls go to Dify directly, not recorded)."""
    debug = w.seed("GET", "/console/api/workspaces/current/plugin/debugging-key")

    def listed() -> bool:
        plugins = w.seed("GET", "/console/api/workspaces/current/plugin/list?page=1&page_size=100")["plugins"]
        return any(p["plugin_id"] == plugin_id for p in plugins)

    start(name, folder, debug, listed)
