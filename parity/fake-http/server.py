"""Fake HTTP server for the workflow flows: the target the `http-request` node calls, so no flow
reaches the internet and every answer is the same on every run. Harness code, not Dify's.

The node reaches it through the backend's SSRF proxy and the recorder side port 5018
(`node->http`), so a replay compares what the backend sent and what it got back.

  ANY  /echo/<path>          200 JSON: method, path, sorted query pairs, content type, the request's
                             Authorization and X-Test-* headers, body text (what the node sent)
  GET  /json                 200 a fixed JSON object
  GET  /text                 200 text/plain
  GET  /status/<code>        <code> with a small JSON body
  GET  /slow?seconds=N       waits N seconds (at most 30), then 200 JSON
  GET  /files/report.txt     200 text/plain with Content-Disposition (the node returns it as a file)
  GET  /files/pixel.png      200 image/png, a 1x1 picture

Run:   uv run python fake-http/server.py --port 8093     (or `bin/parity up fake-http`)
"""

import argparse
import asyncio
import base64

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
ECHO_HEADERS = ("content-type", "authorization")


async def echo(request: Request):
    body = (await request.body()).decode("utf-8", "replace")
    headers = {k: v for k, v in sorted(request.headers.items()) if k in ECHO_HEADERS or k.startswith("x-test-")}
    return JSONResponse({
        "method": request.method,
        "path": request.url.path,
        "query": sorted([k, v] for k, v in request.query_params.multi_items()),
        "headers": headers,
        "body": body,
    })


async def fixed_json(request: Request):
    return JSONResponse({"service": "parity-fake-http", "count": 3,
                         "items": [{"id": 1, "name": "Hà Nội"}, {"id": 2, "name": "Huế"}, {"id": 3, "name": "Cần Thơ"}]})


async def text(request: Request):
    return PlainTextResponse("Xin chào từ máy chủ giả.\nDòng thứ hai.")


async def status(request: Request):
    code = int(request.path_params["code"])
    return JSONResponse({"status": code, "message": f"status {code}"}, status_code=code)


async def slow(request: Request):
    seconds = min(float(request.query_params.get("seconds", "3")), 30.0)
    await asyncio.sleep(seconds)
    return JSONResponse({"slept": seconds})


async def report(request: Request):
    return Response("Báo cáo thử nghiệm\nTổng: 3 mục\n", media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="report.txt"'})


async def pixel(request: Request):
    return Response(PIXEL, media_type="image/png")


METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
app = Starlette(routes=[
    Route("/echo/{rest:path}", echo, methods=METHODS),
    Route("/json", fixed_json),
    Route("/text", text),
    Route("/status/{code:int}", status, methods=METHODS),
    Route("/slow", slow),
    Route("/files/report.txt", report),
    Route("/files/pixel.png", pixel),
])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8093)
    args = ap.parse_args()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
