"""Request shapes of the browser UI flows (`web-*`): what a console page sends to the backend.

Phase 10 step 0 records the Dify web console with Playwright through the recorder. A `web-*` fixture
keeps only the request sequence, never values or answers:
  - method and path (ids stay in the stored path; comparison turns them into placeholders);
  - the names of the query parameters;
  - the field names of the body: JSON key paths (`graph.nodes[].data.type`), form keys, multipart part
    names (a file part is marked `name(file)`);
  - the response status, the step of the flow, the request's start offset and duration (information only).

Only requests to the backend's API surfaces are kept (API_PREFIXES); pages, scripts, styles and images
are the UI's own business. Requests are grouped into steps: the driver names the UI action it performs
(`POST /__parity__/step`) and waits until the page is quiet before the next one.

Comparison (two recordings of Dify, or HCC-FE against Dify):
  - the steps must come in the same order with the same names;
  - inside a step the requests are compared as a multiset: a page fires its loads in parallel and the
    order in which they reach the server changes from run to run. A GET repeated inside one step counts
    once (two parts of a page loading the same list is the UI's own business); writes keep their count.
    A POST that only reads (`web_reads`: a lookup that sends its ids in the body) counts once like a GET;
  - requests that run on a timer (status polls, keep-alives: `web_timed` in normalize-rules.yaml) are
    taken out of their steps and compared as a set over the whole flow, since how often they fire
    depends on time;
  - reads that race with a page change (`web_optional`: a list refresh the page may or may not send
    before it navigates away) are left out of the step they belong to;
  - body fields that are the backend's own content rather than the UI's (`web_content`: the nodes of a
    built-in pipeline template the UI saves back as it loaded them) are left out of the request's
    fields; the request itself and every other field are still compared.
"""

import fnmatch
import json
import re
from collections import Counter
from email.parser import BytesParser
from email.policy import HTTP
from urllib.parse import parse_qsl

import yaml

from . import config

API_PREFIXES = ("/console/api/", "/api/", "/v1/", "/files/", "/mcp/", "/triggers/", "/openapi/", "/e/")
# Ids the UI makes up itself: node ids are Date.now() values, so 13 digits; any run of 6+ digits is an id.
_DIGITS = re.compile(r"^\d{6,}$")
_ID_PATTERNS = [
    ("uuid", re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")),
    ("hex", re.compile(r"\b[0-9a-f]{32,64}\b")),
    ("apikey", re.compile(r"\b(?:app|dataset)-[A-Za-z0-9]{24}\b")),
    ("code16", re.compile(r"\b(?=[A-Za-z0-9]*[A-Z])(?=[A-Za-z0-9]*[a-z])[A-Za-z0-9]{16}\b")),
    ("devicecode", re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")),
    ("secret", re.compile(r"\{\{secret:[^}]+\}\}")),
]


def is_api(path: str) -> bool:
    return path.startswith(API_PREFIXES)


def canon_text(value: str) -> str:
    for name, pattern in _ID_PATTERNS:
        value = pattern.sub(f"<{name}>", value)
    return value


# The token of a human input form travels in its path: 22 random characters (version 1) or 43 base64url ones (version 2)
_FORM_TOKEN = re.compile(r"(/form/human_input/|/form/human-input/v2/(?:public/)?)[A-Za-z0-9_-]+")


def canon_path(path: str) -> str:
    path = _FORM_TOKEN.sub(r"\1<formtoken>", path)
    return "/".join("<num>" if _DIGITS.match(seg) else canon_text(seg) for seg in path.split("/"))


def canon_key(key: str) -> str:
    """Object keys that are ids (a map keyed by node id or uuid) become placeholders."""
    if _DIGITS.match(key):
        return "<num>"
    return canon_text(key)


def key_paths(value, prefix: str = "") -> set[str]:
    out: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{canon_key(str(key))}" if prefix else canon_key(str(key))
            out.add(path)
            out |= key_paths(item, path)
    elif isinstance(value, list):
        path = f"{prefix}[]"
        if not prefix:
            out.add(path)
        for item in value:
            out |= key_paths(item, path)
    return out


def body_fields(raw: bytes, content_type: str) -> dict:
    ctype = (content_type or "").lower()
    if not raw:
        return {"kind": "empty", "fields": []}
    if "json" in ctype:
        try:
            value = json.loads(raw)
        except ValueError:
            return {"kind": "text", "fields": []}
        return {"kind": "json", "fields": sorted(key_paths(value))}
    if ctype.startswith("application/x-www-form-urlencoded"):
        names = {k for k, _ in parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)}
        return {"kind": "form", "fields": sorted(names)}
    if ctype.startswith("multipart/form-data"):
        msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + raw)
        names = set()
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition") or ""
            names.add(f"{name}(file)" if part.get_filename() is not None else name)
        return {"kind": "multipart", "fields": sorted(names)}
    if ctype.startswith("text/") or "yaml" in ctype:
        return {"kind": "text", "fields": []}
    return {"kind": "binary", "fields": []}


def request_record(seq: int, step: str, method: str, path: str, query_names, raw_body: bytes, content_type: str,
                   status: int, started_ms: int, elapsed_ms: int) -> dict:
    return {
        "type": "request", "seq": seq, "step": step, "method": method, "path": path,
        "query": sorted(set(query_names)), "body": body_fields(raw_body, content_type),
        "status": status, "started_ms": started_ms, "elapsed_ms": elapsed_ms,
    }


# ------------------------------------------------------------------ comparison


def load_rules(flow: str, key: str) -> list[dict]:
    data = yaml.safe_load(config.NORMALIZE_RULES.read_text()) or {}
    rules = list(data.get(key) or [])
    rules += list(((data.get("flows") or {}).get(flow) or {}).get(key) or [])
    return rules


def load_timed(flow: str) -> list[dict]:
    return load_rules(flow, "web_timed")


def _content_field(field: str, patterns) -> bool:
    """`a.b` names one field; `a.b.*` everything under `a.b` (brackets are literal, as in `graph.nodes[].data.*`)."""
    return any(field.startswith(p[:-1]) if p.endswith(".*") else field == p for p in patterns)


def signature(record: dict, content=()) -> str:
    body = record["body"]
    fields = ",".join(f for f in body["fields"] if not _content_field(f, content))
    query = ",".join(record["query"])
    return f"{record['method']} {canon_path(record['path'])}" + (f" ?{query}" if query else "") + \
        (f" [{body['kind']}] {fields}" if body["kind"] != "empty" else "")


def _matches(record: dict, rules) -> bool:
    target = f"{record['method']} {canon_path(record['path'])}"
    for rule in rules:
        method, _, glob = rule["request"].partition(" ")
        if method in (record["method"], "*") and fnmatch.fnmatchcase(target.partition(" ")[2], glob):
            steps = rule.get("steps")
            if not steps or any(fnmatch.fnmatchcase(record["step"], s) for s in steps):
                return True
    return False


def shape(records: list[dict], flow: str) -> dict:
    """{"steps": [(name, Counter of signatures)], "timed": set of signatures}"""
    rules = load_timed(flow)
    optional = load_rules(flow, "web_optional")
    reads = load_rules(flow, "web_reads")
    content = load_rules(flow, "web_content")
    steps: list[tuple[str, Counter]] = []
    timed: set[str] = set()
    for record in sorted((r for r in records if r.get("type") == "request"), key=lambda r: r["seq"]):
        sig = signature(record, [f for rule in content if _matches(record, [rule]) for f in rule["fields"]])
        if _matches(record, optional):
            continue
        if _matches(record, rules):
            timed.add(sig)
            continue
        if not steps or steps[-1][0] != record["step"]:
            steps.append((record["step"], Counter()))
        # A read the page repeats (two components loading the same list) is an implementation detail of the UI:
        # GET requests, and POSTs that only read, count once per step. Writes keep their count.
        if (record["method"] in ("GET", "HEAD") or _matches(record, reads)) and steps[-1][1][sig]:
            continue
        steps[-1][1][sig] += 1
    return {"steps": steps, "timed": timed}


def compare(expected: list[dict], actual: list[dict], flow: str) -> list[str]:
    """Differences between two request sequences (empty list: equal after normalisation)."""
    a, b = shape(expected, flow), shape(actual, flow)
    diffs: list[str] = []
    names_a = [name for name, _ in a["steps"]]
    names_b = [name for name, _ in b["steps"]]
    if names_a != names_b:
        diffs.append(f"step order differs:\n    expected {names_a}\n    actual   {names_b}")
    by_b: dict[str, list[Counter]] = {}
    for name, counter in b["steps"]:
        by_b.setdefault(name, []).append(counter)
    seen: dict[str, int] = {}
    for name, counter in a["steps"]:
        index = seen.get(name, 0)
        seen[name] = index + 1
        other = by_b.get(name, [])
        counter_b = other[index] if index < len(other) else Counter()
        missing, extra = counter - counter_b, counter_b - counter
        for sig, n in sorted(missing.items()):
            diffs.append(f"[{name}] missing x{n}: {sig}")
        for sig, n in sorted(extra.items()):
            diffs.append(f"[{name}] extra x{n}: {sig}")
    for sig in sorted(a["timed"] - b["timed"]):
        diffs.append(f"[timed] missing: {sig}")
    for sig in sorted(b["timed"] - a["timed"]):
        diffs.append(f"[timed] extra: {sig}")
    return diffs


def describe(records: list[dict], flow: str) -> str:
    """Readable listing of a recording's steps and request shapes (for the UI spec)."""
    data = shape(records, flow)
    lines = []
    for name, counter in data["steps"]:
        lines.append(f"- {name}")
        for sig, n in sorted(counter.items()):
            lines.append(f"    {sig}" + (f"  (x{n})" if n > 1 else ""))
    if data["timed"]:
        lines.append("- (timed, any step)")
        lines += [f"    {sig}" for sig in sorted(data["timed"])]
    return "\n".join(lines)


def markdown_rows(records: list[dict], flow: str) -> str:
    """Rows of the spec table `| step | action | requests |` (the action column is left for the spec writer)."""
    data = shape(records, flow)
    lines = []
    for name, counter in data["steps"]:
        ordered = sorted(counter.items(), key=lambda kv: kv[0].split(" ", 1)[1])
        reqs = "; ".join(f"`{sig}`" + (f" (x{n})" if n > 1 else "") for sig, n in ordered)
        lines.append(f"| `{name}` |  | {reqs} |")
    if data["timed"]:
        lines.append("| (theo thời gian) |  | " + "; ".join(f"`{sig}`" for sig in sorted(data["timed"])) + " |")
    return "\n".join(lines)
