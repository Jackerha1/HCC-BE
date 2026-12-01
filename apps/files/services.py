"""Storing uploads and describing them the way the console expects."""

import hashlib
import mimetypes
import re
import uuid

from django.conf import settings

from core import filesign, storage
from core.timefmt import epoch

from .models import UploadFile

IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "webp", "gif", "svg")
VIDEO_EXTENSIONS = ("mp4", "mov", "mpeg", "webm")
AUDIO_EXTENSIONS = ("mp3", "m4a", "wav", "amr", "mpga")
# Knowledge documents accepted when the upload is for a knowledge base (source=datasets), in the
# order the console lists them (GET /console/api/files/support-type).
DOCUMENT_EXTENSIONS = (
    "docx",
    "pdf",
    "xls",
    "vtt",
    "md",
    "odt",
    "HTM",
    "CSV",
    "markdown",
    "XLSX",
    "mdx",
    "html",
    "VTT",
    "PDF",
    "MD",
    "TXT",
    "MDX",
    "txt",
    "PROPERTIES",
    "properties",
    "XLS",
    "DOCX",
    "xlsx",
    "ODT",
    "MARKDOWN",
    "csv",
    "htm",
    "HTML",
)
TEXT_EXTENSIONS = ("txt", "md", "markdown", "mdx", "html", "htm", "csv", "vtt", "properties")


def extension_of(name: str) -> str:
    return name.rsplit(".", 1)[-1] if "." in name else ""


def size_limit_mb(extension: str) -> int:
    ext = extension.lower()
    if ext in IMAGE_EXTENSIONS:
        return settings.UPLOAD_IMAGE_FILE_SIZE_LIMIT
    if ext in VIDEO_EXTENSIONS:
        return settings.UPLOAD_VIDEO_FILE_SIZE_LIMIT
    if ext in AUDIO_EXTENSIONS:
        return settings.UPLOAD_AUDIO_FILE_SIZE_LIMIT
    return settings.UPLOAD_FILE_SIZE_LIMIT


def blacklisted(extension: str) -> bool:
    blocked = {e.strip().lower() for e in (settings.UPLOAD_FILE_EXTENSION_BLACKLIST or "").split(",") if e.strip()}
    return extension.lower() in blocked


def save_upload(ctx, name: str, data: bytes, mime_type: str | None, *, source_url: str = "", role: str = "account",
                user_id=None) -> UploadFile:
    """A stored upload. ctx gives the workspace (ctx.tenant.id) and, for console accounts, the
    uploader (ctx.account.id); end users of an app pass role="end_user" and their id."""
    extension = extension_of(name)
    # The storage key takes only letters and digits from the client's file name (no "/" or "..").
    key_extension = re.sub(r"[^A-Za-z0-9]", "", extension)[:16]
    key = f"upload_files/{ctx.tenant.id}/{uuid.uuid4()}.{key_extension}"
    storage.save(key, data)
    return UploadFile.objects.create(
        tenant_id=ctx.tenant.id,
        storage_type=settings.STORAGE_TYPE,
        key=key,
        name=name,
        size=len(data),
        extension=extension,
        mime_type=mime_type or mimetypes.guess_type(name)[0] or "application/octet-stream",
        created_by=user_id or ctx.account.id,
        created_by_role=role,
        hash=hashlib.sha256(data).hexdigest(),
        source_url=source_url,
    )


def upload_dict(file: UploadFile) -> dict:
    return {
        "id": str(file.id),
        "name": file.name,
        "size": file.size,
        "extension": file.extension,
        "mime_type": file.mime_type,
        "created_by": str(file.created_by),
        "created_at": epoch(file.created_at),
        "preview_url": None,
        "source_url": filesign.signed_url(file.id),
        "original_url": None,
        "user_id": None,
        "tenant_id": str(file.tenant_id),
        "conversation_id": None,
        "file_key": None,
        "reference": None,
    }
