"""Console model-provider routes: providers, provider and model credentials, custom models,
enable/disable, load balancing, default models and model lists by type [Hợp đồng]."""

import mimetypes
import uuid
from enum import StrEnum
from typing import Literal

from django.db import transaction
from django.http import HttpResponse
from pydantic import BaseModel, Field

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core.errors import ApiError, forbidden, unauthorized
from core.http import console, no_content, ok
from core.payload import body, json_body, query, query_dict, validate

from . import providers as P
from .models import (
    LoadBalancingModelConfig,
    Provider,
    ProviderCredential,
    ProviderModel,
    ProviderModelCredential,
    ProviderModelSetting,
    TenantDefaultModel,
    TenantPreferredModelProvider,
)


class ModelType(StrEnum):
    LLM = "llm"
    TEXT_EMBEDDING = "text-embedding"
    RERANK = "rerank"
    SPEECH2TEXT = "speech2text"
    MODERATION = "moderation"
    TTS = "tts"


def _tid(ctx) -> str:
    return str(ctx.tenant.id)


def _admin(ctx):
    if not ctx.is_admin_or_owner:
        raise forbidden()


# ============================================================================ provider lists


class ProviderListQuery(BaseModel):
    model_type: ModelType | None = None


@console
def provider_list(request, ctx):
    q = query(request, ProviderListQuery)
    rows = []
    for entry in P.catalog(_tid(ctx)):
        if q.model_type and q.model_type.value not in (entry.declaration.get("supported_model_types") or []):
            continue
        rows.append(P.provider_response(_tid(ctx), entry))
    return ok({"data": rows})


@console
def provider_summary(request, ctx):
    tenant_id = _tid(ctx)
    bindings = {b["plugin_id"] + "/" + b["provider"]: b for b in daemon.request("GET", tenant_id, "management/models/bindings") or []}
    rows, plugins = [], {}
    for entry in P.catalog(tenant_id):
        if entry.name not in bindings:
            continue
        d = entry.declaration
        full = P.custom_configuration(tenant_id, entry)
        has_models = ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=entry.name).exists()
        plugins[entry.plugin_id] = {k: v for k, v in bindings[entry.name].items() if k not in ("provider", "verified")}
        rows.append(
            {
                "provider": entry.name,
                "plugin_id": entry.plugin_id,
                "label": P.i18n2(d.get("label")),
                "description": P.i18n2(d.get("description")),
                "icon_small": P.icon_urls(tenant_id, entry.name, "icon_small", d.get("icon_small")),
                "icon_small_dark": P.icon_urls(tenant_id, entry.name, "icon_small_dark", d.get("icon_small_dark")),
                "supported_model_types": d.get("supported_model_types") or [],
                "configurate_methods": d.get("configurate_methods") or [],
                "preferred_provider_type": P.preferred_type(tenant_id, entry.name),
                "is_configured": full["status"] == "active" or has_models,
                "custom_configuration": {
                    "status": full["status"],
                    "current_credential_id": full["current_credential_id"],
                    "current_credential_name": full["current_credential_name"],
                    "available_credentials": full["available_credentials"],
                    "current_credential_usable": full["status"] == "active",
                    "has_custom_models": has_models,
                },
                "system_configuration": {"enabled": False},
            }
        )
    return ok({"data": rows, "plugins": plugins})


@console
def credits(request, ctx):
    return ok(
        {
            "pool_type": None,
            "quota_limit": None,
            "quota_used": None,
            "remaining_credits": None,
            "is_unlimited": False,
            "is_exhausted": True,
            "exhausted_at": None,
            "next_credit_reset_date": None,
        }
    )


class ModelProviderIconPath(BaseModel):
    """The icon route's path, checked as Dify checks it (zw: "current" as the workspace and an unknown icon type answer
    pydantic's two errors)."""

    tenant_id: uuid.UUID
    provider: str
    icon_type: Literal["icon_small", "icon_small_dark"]
    lang: str


def provider_icon(request, tenant_id, provider, icon_type, lang):
    from core.payload import validate

    validate(ModelProviderIconPath, {"tenant_id": tenant_id, "provider": provider, "icon_type": icon_type, "lang": lang},
             style="pydantic")
    entry = P.find(str(tenant_id), provider)
    if entry is None:
        raise ApiError(400, "invalid_param", f"Invalid provider: {provider}")
    value = entry.declaration.get(icon_type) or {}
    filename = value.get(lang.replace("-", "_")) or value.get("en_US")
    if not filename:
        raise ApiError(400, "invalid_param", f"Provider {provider} does not have {icon_type} icon")
    resp = daemon.raw("GET", str(tenant_id), f"asset/{filename}")
    mime = mimetypes.guess_type(filename)[0] or "image/png"
    return HttpResponse(resp.content, content_type=mime)


@console
def checkout_url(request, ctx, provider):
    raise ApiError(400, "invalid_param", f"provider name {provider} is invalid")


# ============================================================================ provider credentials


def _entry(ctx, provider) -> P.Entry:
    return P.require(_tid(ctx), provider)


def _provider_secrets(entry) -> set[str]:
    return P.secret_variables(entry.declaration.get("provider_credential_schema"))


def _require_provider_schema(entry):
    if not entry.declaration.get("provider_credential_schema"):
        raise ApiError(400, "invalid_param", f"Provider {entry.name} does not have provider_credential_schema")


class CredentialQuery(BaseModel):
    credential_id: str | None = None


@console
def provider_credentials_get(request, ctx, provider):
    entry = _entry(ctx, provider)
    q = query(request, CredentialQuery)
    tenant_id = _tid(ctx)
    if q.credential_id:
        cred = ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, id=q.credential_id).first()
        if cred is None:
            raise ApiError(400, "invalid_param", f"Credential with id {q.credential_id} not found.")
    else:
        row = P.custom_provider_row(tenant_id, entry.name)
        cred = ProviderCredential.objects.filter(id=row.credential_id).first() if row and row.credential_id else None
    if cred is None:
        return ok({"credentials": {}})
    secrets_ = _provider_secrets(entry)
    return ok({"credentials": P.obfuscated(P.unseal(tenant_id, cred.encrypted_config, secrets_), secrets_)})


class ValidatePayload(BaseModel):
    credentials: dict


def _validation_result(func):
    try:
        func()
    except DaemonError as exc:
        return ok({"result": "error", "error": P.plugin_error_text(exc)})
    except ApiError as exc:
        return ok({"result": "error", "error": exc.message})
    return ok({"result": "success", "error": None})


@console
def provider_credentials_validate(request, ctx, provider):
    entry = _entry(ctx, provider)
    payload = body(request, ValidatePayload)
    _require_provider_schema(entry)
    return _validation_result(lambda: P.validate_provider(_tid(ctx), entry, payload.credentials))


def _checked_provider(ctx, entry, credentials: dict) -> dict:
    try:
        return P.validate_provider(_tid(ctx), entry, credentials)
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", P.plugin_error_text(exc)) from exc


class CreatePayload(BaseModel):
    credentials: dict
    name: str | None = None


@console
def provider_credentials_create(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, CreatePayload)
    tenant_id = _tid(ctx)
    name = payload.name or _next_name(ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name))
    if ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, credential_name=name).exists():
        raise ApiError(400, "invalid_param", f"Credential with name '{name}' already exists.")
    credentials = _checked_provider(ctx, entry, payload.credentials)
    with transaction.atomic():
        cred = ProviderCredential.objects.create(
            tenant_id=tenant_id,
            provider_name=entry.name,
            credential_name=name,
            user_id=ctx.account.id,
            encrypted_config=P.seal(tenant_id, credentials, _provider_secrets(entry)),
        )
        row = P.custom_provider_row(tenant_id, entry.name)
        if row is None:
            Provider.objects.create(
                tenant_id=tenant_id, provider_name=entry.name, provider_type="custom", is_valid=True, credential_id=cred.id
            )
        elif not row.credential_id or not ProviderCredential.objects.filter(id=row.credential_id).exists():
            row.credential_id, row.is_valid = cred.id, True
            row.save(update_fields=["credential_id", "is_valid", "updated_at"])
    return ok({"result": "success"}, status=201)


def _next_name(qs) -> str:
    return f"API KEY {qs.count() + 1}"


class UpdatePayload(BaseModel):
    credential_id: str
    credentials: dict
    name: str | None = None


@console
def provider_credentials_update(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, UpdatePayload)
    tenant_id = _tid(ctx)
    cred = ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, id=payload.credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    if (
        payload.name
        and ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, credential_name=payload.name)
        .exclude(id=cred.id)
        .exists()
    ):
        raise ApiError(400, "invalid_param", f"Credential with name '{payload.name}' already exists.")
    secrets_ = _provider_secrets(entry)
    merged = P.restore_hidden(payload.credentials, P.unseal(tenant_id, cred.encrypted_config, secrets_), secrets_)
    credentials = _checked_provider(ctx, entry, merged)
    cred.encrypted_config = P.seal(tenant_id, credentials, secrets_)
    if payload.name:
        cred.credential_name = payload.name
    cred.save()
    return ok({"result": "success"})


class CredentialIdPayload(BaseModel):
    credential_id: str


@console
def provider_credentials_delete(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, CredentialIdPayload)
    tenant_id = _tid(ctx)
    cred = ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, id=payload.credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    with transaction.atomic():
        cred.delete()
        row = P.custom_provider_row(tenant_id, entry.name)
        if row and row.credential_id == cred.id:
            remaining = P.provider_credentials(tenant_id, entry.name).first()
            if remaining is None:
                row.delete()
            else:
                row.credential_id = remaining.id
                row.save(update_fields=["credential_id", "updated_at"])
    return no_content()


@console
def provider_credentials_switch(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, CredentialIdPayload)
    tenant_id = _tid(ctx)
    cred = ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=entry.name, id=payload.credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    row = P.custom_provider_row(tenant_id, entry.name)
    if row is None:
        Provider.objects.create(tenant_id=tenant_id, provider_name=entry.name, provider_type="custom", is_valid=True, credential_id=cred.id)
    else:
        row.credential_id, row.is_valid = cred.id, True
        row.save(update_fields=["credential_id", "is_valid", "updated_at"])
    return ok({"result": "success"})


class PreferredPayload(BaseModel):
    preferred_provider_type: Literal["system", "custom"]


@console
def preferred_provider_type(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, PreferredPayload)
    TenantPreferredModelProvider.objects.update_or_create(
        tenant_id=ctx.tenant.id, provider_name=entry.name, defaults={"preferred_provider_type": payload.preferred_provider_type}
    )
    return ok({"result": "success"})


# ============================================================================ models and model credentials


def _model_schema(entry):
    return entry.declaration.get("model_credential_schema")


def _model_secrets(entry) -> set[str]:
    return P.secret_variables(_model_schema(entry))


@console
def model_list(request, ctx, provider):
    # a provider that is not installed has no models (Dify answers an empty list, flow zl)
    entry = P.find(_tid(ctx), provider)
    return ok({"data": P.models_of(_tid(ctx), entry) if entry else []})


class ModelRef(BaseModel):
    model: str
    model_type: ModelType


class ModelCredentialQuery(BaseModel):
    model: str
    model_type: ModelType
    config_from: str | None = None
    credential_id: str | None = None


def _model_credentials(tenant_id, entry, model: str, model_type: str):
    return ProviderModelCredential.objects.filter(
        tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type
    ).order_by("-created_at")


def _provider_model(tenant_id, entry, model: str, model_type: str) -> ProviderModel | None:
    return ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type).first()


@console
def model_credentials_get(request, ctx, provider):
    entry = _entry(ctx, provider)
    q = query(request, ModelCredentialQuery)
    tenant_id = _tid(ctx)
    creds = list(_model_credentials(tenant_id, entry, q.model, q.model_type.value))
    row = _provider_model(tenant_id, entry, q.model, q.model_type.value)
    if q.credential_id:
        current = next((c for c in creds if str(c.id) == q.credential_id), None)
    else:
        current = next((c for c in creds if row and c.id == row.credential_id), None)
    if current is None:
        raise ApiError(500, "unknown", "Internal Server Error")
    secrets_ = _model_secrets(entry)
    return ok(
        {
            "credentials": P.obfuscated(P.unseal(tenant_id, current.encrypted_config, secrets_), secrets_),
            "current_credential_id": str(current.id),
            "current_credential_name": current.credential_name,
            "load_balancing": {"enabled": False, "configs": []},
            "available_credentials": [{"credential_id": str(c.id), "credential_name": c.credential_name} for c in creds],
        }
    )


class ModelValidatePayload(BaseModel):
    model: str
    model_type: ModelType
    credentials: dict


def _checked_model(ctx, entry, model: str, model_type: str, credentials: dict) -> dict:
    credentials = P.shown_values(_model_schema(entry), credentials, model_type)
    P.check_required(_model_schema(entry), credentials, model_type)
    filled = P.with_defaults(_model_schema(entry), credentials, model_type)
    return P.validate_model(_tid(ctx), entry, model, model_type, filled)


@console
def model_credentials_validate(request, ctx, provider):
    entry = _entry(ctx, provider)
    payload = body(request, ModelValidatePayload)
    return _validation_result(lambda: _checked_model(ctx, entry, payload.model, payload.model_type.value, payload.credentials))


class ModelCreatePayload(BaseModel):
    model: str
    model_type: ModelType
    credentials: dict
    name: str | None = None


@console
def model_credentials_create(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, ModelCreatePayload)
    tenant_id, model, model_type = _tid(ctx), payload.model, payload.model_type.value
    existing = _model_credentials(tenant_id, entry, model, model_type)
    name = payload.name or _next_name(existing)
    if existing.filter(credential_name=name).exists():
        raise ApiError(400, "invalid_param", f"Model credential with name '{name}' already exists for {model}.")
    try:
        credentials = _checked_model(ctx, entry, model, model_type, payload.credentials)
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", P.plugin_error_text(exc)) from exc
    with transaction.atomic():
        cred = ProviderModelCredential.objects.create(
            tenant_id=tenant_id,
            provider_name=entry.name,
            model_name=model,
            model_type=model_type,
            credential_name=name,
            encrypted_config=P.seal(tenant_id, credentials, _model_secrets(entry)),
        )
        row = _provider_model(tenant_id, entry, model, model_type)
        if row is None:
            ProviderModel.objects.create(
                tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type, is_valid=True, credential_id=cred.id
            )
        elif not row.credential_id:
            row.credential_id, row.is_valid = cred.id, True
            row.save(update_fields=["credential_id", "is_valid", "updated_at"])
    return ok({"result": "success"}, status=201)


class ModelUpdatePayload(BaseModel):
    model: str
    model_type: ModelType
    credential_id: str
    credentials: dict
    name: str | None = None


@console
def model_credentials_update(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, ModelUpdatePayload)
    tenant_id, model, model_type = _tid(ctx), payload.model, payload.model_type.value
    cred = _model_credentials(tenant_id, entry, model, model_type).filter(id=payload.credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    secrets_ = _model_secrets(entry)
    merged = P.restore_hidden(payload.credentials, P.unseal(tenant_id, cred.encrypted_config, secrets_), secrets_)
    try:
        credentials = _checked_model(ctx, entry, model, model_type, merged)
    except DaemonError as exc:
        raise ApiError(400, "invalid_param", P.plugin_error_text(exc)) from exc
    cred.encrypted_config = P.seal(tenant_id, credentials, secrets_)
    if payload.name:
        cred.credential_name = payload.name
    cred.save()
    return ok({"result": "success"})


class ModelCredentialIdPayload(BaseModel):
    model: str
    model_type: ModelType
    credential_id: str


def _body_or_query[M: BaseModel](request, model: type[M]) -> M:
    """A DELETE names its target in the JSON body (API clients) or in the query string (the console page)."""
    data = json_body(request)
    return validate(model, data if isinstance(data, dict) and data else query_dict(request), part="payload")


@console
def model_credentials_delete(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = _body_or_query(request, ModelCredentialIdPayload)
    tenant_id, model, model_type = _tid(ctx), payload.model, payload.model_type.value
    cred = _model_credentials(tenant_id, entry, model, model_type).filter(id=payload.credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    with transaction.atomic():
        cred.delete()
        row = _provider_model(tenant_id, entry, model, model_type)
        if row and row.credential_id == cred.id:
            remaining = _model_credentials(tenant_id, entry, model, model_type).first()
            if remaining is None:
                row.delete()
            else:
                row.credential_id = remaining.id
                row.save(update_fields=["credential_id", "updated_at"])
    return no_content()


@console
def model_credentials_switch(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, ModelCredentialIdPayload)
    tenant_id, model, model_type = _tid(ctx), payload.model, payload.model_type.value
    _use_model_credential(tenant_id, entry, model, model_type, payload.credential_id)
    return ok({"result": "success"})


def _use_model_credential(tenant_id, entry, model: str, model_type: str, credential_id: str) -> None:
    cred = _model_credentials(tenant_id, entry, model, model_type).filter(id=credential_id).first()
    if cred is None:
        raise ApiError(400, "invalid_param", "Credential record not found.")
    row = _provider_model(tenant_id, entry, model, model_type)
    if row is None:
        ProviderModel.objects.create(
            tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type, is_valid=True, credential_id=cred.id
        )
    else:
        row.credential_id = cred.id
        row.save(update_fields=["credential_id", "updated_at"])


@console
def model_delete(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = _body_or_query(request, ModelRef)
    tenant_id = _tid(ctx)
    ProviderModel.objects.filter(
        tenant_id=tenant_id, provider_name=entry.name, model_name=payload.model, model_type=payload.model_type.value
    ).delete()
    return no_content()


def _set_enabled(request, ctx, provider, enabled: bool):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, ModelRef)
    setting, _ = ProviderModelSetting.objects.get_or_create(
        tenant_id=ctx.tenant.id, provider_name=entry.name, model_name=payload.model, model_type=payload.model_type.value
    )
    setting.enabled = enabled
    setting.save(update_fields=["enabled", "updated_at"])
    return ok({"result": "success"})


@console
def model_enable(request, ctx, provider):
    return _set_enabled(request, ctx, provider, True)


@console
def model_disable(request, ctx, provider):
    return _set_enabled(request, ctx, provider, False)


class LoadBalancingConfig(BaseModel):
    name: str
    credentials: dict = Field(default_factory=dict)
    enabled: bool = True
    id: str | None = None
    credential_id: str | None = None


class LoadBalancing(BaseModel):
    enabled: bool = False
    configs: list[LoadBalancingConfig] = Field(default_factory=list)


class ModelSavePayload(BaseModel):
    model: str
    model_type: ModelType
    load_balancing: LoadBalancing | None = None
    config_from: str | None = None
    credential_id: str | None = None


@console
def model_save(request, ctx, provider):
    _admin(ctx)
    entry = _entry(ctx, provider)
    payload = body(request, ModelSavePayload)
    tenant_id, model, model_type = _tid(ctx), payload.model, payload.model_type.value
    # a custom model's settings name the credential it uses
    if payload.config_from == "custom-model" and payload.credential_id:
        _use_model_credential(tenant_id, entry, model, model_type, payload.credential_id)
    if payload.load_balancing is not None:
        # A new config may not use the reserved name of the model's own credential ("__inherit__").
        if any(c.name == "__inherit__" and not c.id for c in payload.load_balancing.configs) or not all(
            c.name for c in payload.load_balancing.configs
        ):
            raise ApiError(400, "invalid_param", "Invalid load balancing config name")
        setting, _ = ProviderModelSetting.objects.get_or_create(
            tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type
        )
        setting.load_balancing_enabled = payload.load_balancing.enabled
        setting.save(update_fields=["load_balancing_enabled", "updated_at"])
        LoadBalancingModelConfig.objects.filter(
            tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type
        ).delete()
        for config in payload.load_balancing.configs:
            LoadBalancingModelConfig.objects.create(
                tenant_id=tenant_id,
                provider_name=entry.name,
                model_name=model,
                model_type=model_type,
                name=config.name,
                enabled=config.enabled,
                encrypted_config=P.seal(tenant_id, config.credentials, _model_secrets(entry)) if config.credentials else None,
            )
    return ok({"result": "success"})


@console
def lb_credentials_validate(request, ctx, provider, config_id=None):
    entry = _entry(ctx, provider)
    payload = body(request, ModelValidatePayload)
    if (
        config_id is not None
        and not LoadBalancingModelConfig.objects.filter(
            tenant_id=ctx.tenant.id, provider_name=entry.name, id=_uuid_or_none(config_id)
        ).exists()
    ):
        raise ApiError(400, "invalid_param", f"Load balancing config {config_id} does not exist.")
    resp = _validation_result(lambda: _checked_model(ctx, entry, payload.model, payload.model_type.value, payload.credentials))
    import json as _json

    data = _json.loads(resp.content)
    return ok({k: v for k, v in data.items() if not (k == "error" and v is None)})


def _uuid_or_none(value):
    import uuid

    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class ParameterRulesQuery(BaseModel):
    model: str


@console
def parameter_rules(request, ctx, provider):
    entry = _entry(ctx, provider)
    q = query(request, ParameterRulesQuery)
    from . import runtime

    return ok({"data": runtime.parameter_rules(_tid(ctx), entry, q.model)})


# ============================================================================ default models and model types


class DefaultModelQuery(BaseModel):
    model_type: ModelType


def default_model_data(tenant_id, model_type: str) -> dict | None:
    row = TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type=model_type).first()
    if row is None:
        return None
    entry = P.find(tenant_id, row.provider_name)
    if entry is None:
        return None
    return {"model": row.model_name, "model_type": row.model_type, "provider": {**P.brief(tenant_id, entry), "icon_small_dark": None}}


@console
def default_model_get(request, ctx):
    q = query(request, DefaultModelQuery)
    return ok({"data": default_model_data(_tid(ctx), q.model_type.value)})


class DefaultModelSetting(BaseModel):
    model_type: ModelType
    provider: str | None = None
    model: str | None = None


class DefaultModelPayload(BaseModel):
    model_settings: list[DefaultModelSetting]


@console
def default_model_set(request, ctx):
    _admin(ctx)
    payload = body(request, DefaultModelPayload)
    tenant_id = _tid(ctx)
    rows = []
    for setting in payload.model_settings:
        if not setting.provider or not setting.model:
            continue
        entry = P.find(tenant_id, setting.provider)
        if entry is None or P.find_model(tenant_id, entry, setting.model, setting.model_type.value) is None:
            raise ApiError(400, "invalid_param", f"Model {setting.model} does not exist.")
        rows.append(setting)
    with transaction.atomic():
        TenantDefaultModel.objects.filter(tenant_id=tenant_id).delete()
        for setting in rows:
            TenantDefaultModel.objects.create(
                tenant_id=tenant_id, provider_name=setting.provider, model_name=setting.model, model_type=setting.model_type.value
            )
    return ok({"result": "success"})


def models_by_type(tenant_id, model_type: str) -> list[dict]:
    try:
        ModelType(model_type)
    except ValueError as exc:
        raise ApiError(400, "invalid_param", f"'{model_type}' is not a valid ModelType") from exc
    out = []
    for entry in P.catalog(tenant_id):
        if model_type not in (entry.declaration.get("supported_model_types") or []):
            continue
        models = [m for m in P.models_of(tenant_id, entry, model_type) if m["status"] in ("active", "disabled")]
        if not any(m["status"] == "active" for m in models):
            continue
        d = entry.declaration
        out.append(
            {
                "tenant_id": tenant_id,
                "provider": entry.name,
                "label": P.i18n2(d.get("label")),
                "icon_small": P.icon_urls(tenant_id, entry.name, "icon_small", d.get("icon_small")),
                "icon_small_dark": P.icon_urls(tenant_id, entry.name, "icon_small_dark", d.get("icon_small_dark")),
                "status": "active",
                "models": [{k: v for k, v in m.items() if k != "provider"} for m in models],
            }
        )
    return out


@console
def model_types(request, ctx, model_type):
    return ok({"data": models_by_type(_tid(ctx), model_type)})


def service_model_types(request, model_type):
    """GET /v1/workspaces/current/models/model-types/<type> with a knowledge API key."""
    from apps.workspaces.models import ApiToken

    header = request.META.get("HTTP_AUTHORIZATION", "")
    if not header.startswith("Bearer "):
        raise unauthorized("Authorization header must be provided and start with 'Bearer'")
    token = ApiToken.objects.filter(token=header[7:], type="dataset").first()
    if token is None:
        raise unauthorized("Access token is invalid")
    return ok({"data": models_by_type(str(token.tenant_id), model_type)})
