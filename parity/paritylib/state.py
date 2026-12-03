"""Internal state of a replay target: what background indexing wrote to Postgres and Weaviate.

HTTP answers do not show the rows and vectors that indexing tasks write, so a flow driver can take
a state snapshot at a point of the flow (`FlowClient.state(label, datasets=[...])`). The snapshot is
stored in the fixture as a `state` record; replay takes the same snapshot on the target (with the
dataset ids it learned) and compares both after normalisation (ids become <uuid:N> like in
responses, so cross references between rows, vectors and earlier responses are still compared).

What a snapshot holds, per dataset of the scope (vectors themselves are never compared):
  datasets, dataset_process_rules, documents, document_segments, child_chunks,
  dataset_keyword_tables (keyword -> node ids), dataset_metadatas, dataset_metadata_bindings,
  dataset_queries, dataset_auto_disable_logs, document_segment_summaries,
  external_knowledge_bindings, the embedding cache (how many node hashes have a cached vector)
  and the Weaviate class: schema summary, object count and every object's properties.
Timestamps are reduced to whether they are set (`<column>_set`), durations are dropped.

Profiles say where a target keeps its data:
  dify  docker-db_postgres-1 (database dify); Weaviate read from inside docker-api-1
  hcc   hcc-dev-postgres-1 (its POSTGRES_DB); Weaviate at 127.0.0.1:8089 (docker/compose.dev.yaml)
"""

import json
import os
import re
import subprocess
import time
from pathlib import Path

PROFILES = {
    "dify": {"pg_container": "docker-db_postgres-1", "pg_database": "dify", "redis_container": "docker-redis-1",
             "weaviate": {"exec": "docker-api-1", "url": "http://weaviate:8080", "key_env": "WEAVIATE_API_KEY", "key": ""}},
    "hcc": {"pg_container": "hcc-dev-postgres-1", "pg_database": "", "redis_container": "hcc-dev-redis-1",
            "weaviate": {"url": os.environ.get("PARITY_HCC_WEAVIATE", "http://127.0.0.1:8089"), "key_env": "WEAVIATE_API_KEY",
                         "key": os.environ.get("WEAVIATE_API_KEY", "hcc-dev-weaviate")}},
}

SETTLE_INTERVAL = 1.5   # seconds between two snapshots while waiting for background tasks to finish
SETTLE_TIMEOUT = 90.0
UNDERSCORE_UUID = re.compile(r"([0-9a-f]{8})_([0-9a-f]{4})_([0-9a-f]{4})_([0-9a-f]{4})_([0-9a-f]{12})", re.I)
DROP_COLUMNS = {"indexing_latency"}

WEAVIATE_SCRIPT = r'''
import json, os, sys, urllib.error, urllib.request
base, classes, key_env, key = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3], sys.argv[4]
key = os.environ.get(key_env) or key
def call(path):
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as exc:
        return {"__status__": exc.code}
out = {}
for cls in classes:
    schema = call("/v1/schema/" + cls)
    if "__status__" in schema:
        out[cls] = None
        continue
    objects, after = [], None
    while True:
        page = call("/v1/objects?class=%s&limit=500%s" % (cls, "&after=" + after if after else "")).get("objects") or []
        objects += [{"id": o["id"], "properties": o.get("properties") or {}} for o in page]
        if len(page) < 500:
            break
        after = page[-1]["id"]
    vector = (schema.get("vectorConfig") or {}).get("default") or {}
    index_config = vector.get("vectorIndexConfig") or schema.get("vectorIndexConfig") or {}
    inverted = schema.get("invertedIndexConfig") or {}
    out[cls] = {
        "schema": {
            "properties": sorted(({"name": p["name"], "dataType": p.get("dataType"), "tokenization": p.get("tokenization"),
                                   "indexFilterable": p.get("indexFilterable"), "indexSearchable": p.get("indexSearchable")}
                                  for p in schema.get("properties") or []), key=lambda p: p["name"]),
            "distance": index_config.get("distance"),
            "vectorIndexType": vector.get("vectorIndexType") or schema.get("vectorIndexType"),
            "bm25": inverted.get("bm25"),
            "stopwords": (inverted.get("stopwords") or {}).get("preset"),
            "multiTenancy": (schema.get("multiTenancyConfig") or {}).get("enabled"),
        },
        "objects": objects,
    }
print(json.dumps(out, ensure_ascii=False))
'''


def _psql(profile: dict, sql: str) -> str:
    database = profile["pg_database"]
    target = f'"{database}"' if database else '"$POSTGRES_DB"'
    cmd = ["docker", "exec", "-i", profile["pg_container"], "sh", "-c", f'psql -U "$POSTGRES_USER" -d {target} -AtXq -v ON_ERROR_STOP=1']
    return subprocess.run(cmd, input=sql, text=True, capture_output=True, check=True).stdout


def _ids_literal(ids) -> str:
    clean = [i for i in ids if re.fullmatch(r"[0-9a-fA-F-]{36}", i or "")]
    return "ARRAY[" + ",".join(f"'{i}'" for i in clean) + "]::uuid[]"


def _query(profile, dataset_ids: list[str]) -> dict:
    ds = _ids_literal(dataset_ids)
    order_ds = f"array_position({ds}, {{alias}}.dataset_id)"

    def rows(table, alias, where, order):
        return (f"(select coalesce(json_agg(to_jsonb({alias}) order by {order}), '[]'::json) "
                f"from public.{table} {alias} {where})")

    doc_pos = "(select position from public.documents d2 where d2.id = {alias}.document_id)"
    seg_pos = "(select position from public.document_segments s2 where s2.id = {alias}.segment_id)"
    parts = {
        "datasets": rows("datasets", "d", f"where d.id = any({ds})", f"array_position({ds}, d.id)"),
        "dataset_process_rules": rows("dataset_process_rules", "r", f"where r.dataset_id = any({ds})",
                                      f"{order_ds.format(alias='r')}, r.created_at, r.mode, r.rules"),
        "documents": rows("documents", "x", f"where x.dataset_id = any({ds})", f"{order_ds.format(alias='x')}, x.position, x.name"),
        "document_segments": rows("document_segments", "s", f"where s.dataset_id = any({ds})",
                                  f"{order_ds.format(alias='s')}, {doc_pos.format(alias='s')}, s.position"),
        "child_chunks": rows("child_chunks", "c", f"where c.dataset_id = any({ds})",
                             f"{order_ds.format(alias='c')}, {doc_pos.format(alias='c')}, {seg_pos.format(alias='c')}, c.position"),
        "dataset_keyword_tables": rows("dataset_keyword_tables", "k", f"where k.dataset_id = any({ds})", order_ds.format(alias="k")),
        "dataset_metadatas": rows("dataset_metadatas", "m", f"where m.dataset_id = any({ds})",
                                  f"{order_ds.format(alias='m')}, m.name, m.type"),
        "dataset_metadata_bindings": rows(
            "dataset_metadata_bindings", "b", f"where b.dataset_id = any({ds})",
            f"{order_ds.format(alias='b')}, (select name from public.dataset_metadatas m2 where m2.id = b.metadata_id), "
            f"{doc_pos.format(alias='b')}"),
        "dataset_queries": rows("dataset_queries", "q", f"where q.dataset_id = any({ds})",
                                f"{order_ds.format(alias='q')}, q.created_at, q.content, q.source"),
        "dataset_auto_disable_logs": rows("dataset_auto_disable_logs", "a", f"where a.dataset_id = any({ds})",
                                          f"{order_ds.format(alias='a')}, {doc_pos.format(alias='a')}"),
        "document_segment_summaries": rows("document_segment_summaries", "u", f"where u.dataset_id = any({ds})",
                                           f"{order_ds.format(alias='u')}, {doc_pos.format(alias='u')}, u.summary_content"),
        "external_knowledge_bindings": rows("external_knowledge_bindings", "e", f"where e.dataset_id = any({ds})",
                                            order_ds.format(alias="e")),
        "embedding_cache": (
            "(select json_agg(json_build_object('dataset', z.dataset_id, 'hashes', z.hashes, 'cached', z.cached) "
            f"order by array_position({ds}, z.dataset_id)) from ("
            "  select d.id as dataset_id, count(distinct h.hash) as hashes,"
            "         count(distinct h.hash) filter (where exists (select 1 from public.embeddings e"
            "              where e.hash = h.hash and e.model_name = d.embedding_model"
            "                and e.provider_name = d.embedding_model_provider)) as cached"
            "  from public.datasets d"
            "  left join (select dataset_id, index_node_hash as hash from public.document_segments where index_node_hash is not null"
            "             union all select dataset_id, index_node_hash from public.child_chunks where index_node_hash is not null) h"
            "    on h.dataset_id = d.id"
            f"  where d.id = any({ds}) and d.indexing_technique = 'high_quality' group by d.id) z)"
        ),
    }
    sql = "select json_build_object(" + ", ".join(f"'{k}', {v}" for k, v in parts.items()) + ");\n"
    return json.loads(_psql(profile, sql) or "{}")


def _weaviate(profile, classes: list[str]) -> dict:
    if not classes:
        return {}
    w = profile["weaviate"]
    args = [w["url"], json.dumps(classes), w["key_env"], w.get("key") or ""]
    if w.get("exec"):
        cmd = ["docker", "exec", "-i", w["exec"], "python", "-I", "-", *args]
    else:
        cmd = ["python3", "-I", "-", *args]
    out = subprocess.run(cmd, input=WEAVIATE_SCRIPT, text=True, capture_output=True, check=True).stdout
    return json.loads(out)


def class_name(dataset: dict) -> str:
    struct = dataset.get("index_struct")
    if isinstance(struct, str) and struct:
        try:
            prefix = (json.loads(struct).get("vector_store") or {}).get("class_prefix")
            if prefix:
                return prefix
        except ValueError:
            pass
    return "Vector_index_" + dataset["id"].replace("-", "_") + "_Node"


def _flatten(row: dict) -> dict:
    """Timestamps become `<column>_set` flags, JSON stored as text is parsed, durations dropped."""
    out = {}
    for key, value in row.items():
        if key in DROP_COLUMNS:
            continue
        if key.endswith("_at"):
            out[f"{key}_set"] = value is not None
            continue
        if key in ("rules", "keyword_table", "data_source_info", "index_struct", "settings") and isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        out[key] = value
    return out


def _keyword_table(row: dict) -> dict:
    """{"__type__", "__data__": {"index_id", "summary", "table": {keyword: [node ids]}}}: lists as sorted sets."""
    table = row.get("keyword_table")
    if isinstance(table, dict):
        data = table.get("__data__") or {}
        inner = data.get("table")
        if isinstance(inner, dict):
            data = {**data, "table": {k: sorted(v) for k, v in sorted(inner.items())}}
            table = {**table, "__data__": data}
        row = {**row, "keyword_table": table}
    return row


def clear_keys(profile_name: str, patterns: list[str]) -> int:
    """Delete the target's Redis keys matching the patterns (test setup: rate-limit windows a flow starts from), in
    whatever key prefix the backend uses (a pattern is matched anywhere in the key)."""
    container = PROFILES[profile_name]["redis_container"]
    cli = 'redis-cli ${REDIS_PASSWORD:+-a "$REDIS_PASSWORD"} --no-auth-warning'
    script = (f'for p in "$@"; do {cli} --scan --pattern "*$p" '
              f'| while read k; do {cli} del "$k" >/dev/null; echo "$k"; done; done')
    auth = _redis_password(container)
    extra = ["-e", f"REDISCLI_AUTH={auth}"] if auth else []
    done = subprocess.run(["docker", "exec", *extra, container, "sh", "-c", script, "sh", *patterns], capture_output=True, text=True,
                          check=True)
    # the pipeline's status is the loop's: a refused scan (a password the call lacks) only shows on stderr
    if "NOAUTH" in done.stderr or "ERR" in done.stderr:
        raise RuntimeError(f"clearing Redis keys on {container} failed: {done.stderr.strip()[:200]}")
    return len(done.stdout.split())


def _redis_password(container: str) -> str | None:
    """The password a Redis container was started with on its command line (`--requirepass <password>`), for a
    container that does not also hold it as REDIS_PASSWORD (HCC-BE's dev stack)."""
    found = subprocess.run(["docker", "inspect", container, "--format", "{{json .Config.Env}}\t{{json .Config.Cmd}}"],
                           capture_output=True, text=True, check=True).stdout
    env, _, cmd = found.partition("\t")
    if any(item.startswith("REDIS_PASSWORD=") for item in json.loads(env or "[]")):
        return None
    words = " ".join(json.loads(cmd or "[]") or []).split()
    return words[words.index("--requirepass") + 1] if "--requirepass" in words[:-1] else None


def execute(profile_name: str, statement: str) -> str:
    """Run a SQL statement on the target's database (data preparation for a job step)."""
    return _psql(PROFILES[profile_name], statement.rstrip().rstrip(";") + ";\n")


# ------------------------------------------------------------------ table rows and mail (Phase 7)

MAIL_API = os.environ.get("PARITY_FAKE_SMTP", "http://127.0.0.1:8095")
UUID_TEXT = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.I)
SAFE_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


def _parse_text(value):
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


# Row keys that differ between two runs creating the same rows: they do not decide the order (yd rec-2:
# two trigger logs swapped places by their elapsed_time).
UNORDERED_KEYS = ("elapsed_time",)


def _row_key(row: dict) -> str:
    """Rows are ordered by their content with ids, tokens and timings blanked out: two runs create the same
    rows with different random ids and tokens, and the order decides how ids are numbered when compared."""
    plain = {k: v for k, v in row.items() if "token" not in k and k not in UNORDERED_KEYS} if isinstance(row, dict) else row
    return UUID_TEXT.sub("<id>", json.dumps(plain, ensure_ascii=False, sort_keys=True, default=str))


def _rows(profile, selectors: list[dict]) -> list[dict]:
    """Scope `rows`: [{"table", "column", "ids", "columns"?, "count"?}] -> the rows of each table whose
    column is one of the ids (only `columns` when given; only the number of rows with count=true)."""
    out = []
    for sel in selectors:
        table, column = sel["table"], sel.get("column", "id")
        if not (SAFE_NAME.match(table) and SAFE_NAME.match(column)) or not all(SAFE_NAME.match(c) for c in sel.get("columns") or []):
            raise ValueError(f"bad table selector {sel}")
        ids = [str(i) for i in sel.get("ids") or []]
        literal = "ARRAY[" + ",".join("'" + i.replace("'", "''") + "'" for i in ids) + "]::text[]"
        where = f"where t.{column}::text = any({literal})"
        if sel.get("count"):
            sql = f"select count(*) from public.{table} t {where};\n"
            out.append({"table": table, "column": column, "count": int(_psql(profile, sql).strip() or 0)})
            continue
        projected = "to_jsonb(t)" if not sel.get("columns") else "jsonb_build_object(" + ", ".join(
            f"'{c}', t.{c}" for c in sel["columns"]) + ")"
        sql = f"select coalesce(json_agg({projected}), '[]'::json) from public.{table} t {where};\n"
        rows = [_flatten({k: _parse_text(v) for k, v in r.items()}) for r in json.loads(_psql(profile, sql) or "[]")]
        out.append({"table": table, "column": column, "rows": sorted(rows, key=_row_key)})
    return out


def _mail(recipients, values=None) -> list[dict]:
    """Scope `mail`: messages the fake SMTP server caught (all, or those to one of the recipients).

    Scope `mail_values` (a list of strings): the mail text is each backend's own wording (Dify's HTML
    templates, HCC-BE's own templates), so a message is reduced to its sender, recipients and which of
    the given values (the code, token, names the job was called with) it carries, in its subject or body.
    """
    import html as html_mod

    import httpx

    messages = httpx.get(f"{MAIL_API}/messages", timeout=10).json()
    if isinstance(recipients, list):
        wanted = {r.lower() for r in recipients}
        messages = [m for m in messages if wanted & {t.lower() for t in m.get("to") or []}]
    if values is not None:
        reduced = []
        for m in messages:
            text = html_mod.unescape(" ".join(str(m.get(k) or "") for k in ("subject", "text", "html")))
            reduced.append({"from": m.get("from"), "to": m.get("to"), "values": [v for v in values if str(v) in text]})
        messages = reduced
    return sorted(messages, key=_row_key)


TRACES_API = os.environ.get("PARITY_TRACES_API", "http://127.0.0.1:8093")
TRACE_ID_KEYS = {"trace_id", "span_id", "parent_span_id", "traceId", "spanId", "parentSpanId", "id", "observation_id", "run_id",
                 "parent_run_id", "dotted_order", "trace_id_hex"}
TIME_KEYS = {"start_time_unix_nano", "end_time_unix_nano", "time_unix_nano", "startTimeUnixNano", "endTimeUnixNano", "timestamp",
             "start_time", "end_time", "startTime", "endTime", "created_at", "updated_at", "completion_start_time"}


def _strip_trace_values(value):
    """Ids and times of a trace export differ on every run: kept as whether they are set."""
    if isinstance(value, dict):
        return {k: (bool(v) if (k in TRACE_ID_KEYS or k in TIME_KEYS) and not isinstance(v, (dict, list)) else _strip_trace_values(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_trace_values(v) for v in value]
    return value


def _traces(providers) -> list[dict]:
    """Scope `traces`: the calls the fake tracing providers received (fake-http/tracing.py), of the given providers
    (or all), ids and times reduced, sorted by provider, method and path."""
    import httpx

    calls = httpx.get(f"{TRACES_API}/__traces__", timeout=10).json()
    if isinstance(providers, list):
        calls = [c for c in calls if c.get("provider") in providers]
    calls = [_strip_trace_values(c) for c in calls]
    return sorted(calls, key=lambda c: (c.get("provider"), c.get("method"), c.get("path"), json.dumps(c.get("body"), sort_keys=True)))


OTEL_METRICS = ("http.server.active_requests", "http.server.duration", "http.server.response.count")


def _otel(spec: dict) -> dict:
    """Scope `otel`: what a backend's own OpenTelemetry export (OTLP over HTTP to the fake provider spec["provider"])
    says about the requests under spec["prefix"]. The web framework and its database layer differ between backends, so
    only what both state is kept: the resource's keys and its service and environment names, one entry per server span
    (name, method, route, status, whether the tenant and user are named) and per counted response, and the names of the
    HTTP metrics."""
    import httpx

    def values(attributes) -> dict:
        return {a["key"]: next(iter(a["value"].values()), None) for a in attributes or []}

    calls = [c for c in httpx.get(f"{TRACES_API}/__traces__", timeout=10).json() if c.get("provider") == spec["provider"]]
    prefix = spec.get("prefix", "/")
    resource_keys, resource_names, spans, metric_names, responses = set(), {}, set(), set(), set()
    for call in calls:
        otlp = (call.get("body") or {}).get("otlp") or {}
        for group in otlp.get("resource_spans", []) + otlp.get("resource_metrics", []):
            attrs = values((group.get("resource") or {}).get("attributes"))
            resource_keys.update(attrs)
            resource_names.update({k: attrs[k] for k in ("service.name", "deployment.environment.name") if k in attrs})
        for group in otlp.get("resource_spans", []):
            for scope_spans in group.get("scope_spans", []):
                for span in scope_spans.get("spans", []):
                    attrs = values(span.get("attributes"))
                    if span.get("kind") != "SPAN_KIND_SERVER" or not str(attrs.get("http.target", "")).startswith(prefix):
                        continue
                    spans.add((span.get("name"), attrs.get("http.method"), attrs.get("http.route"), str(attrs.get("http.status_code")),
                               "dify.tenant_id" in attrs, "gen_ai.user.id" in attrs))
        for group in otlp.get("resource_metrics", []):
            for scope_metrics in group.get("scope_metrics", []):
                for metric in scope_metrics.get("metrics", []):
                    if metric.get("name") not in OTEL_METRICS:
                        continue
                    metric_names.add(metric["name"])
                    if metric["name"] != "http.server.response.count":
                        continue
                    for point in (metric.get("sum") or {}).get("data_points", []):
                        attrs = values(point.get("attributes"))
                        if str(attrs.get("http.route", "")).startswith(prefix):
                            responses.add((attrs.get("http.route"), attrs.get("http.request.method"), attrs.get("status_code"),
                                           attrs.get("status_class")))
    out = {"resource_keys": sorted(resource_keys), "resource": resource_names,
           "server_spans": [list(s) for s in sorted(spans, key=str)], "metrics": sorted(metric_names),
           "responses": [list(r) for r in sorted(responses, key=str)]}
    if spec.get("transport"):
        # where the exports went and with which credentials (OTLP_TRACE_ENDPOINT, OTLP_METRIC_ENDPOINT, OTLP_API_KEY)
        out["paths"] = sorted({c.get("path") for c in calls})
        out["authorization"] = sorted({(c.get("headers") or {}).get("authorization", "") for c in calls})
    return out


def reset_traces():
    import httpx

    httpx.post(f"{TRACES_API}/__traces__/reset", timeout=10)


def reset_mail():
    import httpx

    httpx.post(f"{MAIL_API}/reset", timeout=10)


def snapshot(profile_name: str, scope: dict) -> dict:
    if "service" in scope:  # direct calls to the agent sandbox or backend (paritylib/services.py)
        from . import services

        return services.snapshot(profile_name, scope)
    profile = PROFILES[profile_name]
    if "datasets" not in scope and ("rows" in scope or "mail" in scope or "traces" in scope or "otel" in scope):
        data: dict = {}
        if "otel" in scope:
            data["otel"] = _otel(scope["otel"])
        if scope.get("rows"):
            data["rows"] = _rows(profile, scope["rows"])
        if "mail" in scope:
            data["mail"] = _mail(scope["mail"], scope.get("mail_values"))
        if "traces" in scope:
            data["traces"] = _traces(scope["traces"])
        return data
    dataset_ids = [str(i) for i in scope.get("datasets") or []]
    data = _query(profile, dataset_ids)
    for key, value in list(data.items()):
        if isinstance(value, list):
            data[key] = [_flatten(r) if isinstance(r, dict) and key != "embedding_cache" else r for r in value]
    data["dataset_keyword_tables"] = [_keyword_table(r) for r in data.get("dataset_keyword_tables") or []]
    present = {d["id"]: d for d in data.get("datasets") or []}
    classes = {i: class_name(present[i]) if i in present else "Vector_index_" + i.replace("-", "_") + "_Node" for i in dataset_ids}
    found = _weaviate(profile, list(dict.fromkeys(classes.values())))
    position = {d["id"]: n for n, d in enumerate(data.get("documents") or [])}
    vectors = []
    for dataset_id in dataset_ids:
        info = found.get(classes[dataset_id])
        if info is None:
            vectors.append({"dataset": dataset_id, "class": classes[dataset_id], "exists": False})
            continue
        objects = sorted(info["objects"], key=lambda o: (position.get(str(o["properties"].get("document_id")), 1 << 30),
                                                         str(o["properties"].get("text")), str(o["properties"].get("doc_hash"))))
        vectors.append({"dataset": dataset_id, "class": classes[dataset_id], "exists": True, "schema": info["schema"],
                        "count": len(objects), "objects": objects})
    data["weaviate"] = vectors
    # Rows and mail may come with a knowledge scope (a scheduled job that disables documents and mails the owner).
    if scope.get("rows"):
        data["rows"] = _rows(profile, scope["rows"])
    if "mail" in scope:
        data["mail"] = _mail(scope["mail"], scope.get("mail_values"))
    return data


def settled_snapshot(profile_name: str, scope: dict, timeout: float = SETTLE_TIMEOUT) -> dict:
    """Snapshot once two consecutive snapshots agree (background tasks have finished); a service probe runs once."""
    if "service" in scope:
        return snapshot(profile_name, scope)
    started, last = time.time(), None
    while True:
        current = snapshot(profile_name, scope)
        if current == last or time.time() - started > timeout:
            return current
        last = current
        time.sleep(SETTLE_INTERVAL)


def _node_labels(snap: dict) -> dict[str, str]:
    """index node id -> "<document position>.<segment position>[.<child position>]" of the snapshot."""
    documents = {d["id"]: d.get("position") for d in snap.get("documents") or []}
    segments = {}
    labels = {}
    for s in snap.get("document_segments") or []:
        segments[s["id"]] = f"{documents.get(s.get('document_id'))}.{s.get('position')}"
        if s.get("index_node_id"):
            labels[s["index_node_id"]] = segments[s["id"]]
    for c in snap.get("child_chunks") or []:
        if c.get("index_node_id"):
            labels[c["index_node_id"]] = f"{segments.get(c.get('segment_id'))}.{c.get('position')}"
    return labels


def canonical(snap: dict) -> dict:
    """Class names carry dataset ids with underscores: written as uuids so they number like ids. Vector
    objects are ordered by the position of their chunk (several chunks can share a text), and the
    keyword table refers to chunks by position instead of index node id, so neither depends on the
    order in which ids are numbered. Process rules created in the same second with the same settings
    differ only by id; they are ordered by the first document that uses them (k rec-2 replay into
    HCC-BE: the database returned two such rules in either order). Scoped rows are ordered again by
    content without timings."""
    labels = _node_labels(snap)
    first_use: dict[str, int] = {}
    for doc in snap.get("documents") or []:
        rule = str(doc.get("dataset_process_rule_id"))
        first_use[rule] = min(first_use.get(rule, 1 << 30), doc.get("position") or 1 << 30)
    if rules := snap.get("dataset_process_rules"):
        datasets = list(dict.fromkeys(str(r.get("dataset_id")) for r in rules))
        snap["dataset_process_rules"] = sorted(
            rules, key=lambda r: (datasets.index(str(r.get("dataset_id"))), first_use.get(str(r.get("id")), 1 << 30)))

    def order(obj):
        label = labels.get(str(obj.get("id")), "")
        return [int(n) if n.isdigit() else 1 << 30 for n in label.split(".")] if label else [1 << 30], str(obj["properties"].get("text"))

    for vectors in snap.get("weaviate") or []:
        if vectors.get("objects"):
            vectors["objects"] = sorted(vectors["objects"], key=order)
    for table_rows in snap.get("rows") or []:  # recordings taken before the order ignored timings
        if isinstance(table_rows.get("rows"), list):
            table_rows["rows"] = sorted(table_rows["rows"], key=_row_key)
    for row in snap.get("dataset_keyword_tables") or []:
        table = ((row.get("keyword_table") or {}).get("__data__") or {}).get("table")
        if isinstance(table, dict):
            for word, ids in table.items():
                table[word] = sorted(labels.get(i, i) for i in ids)
    text = json.dumps(snap, ensure_ascii=False, sort_keys=True)
    return json.loads(UNDERSCORE_UUID.sub(lambda m: "-".join(m.groups()).lower(), text))


def profile_for(target: str) -> str:
    return "hcc" if ":8000" in target else "dify"


__all__ = ["PROFILES", "snapshot", "settled_snapshot", "canonical", "profile_for", "execute", "reset_mail", "reset_traces", "Path"]
