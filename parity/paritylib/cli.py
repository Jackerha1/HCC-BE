"""`parity` command line: one command per harness task. See README.md."""

import argparse
import json
import os
import runpy
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from . import config, fixtures
from .client import FlowClient, FlowError
from .replay import Replayer, new_nonce, write_report

ROOT = config.ROOT
DRIVERS = ROOT / "drivers"
FLOWS = ["a-auth-workspace", "b-knowledge-gplx", "c-chatflow", "d-dsl-export-import"]
EXTRA_FLOWS = ["z-smoke-public"]  # not part of `all`: checks the harness itself without credentials
RECORDER_PORT, PROXY_PORT = 8090, 8091
SERVICES = {
    "model-proxy": lambda mode, upstream: [sys.executable, str(ROOT / "model-proxy" / "server.py"), "--mode", mode, "--port", str(PROXY_PORT), "--upstream", upstream],
    "recorder": lambda *_: [str(Path(sys.executable).with_name("mitmdump")), "--mode", "reverse:http://localhost:80", "-p", str(RECORDER_PORT),
                            "-q", "-s", str(ROOT / "recorder" / "addon.py")],
}
PORTS = {"model-proxy": PROXY_PORT, "recorder": RECORDER_PORT}


@dataclass
class FlowContext:
    nonce: str
    secrets: dict
    state: dict
    kb_docs: Path = field(default_factory=lambda: ROOT.parents[1] / "HCC" / "kb-docs")
    eval_script: Path = field(default_factory=lambda: ROOT.parents[1] / "HCC" / "scripts" / "run-chatbot-eval.py")

    def log(self, message: str):
        print(f"  · {message}", flush=True)

    def secret(self, name: str) -> str:
        if name not in self.secrets:
            raise FlowError(f"missing '{name}' in {config.SECRETS_FILE} (copy .secrets.example.yaml)")
        return self.secrets[name]


def _driver(name: str):
    path = DRIVERS / f"{name}.py"
    if not path.exists():
        raise SystemExit(f"no driver {path}")
    return runpy.run_path(str(path))


def _port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


# ---------------------------------------------------------------- services


def cmd_up(args):
    config.STATE.mkdir(parents=True, exist_ok=True)
    unknown = set(args.services) - set(SERVICES)
    if unknown:
        raise SystemExit(f"unknown service(s): {sorted(unknown)}; choose from {list(SERVICES)}")
    for name in args.services or list(SERVICES):
        pidfile = config.STATE / f"{name}.pid"
        if pidfile.exists() and _alive(int(pidfile.read_text())):
            print(f"{name}: already running (pid {pidfile.read_text().strip()})")
            continue
        if _port_open(PORTS[name]):
            raise SystemExit(f"{name}: port {PORTS[name]} is in use by another process; stop it first (lsof -i :{PORTS[name]})")
        log = open(config.STATE / f"{name}.log", "ab")
        proc = subprocess.Popen(SERVICES[name](args.mode, args.upstream), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        pidfile.write_text(str(proc.pid))
        for _ in range(40):
            if _port_open(PORTS[name]):
                break
            time.sleep(0.25)
        print(f"{name}: pid {proc.pid}, port {PORTS[name]}, log {config.STATE / (name + '.log')}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_down(args):
    for name in args.services or list(SERVICES):
        pidfile = config.STATE / f"{name}.pid"
        if not pidfile.exists():
            continue
        pid = int(pidfile.read_text())
        if _alive(pid):
            os.killpg(pid, signal.SIGTERM)
            for _ in range(40):
                if not _alive(pid):
                    break
                time.sleep(0.25)
            print(f"{name}: stopped pid {pid}")
        pidfile.unlink()


def cmd_proxy_mode(args):
    resp = httpx.post(f"http://127.0.0.1:{PROXY_PORT}/__proxy__/mode", json={"mode": args.mode, "reset_stats": True})
    print(resp.json())


# ---------------------------------------------------------------- flows


def _context():
    return FlowContext(nonce=new_nonce(), secrets=config.load_secrets(), state=config.load_state())


def cmd_setup(args):
    ctx = _context()
    client = FlowClient(args.target)
    try:
        _driver("setup-proxy-clones")["run"](client, ctx)
    finally:
        client.close()


def cmd_record(args):
    flows = FLOWS if args.flow == "all" else [args.flow]
    for flow in flows:
        ctx = _context()
        client = FlowClient(args.via)
        print(f"recording {flow}/{args.recording} (nonce {ctx.nonce}) via {args.via}", flush=True)
        client.begin(flow, args.recording, ctx.nonce)
        ok = False
        try:
            _driver(flow)["run"](client, ctx)
            ok = True
        finally:
            saved = client.end()
            client.close()
            if not ok and saved.get("path"):
                failed = Path(saved["path"]).with_suffix(".gz.failed")
                Path(saved["path"]).replace(failed)
                print(f"flow failed; partial recording kept as {failed}")
        print(f"saved {saved.get('exchanges')} exchanges -> {saved.get('path')}")


def cmd_replay(args):
    flows = FLOWS if args.flow == "all" else [args.flow]
    failed = False
    for flow in flows:
        recordings = fixtures.list_recordings(flow)
        if args.recording != "all":
            recordings = [p for p in recordings if p.name.startswith(args.recording + ".")]
        if not recordings:
            print(f"{flow}: no recordings")
            failed = True
            continue
        runs = []
        for fixture in recordings:
            results = Replayer(args.target, fixture, poll_timeout=args.poll_timeout).run()
            ok = sum(r.ok for r in results)
            print(f"{flow}/{fixture.name}: {ok}/{len(results)} exchanges pass")
            failed |= ok != len(results)
            runs.append((fixture, results))
        print(f"  report: {write_report(flow, args.target, runs)}")
    return 1 if failed else 0


def cmd_offline_check(args):
    """Ask the 8 acceptance questions with model-proxy in replay mode; no upstream call is allowed."""
    stats = httpx.get(f"http://127.0.0.1:{PROXY_PORT}/__proxy__/stats").json()
    if stats["mode"] != "replay":
        raise SystemExit(f"model-proxy must run in replay mode (now {stats['mode']}); run: parity proxy-mode replay")
    httpx.post(f"http://127.0.0.1:{PROXY_PORT}/__proxy__/mode", json={"mode": "replay", "reset_stats": True})
    ctx = _context()
    cases = runpy.run_path(str(ctx.eval_script))["CASES"]
    key = ctx.state.get("proxy_app_api_key")
    if not key:
        raise SystemExit("run `parity setup` first (no proxy_app_api_key in .state/ids.yaml)")
    passed, conv = 0, None
    for index, (question, must, must_not, follow) in enumerate(cases, 1):
        time.sleep(1.5)  # same think time as the flow drivers: Dify mixes up history for turns < 1 s apart
        body = {"inputs": {}, "query": question, "response_mode": "blocking", "user": "eval", "conversation_id": conv if follow else ""}
        resp = httpx.post(f"{args.target}/v1/chat-messages", json=body, headers={"Authorization": f"Bearer {key}"}, timeout=300)
        data = resp.json()
        conv = data.get("conversation_id")
        answer = (data.get("answer") or "").lower()
        ok = resp.status_code == 200 and all(k.lower() in answer for k in must) and not any(k.lower() in answer for k in must_not)
        passed += ok
        print(f"{index}. {'PASS' if ok else 'FAIL'} [{resp.status_code}] {question}")
    stats = httpx.get(f"http://127.0.0.1:{PROXY_PORT}/__proxy__/stats").json()
    print(f"RESULT: {passed}/{len(cases)}; proxy hits={stats['hits']} misses={stats['misses']} upstream_calls={stats['upstream_calls']}")
    return 0 if stats["misses"] == 0 and stats["upstream_calls"] == 0 else 1


# ---------------------------------------------------------------- inventory and schema


def cmd_inventory(args):
    py = sys.executable
    for script in ("extract-routes.py", "extract-features.py", "build-matrix.py"):
        print(f"== {script}", flush=True)
        code = subprocess.call([py, str(ROOT / "inventory" / script)], cwd=ROOT)
        if code:
            return code
    return 0


def cmd_schema(args):
    dump = subprocess.run(["docker", "exec", args.container, "sh", "-c",
                           'pg_dump -U "$POSTGRES_USER" --schema-only --no-owner --no-privileges --no-comments ' + args.database],
                          check=True, capture_output=True, text=True).stdout
    # pg_dump >= 15.14 adds \restrict/\unrestrict lines with a random key; drop them so dumps diff cleanly.
    text = "\n".join(line for line in dump.splitlines() if not line.startswith(("\\restrict", "\\unrestrict"))) + "\n"
    out = ROOT / "schema" / f"dify-{config.DIFY_TAG}.sql"
    if args.check:
        same = out.exists() and out.read_text() == text
        print("schema matches" if same else "schema differs from " + str(out))
        return 0 if same else 1
    out.write_text(text)
    print(f"wrote {out} ({text.count('CREATE TABLE')} tables)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="parity")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("up", help="start model-proxy (8091) and recorder (8090) in the background")
    p.add_argument("services", nargs="*", help="model-proxy and/or recorder (default: both)")
    p.add_argument("--mode", default="record", choices=["record", "replay", "passthrough"])
    p.add_argument("--upstream", default="https://openrouter.ai/api/v1")
    p.set_defaults(func=cmd_up)
    p = sub.add_parser("down", help="stop background services started by `parity up`")
    p.add_argument("services", nargs="*")
    p.set_defaults(func=cmd_down)
    p = sub.add_parser("proxy-mode", help="switch model-proxy mode at runtime")
    p.add_argument("mode", choices=["record", "replay", "passthrough"])
    p.set_defaults(func=cmd_proxy_mode)

    p = sub.add_parser("setup", help="create the proxy-backed KB and app clones in Dify (idempotent)")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_setup)
    p = sub.add_parser("record", help="run a flow through the recorder and save a fixture")
    p.add_argument("flow", choices=[*FLOWS, *EXTRA_FLOWS, "all"])
    p.add_argument("--recording", default="rec-1")
    p.add_argument("--via", default=f"http://localhost:{RECORDER_PORT}")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("replay", help="replay fixtures against a target and write a report")
    p.add_argument("flow", choices=[*FLOWS, *EXTRA_FLOWS, "all"])
    p.add_argument("--target", default="http://localhost")
    p.add_argument("--recording", default="all")
    p.add_argument("--poll-timeout", type=float, default=600, help="seconds a poll step may wait for the recorded final state")
    p.set_defaults(func=cmd_replay)
    p = sub.add_parser("offline-check", help="8 acceptance questions with model-proxy in replay mode")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_offline_check)

    p = sub.add_parser("inventory", help="regenerate routes.csv, features.csv and matrix.csv")
    p.set_defaults(func=cmd_inventory)
    p = sub.add_parser("schema", help="dump the Dify schema (or --check it is unchanged)")
    p.add_argument("--container", default="docker-db_postgres-1")
    p.add_argument("--database", default="dify")
    p.add_argument("--check", action="store_true")
    p.set_defaults(func=cmd_schema)

    args = ap.parse_args(argv)
    try:
        return args.func(args) or 0
    except FlowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
