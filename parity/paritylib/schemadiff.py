"""Compare a target's `pg_dump --schema-only` with the Dify 1.20.0 schema, table by table.

Only tables the target has are compared (the backend grows phase by phase). For each such table:
columns (type, nullability, default), constraints (primary key, unique, check, foreign key) and
indexes. Constraints and indexes are matched by definition first, then by name, so a different
name for the same definition and a different definition under the same name are both reported.
Every difference must be listed in schema-deviations.yaml with a reason; anything else fails.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import config

DEVIATIONS = config.ROOT / "schema-deviations.yaml"
# Tables of the frameworks the target is built on (migration bookkeeping, scheduler); Dify has
# its own equivalents under other names. Never compared, listed in the report.
FRAMEWORK_TABLE = re.compile(r"^(django_|celery_)")


@dataclass
class Table:
    columns: dict = field(default_factory=dict)       # name -> {"type", "not_null", "default"}
    constraints: dict = field(default_factory=dict)   # name -> definition
    indexes: dict = field(default_factory=dict)       # name -> definition (without the name)


def _split_column(line: str):
    line = line.strip().rstrip(",")
    if not line or line.startswith("CONSTRAINT "):
        return None
    name, _, rest = line.partition(" ")
    name = name.strip('"')
    not_null = " NOT NULL" in rest
    rest = rest.replace(" NOT NULL", "")
    default = None
    if " DEFAULT " in rest:
        rest, _, default = rest.partition(" DEFAULT ")
    return name, {"type": rest.strip(), "not_null": not_null, "default": default.strip() if default else None}


def parse(sql: str) -> dict[str, Table]:
    tables: dict[str, Table] = {}
    for match in re.finditer(r"CREATE TABLE public\.(\w+) \((.*?)\n\);", sql, re.S):
        table = tables.setdefault(match.group(1), Table())
        for line in match.group(2).split("\n"):
            stripped = line.strip().rstrip(",")
            if stripped.startswith("CONSTRAINT "):
                name, _, definition = stripped[len("CONSTRAINT "):].partition(" ")
                table.constraints[name] = definition
                continue
            column = _split_column(line)
            if column:
                table.columns[column[0]] = column[1]
    for match in re.finditer(r"ALTER TABLE ONLY public\.(\w+) ALTER COLUMN (\w+) SET DEFAULT (.*?);", sql):
        if match.group(1) in tables:
            tables[match.group(1)].columns[match.group(2)]["default"] = match.group(3)
    for match in re.finditer(r"ALTER TABLE public\.(\w+) ALTER COLUMN (\w+) ADD GENERATED (\w+ ?\w*) AS IDENTITY", sql):
        if match.group(1) in tables:
            tables[match.group(1)].columns[match.group(2)]["default"] = f"GENERATED {match.group(3)} AS IDENTITY"
    for match in re.finditer(r"ALTER TABLE ONLY public\.(\w+)\s+ADD CONSTRAINT (\w+) (.*?);", sql, re.S):
        if match.group(1) in tables:
            tables[match.group(1)].constraints[match.group(2)] = " ".join(match.group(3).split())
    for match in re.finditer(r"CREATE (UNIQUE )?INDEX (\w+) ON public\.(\w+) (.*?);", sql):
        if match.group(3) in tables:
            tables[match.group(3)].indexes[match.group(2)] = f"{match.group(1) or ''}{match.group(4)}".strip()
    return tables


def _normalize_fk(definition: str) -> str:
    # pg_dump writes "REFERENCES public.t(id)"; Django names its FK constraints itself.
    return definition.replace("DEFERRABLE INITIALLY DEFERRED", "").strip()


def compare(reference: dict[str, Table], target: dict[str, Table]) -> tuple[list[dict], list[str], list[str]]:
    """(differences, compared tables, framework tables)."""
    diffs, compared, framework = [], [], []
    for name in sorted(target):
        if FRAMEWORK_TABLE.match(name):
            framework.append(name)
            continue
        if name not in reference:
            diffs.append({"table": name, "kind": "extra-table", "item": name, "expected": None, "actual": "table"})
            continue
        compared.append(name)
        ref, act = reference[name], target[name]
        for column in sorted(ref.columns.keys() | act.columns.keys()):
            r, a = ref.columns.get(column), act.columns.get(column)
            if r is None or a is None:
                diffs.append({"table": name, "kind": "column", "item": column, "expected": r, "actual": a})
                continue
            for attr in ("type", "not_null", "default"):
                if r[attr] != a[attr]:
                    diffs.append({"table": name, "kind": f"column-{attr}", "item": column, "expected": r[attr], "actual": a[attr]})
        for kind, ref_items, act_items in (("constraint", ref.constraints, act.constraints), ("index", ref.indexes, act.indexes)):
            norm = _normalize_fk if kind == "constraint" else (lambda d: d)
            act_by_def = {norm(d): n for n, d in act_items.items()}
            matched_actual = set()
            for ref_name, ref_def in ref_items.items():
                if ref_name in act_items and norm(act_items[ref_name]) == norm(ref_def):
                    matched_actual.add(ref_name)
                    continue
                other = act_by_def.get(norm(ref_def))
                if other is not None:
                    matched_actual.add(other)
                    diffs.append({"table": name, "kind": f"{kind}-name", "item": ref_name, "expected": ref_name, "actual": other})
                    continue
                diffs.append({"table": name, "kind": kind, "item": ref_name, "expected": ref_def, "actual": act_items.get(ref_name)})
                if ref_name in act_items:
                    matched_actual.add(ref_name)
            for act_name in set(act_items) - matched_actual:
                diffs.append({"table": name, "kind": f"extra-{kind}", "item": act_name, "expected": None, "actual": act_items[act_name]})
    return diffs, compared, framework


def _matches(rule: dict, diff: dict) -> bool:
    for key in ("table", "kind", "item"):
        pattern = rule.get(key, "*")
        if not re.fullmatch(pattern.replace("*", ".*"), str(diff[key])):
            return False
    return True


def explain(diffs: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict]]:
    rules = (yaml.safe_load(DEVIATIONS.read_text()) or {}).get("deviations", []) if DEVIATIONS.exists() else []
    explained, unexplained = [], []
    for diff in diffs:
        rule = next((r for r in rules if _matches(r, diff)), None)
        (explained.append((diff, rule)) if rule else unexplained.append(diff))
    return explained, unexplained


def write_report(path: Path, compared, framework, explained, unexplained):
    lines = ["# Schema comparison: HCC-BE vs Dify 1.20.0", "",
             f"- Result: **{'PASS' if not unexplained else 'FAIL'}** ({len(unexplained)} unexplained, {len(explained)} explained differences)",
             f"- Tables compared ({len(compared)}): {', '.join(compared)}",
             f"- Framework tables not compared ({len(framework)}): {', '.join(framework)}", ""]
    if unexplained:
        lines += ["## Unexplained differences", "", "| Table | Kind | Item | Dify | HCC-BE |", "|---|---|---|---|---|"]
        lines += [f"| {d['table']} | {d['kind']} | {d['item']} | `{d['expected']}` | `{d['actual']}` |" for d in unexplained]
        lines.append("")
    if explained:
        lines += ["## Explained differences", "", "| Table | Kind | Item | Dify | HCC-BE | Reason |", "|---|---|---|---|---|---|"]
        lines += [f"| {d['table']} | {d['kind']} | {d['item']} | `{d['expected']}` | `{d['actual']}` | {r['reason']} |" for d, r in explained]
    path.write_text("\n".join(lines) + "\n")
