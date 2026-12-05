"""Console routes of data sources [Hợp đồng: paths, payloads, answers and error texts of Dify 1.20.0]:
datasource plugin credentials and OAuth (/auth/plugin/datasource..., /oauth/plugin/<id>/datasource/...),
Dify's own website crawl and its API-key bindings, and Dify's own Notion integration."""

import json
from urllib.parse import quote, urlencode

from django.conf import settings
from pydantic import BaseModel, Field

from apps.plugins.daemon import DaemonError
from core.errors import ApiError, internal_error, not_found
from core.http import console, no_content, ok, redirect_page, success
from core.payload import body, query
from core.timefmt import epoch, utcnow_seconds

from . import crawl
from . import plugin as dp
from .models import DataSourceApiKeyAuthBinding, DataSourceOauthBinding, DatasourceOauthTenantParams, DatasourceProvider

# Datasource plugins Dify lists as defaults when they are installed (default-list).
DEFAULT_PLUGINS = ("langgenius/firecrawl_datasource", "langgenius/jina_datasource", "langgenius/notion_datasource",
                   "watercrawl/watercrawl_datasource")
LANGS = ("en_US", "ja_JP", "pt_BR", "zh_Hans")


def _i18n(value):
    """Plugin texts carry the four languages, missing ones copied from en_US (deep)."""
    if isinstance(value, dict):
        if value and "en_US" in value and set(value) <= set(LANGS):
            en = value.get("en_US")
            return {lang: (value.get(lang) or en) for lang in LANGS}
        return {k: _i18n(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_i18n(v) for v in value]
    return value


def _schema(items) -> list[dict]:
    out = []
    for item in items or []:
        out.append({"default": item.get("default"), "help": _i18n(item.get("help")), "label": _i18n(item.get("label")),
                    "multiple": bool(item.get("multiple")), "name": item.get("name"),
                    "options": _i18n(item.get("options")), "placeholder": _i18n(item.get("placeholder")),
                    "required": bool(item.get("required")), "scope": item.get("scope"), "type": item.get("type"), "url": item.get("url")})
    return out


def _entry(tenant_id, item: dict) -> dict:
    declaration = dp.declaration_of(item)
    identity = declaration.get("identity") or {}
    plugin_id, name = str(item.get("plugin_id") or ""), str(item.get("provider") or "")
    secrets_ = dp.secret_names(declaration)
    oauth = declaration.get("oauth_schema")
    oauth_schema: dict | None = None
    if oauth:
        own = dp.tenant_client(tenant_id, plugin_id, name)
        client_secrets = dp.secret_names(oauth, "client_schema")
        custom = None
        if own is not None:
            # the workspace's client is decrypted with the declaration read again (zb auth:gitlab-oauth list)
            again = dp.declaration_of(dp.provider(tenant_id, plugin_id, name) or {})
            client_secrets = dp.secret_names(again.get("oauth_schema") or {}, "client_schema")
            custom = {k: (dp.mask_client(v) if k in client_secrets else v)
                      for k, v in dp.decrypt_credentials(tenant_id, own.client_params, client_secrets).items()}
        oauth_schema = {"client_schema": _schema(oauth.get("client_schema")),
                        "credentials_schema": _schema(oauth.get("credentials_schema")),
                        "is_oauth_custom_client_enabled": bool(own and own.enabled),
                        "is_system_oauth_params_exists": dp.system_client(plugin_id, name) is not None,
                        "oauth_custom_client_params": custom, "redirect_uri": dp.redirect_uri(plugin_id, name)}
    _ = secrets_
    return {"author": identity.get("author"), "credential_schema": _schema(declaration.get("credentials_schema")),
            "credentials_list": dp.listed_credentials(tenant_id, plugin_id, name),
            "description": _i18n(identity.get("description")), "icon": dp.icon_url(tenant_id, identity.get("icon")),
            "label": _i18n(identity.get("label")), "name": name, "oauth_schema": oauth_schema, "plugin_id": plugin_id,
            "plugin_unique_identifier": item.get("plugin_unique_identifier"), "provider": name}


@console
def auth_list(request, ctx):
    return ok({"result": [_entry(ctx.tenant.id, item) for item in dp.installed(ctx.tenant.id)]})


@console
def auth_default_list(request, ctx):
    items = [item for item in dp.installed(ctx.tenant.id) if item.get("plugin_id") in DEFAULT_PLUGINS]
    return ok({"result": [_entry(ctx.tenant.id, item) for item in items]})


def _ids_or_500(provider_id: str) -> tuple[str, str]:
    try:
        return dp.split_provider_id(provider_id)
    except ValueError as exc:
        raise internal_error() from exc


def _provider_or_500(ctx, provider_id: str) -> tuple[str, str, dict]:
    plugin_id, name = _ids_or_500(provider_id)
    item = dp.provider(ctx.tenant.id, plugin_id, name)
    if item is None:
        raise internal_error()
    return plugin_id, name, item


class CredentialPayload(BaseModel):
    credentials: dict
    name: str | None = None


def _next_name(tenant_id, plugin_id: str, name: str, prefix: str = "API KEY") -> str:
    taken = set(dp.credential_rows(tenant_id, plugin_id, name).values_list("name", flat=True))
    number = 1
    while f"{prefix} {number}" in taken:
        number += 1
    return f"{prefix} {number}"


@console
def auth_provider(request, ctx, provider_id):
    if request.method == "GET":
        plugin_id, name = _ids_or_500(provider_id)
        return ok({"result": dp.listed_credentials(ctx.tenant.id, plugin_id, name)})
    plugin_id, name, item = _provider_or_500(ctx, provider_id)
    secrets_ = dp.secret_names(dp.declaration_of(item))
    payload = body(request, CredentialPayload)
    dp.validate(ctx.tenant.id, ctx.account.id, plugin_id, name, payload.credentials, item=item)
    label = payload.name or _next_name(ctx.tenant.id, plugin_id, name)
    if dp.credential_rows(ctx.tenant.id, plugin_id, name).filter(name=label).exists():
        raise dp.invalid(f"credential name {label} already exists")
    is_first = not dp.credential_rows(ctx.tenant.id, plugin_id, name).exists()
    DatasourceProvider.objects.create(tenant_id=ctx.tenant.id, name=label, provider=name, plugin_id=plugin_id, auth_type="api-key",
                                      encrypted_credentials=dp.encrypt_credentials(ctx.tenant.id, payload.credentials, secrets_),
                                      avatar_url="default", is_default=is_first, user_id=ctx.account.id)
    return success()


class UpdatePayload(BaseModel):
    credential_id: str
    credentials: dict | None = None
    name: str | None = None


@console
def auth_update(request, ctx, provider_id):
    plugin_id, name, item = _provider_or_500(ctx, provider_id)
    payload = body(request, UpdatePayload)
    row = dp.credential_rows(ctx.tenant.id, plugin_id, name).filter(id=payload.credential_id).first()
    if row is None:
        raise dp.invalid("Datasource provider not found")
    secrets_ = dp.secret_names(dp.declaration_of(item))
    if payload.credentials is not None:
        current = dp.decrypt_credentials(ctx.tenant.id, row.encrypted_credentials, secrets_)
        merged = {k: (current.get(k) if v == dp.HIDDEN else v) for k, v in payload.credentials.items()}
        dp.validate(ctx.tenant.id, ctx.account.id, plugin_id, name, merged, item=item)
        row.encrypted_credentials = dp.encrypt_credentials(ctx.tenant.id, merged, secrets_)
    if payload.name:
        row.name = payload.name
    row.updated_at = dp.now()
    row.save()
    return ok({"result": "success"}, status=201)


class NamePayload(BaseModel):
    credential_id: str
    name: str


@console
def auth_update_name(request, ctx, provider_id):
    plugin_id, name = _ids_or_500(provider_id)  # no daemon call (zb auth:firecrawl)
    payload = body(request, NamePayload)
    row = dp.credential_rows(ctx.tenant.id, plugin_id, name).filter(id=payload.credential_id).first()
    if row is None:
        raise dp.invalid("Datasource provider not found")
    row.name, row.updated_at = payload.name, dp.now()
    row.save(update_fields=["name", "updated_at"])
    return success()


class DefaultPayload(BaseModel):
    id: str


@console
def auth_default(request, ctx, provider_id):
    plugin_id, name = _ids_or_500(provider_id)  # no daemon call (zb auth:firecrawl)
    payload = body(request, DefaultPayload)
    rows = dp.credential_rows(ctx.tenant.id, plugin_id, name)
    target = rows.filter(id=payload.id).first()
    if target is None:
        raise dp.invalid("provider not found")
    rows.update(is_default=False)
    rows.filter(id=target.id).update(is_default=True)
    return success()


class DeletePayload(BaseModel):
    credential_id: str


@console
def auth_delete(request, ctx, provider_id):
    plugin_id, name = _ids_or_500(provider_id)  # no daemon call (zb auth:firecrawl)
    payload = body(request, DeletePayload)
    rows = dp.credential_rows(ctx.tenant.id, plugin_id, name)
    was_default = rows.filter(id=payload.credential_id, is_default=True).exists()
    rows.filter(id=payload.credential_id).delete()
    if was_default and not rows.filter(is_default=True).exists():
        # the remaining credential is the default again (zb auth:firecrawl: delete the default, the first one shows default)
        first = rows.first()
        if first is not None:
            rows.filter(id=first.id).update(is_default=True)
    return success()


class ClientPayload(BaseModel):
    client_params: dict | None = None
    enable_oauth_custom_client: bool | None = None


@console
def auth_custom_client(request, ctx, provider_id):
    if request.method == "DELETE":
        plugin_id, name = _ids_or_500(provider_id)
        DatasourceOauthTenantParams.objects.filter(tenant_id=ctx.tenant.id, plugin_id=plugin_id, provider=name).delete()
        return success()
    plugin_id, name, item = _provider_or_500(ctx, provider_id)
    payload = body(request, ClientPayload)
    oauth = dp.declaration_of(item).get("oauth_schema") or {}
    client_secrets = dp.secret_names(oauth, "client_schema")
    own = dp.tenant_client(ctx.tenant.id, plugin_id, name)
    if own is None:
        own = DatasourceOauthTenantParams(tenant_id=ctx.tenant.id, plugin_id=plugin_id, provider=name, client_params={}, enabled=False)
    if payload.client_params:
        current = dp.decrypt_credentials(ctx.tenant.id, own.client_params, client_secrets)
        merged = {k: (current.get(k) if v == dp.HIDDEN else v) for k, v in payload.client_params.items()}
        own.client_params = dp.encrypt_credentials(ctx.tenant.id, merged, client_secrets)
    if payload.enable_oauth_custom_client is not None:
        own.enabled = payload.enable_oauth_custom_client
    own.updated_at = dp.now()
    own.save()
    return success()


class AuthorizationQuery(BaseModel):
    credential_id: str | None = None


@console
def oauth_authorization_url(request, ctx, provider_id):
    plugin_id, name, item = _provider_or_500(ctx, provider_id)
    q = query(request, AuthorizationQuery)
    params = dp.client_params(ctx.tenant.id, plugin_id, name, dp.declaration_of(item))
    if not params:
        raise dp.invalid(f"Please configure oauth client params(system/tenant) for {plugin_id}/{name}")
    context_id = dp.new_context({"user_id": str(ctx.account.id), "tenant_id": str(ctx.tenant.id), "plugin_id": plugin_id,
                                 "provider": name, "credential_id": q.credential_id})
    try:
        answer = dp.dispatch(ctx.tenant.id, ctx.account.id, plugin_id, name, "oauth/get_authorization_url",
                             {"provider": name, "redirect_uri": dp.redirect_uri(plugin_id, name), "system_credentials": params}, item=item)
    except DaemonError as exc:
        raise exc.as_invalid_param() from exc
    url = next((a.get("authorization_url") for a in answer if isinstance(a, dict) and a.get("authorization_url")), None)
    resp = ok({"authorization_url": url})
    resp.set_cookie("context_id", context_id, max_age=dp.OAUTH_CONTEXT_SECONDS, httponly=True, path="/", samesite="Lax")
    return resp


def _raw_request(request) -> str:
    """The callback request as raw HTTP text, hex-encoded (what the plugin reads the code from)."""
    line = f"{request.method} {request.get_full_path()} HTTP/1.1\r\n"
    headers = "".join(f"{k}: {v}\r\n" for k, v in request.headers.items())
    return (line + headers + "\r\n").encode().hex() + (request.body or b"").hex()


def oauth_callback(request, provider_id):
    """Where the provider sends the browser back: no sign-in is asked (the console's CSRF header cannot come along),
    the context the authorization started with (its cookie) says whose workspace and account it is for."""
    context = dp.use_context(request.COOKIES.get("context_id"))
    plugin_id, name = context["plugin_id"], context["provider"]
    tenant_id, user_id = context["tenant_id"], context["user_id"]
    item = dp.provider(tenant_id, plugin_id, name) or {}
    declaration = dp.declaration_of(item)
    params = dp.client_params(tenant_id, plugin_id, name, declaration) or {}
    try:
        answer = dp.dispatch(tenant_id, user_id, plugin_id, name, "oauth/get_credentials",
                             {"provider": name, "redirect_uri": dp.redirect_uri(plugin_id, name), "system_credentials": params,
                              "raw_http_request": _raw_request(request)}, item=item)
    except DaemonError as exc:
        raise dp.invalid(f"Error getting credentials: {exc.with_request_id()}") from exc
    result = next((a for a in answer if isinstance(a, dict) and "credentials" in a), {})
    # the credentials are sealed with the declaration read again (zb auth:gitlab-callback: a second daemon call)
    declaration = dp.declaration_of(dp.provider(tenant_id, plugin_id, name) or {})
    secrets_ = dp.secret_names(declaration.get("oauth_schema") or {}, "credentials_schema")
    credentials = result.get("credentials") or {}
    metadata = result.get("metadata") or {}
    rows = dp.credential_rows(tenant_id, plugin_id, name)
    if context.get("credential_id"):
        row = rows.filter(id=context["credential_id"]).first()
        if row is not None:
            row.encrypted_credentials = dp.encrypt_credentials(tenant_id, credentials, secrets_)
            row.expires_at = result.get("expires_at") or -1
            row.avatar_url = metadata.get("avatar_url") or row.avatar_url
            row.save()
    else:
        label = metadata.get("name") or _next_name(tenant_id, plugin_id, name, "AUTH")
        if rows.filter(name=label).exists():
            label = _next_name(tenant_id, plugin_id, name, label)
        DatasourceProvider.objects.create(tenant_id=tenant_id, name=label, provider=name, plugin_id=plugin_id, auth_type="oauth2",
                                          encrypted_credentials=dp.encrypt_credentials(tenant_id, credentials, secrets_),
                                          avatar_url=metadata.get("avatar_url") or "default", is_default=not rows.exists(),
                                          expires_at=result.get("expires_at") or -1, user_id=user_id)
    return redirect_page(f"{(settings.CONSOLE_WEB_URL or '').rstrip('/')}/oauth-callback")


# ============================================================================ Dify's own website crawl


class BindingPayload(BaseModel):
    category: str
    provider: str
    credentials: dict


@console
def api_key_sources(request, ctx):
    rows = DataSourceApiKeyAuthBinding.objects.filter(tenant_id=ctx.tenant.id, disabled=False).order_by("created_at")
    return ok({"sources": [{"category": r.category, "created_at": epoch(r.created_at), "disabled": bool(r.disabled), "id": str(r.id),
                            "provider": r.provider, "updated_at": epoch(r.updated_at)} for r in rows]})


@console
def api_key_binding(request, ctx):
    payload = body(request, BindingPayload)
    crawl.validate_binding(payload.provider, payload.credentials)
    from core import encryption

    config = dict(payload.credentials.get("config") or {})
    if config.get("api_key"):
        config["api_key"] = encryption.encrypt(ctx.tenant.id, config["api_key"])
    stored = {**payload.credentials, "config": config}
    DataSourceApiKeyAuthBinding.objects.create(tenant_id=ctx.tenant.id, category=payload.category, provider=payload.provider,
                                               credentials=json.dumps(stored), disabled=False)
    return success()


@console
def api_key_source_delete(request, ctx, binding_id):
    DataSourceApiKeyAuthBinding.objects.filter(tenant_id=ctx.tenant.id, id=binding_id).delete()
    return no_content()


class CrawlPayload(BaseModel):
    provider: str
    url: str
    options: dict


@console
def website_crawl(request, ctx):
    payload = body(request, CrawlPayload)
    return ok(crawl.start(ctx, payload.provider, payload.url, payload.options))


class StatusQuery(BaseModel):
    provider: str


@console
def website_crawl_status(request, ctx, job_id):
    q = query(request, StatusQuery)
    return ok(crawl.status(ctx, q.provider, job_id))


# ============================================================================ Dify's own Notion integration


@console
def integrates(request, ctx):
    rows = DataSourceOauthBinding.objects.filter(tenant_id=ctx.tenant.id, provider="notion").order_by("created_at")
    link = f"{(settings.CONSOLE_API_URL or '').rstrip('/')}/console/api/oauth/data-source/notion"
    return ok({"data": [{"id": str(r.id), "provider": r.provider, "created_at": epoch(r.created_at), "is_bound": True,
                         "disabled": bool(r.disabled), "link": link, "source_info": r.source_info} for r in rows]})


@console
def integrate_action(request, ctx, binding_id, action):
    if action not in ("enable", "disable"):
        raise ApiError(400, "invalid_action", "Invalid action.")
    row = DataSourceOauthBinding.objects.filter(tenant_id=ctx.tenant.id, id=binding_id).first()
    if row is None:
        raise not_found("Data source binding not found.")
    row.disabled = action == "disable"
    row.updated_at = utcnow_seconds()
    row.save(update_fields=["disabled", "updated_at"])
    return success()


def _plain_error(message: str, status: int = 400):
    return ok({"error": message}, status)


@console
def notion_oauth(request, ctx, provider):
    if provider != "notion":
        return _plain_error("Invalid provider")
    redirect = f"{(settings.CONSOLE_API_URL or '').rstrip('/')}/console/api/oauth/data-source/callback/notion"
    params = urlencode({"client_id": settings.NOTION_CLIENT_ID or "", "response_type": "code", "redirect_uri": redirect, "owner": "user"},
                       quote_via=quote)
    return ok({"data": f"https://api.notion.com/v1/oauth/authorize?{params}"})


def notion_callback(request, provider):
    web = (settings.CONSOLE_WEB_URL or "").rstrip("/")
    if provider != "notion":
        return _plain_error("Invalid provider")
    code = request.GET.get("code")
    error = request.GET.get("error")
    if code:
        return redirect_page(f"{web}?type=notion&code={code}")
    return redirect_page(f"{web}?type=notion&error={quote(error or 'Access denied')}")


@console
def notion_binding(request, ctx, provider):
    if provider != "notion":
        return _plain_error("Invalid provider")
    code = request.GET.get("code")
    if not code:
        return _plain_error("Invalid code")
    return _plain_error("OAuth data source process failed")  # exchanging the code needs api.notion.com


@console
def notion_binding_sync(request, ctx, provider, binding_id):
    return _plain_error("OAuth data source process failed")


class CredentialQuery(BaseModel):
    credential_id: str


@console
def notion_pre_import(request, ctx):
    q = query(request, CredentialQuery)
    if not DatasourceProvider.objects.filter(tenant_id=ctx.tenant.id, id=q.credential_id).exists():
        raise not_found("Credential not found.")
    raise ApiError(400, "invalid_param", "Notion pages are read from api.notion.com")


@console
def notion_preview(request, ctx, page_id, page_type):
    q = query(request, CredentialQuery)
    if not DatasourceProvider.objects.filter(tenant_id=ctx.tenant.id, id=q.credential_id).exists():
        raise not_found("Credential not found.")
    raise ApiError(400, "invalid_param", "Notion pages are read from api.notion.com")


class NotionEstimatePayload(BaseModel):
    notion_info_list: list[dict] = Field(min_length=1)
    process_rule: dict
    doc_form: str = "text_model"
    doc_language: str = "English"


@console
def notion_estimate(request, ctx):
    body(request, NotionEstimatePayload)
    raise ApiError(400, "invalid_param", "Notion pages are read from api.notion.com")


@console
def dataset_notion_sync(request, ctx, dataset_id):
    from apps.datasets.models import Dataset, Document

    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=ctx.tenant.id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    from .tasks import document_indexing_sync_task

    for doc in Document.objects.filter(dataset_id=dataset.id, data_source_type="notion_import"):
        document_indexing_sync_task.delay(str(dataset.id), str(doc.id))
    return success()


@console
def document_notion_sync(request, ctx, dataset_id, document_id):
    from apps.datasets.models import Dataset, Document

    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=ctx.tenant.id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    document = Document.objects.filter(id=document_id, dataset_id=dataset.id).first()
    if document is None:
        raise not_found("Document not found.")
    if document.data_source_type != "notion_import":
        raise dp.invalid("Document is not notion type")  # zb notion:sync on a web page document
    from .tasks import document_indexing_sync_task

    document_indexing_sync_task.delay(str(dataset.id), str(document.id))
    return success()
