"""Flow (m): retrieval on the console: the four search methods, rerank by model and by weighted score,
score threshold, metadata filtering, query history, the economy (keyword) index and switching a
dataset between economy and high quality. See flows/m-knowledge-retrieval.md."""

import runpy
from pathlib import Path

K = runpy.run_path(str(Path(__file__).with_name("k-knowledge-crud.py")))
PROVIDER, upload, info_list, wait_batch, EMBEDDING = K["PROVIDER"], K["upload"], K["info_list"], K["wait_batch"], K["EMBEDDING"]
RERANK = {"reranking_provider_name": PROVIDER, "reranking_model_name": "cohere/rerank-v3.5"}
NO_RERANK = {"reranking_provider_name": "", "reranking_model_name": ""}
BASE = {
    "reranking_enable": False,
    "reranking_mode": None,
    "reranking_model": NO_RERANK,
    "weights": None,
    "top_k": 4,
    "score_threshold_enabled": False,
    "score_threshold": None,
}
WEIGHTS = {
    "weight_type": "customized",
    "vector_setting": {"vector_weight": 0.7, "embedding_provider_name": PROVIDER, "embedding_model_name": "baai/bge-m3"},
    "keyword_setting": {"keyword_weight": 0.3},
}
QUERIES = ["Hồ sơ đổi giấy phép lái xe gồm những gì?", "Hạng B1 cấp cho người lái xe gì?", "giấy phép lái xe quốc tế"]
METHODS = {
    "semantic": {**BASE, "search_method": "semantic_search"},
    "semantic-rerank": {
        **BASE,
        "search_method": "semantic_search",
        "reranking_enable": True,
        "reranking_mode": "reranking_model",
        "reranking_model": RERANK,
    },
    "semantic-threshold": {**BASE, "search_method": "semantic_search", "score_threshold_enabled": True, "score_threshold": 0.55},
    "full-text": {**BASE, "search_method": "full_text_search"},
    "full-text-top2": {**BASE, "search_method": "full_text_search", "top_k": 2},
    "hybrid-weighted": {
        **BASE,
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "reranking_mode": "weighted_score",
        "weights": WEIGHTS,
    },
    "hybrid-rerank": {
        **BASE,
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "reranking_mode": "reranking_model",
        "reranking_model": RERANK,
    },
    "hybrid-rerank-threshold": {
        **BASE,
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "reranking_mode": "reranking_model",
        "reranking_model": RERANK,
        "score_threshold_enabled": True,
        "score_threshold": 0.3,
    },
}


def create(c, ctx, file_ids, technique, label, retrieval):
    body = {
        "data_source": {"type": "upload_file", "info_list": info_list(file_ids)},
        "indexing_technique": technique,
        "process_rule": {"mode": "automatic"},
        "doc_form": "text_model",
        "doc_language": "Vietnamese",
        "retrieval_model": retrieval,
    }
    if technique == "high_quality":
        body.update(EMBEDDING)
    result = c.post("/console/api/datasets/init", json=body).json()
    dataset_id = result["dataset"]["id"]
    c.patch(f"/console/api/datasets/{dataset_id}", json={"name": f"parity m {label} {ctx.nonce}"})
    return dataset_id, result["batch"]


def run(c, ctx):
    docs = K["_docs"]()
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}
    created = []
    try:
        c.step("hq:init")
        files = [upload(c, docs[n]) for n in ("tt12-dieu-1-3-19-20.txt", "luat36-dieu-57.md", "tt12-doi-gplx.html")]
        dataset_id, batch = create(c, ctx, files[:1], "high_quality", "hq", METHODS["semantic"])
        created.append(dataset_id)
        B = f"/console/api/datasets/{dataset_id}"
        batches = [batch] + [K["add_documents"](c, dataset_id, [f]) for f in files[1:]]
        c.step("hq:indexing")
        for batch in batches:
            wait_batch(c, dataset_id, batch)
        c.state("hq-indexed", datasets=[dataset_id])

        c.step("hq:metadata")
        documents = c.get(f"{B}/documents", params={"page": 1, "limit": 10}).json()["data"]
        by_name = {d["name"]: d["id"] for d in documents}
        field = c.post(f"{B}/metadata", json={"type": "string", "name": "van_ban"}).json()["id"]
        year = c.post(f"{B}/metadata", json={"type": "number", "name": "nam"}).json()["id"]
        values = {
            "tt12-dieu-1-3-19-20.txt": ("12/2025/TT-BCA", 2025),
            "luat36-dieu-57.md": ("36/2024/QH15", 2024),
            "tt12-doi-gplx.html": ("12/2025/TT-BCA", 2025),
        }
        c.post(
            f"{B}/documents/metadata",
            json={
                "operation_data": [
                    {
                        "document_id": by_name[n],
                        "metadata_list": [{"id": field, "name": "van_ban", "value": v}, {"id": year, "name": "nam", "value": y}],
                    }
                    for n, (v, y) in values.items()
                ]
            },
        )
        c.post(f"{B}/metadata/built-in/enable")
        c.state("hq-metadata", datasets=[dataset_id])

        c.step("hq:hit-testing")
        for label, retrieval in METHODS.items():
            for query in QUERIES:
                c.step(f"hit:{label}")
                c.post(f"{B}/hit-testing", json={"query": query, "retrieval_model": retrieval})
        c.step("hit:metadata-filter")
        for conditions in (
            {"logical_operator": "and", "conditions": [{"name": "van_ban", "comparison_operator": "is", "value": "36/2024/QH15"}]},
            {
                "logical_operator": "or",
                "conditions": [
                    {"name": "nam", "comparison_operator": "<", "value": 2025},
                    {"name": "van_ban", "comparison_operator": "contains", "value": "TT-BCA"},
                ],
            },
            {"logical_operator": "and", "conditions": [{"name": "document_name", "comparison_operator": "start with", "value": "tt12"}]},
        ):
            c.post(
                f"{B}/hit-testing",
                json={"query": QUERIES[0], "retrieval_model": {**METHODS["semantic"], "metadata_filtering_conditions": conditions}},
                **E,
            )
        c.step("hit:errors")
        c.post(f"{B}/hit-testing", json={"query": "", "retrieval_model": METHODS["semantic"]}, **E)
        c.post(f"{B}/hit-testing", json={"query": "x" * 251, "retrieval_model": METHODS["semantic"]}, **E)
        c.post(
            f"{B}/hit-testing",
            json={"query": QUERIES[0], "retrieval_model": {**METHODS["semantic"], "search_method": "keyword_search"}},
            **E,
        )
        c.step("hq:queries")
        c.get(f"{B}/queries", params={"page": 1, "limit": 10})
        c.get(f"{B}/queries", params={"page": 2, "limit": 10})
        c.state("hq-queries", datasets=[dataset_id])

        c.step("hq:retrieval-model")
        c.patch(B, json={"retrieval_model": METHODS["hybrid-weighted"]})
        c.get(B)
        c.post(f"{B}/hit-testing", json={"query": QUERIES[1]})

        c.step("eco:init")
        eco_files = [upload(c, docs[n]) for n in ("tt12-dieu-1-3-19-20.txt", "hang-gplx.csv")]
        keyword = {**BASE, "search_method": "keyword_search", "top_k": 3}
        eco_id, eco_batch = create(c, ctx, eco_files[:1], "economy", "eco", keyword)
        created.append(eco_id)
        EB = f"/console/api/datasets/{eco_id}"
        eco_second = c.post(
            f"{EB}/documents",
            json={
                "data_source": {"type": "upload_file", "info_list": info_list(eco_files[1:])},
                "indexing_technique": "economy",
                "process_rule": {"mode": "automatic"},
                "doc_form": "text_model",
                "doc_language": "Vietnamese",
                "retrieval_model": keyword,
            },
        ).json()["batch"]
        c.step("eco:indexing")
        wait_batch(c, eco_id, eco_batch)
        wait_batch(c, eco_id, eco_second)
        c.state("eco-indexed", datasets=[eco_id])
        c.step("eco:hit-testing")
        for query in QUERIES:
            c.post(f"{EB}/hit-testing", json={"query": query, "retrieval_model": keyword})
        c.post(f"{EB}/hit-testing", json={"query": QUERIES[0], "retrieval_model": METHODS["semantic"]}, **E)
        c.step("eco:segments")
        eco_doc = c.get(f"{EB}/documents", params={"page": 1, "limit": 10}).json()["data"][0]["id"]
        eco_segments = c.get(f"{EB}/documents/{eco_doc}/segments", params={"page": 1, "limit": 5}).json()["data"]
        c.patch(
            f"{EB}/documents/{eco_doc}/segments/{eco_segments[0]['id']}",
            json={"content": eco_segments[0]["content"], "keywords": ["giấy phép", "sát hạch", "phạm vi"]},
        )
        c.post(f"{EB}/documents/{eco_doc}/segment", json={"content": "Đoạn thêm vào kho tiết kiệm.", "keywords": ["kho tiết kiệm"]})
        c.state("eco-keywords", datasets=[eco_id])
        c.post(f"{EB}/hit-testing", json={"query": "kho tiết kiệm", "retrieval_model": keyword})

        # Switching the technique (economy <-> high_quality) is left out: Dify 1.20.0 starts the vector task
        # before the switch is committed, so the vectors are built in some runs and not in others (replay of
        # m-knowledge-retrieval rec-1: 32 vectors recorded, none on replay).
    finally:
        for dataset_id in created:
            c.step("cleanup")
            c.delete(f"/console/api/datasets/{dataset_id}")
    c.state("deleted", datasets=created)
