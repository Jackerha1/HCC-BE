"""Shape plugin daemon data into the JSON Dify 1.20.0 clients receive [Hợp đồng].

The daemon's records carry more (and sometimes fewer) fields than the console answers; these
builders keep exactly the fields of the console contract, fill their defaults, and normalise:
  - plugin-level texts (I18n4) carry en_US, zh_Hans, pt_BR and ja_JP, missing ones copied from en_US;
  - model-provider texts (I18n2) carry en_US and zh_Hans only (zh_Hans copied from en_US when missing);
  - timestamps are RFC 3339 with at most microseconds and "Z" (the daemon sends nanoseconds).
"""

import re
from datetime import UTC, datetime
from typing import Any

PLUGIN_LANGS = ("zh_Hans", "pt_BR", "ja_JP")
_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$")


def i18n4(value):
    if not isinstance(value, dict):
        return value
    out = dict(value)
    for lang in PLUGIN_LANGS:
        if not out.get(lang):
            out[lang] = value.get("en_US")
    return out


LANG_KEYS = {"en_US", "zh_Hans", "pt_BR", "ja_JP"}


def i18n2_deep(value):
    """i18n2 on every text object inside a model-provider structure (labels, helps, options)."""
    if isinstance(value, dict):
        if value and "en_US" in value and set(value) <= LANG_KEYS:
            return i18n2(value)
        return {k: i18n2_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [i18n2_deep(v) for v in value]
    return value


def i18n4_deep(value):
    """i18n4 on every text object inside a structure (labels, helps, placeholders, options)."""
    if isinstance(value, dict):
        if value and "en_US" in value and set(value) <= LANG_KEYS:
            return i18n4(value)
        return {k: i18n4_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [i18n4_deep(v) for v in value]
    return value


def datasource_provider(src: dict | None) -> dict | None:
    """A plugin's datasource provider as Dify shows it in a declaration: its identity, credential and
    OAuth schemas and type, texts in the four languages, without the list of datasources (zb uploads)."""
    if src is None:
        return None
    return {"credentials_schema": i18n4_deep(src.get("credentials_schema")), "identity": i18n4_deep(src.get("identity")),
            "oauth_schema": i18n4_deep(src.get("oauth_schema")), "provider_type": src.get("provider_type")}


def i18n2(value):
    """Model-provider texts carry exactly en_US and zh_Hans (other languages are dropped)."""
    if not isinstance(value, dict):
        return value
    return {"en_US": value.get("en_US"), "zh_Hans": value.get("zh_Hans") or value.get("en_US")}


def ts(value):
    """Daemon timestamp (up to nanoseconds) -> microseconds, UTC, trailing Z, no fraction when zero."""
    if not isinstance(value, str):
        return value
    match = _TS.match(value)
    if not match:
        return value
    base, frac, zone = match.groups()
    micro = int((frac or "0")[:6].ljust(6, "0"))
    moment = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(microsecond=micro)
    if zone and zone not in ("Z", "+00:00"):
        moment = datetime.fromisoformat(f"{base}{zone}").astimezone(UTC).replace(tzinfo=None, microsecond=micro)
    return moment.isoformat() + "Z"


def _pick(src: dict | None, defaults: dict) -> dict | None:
    """Fields of `defaults` (in that order) from src, with the default when src lacks them."""
    if src is None:
        return None
    return {key: src.get(key, default) for key, default in defaults.items()}


# ---------------------------------------------------------------------------- declaration parts

MODEL_PERMISSION = {
    "enabled": False,
    "llm": False,
    "text_embedding": False,
    "rerank": False,
    "tts": False,
    "speech2text": False,
    "moderation": False,
}


def permission(src: dict | None) -> dict:
    src = src or {}
    out = {
        "tool": _pick(src.get("tool"), {"enabled": False}),
        "model": _pick(src.get("model"), MODEL_PERMISSION),
        "node": _pick(src.get("node"), {"enabled": False}),
        "endpoint": _pick(src.get("endpoint"), {"enabled": False}),
        "storage": _pick(src.get("storage"), {"enabled": False, "size": 1048576}),
    }
    return out


def resource(src: dict | None) -> dict:
    src = src or {}
    return {"memory": src.get("memory"), "permission": permission(src.get("permission"))}


def extensions(src: dict | None) -> dict:
    src = src or {}
    return {key: src.get(key) for key in ("tools", "models", "endpoints", "datasources", "triggers")}


def form_option(src: dict) -> dict:
    return {"value": src.get("value"), "label": i18n2(src.get("label")), "show_on": src.get("show_on") or []}


def credential_form(src: dict) -> dict:
    return {
        "variable": src.get("variable"),
        "label": i18n2(src.get("label")),
        "type": src.get("type"),
        "required": src.get("required", False),
        "default": src.get("default"),
        "options": [form_option(o) for o in src.get("options") or []],
        "placeholder": i18n2(src.get("placeholder")),
        "max_length": src.get("max_length", 0),
        "show_on": src.get("show_on") or [],
    }


def credential_schema(src: dict | None, model_level: bool = False) -> dict | None:
    if src is None:
        return None
    out: dict = {"credential_form_schemas": [credential_form(f) for f in src.get("credential_form_schemas") or []]}
    if model_level:
        model = src.get("model") or {}
        out = {"model": {"label": i18n2(model.get("label")), "placeholder": i18n2(model.get("placeholder"))}, **out}
    return out


def model_provider(src: dict | None) -> dict | None:
    """The `model` part of a plugin declaration (provider schema as the plugin declares it)."""
    if src is None:
        return None
    return {
        "provider": src.get("provider"),
        "provider_name": src.get("provider_name", ""),
        "label": i18n2(src.get("label")),
        "description": i18n2(src.get("description")),
        "icon_small": i18n2(src.get("icon_small")),
        "icon_small_dark": i18n2(src.get("icon_small_dark")),
        "background": src.get("background"),
        "help": i18n2_deep(src.get("help")),
        "supported_model_types": src.get("supported_model_types") or [],
        "configurate_methods": src.get("configurate_methods") or [],
        "models": [declared_model(m) for m in i18n2_deep(src.get("models") or [])],
        "provider_credential_schema": credential_schema(src.get("provider_credential_schema")),
        "model_credential_schema": credential_schema(src.get("model_credential_schema"), model_level=True),
        "position": src.get("position") or {},
    }


def declared_model(src: dict) -> dict:
    """A predefined model of a provider declaration: rule bounds are numbers with a fraction."""
    out = dict(src)
    rules = []
    for rule in src.get("parameter_rules") or []:
        rule = dict(rule)
        for key in ("min", "max"):
            if rule.get(key) is not None:
                rule[key] = float(rule[key])
        rules.append(rule)
    if "parameter_rules" in src:
        out["parameter_rules"] = rules
    return out


def category(src: dict) -> str:
    parts = src.get("plugins") or {}
    if src.get("model") or parts.get("models"):
        return "model"
    if src.get("tool") or parts.get("tools"):
        return "tool"
    if src.get("agent_strategy") or parts.get("agent_strategies"):
        return "agent-strategy"
    if src.get("datasource") or parts.get("datasources"):
        return "datasource"
    if src.get("trigger") or parts.get("triggers"):
        return "trigger"
    return "extension"


def tool_provider(src: dict | None, plugin_id: str | None, items: str = "tools") -> dict | None:
    """The `tool` (or `agent_strategy`) part of a declaration: the provider without its item list, tagged
    with the plugin (an agent strategy provider with null: yc upload)."""
    if src is None:
        return None
    out = {**{k: v for k, v in src.items() if k != items}, "plugin_id": plugin_id}
    identity = out.get("identity")
    if isinstance(identity, dict):
        out["identity"] = {**identity, **{k: i18n4(identity[k]) for k in ("label", "description") if isinstance(identity.get(k), dict)}}
    return out


def declaration(src: dict | None, plugin_id: str | None = None) -> dict | None:
    if src is None:
        return None
    meta = src.get("meta") or {}
    return {
        "version": src.get("version"),
        "author": src.get("author"),
        "name": src.get("name"),
        "description": i18n4(src.get("description")),
        "icon": src.get("icon"),
        "icon_dark": src.get("icon_dark", ""),
        "label": i18n4(src.get("label")),
        "category": category(src),
        "created_at": ts(src.get("created_at")),
        "resource": resource(src.get("resource")),
        "plugins": extensions(src.get("plugins")),
        "tags": src.get("tags") or [],
        "repo": src.get("repo"),
        "verified": src.get("verified", False),
        "tool": tool_provider(src.get("tool"), plugin_id),
        "model": model_provider(src.get("model")),
        "endpoint": src.get("endpoint"),
        "agent_strategy": tool_provider(src.get("agent_strategy"), None, "strategies"),
        "datasource": datasource_provider(src.get("datasource")),
        "trigger": src.get("trigger"),
        "meta": {"version": meta.get("version"), "minimum_dify_version": meta.get("minimum_dify_version")},
    }


# ---------------------------------------------------------------------------- records


def installation(src: dict) -> dict:
    """One installed plugin of a workspace (GET plugin/list, list/installations/ids)."""
    out = dict(src)
    out["created_at"] = ts(src.get("created_at"))
    out["updated_at"] = ts(src.get("updated_at"))
    out["declaration"] = declaration(src.get("declaration"), src.get("plugin_id"))
    return out


def task_plugin(src: dict) -> dict:
    return {
        "plugin_unique_identifier": src.get("plugin_unique_identifier"),
        "plugin_id": src.get("plugin_id"),
        "status": src.get("status"),
        "message": src.get("message"),
        "icon": src.get("icon"),
        "labels": i18n4(src.get("labels")),
        "source": src.get("source"),
    }


def task(src: dict | None) -> dict | None:
    if src is None:
        return None
    return {
        "id": src.get("id"),
        "created_at": ts(src.get("created_at")),
        "updated_at": ts(src.get("updated_at")),
        "status": src.get("status"),
        "total_plugins": src.get("total_plugins"),
        "completed_plugins": src.get("completed_plugins"),
        "plugins": [task_plugin(p) for p in src.get("plugins") or []],
    }


def jsonable(value: Any) -> Any:
    return value
