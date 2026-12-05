"""An agent's configuration ("soul") and the job of a workflow agent node, as stored and answered [Hợp đồng].

A soul is validated against the composer's payload model and written back with every default filled in, so a
saved soul reads back in full (a model selection gains `credential_ref` and empty `model_settings`). A new roster
agent starts from the workspace's chat model; a node's agent starts without one.
"""

import json

from . import schemas

FILE_UPLOAD_DEFAULT = {
    "enabled": True,
    "allowed_file_types": ["document", "image", "audio", "video"],
    "allowed_file_extensions": ["JPG", "JPEG", "PNG", "GIF", "WEBP", "SVG"],
    "allowed_file_upload_methods": ["local_file", "remote_url"],
    "number_limits": 3,
    "image": {"enabled": True},
}


def _features() -> dict:
    features = schemas.AgentSoulAppFeaturesConfig().model_dump(mode="json")
    features["file_upload"] = json.loads(json.dumps(FILE_UPLOAD_DEFAULT))
    return features


def default_soul(model: dict | None = None) -> dict:
    soul = schemas.AgentSoulConfig().model_dump(mode="json")
    soul["app_features"] = _features()
    soul["misc_legacy"] = _features()
    if model:
        soul["model"] = schemas.AgentSoulModelConfig.model_validate(model).model_dump(mode="json")
    return soul


def workspace_model(tenant_id) -> dict | None:
    """The chat model a new roster agent starts with: the workspace's default chat model, else the first usable chat
    model its model list shows (providers in catalog order, a provider's predefined models before the ones added by
    hand); a workspace with no usable chat model asks the plugin daemon for its model providers (flow zl) and takes
    the first chat model one of them declares."""
    from apps.models import providers
    from apps.models.models import TenantDefaultModel
    from apps.models.views import models_by_type

    row = TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type="llm").first()
    if row is not None:
        return _model_ref(row.provider_name, row.model_name)
    for entry in models_by_type(tenant_id, "llm"):
        model = next((m for m in entry["models"] if m["status"] == "active"), None)
        if model is not None:
            return _model_ref(entry["provider"], model["model"])
    for catalog_entry in providers.catalog(tenant_id):
        declared = next((m for m in (catalog_entry.declaration.get("models") or []) if m.get("model_type") == "llm"), None)
        if declared is not None:
            return {"plugin_id": catalog_entry.plugin_id, "model_provider": catalog_entry.name, "model": declared.get("model")}
    return None


def _model_ref(provider: str, model: str) -> dict:
    plugin_id = provider.rsplit("/", 1)[0] if provider.count("/") >= 2 else provider
    return {"plugin_id": plugin_id, "model_provider": provider, "model": model}


def normalized(soul: dict | None) -> dict:
    """A soul with every default written out (the shape every route answers with)."""
    data = schemas.AgentSoulConfig.model_validate(soul or {}).model_dump(mode="json")
    for key in ("app_features", "misc_legacy"):
        upload = (soul or {}).get(key, {}).get("file_upload") if isinstance((soul or {}).get(key), dict) else None
        if upload is None:
            data[key]["file_upload"] = json.loads(json.dumps(FILE_UPLOAD_DEFAULT))
    return data


def load(text: str | None) -> dict:
    try:
        return json.loads(text) if text else default_soul()
    except ValueError:
        return default_soul()


def dump(soul: dict) -> str:
    return json.dumps(soul, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def has_model(soul: dict) -> bool:
    model = soul.get("model") or {}
    return bool(model.get("model") and model.get("model_provider"))


def default_node_job() -> dict:
    return schemas.WorkflowNodeJobConfig().model_dump(mode="json")
