"""App DSL 0.7.0: export as an .ifpkg package and import back [Hợp đồng: app.yaml keys app, dependencies,
kind, site, version, workflow | model_config; manifest.yaml keys apps[path, sha256, size], format,
format_version; import answer id, status, app_id, app_mode, current_dsl_version, imported_dsl_version,
error, warnings, permission_keys].

Measured on Dify 1.20.0 (flow d):
- GET /apps/<id>/export answers application/zip named "<slug of the app name>.ifpkg" holding
  manifest.yaml (format dify.app, format_version 2, the sha256 and size of app.yaml) then app.yaml;
  both are YAML with sorted keys and unicode kept
- knowledge-retrieval dataset_ids are written encrypted for the workspace: AES-256-CBC, key =
  sha256(workspace id), IV = the key's first 16 bytes, PKCS7, base64 (the same id always gives the
  same text, so export and re-export match); importing in that workspace decrypts them back
- dependencies list the plugin of every model the graph uses, as installed in the workspace:
  {"current_identifier": null, "type": "marketplace", "value": {"marketplace_plugin_unique_identifier",
  "version": null}}
- POST /apps/imports takes the package as multipart field "file" (name ending ".ifpkg") or JSON
  {"mode": "yaml-content", "yaml_content"} or {"mode": "yaml-url", "yaml_url"} (fetched through the SSRF
  proxy; a GitHub file page is read as its raw file); "name" (and description/icon fields) override the DSL's;
  the site comes from the DSL's site section; the answer has permission_keys [] and status
  "completed"; check-dependencies answers the dependencies whose plugin is not installed
Not measured (kept to the API's schema): a DSL newer than 0.7.0 waits as "pending" until
/apps/imports/<import_id>/confirm; package and github dependency shapes; secrets are left empty
unless include_secret=true; basic (non-workflow) apps carry their model_config.
"""

import base64
import hashlib
import io
import json
import re
import uuid
import zipfile

import httpx
import yaml
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from apps.applications import fields as app_fields
from apps.applications.models import App, AppModelConfig, Site
from core import kv
from core.errors import ApiError

from . import drafts
from . import variables as wvars

CURRENT_VERSION = "0.7.0"
WORKFLOW_MODES = ("workflow", "advanced-chat")
SITE_KEYS = ("chat_color_theme", "chat_color_theme_inverted", "copyright", "custom_disclaimer", "default_language", "description",
             "icon", "icon_background", "icon_type", "input_placeholder", "privacy_policy", "show_workflow_steps", "title",
             "use_icon_as_answer_icon")
MODEL_NODE_TYPES = ("llm", "question-classifier", "parameter-extractor")
PENDING_TTL = 600
MAX_DSL_SIZE = 10 * 1024 * 1024  # an app.yaml larger than this is refused (packages are read into memory)


# ------------------------------------------------------------------------------------- dataset ids


def _cipher(tenant_id: str) -> Cipher:
    key = hashlib.sha256(str(tenant_id).encode()).digest()
    return Cipher(algorithms.AES(key), modes.CBC(key[:16]))


def encrypt_dataset_id(tenant_id: str, dataset_id: str) -> str:
    padder = padding.PKCS7(128).padder()
    data = padder.update(str(dataset_id).encode()) + padder.finalize()
    encryptor = _cipher(tenant_id).encryptor()
    return base64.b64encode(encryptor.update(data) + encryptor.finalize()).decode()


def decrypt_dataset_id(tenant_id: str, value: str) -> str | None:
    """The dataset id, or None when the text was not written for this workspace (or is a plain id)."""
    try:
        decryptor = _cipher(tenant_id).decryptor()
        raw = decryptor.update(base64.b64decode(value)) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        text = (unpadder.update(raw) + unpadder.finalize()).decode()
        return str(uuid.UUID(text))
    except (ValueError, TypeError):
        return None


def _map_dataset_ids(graph: dict, convert) -> dict:
    graph = json.loads(json.dumps(graph))
    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        if data.get("type") == "knowledge-retrieval" and data.get("dataset_ids"):
            data["dataset_ids"] = [v for v in (convert(str(d)) for d in data["dataset_ids"]) if v]
    return graph


# ------------------------------------------------------------------------------------- dependencies


def _plugin_id(provider: str | None) -> str | None:
    parts = (provider or "").split("/")
    return "/".join(parts[:2]) if len(parts) >= 3 else None


def graph_plugin_ids(graph: dict) -> list[str]:
    """Plugins the graph's model and tool nodes come from, in order of first use."""
    found: list[str] = []

    def add(provider):
        pid = _plugin_id(provider)
        if pid and pid not in found:
            found.append(pid)

    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        kind = data.get("type")
        if kind in MODEL_NODE_TYPES:
            add((data.get("model") or {}).get("provider"))
        elif kind == "knowledge-retrieval":
            add(((data.get("multiple_retrieval_config") or {}).get("reranking_model") or {}).get("provider"))
            add(((data.get("single_retrieval_config") or {}).get("model") or {}).get("provider"))
        elif kind == "tool" and data.get("provider_type") == "builtin" and "/" in str(data.get("provider_id") or ""):
            add(data.get("provider_id"))
    return found


def _installations(tenant_id: str, plugin_ids: list[str]) -> dict[str, dict]:
    """The workspace's installations of these plugins, asked of the daemon as Dify does for an export (installation/
    fetch/batch with the graph's plugin ids, also when there are none: flows t, zu)."""
    from apps.plugins import daemon

    try:
        found = daemon.request("POST", str(tenant_id), "management/installation/fetch/batch", json_body={"plugin_ids": plugin_ids})
    except Exception:  # noqa: BLE001 - without the daemon no plugin counts as installed
        return {}
    return {p["plugin_id"]: p for p in found or [] if p.get("plugin_id")}


def dependency(installation: dict) -> dict:
    uid = installation.get("plugin_unique_identifier")
    source = installation.get("source")
    if source == "github":
        meta = installation.get("meta") or {}
        value = {"repo": meta.get("repo"), "version": meta.get("release") or installation.get("version"), "package": meta.get("package"),
                 "github_plugin_unique_identifier": uid}
        return {"current_identifier": None, "type": "github", "value": value}
    if source == "package":
        return {"current_identifier": None, "type": "package", "value": {"plugin_unique_identifier": uid, "version": None}}
    return {"current_identifier": None, "type": "marketplace", "value": {"marketplace_plugin_unique_identifier": uid, "version": None}}


def dependencies(tenant_id: str, graph: dict) -> list[dict]:
    ids = graph_plugin_ids(graph)
    installed = _installations(tenant_id, ids)
    return [dependency(installed[pid]) for pid in ids if pid in installed]


def _dependency_plugin_id(dep: dict) -> str | None:
    value = dep.get("value") or {}
    uid = value.get("marketplace_plugin_unique_identifier") or value.get("plugin_unique_identifier") or value.get(
        "github_plugin_unique_identifier") or ""
    return uid.split(":", 1)[0] or None


def _dependency_uid(dep: dict) -> str | None:
    value = dep.get("value") or {}
    return value.get("marketplace_plugin_unique_identifier") or value.get("plugin_unique_identifier") or value.get(
        "github_plugin_unique_identifier") or None


def leaked(tenant_id: str, deps: list[dict]) -> list[dict]:
    """The dependencies the workspace lacks, asked of the daemon as Dify does (installation/missing, flow t)."""
    from apps.plugins import daemon

    uids = [uid for uid in (_dependency_uid(d) for d in deps) if uid]
    if not uids:
        return []
    try:
        missing = daemon.request("POST", tenant_id, "management/installation/missing", json_body={"plugin_unique_identifiers": uids})
    except Exception:  # noqa: BLE001 - without the daemon every dependency counts as missing
        return deps
    absent = {m.get("plugin_unique_identifier") if isinstance(m, dict) else m for m in missing or []}
    return [d for d in deps if _dependency_uid(d) in absent]


# ------------------------------------------------------------------------------------- export


def slug(name: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]", "-", (name or "").lower())).strip("-") or "app"


def _dump(data) -> str:
    return yaml.dump(data, allow_unicode=True)


def _site_section(app: App) -> dict:
    site = Site.objects.filter(app_id=app.id).first()
    return {key: getattr(site, key) for key in SITE_KEYS} if site else {}


def _environment(workflow, include_secret: bool) -> list[dict]:
    out = []
    for item in wvars.environment_variables(workflow, decrypt=include_secret):
        if item.get("value_type") == "secret" and not include_secret:
            item = dict(item, value="")
        out.append(item)
    return out


def export_yaml(app: App, include_secret: bool = False) -> str:
    data: dict = {
        "app": {"description": app.description, "icon": app.icon, "icon_background": app.icon_background, "icon_type": app.icon_type,
                "mode": app.mode, "name": app.name, "use_icon_as_answer_icon": app.use_icon_as_answer_icon},
        "kind": "app", "site": _site_section(app), "version": CURRENT_VERSION,
    }
    if app.mode in WORKFLOW_MODES:
        draft = drafts.require_draft(app)
        graph = _map_dataset_ids(json.loads(draft.graph), lambda d: encrypt_dataset_id(str(app.tenant_id), d))
        data["dependencies"] = dependencies(str(app.tenant_id), graph)
        data["workflow"] = {"conversation_variables": wvars.conversation_variables(draft),
                            "environment_variables": _environment(draft, include_secret),
                            "features": json.loads(draft.features or "{}"), "graph": graph,
                            "rag_pipeline_variables": json.loads(draft.rag_pipeline_variables or "[]") or []}
    else:
        config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
        section = app_fields.model_config_dict(config) or {}
        for key in ("created_at", "created_by", "updated_at", "updated_by"):
            section.pop(key, None)
        model = section.get("model") or {}
        data["dependencies"] = dependencies(str(app.tenant_id), {"nodes": [{"data": {"type": "llm", "model": model}}]})
        data["model_config"] = section
    return _dump(data)


def export_package(app: App, include_secret: bool = False) -> tuple[bytes, str]:
    text = export_yaml(app, include_secret).encode()
    manifest = _dump({"apps": [{"path": "app.yaml", "sha256": hashlib.sha256(text).hexdigest(), "size": len(text)}],
                      "format": "dify.app", "format_version": 2}).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.yaml", manifest)
        archive.writestr("app.yaml", text)
    return buffer.getvalue(), f"{slug(app.name)}.ifpkg"


# ------------------------------------------------------------------------------------- import


def read_package(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            manifest = yaml.safe_load(archive.read("manifest.yaml")) or {}
            entry = next((a for a in manifest.get("apps") or [] if a.get("path")), {"path": "app.yaml"})
            if archive.getinfo(entry["path"]).file_size > MAX_DSL_SIZE:
                raise ValueError("App package is too large")
            text = archive.read(entry["path"])
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("Invalid app package") from exc
    if entry.get("sha256") and hashlib.sha256(text).hexdigest() != entry["sha256"]:
        raise ValueError("App package checksum mismatch")
    return text.decode("utf-8")


def fetch_url(url: str) -> str:
    """The DSL behind a URL, fetched through the SSRF proxy. A GitHub file page (`github.com/.../blob/...`) is read
    as its raw file. Raises ValueError with the import's error message."""
    from apps.workflows.runtime.http import proxy_for

    url = url.strip()
    if url.startswith("https://github.com/") and "/blob/" in url:
        url = url.replace("https://github.com/", "https://raw.githubusercontent.com/", 1).replace("/blob/", "/", 1)
    try:
        with httpx.Client(proxy=proxy_for(url), timeout=10, follow_redirects=True) as client:
            response = client.get(url)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(f"Error fetching YAML from URL: {exc}") from exc
    if len(response.content) > MAX_DSL_SIZE:
        raise ValueError("File size exceeds the limit of 10MB")
    if not response.content:
        raise ValueError("Empty content from url")
    return response.content.decode("utf-8")


def failed_answer(error: str) -> dict:
    return _answer(str(uuid.uuid4()), "failed", error=error)


def _version_tuple(version: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in str(version).split("."))
    except ValueError:
        return (0,)


def _answer(import_id: str, status: str, *, app: App | None = None, imported_version: str = "", error: str = "") -> dict:
    return {"id": import_id, "status": status, "app_id": str(app.id) if app else None, "app_mode": app.mode if app else None,
            "current_dsl_version": CURRENT_VERSION, "imported_dsl_version": imported_version, "error": error, "warnings": [],
            "permission_keys": []}


def import_dsl(ctx, text: str, overrides: dict, assets: dict[str, bytes] | None = None) -> tuple[int, dict]:
    """Import an app from its DSL; `assets` are the other files of its package (an agent's files and skills)."""
    import_id = str(uuid.uuid4())
    try:
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ValueError("Invalid YAML format: content must be a mapping")
    except (yaml.YAMLError, ValueError) as exc:
        return 400, _answer(import_id, "failed", error=f"Invalid YAML format: {exc}")
    version = str(data.get("version") or "0.1.0")
    if _version_tuple(version) > _version_tuple(CURRENT_VERSION):
        kv.client().setex(_pending_key(import_id), PENDING_TTL, json.dumps({
            "yaml": text, "overrides": overrides, "account_id": str(ctx.account.id),
            "assets": {path: base64.b64encode(body).decode() for path, body in (assets or {}).items()}}))
        return 202, _answer(import_id, "pending", imported_version=version)
    try:
        app = create_from_dsl(ctx, data, overrides, assets)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - a DSL that cannot be built is a failed import
        return 400, _answer(import_id, "failed", imported_version=version, error=str(exc))
    kv.client().setex(_dependencies_key(app.id), PENDING_TTL, json.dumps(data.get("dependencies") or []))
    return 200, _answer(import_id, "completed", app=app, imported_version=version)


def confirm(ctx, import_id: str) -> tuple[int, dict]:
    raw = kv.client().get(_pending_key(import_id))
    if not raw:
        return 400, _answer(import_id, "failed", error="Import information expired or does not exist")
    pending = json.loads(raw)
    kv.client().delete(_pending_key(import_id))
    data = yaml.safe_load(pending["yaml"]) or {}
    assets = {path: base64.b64decode(body) for path, body in (pending.get("assets") or {}).items()}
    app = create_from_dsl(ctx, data, pending.get("overrides") or {}, assets)
    return 200, _answer(import_id, "completed", app=app, imported_version=str(data.get("version") or ""))


def check_dependencies(app: App) -> dict:
    raw = kv.client().get(_dependencies_key(app.id))
    deps = json.loads(raw) if raw else []
    return {"leaked_dependencies": leaked(str(app.tenant_id), deps)}


def _pending_key(import_id: str) -> str:
    return f"app_import_info:{import_id}"


def _dependencies_key(app_id) -> str:
    return f"app_check_dependencies:{app_id}"


def create_from_dsl(ctx, data: dict, overrides: dict, assets: dict[str, bytes] | None = None) -> App:
    from apps.applications.views import create, save_model_config

    section = data.get("app") or {}
    mode = section.get("mode")
    if mode == "agent":
        from apps.agent_apps import app_package

        return app_package.import_agent(ctx, data, assets or {}, overrides)
    if mode not in ("workflow", "advanced-chat", "chat", "agent-chat", "completion"):
        raise ValueError(f"Invalid app mode: {mode}")
    app = create(ctx, name=overrides.get("name") or section.get("name") or "", mode=mode,
                 description=str(overrides["description"] if overrides.get("description") is not None
                                 else section.get("description") or ""),
                 icon_type=overrides.get("icon_type") or section.get("icon_type"), icon=overrides.get("icon") or section.get("icon"),
                 icon_background=overrides.get("icon_background") or section.get("icon_background"),
                 use_icon_as_answer_icon=bool(section.get("use_icon_as_answer_icon")))
    site_data = data.get("site") or {}
    if site_data:
        site = Site.objects.get(app_id=app.id)
        for key in SITE_KEYS:
            if key in site_data and key not in ("icon", "icon_type", "icon_background"):  # the site shows the app's icon
                value = site_data[key]
                setattr(site, key, "" if value is None and key == "custom_disclaimer" else value)
        site.save()
    if mode in WORKFLOW_MODES:
        workflow = data.get("workflow") or {}
        graph = _map_dataset_ids(workflow.get("graph") or {}, lambda v: decrypt_dataset_id(str(app.tenant_id), v) or _plain_id(v))
        drafts.save_draft(app, ctx.account.id, graph=graph, features=workflow.get("features") or {},
                          conversation_variables=workflow.get("conversation_variables") or [],
                          environment_variables=workflow.get("environment_variables") or [])
    elif data.get("model_config"):
        save_model_config(app, ctx.account.id, data["model_config"])
    return app


def _plain_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None
