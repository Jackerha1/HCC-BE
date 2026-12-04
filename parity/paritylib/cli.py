"""`parity` command line: one command per harness task. See README.md."""

import argparse
import contextlib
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

from . import config, fixtures, state, vectors
from .client import FlowClient, FlowError
from .replay import Replayer, new_nonce, write_report

ROOT = config.ROOT
DRIVERS = ROOT / "drivers"
FLOWS = ["a-auth-workspace", "b-knowledge-gplx", "c-chatflow", "d-dsl-export-import", "e-foundation", "f-isolation",
         "h-plugins", "i-model-providers", "j-plugin-invoke", "k-knowledge-crud", "l-knowledge-hierarchical", "m-knowledge-retrieval",
         "n-knowledge-service-api", "o-external-knowledge", "p-knowledge-extras", "q-workflow-nodes", "r-chatflow-runtime",
         "s-workflow-management", "t-basic-apps", "u-service-api", "v-web-app", "w-generators", "x-annotations",
         "ya-tools", "yb-mcp", "yc-agent", "yd-triggers", "ye-human-input", "yf-jobs",
         "yg-forms-timeouts", "za-rag-pipeline", "zb-datasources", "zc-agent-apps",
         "zd-agent-runtime", "ze-skills", "zf-agent-node", "zg-agent-jobs", "zh-agent-cli", "zi-agent-console",
         "zj-agent-services", "zk-agent-no-shell", "zl-skills-off", "zm-agent-fake",
         "zn-appdeploy-files", "zo-backlog-jobs", "zp-console-extras", "zq-explore", "zr-snippets", "zt-collaboration", "zu-openapi", "zv-api-docs", "zw-moderation", "zx-celery-repositories", "zy-oauth-enterprise", "zs-tracing", "zz-telemetry", "zz-otel", "zz-jobs", "zz-otel-endpoints", "zz-otel-grpc"]
EXTRA_FLOWS = ["z-smoke-public", "g-root-endpoints"]  # not part of `all`: checks the harness itself without credentials
RECORDER_PORT, PROXY_PORT, EXTERNAL_KB_PORT, FAKE_HTTP_PORT = 8090, 8091, 8092, 8093
FAKE_MCP_PORT, FAKE_SMTP_PORT, FAKE_SMTP_HTTP_PORT = 8094, 8025, 8095
# Side ports of the recorder: the backend calls the plugin daemon through 5012, the daemon calls the
# backend's inner API through 5011, a plugin sends files to the backend's /files URL through 5016,
# the backend runs code in the sandbox through 5017 and the http-request node calls the fake HTTP
# server through 5018, and MCP tool providers reach the fake MCP server through 5019 (see
# recorder/addon.py and `parity sides`).
SIDE_PORTS = {"api->daemon": 5012, "daemon->api": 5011, "plugin->api": 5016, "api->sandbox": 5017, "node->http": 5018,
              "tool->mcp": 5019, "api->agent": 5020, "agent->api": 5021, "agent->sandbox": 5022, "agent->daemon": 5023,
              "sandbox->agent": 5024}
# Phase 8: the agent backend. The API calls it (api->agent), it calls the API's inner routes and files
# (agent->api), drives the local sandbox (agent->sandbox) and the plugin daemon (agent->daemon), and the
# agent runtime inside the sandbox calls its /agent-stub routes back (sandbox->agent).
# Where each recorder port forwards to. Dify's api, plugin_daemon and sandbox ports are not published,
# so for Dify a bridge container (parity-bridge, `parity sides up`) exposes them on 15001, 15002, 15194.
PROFILES = {
    "dify": {"client": "http://localhost:80", "api->daemon": "http://localhost:15002", "daemon->api": "http://localhost:15001",
             "plugin->api": "http://localhost:80", "api->sandbox": "http://localhost:15194",
             "node->http": f"http://localhost:{FAKE_HTTP_PORT}", "tool->mcp": f"http://localhost:{FAKE_MCP_PORT}",
             "api->agent": "http://localhost:15050", "agent->api": "http://localhost:15001", "agent->sandbox": "http://localhost:15004",
             "agent->daemon": "http://localhost:15002", "sandbox->agent": "http://localhost:15050"},
    "hcc": {"client": "http://localhost:8000", "api->daemon": "http://localhost:5013", "daemon->api": "http://localhost:8000",
            "plugin->api": "http://localhost:8000", "api->sandbox": "http://localhost:8194",
            "node->http": f"http://localhost:{FAKE_HTTP_PORT}", "tool->mcp": f"http://localhost:{FAKE_MCP_PORT}",
            "api->agent": "http://localhost:5050", "agent->api": "http://localhost:8000", "agent->sandbox": "http://localhost:5004",
            "agent->daemon": "http://localhost:5013", "sandbox->agent": "http://localhost:5050"},
}
BRIDGE = {"name": "parity-bridge", "image": "alpine/socat:1.8.0.3", "network": "docker_default",
          "ports": {15002: "plugin_daemon:5002", 15001: "api:5001", 15194: "sandbox:8194", 15050: "agent_backend:5050",
                    15004: "local_sandbox:5004"},
          # the code sandbox is only on Dify's SSRF proxy network, the agent sandbox only on the agent network
          "extra_networks": ["docker_ssrf_proxy_network", "docker_agent_sandbox_network"]}
# TLS / gRPC entry points of fake providers (docker/parity-fakes/nginx.conf): one nginx container on the backends'
# networks, under the names <provider>.parity.internal, handing everything to fake-http on the host.
FAKES = {"name": "parity-fakes", "image": "nginx:latest",
         "aliases": [f"{p}.parity.internal" for p in ("langsmith", "weave", "databricks", "tencent", "arize", "aliyun")],
         # Dify's SSRF proxy resolves names on its own network; HCC-BE's dev stack uses hcc-dev_default
         "networks": ["docker_default", "docker_ssrf_proxy_network", "hcc-dev_default"]}
# Compose override `sides up` adds: Dify's backend runs code through the recorder and its SSRF proxy may
# reach the host (recorder node->http port, fake HTTP server, external knowledge server).
SIDES_OVERRIDE = ROOT / "docker" / "workflow-sides.yaml"
DIFY_DOCKER = ROOT.parents[1] / "dify" / "docker"
DIFY_ROUTED = ["api", "worker", "plugin_daemon", "ssrf_proxy", "agent_backend", "agent_ssrf_proxy"]  # containers whose addresses `sides up` changes


def _recorder_cmd(args):
    upstream = PROFILES[getattr(args, "profile", "dify")]
    cmd = [str(Path(sys.executable).with_name("mitmdump")), "--mode", f"reverse:{upstream['client']}@{RECORDER_PORT}"]
    if getattr(args, "sides", True):
        for direction, port in SIDE_PORTS.items():
            cmd += ["--mode", f"reverse:{upstream[direction]}@{port}"]
    return cmd + ["-q", "-s", str(ROOT / "recorder" / "addon.py")]


SERVICES = {
    "model-proxy": lambda args: [sys.executable, str(ROOT / "model-proxy" / "server.py"), "--mode", args.mode, "--port", str(PROXY_PORT),
                                 "--upstream", args.upstream],
    "recorder": _recorder_cmd,
    "external-kb": lambda args: [sys.executable, str(ROOT / "external-kb" / "server.py"), "--port", str(EXTERNAL_KB_PORT)],
    # fake-http also runs the OTLP gRPC collector (4317) the tracing flow (zs) points Arize and Tencent at.
    "fake-http": lambda args: [sys.executable, str(ROOT / "fake-http" / "server.py"), "--port", str(FAKE_HTTP_PORT), "--grpc-port", "4317"],
    "fake-mcp": lambda args: [sys.executable, str(ROOT / "fake-mcp" / "server.py"), "--port", str(FAKE_MCP_PORT)],
    "fake-smtp": lambda args: [sys.executable, str(ROOT / "fake-smtp" / "server.py"), "--port", str(FAKE_SMTP_PORT),
                               "--http-port", str(FAKE_SMTP_HTTP_PORT)],
}
PORTS = {"model-proxy": PROXY_PORT, "recorder": RECORDER_PORT, "external-kb": EXTERNAL_KB_PORT, "fake-http": FAKE_HTTP_PORT,
         "fake-mcp": FAKE_MCP_PORT, "fake-smtp": FAKE_SMTP_PORT}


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
        env = dict(os.environ, PARITY_SIDES=",".join(f"{port}={d}" for d, port in SIDE_PORTS.items()))
        proc = subprocess.Popen(SERVICES[name](args), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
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


def cmd_fakes(args):
    """Start (up) or remove (down) the parity-fakes container; `up` makes the harness CA and certificate first when
    parity/.state/tls has none, and joins every backend network that exists."""
    subprocess.run(["docker", "rm", "-f", FAKES["name"]], capture_output=True)
    if args.action == "down":
        print(f"{FAKES['name']}: removed")
        return 0
    tls = config.STATE / "tls"
    if not (tls / "server.pem").exists() or not (tls / "bundle.pem").exists():
        raise SystemExit(f"{tls}: make the CA, server certificate and bundle first (see README, tracing)")
    networks = [n for n in FAKES["networks"] if subprocess.run(["docker", "network", "inspect", n], capture_output=True).returncode == 0]
    if not networks:
        raise SystemExit("no backend network is up")
    conf = ROOT / "docker" / "parity-fakes" / "nginx.conf"
    aliases = [x for a in FAKES["aliases"] for x in ("--network-alias", a)]
    subprocess.run(["docker", "run", "-d", "--name", FAKES["name"], "--network", networks[0], *aliases, "--add-host",
                    "host.docker.internal:host-gateway", "-v", f"{conf}:/etc/nginx/nginx.conf:ro", "-v", f"{tls}:/tls:ro", FAKES["image"]],
                   check=True, stdout=subprocess.DEVNULL)
    for network in networks[1:]:
        subprocess.run(["docker", "network", "connect", *[x for a in FAKES["aliases"] for x in ("--alias", a)], network, FAKES["name"]],
                       check=True)
    print(f"{FAKES['name']}: on {', '.join(networks)} as {', '.join(FAKES['aliases'])}")
    return 0


def cmd_sides(args):
    """Route Dify's backend <-> plugin daemon and backend -> sandbox traffic through the recorder side
    ports, and let the SSRF proxy reach the host, or undo it.

    The daemon addresses change through the variables Dify's compose files read (PLUGIN_DAEMON_URL
    for api and worker, PLUGIN_DIFY_INNER_API_URL for the daemon), set for this one `docker compose
    up`; the sandbox address and the SSRF allowance come from the override docker/workflow-sides.yaml.
    No Dify file is edited. `down` recreates the same containers without them, which restores Dify's
    own configuration."""
    env = {k: v for k, v in os.environ.items() if k not in ("PLUGIN_DAEMON_URL", "PLUGIN_DIFY_INNER_API_URL")}
    if args.action == "up":
        if subprocess.run(["docker", "inspect", BRIDGE["name"]], capture_output=True).returncode != 0:
            listeners = " & ".join(f"socat TCP-LISTEN:{port},fork,reuseaddr TCP:{dest}" for port, dest in BRIDGE["ports"].items())
            publish = [x for port in BRIDGE["ports"] for x in ("-p", f"127.0.0.1:{port}:{port}")]
            subprocess.run(["docker", "run", "-d", "--name", BRIDGE["name"], "--network", BRIDGE["network"], *publish,
                            "--entrypoint", "sh", BRIDGE["image"], "-c", f"{listeners} & wait"], check=True, stdout=subprocess.DEVNULL)
            for network in BRIDGE["extra_networks"]:
                subprocess.run(["docker", "network", "connect", network, BRIDGE["name"]], check=True)
            print(f"bridge {BRIDGE['name']}: " + ", ".join(f"127.0.0.1:{p} -> {d}" for p, d in BRIDGE["ports"].items()))
        env["PLUGIN_DAEMON_URL"] = f"http://host.docker.internal:{SIDE_PORTS['api->daemon']}"
        env["PLUGIN_DIFY_INNER_API_URL"] = f"http://host.docker.internal:{SIDE_PORTS['daemon->api']}"
    files = ["-f", "docker-compose.yaml"] + (["-f", str(SIDES_OVERRIDE)] if args.action == "up" else [])
    subprocess.run(["docker", "compose", *files, "up", "-d", "--no-deps", *DIFY_ROUTED], cwd=DIFY_DOCKER, env=env, check=True)
    for _ in range(120):  # the worker has no healthcheck, so `--wait` cannot be used; wait for the api
        state = subprocess.run(["docker", "inspect", "-f", "{{.State.Health.Status}}", "docker-api-1"],
                               capture_output=True, text=True).stdout.strip()
        if state == "healthy":
            break
        time.sleep(2)
    else:
        raise SystemExit("docker-api-1 did not become healthy")
    if args.action == "down":
        subprocess.run(["docker", "rm", "-f", BRIDGE["name"]], capture_output=True)
        print("Dify's api, worker, plugin_daemon and ssrf_proxy use their own configuration again; bridge removed")
    else:
        print(f"Dify's api and worker call the daemon via :{SIDE_PORTS['api->daemon']} and the sandbox via :{SIDE_PORTS['api->sandbox']}, "
              f"the daemon calls the inner API via :{SIDE_PORTS['daemon->api']}; start the recorder (`parity up recorder`) before using Dify")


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
        _driver(args.script)["run"](client, ctx)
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


def cmd_sdk_check(args):
    """Drive the target's Service API with sdks/nodejs-client (MIT) and keep one JSON line per SDK call;
    with --compare, diff two such outputs (Dify vs HCC-BE)."""
    import re
    import shutil
    import subprocess

    if args.compare:
        def lines(path):  # app names carry the run's nonce
            return [re.sub(r"\bn[0-9a-f]{10}\b", "<nonce>", line) for line in Path(path).read_text().splitlines()]

        left, right = (lines(p) for p in args.compare)
        bad = [(a, b) for a, b in zip(left, right, strict=False) if a != b]
        for a, b in bad:
            print(f"- {a}\n+ {b}")
        note = "" if len(left) == len(right) else " (line counts differ)"
        print(f"{len(left) - len(bad)}/{len(left)} SDK calls answer the same{note}")
        return 1 if bad or len(left) != len(right) else 0
    work = config.STATE / "sdk-check"
    sdk = work / "sdk"
    shutil.rmtree(sdk, ignore_errors=True)
    shutil.copytree(ROOT.parents[1] / "dify" / "sdks" / "nodejs-client" / "src", sdk / "src")
    for path in (sdk / "src").rglob("*.ts"):
        if path.name.endswith(".test.ts"):
            path.unlink()
            continue  # the SDK's own unit tests run separately; Node runs the sources as TypeScript
        path.write_text(re.sub(r"from '(\.\.?/[^']+)'", r"from '\1.ts'", path.read_text()))
    shutil.copy(ROOT / "sdk-check" / "calls.mts", work / "calls.mts")
    ctx = _context()
    client = FlowClient(args.target)
    driver = _driver("u-service-api")
    apps: list[str] = []
    try:
        client.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
        setup = driver["setup_apps"](client, ctx, apps)
        keys = {name: setup[name][1]["Authorization"][7:] for name in ("chat", "completion", "workflow")}
        conf = work / "config.json"
        conf.write_text(json.dumps({"base": f"{args.target.rstrip('/')}/v1", "user": f"parity-sdk-{ctx.nonce}",
                                    **{f"{k}_key": v for k, v in keys.items()}}))
        conf.chmod(0o600)
        out = subprocess.run(["node", str(work / "calls.mts"), str(conf)], cwd=work, capture_output=True, text=True, timeout=600)
        conf.unlink()
        if out.returncode != 0:
            print(out.stderr[-2000:])
            return 1
        target = work / f"{args.label}.jsonl"
        target.write_text(out.stdout)
        lines = out.stdout.splitlines()
        failed = [line for line in lines if '"ok":false' in line]
        print(f"{len(lines)} SDK calls, {len(failed)} answered an error -> {target}")
        return 0
    finally:
        for app in apps:
            client.delete(f"/console/api/apps/{app}", expect=None)
        client.close()


def cmd_replay(args):
    flows = FLOWS if args.flow == "all" else args.flow.split(",")
    if args.mark_phase:
        args._collected = []
        code = _replay(args, flows)
        mark_matrix(args.mark_phase, args._collected)
        return code
    return _replay(args, flows)


SIDE_SERVICES = {"daemon->api": "", "plugin->api": "", "agent->api": "", "api->agent": "[agent-backend] ",
                 "sandbox->agent": "[agent-backend] ", "agent->sandbox": "[agent-sandbox] ",
                 # direct calls of a service probe (paritylib/services.py)
                 "probe->sandbox": "[agent-sandbox] ", "probe->agent": "[agent-backend] "}


def mark_matrix(phase: str, collected):
    """Set `status` of the phase's http rows from replay results: parity-pass when every replayed
    exchange of the route passed, parity-fail when one failed. Rows without exchanges keep theirs."""
    import csv

    from .routes import RouteIndex

    path = ROOT / "matrix.csv"
    with open(path) as fh:
        rows = list(csv.DictReader(fh))
    fields = list(rows[0].keys())
    index = RouteIndex((r["id"], r["method"], r["path"]) for r in rows if r["surface"] == "http")
    verdicts: dict[str, list[bool]] = {}
    for _flow, results in collected:
        for result in results:
            key = index.match(result.method, result.path)
            if key:
                verdicts.setdefault(key, []).append(result.ok)
            # Routes only the plugin daemon or a plugin calls (inner API, plugin uploads) are judged by
            # their side exchanges: each recorded call must have come back the same.
            # The same holds for the calls between the backend, its agent backend and the agent sandbox (each side of
            # that protocol is a row of the matrix, prefixed with the service that serves it).
            for direction, method, side_path, ok in getattr(result, "sides", []):
                prefix = SIDE_SERVICES.get(direction)
                if prefix is not None and (side_key := index.match(method, prefix + side_path)):
                    verdicts.setdefault(side_key, []).append(ok)
    changed, untouched = 0, []
    for row in rows:
        # an out-of-scope row stays so whatever a flow probed of it (KnowledgeFS routes of the file scan module)
        if row["phase"] != phase or row["surface"] != "http" or row["status"] == "out-of-scope":
            continue
        seen = verdicts.get(row["id"])
        if not seen:
            untouched.append(f"{row['method']} {row['path']}")
            continue
        status = "parity-pass" if all(seen) else "parity-fail"
        changed += row["status"] != status
        row["status"] = status
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    passed = sum(1 for r in rows if r["phase"] == phase and r["surface"] == "http" and r["status"] == "parity-pass")
    total = sum(1 for r in rows if r["phase"] == phase and r["surface"] == "http")
    print(f"matrix: phase {phase} http rows parity-pass {passed}/{total} ({changed} changed); without replayed exchanges: {len(untouched)}")
    for item in untouched:
        print(f"  - {item}")


def _replay(args, flows):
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
        collected = getattr(args, "_collected", None)
        for index, fixture in enumerate(recordings):
            if index and args.pause:
                # Routes that send mail allow one call a minute per account; recordings replayed
                # back to back would hit that limit (flow e-foundation needs --pause 65).
                print(f"  waiting {args.pause:.0f} s before {fixture.name}", flush=True)
                time.sleep(args.pause)
            routes = dict(item.split("=", 1) for item in args.route)
            rewrites = dict(item.split("=", 1) for item in args.rewrite)
            results = Replayer(args.target, fixture, poll_timeout=args.poll_timeout, recorder=args.recorder, routes=routes,
                               host=args.host, state_profile=args.state_profile, rewrites=rewrites).run()
            ok = sum(r.ok for r in results)
            print(f"{flow}/{fixture.name}: {ok}/{len(results)} exchanges pass")
            failed |= ok != len(results)
            runs.append((fixture, results))
            if collected is not None:
                collected.append((flow, results))
        print(f"  report: {write_report(flow, args.target, runs)}")
    return 1 if failed else 0


def cmd_crosscheck(args):
    """Compare two recordings of a flow with each other after normalisation (responses and state
    records, polls excluded): a difference means the flow is not deterministic on the recorded side."""
    from . import normalize
    from . import state as state_mod

    failed = 0
    for flow in args.flow.split(","):
        rules = normalize.load_rules(flow)
        recordings = fixtures.list_recordings(flow)
        if len(recordings) < 2:
            print(f"{flow}: needs two recordings")
            failed += 1
            continue
        loaded = []
        for path in recordings[:2]:
            meta, steps, _ = fixtures.read_records(path)
            loaded.append((normalize.Canon(rules, {meta.get("run_nonce", ""): "<nonce>"}),
                           [r for r in steps if r.get("type") in ("exchange", "state") and not r.get("poll")]))
        (ca, ra), (cb, rb) = loaded
        differences = []
        if len(ra) != len(rb):
            differences.append(("records", len(ra), len(rb)))
        for x, y in zip(ra, rb, strict=False):
            if x.get("type") == "state":
                found = normalize.diff(normalize.normalize_body({"kind": "json", "value": state_mod.canonical(x["snapshot"])}, ca, rules),
                                       normalize.normalize_body({"kind": "json", "value": state_mod.canonical(y["snapshot"])}, cb, rules))
                where = f"STATE {x.get('label')}"
            else:
                req = x["request"]
                request_rules = normalize.for_request(rules, req["method"], req["path"], x.get("step", ""))
                found = normalize.diff(normalize.normalize_response(x["response"], ca, request_rules),
                                       normalize.normalize_response(y["response"], cb, request_rules))
                where = f"#{x['seq']} {req['method']} {req['path']}"
            differences += [(where, rec, act) for _, rec, act in found[:3]]
        print(f"{flow}: {len(ra)} records, {len(differences)} differences between {recordings[0].name} and {recordings[1].name}")
        for item in differences[:10]:
            print(f"  {item}")
        failed += bool(differences)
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
        sources = sorted({r.get("document_name", "") for r in (data.get("metadata") or {}).get("retriever_resources") or []})
        print(f"{index}. {'PASS' if ok else 'FAIL'} [{resp.status_code}] {question}\n   sources: {sources}")
    stats = httpx.get(f"http://127.0.0.1:{PROXY_PORT}/__proxy__/stats").json()
    print(f"RESULT: {passed}/{len(cases)}; proxy hits={stats['hits']} misses={stats['misses']} upstream_calls={stats['upstream_calls']}")
    return 0 if stats["misses"] == 0 and stats["upstream_calls"] == 0 else 1


# ---------------------------------------------------------------- browser UI flows (Phase 10 step 0)


def web_flows() -> list[str]:
    return sorted(p.stem for p in DRIVERS.glob("web-*.py"))


def cmd_baseline(args):
    from . import difybaseline

    if args.action == "save":
        difybaseline.save(args.name)
    else:
        difybaseline.restore(args.name, empty=args.name == "empty")


def _api_env() -> list[str]:
    return subprocess.run(["docker", "inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", "docker-api-1"],
                          capture_output=True, text=True).stdout.splitlines()


def _sides_up() -> bool:
    env = _api_env()
    return "MAIL_TYPE=smtp" in env and "ENABLE_EMAIL_CODE_LOGIN=true" in env


def _record_web(flow: str, recording: str, headed: bool, shots: bool, restore: bool) -> Path:
    from playwright.sync_api import sync_playwright

    from . import difybaseline, webdriver

    module = _driver(flow)
    # Every web flow is recorded in one Dify configuration: `PARITY_ENABLE_EMAIL_CODE_LOGIN=true parity sides up`
    # (mail to the fake SMTP server, sign-in with a mailed code, the SSRF proxy may reach the harness's fake
    # services, built-in templates) with fake-http running.
    if not _sides_up():
        raise FlowError("web flows are recorded with `PARITY_ENABLE_EMAIL_CODE_LOGIN=true parity sides up` "
                        "(Dify's api lacks MAIL_TYPE=smtp or ENABLE_EMAIL_CODE_LOGIN=true)")
    if httpx.get(f"http://localhost:{FAKE_HTTP_PORT}/json", timeout=5).status_code != 200:
        raise FlowError("fake-http is not running (parity up fake-http)")
    if restore:
        difybaseline.restore(module.get("BASELINE", "web"), empty=module.get("BASELINE") == "empty")
    control = httpx.Client(base_url=f"http://localhost:{RECORDER_PORT}", timeout=60)
    print(f"recording {flow}/{recording}", flush=True)
    clock = module.get("CLOCK", webdriver.CLOCK)
    resp = control.post("/__parity__/begin", json={"flow": flow, "recording": recording, "run_nonce": "",
                                                    "meta": {"clock": clock, "baseline": module.get("BASELINE", "web"), "sides": True,
                                                             # the web apps' public address (human input form links)
                                                             "app_web_url": next((e.split("=", 1)[1] for e in _api_env()
                                                                                  if e.startswith("APP_WEB_URL=")), "")}})
    if resp.json().get("result") != "recording":
        raise FlowError("recorder is not running (parity up recorder)")
    ok = False
    try:
        with sync_playwright() as pw:
            browser, context = webdriver.launch(pw, headed=headed, clock=clock)
            page = context.new_page()
            w = webdriver.WebFlow(context, page, flow, recording, config.load_secrets(), config.load_state(), shots)
            if module.get("SOCKETS"):
                w.record_sockets()  # the socket.io frames are part of this flow's contract (web-canvas-comments)
            try:
                module["run"](w, _context())
                w.settle()
                ok = True
            except Exception:
                failed = config.STATE / "web-failures"
                failed.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(Exception):
                    w.page.screenshot(path=str(failed / f"{flow}-{recording}.png"), full_page=True)
                    (failed / f"{flow}-{recording}.aria.txt").write_text(w.page.locator("body").aria_snapshot())
                print(f"flow failed at step '{w.step_name}' (url {w.page.url}); page saved in {failed}", flush=True)
                raise
            finally:
                browser.close()
    finally:
        saved = control.post("/__parity__/end").json()
        path = Path(saved.get("path", ""))
        frames = w.frames if "w" in locals() else []
        if frames and path.name:
            # the page's socket.io frames (realtime collaboration), next to the request fixture
            sockets = path.parent / path.name.replace(".jsonl.gz", ".sockets.json")
            sockets.write_text(json.dumps(frames, ensure_ascii=False, indent=0))
            if not ok:
                sockets.replace(sockets.with_suffix(".json.failed"))
        if not ok and path.exists():
            path.replace(path.with_suffix(".gz.failed"))
    print(f"saved {saved.get('exchanges')} requests -> {path}", flush=True)
    return path


def cmd_web_record(args):
    flows = web_flows() if args.flow == "all" else args.flow.split(",")
    failed = []
    for flow in flows:
        recordings = ["rec-1", "rec-2"] if args.recording == "both" else [args.recording]
        try:
            for recording in recordings:
                _record_web(flow, recording, args.headed, shots=args.shots or (recording == "rec-1" and not args.no_shots),
                            restore=not args.no_restore)
        except Exception as exc:  # noqa: BLE001 - keep recording the other flows
            print(f"FAILED {flow}: {exc}", flush=True)
            failed.append(flow)
            continue
        if args.recording == "both" and cmd_web_check(argparse.Namespace(flow=flow, actual=None, show=False)):
            failed.append(flow)
    if failed:
        print(f"failed: {', '.join(failed)}")
        return 1
    return 0


def cmd_web_check(args):
    """rec-1 against rec-2 of each flow (both recordings must agree), or rec-1 against --actual (HCC-FE run)."""
    from . import webshape

    worst = 0
    flows = web_flows() if args.flow == "all" else args.flow.split(",")
    for flow in flows:
        expected_path = fixtures.fixture_path(flow, "rec-1")
        actual_path = Path(args.actual) if args.actual else fixtures.fixture_path(flow, "rec-2")
        if not expected_path.exists() or not actual_path.exists():
            print(f"{flow}: MISSING {expected_path if not expected_path.exists() else actual_path}")
            worst = 1
            continue
        expected = _web_records(expected_path)
        actual = _web_records(actual_path)
        diffs = webshape.compare(expected, actual, flow)
        frames_expected = expected_path.parent / expected_path.name.replace(".jsonl.gz", ".sockets.json")
        frames_actual = (Path(args.actual_sockets) if getattr(args, "actual_sockets", None)
                         else actual_path.parent / actual_path.name.replace(".jsonl.gz", ".sockets.json"))
        if frames_expected.exists():
            from . import webframes

            if not frames_actual.exists():
                diffs.append(f"socket frames missing: {frames_actual}")
            else:
                diffs += webframes.compare(json.loads(frames_expected.read_text()), json.loads(frames_actual.read_text()))
        total = sum(1 for r in expected if r.get("type") == "request")
        print(f"{flow}: {'PASS' if not diffs else 'FAIL'} ({total} requests, {len(diffs)} differences)")
        for line in diffs[:60]:
            print(f"    {line}")
        if diffs:
            worst = 1
    return worst


def _web_records(path: Path) -> list[dict]:
    import gzip

    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def cmd_web_show(args):
    from . import webshape

    path = fixtures.fixture_path(args.flow, args.recording)
    if getattr(args, "sockets", False):
        from . import webframes

        print(webframes.describe(json.loads(path.parent.joinpath(path.name.replace(".jsonl.gz", ".sockets.json")).read_text())))
        return
    records = _web_records(path)
    print(webshape.markdown_rows(records, args.flow) if args.markdown else webshape.describe(records, args.flow))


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


# Tables whose rows a replay target needs before it can answer like Dify did at record time. The
# target (HCC-BE) has the same schema, so rows are copied table to table (data only, no code).
STATE_TABLES = [
    "accounts", "account_integrates", "tenants", "tenant_account_joins", "dify_setups", "api_tokens",
    "dataset_api_token_bindings", "upload_files", "tags", "tag_bindings", "personal_access_tokens",
    "personal_access_token_resources", "personal_access_token_workspaces", "resource_access_tokens",
    "resource_access_tokens_relation", "invitation_codes", "whitelists", "operation_logs",
    "account_step_by_step_tour_states", "apps", "datasets",
    # Phase 3: plugin settings and model provider configuration of each workspace
    "account_plugin_permissions", "tenant_plugin_auto_upgrade_strategies", "providers", "provider_models", "provider_credentials",
    "provider_model_credentials", "provider_model_settings", "load_balancing_model_configs", "tenant_default_models",
    "tenant_preferred_model_providers", "provider_orders", "tenant_credit_pools",
    # Phase 5: the workflows, web app and model configuration of the apps flows export (the proxy chatflow)
    "workflows", "workflow_version_counters", "sites", "app_model_configs", "app_dataset_joins",
    # the content of the knowledge bases the proxy chatflow retrieves from (flow c, offline-check)
    "documents", "document_segments", "child_chunks", "dataset_process_rules", "dataset_keyword_tables",
    "dataset_metadatas", "dataset_metadata_bindings", "dataset_permissions", "segment_attachment_bindings",
]
# Stored files the replay target needs: uploads, and each workspace's private key (credentials are
# encrypted with the workspace key pair, whose public half is a column of `tenants`).
STATE_FILE_PREFIXES = ["upload_files", "privkeys"]
STATE_DUMP = config.STATE / "seed" / "dify-data.sql"
STATE_VECTORS = config.STATE / "seed" / "dify-weaviate.jsonl.gz"  # Weaviate classes of those datasets (see vectors.py)


def cmd_export_state(args):
    """Dump the rows of STATE_TABLES from Dify (data only). The file holds account data, so it stays
    in .state/ (git-ignored, mode 600)."""
    tables = " ".join(f"-t public.{t}" for t in STATE_TABLES)
    dump = subprocess.run(["docker", "exec", args.container, "sh", "-c",
                           f'pg_dump -U "$POSTGRES_USER" --data-only --no-owner --no-privileges {tables} {args.database}'],
                          check=True, capture_output=True, text=True).stdout
    text = "\n".join(line for line in dump.splitlines() if not line.startswith(("\\restrict", "\\unrestrict"))) + "\n"
    STATE_DUMP.parent.mkdir(parents=True, exist_ok=True)
    STATE_DUMP.write_text(text)
    STATE_DUMP.chmod(0o600)
    print(f"wrote {STATE_DUMP} ({text.count('COPY public.')} tables)")
    counts = vectors.export(state.PROFILES["dify"], STATE_VECTORS)
    STATE_VECTORS.chmod(0o600)
    print(f"wrote {STATE_VECTORS} ({len(counts)} classes, {sum(counts.values())} objects)")
    return 0


def cmd_schema_diff(args):
    """Dump the target's schema and compare it with schema/dify-<tag>.sql (see schemadiff.py)."""
    from datetime import datetime

    from . import schemadiff

    dump = subprocess.run(["docker", "exec", args.container, "sh", "-c",
                           'pg_dump -U "$POSTGRES_USER" --schema-only --no-owner --no-privileges --no-comments "$POSTGRES_DB"'],
                          check=True, capture_output=True, text=True).stdout
    reference = schemadiff.parse((ROOT / "schema" / f"dify-{config.DIFY_TAG}.sql").read_text())
    diffs, compared, framework = schemadiff.compare(reference, schemadiff.parse(dump))
    explained, unexplained = schemadiff.explain(diffs)
    config.REPORTS.mkdir(parents=True, exist_ok=True)
    report = config.REPORTS / f"parity-{datetime.now().strftime('%y%m%d-%H%M')}-schema-diff.md"
    schemadiff.write_report(report, compared, framework, explained, unexplained)
    print(f"{len(compared)} tables compared: {len(unexplained)} unexplained, {len(explained)} explained differences")
    for diff in unexplained[:40]:
        print(f"  {diff['table']} {diff['kind']} {diff['item']}: Dify {diff['expected']!r} / target {diff['actual']!r}")
    print(f"  report: {report}")
    return 1 if unexplained else 0


# Accounts whose console password a replay needs: (email secret, password secret).
REPLAY_ACCOUNTS = [("console_email", "console_password"), ("tenant_b_email", "tenant_b_password")]


def cmd_import_state(args):
    """Load the rows saved by export-state into a target database (same schema), then set the
    replay accounts' passwords with the target's own command (password hashes are not portable:
    the target hashes passwords its own way)."""
    if not STATE_DUMP.exists():
        raise SystemExit(f"no {STATE_DUMP}; run `parity export-state` while Dify is up")
    tables = ", ".join(f"public.{t}" for t in STATE_TABLES)
    script = f"BEGIN;\nTRUNCATE {tables} CASCADE;\n{STATE_DUMP.read_text()}\nCOMMIT;\n"
    subprocess.run(["docker", "exec", "-i", args.container, "sh", "-c", 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
                   input=script, text=True, check=True, stdout=subprocess.DEVNULL)
    print(f"loaded {len(STATE_TABLES)} tables into {args.container}")
    if STATE_VECTORS.exists():
        counts = vectors.load(state.PROFILES[args.state_profile], STATE_VECTORS)
        print(f"loaded {len(counts)} Weaviate classes ({sum(counts.values())} objects)")
    secrets_ = config.load_secrets()
    for email_key, password_key in REPLAY_ACCOUNTS:
        if email_key not in secrets_ or password_key not in secrets_:
            print(f"  skip {email_key}: not in secrets")
            continue
        command = args.set_password_cmd.format(email=secrets_[email_key])
        subprocess.run(command, shell=True, input=secrets_[password_key] + "\n", text=True, check=True, cwd=args.target_dir)
    if args.files_from:
        for prefix in STATE_FILE_PREFIXES:
            subprocess.run(args.import_files_cmd.format(directory=args.files_from) + f" --prefix {prefix}", shell=True, check=True,
                           cwd=args.target_dir)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="parity")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("up", help="start model-proxy (8091), recorder (8090), external-kb (8092), fake-http (8093), fake-mcp (8094), fake-smtp (8025/8095) in the background")
    p.add_argument("services", nargs="*", help="model-proxy, recorder, external-kb, fake-http, fake-mcp, fake-smtp (default: all)")
    p.add_argument("--mode", default="record", choices=["record", "replay", "passthrough"])
    p.add_argument("--upstream", default="https://openrouter.ai/api/v1")
    p.set_defaults(func=cmd_up)
    p.add_argument("--profile", default="dify", choices=list(PROFILES), help="recorder: forward to Dify (default) or HCC-BE")
    p.add_argument("--no-sides", dest="sides", action="store_false", help="recorder: client port only")
    p = sub.add_parser("fakes", help="start (up) or remove (down) the TLS/gRPC entry points of fake providers (parity-fakes)")
    p.add_argument("action", choices=["up", "down"])
    p.set_defaults(func=cmd_fakes)
    p = sub.add_parser("sides", help="route Dify's backend <-> plugin daemon traffic through the recorder (up) or back (down)")
    p.add_argument("action", choices=["up", "down"])
    p.set_defaults(func=cmd_sides)
    p = sub.add_parser("down", help="stop background services started by `parity up`")
    p.add_argument("services", nargs="*")
    p.set_defaults(func=cmd_down)
    p = sub.add_parser("proxy-mode", help="switch model-proxy mode at runtime")
    p.add_argument("mode", choices=["record", "replay", "passthrough"])
    p.set_defaults(func=cmd_proxy_mode)

    p = sub.add_parser("setup", help="create the proxy-backed KB and app clones in Dify (idempotent)")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_setup, script="setup-proxy-clones")
    p = sub.add_parser("setup-isolation", help="create workspace B (owner, app, dataset) in Dify for the isolation flow (idempotent)")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_setup, script="setup-isolation")
    p = sub.add_parser("sdk-check", help="call the target's Service API through sdks/nodejs-client and keep the results")
    p.add_argument("--target", default="http://localhost")
    p.add_argument("--label", default="dify")
    p.add_argument("--compare", nargs=2, metavar=("A", "B"), help="compare two sdk-check outputs instead")
    p.set_defaults(func=cmd_sdk_check)
    p = sub.add_parser("reseal-credentials", help="re-enter workspace A's model-proxy credentials on the target (after import-state)")
    p.add_argument("--target", default="http://localhost:8000")
    p.set_defaults(func=cmd_setup, script="reseal-credentials")
    p = sub.add_parser("reset-plugins", help="remove plugins, models and credentials from workspace B (start state of flows h, i, j)")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_setup, script="reset-plugins")
    p = sub.add_parser("seed-daemon", help="install workspace A's plugins on a fresh plugin daemon (as Dify's daemon has them)")
    p.add_argument("--target", default="http://localhost:8000")
    p.set_defaults(func=cmd_setup, script="seed-daemon")
    p = sub.add_parser("record", help="run a flow through the recorder and save a fixture")
    p.add_argument("flow", choices=[*FLOWS, *EXTRA_FLOWS, "all"])
    p.add_argument("--recording", default="rec-1")
    p.add_argument("--via", default=f"http://localhost:{RECORDER_PORT}")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("replay", help="replay fixtures against a target and write a report")
    p.add_argument("flow", help="a flow, several separated by commas, or all")
    p.add_argument("--target", default="http://localhost")
    p.add_argument("--recording", default="all")
    p.add_argument("--mark-phase", default="", help="after replaying, set matrix.csv status for this phase's http rows")
    p.add_argument("--poll-timeout", type=float, default=600, help="seconds a poll step may wait for the recorded final state")
    p.add_argument("--pause", type=float, default=0, help="seconds to wait between two recordings of one flow (mail rate limits)")
    p.add_argument("--recorder", default=f"http://localhost:{RECORDER_PORT}",
                   help="recorder whose side ports sit between the target and its plugin daemon (fixtures with side traffic)")
    p.add_argument("--host", default=None, help="Host header for the target (localhost: as Dify behind its nginx)")
    p.add_argument("--rewrite", action="append", default=[], metavar="RECORDED=ACTUAL",
                   help="send ACTUAL where the recording has RECORDED and compare it as RECORDED (an address only Dify's "
                        "containers resolve, e.g. host.docker.internal:8092=localhost:8092)")
    p.add_argument("--state-profile", default=None, choices=["dify", "hcc"],
                   help="where state checks read the target's tables and Weaviate (default: hcc for :8000 targets, else dify)")
    p.add_argument("--route", action="append", default=[], metavar="PREFIX=URL",
                   help="send paths starting with PREFIX to URL instead of the target (/e/=http://localhost:5013: plugin endpoints)")
    p.set_defaults(func=cmd_replay)
    p = sub.add_parser("crosscheck", help="compare the two recordings of a flow with each other (determinism of the recorded side)")
    p.add_argument("flow", help="a flow or several separated by commas")
    p.set_defaults(func=cmd_crosscheck)
    p = sub.add_parser("offline-check", help="8 acceptance questions with model-proxy in replay mode")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_offline_check)

    p = sub.add_parser("baseline", help="save or restore a data baseline of the running Dify "
                                        "(databases, Weaviate, storage, plugin and agent volumes)")
    p.add_argument("action", choices=["save", "restore"])
    p.add_argument("name", nargs="?", default="web", help="baseline name (default web); restore empty = a new installation")
    p.set_defaults(func=cmd_baseline)
    p = sub.add_parser("web-record", help="record browser UI flows (drivers/web-*.py) with Playwright through the recorder")
    p.add_argument("flow", help="a web-* flow, several separated by commas, or all")
    p.add_argument("--recording", default="both", help="rec-1, rec-2 or both (then compared, as the plan requires)")
    p.add_argument("--headed", action="store_true", help="show the browser")
    p.add_argument("--shots", action="store_true", help="take spec screenshots in every recording (default: rec-1 only)")
    p.add_argument("--no-shots", action="store_true", help="take no screenshots")
    p.add_argument("--no-restore", action="store_true", help="do not restore the Dify baseline first")
    p.set_defaults(func=cmd_web_record)
    p = sub.add_parser("web-check", help="compare the request sequences of a web flow: rec-1 vs rec-2, or rec-1 vs --actual")
    p.add_argument("flow", help="a web-* flow, several separated by commas, or all")
    p.add_argument("--actual", default=None, help="request shapes captured from HCC-FE (JSON lines, same format)")
    p.add_argument("--actual-sockets", default=None,
                   help="socket.io frame shapes captured from HCC-FE (JSON list like <recording>.sockets.json)")
    p.set_defaults(func=cmd_web_check)
    p = sub.add_parser("web-show", help="list the steps and request shapes of a web flow recording")
    p.add_argument("flow")
    p.add_argument("--recording", default="rec-1")
    p.add_argument("--markdown", action="store_true", help="table rows for the spec (step, empty action, requests)")
    p.add_argument("--sockets", action="store_true", help="the socket.io frames of the recording instead of the requests")
    p.set_defaults(func=cmd_web_show)

    p = sub.add_parser("inventory", help="regenerate routes.csv, features.csv and matrix.csv")
    p.set_defaults(func=cmd_inventory)
    p = sub.add_parser("schema", help="dump the Dify schema (or --check it is unchanged)")
    p.add_argument("--container", default="docker-db_postgres-1")
    p.add_argument("--database", default="dify")
    p.add_argument("--check", action="store_true")
    p.set_defaults(func=cmd_schema)

    p = sub.add_parser("schema-diff", help="compare a target database schema with the Dify schema")
    p.add_argument("--container", default="hcc-dev-postgres-1")
    p.set_defaults(func=cmd_schema_diff)
    p = sub.add_parser("import-state", help="load exported Dify rows into a replay target and set replay passwords")
    p.add_argument("--container", default="hcc-dev-postgres-1")
    p.add_argument("--target-dir", default=str(ROOT.parent), help="directory the target's commands run in (HCC-BE)")
    p.add_argument("--set-password-cmd", default="HCC_ENV_FILE=local-dev.vars uv run python manage.py set_account_password --email '{email}'")
    p.add_argument("--files-from", default=str(ROOT.parents[1] / "dify" / "docker" / "volumes" / "app" / "storage"),
                   help="Dify storage directory whose upload_files/ are copied to the target ('' to skip)")
    p.add_argument("--import-files-cmd", default="HCC_ENV_FILE=local-dev.vars uv run python manage.py import_files '{directory}'")
    p.add_argument("--state-profile", default="hcc", choices=["hcc"], help="Weaviate the exported dataset classes are loaded into")
    p.set_defaults(func=cmd_import_state)
    p = sub.add_parser("export-state", help="dump the Phase 2+ table rows from Dify for seeding a replay target")
    p.add_argument("--container", default="docker-db_postgres-1")
    p.add_argument("--database", default="dify")
    p.set_defaults(func=cmd_export_state)

    args = ap.parse_args(argv)
    try:
        return args.func(args) or 0
    except FlowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
