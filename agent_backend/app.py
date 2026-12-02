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
from starlette.responses import JSONResponse, Response, StreamingResponse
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
    return StreamingResponse(runs.events(run_id), media_type="text/event-stream; charset=utf-8")


async def cancel_run(request: Request) -> Response:
    if not _authorized(request):
        return _denied()
    result = await runs.cancel(request.path_params["run_id"])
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


async def stub_note(request: Request) -> Response:
    claims = _claims(request)
    if claims is None:
        return _denied()
    body = await request.json()
    status, found = await inner_client.post(
        f"/inner/api/agent-config/{claims.get('agent_id')}/note",
        {
            "tenant_id": claims.get("tenant_id"),
            "config_version_id": claims.get("agent_config_version_id"),
            "config_version_kind": claims.get("agent_config_version_kind"),
            "user_id": claims.get("user_id"),
            "note": body.get("note") or "",
        },
    )
    return JSONResponse(found, status_code=status)


async def binding_files(request: Request) -> Response:
    """A look into a binding's workspace for the console: info, list, read, download (a signed URL of an upload)."""
    import json as _json
    import shlex

    if not _authorized(request):
        return _denied()
    body = await request.json()
    binding_id, _, workspace_id = (body.get("binding_ref") or ":").partition(":")
    cwd, env = sandbox_client.workspace(workspace_id), {"HOME": sandbox_client.home(binding_id)}
    action, path = body.get("action") or "info", body.get("path") or "."
    if action == "info":
        return JSONResponse({"workspace_cwd": cwd})
    if action == "list":
        script = f"find {shlex.quote(path)} -mindepth 1 -maxdepth 1 -printf '%f\\t%y\\t%s\\t%T@\\n'"
        result = await sandbox_client.run(script, cwd=cwd, env=env)
        entries = []
        for line in (result.get("output") or "").splitlines():
            name, kind, size, mtime = (line.split("\t") + ["", "", "0", "0"])[:4]
            entries.append(
                {"name": name, "type": "directory" if kind == "d" else "file", "size": int(size or 0), "mtime": float(mtime or 0)}
            )
        return JSONResponse({"path": path, "entries": sorted(entries, key=lambda e: e["name"]), "truncated": bool(result.get("truncated"))})
    if action == "read":
        result = await sandbox_client.run(f"head -c 1048576 -- {shlex.quote(path)}", cwd=cwd, env=env)
        text = result.get("output") or ""
        return JSONResponse(
            {"path": path, "size": len(text.encode()), "truncated": bool(result.get("truncated")), "binary": "\x00" in text, "text": text}
        )
    claims = {"binding_id": binding_id, "workspace_id": workspace_id, **(body.get("claims") or {})}
    result = await sandbox_client.run(
        f"dify-agent file upload {shlex.quote(path)}",
        cwd=cwd,
        env={**env, "DIFY_AGENT_STUB_API_BASE_URL": config.STUB_URL_FOR_SANDBOX, "DIFY_AGENT_STUB_AUTH_JWE": tools.stub_token(claims)},
        mode="pty",
    )
    try:
        return JSONResponse({"url": _json.loads(result.get("output") or "{}").get("public_download_url")})
    except ValueError:
        return JSONResponse({"detail": result.get("output")}, status_code=502)


async def health(request: Request) -> Response:
    return JSONResponse({"status": "ok"})


app = Starlette(
    routes=[
        Route("/health", health),
        Route("/execution-bindings", bind, methods=["POST"]),
        Route("/execution-bindings/destroy", unbind, methods=["POST"]),
        Route("/execution-bindings/files", binding_files, methods=["POST"]),
        Route("/runs", start_run, methods=["POST"]),
        Route("/runs/{run_id}", get_run, methods=["GET"]),
        Route("/runs/{run_id}/events/sse", run_events, methods=["GET"]),
        Route("/runs/{run_id}/cancel", cancel_run, methods=["POST"]),
        Route("/home-snapshots/from-binding", snapshot_home, methods=["POST"]),
        Route("/home-snapshots/delete", delete_snapshot, methods=["POST"]),
        Route("/agent-stub/files/download-request", stub_download, methods=["POST"]),
        Route("/agent-stub/files/upload-request", stub_upload, methods=["POST"]),
        Route("/agent-stub/config/note", stub_note, methods=["POST"]),
    ]
)
