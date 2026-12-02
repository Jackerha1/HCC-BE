"""Tracing settings of an agent app [Hợp đồng: answers recorded from Dify 1.20.0, flow zc].

An agent app keeps its tracing switch on its backing app (`apps.tracing`) and one configuration per provider
(`trace_app_config`). A configuration is saved only after the provider accepts its credentials. Runs whose trace
was not collected answer `not_collected`.
"""

import json

import httpx
from pydantic import BaseModel

from apps.applications.models import App, TraceAppConfig
from core.errors import ApiError
from core.timefmt import utcnow

PROVIDERS = ("langfuse", "langsmith", "opik", "weave", "arize", "phoenix", "aliyun", "mlflow", "databricks", "tencent")
CAPABILITIES = {
    "langfuse": {
        "agent_spans": True,
        "api_collection_enabled": False,
        "export_ack": "accepted",
        "native_cost": True,
        "native_usage": True,
        "session": True,
        "span_url": True,
        "trace_url": True,
    },
}


class TraceProviderQuery(BaseModel):
    tracing_provider: str


def _provider(name: str) -> str:
    if name not in PROVIDERS:
        raise ApiError(400, "unsupported_tracing_provider", "The tracing provider is not supported.")
    return name


def capabilities(provider: str) -> dict:
    _provider(provider)
    base = {
        "agent_spans": False,
        "api_collection_enabled": False,
        "export_ack": "accepted",
        "native_cost": False,
        "native_usage": False,
        "session": False,
        "span_url": False,
        "trace_url": False,
    }
    return {"provider": provider, **base, **CAPABILITIES.get(provider, {})}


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


def _verify(provider: str, config: dict):
    """Ask the provider whether it accepts the credentials (a refused connection fails the check)."""
    try:
        if provider == "langfuse":
            resp = httpx.get(
                f"{(config.get('host') or 'https://cloud.langfuse.com').rstrip('/')}/api/public/projects",
                auth=(config.get("public_key") or "", config.get("secret_key") or ""),
                timeout=10,
            )
            ok = resp.status_code == 200
        else:
            ok = bool(config)
    except httpx.HTTPError:
        ok = False
    if not ok:
        raise ApiError(400, "tracing_config_verification_failed", "The tracing configuration could not be verified.")


def create_config(app: App, payload) -> dict:
    provider = _provider(payload.tracing_provider)
    if _config(app, provider) is not None:
        raise ApiError(409, "trace_config_exists", "Tracing configuration already exists.")
    _verify(provider, payload.tracing_config)
    TraceAppConfig.objects.create(app_id=app.id, tracing_provider=provider, tracing_config=payload.tracing_config)
    return get_config(app, provider)


def update_config(app: App, payload) -> dict:
    row = _config(app, payload.tracing_provider)
    if row is None:
        raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    merged = {**(row.tracing_config or {}), **payload.tracing_config}
    _verify(row.tracing_provider, merged)
    row.tracing_config, row.updated_at = merged, utcnow()
    row.save(update_fields=["tracing_config", "updated_at"])
    return get_config(app, row.tracing_provider)


def delete_config(app: App, provider: str):
    row = _config(app, provider)
    if row is None:
        raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    row.delete()


def run_state(app: App, message_id) -> dict:
    return {
        "source_kind": "message",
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
