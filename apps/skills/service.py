"""Skills of a workspace [Hợp đồng: behaviour measured on Dify 1.20.0, flow ze].

- The draft is a tree of files (`skill_draft_files`): text kept in the row, other uploads as tool files, folders as
  `directory` rows. `SKILL.md` front matter gives the skill's description.
- Publishing writes `SKILL.md` again with the front matter `name`, `description` and `metadata.display-name`, packs
  the tree into a zip (folders as entries) kept as a tool file, and numbers the version per skill.
- Restoring a version puts its files back as the draft; import builds a skill from a zip, duplicate copies the draft
  under `<name>-copy`. Tags are workspace tags of type `skill`.
"""

import hashlib
import io
import json
import mimetypes
import re
import uuid
import zipfile

from django.db import IntegrityError, transaction

from apps.accounts.models import Account
from apps.files.models import ToolFile
from apps.workspaces.models import Tag, TagBinding
from core import storage
from core.errors import ApiError, internal_error
from core.ids import uuid7
from core.timefmt import epoch, utcnow

from .models import Skill, SkillDraftFile, SkillVersion

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
FRONT_MATTER = re.compile(r"^---\s*\n(.*?)\n---[ \t]*\n?", re.S)
# HCC-BE's own wording of a new skill's description (the parity harness compares it for presence only).
DEFAULT_DESCRIPTION = "Tell agents what this skill does and when to use it."
UNTITLED = "Untitled skill"
MAX_SKILLS = 500  # skills of one workspace


def skill_not_found() -> ApiError:
    return ApiError(404, "skill_not_found", "skill not found")


def mime_of(path: str) -> str:
    if path.endswith(".md"):
        return "text/markdown"
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def front_matter(text: str) -> tuple[dict, str]:
    """(fields, body) of a SKILL.md (`metadata` keeps its indented keys)."""
    match = FRONT_MATTER.match(text or "")
    if not match:
        return {}, text or ""
    fields: dict = {}
    current = None
    for line in match.group(1).splitlines():
        if line.startswith("  ") and current is not None:
            key, _, value = line.strip().partition(":")
            fields.setdefault(current, {})[key.strip()] = value.strip()
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        current = key.strip()
        if value.strip():
            fields[current] = value.strip()
        else:
            fields[current] = {}
    return fields, text[match.end() :]


def skill_md(name: str, description: str, display_name: str | None, body: str) -> str:
    head = f"---\nname: {name}\ndescription: {description}\n"
    if display_name:
        head += f"metadata:\n  display-name: {display_name}\n"
    return head + "---\n" + body.lstrip("\n")


def with_fields(text: str, **values: str) -> str:
    """SKILL.md with front matter fields set (`name` and `description` lead it); the rest is kept as written."""
    match = FRONT_MATTER.match(text or "")
    head = match.group(1).splitlines() if match else []
    body = text[match.end() :] if match else (text or "")
    for key, value in values.items():
        line = f"{key}: {value}"
        at = next((i for i, current in enumerate(head) if current.startswith(f"{key}:")), None)
        if at is not None:
            head[at] = line
        else:
            head.insert(0 if key == "name" else min(1, len(head)), line)
    return "---\n" + "\n".join(head) + "\n---\n" + body


def name_from(display_name: str) -> str:
    """The name a display name gives: lower case, every character outside a-z and 0-9 a hyphen ("Tra cứu GPLX" →
    "tra-c-u-gplx")."""
    return re.sub(r"[^a-z0-9]", "-", display_name.lower()).strip("-")[:64]


def follow_display_name(skill: Skill):
    """A skill whose name was never set by hand takes its name from its display name, in SKILL.md too. A name another
    skill of the workspace holds is not taken."""
    if skill.name_manually_edited:
        return
    name = name_from(skill.display_name or "")
    if name == skill.name or not NAME_PATTERN.match(name):
        return
    if Skill.objects.filter(tenant_id=skill.tenant_id, name=name).exclude(id=skill.id).exists():
        return
    skill.name = name
    sync_skill_md(skill, name=name)


def sync_skill_md(skill: Skill, **values: str):
    row = SkillDraftFile.objects.filter(skill_id=skill.id, path="SKILL.md", kind="file", storage="text").first()
    if row is not None:
        put_text(skill, "SKILL.md", with_fields(row.content_text or "", **values))


def get_skill(ctx, skill_id) -> Skill:
    try:
        key = uuid.UUID(str(skill_id))
    except ValueError as exc:
        raise skill_not_found() from exc
    skill = Skill.objects.filter(id=key, tenant_id=ctx.tenant.id).first()
    if skill is None:
        raise skill_not_found()
    return skill


# ------------------------------------------------------------------ tags


def tags_of(skill: Skill) -> list[str]:
    ids = TagBinding.objects.filter(tenant_id=skill.tenant_id, target_id=skill.id).values_list("tag_id", flat=True)
    return [t.name for t in Tag.objects.filter(id__in=list(ids), type="skill").order_by("created_at")]


def set_tags(ctx, skill: Skill, names: list[str]):
    TagBinding.objects.filter(tenant_id=skill.tenant_id, target_id=skill.id).delete()
    for name in dict.fromkeys(n for n in names if n):
        tag = Tag.objects.filter(tenant_id=ctx.tenant.id, type="skill", name=name).first()
        if tag is None:
            tag = Tag.objects.create(tenant_id=ctx.tenant.id, type="skill", name=name, created_by=ctx.account.id)
        TagBinding.objects.create(tenant_id=ctx.tenant.id, tag_id=tag.id, target_id=skill.id, created_by=ctx.account.id)


def tag_counts(ctx) -> list[dict]:
    out = []
    for tag in Tag.objects.filter(tenant_id=ctx.tenant.id, type="skill").order_by("name"):
        out.append({"tag": tag.name, "count": TagBinding.objects.filter(tag_id=tag.id).count()})
    return out


# ------------------------------------------------------------------ draft files


def draft_files(skill: Skill) -> list[SkillDraftFile]:
    return list(SkillDraftFile.objects.filter(skill_id=skill.id).order_by("path"))


def file_bytes(row) -> bytes:
    if row.storage == "text":
        return (row.content_text or "").encode()
    if row.storage == "tool_file" and row.tool_file_id:
        tool_file = ToolFile.objects.filter(id=row.tool_file_id).first()
        return storage.load(tool_file.file_key) if tool_file else b""
    return b""


def file_dict(row: SkillDraftFile, *, with_id: bool = True) -> dict:
    return {
        "id": str(row.id) if with_id else None,
        "path": row.path,
        "kind": row.kind,
        "storage": row.storage,
        "mime_type": row.mime_type,
        "content": row.content_text if row.storage == "text" else None,
        "tool_file_id": str(row.tool_file_id) if row.tool_file_id else None,
        "size": row.size if row.kind == "file" else 0,
        "hash": row.hash,
    }


def _ensure_parents(skill: Skill, path: str):
    parts = path.split("/")
    for depth in range(1, len(parts)):
        folder = "/".join(parts[:depth])
        if not SkillDraftFile.objects.filter(skill_id=skill.id, path=folder).exists():
            SkillDraftFile.objects.create(id=uuid7(), skill_id=skill.id, path=folder, kind="directory")


def put_text(skill: Skill, path: str, content: str):
    data = content.encode()
    row = SkillDraftFile.objects.filter(skill_id=skill.id, path=path).first() or SkillDraftFile(id=uuid7(), skill_id=skill.id, path=path)
    row.kind, row.storage, row.mime_type, row.content_text, row.tool_file_id = "file", "text", mime_of(path), content, None
    row.size, row.hash, row.updated_at = len(data), sha(data), utcnow()
    _ensure_parents(skill, path)
    row.save()
    if path == "SKILL.md":
        fields, _ = front_matter(content)
        if "description" in fields and isinstance(fields["description"], str):
            skill.description = fields["description"][:1024]


def put_tool_file(skill: Skill, path: str, tool_file_id):
    tool_file = ToolFile.objects.filter(id=tool_file_id, tenant_id=skill.tenant_id).first()
    if tool_file is None:
        raise ApiError(404, "skill_file_not_found", "skill upload file was not found")
    row = SkillDraftFile.objects.filter(skill_id=skill.id, path=path).first() or SkillDraftFile(id=uuid7(), skill_id=skill.id, path=path)
    row.kind, row.storage, row.mime_type, row.content_text, row.tool_file_id = "file", "tool_file", tool_file.mimetype, None, tool_file.id
    row.size, row.hash, row.updated_at = None, None, utcnow()
    _ensure_parents(skill, path)
    row.save()


def draft_missing() -> ApiError:
    return ApiError(404, "skill_file_not_found", "skill draft file was not found")


def apply_operation(skill: Skill, payload):
    op, path = payload.operation.value, payload.path.strip("/")
    if op == "upsert_text":
        put_text(skill, path, payload.content or "")
    elif op == "upsert_tool_file":
        put_tool_file(skill, path, payload.tool_file_id)
    elif op == "mkdir":
        if not SkillDraftFile.objects.filter(skill_id=skill.id, path=path).exists():
            _ensure_parents(skill, path)
            SkillDraftFile.objects.create(id=uuid7(), skill_id=skill.id, path=path, kind="directory")
    elif op == "delete":
        rows = SkillDraftFile.objects.filter(skill_id=skill.id).filter(path=path) | SkillDraftFile.objects.filter(
            skill_id=skill.id, path__startswith=f"{path}/"
        )
        if not rows.exists():
            raise draft_missing()
        rows.delete()
    elif op == "rename":
        target = (payload.target_path or "").strip("/")
        moved = list(SkillDraftFile.objects.filter(skill_id=skill.id, path=path)) + list(
            SkillDraftFile.objects.filter(skill_id=skill.id, path__startswith=f"{path}/")
        )
        if not moved:
            raise draft_missing()
        for row in moved:  # a moved row is a new row (it gets a new id, as in Dify)
            old_id = row.id
            row.id, row.path = uuid7(), target + row.path[len(path) :]
            SkillDraftFile.objects.filter(id=old_id).delete()
            row.save(force_insert=True)
        _ensure_parents(skill, target)


def replace_tree(skill: Skill, files: dict[str, bytes], folders: set[str]):
    SkillDraftFile.objects.filter(skill_id=skill.id).delete()
    for folder in sorted(folders):
        SkillDraftFile.objects.create(id=uuid7(), skill_id=skill.id, path=folder, kind="directory")
    for path, data in sorted(files.items()):
        _ensure_parents(skill, path)
        try:
            put_text(skill, path, data.decode("utf-8"))
        except UnicodeDecodeError:
            tool_file = save_tool_file(skill, data, path.rsplit("/", 1)[-1], mime_of(path))
            put_tool_file(skill, path, tool_file.id)


def save_tool_file(skill_or_tenant, data: bytes, name: str, mimetype: str, user_id=None) -> ToolFile:
    tenant_id = getattr(skill_or_tenant, "tenant_id", skill_or_tenant)
    extension = mimetypes.guess_extension(mimetype) or ".bin"
    key = f"tools/{tenant_id}/{uuid.uuid4().hex}{extension}"
    storage.save(key, data)
    return ToolFile.objects.create(
        user_id=user_id or getattr(skill_or_tenant, "created_by", None) or uuid.uuid4(),
        tenant_id=tenant_id,
        conversation_id=None,
        file_key=key,
        mimetype=mimetype,
        name=name,
        size=len(data),
    )


# ------------------------------------------------------------------ skills


def _names(*ids) -> dict:
    return {a.id: a.name for a in Account.objects.filter(id__in=[i for i in ids if i])}


def reference_count(skill: Skill) -> int:
    """How many agents use the skill."""
    from apps.agent_apps.models import AgentSkillBinding

    return AgentSkillBinding.objects.filter(tenant_id=skill.tenant_id, skill_id=skill.id).count()


def published(skill: Skill) -> dict:
    """The name, display name and description of the skill's latest published version (what agents get), or none."""
    latest = SkillVersion.objects.filter(id=skill.latest_published_version_id).first() if skill.latest_published_version_id else None
    if latest is None:
        return {}
    try:
        manifest_ = json.loads(latest.manifest or "{}")
    except ValueError:
        return {}
    return {k: manifest_[k] for k in ("name", "display_name", "description") if isinstance(manifest_.get(k), str)}


def skill_dict(skill: Skill, *, files: bool = True, file_ids: bool | set = True) -> dict:
    """`file_ids` True: every draft file shows its id; a set: only those moved (the ones a file operation created)."""
    latest = SkillVersion.objects.filter(id=skill.latest_published_version_id).first() if skill.latest_published_version_id else None
    names = _names(skill.created_by, skill.updated_by)
    out = {
        "id": str(skill.id),
        "name": skill.name,
        "display_name": skill.display_name,
        "icon": skill.icon,
        "description": skill.description,
        "name_manually_edited": skill.name_manually_edited,
        "visibility": skill.visibility,
        "tags": tags_of(skill),
        "latest_published_version_id": str(latest.id) if latest else None,
        "latest_published_version_number": latest.version_number if latest else None,
        "latest_published_at": epoch(latest.created_at) if latest else None,
        "reference_count": reference_count(skill),
        "created_by": str(skill.created_by) if skill.created_by else None,
        "created_by_name": names.get(skill.created_by),
        "updated_by": str(skill.updated_by) if skill.updated_by else None,
        "updated_by_name": names.get(skill.updated_by),
        "created_at": epoch(skill.created_at),
        "updated_at": epoch(skill.updated_at),
    }
    if files:
        out["files"] = [file_dict(r, with_id=file_ids if isinstance(file_ids, bool) else r.id in file_ids) for r in draft_files(skill)]
    return out


def touch(skill: Skill, account_id):
    skill.updated_by, skill.updated_at = account_id, utcnow()
    skill.save()


def slug(text: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:64]


def title_of(name: str) -> str:
    return " ".join(part.capitalize() for part in re.split(r"[-_]+", name) if part)


def create(
    ctx,
    *,
    name: str,
    display_name: str | None,
    icon: str,
    tags: list[str],
    description: str | None = None,
    files: dict[str, bytes] | None = None,
    folders: set | None = None,
    manual: bool = True,
) -> Skill:
    """`manual` off: the name came from the display name and follows it (a skill made without a name)."""
    if Skill.objects.filter(tenant_id=ctx.tenant.id).count() >= MAX_SKILLS:
        raise ApiError(400, "skill_limit_exceeded", f"a workspace can have at most {MAX_SKILLS} skills")
    if Skill.objects.filter(tenant_id=ctx.tenant.id, name=name).exists():
        raise internal_error()  # Dify answers a taken name with an unhandled unique violation (flow ze)
    try:
        with transaction.atomic():
            skill = Skill.objects.create(
                id=uuid7(),
                tenant_id=ctx.tenant.id,
                name=name,
                display_name=display_name or title_of(name),
                icon=icon or "📄",
                description=description or DEFAULT_DESCRIPTION,
                name_manually_edited=manual,
                created_by=ctx.account.id,
                updated_by=ctx.account.id,
            )
            if files is None:
                put_text(skill, "SKILL.md", skill_md(name, skill.description, None, f"\n# {skill.display_name}\n"))
            else:
                replace_tree(skill, files, folders or set())
            skill.save()
            set_tags(ctx, skill, tags)
    except IntegrityError as exc:
        raise internal_error() from exc
    return skill


def delete(skill: Skill):
    from apps.agent_apps.models import AgentSkillBinding

    with transaction.atomic():
        AgentSkillBinding.objects.filter(tenant_id=skill.tenant_id, skill_id=skill.id).delete()
        TagBinding.objects.filter(tenant_id=skill.tenant_id, target_id=skill.id).delete()
        SkillDraftFile.objects.filter(skill_id=skill.id).delete()
        SkillVersion.objects.filter(skill_id=skill.id).delete()
        skill.delete()


# ------------------------------------------------------------------ versions and packages


def package_tree(skill: Skill, *, rename: str | None = None) -> tuple[dict[str, bytes], set[str]]:
    """The draft as packaged: SKILL.md with its front matter written out, files and folders."""
    files, folders = {}, set()
    for row in draft_files(skill):
        if row.kind == "directory":
            folders.add(row.path)
        else:
            files[row.path] = file_bytes(row)
    text = files.get("SKILL.md", b"").decode("utf-8", "replace")
    fields, body = front_matter(text)
    description = str(fields["description"]) if isinstance(fields.get("description"), str) else skill.description
    files["SKILL.md"] = skill_md(rename or skill.name, description, skill.display_name, body).encode()
    return files, folders


def pack(files: dict[str, bytes], folders: set[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        entries = sorted([(f"{d}/", None) for d in folders] + list(files.items()), key=lambda e: e[0])
        ordered = [e for e in entries if e[0] == "SKILL.md"] + [e for e in entries if e[0] != "SKILL.md"]
        for path, data in ordered:
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data or b"")
    return buf.getvalue()


def manifest(skill: Skill, files: dict[str, bytes], folders: set[str]) -> dict:
    return {
        "name": skill.name,
        "display_name": skill.display_name,
        "description": skill.description,
        "files": [{"path": p, "size": len(d), "hash": sha(d), "mime_type": mime_of(p)} for p, d in sorted(files.items())],
        "directories": sorted(folders),
    }


def publish(ctx, skill: Skill, publish_note: str, version_name: str | None) -> SkillVersion:
    files, folders = package_tree(skill)
    archive = pack(files, folders)
    tool_file = save_tool_file(skill, archive, f"{skill.name}.zip", "application/zip", ctx.account.id)
    last = SkillVersion.objects.filter(skill_id=skill.id).order_by("-version_number").first()
    with transaction.atomic():
        version = SkillVersion.objects.create(
            id=uuid7(),
            skill_id=skill.id,
            version_number=(last.version_number + 1) if last else 1,
            version_name=version_name or "",
            publish_note=publish_note or "",
            manifest=json.dumps(manifest(skill, files, folders), ensure_ascii=False),
            archive_tool_file_id=tool_file.id,
            hash_code=sha(archive),
            archive_size=len(archive),
            published_by=ctx.account.id,
        )
        skill.latest_published_version_id = version.id
        touch(skill, ctx.account.id)
        # the version is as new as the skill it publishes: a skill edited after it shows unpublished changes
        version.created_at = version.updated_at = skill.updated_at
        version.save(update_fields=["created_at", "updated_at"])
    return version


def version_files(version: SkillVersion) -> tuple[dict[str, bytes], set[str]]:
    tool_file = ToolFile.objects.filter(id=version.archive_tool_file_id).first()
    files: dict[str, bytes] = {}
    folders: set[str] = set()
    if tool_file is None:
        return files, folders
    archive = zipfile.ZipFile(io.BytesIO(storage.load(tool_file.file_key)))
    for name in archive.namelist():
        if name.endswith("/"):
            folders.add(name.rstrip("/"))
        else:
            files[name] = archive.read(name)
    return files, folders


def version_dict(version: SkillVersion, *, names: dict | None = None, latest_id=None, with_files: bool = False) -> dict:
    out = {
        "id": str(version.id),
        "skill_id": str(version.skill_id),
        "version_number": version.version_number,
        "version_name": version.version_name,
        "publish_note": version.publish_note,
        "hash_code": version.hash_code,
        "archive_size": version.archive_size,
        "is_latest": latest_id is not None and str(latest_id) == str(version.id),
        "published_by": str(version.published_by) if version.published_by else None,
        "published_by_name": (names or {}).get(version.published_by),
        "created_at": epoch(version.created_at),
    }
    if with_files:
        files, _ = version_files(version)
        out["files"] = []
        for path, data in sorted(files.items()):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
            out["files"].append(
                {
                    "id": None,
                    "path": path,
                    "kind": "file",
                    "storage": "text" if text is not None else "tool_file",
                    "mime_type": mime_of(path),
                    "content": text,
                    "tool_file_id": None,
                    "size": len(data),
                    "hash": sha(data),
                }
            )
    return out


def get_version(skill: Skill, version_id) -> SkillVersion:
    try:
        key = uuid.UUID(str(version_id))
    except ValueError as exc:
        raise ApiError(404, "skill_version_not_found", "skill version not found") from exc
    version = SkillVersion.objects.filter(id=key, skill_id=skill.id).first()
    if version is None:
        raise ApiError(404, "skill_version_not_found", "skill version not found")
    return version


def restore(ctx, skill: Skill, version: SkillVersion):
    files, folders = version_files(version)
    with transaction.atomic():
        replace_tree(skill, files, folders)
        touch(skill, ctx.account.id)


def delete_version(skill: Skill, version: SkillVersion):
    with transaction.atomic():
        version.delete()
        latest = SkillVersion.objects.filter(skill_id=skill.id).order_by("-version_number").first()
        skill.latest_published_version_id = latest.id if latest else None
        skill.save(update_fields=["latest_published_version_id"])


def read_package(data: bytes) -> tuple[str, str, str | None, dict[str, bytes], set[str]]:
    """(name, description, display name, files, folders) of a skill zip (a top folder holding SKILL.md is dropped)."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = archive.namelist()
        contents = {n: archive.read(n) for n in names if not n.endswith("/")}
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ApiError(400, "invalid_skill_package", "skill package must be a valid zip") from exc
    md = sorted((n for n in contents if n.rsplit("/", 1)[-1] == "SKILL.md"), key=lambda n: n.count("/"))
    root = md[0][: -len("SKILL.md")] if md else ""
    files = {n[len(root) :]: b for n, b in contents.items() if n.startswith(root)}
    folders = {n[len(root) :].rstrip("/") for n in names if n.endswith("/") and n.startswith(root) and n != root}
    for path in files:
        parts = path.split("/")
        folders.update("/".join(parts[:d]) for d in range(1, len(parts)))
    fields, _ = front_matter(files.get("SKILL.md", b"").decode("utf-8", "replace"))
    meta: dict = fields["metadata"] if isinstance(fields.get("metadata"), dict) else {}
    name = str(fields["name"]) if isinstance(fields.get("name"), str) else root.strip("/")
    description = str(fields["description"]) if isinstance(fields.get("description"), str) else ""
    display = meta.get("display-name")
    return name, description, str(display) if display is not None else None, files, folders


def import_package(ctx, data: bytes) -> Skill:
    name, description, display_name, files, folders = read_package(data)
    skill = create(ctx, name=name, display_name=display_name, icon="📄", tags=[], description=description, files=files, folders=folders)
    _rewrite_skill_md(skill)
    return skill


def _rewrite_skill_md(skill: Skill, rename: str | None = None):
    files, _ = package_tree(skill, rename=rename)
    put_text(skill, "SKILL.md", files["SKILL.md"].decode())
    skill.save()


def duplicate(ctx, skill: Skill) -> Skill:
    files, folders = {}, set()
    for row in draft_files(skill):
        if row.kind == "directory":
            folders.add(row.path)
        else:
            files[row.path] = file_bytes(row)
    name = f"{skill.name}-copy"
    copy = create(
        ctx,
        name=name,
        display_name=f"{skill.display_name} (copy)",
        icon=skill.icon,
        tags=tags_of(skill),
        description=skill.description,
        files=files,
        folders=folders,
    )
    _rewrite_skill_md(copy)
    return copy
