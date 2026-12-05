"""Tracing settings of an agent app [Hợp đồng: answers recorded from Dify 1.20.0, flow zc].

An agent app keeps its tracing switch on its backing app (`apps.tracing`) and one configuration per provider
(`trace_app_config`). A configuration is saved only after the provider accepts its credentials. Runs whose trace
was not collected answer `not_collected`.
"""

import json
from typing import Any

from pydantic import BaseModel

from apps.applications.models import App, TraceAppConfig
from core.errors import ApiError
from core.timefmt import utcnow

PROVIDERS = ("langfuse", "langsmith", "opik", "weave", "arize", "phoenix", "aliyun", "mlflow", "databricks", "tencent", "otel")
_ALL = {"agent_spans": True, "api_collection_enabled": False, "export_ack": "accepted", "native_usage": True, "session": True}
# what each provider's traces carry (zs: trace-capabilities of every provider)
CAPABILITIES = {
    "langfuse": {**_ALL, "native_cost": True, "span_url": True, "trace_url": True},
    "langsmith": {**_ALL, "native_cost": True, "span_url": True, "trace_url": True},
    "opik": {**_ALL, "native_cost": True, "span_url": False, "trace_url": False},
    "weave": {**_ALL, "native_cost": False, "span_url": True, "trace_url": True},
    "arize": {**_ALL, "native_cost": False, "span_url": False, "trace_url": False},
    "phoenix": {**_ALL, "native_cost": False, "span_url": False, "trace_url": False},
    "aliyun": {**_ALL, "native_cost": False, "span_url": False, "trace_url": False},
    "mlflow": {**_ALL, "native_cost": True, "span_url": False, "trace_url": True},
    "databricks": {**_ALL, "native_cost": True, "span_url": False, "trace_url": True},
    "tencent": {**_ALL, "native_cost": False, "span_url": False, "trace_url": False},
    "otel": {**_ALL, "native_cost": False, "span_url": False, "trace_url": False},
}
# the fields a configuration keeps secret (an app's configuration lists the ones set as configured_secrets), and the
# fields it reads back with when they were not given (zs: every provider's saved configuration read back)
SECRETS = {"langfuse": ("public_key", "secret_key"), "langsmith": ("api_key",), "opik": ("api_key",), "weave": ("api_key",),
           "arize": ("api_key", "space_id"), "phoenix": ("api_key",), "aliyun": ("license_key",), "mlflow": ("password",),
           "databricks": ("personal_access_token", "client_secret"), "tencent": ("token",), "otel": ("headers",)}
DEFAULTS: dict[str, dict[str, Any]] = {"databricks": {"client_id": None}, "otel": {"resource_attributes": "{}", "service_name": "dify"}}
INVALID = ("invalid_tracing_config", "The tracing configuration is invalid.")
# fields a configuration cannot leave out, and URL fields that must be https (zs: Langfuse without keys, LangSmith on
# http are refused before any request)
REQUIRED = {"langfuse": ("public_key", "secret_key"), "langsmith": ("api_key", "project")}
HTTPS_ONLY = {"langsmith": ("endpoint",), "weave": ("endpoint", "host")}
URL_FIELDS = ("host", "endpoint", "url", "tracking_uri")


class TraceProviderQuery(BaseModel):
    tracing_provider: str


def _provider(name: str) -> str:
    if name not in PROVIDERS:
        raise ApiError(400, "unsupported_tracing_provider", "The tracing provider is not supported.")
    return name


def capabilities(provider: str) -> dict:
    return {"provider": provider, **CAPABILITIES[_provider(provider)]}


def _check_fields(provider: str, config: dict):
    """The checks a configuration passes before the provider is asked (400 invalid_tracing_config)."""
    from urllib.parse import urlparse

    if any(not config.get(key) for key in REQUIRED.get(provider, ())):
        raise ApiError(400, *INVALID)
    for key in URL_FIELDS:
        value = config.get(key)
        if value in (None, ""):
            continue
        parsed = urlparse(str(value))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ApiError(400, *INVALID)
        if key in HTTPS_ONLY.get(provider, ()) and parsed.scheme != "https":
            raise ApiError(400, *INVALID)


def project_url(provider: str, config: dict, found: dict) -> str | None:
    """Where the provider shows the project (`found`: what its credential check answered)."""
    trimmed = {k: str(v).rstrip("/") for k, v in config.items() if isinstance(v, str)}
    if provider == "langfuse":
        return f"{trimmed.get('host') or 'https://api.langfuse.com'}/project/{found.get('project_id')}"
    if provider == "langsmith":
        return f"https://smith.langchain.com/o/{found.get('tenant_id')}/projects/p/{found.get('project_id')}"
    if provider == "opik":
        base = trimmed.get("url", "https://www.comet.com/opik/api").removesuffix("/api")
        return f"{base}/{config.get('workspace')}/redirect/projects?name={config.get('project')}"
    if provider == "weave":
        return f"{trimmed.get('host') or trimmed.get('endpoint')}/{config.get('entity')}/{config.get('project')}"
    if provider == "phoenix":
        return f"{trimmed.get('endpoint')}/redirects/projects/{config.get('project')}"
    if provider == "mlflow":
        return f"{trimmed.get('tracking_uri')}/#/experiments/{config.get('experiment_id')}/traces"
    if provider == "databricks":
        return f"{trimmed.get('host')}/ml/experiments/{config.get('experiment_id')}/traces"
    if provider == "tencent":
        return "https://console.cloud.tencent.com/apm"
    return None


def trace_state(app: App) -> dict:
    tracing = json.loads(app.tracing) if app.tracing else {}
    return {
        "enabled": bool(tracing.get("enabled")),
        "tracing_provider": tracing.get("tracing_provider"),
        "capture_content": bool(tracing.get("capture_content", False)),
        "capture_agent": bool(tracing.get("capture_agent", True)),
    }


def set_trace(app: App, payload):
    if payload.enabled and payload.tracing_provider:
        _provider(payload.tracing_provider)
        if not TraceAppConfig.objects.filter(app_id=app.id, tracing_provider=payload.tracing_provider).exists():
            raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    app.tracing = json.dumps(
        {
            "enabled": payload.enabled,
            "tracing_provider": payload.tracing_provider if payload.enabled else None,
            "capture_content": payload.capture_content,
            "capture_agent": payload.capture_agent,
        }
    )
    app.save(update_fields=["tracing"])


def _config(app: App, provider: str) -> TraceAppConfig | None:
    return TraceAppConfig.objects.filter(app_id=app.id, tracing_provider=_provider(provider)).first()


def _masked(config: dict) -> dict:
    return {
        key: (value[:6] + "*" * 12 + value[-2:] if key.endswith("key") and value and len(value) > 8 else value)
        for key, value in config.items()
    }


def get_config(app: App, provider: str) -> dict:
    row = _config(app, provider)
    if row is None:
        return {"has_not_configured": True}
    return {
        "tracing_provider": provider,
        "tracing_config": _masked(row.tracing_config or {}),
        "is_active": row.is_active,
        "created_at": None,
        "updated_at": None,
    }


def _verify(provider: str, config: dict) -> dict:
    """Ask the provider whether it accepts the credentials (apps.tracing.verify: the request each provider gets); what
    it told about the project comes back."""
    from apps.tracing.verify import check

    found = check(provider, config)
    if found is None:
        raise ApiError(400, "tracing_config_verification_failed", "The tracing configuration could not be verified.")
    return found


def _stored(provider: str, config: dict, app_route: bool) -> dict:
    """The configuration as an app route saves it: checked, verified, with the provider's project URL (zs)."""
    if not app_route:
        _verify(provider, config)
        return config
    _check_fields(provider, config)
    found = _verify(provider, config)
    return {**config, "project_url": project_url(provider, config, found)}


def create_config(app: App, payload, app_route: bool = False) -> dict:
    provider = _provider(payload.tracing_provider)
    if _config(app, provider) is not None:
        if app_route:  # the app route words it its own way (zs)
            raise ApiError(409, "trace_config_already_exists", "A tracing configuration already exists for this provider.")
        raise ApiError(409, "trace_config_exists", "Tracing configuration already exists.")
    TraceAppConfig.objects.create(app_id=app.id, tracing_provider=provider,
                                  tracing_config=_stored(provider, payload.tracing_config, app_route))
    # "Save & Enable": saved and switched on at once, on an app (zs: the workflow app) as on an agent (web-agent-access)
    if getattr(payload, "activate", False):
        tracing = json.loads(app.tracing) if app.tracing else {}
        app.tracing = json.dumps({**tracing, "enabled": True, "tracing_provider": provider})
        app.save(update_fields=["tracing"])
    return get_config(app, provider) if not app_route else {"result": "success"}


def update_config(app: App, payload, app_route: bool = False) -> dict:
    row = _config(app, payload.tracing_provider)
    if row is None:
        raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    merged = {**(row.tracing_config or {}), **payload.tracing_config}
    row.tracing_config, row.updated_at = _stored(row.tracing_provider, merged, app_route), utcnow()
    row.save(update_fields=["tracing_config", "updated_at"])
    return {"result": "success"} if app_route else get_config(app, row.tracing_provider)


def get_app_config(app: App, provider: str) -> dict:
    """An app's configuration (zs): the secrets left out and named, the defaults and project URL in."""
    row = _config(app, provider)
    if row is None:
        return {"has_not_configured": True}
    config = row.tracing_config or {}
    secrets = SECRETS.get(provider, ())
    shown = {**DEFAULTS.get(provider, {}), **{k: v for k, v in config.items() if k not in secrets}}
    shown.setdefault("project_url", None)

    def stamp(value):
        return str(value.replace(tzinfo=None)) if value is not None else None

    return {"app_id": str(app.id), "configured_secrets": [k for k in secrets if config.get(k)], "created_at": stamp(row.created_at),
            "id": str(row.id), "is_active": row.is_active, "tracing_config": shown, "tracing_provider": provider,
            "updated_at": stamp(row.updated_at or row.created_at)}


def delete_config(app: App, provider: str):
    row = _config(app, provider)
    if row is None:
        raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    row.delete()
    tracing = json.loads(app.tracing) if app.tracing else {}
    if tracing.get("tracing_provider") == provider:  # the app no longer names it (zs: the switch reads back null)
        app.tracing = json.dumps({**tracing, "tracing_provider": None})
        app.save(update_fields=["tracing"])


def run_state(app: App, message_id, source_kind: str = "message") -> dict:
    return {
        "source_kind": source_kind,
        "source_id": str(message_id),
        "status": "not_collected",
        "provider": None,
        "trace_id": None,
        "trace_url": None,
        "span_url": None,
        "project_url": None,
        "span_count": None,
        "attempts": None,
        "error_code": None,
        "accepted_at": None,
        "capture_agent": None,
        "capture_content": None,
        "capabilities": None,
        "config_revision": None,
        "queryable": None,
    }


def retry(app: App, message_id):
    raise ApiError(404, "tracing_run_not_found", "No collected trace is available to retry.")
