"""Configuration files and skills of an agent [Hợp đồng: behaviour measured on Dify 1.20.0, flows zc, zf].

They live in the soul (`config_files`, `config_skills`) of one configuration version: the shared draft when there is
one (`kind = draft`, writable), else the active snapshot (`kind = snapshot`, read-only); a change writes the shared
draft (created from the current configuration when missing). A file refers to an upload file; a skill is the zip
of a folder with a `SKILL.md`, repacked without its top folder and kept as a tool file.
"""

import hashlib
import io
import mimetypes
import re
import uuid
import zipfile

from apps.files.models import ToolFile, UploadFile
from apps.workflows.runtime.files import tool_file_url
from core import filesign, storage
from core.errors import ApiError

from . import service
from . import soul as souls
from .models import Agent

PREVIEW_LIMIT = 1024 * 1024
FRONT_MATTER = re.compile(r"^---\s*\n(.*?)\n---", re.S)


def upload_not_found() -> ApiError:
    return ApiError(404, "upload_file_not_found", "upload file not found in this workspace")


def file_not_found() -> ApiError:
    return ApiError(404, "config_file_not_found", "config file not found")


def skill_not_found() -> ApiError:
    return ApiError(404, "config_skill_not_found", "config skill not found")


class Target:
    """The configuration version the routes read or write."""

    def __init__(self, agent: Agent, account_id):
        self.agent, self.account_id = agent, account_id
        self.draft = service.shared_draft(agent)
        if self.draft is not None:
            self.soul = souls.load(self.draft.config_snapshot)
            self.version = {"id": str(self.draft.id), "kind": "draft", "writable": True}
        else:
            snapshot = service.active_snapshot(agent)
            self.soul = souls.load(snapshot.config_snapshot) if snapshot else souls.default_soul()
            self.version = {"id": str(snapshot.id) if snapshot else None, "kind": "snapshot", "writable": False}

    def save(self):
        self.draft = service.save_shared_draft(self.agent, self.soul, self.account_id)
        self.version = {"id": str(self.draft.id), "kind": "draft", "writable": True}

    def files(self) -> list[dict]:
        return list(self.soul.get("config_files") or [])

    def skills(self) -> list[dict]:
        return list(self.soul.get("config_skills") or [])


def file_item(ref: dict) -> dict:
    return {
        "id": ref["name"],
        "name": ref["name"],
        "file_id": ref.get("file_id"),
        "is_missing": bool(ref.get("is_missing")),
        "size": ref.get("size"),
        "hash": ref.get("hash"),
        "mime_type": ref.get("mime_type"),
    }


def skill_item(ref: dict) -> dict:
    return {**file_item(ref), "description": ref.get("description", "")}


def manifest(target: Target) -> dict:
    return {
        "agent_id": str(target.agent.id),
        "config_version": target.version,
        "env_keys": [],
        "files": {"items": [file_item(f) for f in target.files()]},
        "note": target.soul.get("config_note") or "",
        "skills": {"items": [skill_item(s) for s in target.skills()]},
    }


def _upload(tenant_id, upload_file_id) -> UploadFile:
    from core.ids import lookup_id

    upload = UploadFile.objects.filter(id=lookup_id(upload_file_id), tenant_id=tenant_id).first()
    if upload is None:
        raise upload_not_found()
    return upload


def add_files(target: Target, upload_file_ids: list) -> list[dict]:
    uploads = [_upload(target.agent.tenant_id, i) for i in upload_file_ids]
    refs = target.files()
    added = []
    for upload in uploads:
        data = storage.load(upload.key)
        ref = {
            "name": upload.name,
            "file_kind": "upload_file",
            "file_id": str(upload.id),
            "is_missing": False,
            "size": upload.size,
            "hash": hashlib.sha256(data).hexdigest(),
            "mime_type": upload.mime_type,
        }
        refs = [r for r in refs if r["name"] != upload.name] + [ref]
        added.append(ref)
    target.soul["config_files"] = refs
    target.save()
    return [file_item(r) for r in added]


def find_file(target: Target, name: str) -> dict:
    ref = next((r for r in target.files() if r["name"] == name), None)
    if ref is None:
        raise file_not_found()
    return ref


def remove_file(target: Target, name: str) -> list[str]:
    find_file(target, name)
    target.soul["config_files"] = [r for r in target.files() if r["name"] != name]
    target.save()
    return [name]


def _preview(name_key: str, name: str, data: bytes) -> dict:
    try:
        text = data[:PREVIEW_LIMIT].decode("utf-8")
        binary = False
    except UnicodeDecodeError:
        text, binary = None, True
    return {name_key: name, "size": len(data), "binary": binary, "text": text, "truncated": len(data) > PREVIEW_LIMIT}


def file_preview(target: Target, name: str) -> dict:
    ref = find_file(target, name)
    upload = UploadFile.objects.filter(id=ref["file_id"]).first()
    if upload is None:
        raise file_not_found()
    return _preview("name", name, storage.load(upload.key))


def file_download_url(target: Target, name: str) -> str:
    ref = find_file(target, name)
    return filesign.signed_url(ref["file_id"], "file-preview", base="") + "&as_attachment=true"


# ------------------------------------------------------------------ skills


def _front_matter(text: str) -> dict:
    match = FRONT_MATTER.match(text)
    out = {}
    if match:
        for line in match.group(1).splitlines():
            key, sep, value = line.partition(":")
            if sep and not line.startswith(" "):
                out[key.strip()] = value.strip()
    return out


def read_skill_zip(data: bytes, fallback_name: str) -> tuple[str, str, dict[str, bytes]]:
    """(name, description, files relative to the skill folder) of an uploaded skill archive."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = [n for n in archive.namelist() if not n.endswith("/")]
        contents = {n: archive.read(n) for n in names}
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ApiError(400, "invalid_archive", "skill archive is not a valid zip") from exc
    skill_md = sorted((n for n in names if n.rsplit("/", 1)[-1] == "SKILL.md"), key=lambda n: n.count("/"))
    root = skill_md[0][: -len("SKILL.md")] if skill_md else ""
    files = {n[len(root) :]: body for n, body in contents.items() if n.startswith(root)}
    meta = _front_matter(files.get("SKILL.md", b"").decode("utf-8", "replace"))
    name = meta.get("name") or root.strip("/").rsplit("/", 1)[-1] or fallback_name
    return name, meta.get("description", ""), files


def pack(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[path])
    return buf.getvalue()


def save_tool_file(tenant_id, user_id, data: bytes, name: str, mimetype: str) -> ToolFile:
    extension = mimetypes.guess_extension(mimetype) or ".bin"
    key = f"tools/{tenant_id}/{uuid.uuid4().hex}{extension}"
    storage.save(key, data)
    return ToolFile.objects.create(
        user_id=user_id, tenant_id=tenant_id, conversation_id=None, file_key=key, mimetype=mimetype, name=name, size=len(data)
    )


def add_skill(target: Target, filename: str, data: bytes) -> dict:
    stem = filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    name, description, files = read_skill_zip(data, stem)
    archive = pack(files)
    tool_file = save_tool_file(target.agent.tenant_id, target.account_id, archive, f"{name}.zip", "application/zip")
    ref = {
        "name": name,
        "description": description,
        "file_kind": "tool_file",
        "file_id": str(tool_file.id),
        "is_missing": False,
        "size": len(archive),
        "hash": hashlib.sha256(archive).hexdigest(),
        "mime_type": "application/zip",
    }
    target.soul["config_skills"] = [s for s in target.skills() if s["name"] != name] + [ref]
    target.save()
    return skill_item(ref)


def find_skill(target: Target, name: str) -> dict:
    ref = next((s for s in target.skills() if s["name"] == name), None)
    if ref is None:
        raise skill_not_found()
    return ref


def skill_files(ref: dict) -> dict[str, bytes]:
    row = ToolFile.objects.filter(id=ref["file_id"]).first()
    if row is None:
        raise skill_not_found()
    archive = zipfile.ZipFile(io.BytesIO(storage.load(row.file_key)))
    return {n: archive.read(n) for n in archive.namelist() if not n.endswith("/")}


def tree(paths) -> list[dict]:
    """Files and the folders above them, in path order (a folder before what it holds)."""
    entries: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")
        for depth in range(1, len(parts)):
            entries.setdefault("/".join(parts[:depth]), "directory")
        entries[path] = "file"
    out = []
    for path in sorted(entries):
        kind = entries[path]
        out.append(
            {"path": path, "name": path.rsplit("/", 1)[-1], "type": kind, "downloadable": kind == "file", "previewable": kind == "file"}
        )
    return out


def inspect_skill(target: Target, name: str) -> dict:
    ref = find_skill(target, name)
    files = skill_files(ref)
    md = files.get("SKILL.md", b"")
    return {
        **skill_item(ref),
        "files": tree(files),
        "skill_md": _preview("path", "SKILL.md", md),
        "source": "config_skill_zip",
        "warnings": [],
    }


def skill_file(target: Target, name: str, path: str) -> bytes:
    files = skill_files(find_skill(target, name))
    if path not in files:
        raise ApiError(404, "config_skill_file_not_found", "config skill file not found")
    return files[path]


def skill_file_preview(target: Target, name: str, path: str) -> dict:
    return _preview("path", path, skill_file(target, name, path))


def skill_download_url(target: Target, name: str) -> str:
    ref = find_skill(target, name)
    return tool_file_url(ref["file_id"], ".zip", base="") + "&as_attachment=true"


def remove_skill(target: Target, name: str) -> list[str]:
    """Removing a skill the configuration does not have still answers with its name (as Dify, flow zi)."""
    target.soul["config_skills"] = [s for s in target.skills() if s["name"] != name]
    target.save()
    return [name]
