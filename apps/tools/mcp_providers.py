"""MCP tool providers of a workspace: add, update, delete, authorize (OAuth) and refresh the tool list.

Measured on Dify 1.20.0 (flow yb-mcp):
- adding lists the server's tools right away; a server that refuses (401, unreachable) is still added,
  not authorized and without tools
- the same name, server identifier or server URL in a workspace is refused; only http(s) URLs
- the URL is shown with its path masked (scheme://host/****** plus the query); header values and the
  OAuth client id are masked like other tool secrets
- `auth` answers {"result": "success", "authorization_url": null} when the server lets the client in,
  otherwise starts OAuth and answers the authorization URL; the callback exchanges the code, then
  redirects to the console page /oauth-callback
- `tools/<id>` answers the stored tools; `update/<id>` asks the server again
"""

import hashlib
import json
import logging
import secrets
import time
import urllib.parse

from django.conf import settings

from core import encryption, kv

from . import mcp_client
from .builtin import i18n
from .models import McpToolProvider
from .providers import invalid, mask

STATE_TTL = 300
logger = logging.getLogger(__name__)
TYPE_MAP = {"integer": "number", "number": "number", "boolean": "boolean", "string": "string", "array": "array", "object": "object"}


def _secret(row, value: str) -> str:
    return encryption.encrypt(str(row.tenant_id), value)


def _plain(row, value: str) -> str:
    return encryption.decrypt(str(row.tenant_id), value)


def server_url(row: McpToolProvider) -> str:
    return _plain(row, row.server_url)


def masked_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/******" + (f"?{parts.query}" if parts.query else "")


def headers_of(row: McpToolProvider) -> dict:
    stored = json.loads(row.encrypted_headers or "{}")
    return {k: _plain(row, v) for k, v in stored.items()}


def credentials_of(row: McpToolProvider) -> dict:
    stored = json.loads(row.encrypted_credentials or "{}")
    return {k: (_plain(row, v) if isinstance(v, str) else v) for k, v in stored.items()}


def save_credentials(row: McpToolProvider, data: dict):
    row.encrypted_credentials = json.dumps({k: (_secret(row, v) if isinstance(v, str) else v) for k, v in data.items()})


def request_headers(row: McpToolProvider) -> dict:
    headers = headers_of(row)
    token = (credentials_of(row).get("access_token") or "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def icon_value(row: McpToolProvider):
    try:
        return json.loads(row.icon or "")
    except ValueError:
        return row.icon or ""


def tool_parameters(tool: dict) -> list:
    schema = tool.get("inputSchema") or {}
    required = set(schema.get("required") or [])
    out = []
    for name, prop in (schema.get("properties") or {}).items():
        description = (prop or {}).get("description") or ""
        out.append({"auto_generate": None, "default": (prop or {}).get("default"), "form": "llm", "human_description": i18n(description),
                    "input_schema": None, "label": i18n(name), "llm_description": description, "max": None, "min": None,
                    "multiple": False, "name": name,
                    "options": [{"icon": None, "label": i18n(str(v)), "value": str(v)} for v in (prop or {}).get("enum") or []],
                    "placeholder": None, "precision": None, "required": name in required, "scope": None, "template": None,
                    "type": TYPE_MAP.get(str((prop or {}).get("type") or "string"), "string")})
    return out


def tool_entity(tool: dict, author: str) -> dict:
    return {"author": author, "description": i18n(tool.get("description") or ""), "label": i18n(tool.get("name") or ""), "labels": [],
            "name": tool.get("name"), "output_schema": tool.get("outputSchema") or {}, "parameters": tool_parameters(tool)}


def entity(row: McpToolProvider, author: str, sensitive: bool = True) -> dict:
    from core.timefmt import epoch

    out = {"allow_delete": True, "author": author,
           "configuration": {"sse_read_timeout": float(row.sse_read_timeout), "timeout": float(row.timeout)},
           "description": i18n(""), "icon": icon_value(row), "icon_dark": "", "id": str(row.id), "identity_mode": row.identity_mode,
           "is_dynamic_registration": not credentials_of(row).get("manual_client"),
           "is_team_authorization": bool(row.authed), "label": i18n(row.name), "labels": [],
           "name": row.name,
           "plugin_id": "", "plugin_unique_identifier": "", "server_identifier": row.server_identifier,
           "server_url": masked_url(server_url(row)), "team_credentials": {},
           "tools": [tool_entity(t, author) for t in json.loads(row.tools or "[]")], "type": "mcp",
           "updated_at": epoch(row.updated_at)}
    if not sensitive:
        return dict(sorted(out.items()))
    headers = headers_of(row)
    if headers:
        out["masked_headers"] = {k: mask(v) for k, v in headers.items()}
    client = credentials_of(row).get("client_id")
    if client:
        out["authentication"] = {"client_id": mask(client), "client_secret": None}
    return dict(sorted(out.items()))


def _icon(payload: dict) -> str:
    if payload.get("icon_type") == "emoji":
        return json.dumps({"content": payload.get("icon") or "", "background": payload.get("icon_background") or ""}, ensure_ascii=False)
    return payload.get("icon") or ""


def _check_url(url: str):
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise invalid("Server URL is not valid.")


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _refresh_tools(row: McpToolProvider) -> bool:
    """Ask the server for its tools; True when it let the client in."""
    try:
        tools = mcp_client.list_tools(server_url(row), request_headers(row), row.timeout, row.sse_read_timeout)
    except Exception as exc:  # noqa: BLE001 - a refusing or unreachable server leaves the provider unauthorized
        logger.info("MCP server %s gave no tools: %s: %s", row.id, type(exc).__name__, exc)
        return False
    row.tools = json.dumps(tools, ensure_ascii=False)
    row.authed = True
    return True


def _set_client(row: McpToolProvider, payload: dict):
    """The OAuth client: registered with the server on first authorization (dynamic registration), or the one given.

    A client given keeps its stored secret when the secret comes back masked; turning dynamic registration back on
    forgets the given client, so the next authorization registers again.
    """
    data = credentials_of(row)
    auth = payload.get("authentication") or {}
    if payload.get("is_dynamic_registration", True):
        if data.pop("manual_client", None):
            for key in ("client_id", "client_secret"):
                data.pop(key, None)
            save_credentials(row, data)
        return
    client_id = str(auth.get("client_id") or "")
    if data.get("client_id") and client_id == mask(data["client_id"]):
        client_id = data["client_id"]
    if not client_id:
        return
    secret = str(auth.get("client_secret") or "")
    if secret.startswith("[__HIDDEN__]") or (data.get("client_secret") and secret == mask(data["client_secret"])):
        secret = data.get("client_secret") or ""
    if client_id != data.get("client_id"):
        for key in ("access_token", "refresh_token", "token_type", "expires_in"):
            data.pop(key, None)
    data.update({"client_id": client_id, "client_secret": secret, "manual_client": True})
    save_credentials(row, data)


def add(ctx, payload: dict) -> McpToolProvider:
    url = payload.get("server_url") or ""
    _check_url(url)
    tenant = ctx.tenant.id
    name, ident = payload.get("name") or "", payload.get("server_identifier") or ""
    rows = McpToolProvider.objects.filter(tenant_id=tenant)
    if rows.filter(name=name).exists() or rows.filter(server_identifier=ident).exists():
        raise invalid(f"MCP tool {name} already exists")
    if rows.filter(server_url_hash=_url_hash(url)).exists():
        raise invalid("MCP tool with this server URL already exists")
    config = payload.get("configuration") or {}
    row = McpToolProvider(name=name, server_identifier=ident, server_url_hash=_url_hash(url), icon=_icon(payload), tenant_id=tenant,
                          user_id=ctx.account.id, authed=False, tools="[]", timeout=float(config.get("timeout") or 30),
                          sse_read_timeout=float(config.get("sse_read_timeout") or 300))
    row.server_url = _secret(row, url)
    headers = payload.get("headers") or {}
    row.encrypted_headers = json.dumps({k: _secret(row, str(v)) for k, v in headers.items()}) if headers else None
    _set_client(row, payload)
    _refresh_tools(row)
    row.save()
    return row


def get(ctx, provider_id) -> McpToolProvider:
    import re

    row = McpToolProvider.objects.filter(tenant_id=ctx.tenant.id, id=provider_id).first() \
        if re.fullmatch(r"[0-9a-fA-F-]{36}", str(provider_id or "")) else None
    if row is None:
        raise invalid("MCP tool not found")
    return row


def update(ctx, payload: dict):
    row = get(ctx, payload.get("provider_id"))
    url = payload.get("server_url") or ""
    changed_url = bool(url) and "[__HIDDEN__]" not in url and "******" not in url and url != server_url(row)
    if changed_url:
        _check_url(url)
        if McpToolProvider.objects.filter(tenant_id=ctx.tenant.id, server_url_hash=_url_hash(url)).exclude(id=row.id).exists():
            raise invalid(f"MCP tool {url} already exists")
    rows = McpToolProvider.objects.filter(tenant_id=ctx.tenant.id).exclude(id=row.id)
    if rows.filter(name=payload.get("name")).exists() or rows.filter(server_identifier=payload.get("server_identifier")).exists():
        raise invalid(f"MCP tool {payload.get('name')} already exists")
    row.name = payload.get("name") or row.name
    row.server_identifier = payload.get("server_identifier") or row.server_identifier
    row.icon = _icon(payload) or row.icon
    config = payload.get("configuration") or {}
    row.timeout = float(config.get("timeout") or row.timeout)
    row.sse_read_timeout = float(config.get("sse_read_timeout") or row.sse_read_timeout)
    if "headers" in payload:
        old = headers_of(row)
        headers = {k: (old.get(k, "") if str(v).startswith("[__HIDDEN__]") or "***" in str(v) else str(v))
                   for k, v in (payload.get("headers") or {}).items()}
        row.encrypted_headers = json.dumps({k: _secret(row, v) for k, v in headers.items()}) if headers else None
    if changed_url:
        row.server_url, row.server_url_hash = _secret(row, url), _url_hash(url)
        row.authed, row.tools, row.encrypted_credentials = False, "[]", None
    if "is_dynamic_registration" in payload:
        _set_client(row, payload)
    if changed_url:
        _refresh_tools(row)
    row.save()


def delete(ctx, provider_id):
    get(ctx, provider_id).delete()


def refresh(ctx, provider_id) -> McpToolProvider:
    row = get(ctx, provider_id)
    if not _refresh_tools(row):
        raise invalid("Please auth the tool first")
    row.save()
    return row


# ---------------------------------------------------------------------------- OAuth


def _redirect_uri() -> str:
    return f"{settings.CONSOLE_API_URL or ''}{mcp_client.CALLBACK_PATH}"


def auth(ctx, provider_id) -> dict:
    row = get(ctx, provider_id)
    url = server_url(row)
    try:
        mcp_client.connect(url, request_headers(row), row.timeout, row.sse_read_timeout)
        if not row.authed:
            row.authed = True
            row.save(update_fields=["authed", "updated_at"])
        return {"result": "success", "authorization_url": None}
    except mcp_client.McpAuthRequired as exc:
        resource_metadata = exc.resource_metadata
    except mcp_client.McpError:
        return {"result": "success", "authorization_url": None}
    resource, server = mcp_client.discover(url, resource_metadata)
    data = credentials_of(row)
    if not data.get("client_id"):
        client = mcp_client.register(server, _redirect_uri())
        data["client_id"] = client.get("client_id")
    verifier, challenge = mcp_client.pkce()
    state = secrets.token_urlsafe(32)
    scope = " ".join(resource.get("scopes_supported") or []) or None
    kv.set_json(f"mcp_oauth_state:{state}", {"provider_id": str(row.id), "tenant_id": str(row.tenant_id), "verifier": verifier,
                                              "server": server, "client_id": data["client_id"], "at": time.time()}, STATE_TTL)
    save_credentials(row, data)
    row.save(update_fields=["encrypted_credentials", "updated_at"])
    return {"result": None, "authorization_url": mcp_client.authorization_url(server, data["client_id"], challenge, _redirect_uri(), state,
                                                                             scope)}


def callback(code: str, state: str) -> None:
    info = kv.get_json(f"mcp_oauth_state:{state}")
    if not info:
        raise invalid("State parameter has expired or does not exist")
    kv.delete(f"mcp_oauth_state:{state}")
    row = McpToolProvider.objects.filter(id=info["provider_id"]).first()
    if row is None:
        raise invalid("MCP tool not found")
    try:
        tokens = mcp_client.exchange_code(info["server"], info["client_id"], code, info["verifier"], _redirect_uri(),
                                          credentials_of(row).get("client_secret") or None)
    except mcp_client.McpError as exc:
        raise invalid(str(exc)) from exc
    data = credentials_of(row)
    data.update({"access_token": tokens.get("access_token"), "refresh_token": tokens.get("refresh_token"),
                 "token_type": tokens.get("token_type"), "expires_in": tokens.get("expires_in")})
    save_credentials(row, data)
    row.authed = True
    row.save()
