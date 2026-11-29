"""OpenAI-compatible record/replay proxy for LLM, embedding and rerank calls.

Dify's "OpenAI-API-compatible" model provider points at this server
(http://host.docker.internal:8091/v1). Every POST/GET under /v1/ is keyed by its normalised
request (see paritylib/modelcache.py):

  record      cache first; on a miss, forward to the upstream (OpenRouter) and store the answer
  replay      cache only; a miss returns HTTP 599 and never opens a network connection
  passthrough forward without caching

Streaming answers are stored as their list of SSE events and replayed in the same order.
The Authorization header Dify sends is forwarded upstream as is; the proxy holds no key.

Run:   uv run python model-proxy/server.py --mode record --port 8091
Admin: GET /__proxy__/stats, POST /__proxy__/mode {"mode": "replay"}
"""

import argparse
import json
import sys
from pathlib import Path

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paritylib import modelcache  # noqa: E402

MODES = ("record", "replay", "passthrough")
FORWARD_HEADERS = ("authorization", "content-type", "accept", "http-referer", "x-title")


class ProxyState:
    def __init__(self, mode: str, upstream: str):
        self.mode = mode
        self.upstream = upstream.rstrip("/")
        self.rules = modelcache.load_rules()
        self.stats = {"hits": 0, "misses": 0, "upstream_calls": 0, "errors": 0, "stored": 0}


STATE: ProxyState


def _sse_events(text: str):
    return [chunk for chunk in text.replace("\r\n", "\n").split("\n\n") if chunk.strip()]


def _replay_response(entry: dict):
    headers = {"content-type": entry.get("content_type", "application/json")}
    if entry.get("stream") is not None:
        events = entry["stream"]

        async def gen():
            for event in events:
                yield (event + "\n\n").encode()

        return StreamingResponse(gen(), status_code=entry["status"], headers=headers)
    return Response(entry["body"].encode(), status_code=entry["status"], headers=headers)


async def _forward(request: Request, path: str, body: bytes, normalized: dict, key: str | None, order=None):
    STATE.stats["upstream_calls"] += 1
    url = f"{STATE.upstream}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARD_HEADERS}
    wants_stream = isinstance(normalized.get("body"), dict) and normalized["body"].get("stream") is True
    client = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20))
    upstream_req = client.build_request(request.method, url, content=body, headers=headers, params=request.query_params)
    resp = await client.send(upstream_req, stream=True)
    content_type = resp.headers.get("content-type", "application/json")

    if wants_stream and resp.status_code == 200 and content_type.startswith("text/event-stream"):
        collected = []

        async def gen():
            try:
                async for chunk in resp.aiter_text():
                    collected.append(chunk)
                    yield chunk.encode()
            finally:
                await resp.aclose()
                await client.aclose()
            if key:
                modelcache.store(key, {"request": normalized, "status": 200, "content_type": content_type,
                                       "stream": _sse_events("".join(collected))})
                STATE.stats["stored"] += 1

        return StreamingResponse(gen(), status_code=200, headers={"content-type": content_type})

    data = await resp.aread()
    await resp.aclose()
    await client.aclose()
    text = data.decode("utf-8", "replace")
    # Client errors of the upstream (an unknown model id) are as repeatable as answers, so they are
    # cached too; server errors (5xx) are not.
    if key and resp.status_code < 500:
        stored = text
        if order is not None:  # store rerank indexes in sorted-document space
            stored = modelcache.remap_rerank_indexes(text, {req_pos: sorted_pos for sorted_pos, req_pos in enumerate(order)})
        modelcache.store(key, {"request": normalized, "status": resp.status_code, "content_type": content_type, "body": stored})
        STATE.stats["stored"] += 1
    elif resp.status_code != 200:
        STATE.stats["errors"] += 1
    return Response(data, status_code=resp.status_code, headers={"content-type": content_type})


async def proxy(request: Request):
    path = request.path_params["path"]
    body = await request.body()
    normalized = modelcache.normalize_request(request.method, path, body, STATE.rules)
    if STATE.mode == "passthrough":
        return await _forward(request, path, body, normalized, None)
    order = modelcache.rerank_order(normalized["body"]) if path.rstrip("/").endswith("rerank") else None
    if order is not None:
        normalized = {**normalized, "body": modelcache.canonical_rerank_body(normalized["body"], order)}
    key = modelcache.cache_key(normalized)
    entry = modelcache.load(key)
    if entry is not None:
        STATE.stats["hits"] += 1
        return _replay_response(_serve_rerank(entry, order))
    STATE.stats["misses"] += 1
    if STATE.mode == "replay":
        STATE.stats["errors"] += 1
        return JSONResponse({"error": {"message": f"model-proxy replay miss for key {key}", "type": "replay_miss"}}, status_code=599)
    response = await _forward(request, path, body, normalized, key, order)
    if order is not None and (stored := modelcache.load(key)) is not None:
        return _replay_response(_serve_rerank(stored, order))  # same tie-break and order as a cache hit
    return response


def _serve_rerank(entry: dict, order):
    """Rerank entries are stored in sorted-document space: break ties there, then map back."""
    if order is None or "body" not in entry:
        return entry
    body = modelcache.break_rerank_ties(entry["body"])
    return {**entry, "body": modelcache.remap_rerank_indexes(body, dict(enumerate(order)))}


async def stats(_: Request):
    return JSONResponse({"mode": STATE.mode, "upstream": STATE.upstream, **STATE.stats})


async def set_mode(request: Request):
    mode = (await request.json()).get("mode")
    if mode not in MODES:
        return JSONResponse({"error": f"mode must be one of {MODES}"}, status_code=400)
    STATE.mode = mode
    if (await request.json()).get("reset_stats"):
        STATE.stats = dict.fromkeys(STATE.stats, 0)
    return JSONResponse({"mode": STATE.mode})


app = Starlette(routes=[
    Route("/__proxy__/stats", stats, methods=["GET"]),
    Route("/__proxy__/mode", set_mode, methods=["POST"]),
    Route("/v1/{path:path}", proxy, methods=["GET", "POST"]),
])


def main():
    global STATE
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=MODES, default="record")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--upstream", default="https://openrouter.ai/api/v1")
    args = ap.parse_args()
    STATE = ProxyState(args.mode, args.upstream)
    print(json.dumps({"model_proxy": "starting", "mode": args.mode, "port": args.port, "upstream": args.upstream}), flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
