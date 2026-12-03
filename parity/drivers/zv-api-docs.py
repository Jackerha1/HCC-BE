"""Flow (zv): the API documentation pages of every surface, recorded straight against the api process (Dify's nginx
sends /fastopenapi, /swaggerui and /static to the web app), like flow g:

  surfaces   for /console/api, /api, /v1, /files, /inner/api, /mcp and /openapi/v1: the index, the OpenAPI document and
             the Swagger UI page
  assets     the Swagger UI stylesheet, scripts and pictures the pages load (/swaggerui/...), a static file (/static/...)
  fastopenapi  the documentation of the routes declared with FastOpenAPI (docs, redoc, its document)
  agent      the agent backend's documentation (a service probe: /openapi.json, /docs, /docs/oauth2-redirect, /redoc)

OpenAPI documents are compared as their contract (paths and methods: openapi_contract_requests); the pages and assets
are each backend's own (own_body_requests: status and content type).

Record: a second recorder in front of the api through the parity bridge (sides up), then record with --via:
  uv run mitmdump --mode reverse:http://localhost:15001 -p 8096 -q -s recorder/addon.py
  bin/parity record zv-api-docs --recording rec-1 --via http://localhost:8096
Replay into HCC-BE directly: bin/parity replay zv-api-docs --target http://localhost:8000
"""

import re

E = {"expect": None}
SURFACES = ("/console/api", "/api", "/v1", "/files", "/inner/api", "/mcp", "/openapi/v1")


def run(c, ctx):
    c.step("surfaces")
    assets = set()
    for prefix in SURFACES:
        c.get(f"{prefix}/", **E)
        c.get(f"{prefix}/openapi.json", **E)
        page = c.get(f"{prefix}/swagger-ui.html", **E)
        if page.status_code == 200:
            assets.update(re.findall(r'(?:href|src)="(/swaggerui/[^"]+)"', page.text))
        c.post(f"{prefix}/openapi.json", json={}, **E)
    c.step("assets")
    for asset in sorted(assets):
        c.get(asset, **E)
    c.get("/swaggerui/khong-co.css", **E)
    c.get("/static/khong-co.css", **E)
    c.get("/static/favicon.ico", **E)
    c.step("fastopenapi")
    for path in ("/fastopenapi/docs", "/fastopenapi/openapi.json", "/fastopenapi/redoc"):
        c.get(path, **E)
    c.step("agent")
    c.state("agent-docs", service="agent-docs")
