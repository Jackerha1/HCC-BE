"""GPLX acceptance check (Phase 4 verification): hit testing of the 8 acceptance questions on a GPLX
knowledge base, saved (`save`) from Dify's proxy clone or compared (`compare`) with a backend's own
GPLX dataset. Records are compared by document name, segment position and content; scores to 1e-6.
`index` builds that dataset in a backend: the 6 kb-docs in one batch, with the process rule of the
GPLX knowledge base (flow b, hierarchical) and the retrieval settings of the clone it is given.

    uv run python drivers/gplx-hit-testing.py save http://localhost <dataset id>
    uv run python drivers/gplx-hit-testing.py index http://localhost:8000 <clone dataset id>
    uv run python drivers/gplx-hit-testing.py compare http://localhost:8000 <dataset id>
"""

import json
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paritylib import config  # noqa: E402
from paritylib.client import FlowClient  # noqa: E402

OUT = ROOT / "fixtures" / "gplx" / "hit-testing.json"
CASES = runpy.run_path(str(ROOT.parents[1] / "HCC" / "scripts" / "run-chatbot-eval.py"))["CASES"]
KB_DOCS = ROOT.parents[1] / "HCC" / "kb-docs"
B = runpy.run_path(str(ROOT / "drivers" / "b-knowledge-gplx.py"))


def _login(base: str) -> FlowClient:
    secrets = config.load_secrets()
    c = FlowClient(base)
    c.console_login(secrets["console_email"], secrets["console_password"])
    return c


def index(base: str, clone_id: str) -> str:
    c = _login(base)
    clone = c.get(f"/console/api/datasets/{clone_id}").json()
    rule, doc_form = B["MODES"]["hierarchical"]
    file_ids = []
    for path in sorted(KB_DOCS.glob("*.txt")):
        with open(path, "rb") as fh:
            file_ids.append(
                c.post("/console/api/files/upload", files={"file": (path.name, fh, "text/plain")}, data={"source": "datasets"}).json()["id"]
            )
    created = c.post(
        "/console/api/datasets/init",
        json={
            "data_source": {
                "type": "upload_file",
                "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": file_ids}},
            },
            "indexing_technique": "high_quality",
            "process_rule": rule,
            "doc_form": doc_form,
            "doc_language": "Vietnamese",
            "embedding_model": clone["embedding_model"],
            "embedding_model_provider": clone["embedding_model_provider"],
            "retrieval_model": clone["retrieval_model_dict"],
        },
    ).json()
    dataset_id, batch = created["dataset"]["id"], created["batch"]
    c.poll(
        f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status",
        lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
        interval=10,
        timeout=7200,
    )
    status = c.get(f"/console/api/datasets/{dataset_id}/batch/{batch}/indexing-status").json()["data"]
    print(f"dataset {dataset_id}: {[(x['indexing_status'], x['completed_segments']) for x in status]}")
    return dataset_id


def run(base: str, dataset_id: str) -> list:
    c = _login(base)
    dataset = c.get(f"/console/api/datasets/{dataset_id}").json()
    retrieval = {k: v for k, v in dataset["retrieval_model_dict"].items()}
    out = []
    for question, *_ in CASES:
        body = {"query": question, "retrieval_model": retrieval}
        records = c.post(f"/console/api/datasets/{dataset_id}/hit-testing", json=body).json()["records"]
        out.append(
            {
                "query": question,
                "records": [
                    {
                        "document": r["segment"]["document"]["name"],
                        "position": r["segment"]["position"],
                        "content": r["segment"]["content"],
                        "score": r["score"],
                        "children": [ch["content"] for ch in r["child_chunks"]],
                    }
                    for r in records
                ],
            }
        )
    return out


def _groups(records: list) -> list:
    """Records in order, with runs of equal scores compared as sets: Dify returns ties in no fixed order.
    model-proxy breaks exact rerank ties by taking k * 1e-6 off the k-th member (paritylib/modelcache.py),
    so consecutive scores less than 1.5e-6 apart belong to one tie. Each record is its document,
    position, content and child chunks."""
    out: list = []
    for r in records:
        key = (r["document"], r["position"], r["content"], tuple(r["children"]))
        if out and abs(out[-1][2] - r["score"]) < 1.5e-6:
            out[-1][1].add(key)
            out[-1][2] = r["score"]
        else:
            out.append([r["score"], {key}, r["score"]])
    return [(round(score, 6), frozenset(keys)) for score, keys, _last in out]


def main():
    action, base, dataset_id = sys.argv[1:4]
    if action == "index":
        index(base, dataset_id)
        return 0
    results = run(base, dataset_id)
    if action == "save":
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        print(f"saved {len(results)} queries -> {OUT}")
        return 0
    expected = json.loads(OUT.read_text())
    same = 0
    for want, got in zip(expected, results, strict=True):
        ok = _groups(want["records"]) == _groups(got["records"])
        same += ok
        print(f"{'SAME' if ok else 'DIFF'}  {want['query']}")
        if not ok:
            print("   Dify   ", [(r["document"], r["position"]) for r in want["records"]], [round(r["score"], 6) for r in want["records"]])
            print("   target ", [(r["document"], r["position"]) for r in got["records"]], [round(r["score"], 6) for r in got["records"]])
    print(f"{same}/{len(expected)} queries return the same records in the same order")
    return 0 if same == len(expected) else 1


if __name__ == "__main__":
    sys.exit(main())
