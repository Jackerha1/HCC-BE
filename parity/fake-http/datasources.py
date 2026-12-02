"""Fake third-party services for the datasource flow (zb-datasources): the parts of the Firecrawl,
GitLab and Azure Blob Storage APIs that the datasource plugins of dify-official-plugins (and Dify's
own website crawl) call. Fixed content, so every run gets the same pages and files. Harness code.

The plugins reach these through the recorder side port 5018 (`node->http`): a credential's
`base_url` / `gitlab_url` / connection string `BlobEndpoint` is http://host.docker.internal:5018/<service>.

  Firecrawl  POST /firecrawl/v1/crawl | /firecrawl/v2/crawl       {"success": true, "id": <job>}
             GET  /firecrawl/v1/crawl/<job> | /v2/crawl/<job>     completed job with 2 pages
             POST /firecrawl/v1/scrape | /v2/scrape               one page as markdown
             (a bearer key "fc-bad" answers 401, as Firecrawl does for a wrong key)
  GitLab     GET  /gitlab/api/v4/user, /projects, /projects/<id>, .../repository/tree,
             .../repository/files/<path>, .../issues, .../issues/<iid>, .../notes, .../merge_requests
             POST /gitlab/oauth/token                             access token for any code
             (token "glpat-bad" answers 401)
  Azure Blob GET  /azure/<account>?comp=list                      containers
             HEAD /azure/<account>/<container>?restype=container  container properties
             GET  /azure/<account>/<container>?restype=container&comp=list  blobs (and prefixes)
             HEAD|GET /azure/<account>/<container>/<blob>         blob properties and content
"""

import base64
import hashlib
import json
from urllib.parse import unquote

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

# ------------------------------------------------------------------ Firecrawl

PAGES = [
    {"url": "https://dichvucong.example.vn/thu-tuc/cap-gplx",
     "title": "Cấp giấy phép lái xe",
     "description": "Thủ tục cấp mới giấy phép lái xe",
     "markdown": "# Cấp giấy phép lái xe\n\nHồ sơ gồm đơn đề nghị và giấy khám sức khỏe.\n\nLệ phí 135.000 đồng."},
    {"url": "https://dichvucong.example.vn/thu-tuc/doi-gplx",
     "title": "Đổi giấy phép lái xe",
     "description": "Thủ tục đổi giấy phép lái xe",
     "markdown": "# Đổi giấy phép lái xe\n\nNgười có giấy phép hết hạn nộp đơn đổi.\n\nThời hạn giải quyết 5 ngày."},
]


def _bad_key(request: Request, bad: str) -> bool:
    return request.headers.get("authorization", "").endswith(bad)


def _job_id(url: str) -> str:
    digest = hashlib.sha256(url.encode()).hexdigest()
    return f"{digest[:8]}-{digest[8:12]}-4{digest[13:16]}-8{digest[17:20]}-{digest[20:32]}"


def _page(item: dict) -> dict:
    return {"markdown": item["markdown"], "metadata": {"title": item["title"], "description": item["description"],
                                                       "sourceURL": item["url"], "url": item["url"], "statusCode": 200}}


async def fc_crawl(request: Request):
    if _bad_key(request, "fc-bad"):
        return JSONResponse({"success": False, "error": "Unauthorized: Invalid token"}, status_code=401)
    body = await request.json()
    url = body.get("url") or ""
    return JSONResponse({"success": True, "id": _job_id(url), "url": f"https://api.firecrawl.dev/v2/crawl/{_job_id(url)}"})


async def fc_status(request: Request):
    if _bad_key(request, "fc-bad"):
        return JSONResponse({"success": False, "error": "Unauthorized: Invalid token"}, status_code=401)
    return JSONResponse({"success": True, "status": "completed", "total": len(PAGES), "completed": len(PAGES), "creditsUsed": len(PAGES),
                         "expiresAt": "2030-01-01T00:00:00.000Z", "next": None, "data": [_page(p) for p in PAGES]})


async def fc_scrape(request: Request):
    if _bad_key(request, "fc-bad"):
        return JSONResponse({"success": False, "error": "Unauthorized: Invalid token"}, status_code=401)
    body = await request.json()
    url = body.get("url") or ""
    item = next((p for p in PAGES if p["url"] == url), PAGES[0])
    return JSONResponse({"success": True, "data": _page(item)})


# ------------------------------------------------------------------ GitLab

STAMP = "2026-01-15T08:00:00.000Z"
USER = {"id": 7, "username": "parity", "name": "Parity GitLab", "avatar_url": "", "email": "parity@hcc.test", "state": "active"}
PROJECT = {"id": 101, "name": "thu-tuc-hanh-chinh", "path_with_namespace": "parity/thu-tuc-hanh-chinh",
           "web_url": "https://gitlab.example.vn/parity/thu-tuc-hanh-chinh", "default_branch": "main",
           "description": "Tài liệu thủ tục hành chính", "star_count": 2, "forks_count": 0, "visibility": "private",
           "created_at": STAMP, "last_activity_at": STAMP, "topics": ["thu-tuc"]}
README = "Kho tài liệu thủ tục.\n\nĐiều 1. Thủ tục cấp giấy phép lái xe gồm 3 bước.\n\nĐiều 2. Lệ phí 135.000 đồng.\n"
ISSUE = {"iid": 1, "id": 501, "title": "Cập nhật lệ phí", "state": "opened", "author": {"username": "parity"}, "created_at": STAMP,
         "updated_at": STAMP, "web_url": "https://gitlab.example.vn/parity/thu-tuc-hanh-chinh/-/issues/1", "labels": ["le-phi"],
         "description": "Lệ phí mới áp dụng từ năm 2026."}
NOTE = {"id": 9001, "body": "Đã kiểm tra với văn bản gốc.", "author": {"username": "reviewer"}, "created_at": STAMP, "system": False}


def _gl_auth(request: Request):
    token = request.headers.get("authorization", "")
    if not token.startswith("Bearer ") or token.endswith("glpat-bad"):
        return JSONResponse({"message": "401 Unauthorized"}, status_code=401)
    return None


def _project_match(ref: str) -> bool:
    ref = unquote(ref)
    return ref in (str(PROJECT["id"]), PROJECT["path_with_namespace"])


async def gl_user(request: Request):
    return _gl_auth(request) or JSONResponse(USER)


async def gl_projects(request: Request):
    return _gl_auth(request) or JSONResponse([PROJECT])


async def gl_project(request: Request):
    denied = _gl_auth(request)
    if denied:
        return denied
    rest = request.path_params["rest"]
    # project refs are url-encoded paths ("parity%2Fthu-tuc-hanh-chinh") or numeric ids
    raw = request.scope.get("raw_path", b"").decode()
    marker = "/gitlab/api/v4/projects/"
    tail = raw.split(marker, 1)[1] if marker in raw else rest
    ref, _, sub = tail.partition("/")
    if not _project_match(ref):
        return JSONResponse({"message": "404 Project Not Found"}, status_code=404)
    sub = sub.split("?", 1)[0]
    if sub == "":
        return JSONResponse(PROJECT)
    if sub == "repository/tree":
        return JSONResponse([{"id": "a1", "name": "README.md", "type": "blob", "path": "README.md", "mode": "100644"},
                             {"id": "a2", "name": "docs", "type": "tree", "path": "docs", "mode": "040000"}])
    if sub.startswith("repository/files/"):
        path = unquote(sub[len("repository/files/"):])
        if path != "README.md":
            return JSONResponse({"message": "404 File Not Found"}, status_code=404)
        data = README.encode()
        return JSONResponse({"file_name": "README.md", "file_path": "README.md", "size": len(data), "encoding": "base64",
                             "content": base64.b64encode(data).decode(), "ref": "main", "blob_id": "b1", "commit_id": "c1"})
    if sub == "issues":
        return JSONResponse([ISSUE])
    if sub == "issues/1":
        return JSONResponse(ISSUE)
    if sub in ("issues/1/notes",):
        return JSONResponse([NOTE])
    if sub == "merge_requests":
        return JSONResponse([])
    return JSONResponse({"message": "404 Not Found"}, status_code=404)


async def gl_token(request: Request):
    from urllib.parse import parse_qs

    form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
    if form.get("code") == "bad-code":
        return JSONResponse({"error": "invalid_grant", "error_description": "The provided authorization grant is invalid"}, status_code=400)
    return JSONResponse({"access_token": "glpat-oauth-parity", "token_type": "Bearer", "expires_in": 7200,
                         "refresh_token": "glrt-parity", "scope": "read_api read_user", "created_at": 1767225600})


# ------------------------------------------------------------------ Azure Blob

CONTAINERS = {"ho-so": {"thu-tuc/cap-gplx.txt": "Thủ tục cấp giấy phép lái xe.\n\nHồ sơ gồm đơn và ảnh.\n",
                        "thu-tuc/doi-gplx.txt": "Thủ tục đổi giấy phép lái xe.\n\nNộp bản sao giấy phép cũ.\n",
                        "gioi-thieu.md": "# Giới thiệu\n\nKho hồ sơ mẫu.\n"}}
LAST_MODIFIED = "Thu, 15 Jan 2026 08:00:00 GMT"


def _az_headers(extra: dict | None = None) -> dict:
    return {"x-ms-version": "2025-01-05", "x-ms-request-id": "00000000-0000-0000-0000-000000000001", "Last-Modified": LAST_MODIFIED,
            "ETag": '"0x8DE0000000000001"', **(extra or {})}


def _xml(text: str) -> Response:
    return Response('<?xml version="1.0" encoding="utf-8"?>' + text, media_type="application/xml", headers=_az_headers())


def _not_found(code: str = "ContainerNotFound") -> Response:
    return Response(f'<?xml version="1.0" encoding="utf-8"?><Error><Code>{code}</Code><Message>The specified resource does not '
                    'exist.</Message></Error>', status_code=404, media_type="application/xml", headers={**_az_headers(), "x-ms-error-code": code})


def _blob_xml(name: str, data: bytes) -> str:
    kind = "text/markdown" if name.endswith(".md") else "text/plain"
    return (f"<Blob><Name>{name}</Name><Properties><Creation-Time>{LAST_MODIFIED}</Creation-Time><Last-Modified>{LAST_MODIFIED}"
            f"</Last-Modified><Etag>0x8DE0000000000001</Etag><Content-Length>{len(data)}</Content-Length><Content-Type>{kind}"
            "</Content-Type><BlobType>BlockBlob</BlobType><AccessTier>Hot</AccessTier><LeaseStatus>unlocked</LeaseStatus>"
            "<LeaseState>available</LeaseState><ServerEncrypted>true</ServerEncrypted></Properties></Blob>")


async def az_account(request: Request):
    account = request.path_params["account"]
    if request.query_params.get("comp") != "list":
        return Response(status_code=400)
    containers = "".join(f"<Container><Name>{name}</Name><Properties><Last-Modified>{LAST_MODIFIED}</Last-Modified>"
                         "<Etag>0x8DE0000000000001</Etag><LeaseStatus>unlocked</LeaseStatus><LeaseState>available</LeaseState>"
                         "</Properties></Container>" for name in CONTAINERS)
    endpoint = f"http://{request.headers.get('host', '')}/azure/{account}/"
    return _xml(f'<EnumerationResults ServiceEndpoint="{endpoint}"><Containers>{containers}</Containers><NextMarker /></EnumerationResults>')


async def az_container_or_blob(request: Request):
    account, rest = request.path_params["account"], unquote(request.path_params["rest"])
    if not rest:  # the SDK addresses the account as /<account>/?comp=list
        return await az_account(request)
    container, _, blob = rest.partition("/")
    blobs = CONTAINERS.get(container)
    if blobs is None:
        return _not_found()
    if not blob:
        if request.query_params.get("comp") == "list":
            prefix = request.query_params.get("prefix") or ""
            delimiter = request.query_params.get("delimiter") or ""
            items, prefixes = [], []
            for name in sorted(blobs):
                if not name.startswith(prefix):
                    continue
                tail = name[len(prefix):]
                if delimiter and delimiter in tail:
                    sub = prefix + tail.split(delimiter, 1)[0] + delimiter
                    if sub not in prefixes:
                        prefixes.append(sub)
                    continue
                items.append(_blob_xml(name, blobs[name].encode()))
            entries = "".join(items) + "".join(f"<BlobPrefix><Name>{p}</Name></BlobPrefix>" for p in prefixes)
            endpoint = f"http://{request.headers.get('host', '')}/azure/{account}/"
            return _xml(f'<EnumerationResults ServiceEndpoint="{endpoint}" ContainerName="{container}"><Prefix>{prefix}</Prefix>'
                        f"<Delimiter>{delimiter}</Delimiter><Blobs>{entries}</Blobs><NextMarker /></EnumerationResults>")
        return Response(status_code=200, headers=_az_headers({"x-ms-lease-status": "unlocked", "x-ms-lease-state": "available",
                                                              "x-ms-has-immutability-policy": "false", "x-ms-has-legal-hold": "false"}))
    if blob not in blobs:
        return _not_found("BlobNotFound")
    data = blobs[blob].encode()
    kind = "text/markdown" if blob.endswith(".md") else "text/plain"
    headers = _az_headers({"Content-Type": kind, "x-ms-blob-type": "BlockBlob", "x-ms-access-tier": "Hot", "x-ms-server-encrypted": "true",
                           "Accept-Ranges": "bytes", "x-ms-creation-time": LAST_MODIFIED})
    if request.method == "HEAD":
        return Response(status_code=200, headers={**headers, "Content-Length": str(len(data))})
    rng = request.headers.get("x-ms-range") or request.headers.get("range")
    if rng and rng.startswith("bytes="):
        start_s, _, end_s = rng[6:].partition("-")
        start = int(start_s or 0)
        end = min(int(end_s) if end_s else len(data) - 1, len(data) - 1)
        chunk = data[start:end + 1]
        return Response(chunk, status_code=206, headers={**headers, "Content-Range": f"bytes {start}-{end}/{len(data)}"})
    return Response(data, status_code=200, headers=headers)


def _json_dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


ROUTES = [
    Route("/firecrawl/v1/crawl", fc_crawl, methods=["POST"]),
    Route("/firecrawl/v2/crawl", fc_crawl, methods=["POST"]),
    Route("/firecrawl/v1/crawl/{job}", fc_status),
    Route("/firecrawl/v2/crawl/{job}", fc_status),
    Route("/firecrawl/v1/scrape", fc_scrape, methods=["POST"]),
    Route("/firecrawl/v2/scrape", fc_scrape, methods=["POST"]),
    Route("/gitlab/api/v4/user", gl_user),
    Route("/gitlab/api/v4/projects", gl_projects),
    Route("/gitlab/api/v4/projects/{rest:path}", gl_project),
    Route("/gitlab/oauth/token", gl_token, methods=["POST"]),
    Route("/azure/{account}", az_account),
    Route("/azure/{account}/{rest:path}", az_container_or_blob, methods=["GET", "HEAD"]),
]
