"""Datasource plugins: provider declarations from the plugin daemon, workspace credentials
(datasource_providers), OAuth clients, and the daemon's datasource dispatch calls
[Hợp đồng: daemon paths /plugin/<tenant>/management/datasource(s) and /dispatch/datasource/*,
/dispatch/oauth/*, payloads {"user_id", "data": {...}}].

`local_file` is not a plugin: the built-in provider `langgenius/file` answers it.
"""

import json
import secrets
from typing import Any

from django.conf import settings

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core import encryption, kv
from core.errors import ApiError
from core.timefmt import utcnow

from .models import DatasourceOauthParams, DatasourceOauthTenantParams, DatasourceProvider

FILE_ICON = "https://assets.dify.ai/images/File%20Upload.svg"
LANGS = ("en_US", "zh_Hans", "pt_BR", "ja_JP")
LOCAL_FILE_PROVIDER = {
    "provider": "file",
    "plugin_unique_identifier": "langgenius/file:0.0.1@dify",
    "plugin_id": "langgenius/file",
    "is_authorized": True,
    "declaration": {
        "identity": {"author": "langgenius", "name": "langgenius/file/file", "description": {k: "File" for k in LANGS},
                     "icon": FILE_ICON, "label": {k: "File" for k in LANGS}, "tags": []},
        "credentials_schema": [],
        "oauth_schema": None,
        "provider_type": "local_file",
        "datasources": [{
            "identity": {"author": "langgenius", "name": "upload-file", "label": {k: "File" for k in LANGS},
                         "provider": "langgenius/file/file",
                         "icon": None},
            "parameters": [], "description": {k: "File" for k in LANGS}, "output_schema": None}],
    },
}
OAUTH_CONTEXT_SECONDS = 300
HIDDEN = "[__HIDDEN__]"


def invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_param", message)


def split_provider_id(provider_id: str) -> tuple[str, str]:
    """"langgenius/gitlab_datasource/gitlab" -> ("langgenius/gitlab_datasource", "gitlab")."""
    parts = provider_id.split("/")
    if len(parts) != 3:
        raise ValueError(f"Invalid provider id: {provider_id}")
    return f"{parts[0]}/{parts[1]}", parts[2]


# ------------------------------------------------------------------ declarations


def installed(tenant_id) -> list[dict]:
    """Every datasource provider installed in the workspace (management/datasources)."""
    return daemon.request("GET", str(tenant_id), "management/datasources", params={"page": 1, "page_size": 256}) or []


def provider(tenant_id, plugin_id: str, name: str) -> dict | None:
    try:
        return daemon.request("GET", str(tenant_id), "management/datasource", params={"provider": name, "plugin_id": plugin_id})
    except DaemonError:
        return None


def declaration_of(item: dict) -> dict:
    return item.get("declaration") or {}


def secret_names(declaration: dict, schema_key: str = "credentials_schema") -> set[str]:
    return {f["name"] for f in declaration.get(schema_key) or [] if f.get("type") == "secret-input"}


def icon_url(tenant_id, icon: str | None) -> str | None:
    if not icon or icon.startswith("http"):
        return icon
    base = (settings.CONSOLE_API_URL or "").rstrip("/")
    return f"{base}/console/api/workspaces/current/plugin/icon?tenant_id={tenant_id}&filename={icon}"


# ------------------------------------------------------------------ credentials


def mask_secret(value: str) -> str:
    """How a stored secret credential value is listed: its stored (encrypted) form, first 6 and last 2
    characters around 12 stars (Dify lists the ciphertext, not the plain value)."""
    return encryption.obfuscate(value)


def mask_client(value: str) -> str:
    """OAuth client params: first and last two characters around stars."""
    if not isinstance(value, str) or not value:
        return value
    if len(value) <= 4:
        return "*" * len(value)
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def encrypt_credentials(tenant_id, credentials: dict, secrets_: set[str]) -> dict:
    return {k: (encryption.encrypt(tenant_id, v) if k in secrets_ and isinstance(v, str) and v else v) for k, v in credentials.items()}


def decrypt_credentials(tenant_id, stored: dict, secrets_: set[str]) -> dict:
    out = {}
    for key, value in (stored or {}).items():
        if key in secrets_ and isinstance(value, str) and value:
            try:
                value = encryption.decrypt(tenant_id, value)
            except Exception:  # noqa: BLE001 - a value kept from another backend stays as it is
                pass
        out[key] = value
    return out


def listed_credential(row: DatasourceProvider, secrets_: set[str]) -> dict:
    stored = row.encrypted_credentials or {}
    return {"avatar_url": row.avatar_url, "credential": {k: (mask_secret(v) if k in secrets_ and isinstance(v, str) else v)
                                                         for k, v in stored.items()},
            "id": str(row.id), "is_default": row.is_default, "name": row.name, "type": row.auth_type}


def listed_credentials(tenant_id, plugin_id: str, name: str) -> list[dict]:
    """A provider's credentials as listed: each one masked with the secrets of the provider's declaration,
    read from the daemon once per credential (as Dify does: za/zb auth lists)."""
    out = []
    for row in credential_rows(tenant_id, plugin_id, name):
        declaration = declaration_of(provider(tenant_id, plugin_id, name) or {})
        secrets_ = secret_names(declaration)
        if row.auth_type == "oauth2":
            secrets_ |= secret_names(declaration.get("oauth_schema") or {}, "credentials_schema")
        out.append(listed_credential(row, secrets_))
    return out


def credential_rows(tenant_id, plugin_id: str, name: str):
    return DatasourceProvider.objects.filter(tenant_id=tenant_id, plugin_id=plugin_id, provider=name).order_by("created_at")


def default_credential(tenant_id, plugin_id: str, name: str, credential_id: str | None = None) -> dict:
    """Decrypted credentials of a provider: the given one, else the default (else the first)."""
    rows = credential_rows(tenant_id, plugin_id, name)
    if credential_id:
        row = rows.filter(id=credential_id).first()  # a credential id that matches nothing gives no credentials (zb pipe:azure)
    else:
        row = rows.filter(is_default=True).first() or rows.first()
    if row is None:
        return {}
    item = provider(tenant_id, plugin_id, name)
    secrets_ = secret_names(declaration_of(item or {}))
    if row.auth_type == "oauth2":
        secrets_ |= secret_names(((declaration_of(item or {}).get("oauth_schema") or {})), "credentials_schema")
    return decrypt_credentials(tenant_id, row.encrypted_credentials, secrets_)


def _plugin_uid(tenant_id, plugin_id: str, name: str) -> str | None:
    item = provider(tenant_id, plugin_id, name)
    return (item or {}).get("plugin_unique_identifier")


def dispatch(tenant_id, user_id, plugin_id: str, name: str, path: str, data: dict, item: dict | None = None) -> list:
    """A dispatch call to the provider's plugin; `item` is its declaration when the caller already has it."""
    uid = (item or {}).get("plugin_unique_identifier") if item is not None else _plugin_uid(tenant_id, plugin_id, name)
    return daemon.stream_all(str(tenant_id), f"dispatch/{path}", {"user_id": str(user_id), "data": data}, plugin_id=plugin_id,
                             plugin_unique_identifier=uid)


def dispatch_stream(tenant_id, user_id, plugin_id: str, name: str, path: str, data: dict):
    uid = _plugin_uid(tenant_id, plugin_id, name)
    yield from daemon.stream(str(tenant_id), f"dispatch/{path}", {"user_id": str(user_id), "data": data}, plugin_id=plugin_id,
                             plugin_unique_identifier=uid)


def validate(tenant_id, user_id, plugin_id: str, name: str, credentials: dict, item: dict | None = None):
    try:
        for _ in dispatch(tenant_id, user_id, plugin_id, name, "datasource/validate_credentials",
                          {"provider": name, "credentials": credentials}, item=item):
            pass
    except DaemonError as exc:
        raise invalid(f"Failed to validate credentials: {exc.with_request_id()}") from exc


# ------------------------------------------------------------------ OAuth clients and contexts


def tenant_client(tenant_id, plugin_id: str, name: str) -> DatasourceOauthTenantParams | None:
    return DatasourceOauthTenantParams.objects.filter(tenant_id=tenant_id, plugin_id=plugin_id, provider=name).first()


def system_client(plugin_id: str, name: str) -> DatasourceOauthParams | None:
    return DatasourceOauthParams.objects.filter(plugin_id=plugin_id, provider=name).first()


def client_params(tenant_id, plugin_id: str, name: str, declaration: dict) -> dict | None:
    """OAuth client params in force: the workspace's own when enabled, else the system ones."""
    own = tenant_client(tenant_id, plugin_id, name)
    client_secrets = secret_names(declaration.get("oauth_schema") or {}, "client_schema")
    if own is not None and own.enabled:
        return decrypt_credentials(tenant_id, own.client_params, client_secrets)
    system = system_client(plugin_id, name)
    return dict(system.system_credentials) if system else None


def new_context(data: dict) -> str:
    context_id = str(secrets.token_hex(16))
    kv.client().setex(f"oauth_proxy_context:{context_id}", OAUTH_CONTEXT_SECONDS, json.dumps(data))
    return context_id


def use_context(context_id: str | None) -> dict:
    if not context_id:
        raise invalid("context_id is invalid")
    key = f"oauth_proxy_context:{context_id}"
    raw = kv.client().get(key)
    if not raw:
        raise invalid("context_id is invalid")
    kv.client().delete(key)
    return json.loads(raw)


def redirect_uri(plugin_id: str, name: str) -> str:
    return f"{(settings.CONSOLE_API_URL or '').rstrip('/')}/console/api/oauth/plugin/{plugin_id}/{name}/datasource/callback"


def now():
    return utcnow()


__all__ = ["LOCAL_FILE_PROVIDER", "FILE_ICON", "HIDDEN", "split_provider_id", "installed", "provider", "declaration_of", "secret_names",
           "icon_url", "mask_client", "encrypt_credentials", "decrypt_credentials", "listed_credential", "credential_rows",
           "default_credential", "dispatch", "dispatch_stream", "validate", "tenant_client", "system_client", "client_params",
           "new_context", "use_context", "redirect_uri", "invalid", "Any"]
