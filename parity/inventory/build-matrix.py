"""Build matrix.csv (the parity matrix) from routes.csv + features.csv + phase-map.yaml.

Columns: id, surface, method, path, module, phase, flows, status, remove_later
  surface       http | job | config | socket | web (a browser UI flow of the console, inventory/web-flows.yaml)
  method        HTTP verb, or the kind of a non-HTTP row (task, beat, setting, handle, emit)
  path          URL template, or the task/beat/setting/event name
  flows         recorded flows (fixtures/<flow>/) that exercise the row
  status        not-started | in-progress | parity-pass | parity-fail | untestable | removed
  remove_later  yes when the row belongs to a Phase 13 cut

Re-running keeps the status of existing rows (matched by id) and refreshes `flows` from the
fixtures on disk. Usage: uv run python inventory/build-matrix.py
`--web-only` refreshes only the `web` rows (inventory/web-flows.yaml) and leaves every other row as it is.
"""

import csv
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from paritylib import config, fixtures  # noqa: E402
from paritylib.routes import RouteIndex  # noqa: E402

FIELDS = ["id", "surface", "method", "path", "module", "phase", "flows", "status", "remove_later"]
HTTP_SURFACES_OUTSIDE_API = {"agent-backend", "agent-backend-docs", "agent-sandbox"}


def row_id(surface: str, method: str, path: str, service: str = "") -> str:
    digest = hashlib.sha1(f"{service}|{method}|{path}".encode()).hexdigest()[:10]
    return f"{surface}-{digest}"


def _match(rule: dict, row: dict, module_is_condition: bool = False) -> bool:
    """In `assign` rules `module`/`phase` are outputs; in `remove_later` rules `module` is a condition."""
    if "surface" in rule and rule["surface"] != row["surface_detail"]:
        return False
    if "kind" in rule and rule["kind"] != row["method"]:
        return False
    if "file" in rule and not re.search(rule["file"], row["source_file"]):
        return False
    if "path" in rule and not re.search(rule["path"], row["path"]):
        return False
    if "detail" in rule and not re.search(rule["detail"], row.get("detail", "")):
        return False
    if module_is_condition and "module" in rule and not re.search(rule["module"], row.get("module", "")):
        return False
    return True


def load_rows():
    rows = []
    with open(HERE / "routes.csv") as fh:
        for r in csv.DictReader(fh):
            service = r["surface"] if r["surface"] in HTTP_SURFACES_OUTSIDE_API else "api"
            path = r["path"] if service == "api" else f"[{service}] {r['path']}"
            rows.append({"id": row_id("http", r["method"], r["path"], service), "surface": "http", "surface_detail": r["surface"],
                         "method": r["method"], "path": path, "route": r["path"], "service": service, "source_file": r["source_file"]})
    with open(HERE / "features.csv") as fh:
        for r in csv.DictReader(fh):
            rows.append({"id": row_id(r["surface"], r["kind"], r["name"]), "surface": r["surface"], "surface_detail": r["surface"],
                         "method": r["kind"], "path": r["name"], "source_file": r["source_file"],
                         "detail": r["detail"]})
    return rows


def web_rows() -> list[dict]:
    """One row per browser UI flow (Phase 10 step 0); `flows` names the flow once it is recorded."""
    data = yaml.safe_load((HERE / "web-flows.yaml").read_text()) or {}
    rows = []
    for flow in data.get("flows") or []:
        recorded = (config.FIXTURES / flow["name"] / "rec-1.jsonl.gz").exists()
        rows.append({"id": row_id("web", "flow", flow["name"]), "surface": "web", "method": "flow", "path": flow["name"],
                     "module": flow["module"], "phase": str(flow["phase"]), "flows": flow["name"] if recorded else "",
                     "remove_later": "no"})
    return rows


def flow_coverage(rows):
    index = RouteIndex((r["id"], r["method"], r["route"]) for r in rows if r["surface"] == "http" and r["service"] == "api")
    covered = {}
    for folder in sorted(p for p in config.FIXTURES.iterdir() if p.is_dir() and p.name != "blobs") if config.FIXTURES.exists() else []:
        for fixture in fixtures.list_recordings(folder.name):
            _, exchanges = fixtures.read_fixture(fixture)
            for exchange in exchanges:
                key = index.match(exchange["request"]["method"], exchange["request"]["path"])
                if key:
                    covered.setdefault(key, set()).add(folder.name)
    return covered


def _flows(row, coverage, previous) -> str:
    """HTTP rows: the recorded flows that call the route. Job, config and socket rows: kept as marked from the
    evidence of their flows (a job or setting does not show in the recorded routes)."""
    if row["surface"] == "http":
        return " ".join(sorted(coverage.get(row["id"], ())))
    return previous.get(row["id"], {}).get("flows", "")


def update_web_only() -> int:
    matrix_path = ROOT / "matrix.csv"
    with open(matrix_path) as fh:
        rows = [r for r in csv.DictReader(fh)]
    previous = {r["id"]: r for r in rows if r["surface"] == "web"}
    out = [r for r in rows if r["surface"] != "web"]
    for row in web_rows():
        out.append({**row, "status": previous.get(row["id"], {}).get("status") or "not-started"})
    out.sort(key=lambda r: (r["surface"], r["path"], r["method"]))
    with open(matrix_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(out)
    web = [r for r in out if r["surface"] == "web"]
    print(f"web rows: {len(web)}, recorded: {sum(1 for r in web if r['flows'])}, "
          + ", ".join(f"{k}={v}" for k, v in sorted(Counter(r["status"] for r in web).items())))
    return 0


def main():
    if "--web-only" in sys.argv:
        return update_web_only()
    rules = yaml.safe_load((HERE / "phase-map.yaml").read_text())
    rows = load_rows()
    unmapped = []
    for row in rows:
        rule = next((r for r in rules["assign"] if _match(r, row)), None)
        if rule is None:
            unmapped.append(row)
            row["module"], row["phase"] = "unmapped", ""
        else:
            row["module"], row["phase"] = rule["module"], str(rule["phase"])
        row["remove_later"] = "yes" if any(_match(r, row, module_is_condition=True) for r in rules["remove_later"]) else "no"
        row["out_of_scope"] = any(_match(r, row, module_is_condition=True) for r in rules.get("out_of_scope", []))
        if row["out_of_scope"]:
            row["phase"], row["remove_later"] = "", "no"

    matrix_path = ROOT / "matrix.csv"
    previous = {}
    if matrix_path.exists():
        with open(matrix_path) as fh:
            previous = {r["id"]: r for r in csv.DictReader(fh)}
    coverage = flow_coverage(rows)

    seen = set()
    out = []
    for row in sorted(rows, key=lambda r: (r["surface"], r["path"], r["method"])):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        out.append({
            "id": row["id"], "surface": row["surface"], "method": row["method"], "path": row["path"],
            "module": row["module"], "phase": row["phase"], "flows": _flows(row, coverage, previous),
            "status": "out-of-scope" if row["out_of_scope"] else (previous.get(row["id"], {}).get("status") or "not-started"),
            "remove_later": row["remove_later"],
        })
    for row in web_rows():
        out.append({**row, "status": previous.get(row["id"], {}).get("status") or "not-started"})
    out.sort(key=lambda r: (r["surface"], r["path"], r["method"]))
    with open(matrix_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(out)

    print(f"matrix.csv rows: {len(out)}")
    for label, counter in (("surface", Counter(r["surface"] for r in out)), ("phase", Counter(r["phase"] for r in out)),
                           ("remove_later", Counter(r["remove_later"] for r in out)), ("status", Counter(r["status"] for r in out))):
        print(f"  {label}: " + ", ".join(f"{k}={v}" for k, v in sorted(counter.items())))
    print(f"  rows covered by a recorded flow: {sum(1 for r in out if r['flows'])}")
    if unmapped:
        print(f"UNMAPPED rows: {len(unmapped)}")
        for row in unmapped[:30]:
            print(f"  {row['surface_detail']} {row['method']} {row['path']} ({row['source_file']})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
