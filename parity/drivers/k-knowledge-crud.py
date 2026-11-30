"""Flow (k): knowledge base CRUD on the console with small documents of every file type.
See flows/k-knowledge-crud.md."""

import importlib.util
from pathlib import Path

PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
EMBEDDING = {"embedding_model": "baai/bge-m3", "embedding_model_provider": PROVIDER}
PRE = [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": False}]
PRE_URLS = [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": True}]
SEMANTIC = {
    "search_method": "semantic_search",
    "reranking_enable": False,
    "reranking_mode": None,
    "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
    "weights": None,
    "top_k": 3,
    "score_threshold_enabled": False,
    "score_threshold": None,
}
MIME = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".html": "text/html",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}
# Extra preview rules on single documents: (document, process_rule, doc_form)
ESTIMATES = [
    (
        "tt12-dieu-1-3-19-20.txt",
        {
            "mode": "custom",
            "rules": {"pre_processing_rules": PRE, "segmentation": {"separator": "\n\n", "max_tokens": 200, "chunk_overlap": 20}},
        },
        "text_model",
    ),
    (
        "tt12-dieu-1-3-19-20.txt",
        {
            "mode": "custom",
            "rules": {"pre_processing_rules": PRE, "segmentation": {"separator": "\n", "max_tokens": 120, "chunk_overlap": 0}},
        },
        "text_model",
    ),
    (
        "luat36-dieu-57.md",
        {
            "mode": "custom",
            "rules": {"pre_processing_rules": PRE_URLS, "segmentation": {"separator": "\n\n", "max_tokens": 300, "chunk_overlap": 30}},
        },
        "text_model",
    ),
    (
        "tt12-kb-format.txt",
        {
            "mode": "custom",
            "rules": {"pre_processing_rules": PRE, "segmentation": {"separator": "\n§§§\n", "max_tokens": 1000, "chunk_overlap": 50}},
        },
        "text_model",
    ),
    (
        "tt12-kb-format.txt",
        {
            "mode": "hierarchical",
            "rules": {
                "pre_processing_rules": PRE,
                "segmentation": {"separator": "\n§§§\n", "max_tokens": 4000},
                "parent_mode": "paragraph",
                "subchunk_segmentation": {"separator": "\n", "max_tokens": 512, "chunk_overlap": 0},
            },
        },
        "hierarchical_model",
    ),
    (
        "tt12-thu-tuc.docx",
        {
            "mode": "hierarchical",
            "rules": {
                "pre_processing_rules": PRE,
                "segmentation": {"separator": "\n\n", "max_tokens": 500},
                "parent_mode": "full-doc",
                "subchunk_segmentation": {"separator": "\n", "max_tokens": 200, "chunk_overlap": 0},
            },
        },
        "hierarchical_model",
    ),
]


def _docs():
    spec = importlib.util.spec_from_file_location("small_docs", Path(__file__).with_name("build-small-docs.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build()


def upload(c, path: Path) -> str:
    with open(path, "rb") as fh:
        resp = c.post("/console/api/files/upload", files={"file": (path.name, fh, MIME[path.suffix])}, data={"source": "datasets"})
    return resp.json()["id"]


def info_list(file_ids):
    return {"data_source_type": "upload_file", "file_info_list": {"file_ids": list(file_ids)}}


def add_documents(c, dataset_id, file_ids, process_rule=None, doc_form="text_model") -> str:
    """Add documents to a dataset that already has an indexing technique; returns the batch."""
    return c.post(
        f"/console/api/datasets/{dataset_id}/documents",
        json={
            "data_source": {"type": "upload_file", "info_list": info_list(file_ids)},
            "indexing_technique": "high_quality",
            "process_rule": process_rule or {"mode": "automatic"},
            "doc_form": doc_form,
            "doc_language": "Vietnamese",
            **EMBEDDING,
            "retrieval_model": SEMANTIC,
        },
    ).json()["batch"]


def wait_batch(c, dataset_id, batch):
    c.poll(
        f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status",
        lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
        interval=3,
    )


def run(c, ctx):
    docs = _docs()
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}

    c.step("settings")
    c.get("/console/api/datasets/process-rule")
    c.get("/console/api/datasets/retrieval-setting")
    c.get("/console/api/datasets/retrieval-setting/weaviate")
    c.get("/console/api/datasets/api-base-info")
    c.get("/console/api/datasets/metadata/built-in")

    c.step("create")
    name = f"parity k {ctx.nonce}"
    dataset = c.post("/console/api/datasets", json={"name": name, "description": "Kho thử của luồng k"}).json()
    dataset_id = dataset["id"]
    B = f"/console/api/datasets/{dataset_id}"
    try:
        c.post("/console/api/datasets", json={"name": name}, **E)
        c.post("/console/api/datasets", json={"name": ""}, **E)
        c.get("/console/api/datasets", params={"page": 1, "limit": 30, "keyword": ctx.nonce})
        c.get(B)
        c.patch(B, json={"description": "Kho thử (đã sửa)", "permission": "all_team_members"})
        for sub in ("use-check", "related-apps", "error-docs", "auto-disable-logs", "indexing-status", "permission-part-users", "metadata"):
            c.get(f"{B}/{sub}")
        c.get(f"{B}/queries", params={"page": 1, "limit": 10})
        c.get(f"{B}/documents", params={"page": 1, "limit": 10})
        c.state("empty", datasets=[dataset_id])

        c.step("upload")
        file_ids = {name_: upload(c, path) for name_, path in docs.items()}

        c.step("estimate")
        for file_id in file_ids.values():
            c.post(
                "/console/api/datasets/indexing-estimate",
                json={
                    "info_list": info_list([file_id]),
                    "process_rule": {"mode": "automatic"},
                    "indexing_technique": "high_quality",
                    "doc_form": "text_model",
                    "doc_language": "Vietnamese",
                    "dataset_id": dataset_id,
                },
            )
        for doc_name, rule, doc_form in ESTIMATES:
            c.post(
                "/console/api/datasets/indexing-estimate",
                json={
                    "info_list": info_list([file_ids[doc_name]]),
                    "process_rule": rule,
                    "indexing_technique": "high_quality",
                    "doc_form": doc_form,
                    "doc_language": "Vietnamese",
                },
            )
        c.post(
            "/console/api/datasets/indexing-estimate",
            json={
                "info_list": info_list([file_ids["tt12-dieu-1-3-19-20.txt"], file_ids["hang-gplx.csv"]]),
                "process_rule": {"mode": "automatic"},
                "indexing_technique": "economy",
                "doc_form": "text_model",
                "doc_language": "Vietnamese",
            },
        )

        # One file per request: Dify gives the documents of a multi-file batch their positions in the
        # order an unordered query returns the upload rows, which changes between runs.
        c.step("add-documents")
        batches = [add_documents(c, dataset_id, [file_id]) for file_id in file_ids.values()]

        c.step("indexing")
        for batch in batches:
            wait_batch(c, dataset_id, batch)
        c.state("indexed", datasets=[dataset_id])

        c.step("inspect")
        c.get(B)
        listing = c.get(f"{B}/documents", params={"page": 1, "limit": 20}).json()["data"]
        by_name = {d["name"]: d["id"] for d in listing}
        c.get(f"{B}/documents", params={"page": 1, "limit": 3, "keyword": "tt12", "sort": "-created_at"})
        c.get(f"{B}/documents", params={"page": 2, "limit": 3})
        txt = by_name["tt12-dieu-1-3-19-20.txt"]
        D = f"{B}/documents/{txt}"
        for metadata in ("all", "only", "without"):
            c.get(D, params={"metadata": metadata})
        c.get(f"{D}/indexing-status")
        c.get(f"{D}/indexing-estimate", **E)
        c.get("/console/api/datasets/process-rule", params={"document_id": txt})
        c.get(f"{B}/indexing-status")
        for doc_name in docs:
            segments = c.get(f"{B}/documents/{by_name[doc_name]}/segments", params={"page": 1, "limit": 100}).json()
        segments = c.get(f"{D}/segments", params={"page": 1, "limit": 100}).json()["data"]
        c.get(f"{D}/segments", params={"page": 1, "limit": 5, "keyword": "giấy phép", "enabled": "all"})
        c.get(f"{D}/segments", params={"page": 2, "limit": 5})

        c.step("segments")
        new = c.post(f"{D}/segment", json={"content": "Đoạn thêm tay để kiểm tra luồng k.", "answer": "", "keywords": []}).json()["data"]
        first = segments[0]["id"]
        c.patch(f"{D}/segments/{first}", json={"content": segments[0]["content"] + " (đã sửa)", "keywords": ["phạm vi", "điều chỉnh"]})
        c.state("segment-edited", datasets=[dataset_id])
        c.patch(f"{D}/segment/disable", params={"segment_id": first})
        c.state("segment-disabled", datasets=[dataset_id])
        c.patch(f"{D}/segment/enable", params={"segment_id": first})
        c.state("segment-enabled", datasets=[dataset_id])
        c.patch(f"{D}/segment/disable", params={"segment_id": new["id"]})
        c.state("new-segment-disabled", datasets=[dataset_id])
        c.delete(f"{D}/segments/{new['id']}")
        c.delete(f"{D}/segments", params={"segment_id": segments[-1]["id"]})
        c.state("segments-deleted", datasets=[dataset_id])
        c.patch(f"{D}/segments/{first}", json={"content": ""}, **E)
        c.delete(f"{D}/segments/{new['id']}", **E)

        c.step("documents")
        c.post(f"{D}/rename", json={"name": "tt12 đổi tên.txt"})
        c.patch(f"{B}/documents/status/disable/batch", params={"document_id": txt})
        c.state("document-disabled", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/enable/batch", params={"document_id": txt})
        c.state("document-enabled", datasets=[dataset_id])
        csv_doc = by_name["hang-gplx.csv"]
        c.patch(f"{B}/documents/status/archive/batch", params=[("document_id", csv_doc), ("document_id", by_name["hang-gplx.xlsx"])])
        c.state("documents-archived", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/un_archive/batch", params={"document_id": csv_doc})
        c.state("document-unarchived", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/bogus/batch", params={"document_id": txt}, **E)
        c.patch(f"{D}/processing/pause", **E)
        c.patch(f"{D}/processing/resume", **E)
        c.get(f"{D}/download")
        c.post(f"{B}/documents/download-zip", json={"document_ids": [txt, csv_doc]})
        c.get(f"{D}/summary-status")
        c.get(f"{D}/pipeline-execution-log")
        c.get(f"{D}/website-sync", **E)

        c.step("metadata")
        meta = {}
        for kind, field in (("string", "so_hieu"), ("number", "nam"), ("time", "hieu_luc")):
            meta[field] = c.post(f"{B}/metadata", json={"type": kind, "name": field}).json()["id"]
        c.post(f"{B}/metadata", json={"type": "string", "name": "so_hieu"}, **E)
        c.post(f"{B}/metadata", json={"type": "string", "name": "document_name"}, **E)
        c.get(f"{B}/metadata")
        c.patch(f"{B}/metadata/{meta['nam']}", json={"name": "nam_ban_hanh"})
        c.post(f"{B}/metadata/built-in/enable")
        c.post(
            f"{B}/documents/metadata",
            json={
                "operation_data": [
                    {
                        "document_id": txt,
                        "metadata_list": [
                            {"id": meta["so_hieu"], "name": "so_hieu", "value": "12/2025/TT-BCA"},
                            {"id": meta["nam"], "name": "nam_ban_hanh", "value": 2025},
                        ],
                    },
                    {
                        "document_id": by_name["luat36-dieu-57.md"],
                        "metadata_list": [
                            {"id": meta["so_hieu"], "name": "so_hieu", "value": "36/2024/QH15"},
                            {"id": meta["hieu_luc"], "name": "hieu_luc", "value": 1767225600},
                        ],
                    },
                ]
            },
        )
        c.get(f"{B}/metadata")
        c.get(D)
        c.get(f"{B}/documents", params={"page": 1, "limit": 20})
        c.put(f"{D}/metadata", json={"doc_type": "book", "doc_metadata": {"title": "Thông tư 12"}}, **E)
        c.state("metadata-set", datasets=[dataset_id])
        c.post(f"{B}/metadata/built-in/disable")
        c.delete(f"{B}/metadata/{meta['hieu_luc']}")
        c.get(f"{B}/metadata")
        c.state("metadata-pruned", datasets=[dataset_id])

        c.step("batch-import")
        csv_bytes = 'content\nĐoạn nhập từ CSV thứ nhất.\n"Đoạn nhập từ CSV thứ hai, có dấu phẩy."\n'.encode()
        csv_id = c.post(
            "/console/api/files/upload", files={"file": ("segments.csv", csv_bytes, "text/csv")}, data={"source": "datasets"}
        ).json()["id"]
        job = c.post(f"{D}/segments/batch_import", json={"upload_file_id": csv_id}).json()
        c.poll(
            f"/console/api/datasets/batch_import_status/{job['job_id']}",
            lambda d: d.get("job_status") in ("completed", "error"),
            interval=2,
        )
        c.state("batch-imported", datasets=[dataset_id])

        c.step("delete-documents")
        c.delete(f"{B}/documents", params={"document_id": by_name["tt12-trich.pdf"]})
        c.delete(f"{B}/documents/{by_name['tt12-doi-gplx.html']}")
        c.state("documents-deleted", datasets=[dataset_id])
        c.get(f"{B}/documents", params={"page": 1, "limit": 20})
        c.get(f"{B}/documents/{by_name['tt12-doi-gplx.html']}", **E)
    finally:
        c.step("cleanup")
        c.delete(B)
    c.get(B, **E)
    c.state("dataset-deleted", datasets=[dataset_id])
