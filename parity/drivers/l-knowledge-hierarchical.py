"""Flow (l): parent-child (hierarchical) knowledge bases: paragraph and full-doc parents, child chunk
editing, regenerating children, retrieval that returns parents. See flows/l-knowledge-hierarchical.md."""

import runpy
from pathlib import Path

K = runpy.run_path(str(Path(__file__).with_name("k-knowledge-crud.py")))
PROVIDER, PRE, upload, info_list, wait_batch = K["PROVIDER"], K["PRE"], K["upload"], K["info_list"], K["wait_batch"]
EMBEDDING = K["EMBEDDING"]
SEMANTIC = {**K["SEMANTIC"], "top_k": 3}
PARAGRAPH = {
    "mode": "hierarchical",
    "rules": {
        "pre_processing_rules": PRE,
        "segmentation": {"separator": "\n§§§\n", "max_tokens": 4000},
        "parent_mode": "paragraph",
        "subchunk_segmentation": {"separator": "\n", "max_tokens": 512, "chunk_overlap": 0},
    },
}
FULL_DOC = {
    "mode": "hierarchical",
    "rules": {
        "pre_processing_rules": PRE,
        "segmentation": {"separator": "\n\n", "max_tokens": 500},
        "parent_mode": "full-doc",
        "subchunk_segmentation": {"separator": "\n", "max_tokens": 200, "chunk_overlap": 0},
    },
}
QUERY = "Hồ sơ đổi giấy phép lái xe gồm những gì?"


def init(c, ctx, file_ids, rule, label):
    result = c.post(
        "/console/api/datasets/init",
        json={
            "data_source": {"type": "upload_file", "info_list": info_list(file_ids)},
            "indexing_technique": "high_quality",
            "process_rule": rule,
            "doc_form": "hierarchical_model",
            "doc_language": "Vietnamese",
            **EMBEDDING,
            "retrieval_model": SEMANTIC,
        },
    ).json()
    dataset_id = result["dataset"]["id"]
    c.patch(f"/console/api/datasets/{dataset_id}", json={"name": f"parity l {label} {ctx.nonce}"})
    return dataset_id, result["batch"]


def run(c, ctx):
    docs = K["_docs"]()
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    E = {"expect": None}
    created = []
    try:
        c.step("paragraph:init")
        # Two documents without shared lines: identical child chunks get identical vectors, and Weaviate
        # returns equal distances in no fixed order (l-knowledge-hierarchical replay with a Word copy of Điều 21).
        kb = upload(c, docs["tt12-kb-format.txt"])
        second_file = upload(c, docs["tt12-trich.pdf"])
        dataset_id, batch = init(c, ctx, [kb], PARAGRAPH, "paragraph")
        created.append(dataset_id)
        B = f"/console/api/datasets/{dataset_id}"
        second = K["add_documents"](c, dataset_id, [second_file], PARAGRAPH, "hierarchical_model")
        c.step("paragraph:indexing")
        wait_batch(c, dataset_id, batch)
        wait_batch(c, dataset_id, second)
        c.state("paragraph-indexed", datasets=[dataset_id])

        c.step("paragraph:inspect")
        c.get(B)
        documents = c.get(f"{B}/documents", params={"page": 1, "limit": 10}).json()["data"]
        by_name = {d["name"]: d["id"] for d in documents}
        D = f"{B}/documents/{by_name['tt12-kb-format.txt']}"
        c.get(D)
        c.get("/console/api/datasets/process-rule", params={"document_id": by_name["tt12-kb-format.txt"]})
        segments = c.get(f"{D}/segments", params={"page": 1, "limit": 20}).json()["data"]
        c.get(f"{B}/documents/{by_name['tt12-trich.pdf']}/segments", params={"page": 1, "limit": 20})
        first, second = segments[0]["id"], segments[1]["id"]
        c.get(f"{D}/segments/{first}/child_chunks", params={"page": 1, "limit": 3})
        c.get(f"{D}/segments/{first}/child_chunks", params={"page": 2, "limit": 3})
        c.get(f"{D}/segments/{first}/child_chunks", params={"page": 1, "limit": 10, "keyword": "giấy phép"})

        # Retrieval runs before any chunk is edited: Weaviate cleans deleted objects on a timer, so BM25
        # statistics after edits depend on timing (l-knowledge-hierarchical rec-1 vs rec-2: 6.94 / 8.16).
        c.step("paragraph:hit-testing")
        c.post(f"{B}/hit-testing", json={"query": QUERY, "retrieval_model": SEMANTIC})
        c.post(f"{B}/hit-testing", json={"query": QUERY, "retrieval_model": {**SEMANTIC, "search_method": "full_text_search"}})

        c.step("children")
        added = c.post(f"{D}/segments/{first}/child_chunks", json={"content": "Đoạn con thêm tay của luồng l."}).json()["data"]
        c.state("child-added", datasets=[dataset_id])
        c.patch(f"{D}/segments/{first}/child_chunks/{added['id']}", json={"content": "Đoạn con đã sửa của luồng l."})
        c.state("child-updated", datasets=[dataset_id])
        c.delete(f"{D}/segments/{first}/child_chunks/{added['id']}")
        c.state("child-deleted", datasets=[dataset_id])
        c.delete(f"{D}/segments/{first}/child_chunks/{added['id']}", **E)
        c.post(f"{D}/segments/{first}/child_chunks", json={"content": ""}, **E)
        kids = c.get(f"{D}/segments/{second}/child_chunks", params={"page": 1, "limit": 100}).json()["data"]
        batch_edit = [
            {"id": kids[0]["id"], "content": kids[0]["content"] + " (sửa trong lô)"},
            {"id": kids[1]["id"], "content": kids[1]["content"]},
            {"content": "Đoạn con mới trong lô của luồng l."},
        ]
        c.patch(f"{D}/segments/{second}/child_chunks", json={"chunks": batch_edit})
        c.state("children-replaced", datasets=[dataset_id])
        c.get(f"{D}/segments/{second}/child_chunks", params={"page": 1, "limit": 100})

        c.step("parent-edit")
        c.patch(
            f"{D}/segments/{first}", json={"content": segments[0]["content"] + "\nDòng thêm của luồng l.", "regenerate_child_chunks": False}
        )
        c.state("parent-edited", datasets=[dataset_id])
        c.patch(
            f"{D}/segments/{first}", json={"content": segments[0]["content"] + "\nDòng thêm của luồng l.", "regenerate_child_chunks": True}
        )
        c.state("children-regenerated", datasets=[dataset_id])
        c.post(f"{D}/segment", json={"content": "Đoạn cha thêm tay.\nDòng con một.\nDòng con hai."})
        c.state("parent-added", datasets=[dataset_id])

        c.step("full-doc:init")
        md = upload(c, docs["luat36-dieu-57.md"])
        full_id, full_batch = init(c, ctx, [md], FULL_DOC, "full-doc")
        created.append(full_id)
        c.step("full-doc:indexing")
        wait_batch(c, full_id, full_batch)
        c.state("full-doc-indexed", datasets=[full_id])
        c.step("full-doc:inspect")
        full_doc = c.get(f"/console/api/datasets/{full_id}/documents", params={"page": 1, "limit": 10}).json()["data"][0]["id"]
        full_segments = c.get(f"/console/api/datasets/{full_id}/documents/{full_doc}/segments", params={"page": 1, "limit": 10}).json()[
            "data"
        ]
        c.get(
            f"/console/api/datasets/{full_id}/documents/{full_doc}/segments/{full_segments[0]['id']}/child_chunks",
            params={"page": 1, "limit": 50},
        )
        c.post(
            f"/console/api/datasets/{full_id}/hit-testing", json={"query": "Hạng B1 cấp cho người lái xe gì?", "retrieval_model": SEMANTIC}
        )
    finally:
        for dataset_id in created:
            c.step("cleanup")
            c.delete(f"/console/api/datasets/{dataset_id}")
    c.state("deleted", datasets=created)
