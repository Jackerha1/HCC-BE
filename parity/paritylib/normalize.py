"""Normalise recorded and replayed responses so that only real behaviour differences remain.

Rules come from normalize-rules.yaml:
  ignore_keys      key globs dropped before comparing ("*_at", "elapsed_time"); a glob containing a
                   dot or [] is matched against the full path instead (e.g. "data[].hit_count")
  variables        value patterns (ids, hashes, tokens, secret placeholders). Each distinct value
                   becomes <name:N>, numbered by first appearance in the flow, so cross references
                   between responses are still compared while the raw values are not
  volatile         value patterns replaced by a fixed marker (<datetime>) and never compared
  set_compare      path globs whose arrays are compared as multisets
  sse_drop_events  SSE event names dropped before comparing (keep-alive pings)
  sse_keep_requests  SSE responses of one route (in some steps) whose sse_drop_events are kept and compared:
                   the steps that measure where keep-alive pings go, timed by model-proxy markers or the
                   fake HTTP server rather than by the model or the cache.
                   {"request": "<METHOD> <path glob>", "steps": [<step glob>]}, each with its reason
  compare_headers  response headers that take part in the comparison
  side_optional    side exchanges (backend <-> plugin daemon) that may be missing on either side:
                   {"step": <step>, "request": "<METHOD> <path glob>"}, each with its reason
  set_compare_requests  set_compare paths that apply to one route only:
                   {"request": "<METHOD> <path glob>", "paths": [...], "steps"?: [<step glob>]}, each with its reason
  sse_unordered_requests  SSE responses of one route (in some steps) whose events between the first and
                   the last are compared as a multiset: parallel branches emit their events in any order.
                   {"request": "<METHOD> <path glob>", "steps": [<step glob>]}, each with its reason
  side_unordered_requests  side exchanges of one route paired by content, not order (calls a backend makes in
                   parallel); SSE events keep their order: {"request", "steps"?}
  ignore_requests  ignore_keys that apply to one route in some steps only:
                   {"request": "<METHOD> <path glob>", "steps": [<step glob>], "keys": [...]}, each with its reason
  shape_requests   responses of one route (in some steps) compared by shape only: keys and value types,
                   the distinct shapes of list items and SSE events, plus the values of the `keep` keys.
                   For answers a model writes from a prompt HCC-BE words in its own way. Only 2xx answers.
                   {"request": "<METHOD> <path glob>", "steps"?: [<step glob>], "keep"?: [<key glob>]}, each with its reason
  openapi_contract_requests  OpenAPI documents (glob list of "<METHOD> <path>"): compared as their contract only,
                   the version and each path with its methods. Titles, descriptions and schema names are each backend's
                   own wording; paths of the parts this plan leaves out (KnowledgeFS, the marketplace) are dropped.
  flows.<flow>     per-flow additions to the lists above

A Python set of strings written into a message ("{'chat', 'agent', 'agent-chat'}") lists its items in
an order that changes with each Dify process (string hashing): its items are sorted before comparing
(flow t, a re-recording after a Dify restart).
"""

import copy
import fnmatch
import json
import re

import yaml

from . import config

LIST_KEYS = ("ignore_keys", "variables", "volatile", "set_compare", "sse_drop_events", "compare_headers", "side_optional",
             "set_compare_requests", "ignore_requests", "sse_unordered_requests", "shape_requests", "sse_keep_requests",
             "side_unordered_requests",
             "own_content", "own_body_requests", "openapi_contract_requests", "kv_lists")


def load_rules(flow: str | None = None) -> dict:
    data = yaml.safe_load(config.NORMALIZE_RULES.read_text()) or {}
    rules = {key: list(data.get(key) or []) for key in LIST_KEYS}
    for key, extra in ((data.get("flows") or {}).get(flow or "", {}) or {}).items():
        if key in LIST_KEYS:
            # A flow's own variables go first: they are more specific than the global ones (a 24-character
            # webhook id would otherwise be cut by the 16-character code pattern).
            rules[key] = list(extra or []) + rules[key] if key == "variables" else rules[key] + list(extra or [])
    rules["variable_res"] = [(v["name"], re.compile(v["pattern"])) for v in rules["variables"]]
    rules["volatile_res"] = [(v["name"], re.compile(v["pattern"])) for v in rules["volatile"]]
    rules["any_variable"] = re.compile("|".join(f"(?:{v['pattern']})" for v in rules["variables"])) if rules["variables"] else None
    return rules


PY_STR_SET = re.compile(r"\{'[^'{}]*'(?:, '[^'{}]*')+\}")


def _sorted_set(match) -> str:
    return "{" + ", ".join(sorted(match.group(0)[1:-1].split(", "))) + "}"


class Canon:
    """Numbers variable values by first appearance; one instance per side of a comparison."""

    def __init__(self, rules, literals: dict | None = None):
        self.rules = rules
        self.seen: dict[str, str] = {}
        self.counters: dict[str, int] = {}
        self.literals = {k: v for k, v in (literals or {}).items() if k}

    def fork(self) -> "Canon":
        """A copy whose numbering does not carry back (answers compared by shape number their own values)."""
        other = Canon.__new__(Canon)
        other.rules, other.literals = self.rules, self.literals
        other.seen, other.counters = dict(self.seen), dict(self.counters)
        return other

    def _token(self, name, raw):
        if raw not in self.seen:
            self.counters[name] = self.counters.get(name, 0) + 1
            self.seen[raw] = f"<{name}:{self.counters[name]}>"
        return self.seen[raw]

    def text(self, value: str) -> str:
        value = PY_STR_SET.sub(_sorted_set, value)
        for raw, marker in self.literals.items():
            value = value.replace(raw, marker)
        for name, pattern in self.rules["volatile_res"]:
            value = pattern.sub(f"<{name}>", value)
        for name, pattern in self.rules["variable_res"]:
            value = pattern.sub(lambda m, n=name: self._token(n, m.group(0)), value)
        return value


def _ignored(path: str, key: str, globs) -> bool:
    for glob in globs:
        target = path if ("." in glob or "[" in glob) else key
        if fnmatch.fnmatchcase(target, glob):
            return True
    return False


def _own_keys(value: dict, rules) -> set:
    """Keys whose values are each backend's own wording (labels, descriptions, author of the built-in tools):
    compared for presence only, in the matching dict and everything under it. A rule applies to a dict
    holding all of its `where` values; a rule with `request` (see for_request) applies to a whole answer."""
    own = set()
    for rule in rules.get("own_content") or []:
        if "where" in rule and all(value.get(k) == v for k, v in rule["where"].items()):
            own.update(rule["keys"])
    return own


def _walk(value, canon: Canon, rules, path="", own: frozenset = frozenset()):
    if isinstance(value, dict):
        out = {}
        own = own | _own_keys(value, rules) if rules.get("own_content") else own
        # Sorted keys: fixtures are stored with sorted keys while live responses keep server order,
        # and <name:N> numbering must follow the same traversal on both sides.
        for key, item in sorted(value.items()):
            child = f"{path}.{key}" if path else key
            if _ignored(child, key, rules["ignore_keys"]):
                continue
            out[canon.text(key)] = "<own-content>" if key in own else _walk(item, canon, rules, child, own)
        return out
    if isinstance(value, list):
        unordered = any(fnmatch.fnmatchcase(path, glob) for glob in rules["set_compare"])
        if unordered:
            # Walk the items in an order of their own content, so the <name:N> numbers given while walking do not
            # depend on the order the server listed them in (zp members: owner, invitee, other). The content is the
            # item normalized on a throwaway numbering, numbers left out: ids, random hex, times and ignored keys do
            # not decide the order (zs: two exports whose span ids are random).
            value = sorted(value, key=lambda x: _content_key(x, canon, rules, f"{path}[]"))
        items = [_walk(item, canon, rules, f"{path}[]", own) for item in value]
        if unordered:
            items.sort(key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))
        return items
    if isinstance(value, str):
        return canon.text(value)
    return value


_ID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_MARKER_NUMBER = re.compile(r"<([A-Za-z0-9_]+):\d+>")


def _content_key(item, canon: "Canon", rules, path: str) -> str:
    probe = _walk(item, canon.fork(), rules, path)
    return _MARKER_NUMBER.sub(r"<\1>", json.dumps(probe, sort_keys=True, ensure_ascii=False, default=str))


def _shape(value, keep, key=""):
    """The shape of a value: dict keys with their shapes, the sorted distinct shapes of list items, the
    type name of a scalar. Values under a `keep` key are kept as they are."""
    if key and any(fnmatch.fnmatchcase(key, glob) for glob in keep):
        return value
    if isinstance(value, dict):
        return {k: _shape(v, keep, k) for k, v in sorted(value.items())}
    if isinstance(value, list):
        shapes = {json.dumps(_shape(item, keep), sort_keys=True, ensure_ascii=False) for item in value}
        return [json.loads(item) for item in sorted(shapes)]
    if value is None:
        return None
    return f"<{type(value).__name__}>"


def _unordered_key(event) -> str:
    data = event.get("data") if isinstance(event, dict) else None
    inner = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else {}
    head = [str((data or {}).get("event")), str(inner.get("node_id")), str(inner.get("from_variable_selector"))]
    return "|".join(head) + _ID_LIKE.sub("", json.dumps(event, sort_keys=True, ensure_ascii=False))


def _kv_mappings(value):
    """Lists of {"key", "value"} items (OTLP attributes) as mappings, so rules can name an attribute by its key."""
    if isinstance(value, list):
        if value and all(isinstance(v, dict) and set(v) == {"key", "value"} and isinstance(v["key"], str) for v in value):
            return {v["key"]: _kv_mappings(v["value"]) for v in value}
        return [_kv_mappings(v) for v in value]
    if isinstance(value, dict):
        return {k: _kv_mappings(v) for k, v in value.items()}
    return value


def normalize_body(body: dict, canon: Canon, rules) -> dict:
    body = copy.deepcopy(body)
    kind = body.get("kind")
    if rules.get("kv_lists") and kind in ("json", "form") and "value" in body:
        body["value"] = _kv_mappings(body["value"])
    if rules.get("shape") is not None:
        keep = rules["shape"]
        # Values only one side has (the ids of a model's extra steps) must not shift the numbering of what follows.
        canon = canon.fork()
        if kind == "sse":
            events = [e for e in body["events"] if e.get("event") not in rules["sse_drop_events"]]
            return {"kind": "sse", "shapes": _shape([_walk(e, canon, rules) for e in events], keep)}
        if kind in ("json", "form"):
            return {"kind": kind, "shape": _shape(_walk(body["value"], canon, rules), keep)}
    if kind == "sse":
        events = [e for e in body["events"] if e.get("event") not in rules["sse_drop_events"]
                  and not (isinstance(e.get("data"), dict) and e["data"].get("event") in rules["sse_drop_events"])]
        if rules.get("sse_unordered") and len(events) > 2:
            # Sort before numbering ids, on content with ids masked, so both sides number them in the same order.
            events = [events[0], *sorted(events[1:-1], key=_unordered_key), events[-1]]
        return {"kind": "sse", "events": [_walk(e, canon, rules, own=rules.get("own_root", frozenset())) for e in events]}
    if kind == "lp":
        return {"kind": "lp", "events": [_walk(e, canon, rules) for e in body["events"]]}
    if kind in ("json", "form"):
        return {"kind": kind, "value": _walk(body["value"], canon, rules, own=rules.get("own_root", frozenset()))}
    if kind == "multipart":
        return {"kind": "multipart", "parts": [_walk(p, canon, rules) for p in body["parts"]]}
    if kind == "text":
        return {"kind": "text", "value": canon.text(body["value"])}
    if kind == "zip":
        return {"kind": "zip", "entries": [{"name": e["name"], **({"text": canon.text(e["text"])} if "text" in e else {"blob": e["blob"]})}
                                           for e in body["entries"]]}
    if kind == "binary":
        return {"kind": "binary", "size": body.get("size"), "content_type": body.get("content_type"), "blob": body.get("blob")}
    return body


def for_request(rules, method: str, path: str, step: str = "") -> dict:
    """The rules with the set_compare paths and ignored keys that only apply to this request added."""
    line = f"{method} {path}"

    def applies(rule) -> bool:
        return fnmatch.fnmatchcase(line, rule["request"]) and any(fnmatch.fnmatchcase(step or "", s) for s in rule.get("steps") or ["*"])

    own_body = any(fnmatch.fnmatchcase(line, glob) for glob in rules.get("own_body_requests") or [])
    contract = any(fnmatch.fnmatchcase(line, glob) for glob in rules.get("openapi_contract_requests") or [])
    own_root = frozenset(k for rule in rules.get("own_content") or [] if "request" in rule and applies(rule) for k in rule["keys"])
    extra = [p for rule in rules["set_compare_requests"] if applies(rule) for p in rule["paths"]]
    ignored = [k for rule in rules["ignore_requests"] if applies(rule) for k in rule["keys"]]
    unordered = any(applies(rule) for rule in rules["sse_unordered_requests"])
    side_unordered = any(applies(rule) for rule in rules.get("side_unordered_requests") or [])
    shaped = [rule for rule in rules["shape_requests"] if applies(rule)]
    keep_all = any(applies(rule) for rule in rules["sse_keep_requests"])
    if not extra and not ignored and not unordered and not side_unordered and not shaped and not keep_all and not own_body \
            and not own_root and not contract:
        return rules
    shape = [k for rule in shaped for k in rule.get("keep") or []] if shaped else None
    return {**rules, "set_compare": rules["set_compare"] + extra, "ignore_keys": rules["ignore_keys"] + ignored, "sse_unordered": unordered,
            "shape": shape, "sse_drop_events": [] if keep_all else rules["sse_drop_events"], "own_body": own_body,
            "own_root": own_root, "side_unordered": side_unordered, "openapi_contract": contract}


# Paths of parts this plan does not build: KnowledgeFS (with the agent backend's knowledge commands), the marketplace,
# and the agent backend's E2B usage metering (untestable, Phase 8: AGENT_SANDBOX_METERING_*).
OUT_OF_PLAN_PATHS = ("knowledge-fs", "/marketplace", "/agent-stub/knowledge/", "/internal/e2b/")


def openapi_contract(document):
    """An OpenAPI document as its contract: version and each path with its methods (see openapi_contract_requests)."""
    if not isinstance(document, dict) or "paths" not in document:
        return document
    methods = ("get", "post", "put", "patch", "delete")
    return {"openapi": document.get("openapi"),
            "paths": {path: sorted(m for m in ops if m in methods) for path, ops in sorted(document["paths"].items())
                      if not any(part in path for part in OUT_OF_PLAN_PATHS)}}


def normalize_response(response: dict, canon: Canon, rules) -> dict:
    headers = {}
    for name in rules["compare_headers"]:
        value = response.get("headers", {}).get(name)
        if value is None:
            continue
        if name == "set-cookie":
            value = sorted(v.split("=", 1)[0] for v in value)
        elif name == "content-type":
            value = value.split(";")[0].strip()
        else:
            value = canon.text(value)
        headers[name] = value
    if rules.get("shape") is not None and not 200 <= int(response["status"]) < 300:
        rules = {**rules, "shape": None}  # errors keep their exact message
    if rules.get("openapi_contract") and response["body"].get("kind") == "json":
        response = {**response, "body": {**response["body"], "value": openapi_contract(response["body"].get("value"))}}
    if rules.get("own_body") and 200 <= int(response["status"]) < 300:
        # A body that is each backend's own content (the icon of a built-in tool): only its kind is compared.
        return {"status": response["status"], "headers": headers, "body": {"kind": response["body"].get("kind"), "own": True}}
    return {"status": response["status"], "headers": headers, "body": normalize_body(response["body"], canon, rules)}


def diff(recorded, actual, path="$", limit=20, out=None):
    """Return up to `limit` (path, recorded, actual) differences."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if type(recorded) is not type(actual):
        out.append((path, recorded, actual))
    elif isinstance(recorded, dict):
        for key in sorted(set(recorded) | set(actual)):
            if key not in recorded:
                out.append((f"{path}.{key}", "<missing>", actual[key]))
            elif key not in actual:
                out.append((f"{path}.{key}", recorded[key], "<missing>"))
            else:
                diff(recorded[key], actual[key], f"{path}.{key}", limit, out)
            if len(out) >= limit:
                break
    elif isinstance(recorded, list):
        if len(recorded) != len(actual):
            out.append((f"{path}.length", len(recorded), len(actual)))
        for index, (r, a) in enumerate(zip(recorded, actual)):
            diff(r, a, f"{path}[{index}]", limit, out)
            if len(out) >= limit:
                break
    elif recorded != actual:
        out.append((path, recorded, actual))
    return out
