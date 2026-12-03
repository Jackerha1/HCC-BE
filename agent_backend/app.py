"""HTTP API of the agent backend [Hợp đồng: routes and answers observed between Dify 1.20.0 and its agent backend].

  POST /execution-bindings          {tenant_id, agent_id, binding_id, workspace_id, existing_workspace_ref, home_snapshot_ref}
                                    -> 201 {binding_ref "<binding>:<workspace>", workspace_ref}
  POST /execution-bindings/destroy  {binding_ref, workspace_ref, destroy_workspace} -> 204
  POST /runs                        {composition, idempotency_key, metadata, session_snapshot} -> 202 {run_id, status}
  GET  /runs/<id>                   -> {run_id, status, created_at, updated_at, error, error_type}
  GET  /runs/<id>/events/sse        server-sent events of the run
  POST /runs/<id>/cancel            -> {run_id, status: cancelled}
  POST /home-snapshots/from-binding {tenant_id, agent_id, home_snapshot_id, backend_binding_ref} -> 201 {snapshot_ref}
  POST /home-snapshots/delete       {snapshot_ref} -> 204
  POST /agent-stub/files/download-request, /agent-stub/files/upload-request, /agent-stub/config/note   (sandbox jobs)

Run with: uv run uvicorn agent_backend.app:app --port 5050
"""

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import config, inner_client, runs, sandbox_client, tools


def _authorized(request: Request) -> bool:
    return not config.API_TOKEN or request.headers.get("authorization", "") == f"Bearer {config.API_TOKEN}"


def _denied() -> JSONResponse:
    return JSONResponse({"detail": "unauthorized"}, status_code=401)


async def bind(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, workspace_id = str(body["binding_id"]), str(body.get("existing_workspace_ref") or body["workspace_id"])
    await sandbox_client.prepare(binding_id, workspace_id)
    if body.get("home_snapshot_ref"):
        source = f"{config.SNAPSHOT_ROOT}/{body['home_snapshot_ref']}"
        await sandbox_client.run(
            f"exec 2>&1\nif [ -d {source} ]; then cp -a {source}/. {sandbox_client.home(binding_id)}/; fi",
            cwd=config.WORKSPACE_ROOT,
            env={"HOME": config.HOME_ROOT},
        )
    return JSONResponse({"binding_ref": f"{binding_id}:{workspace_id}", "workspace_ref": workspace_id}, status_code=201)


async def unbind(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, _, workspace_id = (body.get("binding_ref") or ":").partition(":")
    await sandbox_client.destroy(binding_id, (body.get("workspace_ref") or workspace_id) if body.get("destroy_workspace") else None)
    return Response(status_code=204)


async def start_run(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    return JSONResponse(await runs.start(await request.json()), status_code=202)


async def get_run(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    state = await runs.get_state(request.path_params["run_id"])
    if state is None:
        return JSONResponse({"detail": "run not found"}, status_code=404)
    return JSONResponse({k: state.get(k) for k in ("run_id", "status", "created_at", "updated_at", "error", "error_type")})


async def run_events(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    run_id = request.path_params["run_id"]
    if await runs.get_state(run_id) is None:
        return JSONResponse({"detail": "run not found"}, status_code=404)
    after = request.headers.get("last-event-id")
    return StreamingResponse(runs.events(run_id, after), media_type="text/event-stream; charset=utf-8")


async def run_event_page(request: Request) -> Response:
    """The run's events as a page (`after` cursor, `limit` 1-500), for a caller that does not stream."""
    if not _authorized(request):
        return _denied()
    run_id = request.path_params["run_id"]
    if await runs.get_state(run_id) is None:
        return JSONResponse({"detail": "run not found"}, status_code=404)
    limit = min(max(int(request.query_params.get("limit") or 100), 1), 500)
    return JSONResponse(await runs.event_page(run_id, request.query_params.get("after") or "0-0", limit))


async def cancel_run(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    try:
        result = await runs.cancel(request.path_params["run_id"])
    except runs.RunFinished as exc:
        return JSONResponse({"detail": str(exc)}, status_code=409)
    if result is None:
        return JSONResponse({"detail": "run not found"}, status_code=404)
    return JSONResponse(result)


async def snapshot_home(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, _, workspace_id = (body.get("backend_binding_ref") or ":").partition(":")
    ref = f"home-{body['home_snapshot_id']}"
    target = f"{config.SNAPSHOT_ROOT}/{ref}"
    home = sandbox_client.home(binding_id)
    await sandbox_client.check(binding_id, workspace_id)
    await sandbox_client.run(
        f"exec 2>&1\nset -eu\ntest -d {home}\nmkdir -p {target}\ncp -a {home}/. {target}/",
        cwd=config.WORKSPACE_ROOT,
        env={"HOME": config.HOME_ROOT},
    )
    return JSONResponse({"snapshot_ref": ref}, status_code=201)


async def delete_snapshot(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    ref = (await request.json()).get("snapshot_ref") or ""
    if ref.startswith("home-") and "/" not in ref:
        await sandbox_client.run(
            f"exec 2>&1\nrm -rf -- {config.SNAPSHOT_ROOT}/{ref}", cwd=config.WORKSPACE_ROOT, env={"HOME": config.HOME_ROOT}
        )
    return Response(status_code=204)


# ------------------------------------------------------------------ stub for sandbox jobs


def _claims(request: Request) -> dict | None:
    header = request.headers.get("authorization", "")
    return tools.read_stub_token(header[7:]) if header.startswith("Bearer ") else None


def _absolute(uri: str) -> str:
    return uri if uri.startswith("http") else f"{config.FILES_URL_FOR_SANDBOX}{uri}"


async def stub_download(request: Request) -> Response:
    claims = _claims(request)
    if claims is None:
        return _denied()
    body = await request.json()
    if body.get("config"):
        status, found = await inner_client.post(
            f"/inner/api/agent-config/{claims.get('agent_id')}/download-request",
            {
                "tenant_id": claims.get("tenant_id"),
                "config_version_id": claims.get("agent_config_version_id"),
                "config_version_kind": claims.get("agent_config_version_kind"),
                "user_id": claims.get("user_id"),
                "config": body["config"],
            },
        )
    else:
        status, found = await inner_client.post(
            "/inner/api/agent/files/download-request",
            {
                "tenant_id": claims.get("tenant_id"),
                "user_id": claims.get("user_id"),
                "user_from": claims.get("user_from"),
                "invoke_from": claims.get("invoke_from"),
                "file": body.get("file") or {},
                "for_frontend": bool(body.get("for_frontend")),
            },
        )
    if status != 200:
        return JSONResponse({"detail": found.get("message") or found.get("detail") or "download request failed"}, status_code=status)
    uri = found.get("download_uri") or ""
    return JSONResponse(
        {
            "download_url": uri if body.get("for_frontend") else _absolute(uri),
            "filename": found.get("filename"),
            "mime_type": found.get("mime_type"),
            "size": found.get("size"),
        }
    )


async def stub_upload(request: Request) -> Response:
    claims = _claims(request)
    if claims is None:
        return _denied()
    body = await request.json()
    status, found = await inner_client.post(
        "/inner/api/agent/files/upload-request",
        {
            "tenant_id": claims.get("tenant_id"),
            "user_id": claims.get("user_id"),
            "user_from": claims.get("user_from"),
            "filename": body.get("filename"),
            "mimetype": body.get("mimetype"),
            "conversation_id": claims.get("conversation_id"),
            "max_size": 52428800,
        },
    )
    if status != 200:
        return JSONResponse({"detail": found.get("message") or "upload request failed"}, status_code=status)
    return JSONResponse({"upload_url": _absolute(found.get("upload_uri") or "")})


def _version(claims: dict) -> dict:
    """The run's configuration version, as the inner configuration routes take it."""
    return {
        "tenant_id": claims.get("tenant_id"),
        "config_version_id": claims.get("agent_config_version_id"),
        "config_version_kind": claims.get("agent_config_version_kind"),
        "user_id": claims.get("user_id"),
    }


def _forward(status: int, found: dict) -> Response:
    """The inner API's answer; an error is handed on under `detail`, as the sandbox command reads it."""
    return JSONResponse({"detail": found} if status >= 400 else found, status_code=status)


async def _config(request: Request, method: str, suffix: str, body_keys: tuple = ()) -> tuple[int, dict] | Response:
    claims = _claims(request)
    if claims is None:
        return _denied()
    path = f"/inner/api/agent-config/{claims.get('agent_id')}/{suffix}"
    if method == "GET":
        return await inner_client.request("GET", path, params=_version(claims))
    body = await request.json()
    return await inner_client.request(method, path, {**_version(claims), **{k: body.get(k) for k in body_keys}})


STUB_ITEM_KEYS = ("description", "hash", "mime_type", "name", "size")


async def stub_manifest(request: Request) -> Response:
    """The run's configuration manifest, without the API's file ids."""
    answer = await _config(request, "GET", "manifest")
    if isinstance(answer, Response):
        return answer
    status, found = answer
    if status == 200:
        for section in ("files", "skills"):
            items = (found.get(section) or {}).get("items") or []
            found[section] = {"items": [{k: v for k, v in item.items() if k in STUB_ITEM_KEYS} for item in items]}
    return _forward(status, found)


async def stub_prompt(request: Request) -> Response:
    answer = await _config(request, request.method, "prompt", ("prompt",))
    return answer if isinstance(answer, Response) else _forward(*answer)


async def stub_note(request: Request) -> Response:
    answer = await _config(request, "PUT", "note", ("note",))
    return answer if isinstance(answer, Response) else _forward(*answer)


async def stub_env(request: Request) -> Response:
    answer = await _config(request, "PATCH", "env", ("env_text",))
    return answer if isinstance(answer, Response) else _forward(*answer)


async def stub_push(request: Request) -> Response:
    """Files and skills to add (a file reference) or remove (no reference, sent on without the key)."""
    claims = _claims(request)
    if claims is None:
        return _denied()
    body = await request.json()

    def entries(items):
        return [{k: v for k, v in item.items() if not (k == "file_ref" and v is None)} for item in items or []]

    status, found = await inner_client.request(
        "POST",
        f"/inner/api/agent-config/{claims.get('agent_id')}/push",
        {**_version(claims), "files": entries(body.get("files")), "skills": entries(body.get("skills"))},
    )
    return _forward(status, found)


async def stub_skill_inspect(request: Request) -> Response:
    answer = await _config(request, "GET", f"skills/{request.path_params['name']}/inspect")
    return answer if isinstance(answer, Response) else _forward(*answer)


async def stub_connect(request: Request) -> Response:
    """One stub connection of a sandbox command (`dify-agent connect`)."""
    import uuid

    if _claims(request) is None:
        return _denied()
    return JSONResponse({"connection_id": str(uuid.uuid4()), "status": "connected"})


def _binding_path(binding_id: str, workspace_id: str, path: str | None) -> str:
    """A path of a binding: relative paths start in the workspace, `~` and `~/...` in the binding's home."""
    import shlex

    path = path or "."
    home = sandbox_client.home(binding_id)
    if path == "~" or path.startswith("~/"):
        return shlex.quote(home) + shlex.quote(path[1:]) if len(path) > 1 else shlex.quote(home)
    return shlex.quote(path)


def _path_error(what: str) -> Response:
    return JSONResponse(
        {"detail": {"code": "invalid_binding_path", "message": f"Binding file {what} path is unavailable"}}, status_code=400
    )


async def _binding_job(body: dict, script: str, **extra_env) -> dict:
    binding_id, _, workspace_id = (body.get("backend_binding_ref") or ":").partition(":")
    env = {"HOME": sandbox_client.home(binding_id), **extra_env}
    return await sandbox_client.run(script, cwd=sandbox_client.workspace(workspace_id), env=env, mode="pty" if extra_env else "stdio")


async def binding_files_list(request: Request) -> Response:
    """Entries of a folder of a binding's workspace (the console's sandbox view)."""
    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, _, workspace_id = (body.get("backend_binding_ref") or ":").partition(":")
    target = _binding_path(binding_id, workspace_id, body.get("path"))
    result = await _binding_job(body, f"test -d {target} && find {target} -mindepth 1 -maxdepth 1 -printf '%f\\t%y\\t%s\\t%T@\\n'")
    if result.get("exit_code") != 0:
        return _path_error("list")
    entries = []
    for line in (result.get("output") or "").splitlines():
        name, kind, size, mtime = (line.split("\t") + ["", "", "0", "0"])[:4]
        entries.append(
            {"name": name, "type": "directory" if kind == "d" else "file", "size": int(size or 0), "mtime": int(float(mtime or 0))}
        )
    return JSONResponse(
        {"entries": sorted(entries, key=lambda e: e["name"]), "path": body.get("path") or ".", "truncated": bool(result.get("truncated"))}
    )


async def binding_files_read(request: Request) -> Response:
    """The first `max_bytes` of a file of a binding's workspace."""
    import base64 as _b64

    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, _, workspace_id = (body.get("backend_binding_ref") or ":").partition(":")
    target = _binding_path(binding_id, workspace_id, body.get("path"))
    limit = int(body.get("max_bytes") or 262144)
    result = await _binding_job(body, f"test -f {target} && stat -c %s {target} && head -c {limit} {target} | base64 -w0")
    if result.get("exit_code") != 0:
        return _path_error("read")
    size_line, _, encoded = (result.get("output") or "").partition("\n")
    data = _b64.b64decode(encoded.strip() or b"")
    size = int(size_line.strip() or 0)
    try:
        text, binary = data.decode("utf-8"), False
    except UnicodeDecodeError:
        text, binary = None, True
    return JSONResponse({"path": body.get("path"), "size": size, "truncated": size > limit, "binary": binary, "text": text})


async def binding_files_download(request: Request) -> Response:
    """A file of a binding's workspace handed to the console as a tool file (its browser-visible link)."""
    import json as _json

    if not _authorized(request):
        return _denied()
    body = await request.json()
    context = body.get("execution_context") or {}
    binding_id, _, workspace_id = (body.get("backend_binding_ref") or ":").partition(":")
    claims = {
        **{
            k: context.get(k)
            for k in (
                "tenant_id",
                "user_id",
                "user_from",
                "invoke_from",
                "app_id",
                "agent_id",
                "agent_config_version_id",
                "agent_config_version_kind",
                "conversation_id",
            )
        },
        "binding_id": binding_id,
        "workspace_id": workspace_id,
    }
    target = _binding_path(binding_id, workspace_id, body.get("path"))
    result = await _binding_job(
        body,
        f"test -f {target} && dify-agent file upload {target}",
        DIFY_AGENT_STUB_API_BASE_URL=config.STUB_URL_FOR_SANDBOX,
        DIFY_AGENT_STUB_AUTH_JWE=tools.stub_token(claims),
    )
    try:
        url = (
            _json.loads((result.get("output") or "").strip().splitlines()[-1]).get("public_download_url")
            if result.get("exit_code") == 0
            else None
        )
    except (ValueError, IndexError):
        url = None
    if not url:
        return JSONResponse(
            {"detail": {"code": "binding_file_download_failed", "message": "Binding file could not be converted to a ToolFile"}},
            status_code=502,
        )
    return JSONResponse({"url": url})


ROUTES = [
    Route("/execution-bindings", bind, methods=["POST"]),
    Route("/execution-bindings/destroy", unbind, methods=["POST"]),
    Route("/execution-bindings/files/list", binding_files_list, methods=["POST"]),
    Route("/execution-bindings/files/read", binding_files_read, methods=["POST"]),
    Route("/execution-bindings/files/download", binding_files_download, methods=["POST"]),
    Route("/runs", start_run, methods=["POST"]),
    Route("/runs/{run_id}", get_run, methods=["GET"]),
    Route("/runs/{run_id}/events", run_event_page, methods=["GET"]),
    Route("/runs/{run_id}/events/sse", run_events, methods=["GET"]),
    Route("/runs/{run_id}/cancel", cancel_run, methods=["POST"]),
    Route("/home-snapshots/from-binding", snapshot_home, methods=["POST"]),
    Route("/home-snapshots/delete", delete_snapshot, methods=["POST"]),
    Route("/agent-stub/files/download-request", stub_download, methods=["POST"]),
    Route("/agent-stub/files/upload-request", stub_upload, methods=["POST"]),
    Route("/agent-stub/config/manifest", stub_manifest, methods=["GET"]),
    Route("/agent-stub/config/prompt", stub_prompt, methods=["GET", "PUT"]),
    Route("/agent-stub/config/note", stub_note, methods=["PUT"]),
    Route("/agent-stub/config/env", stub_env, methods=["PATCH"]),
    Route("/agent-stub/config/push", stub_push, methods=["POST"]),
    Route("/agent-stub/config/skills/{name}/inspect", stub_skill_inspect, methods=["GET"]),
    Route("/agent-stub/connections", stub_connect, methods=["POST"]),
]


# ------------------------------------------------------------------ API documentation (as the agent backend of Dify serves
# it: an OpenAPI 3.1.0 document of the routes above and the pages that render it)


def openapi_document() -> dict:
    paths: dict = {}
    for route in ROUTES:
        for method in sorted(route.methods - {"HEAD"}):
            paths.setdefault(route.path, {})[method.lower()] = {"operationId": f"{route.name}_{method.lower()}",
                                                                "responses": {"200": {"description": "Successful Response"}}}
    return {"openapi": "3.1.0", "info": {"title": "HCC agent backend", "version": "1.0.0"}, "paths": paths}


async def openapi_json(request: Request) -> JSONResponse:
    return JSONResponse(openapi_document())


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HCC agent backend - {title}</title></head>
<body><h1>HCC agent backend</h1><p>{text}</p><p><a href="/openapi.json">/openapi.json</a></p></body></html>
"""


async def docs_page(request: Request) -> HTMLResponse:
    return HTMLResponse(PAGE.format(title="API", text="The API of this service, as an OpenAPI 3.1.0 document."))


async def docs_redirect(request: Request) -> HTMLResponse:
    return HTMLResponse(PAGE.format(title="OAuth2 redirect", text="This service signs in with a bearer token; nothing to redirect."))


async def redoc_page(request: Request) -> HTMLResponse:
    return HTMLResponse(PAGE.format(title="Reference", text="The reference of this service's API."))


app = Starlette(
    routes=[
        *ROUTES,
        Route("/openapi.json", openapi_json, methods=["GET"]),
        Route("/docs", docs_page, methods=["GET"]),
        Route("/docs/oauth2-redirect", docs_redirect, methods=["GET"]),
        Route("/redoc", redoc_page, methods=["GET"]),
    ]
)
