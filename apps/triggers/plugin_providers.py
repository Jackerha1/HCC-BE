"""Trigger plugins [Hợp đồng: Dify 1.20.0 trigger providers, as spec-05d §5 records them]: a provider's description
read from the daemon, its subscriptions (made by hand, with an API key or with OAuth) and the builders a subscription
is made from, the workspace's OAuth client, and the endpoint each subscription (or builder) is called on.

A builder lives in Redis while it is being filled in; its id is also the endpoint's and, once built, the
subscription's. Secrets (API keys, tokens, webhook secrets, client secrets) are kept encrypted for the workspace."""

import json
import secrets
import uuid
from datetime import UTC, datetime

from django.conf import settings
from django.db import transaction

from apps.datasources.plugin import decrypt_credentials, encrypt_credentials, mask_client, mask_secret
from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core import kv
from core.errors import ApiError
from core.timefmt import utcnow

from .models import TriggerOAuthSystemClient, TriggerOAuthTenantClient, TriggerSubscription, WorkflowPluginTrigger

UNAUTHORIZED, API_KEY, OAUTH = "unauthorized", "api-key", "oauth2"
CREDENTIAL_TYPES = (UNAUTHORIZED, API_KEY, OAUTH)
HIDDEN = "[__HIDDEN__]"
BUILDER_SECONDS = 3600
CONTEXT_SECONDS = 300
MAX_LOGS = 100
LANGS = ("en_US", "ja_JP", "zh_Hans", "pt_BR")


def invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_param", message)


def not_found(provider_id: str) -> ApiError:
    return invalid(f"Trigger provider {provider_id} not found")


def split(provider_id: str) -> tuple[str, str]:
    """"parity/probe_trigger/probe_trigger" -> ("parity/probe_trigger", "probe_trigger")."""
    plugin_id, _, name = provider_id.rpartition("/")
    if not plugin_id or "/" not in plugin_id or not name:
        raise not_found(provider_id)
    return plugin_id, name


def plugin_message(exc: DaemonError) -> str:
    """The plugin's own message, without the traceback the daemon wraps it in."""
    try:
        detail = json.loads(exc.message)
    except (TypeError, ValueError):
        return exc.message
    return str(detail.get("message") or exc.message) if isinstance(detail, dict) else exc.message


# ------------------------------------------------------------------ declarations


def item_of(tenant_id, provider_id: str) -> dict | None:
    plugin_id, name = split(provider_id)
    try:
        item = daemon.request("GET", str(tenant_id), "management/trigger", params={"provider": name, "plugin_id": plugin_id})
    except DaemonError:
        return None
    return item or None


def require(tenant_id, provider_id: str) -> dict:
    item = item_of(tenant_id, provider_id)
    if item is None:
        raise not_found(provider_id)
    return item


def installed(tenant_id) -> list[dict]:
    try:
        return daemon.request("GET", str(tenant_id), "management/triggers", params={"page": 1, "page_size": 256}) or []
    except DaemonError:
        return []


def declaration_of(item: dict) -> dict:
    return item.get("declaration") or {}


def constructor_of(item: dict) -> dict:
    return declaration_of(item).get("subscription_constructor") or {}


def oauth_schema_of(item: dict) -> dict:
    return constructor_of(item).get("oauth_schema") or {}


def _secret_fields(fields) -> set[str]:
    if isinstance(fields, dict):  # a schema written as a map of name -> field
        fields = [{"name": k, **(v or {})} for k, v in fields.items()]
    return {f.get("name") for f in fields or [] if f.get("type") == "secret-input"}


def credential_secrets(item: dict, credential_type: str) -> set[str]:
    if credential_type == API_KEY:
        return _secret_fields(constructor_of(item).get("credentials_schema"))
    if credential_type == OAUTH:
        return _secret_fields(oauth_schema_of(item).get("credentials_schema"))
    return set()


def property_secrets(item: dict) -> set[str]:
    return _secret_fields(declaration_of(item).get("subscription_schema"))


def client_secrets(item: dict) -> set[str]:
    return _secret_fields(oauth_schema_of(item).get("client_schema"))


def _i18n(value):
    if isinstance(value, dict):
        if value and "en_US" in value and set(value) <= set(LANGS):
            return {lang: (value.get(lang) or value["en_US"]) for lang in LANGS}
        return {k: _i18n(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_i18n(v) for v in value]
    return value


def icon_url(tenant_id, icon: str | None) -> str | None:
    if not icon or icon.startswith("http"):
        return icon or None
    base = (settings.CONSOLE_API_URL or "").rstrip("/")
    return f"{base}/console/api/workspaces/current/plugin/icon?tenant_id={tenant_id}&filename={icon}"


def creation_methods(item: dict) -> list[str]:
    constructor = constructor_of(item)
    methods = []
    if constructor.get("oauth_schema"):
        methods.append("OAUTH")
    if constructor.get("credentials_schema"):
        methods.append("APIKEY")
    methods.append("MANUAL")
    return methods


def provider_entity(tenant_id, item: dict) -> dict:
    declaration = declaration_of(item)
    identity = declaration.get("identity") or {}
    plugin_id = str(item.get("plugin_id") or "")
    constructor = constructor_of(item)
    events = []
    for event in declaration.get("events") or []:
        ident = event.get("identity") or {}
        events.append({"name": ident.get("name"), "identity": _i18n(ident), "description": _i18n(event.get("description")),
                       "parameters": _i18n(event.get("parameters") or []), "output_schema": event.get("output_schema")})
    return {"author": identity.get("author"), "name": f"{plugin_id}/{item.get('provider')}", "label": _i18n(identity.get("label")),
            "description": _i18n(identity.get("description")), "icon": icon_url(tenant_id, identity.get("icon")),
            "icon_dark": icon_url(tenant_id, identity.get("icon_dark")), "tags": identity.get("tags") or [], "plugin_id": plugin_id,
            "plugin_unique_identifier": item.get("plugin_unique_identifier"), "supported_creation_methods": creation_methods(item),
            "subscription_constructor": _i18n(constructor) if constructor else None,
            "subscription_schema": _i18n(declaration.get("subscription_schema") or []), "events": events}


def dispatch(tenant_id, user_id, item: dict, path: str, data: dict) -> list:
    return daemon.stream_all(str(tenant_id), f"dispatch/{path}", {"user_id": str(user_id), "data": data},
                             plugin_id=item.get("plugin_id"), plugin_unique_identifier=item.get("plugin_unique_identifier"))


def validate(tenant_id, user_id, item: dict, credentials: dict):
    try:
        dispatch(tenant_id, user_id, item, "trigger/validate_credentials", {"provider": item.get("provider"), "credentials": credentials})
    except DaemonError as exc:
        raise invalid(plugin_message(exc)) from exc


def endpoint_url(endpoint_id: str) -> str:
    return f"{(settings.TRIGGER_URL or '').rstrip('/')}/triggers/plugin/{endpoint_id}"


def _merge(given: dict | None, current: dict) -> dict:
    """Values sent back as the hidden marker keep what is stored."""
    return {k: (current.get(k) if v == HIDDEN else v) for k, v in (given or {}).items()}


def _masked(stored: dict, names: set[str]) -> dict:
    return {k: (mask_secret(v) if k in names and isinstance(v, str) and v else v) for k, v in (stored or {}).items()}


# ------------------------------------------------------------------ OAuth clients


def _tenant_client(tenant_id, plugin_id: str, name: str) -> TriggerOAuthTenantClient | None:
    return TriggerOAuthTenantClient.objects.filter(tenant_id=tenant_id, plugin_id=plugin_id, provider=name).first()


def _stored_params(row) -> dict:
    try:
        return json.loads(row.encrypted_oauth_params or "{}")
    except ValueError:
        return {}


def redirect_uri(provider_id: str) -> str:
    return f"{(settings.CONSOLE_API_URL or '').rstrip('/')}/console/api/oauth/plugin/{provider_id}/trigger/callback"


def client_params(tenant_id, item: dict) -> dict | None:
    """The OAuth client in force: the workspace's own when it is enabled, else the system's."""
    plugin_id, name = str(item.get("plugin_id")), str(item.get("provider"))
    own = _tenant_client(tenant_id, plugin_id, name)
    if own is not None and own.enabled:
        return decrypt_credentials(tenant_id, _stored_params(own), client_secrets(item))
    system = TriggerOAuthSystemClient.objects.filter(plugin_id=plugin_id, provider=name).first()
    if system is not None:
        return _stored_params(system)
    return None


def client_info(tenant_id, provider_id: str, item: dict) -> dict:
    plugin_id, name = str(item.get("plugin_id")), str(item.get("provider"))
    own = _tenant_client(tenant_id, plugin_id, name)
    system = TriggerOAuthSystemClient.objects.filter(plugin_id=plugin_id, provider=name).exists()
    names = client_secrets(item)
    params = {}
    if own is not None:
        params = {k: (mask_client(v) if k in names else v) for k, v in decrypt_credentials(tenant_id, _stored_params(own), names).items()}
    return {"configured": bool(system or (own is not None and own.enabled)), "system_configured": system,
            "custom_configured": own is not None, "custom_enabled": bool(own and own.enabled), "params": params,
            "oauth_client_schema": _i18n(oauth_schema_of(item).get("client_schema") or []), "redirect_uri": redirect_uri(provider_id)}


def save_client(tenant_id, item: dict, given: dict | None, enabled: bool | None):
    plugin_id, name = str(item.get("plugin_id")), str(item.get("provider"))
    names = client_secrets(item)
    own = _tenant_client(tenant_id, plugin_id, name)
    if own is None:
        own = TriggerOAuthTenantClient(tenant_id=tenant_id, plugin_id=plugin_id, provider=name, encrypted_oauth_params="{}", enabled=True)
    if given:
        current = decrypt_credentials(tenant_id, _stored_params(own), names)
        merged = {k: (current.get(k) if v == HIDDEN or (k in names and v == mask_client(current.get(k) or "")) else v)
                  for k, v in given.items()}
        own.encrypted_oauth_params = json.dumps(encrypt_credentials(tenant_id, merged, names))
    if enabled is not None:
        own.enabled = enabled
    own.save()


def remove_client(tenant_id, item: dict):
    TriggerOAuthTenantClient.objects.filter(tenant_id=tenant_id, plugin_id=item.get("plugin_id"), provider=item.get("provider")).delete()


# ------------------------------------------------------------------ builders


def _builder_key(builder_id: str) -> str:
    return f"trigger:subscription:builder:{builder_id}"


def _logs_key(endpoint_id: str) -> str:
    return f"trigger:subscription:builder:logs:{endpoint_id}"


def new_builder(tenant_id, user_id, provider_id: str, credential_type: str) -> dict:
    builder_id = str(uuid.uuid4())
    builder = {"id": builder_id, "name": "", "tenant_id": str(tenant_id), "user_id": str(user_id), "provider_id": provider_id,
               "endpoint_id": builder_id, "parameters": {}, "properties": {}, "credentials": {}, "credential_type": credential_type,
               "credential_expires_at": -1, "expires_at": -1}
    kv.set_json(_builder_key(builder_id), builder, BUILDER_SECONDS)
    return builder


def get_builder(tenant_id, builder_id: str) -> dict:
    builder = kv.get_json(_builder_key(builder_id))
    if not builder or builder.get("tenant_id") != str(tenant_id):
        raise invalid(f"Subscription builder {builder_id} not found")
    return builder


def keep_builder(builder: dict):
    kv.set_json(_builder_key(builder["id"]), builder, BUILDER_SECONDS)


def builder_entity(builder: dict, item: dict) -> dict:
    return {"id": builder["id"], "name": builder.get("name") or "", "provider": builder["provider_id"],
            "endpoint": endpoint_url(builder["endpoint_id"]), "parameters": builder.get("parameters") or {},
            "properties": _masked(builder.get("properties") or {}, property_secrets(item)),
            "credentials": _masked(builder.get("credentials") or {}, credential_secrets(item, builder["credential_type"])),
            "credential_type": builder["credential_type"]}


def builder_credentials(builder: dict, item: dict) -> dict:
    return decrypt_credentials(builder["tenant_id"], builder.get("credentials") or {}, credential_secrets(item, builder["credential_type"]))


def verify_builder(tenant_id, user_id, builder: dict, item: dict, given: dict | None):
    plain = _merge(given, builder_credentials(builder, item))
    if builder["credential_type"] == API_KEY:
        validate(tenant_id, user_id, item, plain)
    builder["credentials"] = encrypt_credentials(str(tenant_id), plain, credential_secrets(item, builder["credential_type"]))
    keep_builder(builder)


def update_builder(builder: dict, item: dict, payload: dict):
    if payload.get("name") is not None:
        builder["name"] = payload["name"]
    if payload.get("parameters") is not None:
        builder["parameters"] = payload["parameters"]
    if payload.get("properties") is not None:
        names = property_secrets(item)
        current = decrypt_credentials(builder["tenant_id"], builder.get("properties") or {}, names)
        builder["properties"] = encrypt_credentials(builder["tenant_id"], _merge(payload["properties"], current), names)
    if payload.get("credentials") is not None:
        names = credential_secrets(item, builder["credential_type"])
        current = builder_credentials(builder, item)
        builder["credentials"] = encrypt_credentials(builder["tenant_id"], _merge(payload["credentials"], current), names)
    keep_builder(builder)


def build(tenant_id, user_id, builder: dict, item: dict) -> TriggerSubscription:
    """Make the subscription: a provider subscribed through its API key or OAuth token is registered with the external
    service by the plugin (which answers the properties it keeps); one made by hand keeps what was entered."""
    name = (builder.get("name") or "").strip()
    if not name:
        raise invalid("Subscription name is required")
    provider_id = builder["provider_id"]
    if TriggerSubscription.objects.filter(tenant_id=tenant_id, provider_id=provider_id, name=name).exists():
        raise invalid(f"Subscription name {name} already exists")
    credential_type = builder["credential_type"]
    credentials = builder_credentials(builder, item)
    prop_names = property_secrets(item)
    properties = decrypt_credentials(str(tenant_id), builder.get("properties") or {}, prop_names)
    expires_at = builder.get("expires_at") or -1
    if credential_type in (API_KEY, OAUTH):
        if not credentials:
            raise invalid("Subscription credentials are not verified")
        try:
            answers = dispatch(tenant_id, user_id, item, "trigger/subscribe",
                               {"provider": item.get("provider"), "credentials": credentials, "credential_type": credential_type,
                                "endpoint": endpoint_url(builder["endpoint_id"]), "parameters": builder.get("parameters") or {}})
        except DaemonError as exc:
            raise invalid(plugin_message(exc)) from exc
        made: dict = next((a["subscription"] for a in answers if isinstance(a, dict) and isinstance(a.get("subscription"), dict)), {})
        properties = {**properties, **(made.get("properties") or {})}
        expires_at = made.get("expires_at") or -1
    with transaction.atomic():
        row = TriggerSubscription.objects.create(
            id=builder["id"], name=name, tenant_id=tenant_id, user_id=user_id, provider_id=provider_id, endpoint_id=builder["endpoint_id"],
            parameters=builder.get("parameters") or {}, properties=encrypt_credentials(str(tenant_id), properties, prop_names),
            credentials=encrypt_credentials(str(tenant_id), credentials, credential_secrets(item, credential_type)),
            credential_type=credential_type, credential_expires_at=builder.get("credential_expires_at") or -1, expires_at=expires_at)
    kv.delete(_builder_key(builder["id"]))
    return row


# ------------------------------------------------------------------ OAuth authorization of a builder


def authorize(tenant_id, user_id, provider_id: str, item: dict) -> tuple[dict, str | None, str]:
    """A builder for an OAuth subscription, the plugin's consent URL, and the context the callback finds again."""
    if not oauth_schema_of(item):
        raise invalid(f"Trigger provider {provider_id} does not support OAuth")
    params = client_params(tenant_id, item)
    if not params:
        raise invalid("OAuth client is not configured for this trigger provider")
    builder = new_builder(tenant_id, user_id, provider_id, OAUTH)
    context_id = secrets.token_hex(16)
    context = {"tenant_id": str(tenant_id), "user_id": str(user_id), "provider_id": provider_id, "subscription_builder_id": builder["id"]}
    kv.client().setex(f"oauth_proxy_context:{context_id}", CONTEXT_SECONDS, json.dumps(context))
    try:
        answers = dispatch(tenant_id, user_id, item, "oauth/get_authorization_url",
                           {"provider": item.get("provider"), "redirect_uri": redirect_uri(provider_id), "system_credentials": params})
    except DaemonError as exc:
        raise exc.as_invalid_param() from exc
    url = next((a.get("authorization_url") for a in answers if isinstance(a, dict) and a.get("authorization_url")), None)
    return builder, url, context_id


def take_context(context_id: str | None) -> dict:
    if not context_id:
        raise ApiError(403, "trigger_oauth_context_invalid", "context_id not found")
    key = f"oauth_proxy_context:{context_id}"
    raw = kv.client().get(key)
    if not raw:
        raise ApiError(403, "trigger_oauth_context_invalid", "context_id is invalid")
    kv.client().delete(key)
    return json.loads(raw)


def finish_oauth(context: dict, raw_http_request: str):
    """Trade the code for a token through the plugin and keep it in the builder the authorization started."""
    tenant_id, user_id = context["tenant_id"], context["user_id"]
    item = require(tenant_id, context["provider_id"])
    builder = get_builder(tenant_id, context["subscription_builder_id"])
    params = client_params(tenant_id, item) or {}
    try:
        answers = dispatch(tenant_id, user_id, item, "oauth/get_credentials",
                           {"provider": item.get("provider"), "redirect_uri": redirect_uri(context["provider_id"]),
                            "system_credentials": params, "raw_http_request": raw_http_request})
    except DaemonError as exc:
        raise invalid(f"Error getting credentials: {exc.with_request_id()}") from exc
    result = next((a for a in answers if isinstance(a, dict) and "credentials" in a), {})
    builder["credentials"] = encrypt_credentials(tenant_id, result.get("credentials") or {}, credential_secrets(item, OAUTH))
    builder["credential_expires_at"] = result.get("expires_at") or -1
    keep_builder(builder)


# ------------------------------------------------------------------ subscriptions


def subscription_rows(tenant_id, provider_id: str):
    return TriggerSubscription.objects.filter(tenant_id=tenant_id, provider_id=provider_id).order_by("-created_at")


def subscription_of(tenant_id, subscription_id: str) -> TriggerSubscription:
    row = None
    try:
        row = TriggerSubscription.objects.filter(tenant_id=tenant_id, id=uuid.UUID(str(subscription_id))).first()
    except ValueError:
        pass
    if row is None:
        raise ApiError(404, "trigger_subscription_not_found", f"Trigger subscription {subscription_id} not found.")
    return row


def subscription_entity(row: TriggerSubscription, item: dict) -> dict:
    used = WorkflowPluginTrigger.objects.filter(tenant_id=row.tenant_id, subscription_id=str(row.id)).values("app_id").distinct().count()
    return {"id": str(row.id), "name": row.name, "provider": row.provider_id, "credential_type": row.credential_type,
            "credentials": _masked(row.credentials or {}, credential_secrets(item, row.credential_type)),
            "endpoint": endpoint_url(row.endpoint_id), "parameters": row.parameters or {},
            "properties": _masked(row.properties or {}, property_secrets(item)), "workflows_in_use": used}


def subscription_credentials(row: TriggerSubscription, item: dict) -> dict:
    return decrypt_credentials(str(row.tenant_id), row.credentials or {}, credential_secrets(item, row.credential_type))


def subscription_properties(row: TriggerSubscription, item: dict) -> dict:
    return decrypt_credentials(str(row.tenant_id), row.properties or {}, property_secrets(item))


def verify_subscription(tenant_id, user_id, row: TriggerSubscription, item: dict, given: dict | None):
    validate(tenant_id, user_id, item, _merge(given, subscription_credentials(row, item)))


def update_subscription(row: TriggerSubscription, item: dict, payload: dict):
    name = payload.get("name")
    if name is not None and name.strip() and name.strip() != row.name:
        if TriggerSubscription.objects.filter(tenant_id=row.tenant_id, provider_id=row.provider_id, name=name.strip()).exists():
            raise invalid(f"Subscription name {name.strip()} already exists")
        row.name = name.strip()
    if payload.get("parameters") is not None:
        row.parameters = payload["parameters"]
    if payload.get("properties") is not None:
        names = property_secrets(item)
        row.properties = encrypt_credentials(str(row.tenant_id), _merge(payload["properties"], subscription_properties(row, item)), names)
    if payload.get("credentials") is not None:
        names = credential_secrets(item, row.credential_type)
        merged = _merge(payload["credentials"], subscription_credentials(row, item))
        row.credentials = encrypt_credentials(str(row.tenant_id), merged, names)
    row.updated_at = utcnow()
    row.save()


def delete_subscription(tenant_id, user_id, row: TriggerSubscription, item: dict | None):
    """A subscription the plugin registered is unregistered with the external service first."""
    if item is not None and row.credential_type in (API_KEY, OAUTH):
        subscription = {"expires_at": row.expires_at, "endpoint": endpoint_url(row.endpoint_id), "parameters": row.parameters or {},
                        "properties": subscription_properties(row, item)}
        try:
            dispatch(tenant_id, user_id, item, "trigger/unsubscribe",
                     {"provider": item.get("provider"), "subscription": subscription,
                      "credentials": subscription_credentials(row, item), "credential_type": row.credential_type})
        except DaemonError as exc:
            raise invalid(plugin_message(exc)) from exc
    WorkflowPluginTrigger.objects.filter(tenant_id=tenant_id, subscription_id=str(row.id)).delete()
    row.delete()


# ------------------------------------------------------------------ the endpoint


def _raw_response(hex_text: str) -> tuple[int, dict, bytes]:
    raw = bytes.fromhex(hex_text or "")
    head, _, content = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    try:
        status = int(lines[0].split(" ")[1])
    except (IndexError, ValueError):
        status = 200
    headers = {}
    for line in lines[1:]:
        k, sep, v = line.partition(":")
        if sep:
            headers[k.strip()] = v.strip()
    return status, headers, content


def receive(request, endpoint_id: str, raw_http_request: str) -> tuple[int, dict, bytes] | None:
    """A request to a subscription's (or a builder's) endpoint, handed to the plugin; a builder keeps a log of what
    came and what was answered, which its dialog shows. None when the endpoint is unknown."""
    row = TriggerSubscription.objects.filter(endpoint_id=endpoint_id).first()
    builder: dict = {} if row is not None else (kv.get_json(_builder_key(endpoint_id)) or {})
    if row is None and not builder:
        return None
    tenant_id = str(row.tenant_id) if row is not None else builder["tenant_id"]
    provider_id = row.provider_id if row is not None else builder["provider_id"]
    item = item_of(tenant_id, provider_id)
    if item is None:
        return None
    if row is not None:
        subscription = {"expires_at": row.expires_at, "endpoint": endpoint_url(endpoint_id), "parameters": row.parameters or {},
                        "properties": subscription_properties(row, item)}
        credentials, credential_type, user_id = subscription_credentials(row, item), row.credential_type, str(row.user_id)
    else:
        names = property_secrets(item)
        subscription = {"expires_at": -1, "endpoint": endpoint_url(endpoint_id), "parameters": builder.get("parameters") or {},
                        "properties": decrypt_credentials(tenant_id, builder.get("properties") or {}, names)}
        credentials, credential_type, user_id = builder_credentials(builder, item), builder["credential_type"], builder["user_id"]
    try:
        answers = dispatch(tenant_id, user_id, item, "trigger/dispatch_event",
                           {"provider": item.get("provider"), "subscription": subscription, "credentials": credentials,
                            "credential_type": credential_type, "raw_http_request": raw_http_request})
        result = next((a for a in answers if isinstance(a, dict) and "response" in a), {})
        answer = _raw_response(result.get("response") or "")
    except DaemonError as exc:
        answer = (500, {"Content-Type": "application/json"}, json.dumps({"error": plugin_message(exc)}).encode())
    if builder:
        _log(builder, request, answer)
    return answer


def _log(builder: dict, request, answer: tuple[int, dict, bytes]):
    status, headers, content = answer
    entry = {"id": str(uuid.uuid4()), "endpoint": endpoint_url(builder["endpoint_id"]),
             "request": {"method": request.method, "url": request.build_absolute_uri(), "headers": dict(request.headers.items()),
                         "data": (request.body or b"").decode("utf-8", "replace")},
             "response": {"status_code": status, "headers": headers, "data": content.decode("utf-8", "replace")},
             "created_at": datetime.now(UTC).isoformat()}
    key = kv.key(_logs_key(builder["endpoint_id"]))
    kv.client().rpush(key, json.dumps(entry))
    kv.client().ltrim(key, -MAX_LOGS, -1)
    kv.client().expire(key, BUILDER_SECONDS)


def builder_logs(builder: dict) -> list[dict]:
    raw = kv.client().lrange(kv.key(_logs_key(builder["endpoint_id"])), 0, -1)
    return [json.loads(r) for r in raw]

