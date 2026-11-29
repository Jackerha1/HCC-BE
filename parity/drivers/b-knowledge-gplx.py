"""Flow (b): GPLX knowledge base in the three chunking modes. See flows/b-knowledge-gplx.md."""

PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
DOC_NAME = "12_2025_TT-BCA.txt"  # smallest GPLX document (Thông tư 12/2025/TT-BCA)
QUERY = "Hồ sơ đổi giấy phép lái xe gồm những gì?"
PRE = [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": False}]

MODES = {
    "automatic": ({"mode": "automatic"}, "text_model"),
    "custom": ({"mode": "custom", "rules": {"pre_processing_rules": PRE,
                                            "segmentation": {"separator": "\n§§§\n", "max_tokens": 1000, "chunk_overlap": 50}}}, "text_model"),
    "hierarchical": ({"mode": "hierarchical", "rules": {"pre_processing_rules": PRE,
                                                        "segmentation": {"separator": "\n§§§\n", "max_tokens": 4000},
                                                        "parent_mode": "paragraph",
                                                        "subchunk_segmentation": {"separator": "\n", "max_tokens": 512, "chunk_overlap": 0}}},
                     "hierarchical_model"),
}
RETRIEVAL = {
    "search_method": "semantic_search", "reranking_enable": True,
    "reranking_model": {"reranking_provider_name": PROVIDER, "reranking_model_name": "cohere/rerank-v3.5"},
    "reranking_mode": "reranking_model", "top_k": 4, "score_threshold_enabled": False, "score_threshold": None,
}


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    created = []
    try:
        for mode, (process_rule, doc_form) in MODES.items():
            c.step(f"{mode}:upload")
            with open(ctx.kb_docs / DOC_NAME, "rb") as fh:
                file_id = c.post("/console/api/files/upload", files={"file": (DOC_NAME, fh, "text/plain")}, data={"source": "datasets"}).json()["id"]
            info_list = {"data_source_type": "upload_file", "file_info_list": {"file_ids": [file_id]}}

            c.step(f"{mode}:estimate")
            c.post("/console/api/datasets/indexing-estimate", json={"info_list": info_list, "process_rule": process_rule,
                                                                    "indexing_technique": "high_quality", "doc_form": doc_form,
                                                                    "doc_language": "Vietnamese"})

            c.step(f"{mode}:init")
            init = c.post("/console/api/datasets/init", json={
                "data_source": {"type": "upload_file", "info_list": info_list}, "indexing_technique": "high_quality",
                "process_rule": process_rule, "doc_form": doc_form, "doc_language": "Vietnamese",
                "embedding_model": "baai/bge-m3", "embedding_model_provider": PROVIDER, "retrieval_model": RETRIEVAL,
            }).json()
            dataset_id, batch = init["dataset"]["id"], init["batch"]
            created.append(dataset_id)
            c.patch(f"/console/api/datasets/{dataset_id}", json={"name": f"parity {mode} {ctx.nonce}"})

            c.step(f"{mode}:indexing")
            c.poll(f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status",
                   lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=3)

            c.step(f"{mode}:inspect")
            c.get(f"/console/api/datasets/{dataset_id}")
            docs = c.get(f"/console/api/datasets/{dataset_id}/documents", params={"page": 1, "limit": 20}).json()["data"]
            document_id = docs[0]["id"]
            c.get(f"/console/api/datasets/{dataset_id}/documents/{document_id}")
            c.get("/console/api/datasets/process-rule", params={"document_id": document_id})
            segments = c.get(f"/console/api/datasets/{dataset_id}/documents/{document_id}/segments",
                             params={"page": 1, "limit": 10}).json()["data"]
            if doc_form == "hierarchical_model" and segments:
                c.get(f"/console/api/datasets/{dataset_id}/documents/{document_id}/segments/{segments[0]['id']}/child_chunks",
                      params={"page": 1, "limit": 10})

            c.step(f"{mode}:hit-testing")
            c.post(f"/console/api/datasets/{dataset_id}/hit-testing", json={"query": QUERY, "retrieval_model": RETRIEVAL})
    finally:
        for dataset_id in created:
            c.step("cleanup")
            c.delete(f"/console/api/datasets/{dataset_id}")
