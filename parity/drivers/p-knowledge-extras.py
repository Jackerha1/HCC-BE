"""Flow (p): knowledge routes the flows k-o leave out: dataset API switch, a document that fails to
index (error docs, retry), estimates of finished documents, summary and KnowledgeFS routes with the
features off, and the Service API spellings and child chunk routes. See flows/p-knowledge-extras.md."""

import json
import runpy
from pathlib import Path

K = runpy.run_path(str(Path(__file__).with_name("k-knowledge-crud.py")))
L = runpy.run_path(str(Path(__file__).with_name("l-knowledge-hierarchical.py")))
upload, info_list, wait_batch, EMBEDDING, SEMANTIC, MIME = (
    K["upload"],
    K["info_list"],
    K["wait_batch"],
    K["EMBEDDING"],
    K["SEMANTIC"],
    K["MIME"],
)
BROKEN_PDF = b"%PDF-1.4\nthis is not a real pdf body\n%%EOF\n"


def run(c, ctx):
    docs = K["_docs"]()
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}
    created = []
    key = None
    try:
        c.step("dataset")
        dataset_id = c.post("/console/api/datasets", json={"name": f"parity p {ctx.nonce}"}).json()["id"]
        created.append(dataset_id)
        B = f"/console/api/datasets/{dataset_id}"
        c.post(f"{B}/api-keys/disable")
        c.get(B)
        c.post(f"{B}/api-keys/enable")
        c.get(B)
        c.post(f"{B}/api-keys/bogus")  # Dify 1.20.0 takes any other status as "disable"
        c.get(B)
        c.post(f"{B}/api-keys/enable")

        c.step("broken-document")
        broken = c.post(
            "/console/api/files/upload", files={"file": ("hong.pdf", BROKEN_PDF, "application/pdf")}, data={"source": "datasets"}
        ).json()["id"]
        good = upload(c, docs["tt12-dieu-1-3-19-20.txt"])
        batch_broken = K["add_documents"](c, dataset_id, [broken])
        batch_good = K["add_documents"](c, dataset_id, [good])
        wait_batch(c, dataset_id, batch_broken)
        wait_batch(c, dataset_id, batch_good)
        c.state("broken-indexed", datasets=[dataset_id])
        c.get(f"{B}/error-docs")
        c.get(f"{B}/batch/{batch_good}/indexing-estimate", **E)
        c.get(f"{B}/batch/{batch_broken}/indexing-estimate", **E)
        documents = c.get(f"{B}/documents", params={"page": 1, "limit": 10}).json()["data"]
        by_name = {d["name"]: d["id"] for d in documents}
        c.get(f"{B}/documents/{by_name['hong.pdf']}")
        c.get(f"{B}/documents/{by_name['hong.pdf']}/indexing-estimate", **E)
        c.patch(f"{B}/documents/{by_name['tt12-dieu-1-3-19-20.txt']}/processing/bogus", **E)  # the generic <action> route
        c.post(f"{B}/retry", json={"document_ids": [by_name["tt12-dieu-1-3-19-20.txt"]]}, **E)
        c.post(f"{B}/retry", json={"document_ids": [by_name["hong.pdf"]]})
        c.step("broken-retried")
        c.poll(
            f"{B}/documents/{by_name['hong.pdf']}/indexing-status", lambda d: d.get("indexing_status") in ("completed", "error"), interval=2
        )
        c.state("broken-retried", datasets=[dataset_id])
        c.get(f"{B}/error-docs")

        c.step("estimate-children")
        # A full-doc preview whose parent has more than 50 child chunks (CHILD_CHUNKS_PREVIEW_NUMBER).
        many = {
            "mode": "hierarchical",
            "rules": {
                "pre_processing_rules": K["PRE"],
                "segmentation": {"separator": "\n\n", "max_tokens": 500},
                "parent_mode": "full-doc",
                "subchunk_segmentation": {"separator": "\n", "max_tokens": 60, "chunk_overlap": 0},
            },
        }
        c.post(
            "/console/api/datasets/indexing-estimate",
            json={
                "info_list": info_list([good]),
                "process_rule": many,
                "indexing_technique": "high_quality",
                "doc_form": "hierarchical_model",
                "doc_language": "Vietnamese",
            },
        )

        c.step("features-off")
        c.post(f"{B}/documents/generate-summary", json={"document_list": []}, **E)
        c.post(f"{B}/documents/generate-summary", json={"document_list": [by_name["tt12-dieu-1-3-19-20.txt"]]}, **E)
        c.get(f"{B}/knowledge-fs-upgrades")
        c.post(f"{B}/knowledge-fs-upgrades", json={}, **E)
        c.get(f"{B}/knowledge-fs-upgrades/abc", **E)
        c.post(f"{B}/knowledge-fs-upgrades/abc", json={}, **E)
        c.get("/console/api/datasets/knowledge-fs-upgrade-jobs")

        c.step("service-key")
        key = c.post("/console/api/datasets/api-keys").json()
        c.get("/console/api/datasets/api-keys")
        auth = {"Authorization": f"Bearer {key['token']}"}
        V = f"/v1/datasets/{dataset_id}"
        c.step("service-spellings")
        text = c.post(
            f"{V}/document/create_by_text",
            json={
                "name": "ghi-chu.txt",
                "text": "Ghi chú thứ nhất.\nGhi chú thứ hai.",
                "indexing_technique": "high_quality",
                "process_rule": {"mode": "automatic"},
            },
            headers=auth,
        ).json()
        c.poll(
            f"{V}/documents/{text['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        path = docs["hang-gplx.csv"]
        with open(path, "rb") as fh:
            by_file = c.post(
                f"{V}/document/create-by-file",
                files={"file": (path.name, fh, MIME[path.suffix])},
                data={"data": json.dumps({"indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}})},
                headers=auth,
            ).json()
        c.poll(
            f"{V}/documents/{by_file['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        text_doc, file_doc = text["document"]["id"], by_file["document"]["id"]
        updated = c.post(
            f"{V}/documents/{text_doc}/update_by_text", json={"name": "ghi-chu-2.txt", "text": "Ghi chú đã sửa."}, headers=auth
        ).json()
        c.poll(
            f"{V}/documents/{updated['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        md = docs["luat36-dieu-57.md"]
        with open(md, "rb") as fh:
            updated = c.post(
                f"{V}/documents/{file_doc}/update-by-file", files={"file": (md.name, fh, MIME[md.suffix])}, headers=auth
            ).json()
        c.poll(
            f"{V}/documents/{updated['batch']}/indexing-status",
            lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
            interval=2,
            headers=auth,
        )
        c.patch(f"{V}/documents/{text_doc}", json={"name": "ghi-chu-3.txt"}, headers=auth, **E)
        c.state("service-spellings", datasets=[dataset_id])

        c.step("service-children")
        kb = upload(c, docs["tt12-kb-format.txt"])
        hier_id, hier_batch = L["init"](c, ctx, [kb], L["PARAGRAPH"], "p")
        created.append(hier_id)
        wait_batch(c, hier_id, hier_batch)
        H = f"/v1/datasets/{hier_id}"
        hier_doc = c.get(f"{H}/documents", headers=auth).json()["data"][0]["id"]
        segment = c.get(f"{H}/documents/{hier_doc}/segments", headers=auth).json()["data"][0]["id"]
        C = f"{H}/documents/{hier_doc}/segments/{segment}/child_chunks"
        c.get(C, headers=auth)
        child = c.post(C, json={"content": "Đoạn con qua Service API."}, headers=auth).json()["data"]
        c.patch(f"{C}/{child['id']}", json={"content": "Đoạn con qua Service API (đã sửa)."}, headers=auth)
        c.state("service-children", datasets=[hier_id])
        c.delete(f"{C}/{child['id']}", headers=auth)
        c.delete(f"{C}/{child['id']}", headers=auth, **E)
        c.state("service-child-deleted", datasets=[hier_id])
    finally:
        c.step("cleanup")
        for dataset_id in created:
            c.delete(f"/console/api/datasets/{dataset_id}")
        if key:
            c.delete(f"/console/api/datasets/api-keys/{key['id']}")
    c.state("deleted", datasets=created)
