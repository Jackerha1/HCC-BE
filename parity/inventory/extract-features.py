"""Build features.csv: Dify behaviour that is not an HTTP route, metadata only.

  job     - Celery task declarations (name, queue) and Celery beat entries (schedule, gating flag);
  config  - settings fields of DifyConfig (env var name, declared type and default);
  socket  - socket.io events the server handles and the events it emits.

Usage (after extract-routes.py, which caches the runtime dump):
  uv run python inventory/extract-features.py --dify-repo ../../dify --tag 1.20.0
"""

import argparse
import ast
import csv
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK_DECORATORS = {"shared_task", "task"}


def export_tag(repo: Path, tag: str, dest: Path) -> Path:
    archive = dest / "src.tar"
    subprocess.run(["git", "-C", str(repo), "archive", "-o", str(archive), tag, "api"], check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    return dest / "api"


def _source_files(api: Path):
    skip = {"tests", "__pycache__", ".venv", "migrations"}
    for path in sorted(api.rglob("*.py")):
        if not skip.intersection(path.relative_to(api).parts):
            yield path


def _kw(call: ast.Call, name: str):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _const(node):
    return node.value if isinstance(node, ast.Constant) else (ast.unparse(node) if node is not None else "")


def celery_tasks(api: Path):
    rows = []
    for path in _source_files(api):
        rel = path.relative_to(api).as_posix()
        module = rel.removesuffix(".py").replace("/", ".")
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                call = dec if isinstance(dec, ast.Call) else None
                func = call.func if call else dec
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name not in TASK_DECORATORS:
                    continue
                explicit = _kw(call, "name") if call else None
                task_name = _const(explicit) if explicit is not None else f"{module}.{node.name}"
                queue = _const(_kw(call, "queue")) if call else ""
                rows.append({"surface": "job", "kind": "task", "name": task_name, "detail": f"queue={queue or 'default'}",
                             "source_file": rel, "line": node.lineno})
    return rows


def _enclosing_gates(tree):
    """Map each node to the textual `if` conditions that enclose it."""
    gates = {}

    def visit(node, conds):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If):
                visit_block(child.body, conds + [ast.unparse(child.test)])
                visit_block(child.orelse, conds + [f"not ({ast.unparse(child.test)})"])
            else:
                gates[id(child)] = conds
                visit(child, conds)

    def visit_block(stmts, conds):
        for stmt in stmts:
            gates[id(stmt)] = conds
            if isinstance(stmt, ast.If):
                visit_block(stmt.body, conds + [ast.unparse(stmt.test)])
                visit_block(stmt.orelse, conds + [f"not ({ast.unparse(stmt.test)})"])
            else:
                visit(stmt, conds)

    visit(tree, [])
    return gates


def beat_schedule(api: Path):
    path = api / "extensions" / "ext_celery.py"
    tree = ast.parse(path.read_text())
    gates = _enclosing_gates(tree)
    rows = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)):
            continue
        target = node.targets[0]
        if not (isinstance(target, ast.Subscript) and getattr(target.value, "id", "") == "beat_schedule"):
            continue
        entry = {_const(k): v for k, v in zip(node.value.keys, node.value.values) if k is not None}
        key = target.slice
        rows.append({
            "surface": "job", "kind": "beat",
            "name": _const(key) if isinstance(key, ast.Constant) else ast.unparse(key),
            "detail": f"task={_const(entry.get('task'))}; schedule={ast.unparse(entry['schedule']) if 'schedule' in entry else ''}; "
                      f"when={' and '.join(gates.get(id(node), [])) or 'always'}",
            "source_file": path.relative_to(api).as_posix(), "line": node.lineno,
        })
    return rows


def socket_emits(api: Path):
    rows, seen = [], set()
    for path in _source_files(api):
        text = path.read_text()
        if "socketio" not in text and "sio" not in text:
            continue
        rel = path.relative_to(api).as_posix()
        for node in ast.walk(ast.parse(text)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "emit"):
                continue
            owner = ast.unparse(node.func.value)
            if not owner.endswith(("sio", "_socketio", "socketio")):
                continue
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                event = node.args[0].value
                if (event, rel) not in seen:
                    seen.add((event, rel))
                    rows.append({"surface": "socket", "kind": "emit", "name": event, "detail": "server -> client",
                                 "source_file": rel, "line": node.lineno})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dify-repo", default=str(HERE.parents[2] / "dify"))
    ap.add_argument("--tag", default="1.20.0")
    ap.add_argument("--runtime-json", default=str(HERE / ".runtime-inventory.json"))
    ap.add_argument("--out", default=str(HERE / "features.csv"))
    args = ap.parse_args()
    runtime = json.loads(Path(args.runtime_json).read_text())

    with tempfile.TemporaryDirectory() as tmp:
        api = export_tag(Path(args.dify_repo), args.tag, Path(tmp))
        tasks = celery_tasks(api)
        beats = beat_schedule(api)
        emits = socket_emits(api)

    registered = {t["name"] for t in runtime["celery_tasks"]}
    for row in tasks:
        row["detail"] += f"; registered_in_api_process={'yes' if row['name'] in registered else 'no'}"
    declared = {t["name"] for t in tasks}
    for t in runtime["celery_tasks"]:
        if t["name"] not in declared:
            tasks.append({"surface": "job", "kind": "task", "name": t["name"], "detail": f"queue={t['queue'] or 'default'}; runtime-only",
                          "source_file": t["file"], "line": t["line"]})

    handlers = [{"surface": "socket", "kind": "handle", "name": h["event"], "detail": f"client -> server; namespace={h['namespace']}",
                 "source_file": h["file"], "line": h["line"]} for h in runtime["socket_handlers"]]
    configs = [{"surface": "config", "kind": "setting", "name": c["alias"] or c["name"],
                "detail": f"type={c['type']}; default={c['default']}; class={c['class']}", "source_file": c["file"], "line": c["line"]}
               for c in runtime["config_fields"]]

    rows = sorted(tasks + beats, key=lambda r: (r["kind"], r["name"])) + handlers + emits + sorted(configs, key=lambda r: r["name"])
    with open(args.out, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["surface", "kind", "name", "detail", "source_file", "line"])
        writer.writeheader()
        writer.writerows(rows)
    counts = {}
    for r in rows:
        counts[f"{r['surface']}/{r['kind']}"] = counts.get(f"{r['surface']}/{r['kind']}", 0) + 1
    print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
