"""Model runtime through the plugin daemon: model schemas and invocations (llm, text-embedding,
rerank, tts, speech2text, moderation) with the workspace's credentials [Hợp đồng]."""

import hashlib
import json

from django.conf import settings

from apps.plugins.entities import i18n2
from core import kv
from core.errors import ApiError

from . import providers as P
from .models import ProviderCredential, ProviderModel, ProviderModelCredential

SCHEMA_KEY = "{tenant_id}:{provider}:{model_type}:{model}:schema:{digest}"
RULE_KEYS = ("name", "use_template", "label", "type", "help", "required", "default", "min", "max", "precision", "options")


def parameter_rule(src: dict) -> dict:
    out = {key: src.get(key) for key in RULE_KEYS}
    out["label"], out["help"] = i18n2(src.get("label")), i18n2(src.get("help"))
    out["required"] = src.get("required", False)
    out["options"] = src.get("options") or []
    for key in ("min", "max"):
        value = out[key]
        if value is not None:
            out[key] = float(value)
    return out


def credentials_for(tenant_id, entry: P.Entry, model: str, model_type: str) -> dict | None:
    """The credentials a call to this model uses: its own model credential, else the provider's."""
    row = ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=entry.name, model_name=model, model_type=model_type).first()
    if row and row.credential_id:
        cred = ProviderModelCredential.objects.filter(id=row.credential_id).first()
        if cred:
            return P.unseal(tenant_id, cred.encrypted_config, P.secret_variables(entry.declaration.get("model_credential_schema")))
    provider_row = P.custom_provider_row(tenant_id, entry.name)
    if provider_row and provider_row.credential_id:
        provider_cred = ProviderCredential.objects.filter(id=provider_row.credential_id).first()
        if provider_cred:
            schema = entry.declaration.get("provider_credential_schema")
            return P.unseal(tenant_id, provider_cred.encrypted_config, P.secret_variables(schema))
    return None


def model_schema(tenant_id, entry: P.Entry, model: str, model_type: str, credentials: dict) -> dict | None:
    digest = hashlib.md5(json.dumps(credentials, sort_keys=True).encode()).hexdigest()
    key = SCHEMA_KEY.format(tenant_id=tenant_id, provider=entry.name, model_type=model_type, model=model, digest=digest)
    cached = kv.get_json(key)
    if cached is not None:
        return cached or None
    result = P._dispatch(
        tenant_id, entry, "model/schema", {"provider": entry.short, "model": model, "model_type": model_type, "credentials": credentials}
    )
    schema = result.get("model_schema") if isinstance(result, dict) else None
    kv.set_json(key, schema or {}, settings.PLUGIN_MODEL_SCHEMA_CACHE_TTL)
    return schema


def parameter_rules(tenant_id, entry: P.Entry, model: str) -> list[dict]:
    """Parameter rules of an LLM as the plugin's model schema gives them (with the model's credentials)."""
    credentials = credentials_for(tenant_id, entry, model, "llm")
    if credentials is None:
        raise ApiError(400, "invalid_param", f"Model {model} is disabled.")
    schema = model_schema(tenant_id, entry, model, "llm", credentials)
    if not schema:
        raise ApiError(400, "invalid_param", f"Model {model} not found.")
    return [parameter_rule(r) for r in schema.get("parameter_rules") or []]
