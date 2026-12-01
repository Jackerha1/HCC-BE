"""Agent strategy providers (plugins of category agent-strategy) as the console lists them [Hợp đồng].

Measured on Dify 1.20.0 (flow yc-agent): the list comes from the daemon's agent strategy listing, one
provider per plugin, named "<plugin id>/<provider name>"; texts carry the four console languages
(missing ones take the English text); an unknown provider answers 400 with the daemon's error."""

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from apps.plugins.entities import i18n4
from core.http import console, ok

LANG_KEYS = {"en_US", "zh_Hans", "pt_BR", "ja_JP"}


def deep_i18n4(value):
    if isinstance(value, dict):
        if value and "en_US" in value and set(value) <= LANG_KEYS:
            return i18n4(value)
        return {k: deep_i18n4(v) for k, v in value.items()}
    if isinstance(value, list):
        return [deep_i18n4(v) for v in value]
    return value


def _parameter(param: dict) -> dict:
    return {"placeholder": None, **param, "options": param.get("options") or []}


def provider_entity(item: dict) -> dict:
    """Unset fields come back as null and a missing option list as [] (yc: icon, meta_version, placeholder)."""
    declaration = deep_i18n4(item.get("declaration") or {})
    identity = dict(declaration.get("identity") or {})
    name = f"{item.get('plugin_id')}/{identity.get('name')}"
    identity["name"] = name
    strategies = []
    for strategy in declaration.get("strategies") or []:
        strategy = {"meta_version": None, **strategy}
        strategy["identity"] = {"icon": None, **(strategy.get("identity") or {}), "provider": name}
        strategy["parameters"] = [_parameter(p) for p in strategy.get("parameters") or []]
        strategies.append(strategy)
    meta = item.get("meta") or {}
    return {"declaration": {**declaration, "identity": identity, "plugin_id": None, "strategies": strategies},
            "plugin_id": item.get("plugin_id"), "plugin_unique_identifier": item.get("plugin_unique_identifier"),
            # the provider's own name, and of the plugin's meta only the versions (yc)
            "provider": item.get("provider") or (item.get("declaration") or {}).get("identity", {}).get("name"),
            "meta": {k: meta.get(k) for k in ("version", "minimum_dify_version")}}


def _split(provider: str) -> tuple[str, str]:
    parts = provider.split("/")
    if len(parts) >= 3:
        return "/".join(parts[:2]), parts[-1]
    return f"langgenius/{provider}", provider


def strategy_provider(tenant_id, provider: str) -> dict:
    plugin_id, short = _split(provider)
    try:
        return daemon.request("GET", str(tenant_id), "management/agent_strategy", params={"provider": short, "plugin_id": plugin_id})
    except DaemonError as exc:
        raise exc.as_invalid_param() from exc


@console
def agent_providers(request, ctx):
    items = daemon.request("GET", str(ctx.tenant.id), "management/agent_strategies", params={"page": 1, "page_size": 256}) or []
    return ok([provider_entity(i) for i in items])


@console
def agent_provider(request, ctx, provider):
    return ok(provider_entity(strategy_provider(ctx.tenant.id, provider)))
