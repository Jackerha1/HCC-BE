"""Console plugin routes: install from package or GitHub, list, upgrade, uninstall, tasks, permissions,
auto-upgrade, debugging key and plugin assets [Hợp đồng].

Installations live in the plugin daemon; these handlers translate each console call into the
daemon call(s) Dify 1.20.0 makes and shape the answer (entities.py). Plugins are never fetched
from the marketplace by these routes (plan decision: packages only).
"""

import mimetypes
from enum import StrEnum

import httpx
from django.conf import settings
from django.http import HttpResponse
from pydantic import BaseModel, ConfigDict, Field

from core.errors import ApiError, forbidden, internal_error
from core.http import console, console_image, ok
from core.payload import body, query

from . import daemon, entities
from .daemon import DaemonError
from .models import AutoUpgradeStrategy, PluginPermission


class InstallPermission(StrEnum):
    EVERYONE = "everyone"
    ADMINS = "admins"
    NOBODY = "noone"


class Strategy(StrEnum):
    DISABLED = "disabled"
    FIX_ONLY = "fix_only"
    LATEST = "latest"


class UpgradeMode(StrEnum):
    ALL = "all"
    PARTIAL = "partial"
    EXCLUDE = "exclude"


def _call(method, ctx, path, **kwargs):
    try:
        return daemon.request(method, str(ctx.tenant.id), path, **kwargs)
    except DaemonError as exc:
        raise exc.as_plugin_error() from exc


# ============================================================================ permissions


def permission_row(tenant_id) -> PluginPermission | None:
    return PluginPermission.objects.filter(tenant_id=tenant_id).first()


def _allowed(level: str, ctx) -> bool:
    if level == "everyone":
        return True
    if level == "admins":
        return ctx.is_admin_or_owner
    return False


def require_install(ctx):
    row = permission_row(ctx.tenant.id)
    if row and not _allowed(row.install_permission, ctx):
        raise forbidden()


def require_debug(ctx):
    row = permission_row(ctx.tenant.id)
    if row and not _allowed(row.debug_permission, ctx):
        raise forbidden()


@console
def permission_fetch(request, ctx):
    row = permission_row(ctx.tenant.id)
    if row is None:
        return ok({"install_permission": "everyone", "debug_permission": "everyone"})
    return ok({"install_permission": row.install_permission, "debug_permission": row.debug_permission})


class PermissionPayload(BaseModel):
    install_permission: InstallPermission = InstallPermission.EVERYONE
    debug_permission: InstallPermission = InstallPermission.EVERYONE


@console
def permission_change(request, ctx):
    if not ctx.is_admin_or_owner:
        raise forbidden()
    payload = body(request, PermissionPayload)
    PluginPermission.objects.update_or_create(
        tenant_id=ctx.tenant.id,
        defaults={"install_permission": payload.install_permission.value, "debug_permission": payload.debug_permission.value},
    )
    return ok({"success": True})


@console
def debugging_key(request, ctx):
    require_debug(ctx)
    data = _call("POST", ctx, "debugging/key")
    return ok({"key": data["key"], "host": settings.PLUGIN_REMOTE_INSTALL_HOST, "port": settings.PLUGIN_REMOTE_INSTALL_PORT})


# ============================================================================ auto upgrade

DEFAULT_UPGRADE = {
    "strategy_setting": "disabled",
    "upgrade_time_of_day": 79200,
    "upgrade_mode": "exclude",
    "exclude_plugins": [],
    "include_plugins": [],
}


class CategoryQuery(BaseModel):
    category: str


def _upgrade_settings(row: AutoUpgradeStrategy | None) -> dict:
    if row is None:
        return dict(DEFAULT_UPGRADE)
    return {
        "strategy_setting": row.strategy_setting,
        "upgrade_time_of_day": row.upgrade_time_of_day,
        "upgrade_mode": row.upgrade_mode,
        "exclude_plugins": row.exclude_plugins,
        "include_plugins": row.include_plugins,
    }


@console
def auto_upgrade_fetch(request, ctx):
    category = query(request, CategoryQuery).category
    row = AutoUpgradeStrategy.objects.filter(tenant_id=ctx.tenant.id, category=category).first()
    return ok({"category": category, "auto_upgrade": _upgrade_settings(row)})


class UpgradeSettings(BaseModel):
    strategy_setting: Strategy = Strategy.FIX_ONLY
    upgrade_time_of_day: int = 0
    upgrade_mode: UpgradeMode = UpgradeMode.EXCLUDE
    exclude_plugins: list[str] = Field(default_factory=list)
    include_plugins: list[str] = Field(default_factory=list)


class UpgradeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str
    auto_upgrade: UpgradeSettings


@console
def auto_upgrade_change(request, ctx):
    if not ctx.is_admin_or_owner:
        raise forbidden()
    payload = body(request, UpgradeChange)
    AutoUpgradeStrategy.objects.update_or_create(
        tenant_id=ctx.tenant.id, category=payload.category, defaults=payload.auto_upgrade.model_dump(mode="json")
    )
    return ok({"success": True})


class UpgradeExclude(BaseModel):
    category: str
    plugin_id: str


@console
def auto_upgrade_exclude(request, ctx):
    if not ctx.is_admin_or_owner:
        raise forbidden()
    payload = body(request, UpgradeExclude)
    row = AutoUpgradeStrategy.objects.filter(tenant_id=ctx.tenant.id, category=payload.category).first()
    if row is None:
        AutoUpgradeStrategy.objects.create(
            tenant_id=ctx.tenant.id,
            category=payload.category,
            strategy_setting="fix_only",
            upgrade_time_of_day=0,
            upgrade_mode="exclude",
            exclude_plugins=[payload.plugin_id],
            include_plugins=[],
        )
    else:
        if row.upgrade_mode == "exclude":
            if payload.plugin_id not in row.exclude_plugins:
                row.exclude_plugins = [*row.exclude_plugins, payload.plugin_id]
        elif row.upgrade_mode == "partial":
            row.include_plugins = [p for p in row.include_plugins if p != payload.plugin_id]
        else:
            row.upgrade_mode, row.exclude_plugins = "exclude", [payload.plugin_id]
        row.save()
    return ok({"success": True})


# ============================================================================ listing


class PageQuery(BaseModel):
    page: int = 1
    page_size: int = 256


class CategoryPageQuery(PageQuery):
    query: str = ""
    language: str = "en_US"


@console
def plugin_list(request, ctx):
    page = query(request, PageQuery)
    data = _call("GET", ctx, "management/list", params={"page": page.page, "page_size": page.page_size, "response_type": "paged"})
    plugins = [entities.installation(p) for p in data["list"]]
    for plugin in plugins:
        if (plugin.get("declaration") or {}).get("endpoint"):
            # Endpoint counts of a plugin that declares endpoints come from its endpoint list.
            params = {"plugin_id": plugin["plugin_id"], "page": 1, "page_size": 100}
            endpoints = _call("GET", ctx, "endpoint/list/plugin", params=params) or []
            plugin["endpoints_setups"] = len(endpoints)
            plugin["endpoints_active"] = sum(1 for e in endpoints if e.get("enabled"))
    return ok({"plugins": plugins, "total": data["total"]})


@console
def installed_ids(request, ctx):
    category = query(request, CategoryQuery).category
    data = _call("GET", ctx, "management/installation/ids", params={"category": category})
    return ok({"plugin_ids": data["plugin_ids"]})


def builtin_tool_providers(tenant_id) -> list:
    """Tool providers built into the backend (not plugins): audio, code, time, webscraper."""
    from apps.tools import builtin

    return [builtin.provider_entity(p) for p in builtin.PROVIDERS.values()]


def _tags_of(request) -> list[str]:
    """The tags a list is filtered by: `tags` repeated or comma separated."""
    return [t for value in request.GET.getlist("tags") for t in value.split(",") if t]


def _builtin_matches(entity: dict, tags: list[str], text: str) -> bool:
    """A built-in tool provider is listed when it carries every tag asked for and its name or label holds the
    search text (measured: tag Utilities lists Audio and CurrentTime; "time" then leaves CurrentTime)."""
    if any(tag not in entity["labels"] for tag in tags):
        return False
    text = text.strip().lower()
    return not text or text in entity["name"].lower() or any(text in str(v).lower() for v in entity["label"].values())


@console
def category_list(request, ctx, category):
    page = query(request, CategoryPageQuery)
    tags = _tags_of(request)
    params = {"page": page.page, "page_size": page.page_size, "response_type": "paged", "query": page.query, "language": page.language}
    if tags:
        # the daemon filters by the tags installed plugins declare (a plugin being debugged is not among them)
        params["tags"] = tags
    data = _call("GET", ctx, f"management/{category}/list", params=params)
    builtin = builtin_tool_providers(ctx.tenant.id) if category == "tool" and page.page == 1 else []
    builtin = [b for b in builtin if _builtin_matches(b, tags, page.query)]
    return ok(
        {
            "plugins": [entities.installation(p) for p in data.get("list") or []],
            "builtin_tools": builtin,
            "has_more": data.get("has_more", False),
        }
    )


class IdsPayload(BaseModel):
    plugin_ids: list[str]


@console
def installations_by_ids(request, ctx):
    payload = body(request, IdsPayload)
    data = _call("POST", ctx, "management/installation/fetch/batch", json_body={"plugin_ids": payload.plugin_ids})
    return ok({"plugins": [entities.installation(p) for p in data or []]})


@console
def latest_versions(request, ctx):
    payload = body(request, IdsPayload)
    if not settings.MARKETPLACE_ENABLED:
        return ok({"versions": {}})
    from . import marketplace

    return ok({"versions": marketplace.latest_versions(payload.plugin_ids)})


class IdentifierQuery(BaseModel):
    plugin_unique_identifier: str


@console
def fetch_manifest(request, ctx):
    uid = query(request, IdentifierQuery).plugin_unique_identifier
    data = _call("GET", ctx, "management/fetch/manifest", params={"plugin_unique_identifier": uid})
    return ok({"manifest": entities.declaration(data)})


class ReadmeQuery(BaseModel):
    plugin_unique_identifier: str
    language: str = "en-US"


@console
def readme(request, ctx):
    q = query(request, ReadmeQuery)
    data = _call(
        "GET",
        ctx,
        "management/fetch/readme",
        params={"tenant_id": str(ctx.tenant.id), "plugin_unique_identifier": q.plugin_unique_identifier, "language": q.language},
    )
    return ok({"readme": (data or {}).get("content", "")})


class IconQuery(BaseModel):
    tenant_id: str
    filename: str


@console_image
def icon(request, ctx):
    q = query(request, IconQuery)
    resp = daemon.raw("GET", q.tenant_id, f"asset/{q.filename}")
    mime = mimetypes.guess_type(q.filename)[0] or "image/png"
    out = HttpResponse(resp.content, content_type=f"{mime}; charset=utf-8" if mime.startswith(("image/svg", "text/")) else mime)
    out["Cache-Control"] = "max-age=3600"
    return out


class AssetQuery(BaseModel):
    plugin_unique_identifier: str
    file_name: str


@console_image
def asset(request, ctx):
    q = query(request, AssetQuery)
    resp = daemon.raw(
        "GET",
        str(ctx.tenant.id),
        "extract-asset/",
        params={"plugin_unique_identifier": q.plugin_unique_identifier, "file_path": q.file_name},
    )
    return HttpResponse(resp.content, content_type="application/octet-stream")


# ============================================================================ install


def _file(request, field: str, limit: int) -> bytes:
    upload = request.FILES.get(field)
    if upload is None:
        raise ApiError(400, "bad_request_key_error", "The browser (or proxy) sent a request that this server could not understand.")
    content = upload.read()
    if len(content) > limit:
        raise ApiError(400, "plugin_error", f"File size exceeds the maximum allowed size of {limit} bytes.")
    return content


@console
def upload_pkg(request, ctx):
    require_install(ctx)
    content = _file(request, "pkg", settings.PLUGIN_MAX_PACKAGE_SIZE)
    data = _call(
        "POST",
        ctx,
        "management/install/upload/package",
        data={"verify_signature": "false"},
        files={"dify_pkg": ("dify_pkg", content, "application/octet-stream")},
    )
    return ok(_decoded(data))


def _decoded(data: dict) -> dict:
    return {
        "unique_identifier": data.get("unique_identifier"),
        "manifest": entities.declaration(data.get("manifest")),
        "verification": data.get("verification"),
    }


@console
def upload_bundle(request, ctx):
    require_install(ctx)
    content = _file(request, "bundle", settings.PLUGIN_MAX_BUNDLE_SIZE)
    try:
        data = daemon.request(
            "POST",
            str(ctx.tenant.id),
            "management/install/upload/bundle",
            data={"verify_signature": "false"},
            files={"dify_bundle": ("dify_bundle", content, "application/octet-stream")},
        )
    except DaemonError as exc:
        raise exc.as_invalid_param() from exc
    return ok(data)


def _decode(ctx, uid: str) -> dict:
    return _call("GET", ctx, "management/decode/from_identifier", params={"plugin_unique_identifier": uid, "PluginUniqueIdentifier": uid})


def _install(ctx, uids: list[str], source: str, metas: list[dict]):
    for uid in uids:
        _decode(ctx, uid)
    from . import services

    try:
        data = services.install_identifiers(str(ctx.tenant.id), uids, source, metas)
    except DaemonError as exc:
        raise exc.as_plugin_error() from exc
    return ok({"all_installed": data.get("all_installed", False), "task_id": data.get("task_id", ""), "task": None})


class InstallPkg(BaseModel):
    plugin_unique_identifiers: list[str]


@console
def install_pkg(request, ctx):
    require_install(ctx)
    payload = body(request, InstallPkg)
    return _install(
        ctx, payload.plugin_unique_identifiers, "package", [{"plugin_unique_identifier": uid} for uid in payload.plugin_unique_identifiers]
    )


class GithubRelease(BaseModel):
    repo: str
    version: str
    package: str


class InstallGithub(BaseModel):
    plugin_unique_identifier: str
    repo: str
    version: str
    package: str


@console
def install_github(request, ctx):
    require_install(ctx)
    payload = body(request, InstallGithub)
    return _install(
        ctx, [payload.plugin_unique_identifier], "github", [{"repo": payload.repo, "version": payload.version, "package": payload.package}]
    )


def _download_release(release: GithubRelease) -> bytes:
    url = f"https://github.com/{release.repo}/releases/download/{release.version}/{release.package}"
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=60)
    except httpx.HTTPError as exc:
        raise ApiError(400, "plugin_error", str(exc)) from exc
    if resp.status_code != 200:
        raise ApiError(400, "plugin_error", "file not found")
    return resp.content


@console
def upload_github(request, ctx):
    require_install(ctx)
    payload = body(request, GithubRelease)
    content = _download_release(payload)
    data = _call(
        "POST",
        ctx,
        "management/install/upload/package",
        data={"verify_signature": "false"},
        files={"dify_pkg": ("dify_pkg", content, "application/octet-stream")},
    )
    return ok(_decoded(data))


class UpgradeGithub(GithubRelease):
    original_plugin_unique_identifier: str
    new_plugin_unique_identifier: str


@console
def upgrade_github(request, ctx):
    require_install(ctx)
    payload = body(request, UpgradeGithub)
    data = _call(
        "POST",
        ctx,
        "management/install/upgrade",
        json_body={
            "original_plugin_unique_identifier": payload.original_plugin_unique_identifier,
            "new_plugin_unique_identifier": payload.new_plugin_unique_identifier,
            "source": "github",
            "meta": {"repo": payload.repo, "version": payload.version, "package": payload.package},
        },
    )
    return ok({"all_installed": data.get("all_installed", False), "task_id": data.get("task_id", ""), "task": None})


class UninstallPayload(BaseModel):
    plugin_installation_id: str


@console
def uninstall(request, ctx):
    require_install(ctx)
    payload = body(request, UninstallPayload)
    from . import services

    return ok({"success": services.uninstall(ctx, payload.plugin_installation_id)})


# ============================================================================ install tasks


@console
def task_list(request, ctx):
    page = query(request, PageQuery)
    data = _call("GET", ctx, "management/install/tasks", params={"page": page.page, "page_size": page.page_size})
    return ok({"tasks": [entities.task(t) for t in data or []]})


@console
def task_detail(request, ctx, task_id):
    try:
        data = daemon.request("GET", str(ctx.tenant.id), f"management/install/tasks/{task_id}")
    except DaemonError as exc:
        raise internal_error() if not exc.is_bad_request else exc.as_plugin_error() from exc
    return ok({"task": entities.task(data)})


@console
def task_delete(request, ctx, task_id):
    return ok({"success": _call("POST", ctx, f"management/install/tasks/{task_id}/delete")})


@console
def task_delete_item(request, ctx, task_id, identifier):
    return ok({"success": _call("POST", ctx, f"management/install/tasks/{task_id}/delete/{identifier}")})


@console
def task_delete_all(request, ctx):
    return ok({"success": _call("POST", ctx, "management/install/tasks/delete_all")})
