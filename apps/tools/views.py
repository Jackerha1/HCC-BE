"""Console routes of tool providers [Hợp đồng: paths, methods, answers]: lists, labels, built-in and plugin
providers with their credentials and OAuth clients, `api` providers and workflow providers. MCP
providers are in mcp_views.py."""

import json

from django.conf import settings
from django.http import HttpResponse
from pydantic import BaseModel, model_validator

from core.errors import internal_error
from core.http import console, console_image, ok, success
from core.payload import json_body, query, validate

from . import api_tools, builtin, plugin_auth, providers, workflow_tools
from .builtin import i18n
from .models import BuiltinToolProvider
from .providers import invalid, plugin_provider, user_name

LABEL_TEXT = {"search": "Search", "image": "Images", "videos": "Video", "weather": "Weather", "finance": "Finance", "design": "Design",
              "travel": "Travel", "social": "Social", "news": "News", "medical": "Health", "productivity": "Productivity",
              "education": "Learning", "business": "Business", "entertainment": "Entertainment", "utilities": "Utilities",
              "other": "Other", "rag": "Knowledge"}


class TypeQuery(BaseModel):
    type: str | None = None


# ============================================================================ lists


@console
def tool_providers(request, ctx):
    kind = query(request, TypeQuery).type
    return ok(providers.provider_list(ctx.tenant.id, kind or None))


@console
def tools_of_kind(request, ctx, kind):
    return ok(providers.provider_list(ctx.tenant.id, kind, with_tools=True))


@console
def tool_labels(request, ctx):
    icon = ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
            '<circle cx="8" cy="8" r="6" fill="none" stroke="#344054" stroke-width="1.5"/></svg>')
    return ok([{"name": name, "label": i18n(LABEL_TEXT[name]), "icon": icon} for name in providers.LABEL_NAMES])


# ============================================================================ built-in and plugin providers


def _builtin(provider: str):
    return builtin.PROVIDERS.get(provider)


def _plugin_or_error(ctx, provider: str) -> dict:
    found = plugin_provider(ctx.tenant.id, provider)
    if not found:
        raise invalid(f"plugin provider {provider} not found")
    return found


def _credential_rows(ctx, provider: str):
    return BuiltinToolProvider.objects.filter(tenant_id=ctx.tenant.id, provider=provider).order_by("-is_default", "created_at")


@console
def builtin_info(request, ctx, provider):
    if not _credential_rows(ctx, provider).exists():
        if _builtin(provider) is None:
            _plugin_or_error(ctx, provider)
        raise invalid(f"you have not added provider {provider}")
    return ok({"result": "success"})


@console
def builtin_tools(request, ctx, provider):
    found = _builtin(provider)
    if found is not None:
        return ok([builtin.tool_entity(found, t) for t in found.tools])
    item = _plugin_or_error(ctx, provider)
    identity = (item.get("declaration") or {}).get("identity") or {}
    labels = identity.get("tags") or []
    return ok([providers.plugin_tool_entity(identity, t, labels) for t in (item.get("declaration") or {}).get("tools") or []])


@console_image
def builtin_icon(request, ctx, provider):
    found = _builtin(provider)
    if found is None:
        raise internal_error()
    resp = HttpResponse(builtin.icon_svg(found).encode(), content_type="image/svg+xml; charset=utf-8")
    resp["Cache-Control"] = f"public, max-age={settings.TOOL_ICON_CACHE_MAX_AGE}"
    return resp


def _plugin_declaration(ctx, provider: str) -> tuple[dict, dict]:
    """A plugin provider and its declaration; a built-in provider has neither (it needs no credentials)."""
    if _builtin(provider) is not None:
        return {}, {}
    item = _plugin_or_error(ctx, provider)
    return item, plugin_auth.declaration_of(item)


@console
def credential_info(request, ctx, provider):
    _, declaration = _plugin_declaration(ctx, provider)
    found = plugin_auth.rows(ctx.tenant.id, ctx.account.id, provider)
    own = plugin_auth.tenant_client(ctx.tenant.id, provider)
    return ok({"credentials": [plugin_auth.listed(ctx.tenant.id, r, declaration) for r in found],
               "is_oauth_custom_client_enabled": bool(own and own.enabled),
               "supported_credential_types": plugin_auth.supported_types(declaration)})


@console
def credentials(request, ctx, provider):
    _, declaration = _plugin_declaration(ctx, provider)
    return ok([plugin_auth.listed(ctx.tenant.id, r, declaration) for r in plugin_auth.rows(ctx.tenant.id, ctx.account.id, provider)])


@console
def credential_schema(request, ctx, provider, credential_type):
    _, declaration = _plugin_declaration(ctx, provider)
    if credential_type in ("api-key", "api_key"):
        return ok(plugin_auth.api_key_schema(declaration))
    if credential_type in ("oauth2", "oauth"):
        return ok(plugin_auth.oauth_schema(declaration).get("credentials_schema") or [])
    return ok([])


class CredentialAdd(BaseModel):
    credentials: dict = {}
    type: str = "api-key"
    name: str | None = None
    visibility: str = "all_team_members"


class CredentialUpdate(BaseModel):
    credential_id: str
    name: str | None = None
    credentials: dict | None = None


def _row_or_error(ctx, provider: str, credential_id: str | None):
    row = plugin_auth.rows(ctx.tenant.id, ctx.account.id, provider).filter(id=credential_id).first() if credential_id else None
    if row is None:
        raise invalid(f"you have not added provider {provider}")
    return row


@console
def credential_add(request, ctx, provider):
    item, declaration = _plugin_declaration(ctx, provider)
    if not plugin_auth.supported_types(declaration):
        raise invalid(f"provider {provider} does not need credentials")
    payload = validate(CredentialAdd, json_body(request) or {})
    plugin_auth.add(ctx.tenant.id, ctx.account.id, provider, item, credential_type=payload.type, name=payload.name or "",
                    values=payload.credentials, visibility=payload.visibility)
    return success()


@console
def credential_update(request, ctx, provider):
    item, _ = _plugin_declaration(ctx, provider)
    payload = validate(CredentialUpdate, json_body(request) or {})
    row = _row_or_error(ctx, provider, payload.credential_id)
    plugin_auth.update(ctx.tenant.id, ctx.account.id, provider, item, row, name=payload.name, values=payload.credentials)
    return success()


@console
def credential_delete(request, ctx, provider):
    payload = json_body(request) or {}
    row = _row_or_error(ctx, provider, payload.get("credential_id"))
    plugin_auth.delete(ctx.tenant.id, provider, row)
    return success()


@console
def default_credential(request, ctx, provider):
    payload = json_body(request) or {}
    target = plugin_auth.rows(ctx.tenant.id, ctx.account.id, provider).filter(id=payload.get("id")).first() if payload.get("id") else None
    if target is None:
        raise invalid("provider not found")
    BuiltinToolProvider.objects.filter(tenant_id=ctx.tenant.id, provider=provider).update(is_default=False)
    target.is_default = True
    target.save(update_fields=["is_default"])
    return success()


@console
def oauth_client_schema(request, ctx, provider):
    if _builtin(provider) is not None:
        return ok({"client_params": {}, "is_oauth_custom_client_enabled": False, "is_system_oauth_params_exists": False,
                   "redirect_uri": plugin_auth.redirect_uri(provider), "schema": []})
    item = _plugin_or_error(ctx, provider)
    daemon_manifest(ctx, item)
    return ok(plugin_auth.client_schema(ctx.tenant.id, provider, plugin_auth.declaration_of(item)))


def daemon_manifest(ctx, item: dict):
    from apps.plugins import daemon
    from apps.plugins.daemon import DaemonError

    try:
        daemon.request("GET", str(ctx.tenant.id), "management/fetch/manifest",
                       params={"plugin_unique_identifier": item.get("plugin_unique_identifier")})
    except DaemonError:
        pass


class ClientPayload(BaseModel):
    client_params: dict | None = None
    enable_oauth_custom_client: bool | None = None


@console
def oauth_custom_client(request, ctx, provider):
    if request.method == "DELETE":
        plugin_auth.remove_client(ctx.tenant.id, provider)
        return success()
    _, declaration = _plugin_declaration(ctx, provider)
    if request.method == "GET":
        return ok(plugin_auth.masked(plugin_auth.own_params(ctx.tenant.id, provider, declaration), plugin_auth.client_secrets(declaration)))
    payload = validate(ClientPayload, json_body(request) or {})
    plugin_auth.save_client(ctx.tenant.id, provider, declaration, payload.client_params, payload.enable_oauth_custom_client)
    return success()


class AuthorizeQuery(BaseModel):
    visibility: str = "only_me"
    credential_id: str | None = None


@console
def oauth_authorization_url(request, ctx, provider):
    if _builtin(provider) is not None:
        plugin_provider(ctx.tenant.id, provider)
        raise invalid(f"plugin provider {provider} not found")
    item = _plugin_or_error(ctx, provider)
    q = query(request, AuthorizeQuery)
    url, context_id = plugin_auth.authorization_url(ctx.tenant.id, ctx.account.id, provider, item, q.visibility, q.credential_id)
    resp = ok({"authorization_url": url})
    resp.set_cookie("context_id", context_id, max_age=plugin_auth.CONTEXT_SECONDS, httponly=True, path="/", samesite="Lax")
    return resp


def oauth_callback(request, provider):
    """Where the provider sends the browser back: no sign-in is asked, the context the authorization started with
    (its cookie) says whose workspace and account the new credential is for."""
    from core.http import redirect_page

    context = plugin_auth.take_context(request.COOKIES.get("context_id"))
    plugin_auth.finish(context, plugin_auth.raw_request(request))
    return redirect_page(f"{(settings.CONSOLE_WEB_URL or '').rstrip('/')}/oauth-callback")


# ============================================================================ api providers


class ProviderQuery(BaseModel):
    provider: str = ""


class UrlQuery(BaseModel):
    url: str


@console
def api_remote(request, ctx):
    url = query(request, UrlQuery).url
    return ok({"schema": api_tools.fetch_document(url)})


@console
def api_schema(request, ctx):
    from . import openapi

    text = (json_body(request) or {}).get("schema") or ""
    try:
        _, tools = openapi.parse(text)
    except openapi.SchemaError as exc:
        raise invalid(f"invalid schema: invalid schema: {exc}") from exc
    return ok({"credentials_schema": openapi.CREDENTIALS_SCHEMA, "parameters_schema": tools, "schema_type": "openapi", "warning": {}})


@console
def api_test(request, ctx):
    return ok(api_tools.test(json_body(request) or {}))


@console
def api_add(request, ctx):
    api_tools.add(ctx, json_body(request) or {})
    return success()


@console
def api_get(request, ctx):
    row = api_tools.get_row(ctx, query(request, ProviderQuery).provider)
    labels = providers.labels_of(row.id, "api")
    return ok({"credentials": providers.masked_credentials(api_tools.credentials_of(row)), "custom_disclaimer": row.custom_disclaimer,
               "description": row.description, "icon": providers.api_icon(row), "labels": labels,
               "privacy_policy": row.privacy_policy or "",
               "schema": row.schema, "schema_type": row.schema_type_str, "tools": json.loads(row.tools_str or "[]")})


@console
def api_tools_list(request, ctx):
    from . import openapi

    row = api_tools.get_row(ctx, query(request, ProviderQuery).provider)
    labels = providers.labels_of(row.id, "api")
    return ok([openapi.tool_entity(t, labels) for t in json.loads(row.tools_str or "[]")])


@console
def api_update(request, ctx):
    api_tools.update(ctx, json_body(request) or {})
    return success()


@console
def api_delete(request, ctx):
    api_tools.delete(ctx, (json_body(request) or {}).get("provider") or "")
    return success()


# ============================================================================ workflow providers


class WorkflowToolGetQuery(BaseModel):
    workflow_tool_id: str | None = None
    workflow_app_id: str | None = None

    @model_validator(mode="after")
    def one_of(self):
        if not self.workflow_tool_id and not self.workflow_app_id:
            raise ValueError("workflow_tool_id or workflow_app_id is required")
        return self


@console
def workflow_create(request, ctx):
    workflow_tools.create(ctx, json_body(request) or {})
    return success()


@console
def workflow_update(request, ctx):
    workflow_tools.update(ctx, json_body(request) or {})
    return success()


@console
def workflow_delete(request, ctx):
    workflow_tools.delete(ctx, (json_body(request) or {}).get("workflow_tool_id"))
    return success()


@console
def workflow_get(request, ctx):
    from core.payload import query_dict

    q = validate(WorkflowToolGetQuery, query_dict(request), style="pydantic")
    row = workflow_tools.find(ctx, q.workflow_tool_id, q.workflow_app_id)
    return ok(workflow_tools.detail(row, user_name(row.user_id)))


@console
def workflow_tools_list(request, ctx):
    from core.payload import query_dict

    q = validate(WorkflowToolGetQuery, query_dict(request), style="pydantic")
    row = workflow_tools.find(ctx, q.workflow_tool_id, q.workflow_app_id)
    return ok([workflow_tools.tool_entity(row, user_name(row.user_id), providers.labels_of(row.id, "workflow"))])


# ============================================================================ MCP providers


@console
def mcp_provider(request, ctx):
    from . import mcp_providers

    payload = json_body(request) or {}
    if request.method == "POST":
        row = mcp_providers.add(ctx, payload)
        return ok(mcp_providers.entity(row, user_name(row.user_id)))
    if request.method == "PUT":
        mcp_providers.update(ctx, payload)
        return success()
    mcp_providers.delete(ctx, payload.get("provider_id"))
    return success()


@console
def mcp_auth(request, ctx):
    from . import mcp_providers

    return ok(mcp_providers.auth(ctx, (json_body(request) or {}).get("provider_id")))


@console
def mcp_tools(request, ctx, provider_id):
    from . import mcp_providers

    row = mcp_providers.get(ctx, provider_id)
    return ok(mcp_providers.entity(row, user_name(row.user_id)))


@console
def mcp_update(request, ctx, provider_id):
    from . import mcp_providers

    row = mcp_providers.refresh(ctx, provider_id)
    # The refreshed provider names itself by its server identifier here, unlike the other answers (yb-mcp).
    return ok({**mcp_providers.entity(row, user_name(row.user_id)), "plugin_unique_identifier": row.server_identifier})


class MCPCallbackQuery(BaseModel):
    code: str
    state: str


def mcp_oauth_callback(request):
    from core.http import redirect_page
    from core.payload import query_dict

    from . import mcp_providers

    q = validate(MCPCallbackQuery, query_dict(request), style="pydantic")
    mcp_providers.callback(q.code, q.state)
    return redirect_page(f"{settings.CONSOLE_WEB_URL or ''}/oauth-callback")


# ============================================================================ tool files


class ToolFileQuery(BaseModel):
    timestamp: str
    nonce: str
    sign: str
    as_attachment: bool = False


def tool_file(request, file_id, extension):
    """A file a node or tool produced, behind its signed URL [Hợp đồng: /files/tools/<id>.<ext>]."""
    from apps.files.models import ToolFile
    from core import filesign, storage
    from core.errors import forbidden, not_found
    from core.payload import query_dict

    q = validate(ToolFileQuery, query_dict(request))
    if not filesign.verify(str(file_id), "tool-file", q.timestamp, q.nonce, q.sign):
        raise forbidden("Invalid request.")
    row = ToolFile.objects.filter(id=file_id).first()
    if row is None:
        raise not_found("file is not found")
    data = storage.load(row.file_key)
    resp = HttpResponse(data, content_type=row.mimetype or "application/octet-stream")
    resp["Content-Length"] = str(len(data))
    if q.as_attachment:
        resp["Content-Disposition"] = f'attachment; filename="{row.name}"'
    return resp
