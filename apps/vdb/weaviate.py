"""Weaviate vector store (the only vector store of this backend), spoken to over its REST and
GraphQL API.

Layout [Hợp đồng with Dify's data, so a Weaviate written by either backend serves both]:
  * one class per dataset, `<VECTOR_INDEX_NAME_PREFIX>_<dataset id with underscores>_Node`
    (or the class_prefix recorded in datasets.index_struct);
  * created with the properties text, document_id, doc_id, doc_type (text), chunk_index (int),
    is_summary (boolean), original_chunk_id (text) and one self-provided vector named "default";
    other metadata (dataset_id, doc_hash, source, row, page) is added by Weaviate's auto-schema;
  * one object per chunk, its uuid is the chunk's index_node_id, `text` is the chunk content.
"""

import json
import uuid

import httpx
from django.conf import settings

BASE_PROPERTIES = [
    ("text", "text"),
    ("document_id", "text"),
    ("doc_id", "text"),
    ("doc_type", "text"),
    ("chunk_index", "int"),
    ("is_summary", "boolean"),
    ("original_chunk_id", "text"),
]
RETURN_PROPERTIES = ["text", "document_id", "doc_id", "doc_hash", "dataset_id", "doc_type", "source"]


class WeaviateError(RuntimeError):
    pass


def class_name(dataset) -> str:
    struct = getattr(dataset, "index_struct", None)
    if struct:
        try:
            prefix = (json.loads(struct).get("vector_store") or {}).get("class_prefix")
            if prefix:
                return prefix
        except ValueError:
            pass
    return f"{settings.VECTOR_INDEX_NAME_PREFIX}_{str(dataset.id).replace('-', '_')}_Node"


def _client() -> httpx.Client:
    headers = {"Authorization": f"Bearer {settings.WEAVIATE_API_KEY}"} if settings.WEAVIATE_API_KEY else {}
    return httpx.Client(base_url=(settings.WEAVIATE_ENDPOINT or "http://localhost:8080").rstrip("/"), headers=headers, timeout=60)


def _check(resp: httpx.Response) -> dict:
    if resp.status_code >= 400:
        raise WeaviateError(f"weaviate {resp.request.method} {resp.request.url.path}: {resp.status_code} {resp.text[:300]}")
    return resp.json() if resp.content else {}


def class_exists(name: str) -> bool:
    with _client() as client:
        return client.get(f"/v1/schema/{name}").status_code == 200


def ensure_class(name: str) -> None:
    with _client() as client:
        if client.get(f"/v1/schema/{name}").status_code == 200:
            return
        tokenization = settings.WEAVIATE_TOKENIZATION or "word"
        properties = [{"name": n, "dataType": [t], **({"tokenization": tokenization} if t == "text" else {})} for n, t in BASE_PROPERTIES]
        body = {
            "class": name,
            "properties": properties,
            "vectorConfig": {"default": {"vectorizer": {"none": {}}, "vectorIndexType": "hnsw"}},
        }
        resp = client.post("/v1/schema", json=body)
        if resp.status_code == 422 and "already exists" in resp.text:
            return
        _check(resp)


def add(name: str, items: list[dict]) -> None:
    """items: {"id", "properties", "vector"}; written in batches of WEAVIATE_BATCH_SIZE."""
    if not items:
        return
    ensure_class(name)
    size = max(int(settings.WEAVIATE_BATCH_SIZE or 100), 1)
    with _client() as client:
        for start in range(0, len(items), size):
            objects = [
                {"class": name, "id": str(item["id"]), "properties": item["properties"], "vectors": {"default": item["vector"]}}
                for item in items[start : start + size]
            ]
            result = _check(client.post("/v1/batch/objects", json={"objects": objects}))
            errors: list[dict] = [o for o in result if (o.get("result") or {}).get("errors")] if isinstance(result, list) else []
            if errors:
                raise WeaviateError(json.dumps(errors[0]["result"]["errors"])[:300])


def delete_ids(name: str, ids) -> None:
    ids = [str(i) for i in ids if i]
    if not ids:
        return
    with _client() as client:
        if client.get(f"/v1/schema/{name}").status_code != 200:
            return
        for start in range(0, len(ids), 100):
            where = {"path": ["doc_id"], "operator": "ContainsAny", "valueTextArray": ids[start : start + 100]}
            _check(client.request("DELETE", "/v1/batch/objects", json={"match": {"class": name, "where": where}, "output": "minimal"}))


def delete_by_document(name: str, document_id) -> None:
    with _client() as client:
        if client.get(f"/v1/schema/{name}").status_code != 200:
            return
        where = {"path": ["document_id"], "operator": "Equal", "valueText": str(document_id)}
        _check(client.request("DELETE", "/v1/batch/objects", json={"match": {"class": name, "where": where}, "output": "minimal"}))


def drop_class(name: str) -> None:
    with _client() as client:
        resp = client.delete(f"/v1/schema/{name}")
        if resp.status_code not in (200, 404):
            _check(resp)


def exists_ids(name: str, ids) -> set[str]:
    found = set()
    with _client() as client:
        for object_id in ids:
            if client.head(f"/v1/objects/{name}/{object_id}").status_code == 204:
                found.add(str(object_id))
    return found


def _returned(name: str) -> str:
    with _client() as client:
        schema = client.get(f"/v1/schema/{name}")
    present = {p["name"] for p in (schema.json().get("properties") or [])} if schema.status_code == 200 else set()
    return " ".join(p for p in RETURN_PROPERTIES if p in present)


def _where(document_ids: list[str] | None) -> str:
    if document_ids is None:
        return ""
    values = json.dumps([str(i) for i in document_ids])
    return 'where: {path: ["document_id"], operator: ContainsAny, valueText: ' + values + "}"


def _graphql(query: str) -> list[dict]:
    with _client() as client:
        result = _check(client.post("/v1/graphql", json={"query": query}))
    if result.get("errors"):
        raise WeaviateError(json.dumps(result["errors"])[:300])
    data = result.get("data") or {}
    return next(iter((data.get("Get") or {}).values()), None) or []


def _get(name: str, search: str, top_k: int, document_ids, extra: str) -> list[dict]:
    args = f"{search}, limit: {int(top_k)} {_where(document_ids)}"
    return _graphql("{ Get { " + name + "(" + args + ") { " + _returned(name) + " _additional { " + extra + " id } } } }")


def search_vector(name: str, vector: list[float], top_k: int, document_ids: list[str] | None = None) -> list[dict]:
    """Nearest chunks: {"properties", "distance"} ordered by distance."""
    if not class_exists(name):
        return []
    search = "nearVector: {vector: " + json.dumps(vector) + ', targetVectors: ["default"]}'
    return [
        {"properties": {k: v for k, v in row.items() if k != "_additional"}, "distance": row["_additional"]["distance"],
         "id": row["_additional"]["id"]}
        for row in _get(name, search, top_k, document_ids, "distance")
    ]


def search_bm25(name: str, query_text: str, top_k: int, document_ids: list[str] | None = None) -> list[dict]:
    if not class_exists(name):
        return []
    search = "bm25: {query: " + json.dumps(query_text) + ', properties: ["text"]}'
    return [
        {"properties": {k: v for k, v in row.items() if k != "_additional"}, "score": float(row["_additional"]["score"] or 0),
         "id": row["_additional"]["id"]}
        for row in _get(name, search, top_k, document_ids, "score")
    ]


def new_id() -> str:
    return str(uuid.uuid4())
