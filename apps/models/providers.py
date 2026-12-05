"""Model providers of a workspace: the catalog the plugins declare (through the plugin daemon) joined
with what the workspace configured (credentials, custom models, defaults, preferences).

Provider names are "<plugin id>/<provider>" (langgenius/openrouter/openrouter) [Hợp đồng]. The
catalog of a workspace is cached in Redis per "generation", which every plugin install and
uninstall bumps (services.bump_providers_generation).
"""

import json
from dataclasses import dataclass

from django.conf import settings

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from apps.plugins.entities import credential_schema, i18n2
from core import encryption, kv
from core.errors import ApiError

from . import services
from .models import Provider, ProviderCredential, ProviderModel, ProviderModelCredential, ProviderModelSetting, TenantPreferredModelProvider

MODEL_TYPES = ["llm", "text-embedding", "rerank", "speech2text", "moderation", "tts"]
CATALOG_KEY = "plugin_model_providers:tenant_id:{tenant_id}:generation:{generation}"
HIDDEN = "[__HIDDEN__]"


@dataclass
class Entry:
    plugin_id: str
    plugin_unique_identifier: str
    short: str
    declaration: dict

    @property
    def name(self) -> str:
        return f"{self.plugin_id}/{self.short}"


# ============================================================================ catalog


def catalog(tenant_id) -> list[Entry]:
    tenant_id = str(tenant_id)
    key = CATALOG_KEY.format(tenant_id=tenant_id, generation=services.providers_generation(tenant_id))
    raw = kv.get_json(key) if settings.PLUGIN_MODEL_PROVIDERS_CACHE_ENABLED else None
    if raw is None:
        raw = daemon.request("GET", tenant_id, "management/models", params={"page": 1, "page_size": 256}) or []
        plugin_ids = list(dict.fromkeys(item["plugin_id"] for item in raw))
        if plugin_ids:
            daemon.request("POST", tenant_id, "management/installation/fetch/batch", json_body={"plugin_ids": plugin_ids})
        if settings.PLUGIN_MODEL_PROVIDERS_CACHE_ENABLED:
            kv.set_json(key, raw, settings.PLUGIN_MODEL_PROVIDERS_CACHE_TTL)
    return [Entry(item["plugin_id"], item.get("plugin_unique_identifier", ""), item["provider"], item["declaration"]) for item in raw]


def find(tenant_id, name: str) -> Entry | None:
    return next((e for e in catalog(tenant_id) if e.name == name), None)


def require(tenant_id, name: str, message: str | None = None) -> Entry:
    entry = find(tenant_id, name)
    if entry is None:
        raise ApiError(400, "invalid_param", message or f"Provider {name} does not exist.")
    return entry


# ============================================================================ shaping


def icon_urls(tenant_id, name: str, kind: str, value) -> dict | None:
    if not value:
        return None
    base = f"{settings.CONSOLE_API_URL}/console/api/workspaces/{tenant_id}/model-providers/{name}/{kind}"
    return {"en_US": f"{base}/en_US", "zh_Hans": f"{base}/zh_Hans"}


def _help(value):
    if not value:
        return None
    return {"title": i18n2(value.get("title")), "url": i18n2(value.get("url"))}


def brief(tenant_id, entry: Entry) -> dict:
    d = entry.declaration
    return {
        "tenant_id": str(tenant_id),
        "provider": entry.name,
        "label": i18n2(d.get("label")),
        "icon_small": icon_urls(tenant_id, entry.name, "icon_small", d.get("icon_small")),
        "icon_small_dark": icon_urls(tenant_id, entry.name, "icon_small_dark", d.get("icon_small_dark")),
        "supported_model_types": d.get("supported_model_types") or [],
        "models": [],
        "provider_name": "",
    }


def preferred_type(tenant_id, name: str) -> str:
    """The stored preference applies only while hosted (system) quotas exist; without them it is custom."""
    if not SYSTEM_CONFIGURATION["enabled"]:
        return "custom"
    row = TenantPreferredModelProvider.objects.filter(tenant_id=tenant_id, provider_name=name).first()
    return row.preferred_provider_type if row else "custom"


def custom_provider_row(tenant_id, name: str) -> Provider | None:
    return Provider.objects.filter(tenant_id=tenant_id, provider_name=name, provider_type="custom").first()


def provider_credentials(tenant_id, name: str):
    return ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name=name).order_by("-created_at")


def custom_models(tenant_id, name: str) -> list[dict]:
    """The custom models added to a provider, each with its model credentials and the one in use (the page lists
    them to edit or delete a credential; one in use cannot be deleted)."""
    creds: dict[tuple[str, str], list[ProviderModelCredential]] = {}
    for c in ProviderModelCredential.objects.filter(tenant_id=tenant_id, provider_name=name).order_by("-created_at"):
        creds.setdefault((c.model_name, c.model_type), []).append(c)
    out = []
    for m in ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=name).order_by("created_at"):
        own = creds.get((m.model_name, m.model_type), [])
        current = next((c for c in own if c.id == m.credential_id), None)
        out.append(
            {
                "model": m.model_name,
                "model_type": m.model_type,
                "current_credential_id": str(current.id) if current else None,
                "current_credential_name": current.credential_name if current else None,
                "available_model_credentials": [{"credential_id": str(c.id), "credential_name": c.credential_name} for c in own],
            }
        )
    return out


def custom_configuration(tenant_id, entry: Entry) -> dict:
    row = custom_provider_row(tenant_id, entry.name)
    creds = list(provider_credentials(tenant_id, entry.name))
    current = next((c for c in creds if row and c.id == row.credential_id), None)
    return {
        "status": "active" if current else "no-configure",
        "current_credential_id": str(current.id) if current else None,
        "current_credential_name": current.credential_name if current else None,
        "available_credentials": [{"credential_id": str(c.id), "credential_name": c.credential_name} for c in creds],
        "custom_models": custom_models(tenant_id, entry.name),
        "can_added_models": [],
    }


SYSTEM_CONFIGURATION: dict = {"enabled": False, "current_quota_type": None, "quota_configurations": []}


def provider_response(tenant_id, entry: Entry) -> dict:
    d = entry.declaration
    return {
        "tenant_id": str(tenant_id),
        "provider": entry.name,
        "label": i18n2(d.get("label")),
        "description": i18n2(d.get("description")),
        "icon_small": icon_urls(tenant_id, entry.name, "icon_small", d.get("icon_small")),
        "icon_small_dark": icon_urls(tenant_id, entry.name, "icon_small_dark", d.get("icon_small_dark")),
        "background": d.get("background"),
        "help": _help(d.get("help")),
        "supported_model_types": d.get("supported_model_types") or [],
        "configurate_methods": d.get("configurate_methods") or [],
        "provider_credential_schema": credential_schema(d.get("provider_credential_schema")),
        "model_credential_schema": credential_schema(d.get("model_credential_schema"), model_level=True),
        "preferred_provider_type": preferred_type(tenant_id, entry.name),
        "custom_configuration": custom_configuration(tenant_id, entry),
        "system_configuration": dict(SYSTEM_CONFIGURATION),
    }


# ============================================================================ credentials


def secret_variables(schema: dict | None) -> set[str]:
    return {f["variable"] for f in (schema or {}).get("credential_form_schemas") or [] if f.get("type") == "secret-input"}


def _shown(form: dict, values: dict) -> bool:
    return all(values.get(cond.get("variable")) == cond.get("value") for cond in form.get("show_on") or [])


def shown_values(schema: dict | None, credentials: dict, model_type: str | None = None) -> dict:
    """The values of the form fields shown for these values (show_on), empty ones left out. The console sends every
    field of a model's form, those of other model types and its name and type (`__model_name`, `__model_type`)
    included; a plugin must not see them (an empty `endpoint_model_name` would replace the model's name in its check)
    [measured: a model credential Dify stored from the console holds only the shown fields that have a value].
    Values the form does not declare are kept."""
    forms = (schema or {}).get("credential_form_schemas") or []
    declared = {form.get("variable") for form in forms}
    out = {k: v for k, v in credentials.items() if k not in declared and not k.startswith("__")}
    # a condition looks at the model type and the fields kept so far: a hidden field shows nothing else
    context: dict = {"__model_type": model_type}
    for form in forms:
        variable = form.get("variable")
        if variable in out or not _shown(form, context):
            continue
        value = credentials.get(variable)
        if value is not None and value != "":
            out[variable] = context[variable] = value
    return out


def check_required(schema: dict | None, credentials: dict, model_type: str | None = None) -> None:
    """A required, visible form field must be sent; its default does not stand in for it (zu: a model credential
    updated without context_size answers "Variable context_size is required")."""
    context = {"__model_type": model_type, **credentials}
    for form in (schema or {}).get("credential_form_schemas") or []:
        if form.get("required") and credentials.get(form.get("variable")) in (None, "") and _shown(form, context):
            raise ApiError(400, "invalid_param", f"Variable {form['variable']} is required")


def with_defaults(schema: dict | None, credentials: dict, model_type: str | None = None) -> dict:
    """Fill the defaults of visible form fields the client left out (show_on conditions decide)."""
    out = dict(credentials)
    context = {"__model_type": model_type, **out}
    for form in (schema or {}).get("credential_form_schemas") or []:
        if form.get("variable") in out or form.get("default") in (None, ""):
            continue
        if _shown(form, context):
            out[form["variable"]] = form["default"]
            context[form["variable"]] = form["default"]
    return out


def seal(tenant_id, credentials: dict, secrets_: set[str]) -> str:
    stored = {k: (encryption.encrypt(tenant_id, v) if k in secrets_ and isinstance(v, str) and v else v) for k, v in credentials.items()}
    return json.dumps(stored, ensure_ascii=False)


def unseal(tenant_id, encrypted_config: str, secrets_: set[str]) -> dict:
    data = json.loads(encrypted_config or "{}")
    return {
        k: (encryption.decrypt(tenant_id, v) if k in secrets_ and isinstance(v, str) and v.startswith(encryption.PREFIX) else v)
        for k, v in data.items()
    }


def obfuscated(credentials: dict, secrets_: set[str]) -> dict:
    return {k: (encryption.obfuscate(v) if k in secrets_ and isinstance(v, str) else v) for k, v in credentials.items()}


def restore_hidden(new: dict, original: dict, secrets_: set[str]) -> dict:
    """A secret sent back as the hidden marker (or as its obfuscated form) keeps its stored value."""
    out = dict(new)
    for key in secrets_:
        value = out.get(key)
        if key in original and (value == HIDDEN or (isinstance(value, str) and value == encryption.obfuscate(original[key]))):
            out[key] = original[key]
    return out


def plugin_error_text(exc: DaemonError) -> str:
    """The text a plugin raised (the daemon wraps it in PluginInvokeError as a JSON string)."""
    message = exc.message
    for _ in range(2):
        try:
            inner = json.loads(message)
        except (TypeError, ValueError):
            break
        if not isinstance(inner, dict) or "message" not in inner:
            break
        message = inner["message"]
    return message


def _dispatch(tenant_id, entry: Entry, path: str, data: dict) -> dict:
    chunks = daemon.stream_all(
        str(tenant_id),
        f"dispatch/{path}",
        {"data": data},
        plugin_id=entry.plugin_id,
        plugin_unique_identifier=entry.plugin_unique_identifier,
    )
    return chunks[-1] if chunks else {}


def validate_provider(tenant_id, entry: Entry, credentials: dict) -> dict:
    """Ask the plugin to validate provider credentials, the form's defaults filled in (zw: the OpenAI plugin's
    api_protocol "responses" and enable_request_metadata "disabled"); returns them as the plugin completed them."""
    credentials = with_defaults(entry.declaration.get("provider_credential_schema"), credentials)
    result = _dispatch(tenant_id, entry, "model/validate_provider_credentials", {"provider": entry.short, "credentials": credentials})
    return result.get("credentials") or credentials


def validate_model(tenant_id, entry: Entry, model: str, model_type: str, credentials: dict) -> dict:
    result = _dispatch(
        tenant_id,
        entry,
        "model/validate_model_credentials",
        {"provider": entry.short, "model": model, "model_type": model_type, "credentials": credentials},
    )
    return result.get("credentials") or credentials


# ============================================================================ models


def model_settings(tenant_id, name: str) -> dict:
    rows = ProviderModelSetting.objects.filter(tenant_id=tenant_id, provider_name=name)
    return {(r.model_name, r.model_type): r for r in rows}


def model_status(enabled: bool, configured: bool) -> str:
    if not enabled:
        return "disabled"
    return "active" if configured else "no-configure"


def _model_entity(tenant_id, entry: Entry, model: dict, fetch_from: str, status: str, setting, provider: dict | None = None) -> dict:
    return {
        "model": model["model"],
        "label": i18n2(model.get("label") or {"en_US": model["model"]}),
        "model_type": model["model_type"],
        "features": model.get("features"),
        "fetch_from": fetch_from,
        "model_properties": model.get("model_properties") or {},
        "deprecated": model.get("deprecated", False),
        "status": status,
        "load_balancing_enabled": bool(setting and setting.load_balancing_enabled),
        "has_invalid_load_balancing_configs": False,
        "provider": provider or brief(tenant_id, entry),
    }


def _type_order(entry: Entry):
    types = entry.declaration.get("supported_model_types") or []
    return lambda model_type: types.index(model_type) if model_type in types else len(types)


def _position(entry: Entry, model: dict) -> int:
    # Looked up under the model type value ("text-embedding"); a plugin keying its list as
    # "text_embedding" keeps its declaration order for that type, as in Dify.
    position = (entry.declaration.get("position") or {}).get(model.get("model_type", "")) or []
    return position.index(model["model"]) if model.get("model") in position else len(position)


def models_of(tenant_id, entry: Entry, model_type: str | None = None) -> list[dict]:
    """Models of a provider as the console lists them, by model type and then the plugin's position order
    [Hợp đồng: measured on Dify, workspace A's OpenRouter: a custom model whose name the position list holds comes
    right after the predefined model of that name, a model the list lacks comes after those it holds, predefined
    before custom; a provider with custom models only keeps their creation order]."""
    from . import runtime

    settings_ = model_settings(tenant_id, entry.name)
    provider_row = custom_provider_row(tenant_id, entry.name)
    configured = bool(
        provider_row and provider_row.credential_id and ProviderCredential.objects.filter(id=provider_row.credential_id).exists()
    )
    order = _type_order(entry)
    provider = brief(tenant_id, entry)
    secrets_ = secret_variables(entry.declaration.get("model_credential_schema"))
    listed = []  # (sort key, model entity)
    rows = ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=entry.name).order_by("created_at")
    for index, row in enumerate(rows):
        if model_type and row.model_type != model_type:
            continue
        cred = ProviderModelCredential.objects.filter(id=row.credential_id).first() if row.credential_id else None
        setting = settings_.get((row.model_name, row.model_type))
        enabled = setting.enabled if setting else True
        schema = None
        if cred:
            creds = unseal(tenant_id, cred.encrypted_config, secrets_)
            schema = runtime.model_schema(tenant_id, entry, row.model_name, row.model_type, creds)
        model = schema or {"model": row.model_name, "model_type": row.model_type, "features": None, "model_properties": {}}
        model = {**model, "model": row.model_name, "model_type": row.model_type}
        key = (order(row.model_type), _position(entry, {"model": row.model_name, "model_type": row.model_type}), 1, index)
        listed.append((key, _model_entity(tenant_id, entry, model, "customizable-model", model_status(enabled, bool(cred)), setting,
                                          provider)))
    declared = entry.declaration.get("models") or []
    for index, model in enumerate(declared):
        if model_type and model.get("model_type") != model_type:
            continue
        setting = settings_.get((model["model"], model["model_type"]))
        enabled = setting.enabled if setting else True
        key = (order(model.get("model_type")), _position(entry, model), 0, index)
        listed.append((key, _model_entity(tenant_id, entry, model, "predefined-model", model_status(enabled, configured), setting,
                                          provider)))
    return [entity for _key, entity in sorted(listed, key=lambda item: item[0])]


def find_model(tenant_id, entry: Entry, model: str, model_type: str) -> dict | None:
    return next((m for m in models_of(tenant_id, entry, model_type) if m["model"] == model), None)
