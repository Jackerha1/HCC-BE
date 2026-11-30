"""External knowledge API for the parity flows: answers `POST /retrieval` the way an external
knowledge base does for Dify's "external knowledge API" feature [Hợp đồng]:

  request   Authorization: Bearer <key>
            {"knowledge_id", "query", "retrieval_setting": {"top_k", "score_threshold"}, "metadata_condition"?}
  answer    {"records": [{"content", "score", "title", "metadata"}]}
  errors    403 {"error_code": 1002, "error_msg": ...} (bad key), 404 {"error_code": 2001, ...} (unknown knowledge)
  probe     an empty knowledge_id (the connection check when an API is registered) answers {"records": []}

The corpus is fixed (paragraphs of the small GPLX documents built by drivers/build-small-docs.py),
scores are a plain word-overlap ratio, so every run answers the same. Every request is appended to
.state/external-kb-requests.jsonl so a flow can show what the backend sent. Harness code, not Dify's.

Run:   uv run python external-kb/server.py --port 8092     (or `bin/parity up external-kb`)
"""

import argparse
import json
import re
import sys
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paritylib import config  # noqa: E402

API_KEY = "parity-external-kb-key"
KNOWLEDGE = {"gplx-tt12": "tt12-dieu-1-3-19-20.txt", "gplx-luat36": "luat36-dieu-57.md"}
WORD = re.compile(r"\w+", re.U)
LOG = config.STATE / "external-kb-requests.jsonl"


def corpus(knowledge_id: str) -> list[dict]:
    path = ROOT / "fixtures" / "docs" / KNOWLEDGE[knowledge_id]
    text = path.read_text()
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return [{"content": p, "title": path.name, "metadata": {"path": f"{knowledge_id}/{path.name}", "paragraph": i + 1}}
            for i, p in enumerate(paragraphs)]


def score(query: str, content: str) -> float:
    words = {w.lower() for w in WORD.findall(query)}
    if not words:
        return 0.0
    have = {w.lower() for w in WORD.findall(content)}
    return round(len(words & have) / len(words), 4)


async def retrieval(request: Request):
    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        body = None
    config.STATE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as fh:
        fh.write(json.dumps({"auth": request.headers.get("authorization", "")[:12] + "…", "body": body}, ensure_ascii=False) + "\n")
    if request.headers.get("authorization") != f"Bearer {API_KEY}":
        return JSONResponse({"error_code": 1002, "error_msg": "Authorization failed"}, status_code=403)
    if isinstance(body, dict) and body.get("knowledge_id") == "":
        return JSONResponse({"records": []})  # the connection check a backend sends when an API is registered
    if not isinstance(body, dict) or body.get("knowledge_id") not in KNOWLEDGE:
        return JSONResponse({"error_code": 2001, "error_msg": "The knowledge does not exist"}, status_code=404)
    setting = body.get("retrieval_setting") or {}
    top_k = int(setting.get("top_k") or 4)
    threshold = float(setting.get("score_threshold") or 0.0)
    records = [{**doc, "score": score(str(body.get("query") or ""), doc["content"])} for doc in corpus(body["knowledge_id"])]
    records = [r for r in records if r["score"] >= threshold]
    records.sort(key=lambda r: (-r["score"], r["metadata"]["paragraph"]))
    return JSONResponse({"records": records[:top_k]})


app = Starlette(routes=[Route("/retrieval", retrieval, methods=["POST"])])

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8092)
    args = ap.parse_args()
    uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="warning")
