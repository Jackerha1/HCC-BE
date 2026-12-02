"""Files inside workflow runs: uploads given as inputs, files a node produces (tool files: an HTTP
response body, a tool or model output), their signed URLs and their content.

A file value carries a reference "dify-file-ref:" + base64 of {"record_id": <upload or tool file id>}
[Hợp đồng], the same as the plugin daemon sees, and a signed URL:
  upload file  /files/<id>/file-preview?timestamp=&nonce=&sign=
  tool file    /files/tools/<id><extension>?timestamp=&nonce=&sign=
"""

import base64
import json
import mimetypes
import uuid
from collections.abc import Mapping
from typing import Any

import httpx
from django.conf import settings
from graphon.file.enums import FileTransferMethod, FileType
from graphon.file.file_factory import standardize_file_type
from graphon.file.models import File
from graphon.http.response import HttpResponse

from apps.files.models import ToolFile, UploadFile
from core import filesign, storage


def reference(record_id) -> str:
    return "dify-file-ref:" + base64.b64encode(json.dumps({"record_id": str(record_id)}, separators=(",", ":")).encode()).decode()


def record_id(file: File) -> str | None:
    return file.related_id


def tool_file_url(tool_file_id: str, extension: str, base: str | None = None) -> str:
    timestamp, nonce, sign = filesign.sign("tool-file", str(tool_file_id))
    base = (settings.FILES_URL if base is None else base or "").rstrip("/")
    return f"{base}/files/tools/{tool_file_id}{extension}?timestamp={timestamp}&nonce={nonce}&sign={sign}"


def plugin_file_url(file: File) -> str | None:
    """Where a plugin downloads a file it is given: through INTERNAL_FILES_URL when set (the address the
    plugin daemon reaches), else FILES_URL."""
    if file.transfer_method == FileTransferMethod.REMOTE_URL:
        return file.remote_url
    rid = record_id(file)
    if not rid:
        return None
    base = settings.INTERNAL_FILES_URL or settings.FILES_URL or ""
    if file.transfer_method == FileTransferMethod.TOOL_FILE:
        return tool_file_url(rid, file.extension or "", base)
    return filesign.signed_url(rid, base=base)


def plugin_file(file: File) -> dict:
    """A file as a plugin receives it: its fields and the URL to download it from."""
    return {**file.model_dump(mode="json"), "url": plugin_file_url(file)}


def _proxies() -> str | None:
    return settings.SSRF_PROXY_ALL_URL or settings.SSRF_PROXY_HTTP_URL or None


class FileRuntime:
    """graphon's file runtime port (URLs, content) for one run."""

    @property
    def multimodal_send_format(self) -> str:
        return settings.MULTIMODAL_SEND_FORMAT

    def http_get(self, url: str, *, follow_redirects: bool = True):
        return HttpResponse.from_httpx(httpx.get(url, follow_redirects=follow_redirects, proxy=_proxies(), timeout=30))

    def storage_load(self, path: str, *, stream: bool = False):
        data = storage.load(path)
        return iter([data]) if stream else data

    def load_file_bytes(self, *, file: File) -> bytes:
        rid = record_id(file) or ""
        if file.transfer_method == FileTransferMethod.TOOL_FILE:
            return storage.load(ToolFile.objects.get(id=rid).file_key)
        if file.transfer_method in (FileTransferMethod.LOCAL_FILE, FileTransferMethod.DATASOURCE_FILE):
            return storage.load(UploadFile.objects.get(id=rid).key)
        if file.remote_url:
            return self.http_get(file.remote_url).content
        raise ValueError("file has no content")

    def resolve_file_url(self, *, file: File, for_external: bool = True) -> str | None:
        if file.transfer_method == FileTransferMethod.REMOTE_URL:
            return file.remote_url
        rid = record_id(file)
        if not rid:
            return None
        if file.transfer_method == FileTransferMethod.TOOL_FILE:
            return tool_file_url(rid, file.extension or "")
        return filesign.signed_url(rid)

    def resolve_upload_file_url(self, *, upload_file_id: str, as_attachment: bool = False, for_external: bool = True) -> str:
        return filesign.signed_url(upload_file_id)

    def resolve_tool_file_url(self, *, tool_file_id: str, extension: str, for_external: bool = True) -> str:
        return tool_file_url(tool_file_id, extension)

    def verify_preview_signature(self, *, preview_kind, file_id: str, timestamp: str, nonce: str, sign: str) -> bool:
        return filesign.verify(file_id, "image-preview" if preview_kind == "image" else "file-preview", timestamp, nonce, sign)


def from_upload(upload: UploadFile, file_type: str | None = None, transfer_method: str = "local_file") -> File:
    extension = "." + upload.extension if upload.extension and not upload.extension.startswith(".") else upload.extension
    return File(
        file_type=FileType(file_type) if file_type else standardize_file_type(extension=extension or "", mime_type=upload.mime_type or ""),
        transfer_method=FileTransferMethod(transfer_method),
        reference=reference(upload.id),
        filename=upload.name,
        extension=extension,
        mime_type=upload.mime_type,
        size=upload.size,
        storage_key=upload.key,
    )


def from_tool_file(tool_file: ToolFile) -> File:
    extension = "." + tool_file.name.rsplit(".", 1)[1] if "." in tool_file.name else ""
    return File(file_type=standardize_file_type(extension=extension, mime_type=tool_file.mimetype),
                transfer_method=FileTransferMethod.TOOL_FILE, reference=reference(tool_file.id), filename=tool_file.name,
                extension=extension, mime_type=tool_file.mimetype, size=tool_file.size, storage_key=tool_file.file_key)


def from_mapping(tenant_id: str, mapping: Mapping[str, Any]) -> File:
    """A file input as clients send it ({"type", "transfer_method", "upload_file_id" | "url" | "tool_file_id"})."""
    method = mapping.get("transfer_method") or "local_file"
    if method == "local_file":
        upload = UploadFile.objects.get(id=mapping.get("upload_file_id") or mapping.get("related_id") or "", tenant_id=tenant_id)
        file = from_upload(upload, mapping.get("type"))
        if "url" in mapping or "remote_url" in mapping:
            file = file.model_copy(update={"remote_url": mapping.get("remote_url", mapping.get("url"))})
        return file
    if method == "tool_file":
        tool_file_id = mapping.get("tool_file_id") or mapping.get("related_id") or ""
        return from_tool_file(ToolFile.objects.get(id=tool_file_id, tenant_id=tenant_id))
    url = mapping.get("url") or mapping.get("remote_url") or ""
    name = url.split("?", 1)[0].rsplit("/", 1)[-1]
    extension = ("." + name.rsplit(".", 1)[1]) if "." in name else ""
    return File(file_type=FileType(mapping.get("type") or "custom"), transfer_method=FileTransferMethod.REMOTE_URL, remote_url=url,
                filename=name, extension=extension, mime_type=mimetypes.guess_type(name)[0])


class FileManager:
    def download(self, f: File, /) -> bytes:
        return FileRuntime().load_file_bytes(file=f)


class ToolFileManager:
    """Files a node creates (HTTP response bodies, tool and model outputs), stored under tools/<tenant>/."""

    def __init__(self, services):
        self.services = services

    def create_file_by_raw(self, *, file_binary: bytes, mimetype: str, filename: str | None = None) -> ToolFile:
        extension = mimetypes.guess_extension(mimetype.split(";")[0].strip()) or ".bin"
        name = f"{uuid.uuid4().hex}{extension}"
        key = f"tools/{self.services.tenant_id}/{name}"
        storage.save(key, file_binary)
        return ToolFile.objects.create(user_id=self.services.user_id if _is_uuid(self.services.user_id) else uuid.uuid4(),
                                       tenant_id=self.services.tenant_id, conversation_id=None, file_key=key,
                                       mimetype=mimetype.split(";")[0].strip(), name=filename or name, size=len(file_binary))

    def get_file_generator_by_tool_file_id(self, tool_file_id: str):
        tool_file = ToolFile.objects.filter(id=tool_file_id).first()
        if tool_file is None:
            return None, None
        return iter([storage.load(tool_file.file_key)]), from_tool_file(tool_file)


class FileReferenceFactory:
    def __init__(self, services):
        self.services = services

    def build_from_mapping(self, *, mapping: Mapping[str, Any]) -> File:
        return from_mapping(self.services.tenant_id, mapping)


class LLMFileSaver:
    """Images and other files a model returns inline, saved as tool files."""

    def __init__(self, services):
        self.services = services

    def save_binary_string(self, data: bytes, mime_type: str, file_type: FileType, extension_override: str | None = None) -> File:
        return from_tool_file(ToolFileManager(self.services).create_file_by_raw(file_binary=data, mimetype=mime_type))

    def save_remote_url(self, url: str, file_type: FileType) -> File:
        resp = FileRuntime().http_get(url)
        mime = resp.headers.get("content-type", "application/octet-stream")
        return from_tool_file(ToolFileManager(self.services).create_file_by_raw(file_binary=resp.content, mimetype=mime))


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------ RAG pipeline data sources


def datasource_file(tenant_id: str, upload_file_id) -> File:
    """An uploaded file chosen as a pipeline's `local_file` data source (file type `custom`)."""
    upload = UploadFile.objects.get(id=upload_file_id, tenant_id=tenant_id)
    # it keeps the upload's id and an empty remote url (za draft:datasource, the node's file output)
    return from_upload(upload, file_type="custom").model_copy(update={"id": str(upload.id), "remote_url": ""})


def datasource_blob_file(services, answers: list, info: dict) -> File:
    """The file an online-drive data source downloaded (blob messages of the plugin), kept as a tool file."""
    import base64

    data = b""
    mime = "application/octet-stream"
    name = info.get("name")
    for answer in answers:
        if not isinstance(answer, dict) or answer.get("type") not in ("blob", "blob_chunk"):
            continue
        message, meta = answer.get("message") or {}, answer.get("meta") or {}
        blob = message.get("blob")
        if isinstance(blob, str):
            data += base64.b64decode(blob)
        elif isinstance(blob, (bytes, bytearray)):
            data += bytes(blob)
        mime = meta.get("mime_type") or mime
        name = meta.get("file_name") or name
    tool_file = ToolFileManager(services).create_file_by_raw(file_binary=data, mimetype=mime, filename=name)
    return from_tool_file(tool_file)
