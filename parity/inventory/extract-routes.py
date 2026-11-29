"""Build routes.csv: every HTTP route of the Dify baseline, metadata only.

Sources (all at the pinned baseline tag):
  1. runtime  - Flask url_map of the running `dify-api` container (ground truth for what is served);
  2. static   - an AST scan of route decorators in api/controllers (catches routes that exist in
                source but are not registered under the current configuration);
  3. agent    - FastAPI routes of the running `dify-agent-backend` container;
  4. sandbox  - `mux.HandleFunc("METHOD /path")` lines in dify-agent-runtime (Go).

Usage:
  uv run python inventory/extract-routes.py --dify-repo ../../dify --tag 1.20.0
Writes inventory/routes.csv and inventory/routes-crosscheck.md. Only method, path, surface,
group, handler name and file:line leave the Dify tree; no function bodies are read out.
"""

import argparse
import ast
import csv
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

# URL prefix -> surface name. Longest prefix wins.
SURFACES = [
    ("/console/api", "console"),
    ("/inner/api", "inner"),
    ("/openapi/v1", "openapi"),
    ("/callbacks", "callback"),
    ("/triggers", "trigger"),
    ("/files", "files"),
    ("/mcp", "mcp"),
    ("/api", "web"),
    ("/v1", "service"),
]
DOC_SUFFIXES = ("/openapi.json", "/swagger-ui.html", "/docs", "/redoc", "/docs/oauth2-redirect")


def surface_of(path: str) -> str:
    if path.endswith(DOC_SUFFIXES) or path.startswith(("/swaggerui/", "/fastopenapi/", "/static/")):
        return "docs"
    for prefix, name in SURFACES:
        if path == prefix or path.startswith(prefix + "/"):
            return name
    return "system"


def group_of(source_file: str) -> str:
    """controllers/console/app/workflow.py -> console/app/workflow"""
    path = source_file.removeprefix("controllers/").removesuffix(".py")
    return path or "-"


# ---------------------------------------------------------------- runtime


def docker_json(container: str, script: Path, workdir: str, env: dict | None = None):
    target = f"/tmp/{script.name}"
    subprocess.run(["docker", "cp", str(script), f"{container}:{target}"], check=True)
    cmd = ["docker", "exec", "-w", workdir]
    for key, value in (env or {}).items():
        cmd += ["-e", f"{key}={value}"]
    cmd += [container, ".venv/bin/python", target]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


# ---------------------------------------------------------------- static scan


def _str_args(call: ast.Call):
    return [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]


def _kw(call: ast.Call, name: str):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _group_prefixes(controllers: Path):
    """Read Blueprint url_prefix per controller group (controllers/<group>/__init__.py)."""
    prefixes = {}
    for init in controllers.glob("*/__init__.py"):
        for node in ast.walk(ast.parse(init.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Blueprint":
                prefix = _kw(node, "url_prefix")
                if isinstance(prefix, ast.Constant):
                    prefixes[init.parent.name] = prefix.value
    return prefixes


def _local_blueprints(tree):
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") == "Blueprint":
            prefix = _kw(node.value, "url_prefix")
            for target in node.targets:
                if isinstance(target, ast.Name) and isinstance(prefix, ast.Constant):
                    found[target.id] = prefix.value
    return found


def static_routes(api_root: Path):
    controllers = api_root / "controllers"
    group_prefix = _group_prefixes(controllers)
    classes = {}  # (file, class name) -> (methods, base names)
    by_name = {}  # class name -> [files] for cross-file base lookup
    decorated = []  # (file, line, class name, paths, prefix)
    rows = []

    files = sorted(p for p in controllers.rglob("*.py") if "__pycache__" not in p.parts)
    for path in files:
        rel = path.relative_to(api_root).as_posix()
        group = path.relative_to(controllers).parts[0]
        tree = ast.parse(path.read_text())
        local_bp = _local_blueprints(tree)
        prefix = group_prefix.get(group, "")
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                methods = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in HTTP_METHODS}
                bases = [b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases]
                classes[(rel, node.name)] = (methods, bases)
                by_name.setdefault(node.name, []).append(rel)
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "route":
                        owner = getattr(dec.func.value, "id", "")
                        if owner.endswith("_ns"):
                            decorated.append((rel, node.lineno, node.name, _str_args(dec), prefix))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                        continue
                    owner, attr = getattr(dec.func.value, "id", ""), dec.func.attr
                    if owner == "console_router" and attr in HTTP_METHODS:
                        for p in _str_args(dec):
                            rows.append(("static", attr.upper(), "/console/api" + p, rel, node.lineno, node.name))
                    elif owner in ("bp",) and attr in HTTP_METHODS | {"route"}:
                        bp_prefix = local_bp.get(owner, prefix)
                        if attr == "route":
                            methods_node = _kw(dec, "methods")
                            verbs = [e.value for e in getattr(methods_node, "elts", [])] or ["GET"]
                        else:
                            verbs = [attr.upper()]
                        for p in _str_args(dec):
                            for verb in verbs:
                                if verb not in ("HEAD", "OPTIONS"):
                                    rows.append(("static", verb, bp_prefix + p, rel, node.lineno, node.name))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_resource":
                cls = node.args[0].id if node.args and isinstance(node.args[0], ast.Name) else ""
                decorated.append((rel, node.lineno, cls, _str_args(node), prefix))

    def resolve(rel, name, depth=0):
        """HTTP verbs of a class: its own methods plus those of its bases.

        A base is looked up in the same file first, then by name when exactly one file defines it.
        """
        key = (rel, name)
        if key not in classes:
            owners = by_name.get(name, [])
            if len(owners) != 1:
                return set()
            key = (owners[0], name)
        methods, bases = classes[key]
        result = set(methods)
        if depth < 8:
            for base in bases:
                if base and base != name:
                    result |= resolve(key[0], base, depth + 1)
        return result

    for rel, line, cls, paths, prefix in decorated:
        for p in paths:
            for verb in sorted(resolve(rel, cls)):
                rows.append(("static", verb.upper(), prefix + p, rel, line, cls))
    return rows


def sandbox_routes(repo_root: Path):
    rows = []
    pattern = re.compile(r'HandleFunc\("([A-Z]+) (/[^"]*)"')
    for path in sorted((repo_root / "dify-agent-runtime").rglob("*.go")):
        if path.name.endswith("_test.go"):
            continue
        for lineno, text in enumerate(path.read_text().splitlines(), 1):
            m = pattern.search(text)
            if m:
                rows.append((m.group(1), m.group(2), path.relative_to(repo_root).as_posix(), lineno))
    return rows


# ---------------------------------------------------------------- main


def export_tag(repo: Path, tag: str, dest: Path):
    archive = dest / "src.tar"
    subprocess.run(["git", "-C", str(repo), "archive", "-o", str(archive), tag, "api/controllers", "dify-agent-runtime"], check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    return dest


def norm_rule(path: str) -> str:
    """Compare static and runtime paths ignoring converter syntax: <string:id> == <id>."""
    return re.sub(r"<(?:[a-z_]+:)?([^>]+)>", r"<\1>", path).rstrip("/") or "/"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dify-repo", default=str(HERE.parents[2] / "dify"))
    ap.add_argument("--tag", default="1.20.0")
    ap.add_argument("--api-container", default="docker-api-1")
    ap.add_argument("--agent-container", default="docker-agent_backend-1")
    ap.add_argument("--runtime-json", help="reuse a dump from dump-runtime-inventory.py instead of docker exec")
    ap.add_argument("--out", default=str(HERE / "routes.csv"))
    args = ap.parse_args()

    if args.runtime_json:
        runtime = json.loads(Path(args.runtime_json).read_text())
    else:
        runtime = docker_json(args.api_container, HERE / "dump-runtime-inventory.py", "/app/api", {"PYTHONPATH": "/app/api"})
    (HERE / ".runtime-inventory.json").write_text(json.dumps(runtime, ensure_ascii=False))
    agent = docker_json(args.agent_container, HERE / "dump-agent-backend-routes.py", "/app/api")

    with tempfile.TemporaryDirectory() as tmp:
        src = export_tag(Path(args.dify_repo), args.tag, Path(tmp))
        static = static_routes(src / "api")
        sandbox = sandbox_routes(src)

    rows = []
    for r in runtime["routes"]:
        rows.append({
            "surface": surface_of(r["rule"]), "group": group_of(r["file"]) if r["file"].startswith("controllers/") else r["file"].split("site-packages/")[-1],
            "method": r["method"], "path": r["rule"], "source_file": r["file"], "line": r["line"],
            "handler": r["handler"], "registered": "yes",
        })
    for r in agent:
        if r["file"].startswith("fastapi/"):
            surface, group = "agent-backend-docs", "fastapi"
        else:
            surface, group = "agent-backend", r["file"].removesuffix(".py")
        rows.append({"surface": surface, "group": group, "method": r["method"], "path": r["rule"],
                     "source_file": "dify-agent/src/" + r["file"], "line": r["line"], "handler": r["handler"], "registered": "yes"})
    for method, path, rel, line in sandbox:
        rows.append({"surface": "agent-sandbox", "group": rel.removesuffix(".go"), "method": method, "path": path,
                     "source_file": rel, "line": line, "handler": "", "registered": "yes"})

    runtime_keys = {(r["method"], norm_rule(r["path"])) for r in rows if r["surface"] not in ("agent-backend", "agent-backend-docs", "agent-sandbox")}
    static_keys = {}
    for _, method, path, rel, line, handler in static:
        static_keys.setdefault((method, norm_rule(path)), (path, rel, line, handler))

    # Routes declared in source but not served under the current configuration.
    for key, (path, rel, line, handler) in sorted(static_keys.items()):
        if key not in runtime_keys:
            rows.append({"surface": surface_of(path), "group": group_of(rel), "method": key[0], "path": path,
                         "source_file": rel, "line": line, "handler": handler, "registered": "no"})

    rows.sort(key=lambda r: (r["surface"], r["path"], r["method"]))
    fields = ["surface", "group", "method", "path", "source_file", "line", "handler", "registered"]
    with open(args.out, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    controller_runtime = {(r["method"], norm_rule(r["path"])) for r in rows if r["registered"] == "yes" and r["source_file"].startswith("controllers/")}
    only_runtime = sorted(controller_runtime - set(static_keys))
    only_static = sorted(set(static_keys) - runtime_keys)
    report = [
        f"# Route cross-check ({args.tag})",
        "",
        f"- routes.csv rows: {len(rows)} (registered at runtime: {sum(r['registered'] == 'yes' for r in rows)}, source-only: {len(only_static)})",
        f"- Dify API runtime routes: {len(runtime['routes'])}; static decorator routes: {len(static_keys)}",
        f"- Agent backend routes: {len(agent)}; agent sandbox routes: {len(sandbox)}",
        f"- Controller routes the static scan missed: {len(only_runtime)}",
        "",
        "## Served at runtime, not found by the static scan",
        *[f"- `{m} {p}`" for m, p in only_runtime],
        "",
        "## Declared in source, not served under the current configuration (registered=no)",
        *[f"- `{m} {p}` ({static_keys[(m, p)][1]})" for m, p in only_static],
        "",
    ]
    (HERE / "routes-crosscheck.md").write_text("\n".join(report))
    print("\n".join(report[:7]))


if __name__ == "__main__":
    sys.exit(main())
