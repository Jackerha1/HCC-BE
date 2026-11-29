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
FLOWS = ["a-auth-workspace", "b-knowledge-gplx", "c-chatflow", "d-dsl-export-import", "e-foundation", "f-isolation"]
EXTRA_FLOWS = ["z-smoke-public", "g-root-endpoints"]  # not part of `all`: checks the harness itself without credentials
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


def cmd_replay(args):
    flows = FLOWS if args.flow == "all" else args.flow.split(",")
    if args.mark_phase:
        args._collected = []
        code = _replay(args, flows)
        mark_matrix(args.mark_phase, args._collected)
        return code
    return _replay(args, flows)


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
    changed, untouched = 0, []
    for row in rows:
        if row["phase"] != phase or row["surface"] != "http":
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
            results = Replayer(args.target, fixture, poll_timeout=args.poll_timeout).run()
            ok = sum(r.ok for r in results)
            print(f"{flow}/{fixture.name}: {ok}/{len(results)} exchanges pass")
            failed |= ok != len(results)
            runs.append((fixture, results))
            if collected is not None:
                collected.append((flow, results))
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


# Tables whose rows a replay target needs before it can answer like Dify did at record time. The
# target (HCC-BE) has the same schema, so rows are copied table to table (data only, no code).
STATE_TABLES = [
    "accounts", "account_integrates", "tenants", "tenant_account_joins", "dify_setups", "api_tokens",
    "dataset_api_token_bindings", "upload_files", "tags", "tag_bindings", "personal_access_tokens",
    "personal_access_token_resources", "personal_access_token_workspaces", "resource_access_tokens",
    "resource_access_tokens_relation", "invitation_codes", "whitelists", "operation_logs",
    "account_step_by_step_tour_states", "apps", "datasets",
]
STATE_DUMP = config.STATE / "seed" / "dify-data.sql"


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
    secrets_ = config.load_secrets()
    for email_key, password_key in REPLAY_ACCOUNTS:
        if email_key not in secrets_ or password_key not in secrets_:
            print(f"  skip {email_key}: not in secrets")
            continue
        command = args.set_password_cmd.format(email=secrets_[email_key])
        subprocess.run(command, shell=True, input=secrets_[password_key] + "\n", text=True, check=True, cwd=args.target_dir)
    if args.files_from:
        subprocess.run(args.import_files_cmd.format(directory=args.files_from), shell=True, check=True, cwd=args.target_dir)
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
    p.set_defaults(func=cmd_setup, script="setup-proxy-clones")
    p = sub.add_parser("setup-isolation", help="create workspace B (owner, app, dataset) in Dify for the isolation flow (idempotent)")
    p.add_argument("--target", default="http://localhost")
    p.set_defaults(func=cmd_setup, script="setup-isolation")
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
