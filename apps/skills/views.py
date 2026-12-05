"""Console routes of workspace skills: `/console/api/workspaces/current/skills/*` [Hợp đồng: Dify 1.20.0, flow ze]."""

import uuid

from django.db.models import Q
from django.http import HttpResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from apps.agent_apps import schemas
from core.errors import ApiError, RawJsonError, forbidden
from core.http import console, ok
from core.payload import body, json_body, query
from core.timefmt import epoch

from . import service
from .models import Skill, SkillDraftFile, SkillVersion

MAX_AGENT_SKILLS = 20  # library skills of one agent


def _editor(ctx):
    if not ctx.is_editor:
        raise forbidden()


class SkillCreatePayload(BaseModel):
    """Named like Dify's model: the class name shows in the validation message."""

    name: str | None = None
    display_name: str | None = None
    icon: str = "📄"
    tags: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, value):
        if value is not None and not service.NAME_PATTERN.match(value):
            raise ValueError(f"config skill name '{value}' must match ^[a-z0-9][a-z0-9_-]{{0,63}}$")
        return value


class ListQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    keyword: str | None = None
    tag: str | None = None


@console
def skills(request, ctx):
    if request.method == "GET":
        q = query(request, ListQuery)
        rows = Skill.objects.filter(tenant_id=ctx.tenant.id)
        if q.keyword:  # by name or description
            rows = rows.filter(
                Q(name__icontains=q.keyword) | Q(display_name__icontains=q.keyword) | Q(description__icontains=q.keyword)
            )
        items = list(rows.order_by("-created_at"))
        if q.tag:
            items = [s for s in items if q.tag in service.tags_of(s)]
        total = len(items)
        page = items[(q.page - 1) * q.limit : q.page * q.limit]
        return ok(
            {
                "data": [service.skill_dict(s, files=False) for s in page],
                "page": q.page,
                "limit": q.limit,
                "total": total,
                "has_more": q.page * q.limit < total,
            }
        )
    _editor(ctx)
    try:
        payload = SkillCreatePayload.model_validate(json_body(request) or {})
    except ValidationError as exc:
        raise ApiError(400, "invalid_request", str(exc)) from exc
    display_name = payload.display_name
    if payload.name is None and not display_name:  # Create with nothing given: an untitled skill of its own name
        display_name, name = service.UNTITLED, f"untitled-skill-{uuid.uuid4().hex[:8]}"
    else:
        name = payload.name or service.slug(display_name or "") or "untitled-skill"
    skill = service.create(ctx, name=name, display_name=display_name, icon=payload.icon, tags=payload.tags, manual=payload.name is not None)
    return ok(service.skill_dict(skill), status=201)


@console
def skill_tags(request, ctx):
    return ok({"data": service.tag_counts(ctx)})


@console
def skill(request, ctx, skill_id):
    item = service.get_skill(ctx, skill_id)
    if request.method == "GET":
        return ok(service.skill_dict(item))
    _editor(ctx)
    if request.method == "DELETE":
        confirmation = body(request, schemas.SkillDeletePayload).confirmation_name
        if service.reference_count(item) and confirmation != item.display_name:
            raise ApiError(400, "skill_delete_confirmation_mismatch", "type the skill's name to delete a skill agents use")
        skill_id_text = str(item.id)
        service.delete(item)
        return ok({"deleted": True, "id": skill_id_text})
    payload = body(request, schemas.SkillMetadataPayload)
    _check_unchanged(item, payload.expected_updated_at)
    if payload.display_name is not None:
        item.display_name = payload.display_name
        service.follow_display_name(item)
    if payload.icon is not None:
        item.icon = payload.icon
    if payload.tags is not None:
        service.set_tags(ctx, item, payload.tags)
    service.touch(item, ctx.account.id)
    return ok(service.skill_dict(item, files=False))


def _check_unchanged(item: Skill, expected_updated_at: int | None):
    """A change made against an older copy of the skill is refused (409 skill_conflict)."""
    if expected_updated_at is not None and expected_updated_at != epoch(item.updated_at):
        raise RawJsonError(
            409,
            {
                "code": "skill_conflict",
                "message": "skill has been modified by another user",
                "status": 409,
                "details": {"current_updated_at": epoch(item.updated_at), "expected_updated_at": expected_updated_at},
            },
        )


# ------------------------------------------------------------------ draft files


def _valid_path(path: str) -> bool:
    """A path inside the skill folder: relative, no empty, `.` or `..` part, no backslash."""
    parts = path.split("/")
    return bool(path) and not path.startswith("/") and "\\" not in path and all(p not in ("", ".", "..") for p in parts)


class SkillDraftTreeItem(schemas.SkillDraftTreeItemPayload):
    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        if not _valid_path(value):
            raise ValueError("skill file path is invalid")
        return value


class SkillDraftTreePayload(schemas.SkillDraftTreePayload):
    files: list[SkillDraftTreeItem] = Field(default_factory=list)  # type: ignore[assignment]


@console
def files(request, ctx, skill_id):
    _editor(ctx)
    item = service.get_skill(ctx, skill_id)
    if request.method == "PUT":
        try:
            payload = SkillDraftTreePayload.model_validate(json_body(request) or {})
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", str(exc)) from exc
        _check_unchanged(item, payload.expected_updated_at)
        tree, folders = {}, set()
        for entry in payload.files:
            if entry.kind.value == "directory":
                folders.add(entry.path.strip("/"))
            elif entry.tool_file_id:
                tree[entry.path.strip("/")] = None
            else:
                tree[entry.path.strip("/")] = (entry.content or "").encode()
        SkillDraftFile.objects.filter(skill_id=item.id).delete()
        for folder in sorted(folders):
            SkillDraftFile.objects.create(id=service.uuid7(), skill_id=item.id, path=folder, kind="directory")
        for entry in payload.files:
            if entry.kind.value == "file":
                if entry.tool_file_id:
                    service.put_tool_file(item, entry.path.strip("/"), entry.tool_file_id)
                else:
                    service.put_text(item, entry.path.strip("/"), entry.content or "")
    else:
        before = set(SkillDraftFile.objects.filter(skill_id=item.id).values_list("id", "path"))
        service.apply_operation(item, body(request, schemas.SkillDraftFileOperationPayload))
        service.touch(item, ctx.account.id)
        # the answer shows ids only for the rows this operation created or moved (flow ze)
        created = {row_id for row_id, path in set(SkillDraftFile.objects.filter(skill_id=item.id).values_list("id", "path")) - before}
        return ok(service.skill_dict(item, file_ids=created))
    service.touch(item, ctx.account.id)
    # the whole tree is new: every row is shown with its id (flow zi)
    return ok(service.skill_dict(item))


@console
def files_check(request, ctx, skill_id):
    service.get_skill(ctx, skill_id)
    payload = body(request, schemas.SkillDraftFileCheckPayload)
    data = {}
    for entry in payload.files:
        filename = entry.path or entry.filename  # the folder given as path is taken for the file name, as Dify does
        extension = filename.rsplit(".", 1)[-1] if "." in filename else ""
        errors = [] if extension else [{"code": "missing_file_extension", "message": "file extension is required"}]
        data[entry.filename] = {
            "filename": filename,
            "path": entry.path,
            "size": entry.size,
            "mime_type": entry.mime_type,
            "extension": extension,
            "errors": errors,
        }
    return ok({"data": data})


@console
def files_upload(request, ctx):
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    data = upload.read()
    mimetype = upload.content_type or service.mime_of(upload.name)
    tool_file = service.save_tool_file(ctx.tenant.id, data, upload.name, mimetype, ctx.account.id)
    return ok(
        {"id": str(tool_file.id), "name": upload.name, "size": len(data), "mime_type": mimetype, "hash": service.sha(data)}, status=201
    )


class FileQuery(BaseModel):
    path: str
    version_id: str | None = None
    download: bool = False


def _read(item: Skill, q: FileQuery) -> tuple[bytes, str]:
    if q.version_id:
        files, _ = service.version_files(service.get_version(item, q.version_id))
        if q.path not in files:
            raise ApiError(404, "skill_file_not_found", "skill file was not found")
        if q.path == "SKILL.md":
            return files[q.path], "text/markdown"
        return files[q.path], service.mime_of(q.path)
    row = SkillDraftFile.objects.filter(skill_id=item.id, path=q.path, kind="file").first()
    if row is None:
        raise ApiError(404, "skill_file_not_found", "skill file was not found")
    return service.file_bytes(row), row.mime_type or service.mime_of(q.path)


@console
def file_preview(request, ctx, skill_id):
    item = service.get_skill(ctx, skill_id)
    q = query(request, FileQuery)
    data, mime = _read(item, q)
    return ok({"path": q.path, "content": data.decode("utf-8", "replace"), "mime_type": mime, "size": len(data), "hash": service.sha(data)})


@console
def file_content(request, ctx, skill_id):
    item = service.get_skill(ctx, skill_id)
    q = query(request, FileQuery)
    data, mime = _read(item, q)
    resp = HttpResponse(data, content_type=f"{mime}; charset=utf-8" if mime.startswith("text/") else mime)
    name = q.path.rsplit("/", 1)[-1]
    resp["Content-Disposition"] = f"inline; filename={name}"  # also with download=true (flow ze)
    resp["Cache-Control"] = "no-cache"
    resp["Accept-Ranges"] = "bytes"
    return resp


# ------------------------------------------------------------------ versions


@console
def publish(request, ctx, skill_id):
    _editor(ctx)
    item = service.get_skill(ctx, skill_id)
    payload = body(request, schemas.SkillPublishPayload)
    version = service.publish(ctx, item, payload.publish_note, payload.version_name)
    return ok(service.version_dict(version, latest_id=version.id))


def _names(versions) -> dict:
    return service._names(*[v.published_by for v in versions])


@console
def versions(request, ctx, skill_id):
    item = service.get_skill(ctx, skill_id)
    rows = list(SkillVersion.objects.filter(skill_id=item.id).order_by("-version_number"))
    names = _names(rows)
    return ok({"data": [service.version_dict(v, names=names, latest_id=item.latest_published_version_id) for v in rows]})


@console
def version(request, ctx, skill_id, version_id):
    item = service.get_skill(ctx, skill_id)
    row = service.get_version(item, version_id)
    if request.method == "GET":
        return ok(service.version_dict(row, names=_names([row]), latest_id=item.latest_published_version_id, with_files=True))
    _editor(ctx)
    if request.method == "DELETE":
        version_id = row.id
        service.delete_version(item, row)
        return ok(
            {
                "deleted": True,
                "id": str(version_id),
                "latest_published_version_id": str(item.latest_published_version_id) if item.latest_published_version_id else None,
            }
        )
    payload = body(request, schemas.SkillVersionUpdatePayload)
    row.publish_note = payload.publish_note or ""
    if payload.version_name is not None:
        row.version_name = payload.version_name
    row.save(update_fields=["publish_note", "version_name"])
    return ok(service.version_dict(row, names=_names([row]), latest_id=item.latest_published_version_id))


@console
def restore(request, ctx, skill_id):
    _editor(ctx)
    item = service.get_skill(ctx, skill_id)
    payload = body(request, schemas.SkillRestorePayload)
    service.restore(ctx, item, service.get_version(item, payload.version_id))
    return ok(service.skill_dict(item))


# ------------------------------------------------------------------ packages


@console
def export(request, ctx, skill_id):
    item = service.get_skill(ctx, skill_id)
    files_, folders = service.package_tree(item)
    data = service.pack(files_, folders)
    resp = HttpResponse(data, content_type="application/zip")
    resp["Content-Disposition"] = f"attachment; filename={item.name}.zip"
    resp["Cache-Control"] = "no-cache"
    resp["Accept-Ranges"] = "bytes"
    return resp


@console
def import_skill(request, ctx):
    _editor(ctx)
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    return ok(service.skill_dict(service.import_package(ctx, upload.read())), status=201)


@console
def duplicate(request, ctx, skill_id):
    _editor(ctx)
    return ok(service.skill_dict(service.duplicate(ctx, service.get_skill(ctx, skill_id))), status=201)


@console
def references(request, ctx, skill_id):
    from apps.agent_apps.models import Agent, AgentSkillBinding

    item = service.get_skill(ctx, skill_id)
    ids = AgentSkillBinding.objects.filter(tenant_id=item.tenant_id, skill_id=item.id).values_list("agent_id", flat=True)
    data = []
    for agent in Agent.objects.filter(id__in=list(ids)).order_by("created_at"):
        data.append(
            {
                "type": "agent",
                "agent_id": str(agent.id),
                "name": agent.name,
                "display_name": agent.name,
                "app_id": None,
                "agent_icon": agent.icon,
                "agent_icon_type": agent.icon_type,
                "agent_icon_background": agent.icon_background,
                "workflow_id": None,
                "workflow_name": None,
                "workflow_version": None,
                "workflow_icon": None,
                "workflow_icon_type": None,
                "workflow_icon_background": None,
                "node_id": None,
                "node_name": None,
            }
        )
    return ok({"data": data})


@console
def assist(request, ctx, skill_id):
    from . import assistant

    _editor(ctx)
    item = service.get_skill(ctx, skill_id)
    payload = body(request, schemas.SkillAssistMessagePayload)
    return assistant.respond(ctx, item, payload)


# ------------------------------------------------------------------ skills of an agent


@console
def agent_skills(request, ctx, agent_id):
    from apps.agent_apps import service as agents
    from apps.agent_apps.models import AgentSkillBinding

    agent = agents.get_agent(ctx, agent_id)
    if request.method == "PUT":
        _editor(ctx)
        payload = body(request, schemas.AgentSkillBindingsPayload)
        if len(set(payload.skill_ids)) > MAX_AGENT_SKILLS:
            raise ApiError(400, "agent_skill_limit_exceeded", f"an agent can use at most {MAX_AGENT_SKILLS} skills")
        found = {str(s.id) for s in Skill.objects.filter(tenant_id=ctx.tenant.id, id__in=payload.skill_ids)}
        AgentSkillBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id).delete()
        for priority, skill_id in enumerate(i for i in payload.skill_ids if i in found):
            AgentSkillBinding.objects.create(
                tenant_id=agent.tenant_id, agent_id=agent.id, skill_id=skill_id, priority=priority, created_by=ctx.account.id
            )
        return ok({"agent_id": str(agent.id), "skill_ids": [i for i in payload.skill_ids if i in found], "data": []})
    rows = list(AgentSkillBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id).order_by("priority"))
    skills_ = {s.id: s for s in Skill.objects.filter(id__in=[r.skill_id for r in rows])}
    data = []
    for row in rows:
        s = skills_.get(row.skill_id)
        if s is None:
            continue
        info = service.skill_dict(s, files=False)
        shown = {"name": s.name, "display_name": s.display_name, "description": s.description, **service.published(s)}
        data.append(
            {
                "id": info["id"],
                # what the agent runs: the latest published version, not the draft being edited (web-skills)
                "name": shown["name"],
                "display_name": shown["display_name"],
                "icon": s.icon,
                "description": shown["description"],
                "tags": info["tags"],
                "priority": row.priority,
                "status": "draft",
                "file_count": SkillDraftFile.objects.filter(skill_id=s.id, kind="file").count(),
                "latest_published_version_id": info["latest_published_version_id"],
                "latest_published_at": info["latest_published_at"],
                "updated_at": info["updated_at"],
            }
        )
    return ok({"agent_id": str(agent.id), "skill_ids": [str(r.skill_id) for r in rows], "data": data})
