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
  GET  /dsl/snippet.yml      200 a snippet DSL (version 0.2.0) for the snippet import "From URL"
  GET  /openapi/parity.json  an OpenAPI 3.0 document for `api` tool providers (servers: the recorder
                             side port as the backend reaches it); /openapi/swagger.json is the same
                             API as Swagger 2.0, /openapi/broken.json is not a valid document
  GET  /api/weather?city=    200 JSON (operation getWeather of that document)
  POST /api/sum              200 JSON {"sum": a + b} for a JSON body {a, b} (operation sumNumbers)
  The /api/* answers include the Authorization and X-Parity-Key headers the call carried.
  /firecrawl/*, /gitlab/*, /azure/*   fake third-party APIs of the datasource flow (datasources.py)
  /trace/<provider>/*, /__traces__     fake tracing providers of flow zs (tracing.py)
  POST /extension            an API-based extension (Dify's documented extension protocol): Bearer key
                             parity-ext-key; point ping -> pong; app.moderation.input / output flag text
                             with "cấm" (direct output) or "sửa" (overridden); app.external_data_tool.query
                             answers a fixed sentence. /extension-bad answers ping wrongly, /extension-500 fails
  PUT  /host/<name>          keeps the body as the page <name> (in memory); GET /host/<name> serves it as text/html:
                             the host page of web-widget-embed, made of the embed code Dify's Access Point gives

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

from datasources import ROUTES as DATASOURCE_ROUTES
from tracing import ROUTES as TRACING_ROUTES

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


# A snippet DSL (version 0.2.0, an empty graph) for the "From URL" tab of the snippet import (web-snippets).
SNIPPET_DSL = """\
version: 0.2.0
kind: snippet
dependencies: []
snippet:
  name: Tra cứu lệ phí
  description: Snippet nhập từ địa chỉ URL
  type: node
  icon_info: {}
  input_fields: []
workflow:
  conversation_variables: []
  environment_variables: []
  features: {}
  rag_pipeline_variables: []
  graph:
    edges: []
    nodes: []
    viewport: {x: 0, y: 0, zoom: 1}
"""


async def snippet_dsl(request: Request):
    return Response(SNIPPET_DSL, media_type="application/x-yaml; charset=utf-8")


# The address the backend uses for the fake API (SSRF proxy -> recorder side port 5018 -> this server).
API_BASE = "http://host.docker.internal:5018"
WEATHER = {"Hà Nội": 21, "Huế": 25, "Cần Thơ": 30}


def openapi_document() -> dict:
    return {
        "openapi": "3.0.1",
        "info": {"title": "Parity API", "description": "API mẫu cho tool loại api.", "version": "1.0.0"},
        "servers": [{"url": API_BASE}],
        "paths": {
            "/api/weather": {"get": {
                "operationId": "getWeather", "summary": "Nhiệt độ của một thành phố",
                "parameters": [{"name": "city", "in": "query", "required": True, "description": "Tên thành phố",
                                "schema": {"type": "string"}}],
                "responses": {"200": {"description": "OK"}}}},
            "/files/pixel.png": {"get": {
                "operationId": "getPixel", "summary": "Một ảnh 1x1",
                "responses": {"200": {"description": "OK", "content": {"image/png": {}}}}}},
            "/api/sum": {"post": {
                "operationId": "sumNumbers", "summary": "Cộng hai số",
                "requestBody": {"required": True, "content": {"application/json": {"schema": {
                    "type": "object", "required": ["a", "b"],
                    "properties": {"a": {"type": "number", "description": "Số thứ nhất"},
                                   "b": {"type": "number", "description": "Số thứ hai"}}}}}},
                "responses": {"200": {"description": "OK"}}}},
        },
    }


def swagger_document() -> dict:
    return {
        "swagger": "2.0",
        "info": {"title": "Parity API", "description": "API mẫu (Swagger 2.0).", "version": "1.0.0"},
        "host": API_BASE.split("://", 1)[1], "basePath": "/", "schemes": ["http"],
        "paths": {"/api/weather": {"get": {"operationId": "getWeather", "summary": "Nhiệt độ của một thành phố",
                                           "parameters": [{"name": "city", "in": "query", "required": True, "type": "string",
                                                           "description": "Tên thành phố"}],
                                           "responses": {"200": {"description": "OK"}}}}},
    }


async def openapi(request: Request):
    name = request.path_params["name"]
    if name == "parity.json":
        return JSONResponse(openapi_document())
    if name == "swagger.json":
        return JSONResponse(swagger_document())
    if name == "broken.json":
        return Response('{"openapi": "3.0.1", "paths": ', media_type="application/json")
    return JSONResponse({"error": "not found"}, status_code=404)


def _auth(request: Request) -> dict:
    return {k: v for k, v in sorted(request.headers.items()) if k in ("authorization", "x-parity-key")}


async def weather(request: Request):
    city = request.query_params.get("city", "")
    return JSONResponse({"city": city, "temperature": WEATHER.get(city), "unit": "C", "auth": _auth(request)})


async def total(request: Request):
    try:
        body = await request.json()
        value = float(body["a"]) + float(body["b"])
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"error": "a and b must be numbers"}, status_code=400)
    return JSONResponse({"sum": int(value) if value.is_integer() else value, "auth": _auth(request)})


EXTENSION_KEY = "parity-ext-key"


async def extension(request: Request):
    if request.headers.get("authorization") != f"Bearer {EXTENSION_KEY}":
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    body = await request.json()
    point, params = body.get("point"), body.get("params") or {}
    if point == "ping":
        return JSONResponse({"result": "pong"})
    if point == "app.moderation.input":
        query, inputs = params.get("query") or "", params.get("inputs") or {}
        text = query + " " + " ".join(str(v) for v in inputs.values())
        if "cấm" in text:
            return JSONResponse({"flagged": True, "action": "direct_output", "preset_response": "API chặn câu hỏi này."})
        if "sửa" in text:
            return JSONResponse({"flagged": True, "action": "overridden", "inputs": {k: str(v).replace("sửa", "đã sửa") for k, v in inputs.items()},
                                 "query": query.replace("sửa", "đã sửa")})
        return JSONResponse({"flagged": False, "action": "direct_output", "preset_response": ""})
    if point == "app.moderation.output":
        text = params.get("text") or ""
        if "cấm" in text:
            return JSONResponse({"flagged": True, "action": "direct_output", "preset_response": "API chặn câu trả lời này."})
        if "sửa" in text:
            return JSONResponse({"flagged": True, "action": "overridden", "text": text.replace("sửa", "đã sửa")})
        return JSONResponse({"flagged": False, "action": "direct_output", "preset_response": ""})
    if point == "app.external_data_tool.query":
        return JSONResponse({"result": f"Dữ liệu ngoài ({params.get('tool_variable')}): {params.get('query') or ''}"})
    return JSONResponse({"error": f"unknown point {point}"}, status_code=400)


async def extension_bad(request: Request):
    return JSONResponse({"result": "not pong"})


HOSTED: dict[str, bytes] = {}


async def hosted(request: Request):
    name = request.path_params["name"]
    if request.method == "PUT":
        HOSTED[name] = await request.body()
        return JSONResponse({"name": name, "bytes": len(HOSTED[name])})
    if name not in HOSTED:
        return PlainTextResponse("no such page", status_code=404)
    return Response(HOSTED[name], media_type="text/html; charset=utf-8")


async def extension_failing(request: Request):
    return JSONResponse({"error": "boom"}, status_code=500)


METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
app = Starlette(routes=[
    Route("/echo/{rest:path}", echo, methods=METHODS),
    Route("/json", fixed_json),
    Route("/text", text),
    Route("/status/{code:int}", status, methods=METHODS),
    Route("/slow", slow),
    Route("/files/report.txt", report),
    Route("/files/pixel.png", pixel),
    Route("/dsl/snippet.yml", snippet_dsl),
    Route("/openapi/{name}", openapi),
    Route("/api/weather", weather),
    Route("/api/sum", total, methods=["POST"]),
    Route("/extension", extension, methods=["POST"]),
    Route("/extension-bad", extension_bad, methods=["POST"]),
    Route("/extension-500", extension_failing, methods=["POST"]),
    Route("/host/{name}", hosted, methods=["GET", "PUT"]),
    *DATASOURCE_ROUTES,
    *TRACING_ROUTES,
])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8093)
    ap.add_argument("--grpc-port", type=int, default=4317, help="OTLP gRPC collector of the fake tracing providers (0: off)")
    args = ap.parse_args()
    if args.grpc_port:
        from tracing import start_grpc

        collector = start_grpc(args.grpc_port)  # kept: a gRPC server nothing refers to is collected and stops
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
