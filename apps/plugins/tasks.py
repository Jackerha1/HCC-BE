"""Background jobs of the plugin layer.

  install_default_plugins     a new workspace gets the latest marketplace version of each plugin in
                              NEW_USER_DEFAULT_PLUGIN_IDS, then its default models are set
  configure_default_models    NEW_USER_DEFAULT_MODELS ("model_type:provider:model,...") become the
                              workspace's default models
  check_upgradable_plugins    every 15 minutes (beat, while ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK and
                              MARKETPLACE_ENABLED): workspaces whose auto-upgrade time falls in the
                              coming 15 minutes get an upgrade check
  process_tenant_autoupgrade  upgrades a workspace's marketplace plugins of one category as its
                              auto-upgrade strategy allows

The plugins come from the marketplace, as in Dify, so with MARKETPLACE_ENABLED=false (the plan's
production setting) these jobs do nothing: workspaces then install packages through the console.
"""

import logging
import re

import httpx
from celery import shared_task
from django.conf import settings

from core.timefmt import utcnow

from . import daemon, marketplace, services
from .daemon import DaemonError

logger = logging.getLogger(__name__)
WINDOW_SECONDS = 15 * 60
MODEL_TYPES = ("llm", "text-embedding", "rerank", "speech2text", "moderation", "tts")


def _csv(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


# ============================================================================ defaults of a new workspace


@shared_task(name="tasks.install_default_plugins_task.install_default_plugins_task")
def install_default_plugins(tenant_id: str, plugin_ids: list[str] | None = None):
    """Install the default plugins of a new workspace from the marketplace (the ids of NEW_USER_DEFAULT_PLUGIN_IDS
    unless given), then configure its default models."""
    plugin_ids = list(plugin_ids) if plugin_ids is not None else _csv(settings.NEW_USER_DEFAULT_PLUGIN_IDS)
    if not plugin_ids or not settings.MARKETPLACE_ENABLED:
        return {"installed": []}
    latest = marketplace.latest_identifiers(plugin_ids)
    uids = [latest[pid] for pid in plugin_ids if pid in latest]
    for pid in plugin_ids:
        if pid not in latest:
            logger.warning("default plugin %s is not on the marketplace; skipped", pid)
    installed = []
    for uid in uids:
        try:
            services.upload_package(tenant_id, marketplace.download(uid))
            task = services.install_identifiers(tenant_id, [uid], "marketplace", [{"plugin_unique_identifier": uid}])
            if not task.get("all_installed") and task.get("task_id"):
                result = services.wait_task(tenant_id, task["task_id"])
                if result.get("status") != "success":
                    logger.warning("default plugin %s did not install: %s", uid, result.get("status"))
                    continue
            installed.append(uid)
        except (DaemonError, httpx.HTTPError) as exc:
            logger.warning("default plugin %s failed: %s", uid, exc)
    configure_default_models.delay(tenant_id, None)
    return {"installed": installed}


def parse_default_models(value: str) -> list[tuple[str, str, str]]:
    """Entries "model_type:provider:model" (the provider holds slashes, the model may hold colons)."""
    out = []
    for entry in _csv(value):
        parts = entry.split(":", 2)
        if len(parts) == 3 and parts[0] in MODEL_TYPES and parts[1] and parts[2]:
            out.append((parts[0], parts[1], parts[2]))
        else:
            logger.warning("NEW_USER_DEFAULT_MODELS entry %r is not model_type:provider:model; skipped", entry)
    return out


def _first_llm(tenant_id: str) -> tuple[str, str] | None:
    """(provider, model) of the first active model of the workspace's LLM model list, as the console lists it."""
    from apps.models.views import models_by_type

    for provider in models_by_type(tenant_id, "llm"):
        for model in provider["models"]:
            if model.get("status") == "active":
                return provider["provider"], model["model"]
    return None


@shared_task(name="tasks.install_default_plugins_task.configure_default_models_task")
def configure_default_models(tenant_id: str, plugin_install_task_id: str | None = None):
    from apps.models import providers as P
    from apps.models.models import TenantDefaultModel

    entries = parse_default_models(settings.NEW_USER_DEFAULT_MODELS)
    configured = []
    if not entries:
        # nothing configured [Hợp đồng: measured on Dify with seeded defaults, flow zo]: a workspace without a chat model
        # gets the first one its LLM model list shows (openrouter/auto with the OpenRouter plugin); other defaults stay
        if not TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type="llm").exists():
            first = _first_llm(tenant_id)
            if first is not None:
                TenantDefaultModel.objects.create(tenant_id=tenant_id, model_type="llm", provider_name=first[0], model_name=first[1])
                configured.append(f"llm:{first[0]}:{first[1]}")
        return {"configured": configured}
    for model_type, provider, model in entries:
        if P.find(tenant_id, provider) is None:
            logger.warning("default model provider %s is not installed in %s; skipped", provider, tenant_id)
            continue
        TenantDefaultModel.objects.update_or_create(
            tenant_id=tenant_id, model_type=model_type, defaults={"provider_name": provider, "model_name": model}
        )
        configured.append(f"{model_type}:{provider}:{model}")
    return {"configured": configured}


# ============================================================================ automatic upgrades


def seconds_of_day(moment) -> int:
    return moment.hour * 3600 + moment.minute * 60 + moment.second


def in_window(upgrade_time: int, now_seconds: int, window: int = WINDOW_SECONDS) -> bool:
    """upgrade_time falls in [now, now + window), wrapping at midnight."""
    return (upgrade_time - now_seconds) % 86400 < window


@shared_task(name="schedule.check_upgradable_plugin_task.check_upgradable_plugin_task")
def check_upgradable_plugins():
    from .models import AutoUpgradeStrategy

    if not settings.MARKETPLACE_ENABLED:
        return {"dispatched": 0}
    now = seconds_of_day(utcnow())
    dispatched = 0
    for row in AutoUpgradeStrategy.objects.exclude(strategy_setting="disabled"):
        if in_window(row.upgrade_time_of_day, now):
            process_tenant_autoupgrade.delay(
                str(row.tenant_id),
                row.strategy_setting,
                row.upgrade_time_of_day,
                row.upgrade_mode,
                list(row.exclude_plugins or []),
                list(row.include_plugins or []),
                row.category,
            )
            dispatched += 1
    return {"dispatched": dispatched}


def _version(value: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", (value or "").split("-")[0])[:3])


def should_upgrade(strategy: str, current: str, latest: str) -> bool:
    now, new = _version(current), _version(latest)
    if not new or new <= now:
        return False
    if strategy == "fix_only":
        return new[:2] == now[:2]
    return strategy == "latest"


def candidates(plugins: list[dict], category: str, mode: str, exclude: list[str], include: list[str]) -> list[dict]:
    from .entities import category as category_of

    out = []
    for plugin in plugins:
        if plugin.get("source") != "marketplace" or category_of(plugin.get("declaration") or {}) != category:
            continue
        pid = plugin.get("plugin_id")
        if (mode == "partial" and pid not in include) or (mode == "exclude" and pid in exclude):
            continue
        out.append(plugin)
    return out


@shared_task(name="tasks.process_tenant_plugin_autoupgrade_check_task.process_tenant_plugin_autoupgrade_check_task")
def process_tenant_autoupgrade(
    tenant_id: str, strategy_setting: str, upgrade_time_of_day: int, upgrade_mode: str, exclude_plugins: list[str],
    include_plugins: list[str], category: str | None = None,
):
    category = category or "model"
    if strategy_setting == "disabled" or not settings.MARKETPLACE_ENABLED:
        return {"upgraded": []}
    plugins = candidates(services.list_installed(tenant_id), category, upgrade_mode, exclude_plugins, include_plugins)
    latest = marketplace.latest_versions([p["plugin_id"] for p in plugins])
    upgraded = []
    for plugin in plugins:
        info = latest.get(plugin["plugin_id"])
        if not info or not should_upgrade(strategy_setting, plugin.get("version", ""), info.get("version") or ""):
            continue
        new_uid = info["unique_identifier"]
        try:
            services.upload_package(tenant_id, marketplace.download(new_uid))
            daemon.request(
                "POST",
                tenant_id,
                "management/install/upgrade",
                json_body={
                    "original_plugin_unique_identifier": plugin["plugin_unique_identifier"],
                    "new_plugin_unique_identifier": new_uid,
                    "source": "marketplace",
                    "meta": {"plugin_unique_identifier": new_uid},
                },
            )
            upgraded.append(new_uid)
        except (DaemonError, httpx.HTTPError) as exc:
            logger.warning("auto-upgrade of %s in %s failed: %s", plugin["plugin_id"], tenant_id, exc)
    if upgraded:
        from apps.models.services import bump_providers_generation

        bump_providers_generation(tenant_id)
    return {"upgraded": upgraded}
