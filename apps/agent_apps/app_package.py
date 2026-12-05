"""An agent's app package (`.ifpkg`) [web flow web-agents: Export Agent, a version's Export Agent, Import App; the keys
of `app.yaml` under `agent` and the manifest's `assets` are HCC's own].

The zip holds `manifest.yaml`, `app.yaml` (the app, its site, and the agent: role and configuration without its file
references) and the configuration's files (`f_000001.md`, …) and embedded skills (`s_000001.zip`, …), each listed in
the manifest with its digest. An export takes the current draft, or one published version (`version_id`); the ids of
knowledge bases are encrypted as in a workflow export. An import makes a new agent in Drafts, under a free name, with
the package's configuration, files and skills.
"""

import hashlib
import io
import json
import zipfile

import yaml

from apps.applications.models import App
from apps.files.models import ToolFile, UploadFile
from apps.files.services import save_upload
from apps.workflows import dsl
from core import storage

from . import config_package as package
from . import service
from . import soul as souls
from .models import Agent

FILE_PATH = "f_{:06d}{}"
SKILL_PATH = "s_{:06d}.zip"


def _with_dataset_ids(soul: dict, convert) -> dict:
    soul = json.loads(json.dumps(soul))
    for entry in (soul.get("knowledge") or {}).get("sets") or []:
        for dataset in entry.get("datasets") or []:
            if dataset.get("id"):
                dataset["id"] = convert(str(dataset["id"])) or dataset["id"]
    return soul


def _extension(name: str) -> str:
    return "." + name.rsplit(".", 1)[1] if "." in name else ""


def _file_bytes(ref: dict) -> bytes | None:
    upload = UploadFile.objects.filter(id=str(ref.get("file_id") or "")).first() if ref.get("file_id") else None
    return storage.load(upload.key) if upload is not None else None


def _skill_bytes(ref: dict) -> bytes | None:
    row = ToolFile.objects.filter(id=str(ref.get("file_id") or "")).first() if ref.get("file_id") else None
    return storage.load(row.file_key) if row is not None else None


def _soul_of(agent: Agent, version_id: str | None) -> dict:
    if version_id:
        return souls.load(service.get_version(agent, version_id).config_snapshot)
    return service.current_soul(agent)


def export(agent: Agent, app: App, *, version_id: str | None = None, include_secret: bool = False) -> tuple[bytes, str]:
    soul = souls.normalized(_soul_of(agent, version_id))
    tenant_id = str(agent.tenant_id)
    assets: dict[str, bytes] = {}
    files: list[dict] = []
    skills: list[dict] = []
    for ref in soul.pop("config_files", None) or []:
        body = _file_bytes(ref)
        if body is not None:
            path = FILE_PATH.format(len(files) + 1, _extension(ref["name"]))
            assets[path] = body
            files.append({"name": ref["name"], "path": path, "mime_type": ref.get("mime_type")})
    for ref in soul.pop("config_skills", None) or []:
        body = _skill_bytes(ref)
        if body is not None:
            path = SKILL_PATH.format(len(skills) + 1)
            assets[path] = body
            skills.append({"name": ref["name"], "description": ref.get("description") or "", "path": path})
    if not include_secret:
        soul.setdefault("env", {})["secret_refs"] = []
    soul = _with_dataset_ids(soul, lambda d: dsl.encrypt_dataset_id(tenant_id, d))
    model = soul.get("model") or {}
    tools = (soul.get("tools") or {}).get("dify_tools") or []
    graph = {
        "nodes": [{"data": {"type": "llm", "model": {"provider": model.get("model_provider")}}}]
        + [{"data": {"type": "tool", "provider_type": t.get("provider_type"), "provider_id": t.get("provider_id")}} for t in tools]
    }
    data = {
        "app": {
            "description": app.description,
            "icon": app.icon,
            "icon_background": app.icon_background,
            "icon_type": app.icon_type,
            "mode": app.mode,
            "name": app.name,
            "use_icon_as_answer_icon": app.use_icon_as_answer_icon,
        },
        "kind": "app",
        "version": dsl.CURRENT_VERSION,
        "site": dsl._site_section(app),
        "dependencies": dsl.dependencies(tenant_id, graph),
        "agent": {"role": agent.role or "", "soul": soul, "files": files, "skills": skills},
    }
    text = yaml.dump(data, allow_unicode=True).encode()
    manifest = {
        "apps": [{"path": "app.yaml", "sha256": hashlib.sha256(text).hexdigest(), "size": len(text)}],
        "assets": [{"path": path, "sha256": hashlib.sha256(body).hexdigest(), "size": len(body)} for path, body in assets.items()],
        "format": "dify.app",
        "format_version": 2,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.yaml", yaml.dump(manifest, allow_unicode=True))
        archive.writestr("app.yaml", text)
        for path, body in assets.items():
            archive.writestr(path, body)
    return buffer.getvalue(), f"{dsl.slug(app.name)}.ifpkg"


def read_assets(data: bytes) -> dict[str, bytes]:
    """The files a package's manifest lists besides its app, each checked against its digest."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = yaml.safe_load(archive.read("manifest.yaml")) or {}
        assets = {}
        for entry in manifest.get("assets") or []:
            body = archive.read(entry["path"])
            if entry.get("sha256") and hashlib.sha256(body).hexdigest() != entry["sha256"]:
                raise ValueError("App package checksum mismatch")
            assets[entry["path"]] = body
    return assets


def _free_name(tenant_id, name: str) -> str:
    taken = set(Agent.objects.filter(tenant_id=tenant_id, scope="roster", status="active").values_list("name", flat=True))
    if name not in taken:
        return name
    n = 1
    while f"{name} ({n})" in taken:
        n += 1
    return f"{name} ({n})"


def import_agent(ctx, data: dict, assets: dict[str, bytes], overrides: dict) -> App:
    section, agent_section = data.get("app") or {}, data.get("agent") or {}
    tenant_id = str(ctx.tenant.id)
    soul = _with_dataset_ids(agent_section.get("soul") or {}, lambda v: dsl.decrypt_dataset_id(tenant_id, v) or dsl._plain_id(v))
    soul.pop("config_files", None)
    soul.pop("config_skills", None)
    soul = souls.normalized(soul)
    files: list[dict] = []
    skills: list[dict] = []
    for entry in agent_section.get("files") or []:
        body = assets.get(entry.get("path") or "")
        if body is None:
            continue
        upload = save_upload(ctx, entry["name"], body, entry.get("mime_type"))
        files.append(
            {
                "name": upload.name,
                "file_kind": "upload_file",
                "file_id": str(upload.id),
                "is_missing": False,
                "size": upload.size,
                "hash": upload.hash,
                "mime_type": upload.mime_type,
            }
        )
    for entry in agent_section.get("skills") or []:
        body = assets.get(entry.get("path") or "")
        if body is None:
            continue
        name = entry.get("name") or ""
        row = package.save_tool_file(ctx.tenant.id, ctx.account.id, body, f"{name}.zip", "application/zip")
        skills.append(
            {
                "name": name,
                "description": entry.get("description") or "",
                "file_kind": "tool_file",
                "file_id": str(row.id),
                "is_missing": False,
                "size": len(body),
                "hash": hashlib.sha256(body).hexdigest(),
                "mime_type": "application/zip",
            }
        )
    soul["config_files"], soul["config_skills"] = files, skills
    agent = service.create_roster_agent(
        ctx,
        name=_free_name(ctx.tenant.id, overrides.get("name") or section.get("name") or ""),
        description=str(overrides["description"] if overrides.get("description") is not None else section.get("description") or ""),
        role=agent_section.get("role") or "",
        icon_type=overrides.get("icon_type") or section.get("icon_type"),
        icon=overrides.get("icon") or section.get("icon"),
        icon_background=overrides.get("icon_background") or section.get("icon_background"),
        soul=soul,
    )
    return service.backing_app(agent)
