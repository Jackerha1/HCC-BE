"""API documentation of each surface: its OpenAPI document and a page that renders it [Hợp đồng: the paths and methods
each document lists, data/api_contracts.json, taken from the documents Dify 1.20.0 serves; flow zv].

The documents carry this backend's own title and descriptions. The pages are this backend's own: a small HTML page
that reads the document and lists the operations (no external scripts), with its stylesheet and script served under
/swaggerui/ like the page Dify serves.
"""

import json
from functools import lru_cache
from pathlib import Path

from django.http import HttpResponse, JsonResponse

from core.errors import route_not_found

DATA = Path(__file__).with_name("data") / "api_contracts.json"
LEFT_OUT = ("knowledge-fs", "/marketplace")  # parts this plan does not build (KnowledgeFS, the marketplace)
TITLES = {
    "/console/api": "API bảng điều khiển",
    "/api": "API ứng dụng web",
    "/v1": "API dịch vụ",
    "/files": "API tệp",
    "/inner/api": "API nội bộ",
    "/mcp": "API MCP",
    "/openapi/v1": "API dòng lệnh",
    "/fastopenapi": "API bảng điều khiển (bổ sung)",
}


@lru_cache(maxsize=1)
def _contracts() -> dict:
    return json.loads(DATA.read_text())


def document(prefix: str) -> dict:
    contract = _contracts().get(prefix)
    if contract is None:
        raise route_not_found()
    paths = {}
    for path, methods in contract["paths"].items():
        if any(part in path for part in LEFT_OUT):
            continue
        paths[path] = {m: {"summary": f"{m.upper()} {path}", "responses": {"200": {"description": "Thành công"}}} for m in methods}
    return {"openapi": contract.get("openapi") or "3.1.0", "info": {"title": TITLES.get(prefix, prefix), "version": "1.0"}, "paths": paths}


PAGE = """<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>{title}</title>
<link rel="stylesheet" type="text/css" href="/swaggerui/hcc-docs.css">
</head>
<body>
<h1>{title}</h1>
<div id="ops" data-spec="{spec}"></div>
<script src="/swaggerui/hcc-docs.js"></script>
</body>
</html>
"""
ASSETS = {
    "hcc-docs.css": ("text/css; charset=utf-8", "body{font-family:sans-serif;margin:2rem}li{font-family:monospace;margin:.2rem 0}\n"),
    "hcc-docs.js": (
        "text/javascript; charset=utf-8",
        "(function(){var el=document.getElementById('ops');fetch(el.dataset.spec).then(function(r){return r.json()})"
        ".then(function(d){var ul=document.createElement('ul');Object.keys(d.paths).forEach(function(p){"
        "Object.keys(d.paths[p]).forEach(function(m){var li=document.createElement('li');li.textContent=m.toUpperCase()+' '+p;"
        "ul.appendChild(li)})});el.appendChild(ul)})})();\n",
    ),
}


def openapi_json(prefix: str):
    def view(request, **kwargs):
        return JsonResponse(document(prefix), json_dumps_params={"ensure_ascii": False})

    return view


def swagger_page(prefix: str):
    def view(request, **kwargs):
        return HttpResponse(
            PAGE.format(title=TITLES.get(prefix, prefix), spec=f"{prefix}/openapi.json"), content_type="text/html; charset=utf-8"
        )

    return view


VENDORED = Path(__file__).with_name("swaggerui")  # swagger-ui-dist and flask-restx files, as Dify serves them (SOURCES.txt)
VENDORED_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png"}


def swagger_asset(request, filename: str):
    asset = ASSETS.get(filename)
    if asset is not None:
        content_type, text = asset
        return HttpResponse(text, content_type=content_type)
    path = VENDORED / filename
    vendored_type = VENDORED_TYPES.get(path.suffix)
    if vendored_type is None or "/" in filename or not path.is_file():
        raise route_not_found()
    resp = HttpResponse(path.read_bytes(), content_type=vendored_type)
    resp["Content-Disposition"] = f"inline; filename={filename}"  # as a static file of Dify's is sent
    return resp
