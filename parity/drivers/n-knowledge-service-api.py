"""Flow (n): knowledge Service API (/v1/datasets...) with a workspace `dataset-` key.
See flows/n-knowledge-service-api.md."""

import json
import runpy
from pathlib import Path

K = runpy.run_path(str(Path(__file__).with_name("k-knowledge-crud.py")))
PROVIDER, EMBEDDING, SEMANTIC, MIME = K["PROVIDER"], K["EMBEDDING"], K["SEMANTIC"], K["MIME"]
TEXT = (
    "Điều 21. Đổi giấy phép lái xe\n2. Hồ sơ đổi giấy phép lái xe, gồm:\n"
    "a) Đề nghị đổi giấy phép lái xe theo mẫu quy định tại Phụ lục XII ban hành kèm theo Thông tư này;\n"
    "b) Giấy khám sức khỏe của người lái xe do cơ sở khám bệnh, chữa bệnh đủ tiêu chuẩn cấp còn hiệu lực;\n"
    "c) Hộ chiếu còn thời hạn sử dụng (đối với người nước ngoài, người Việt Nam định cư ở nước ngoài)."
)


def run(c, ctx):
    docs = K["_docs"]()
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}

    c.step("key")
    key = c.post("/console/api/datasets/api-keys").json()
    auth = {"Authorization": f"Bearer {key['token']}"}
    V = "/v1/datasets"
    created = []
    try:
        c.step("auth-errors")
        c.get(V, params={"page": 1, "limit": 5}, **E)
        c.get(V, params={"page": 1, "limit": 5}, headers={"Authorization": "Bearer dataset-wrongwrongwrongwrongwron"}, **E)
        c.get(f"{V}/00000000-0000-0000-0000-000000000000", headers=auth, **E)

        c.step("datasets")
        dataset = c.post(
            V,
            json={
                "name": f"parity n {ctx.nonce}",
                "description": "Kho của luồng n",
                "indexing_technique": "high_quality",
                "permission": "only_me",
                **EMBEDDING,
                "retrieval_model": SEMANTIC,
            },
            headers=auth,
        ).json()
        dataset_id = dataset["id"]
        created.append(dataset_id)
        B = f"{V}/{dataset_id}"
        c.post(V, json={"name": f"parity n {ctx.nonce}"}, headers=auth, **E)
        c.get(V, params={"page": 1, "limit": 20, "keyword": ctx.nonce}, headers=auth)
        c.get(B, headers=auth)
        c.patch(B, json={"description": "Kho của luồng n (đã sửa)", "retrieval_model": {**SEMANTIC, "top_k": 4}}, headers=auth)

        c.step("create-by-text")
        by_text = c.post(
            f"{B}/document/create-by-text",
            json={
                "name": "doi-gplx.txt",
                "text": TEXT,
                "indexing_technique": "high_quality",
                "process_rule": {"mode": "automatic"},
                "doc_form": "text_model",
                "doc_language": "Vietnamese",
            },
            headers=auth,
        ).json()
        text_doc = by_text["document"]["id"]
        c.poll(
            f"{B}/documents/{by_text['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        c.step("create-by-file")
        path = docs["luat36-dieu-57.md"]
        data = json.dumps(
            {
                "indexing_technique": "high_quality",
                "process_rule": {
                    "mode": "custom",
                    "rules": {
                        "pre_processing_rules": [
                            {"id": "remove_extra_spaces", "enabled": True},
                            {"id": "remove_urls_emails", "enabled": True},
                        ],
                        "segmentation": {"separator": "\n\n", "max_tokens": 300, "chunk_overlap": 20},
                    },
                },
                "doc_form": "text_model",
            },
            ensure_ascii=False,
        )
        with open(path, "rb") as fh:
            by_file = c.post(
                f"{B}/document/create_by_file", files={"file": (path.name, fh, MIME[path.suffix])}, data={"data": data}, headers=auth
            ).json()
        file_doc = by_file["document"]["id"]
        c.poll(
            f"{B}/documents/{by_file['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        c.state("documents-created", datasets=[dataset_id])

        c.step("documents")
        c.get(f"{B}/documents", params={"page": 1, "limit": 10}, headers=auth)
        c.get(f"{B}/documents", params={"page": 1, "limit": 10, "keyword": "doi"}, headers=auth)
        c.get(f"{B}/documents/{text_doc}", headers=auth)
        c.get(f"{B}/documents/{text_doc}", params={"metadata": "without"}, headers=auth)
        c.get(f"{B}/documents/{file_doc}/download", headers=auth)
        c.post(f"{B}/documents/download-zip", json={"document_ids": [text_doc, file_doc]}, headers=auth)

        # Retrieval runs before any document is indexed again or turned off: Weaviate drops replaced
        # objects on a timer, so BM25 statistics after those steps depend on timing (n replay: 2.77 / 3.08).
        c.step("retrieve")
        query = "Hồ sơ đổi giấy phép lái xe gồm những gì?"
        c.post(f"{B}/retrieve", json={"query": query}, headers=auth)
        c.post(
            f"{B}/retrieve",
            json={"query": query, "retrieval_model": {**SEMANTIC, "search_method": "full_text_search", "top_k": 2}},
            headers=auth,
        )
        c.post(f"{B}/hit-testing", json={"query": query, "retrieval_model": SEMANTIC}, headers=auth)
        c.post(f"{B}/retrieve", json={"query": ""}, headers=auth, **E)

        c.step("update-by-text")
        updated = c.post(
            f"{B}/documents/{text_doc}/update-by-text",
            json={"name": "doi-gplx-v2.txt", "text": TEXT + "\nd) Bản sao căn cước."},
            headers=auth,
        ).json()
        c.poll(
            f"{B}/documents/{updated['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        c.state("updated-by-text", datasets=[dataset_id])
        c.step("update-by-file")
        txt = docs["tt12-dieu-1-3-19-20.txt"]
        with open(txt, "rb") as fh:
            updated = c.post(
                f"{B}/documents/{file_doc}/update_by_file",
                files={"file": (txt.name, fh, MIME[txt.suffix])},
                data={"data": json.dumps({"process_rule": {"mode": "automatic"}})},
                headers=auth,
            ).json()
        c.poll(
            f"{B}/documents/{updated['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        c.state("updated-by-file", datasets=[dataset_id])

        c.step("segments")
        S = f"{B}/documents/{text_doc}/segments"
        segments = c.get(S, headers=auth).json()["data"]
        c.get(S, params={"keyword": "hồ sơ", "status": "completed", "page": 1, "limit": 20}, headers=auth)
        added = c.post(
            S,
            json={
                "segments": [
                    {"content": "Đoạn thêm qua Service API.", "answer": "", "keywords": ["service api"]},
                    {"content": "Đoạn thứ hai qua Service API."},
                ]
            },
            headers=auth,
        ).json()["data"]
        c.get(f"{S}/{added[0]['id']}", headers=auth)
        c.post(f"{S}/{added[0]['id']}", json={"segment": {"content": "Đoạn thêm qua Service API (đã sửa).", "enabled": True}}, headers=auth)
        c.post(f"{S}/{added[1]['id']}", json={"segment": {"enabled": False}}, headers=auth)
        c.state("segments-edited", datasets=[dataset_id])
        c.delete(f"{S}/{added[1]['id']}", headers=auth)
        c.delete(f"{S}/{added[1]['id']}", headers=auth, **E)
        c.post(S, json={"segments": []}, headers=auth, **E)
        c.state("segment-deleted", datasets=[dataset_id])
        c.get(f"{S}/{segments[0]['id']}/child_chunks", headers=auth, **E)

        c.step("status")
        c.patch(f"{B}/documents/status/disable", json={"document_ids": [file_doc]}, headers=auth)
        c.state("document-disabled", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/enable", json={"document_ids": [file_doc]}, headers=auth)
        c.state("document-enabled", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/archive", json={"document_ids": [file_doc]}, headers=auth)
        c.state("document-archived", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/un_archive", json={"document_ids": [file_doc]}, headers=auth)
        c.state("document-unarchived", datasets=[dataset_id])
        c.patch(f"{B}/documents/status/bogus", json={"document_ids": [file_doc]}, headers=auth, **E)

        c.step("metadata")
        c.get(f"{B}/metadata/built-in", headers=auth)
        field = c.post(f"{B}/metadata", json={"type": "string", "name": "van_ban"}, headers=auth).json()
        c.patch(f"{B}/metadata/{field['id']}", json={"name": "so_hieu"}, headers=auth)
        c.post(f"{B}/metadata/built-in/enable", headers=auth)
        c.post(
            f"{B}/documents/metadata",
            json={
                "operation_data": [
                    {"document_id": text_doc, "metadata_list": [{"id": field["id"], "name": "so_hieu", "value": "12/2025/TT-BCA"}]}
                ]
            },
            headers=auth,
        )
        c.get(f"{B}/metadata", headers=auth)
        c.state("metadata-set", datasets=[dataset_id])
        c.post(f"{B}/metadata/built-in/disable", headers=auth)
        c.delete(f"{B}/metadata/{field['id']}", headers=auth)
        c.get(f"{B}/metadata", headers=auth)

        c.step("tags")
        tag = c.post(f"{V}/tags", json={"name": f"parity n {ctx.nonce}"}, headers=auth).json()
        c.get(f"{V}/tags", headers=auth)
        c.patch(f"{V}/tags", json={"name": f"parity n2 {ctx.nonce}", "tag_id": tag["id"]}, headers=auth)
        c.post(f"{V}/tags/binding", json={"tag_ids": [tag["id"]], "target_id": dataset_id}, headers=auth)
        c.get(f"{B}/tags", headers=auth)
        c.get(V, params={"page": 1, "limit": 20, "tag_ids": tag["id"]}, headers=auth)
        c.post(f"{V}/tags/unbinding", json={"tag_id": tag["id"], "target_id": dataset_id}, headers=auth)
        c.delete(f"{V}/tags", json={"tag_id": tag["id"]}, headers=auth)
        c.get(f"{B}/tags", headers=auth)

        c.step("delete-document")
        c.delete(f"{B}/documents/{file_doc}", headers=auth)
        c.delete(f"{B}/documents/{file_doc}", headers=auth, **E)
        c.state("document-deleted", datasets=[dataset_id])
    finally:
        c.step("cleanup")
        for dataset_id in created:
            c.delete(f"{V}/{dataset_id}", headers=auth)
        c.delete(f"/console/api/datasets/api-keys/{key['id']}")
    c.get(f"{V}/{created[0]}", headers=auth, **E)
    c.state("deleted", datasets=created)
