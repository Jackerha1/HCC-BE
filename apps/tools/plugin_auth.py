"""Credentials of plugin tool providers [Hợp đồng: credential/info, add, update, delete, default-credential,
oauth/client-schema, oauth/custom-client, oauth/plugin/<provider>/tool/authorization-url and /callback].

- A credential is an API key (the fields of the provider's `credentials_schema`) or an OAuth token (the fields
  of its `oauth_schema.credentials_schema`). Secret fields are kept encrypted with the workspace's key.
- A credential is seen by every member (`all_team_members`) or only by the member who added it (`only_me`);
  the choice is made when it is added and does not change.
- An API key is checked by the plugin before it is kept; a refused key answers 400 with the plugin's error as
  it came (request id, error type, message with the plugin's traceback) [measured: web-tools probe:key-wrong].
- Listed secrets are masked (first and last two characters around stars); a masked value sent back keeps
  the stored one. The first credential of a provider is its default.
- OAuth uses the workspace's own client when it is enabled, else the system client. The consent URL comes
  from the plugin; the callback trades the code through the plugin, keeps the token as "AUTH n" with the
  visibility asked for, and sends the browser to the console's /oauth-callback page, which closes the popup.
"""

import json
import secrets
from typing import Any

from django.conf import settings

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core import encryption, kv
from core.errors import ApiError

from .models import BuiltinToolProvider, ToolOAuthSystemClient, ToolOAuthTenantClient
from .providers import invalid, mask, plugin_id_of, plugin_provider

API_KEY = "api-key"
OAUTH = "oauth2"
EVERYONE = "all_team_members"
ONLY_ME = "only_me"
HIDDEN = "[__HIDDEN__]"
CONTEXT_SECONDS = 300


# ------------------------------------------------------------------ declarations


def plugin_item(tenant_id, provider: str) -> dict:
    found = plugin_provider(tenant_id, provider)
    if not found:
        raise invalid(f"plugin provider {provider} not found")
    return found


def declaration_of(item: dict) -> dict:
    return item.get("declaration") or {}


def api_key_schema(declaration: dict) -> list:
    return declaration.get("credentials_schema") or []


def oauth_schema(declaration: dict) -> dict:
    return declaration.get("oauth_schema") or {}


def supported_types(declaration: dict) -> list[str]:
    out = []
    if oauth_schema(declaration).get("client_schema"):
        out.append(OAUTH)
    if api_key_schema(declaration):
        out.append(API_KEY)
    return out


def _secret_names(schema: list) -> set[str]:
    return {f.get("name") for f in schema or [] if f.get("type") == "secret-input"}


def secret_names(declaration: dict, credential_type: str) -> set[str]:
    schema = api_key_schema(declaration) if credential_type == API_KEY else oauth_schema(declaration).get("credentials_schema")
    return _secret_names(schema or [])


# ------------------------------------------------------------------ sealing


def seal(tenant_id, values: dict, secret: set[str]) -> str:
    return json.dumps({k: (encryption.encrypt(tenant_id, v) if k in secret and isinstance(v, str) and v else v) for k, v in values.items()})


def unseal(tenant_id, text: str | None, secret: set[str]) -> dict:
    try:
        stored = json.loads(text or "{}")
    except ValueError:
        return {}
    out = {}
    for key, value in (stored or {}).items():
        if key in secret and isinstance(value, str) and value:
            try:
                value = encryption.decrypt(tenant_id, value)
            except Exception:  # noqa: BLE001 - a value kept from another backend stays as it is
                pass
        out[key] = value
    return out


def masked(values: dict, secret: set[str]) -> dict:
    return {k: (mask(v) if k in secret else v) for k, v in values.items()}


def merged(sent: dict, current: dict, secret: set[str]) -> dict:
    """What is kept from a form sent back: a secret left as it was shown (masked or hidden) keeps its value."""
    out = {}
    for key, value in sent.items():
        old = current.get(key)
        if key in secret and isinstance(value, str) and old is not None and (value == HIDDEN or value == mask(old)):
            value = old
        out[key] = value
    return out


# ------------------------------------------------------------------ credentials


def rows(tenant_id, user_id, provider: str):
    """The provider's credentials the member can see, the default first, then the oldest."""
    import uuid

    from django.db.models import Q

    seen = Q(visibility=EVERYONE)
    try:
        seen |= Q(user_id=uuid.UUID(str(user_id)))
    except ValueError:
        pass  # someone who is not a member (a web app user) sees the team's credentials only
    return BuiltinToolProvider.objects.filter(seen, tenant_id=tenant_id, provider=provider).order_by("-is_default", "created_at")


def listed(tenant_id, row: BuiltinToolProvider, declaration: dict) -> dict:
    secret = secret_names(declaration, row.credential_type)
    return {"id": str(row.id), "name": row.name, "provider": row.provider, "credential_type": row.credential_type,
            "is_default": row.is_default, "visibility": row.visibility, "expires_at": row.expires_at,
            "credentials": masked(unseal(tenant_id, row.encrypted_credentials, secret), secret)}


def plain(tenant_id, row: BuiltinToolProvider, declaration: dict) -> dict:
    return unseal(tenant_id, row.encrypted_credentials, secret_names(declaration, row.credential_type))


def _next_name(tenant_id, provider: str, prefix: str) -> str:
    taken = set(BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider).values_list("name", flat=True))
    n = 1
    while f"{prefix} {n}" in taken:
        n += 1
    return f"{prefix} {n}"


def _check_name(tenant_id, provider: str, name: str, keep_id=None):
    same = BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider, name=name)
    if keep_id is not None:
        same = same.exclude(id=keep_id)
    if same.exists():
        raise invalid("The credential name already exists")


def validate(tenant_id, user_id, provider: str, item: dict, values: dict):
    """The plugin checks the API key; its refusal is the answer, whole."""
    plugin_id, short = plugin_id_of(provider)
    try:
        answers = daemon.stream_all(str(tenant_id), "dispatch/tool/validate_credentials",
                                    {"user_id": str(user_id), "data": {"provider": short, "credentials": values}},
                                    plugin_id=plugin_id, plugin_unique_identifier=item.get("plugin_unique_identifier"))
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", exc.with_request_id()) from exc
    if any(isinstance(a, dict) and a.get("result") is False for a in answers):
        raise invalid("Invalid credentials")


def add(tenant_id, user_id, provider: str, item: dict, *, credential_type: str, name: str, values: dict, visibility: str):
    declaration = declaration_of(item)
    if credential_type != API_KEY or API_KEY not in supported_types(declaration):
        raise invalid(f"provider {provider} does not support credential type {credential_type}")
    name = (name or "").strip() or _next_name(tenant_id, provider, "API KEY")
    _check_name(tenant_id, provider, name)
    validate(tenant_id, user_id, provider, item, values)
    first = not BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider).exists()
    BuiltinToolProvider.objects.create(tenant_id=tenant_id, user_id=user_id, provider=provider, name=name, credential_type=API_KEY,
                                       encrypted_credentials=seal(tenant_id, values, secret_names(declaration, API_KEY)),
                                       is_default=first, visibility=visibility if visibility in (EVERYONE, ONLY_ME) else EVERYONE)


def update(tenant_id, user_id, provider: str, item: dict, row: BuiltinToolProvider, *, name: str | None, values: dict | None):
    declaration = declaration_of(item)
    if name is not None and name.strip() and name.strip() != row.name:
        _check_name(tenant_id, provider, name.strip(), keep_id=row.id)
        row.name = name.strip()
    if values is not None:
        secret = secret_names(declaration, row.credential_type)
        full = merged(values, plain(tenant_id, row, declaration), secret)
        if row.credential_type == API_KEY:
            validate(tenant_id, user_id, provider, item, full)
        row.encrypted_credentials = seal(tenant_id, full, secret)
    row.save()


def delete(tenant_id, provider: str, row: BuiltinToolProvider):
    was_default = row.is_default
    row.delete()
    if was_default:
        nxt = BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider).order_by("created_at").first()
        if nxt is not None:
            nxt.is_default = True
            nxt.save(update_fields=["is_default"])


# ------------------------------------------------------------------ OAuth clients


def tenant_client(tenant_id, provider: str) -> ToolOAuthTenantClient | None:
    plugin_id, short = plugin_id_of(provider)
    return ToolOAuthTenantClient.objects.filter(tenant_id=tenant_id, plugin_id=plugin_id, provider=short).first()


def system_client(provider: str) -> ToolOAuthSystemClient | None:
    plugin_id, short = plugin_id_of(provider)
    return ToolOAuthSystemClient.objects.filter(plugin_id=plugin_id, provider=short).first()


def client_secrets(declaration: dict) -> set[str]:
    return _secret_names(oauth_schema(declaration).get("client_schema") or [])


def own_params(tenant_id, provider: str, declaration: dict) -> dict:
    own = tenant_client(tenant_id, provider)
    return unseal(tenant_id, own.encrypted_oauth_params, client_secrets(declaration)) if own else {}


def redirect_uri(provider: str) -> str:
    return f"{(settings.CONSOLE_API_URL or '').rstrip('/')}/console/api/oauth/plugin/{provider}/tool/callback"


def client_schema(tenant_id, provider: str, declaration: dict) -> dict:
    own = tenant_client(tenant_id, provider)
    secret = client_secrets(declaration)
    return {"schema": oauth_schema(declaration).get("client_schema") or [],
            "is_oauth_custom_client_enabled": bool(own and own.enabled),
            "is_system_oauth_params_exists": system_client(provider) is not None,
            "client_params": masked(own_params(tenant_id, provider, declaration), secret),
            "redirect_uri": redirect_uri(provider)}


def save_client(tenant_id, provider: str, declaration: dict, params: dict | None, enabled: bool | None):
    plugin_id, short = plugin_id_of(provider)
    own = tenant_client(tenant_id, provider)
    secret = client_secrets(declaration)
    if own is None:
        own = ToolOAuthTenantClient(tenant_id=tenant_id, plugin_id=plugin_id, provider=short, enabled=True, encrypted_oauth_params="{}")
    if params:
        own.encrypted_oauth_params = seal(tenant_id, merged(params, own_params(tenant_id, provider, declaration), secret), secret)
    if enabled is not None:
        own.enabled = enabled
    own.save()


def remove_client(tenant_id, provider: str):
    plugin_id, short = plugin_id_of(provider)
    ToolOAuthTenantClient.objects.filter(tenant_id=tenant_id, plugin_id=plugin_id, provider=short).delete()


def params_in_force(tenant_id, provider: str, declaration: dict) -> dict | None:
    own = tenant_client(tenant_id, provider)
    if own is not None and own.enabled:
        return own_params(tenant_id, provider, declaration)
    system = system_client(provider)
    if system is not None:
        return unseal(tenant_id, system.encrypted_oauth_params, set())
    return None


# ------------------------------------------------------------------ OAuth authorization


def _dispatch(tenant_id, user_id, provider: str, item: dict, path: str, data: dict) -> list:
    plugin_id, _ = plugin_id_of(provider)
    return daemon.stream_all(str(tenant_id), f"dispatch/{path}", {"user_id": str(user_id), "data": data}, plugin_id=plugin_id,
                             plugin_unique_identifier=item.get("plugin_unique_identifier"))


def authorization_url(tenant_id, user_id, provider: str, item: dict, visibility: str, credential_id: str | None) -> tuple[str | None, str]:
    """The plugin's consent URL and the context the callback finds again (by the `context_id` cookie)."""
    params = params_in_force(tenant_id, provider, declaration_of(item))
    if not params:
        plugin_id, short = plugin_id_of(provider)
        raise invalid(f"Please configure oauth client params(system/tenant) for {plugin_id}/{short}")
    context_id = secrets.token_hex(16)
    context = {"user_id": str(user_id), "tenant_id": str(tenant_id), "provider": provider, "credential_id": credential_id,
               "visibility": visibility if visibility in (EVERYONE, ONLY_ME) else ONLY_ME}
    kv.client().setex(f"oauth_proxy_context:{context_id}", CONTEXT_SECONDS, json.dumps(context))
    try:
        answers = _dispatch(tenant_id, user_id, provider, item, "oauth/get_authorization_url",
                            {"provider": plugin_id_of(provider)[1], "redirect_uri": redirect_uri(provider), "system_credentials": params})
    except DaemonError as exc:
        raise exc.as_invalid_param() from exc
    url = next((a.get("authorization_url") for a in answers if isinstance(a, dict) and a.get("authorization_url")), None)
    return url, context_id


def take_context(context_id: str | None) -> dict:
    if not context_id:
        raise ApiError(403, "forbidden", "context_id not found")
    key = f"oauth_proxy_context:{context_id}"
    raw = kv.client().get(key)
    if not raw:
        raise invalid("context_id is invalid")
    kv.client().delete(key)
    return json.loads(raw)


def finish(context: dict, raw_request: str):
    """Trade the code for a token through the plugin and keep it: a new credential, or the one re-authorized."""
    tenant_id, user_id, provider = context["tenant_id"], context["user_id"], context["provider"]
    item = plugin_item(tenant_id, provider)
    declaration = declaration_of(item)
    params = params_in_force(tenant_id, provider, declaration) or {}
    try:
        answers = _dispatch(tenant_id, user_id, provider, item, "oauth/get_credentials",
                            {"provider": plugin_id_of(provider)[1], "redirect_uri": redirect_uri(provider), "system_credentials": params,
                             "raw_http_request": raw_request})
    except DaemonError as exc:
        raise invalid(f"Error getting credentials: {exc.with_request_id()}") from exc
    result: dict[str, Any] = next((a for a in answers if isinstance(a, dict) and "credentials" in a), {})
    values = result.get("credentials") or {}
    expires_at = result.get("expires_at") or -1
    sealed = seal(tenant_id, values, secret_names(declaration, OAUTH))
    if context.get("credential_id"):
        row = BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider, id=context["credential_id"]).first()
        if row is not None:
            row.encrypted_credentials, row.expires_at = sealed, expires_at
            row.save()
            return
    first = not BuiltinToolProvider.objects.filter(tenant_id=tenant_id, provider=provider).exists()
    name = _next_name(tenant_id, provider, "AUTH")
    BuiltinToolProvider.objects.create(tenant_id=tenant_id, user_id=user_id, provider=provider, name=name, credential_type=OAUTH,
                                       encrypted_credentials=sealed, expires_at=expires_at, is_default=first,
                                       visibility=context.get("visibility") or ONLY_ME)


def raw_request(request) -> str:
    """The callback request as raw HTTP text, hex-encoded (the plugin reads the code from it)."""
    line = f"{request.method} {request.get_full_path()} HTTP/1.1\r\n"
    headers = "".join(f"{k}: {v}\r\n" for k, v in request.headers.items())
    return (line + headers + "\r\n").encode().hex() + (request.body or b"").hex()


def default_values(tenant_id, user_id, provider: str, credential_id: str | None = None) -> tuple[dict, str]:
    """The credential a tool call uses (the one named, else the default) as plain values, with its type."""
    found = rows(tenant_id, user_id, provider)
    row = (found.filter(id=credential_id).first() if credential_id else None) or found.first()
    if row is None:
        return {}, API_KEY
    item = plugin_provider(tenant_id, provider) or {}
    return plain(tenant_id, row, declaration_of(item)), row.credential_type
