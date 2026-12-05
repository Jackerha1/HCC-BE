"""Uploads, previews, signed file links, remote files and the web app logo."""

import ipaddress
import uuid
from urllib.parse import quote, urlparse

import httpx
from django.conf import settings
from django.http import HttpResponse
from pydantic import BaseModel

from apps.workspaces.models import Tenant
from core import filesign, storage
from core.errors import ApiError, bad_request, not_found
from core.http import console, methods, ok
from core.payload import body, query
from core.timefmt import epoch

from . import services
from .models import UploadFile


@console
def upload_config(request, ctx):
    return ok(
        {
            "file_size_limit": settings.UPLOAD_FILE_SIZE_LIMIT,
            "knowledge_file_size_limit": settings.UPLOAD_FILE_SIZE_LIMIT,
            "batch_count_limit": settings.UPLOAD_FILE_BATCH_LIMIT,
            "file_upload_limit": settings.BATCH_UPLOAD_LIMIT,
            "image_file_size_limit": settings.UPLOAD_IMAGE_FILE_SIZE_LIMIT,
            "video_file_size_limit": settings.UPLOAD_VIDEO_FILE_SIZE_LIMIT,
            "audio_file_size_limit": settings.UPLOAD_AUDIO_FILE_SIZE_LIMIT,
            "skill_file_size_limit": settings.UPLOAD_SKILL_FILE_SIZE_LIMIT,
            "workflow_file_upload_limit": settings.WORKFLOW_FILE_UPLOAD_LIMIT,
            "image_file_batch_limit": settings.IMAGE_FILE_BATCH_LIMIT,
            "single_chunk_attachment_limit": settings.SINGLE_CHUNK_ATTACHMENT_LIMIT,
            "attachment_image_file_size_limit": settings.ATTACHMENT_IMAGE_FILE_SIZE_LIMIT,
        }
    )


@console
def upload(request, ctx):
    upload_file = request.FILES.get("file")
    if upload_file is None or not upload_file.name:
        raise bad_request("no_file_uploaded", "Please upload your file.")
    source = request.POST.get("source")
    extension = services.extension_of(upload_file.name)
    if source == "datasets" and extension not in services.DOCUMENT_EXTENSIONS:
        raise ApiError(415, "unsupported_file_type", "File type not allowed.")
    if services.blacklisted(extension):
        raise ApiError(415, "unsupported_file_type", "File type not allowed.")
    limit = services.size_limit_mb(extension)
    if upload_file.size > limit * 1024 * 1024:
        raise ApiError(413, "file_too_large", f"File size exceeded. {upload_file.size / 1024 / 1024:.2f} MB > {limit} MB")
    file = services.save_upload(ctx, upload_file.name, upload_file.read(), upload_file.content_type)
    return ok(services.upload_dict(file), status=201)


@console
def support_type(request, ctx):
    return ok({"allowed_extensions": list(services.DOCUMENT_EXTENSIONS)})


@console
def preview(request, ctx, file_id):
    file = UploadFile.objects.filter(id=file_id, tenant_id=ctx.tenant.id).first()
    if file is None:
        raise not_found("File not found")
    if file.extension.lower() not in services.TEXT_EXTENSIONS:
        raise bad_request("invalid_param", "")
    return ok({"content": storage.load(file.key).decode("utf-8", errors="replace")})


# ---------------------------------------------------------------------------- signed links


class SignedQuery(BaseModel):
    timestamp: str
    nonce: str
    sign: str
    as_attachment: bool = False


def _stream(file: UploadFile, as_attachment: bool) -> HttpResponse:
    data = storage.load(file.key)
    if as_attachment:
        resp = HttpResponse(data, content_type="application/octet-stream")
        resp["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(file.name)}"
        return resp
    content_type = file.mime_type or "application/octet-stream"
    if content_type.startswith("text/") and "charset" not in content_type:
        content_type += "; charset=utf-8"
    return HttpResponse(data, content_type=content_type)


def _signed(request, file_id, kind: str) -> HttpResponse:
    params = query(request, SignedQuery)
    file = UploadFile.objects.filter(id=file_id).first()
    if file is None or not filesign.verify(file_id, kind, params.timestamp, params.nonce, params.sign):
        raise not_found("File not found or signature is invalid")
    if kind == "image-preview" and not (file.mime_type or "").startswith("image/"):
        raise not_found("File not found or signature is invalid")
    return _stream(file, params.as_attachment)


def file_preview(request, file_id):
    return _signed(request, file_id, "file-preview")


def image_preview(request, file_id):
    return _signed(request, file_id, "image-preview")


def webapp_logo(request, workspace_id):
    tenant = Tenant.objects.filter(id=workspace_id).first()
    logo_id = tenant.custom_config_dict.get("replace_webapp_logo") if tenant else None
    file = UploadFile.objects.filter(id=logo_id).first() if logo_id else None
    if file is None:
        raise not_found("webapp logo is not found")
    return _stream(file, False)


# ---------------------------------------------------------------------------- remote files


def _blocked(url: str) -> bool:
    """Remote URLs may not name this machine or a private network by address (SSRF guard).

    Measured on Dify 1.20.0 (flows e, v): an IP literal on the loopback or a private network is
    refused before any request; a host name goes to the SSRF proxy, which applies its own rules
    (host.docker.internal is fetched through it)."""
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast


def _client() -> httpx.Client:
    proxy = settings.SSRF_PROXY_ALL_URL or settings.SSRF_PROXY_HTTPS_URL or settings.SSRF_PROXY_HTTP_URL
    timeout = httpx.Timeout(
        settings.SSRF_DEFAULT_TIME_OUT,
        connect=settings.SSRF_DEFAULT_CONNECT_TIME_OUT,
        read=settings.SSRF_DEFAULT_READ_TIME_OUT,
        write=settings.SSRF_DEFAULT_WRITE_TIME_OUT,
    )
    return httpx.Client(
        proxy=proxy or None,
        timeout=timeout,
        follow_redirects=False,  # every redirect hop is checked by _fetch
        transport=httpx.HTTPTransport(retries=settings.SSRF_DEFAULT_MAX_RETRIES),
    )


def _check_remote(url: str):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise bad_request("remote_file_invalid_url", "The remote file URL is invalid.")
    if _blocked(url):
        raise bad_request("remote_file_url_blocked", "The remote file URL is not allowed.")


MAX_REDIRECTS = 3


def _fetch(client: httpx.Client, method: str, url: str, max_bytes: int | None = None) -> tuple[httpx.Response, bytes]:
    """Request url, following redirects only to addresses that pass the guard; read at most max_bytes."""
    for _ in range(MAX_REDIRECTS + 1):
        _check_remote(url)
        try:
            with client.stream(method, url) as resp:
                if resp.is_redirect and "location" in resp.headers:
                    url = str(resp.url.join(resp.headers["location"]))
                    continue
                content = b""
                if method != "HEAD":
                    for chunk in resp.iter_bytes():
                        content += chunk
                        if max_bytes is not None and len(content) > max_bytes:
                            raise ApiError(413, "file_too_large", f"File size exceeded. > {max_bytes // 1024 // 1024} MB")
                return resp, content
        except httpx.HTTPError as exc:
            # the address could not be reached (refused by the SSRF proxy, no network, timed out)
            raise bad_request("remote_file_upload_error", f"Failed to fetch file from {url}: {exc}") from exc
    raise bad_request("remote_file_upload_error", f"Too many redirects for {url}")


@console
def remote_info(request, ctx, url):
    return remote_info_for(url)


def remote_info_for(url: str):
    with _client() as client:
        resp, _ = _fetch(client, "HEAD", url)
        if resp.status_code >= 400:
            resp, _ = _fetch(client, "GET", url, max_bytes=settings.UPLOAD_FILE_SIZE_LIMIT * 1024 * 1024)
    return ok({"file_type": resp.headers.get("content-type", ""), "file_length": int(resp.headers.get("content-length", 0) or 0)})


class RemoteUploadPayload(BaseModel):
    url: str


@console
def remote_upload(request, ctx):
    return remote_upload_for(request, ctx)


def remote_upload_for(request, ctx, role: str = "account"):
    payload = body(request, RemoteUploadPayload)
    largest = max(settings.UPLOAD_FILE_SIZE_LIMIT, settings.UPLOAD_IMAGE_FILE_SIZE_LIMIT, settings.UPLOAD_VIDEO_FILE_SIZE_LIMIT,
                  settings.UPLOAD_AUDIO_FILE_SIZE_LIMIT)
    with _client() as client:
        _fetch(client, "HEAD", payload.url)  # Dify asks for the headers first, then fetches the file (flow v)
        resp, content = _fetch(client, "GET", payload.url, max_bytes=largest * 1024 * 1024)
    if resp.status_code >= 400:
        raise bad_request("remote_file_upload_error", f"Failed to fetch file from {payload.url}: {content[:200].decode(errors='replace')}")
    mime_type = resp.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
    name = urlparse(payload.url).path.rsplit("/", 1)[-1]
    if not name or "." not in name:
        import mimetypes

        name = f"{uuid.uuid4()}{mimetypes.guess_extension(mime_type) or ''}"
    limit = services.size_limit_mb(services.extension_of(name))
    if len(content) > limit * 1024 * 1024:
        raise ApiError(413, "file_too_large", f"File size exceeded. {len(content) / 1024 / 1024:.2f} MB > {limit} MB")
    file = services.save_upload(ctx, name, content, mime_type, source_url=payload.url, role=role, user_id=ctx.account.id)
    return ok(
        {
            "id": str(file.id),
            "name": file.name,
            "size": file.size,
            "extension": file.extension,
            "url": filesign.signed_url(file.id),
            "mime_type": file.mime_type,
            "created_by": str(file.created_by),
            "created_at": epoch(file.created_at),
        },
        status=201,
    )


upload_view = methods(GET=upload_config, POST=upload)
