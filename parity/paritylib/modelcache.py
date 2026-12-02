"""Request normalisation and the on-disk cache behind model-proxy.

A cache key is the SHA-256 of the HTTP method, the path and the canonical JSON of the request
after normalisation: transport-only fields are dropped and volatile values inside prompts
(timestamps such as sys.timestamp, request ids) are replaced by fixed placeholders. Without this,
two runs of the same flow never produce the same key.
"""

import gzip
import hashlib
import json
import re

import yaml

from . import config

DEFAULT_RULES = {
    "drop_fields": ["user", "stream_options", "request_id", "x-request-id", "metadata"],
    "placeholders": [],
}


def load_rules() -> dict:
    rules = dict(DEFAULT_RULES)
    if config.NORMALIZE_RULES.exists():
        data = yaml.safe_load(config.NORMALIZE_RULES.read_text()) or {}
        rules.update(data.get("model_proxy") or {})
    # A placeholder with `when` applies only to requests whose text matches it (one kind of caller), so
    # adding one never changes the keys of other flows' cached requests.
    rules["compiled"] = [(re.compile(p["pattern"]), p["replace"], re.compile(p["when"]) if p.get("when") else None, bool(p.get("rebind")))
                         for p in rules.get("placeholders", [])]
    return rules


def rebinds(rules: dict, text: str) -> bool:
    """Whether a request has values a cached answer may repeat (placeholders marked `rebind`)."""
    return any(rebind and (when is None or when.search(text)) and pattern.search(text)
               for pattern, _replace, when, rebind in rules["compiled"])


def rebind_map(rules: dict, cached_raw: str, current_raw: str) -> dict[str, str]:
    """Run-specific values of a cached request paired, in order of appearance, with the current request's: an
    answer that repeats one (an agent copying a file reference into its next command) gets the current one."""
    mapping: dict[str, str] = {}
    for pattern, _replace, when, rebind in rules["compiled"]:
        if not rebind or (when is not None and not when.search(current_raw)):
            continue
        old = [m.group(0) for m in pattern.finditer(cached_raw)]
        new = [m.group(0) for m in pattern.finditer(current_raw)]
        if len(old) != len(new):
            continue
        for a, b in zip(old, new, strict=True):
            if a != b and len(a) >= 6:
                mapping.setdefault(a, b)
    return mapping


def apply_map(text: str, mapping: dict[str, str]) -> str:
    for old in sorted(mapping, key=len, reverse=True):
        text = text.replace(old, mapping[old])
    return text


def _scrub(value, rules, compiled=None):
    compiled = rules["compiled"] if compiled is None else compiled
    if isinstance(value, dict):
        return {k: _scrub(v, rules, compiled) for k, v in value.items() if k not in rules["drop_fields"]}
    if isinstance(value, list):
        return [_scrub(v, rules, compiled) for v in value]
    if isinstance(value, str):
        for pattern, replace, _when, _rebind in compiled:
            value = pattern.sub(replace, value)
    return value


def normalize_request(method: str, path: str, body: bytes, rules: dict) -> dict:
    try:
        payload = json.loads(body) if body else None
    except ValueError:
        payload = {"__raw__": body.decode("utf-8", "replace")}
    text = body.decode("utf-8", "replace") if body else ""
    compiled = [rule for rule in rules["compiled"] if rule[2] is None or rule[2].search(text)]
    return {"method": method.upper(), "path": path, "body": _scrub(payload, rules, compiled)}


def cache_key(normalized: dict) -> str:
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _path(key: str):
    return config.MODEL_CACHE / key[:2] / f"{key}.json.gz"


def load(key: str):
    path = _path(key)
    if not path.exists():
        return None
    return json.loads(gzip.decompress(path.read_bytes()))


def store(key: str, entry: dict):
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(entry, ensure_ascii=False).encode()))
    tmp.replace(path)


def store_miss(key: str, normalized: dict):
    """Keep a request replay mode could not answer (.state/model-misses/<key>.json), to compare it
    with the cached requests of the same flow."""
    folder = config.STATE / "model-misses"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.json").write_text(json.dumps(normalized, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------ rerank document order
# The order of candidate documents Dify sends to /rerank is not stable between runs (vector store
# ties, merged retrieval), while the ranking itself is. Rerank requests are therefore keyed on the
# sorted document list, and the stored `results[].index` values refer to that sorted order.


def rerank_order(body):
    """Return the sorted-position -> request-position list, or None when not a rerank body."""
    if not isinstance(body, dict) or not isinstance(body.get("documents"), list):
        return None
    docs = body["documents"]
    return sorted(range(len(docs)), key=lambda i: json.dumps(docs[i], ensure_ascii=False, sort_keys=True))


def canonical_rerank_body(body, order):
    return {**body, "documents": [body["documents"][i] for i in order]}


def remap_rerank_indexes(text: str, mapping: dict) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return text
    for item in data.get("results") or []:
        if isinstance(item, dict) and item.get("index") in mapping:
            item["index"] = mapping[item["index"]]
    return json.dumps(data, ensure_ascii=False)


TIE_STEP = 1e-6


def break_rerank_ties(text: str) -> str:
    """Make equal relevance scores distinct, deterministically.

    Several candidates often get exactly the same rerank score. Dify orders such ties in a way that
    changes between runs (the context order, and therefore the LLM prompt, changed between two
    recordings of flow c). In sorted-document space, the k-th document of a tie group loses k * 1e-6,
    so every consumer (Dify now, HCC-BE later) sees one fixed order.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return text
    groups = {}
    for item in data.get("results") or []:
        if isinstance(item, dict) and isinstance(item.get("relevance_score"), (int, float)):
            groups.setdefault(item["relevance_score"], []).append(item)
    for score, items in groups.items():
        if len(items) > 1:
            for rank, item in enumerate(sorted(items, key=lambda x: x.get("index", 0))):
                item["relevance_score"] = score - rank * TIE_STEP
    return json.dumps(data, ensure_ascii=False)
