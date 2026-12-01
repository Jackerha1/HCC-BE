"""Copy the Weaviate classes of Dify's knowledge bases into a replay target's Weaviate.

A replay target seeded by `import-state` has Dify's dataset, document and segment rows, but its own
Weaviate is empty, so retrieval on those datasets finds nothing. `export-state` therefore also saves
every high-quality dataset's class (schema, then one line per object with its properties and vector),
and `import-state` recreates those classes in the target. Vectors are copied as Dify stored them, so
retrieval scores on the target are computed from the same numbers.

The file is JSON lines, gzipped: {"class", "schema"} opens a class, {"class", "id", "properties",
"vector" or "vectors"} is one object. Objects are written to the target in the order Dify indexed them
(document, segment, then child chunk position, read from the target's rows): Weaviate breaks score
ties between identical texts by insertion order, and identical child chunks are common (flow c,
question 5 of the acceptance set: three chunks with the same text in three segments).
"""

import gzip
import json
import subprocess

import httpx

from . import state

PAGE = 200
BATCH = 100

EXPORT_SCRIPT = r'''
import json, os, sys, urllib.error, urllib.request
base, classes, key_env, key, page = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5])
key = os.environ.get(key_env) or key
def call(path):
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        return json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as exc:
        return {"__status__": exc.code}
for cls in classes:
    schema = call("/v1/schema/" + cls)
    if "__status__" in schema:
        continue
    print(json.dumps({"class": cls, "schema": schema}))
    after = None
    while True:
        query = "/v1/objects?class=%s&limit=%d&include=vector%s" % (cls, page, "&after=" + after if after else "")
        objects = call(query).get("objects") or []
        for o in objects:
            line = {"class": cls, "id": o["id"], "properties": o.get("properties") or {}}
            for field in ("vector", "vectors"):
                if o.get(field):
                    line[field] = o[field]
            print(json.dumps(line))
        if len(objects) < page:
            break
        after = objects[-1]["id"]
'''


def dataset_classes(profile: dict) -> list[str]:
    """Class names of the high-quality datasets in the profile's database."""
    rows = state._psql(profile, "select coalesce(json_agg(json_build_object('id', id, 'index_struct', index_struct) order by id), '[]') "
                                "from public.datasets where indexing_technique = 'high_quality';\n")
    return list(dict.fromkeys(state.class_name(row) for row in json.loads(rows or "[]")))


def export(profile: dict, out) -> dict:
    """Stream the profile's dataset classes into `out` (gzip). Returns {class: object count}."""
    w = profile["weaviate"]
    args = [w["url"], json.dumps(dataset_classes(profile)), w["key_env"], w.get("key") or "", str(PAGE)]
    cmd = ["docker", "exec", "-i", w["exec"], "python", "-I", "-", *args] if w.get("exec") else ["python3", "-I", "-", *args]
    counts: dict[str, int] = {}
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc, gzip.open(out, "wt") as sink:
        assert proc.stdin and proc.stdout
        proc.stdin.write(EXPORT_SCRIPT)
        proc.stdin.close()
        for line in proc.stdout:
            item = json.loads(line)
            counts.setdefault(item["class"], 0)
            if "schema" not in item:
                counts[item["class"]] += 1
            sink.write(line)
    if proc.returncode:
        raise SystemExit(f"Weaviate export failed (exit {proc.returncode})")
    return counts


def _client(profile: dict) -> httpx.Client:
    w = profile["weaviate"]
    if w.get("exec"):
        raise SystemExit("import into a Weaviate reachable from this machine only (the hcc profile)")
    headers = {"Authorization": f"Bearer {w['key']}"} if w.get("key") else {}
    return httpx.Client(base_url=w["url"], headers=headers, timeout=120)


def _flush(client: httpx.Client, batch: list[dict]):
    if not batch:
        return
    resp = client.post("/v1/batch/objects", json={"objects": batch})
    resp.raise_for_status()
    errors = [r["result"]["errors"] for r in resp.json() if (r.get("result") or {}).get("errors")]
    if errors:
        raise SystemExit(f"Weaviate rejected {len(errors)} objects: {json.dumps(errors[0])[:300]}")
    batch.clear()


def index_order(profile: dict, cls: str) -> dict[str, tuple]:
    """index_node_id -> (document, segment, child chunk position) for the dataset of class `cls`."""
    match = state.UNDERSCORE_UUID.search(cls)
    if not match:
        return {}
    dataset = "-".join(match.groups()).lower()
    sql = ("select coalesce(json_agg(json_build_array(n, dp, sp, cp)), '[]') from ("
           "select c.index_node_id n, d.position dp, s.position sp, c.position cp from public.child_chunks c "
           "join public.document_segments s on s.id = c.segment_id join public.documents d on d.id = c.document_id "
           f"where c.dataset_id = '{dataset}' union all "
           "select s.index_node_id, d.position, s.position, 0 from public.document_segments s "
           f"join public.documents d on d.id = s.document_id where s.dataset_id = '{dataset}') z;\n")
    return {row[0]: tuple(row[1:]) for row in json.loads(state._psql(profile, sql) or "[]") if row[0]}


def _write_class(client: httpx.Client, schema: dict, lines: list[str], order: dict[str, tuple]) -> int:
    client.delete(f"/v1/schema/{schema['class']}")
    client.post("/v1/schema", json=schema).raise_for_status()
    last = (1 << 30,)

    def key(line: str):
        item = json.loads(line)
        doc_id = (item["properties"] or {}).get("doc_id")
        return order.get(doc_id, last), str(doc_id)

    batch: list[dict] = []
    for line in sorted(lines, key=key):
        item = json.loads(line)
        batch.append({k: item[k] for k in ("class", "id", "properties", "vector", "vectors") if k in item})
        if len(batch) >= BATCH:
            _flush(client, batch)
    _flush(client, batch)
    return len(lines)


def load(profile: dict, source) -> dict:
    """Recreate each class of `source` in the profile's Weaviate (dropping any class of that name first),
    after the rows were loaded (the insertion order comes from them)."""
    counts: dict[str, int] = {}
    schema: dict | None = None
    pending: list[str] = []
    with _client(profile) as client, gzip.open(source, "rt") as lines:
        for line in lines:
            item = json.loads(line)
            if "schema" in item:
                if schema is not None:
                    counts[schema["class"]] = _write_class(client, schema, pending, index_order(profile, schema["class"]))
                schema, pending = item["schema"], []
                continue
            pending.append(line)
        if schema is not None:
            counts[schema["class"]] = _write_class(client, schema, pending, index_order(profile, schema["class"]))
    return counts
