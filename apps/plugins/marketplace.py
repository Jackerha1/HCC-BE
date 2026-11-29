"""Marketplace lookups used while MARKETPLACE_ENABLED is on (Dify's default).

The plan does not use the marketplace for installs (packages only); the latest-version lookup
stays because the console asks for it and Dify answers it from the marketplace when enabled.
"""

import httpx
from django.conf import settings


def latest_versions(plugin_ids: list[str]) -> dict:
    if not plugin_ids:
        return {}
    url = settings.MARKETPLACE_API_URL.rstrip("/") + "/api/v1/plugins/batch"
    try:
        resp = httpx.post(url, json={"plugin_ids": plugin_ids}, timeout=30)
        plugins = (resp.json().get("data") or {}).get("plugins") or []
    except (httpx.HTTPError, ValueError):
        return {}
    return {
        p["plugin_id"]: {
            "plugin_id": p["plugin_id"],
            "version": p.get("latest_version"),
            "unique_identifier": p.get("latest_package_identifier"),
            "status": p.get("status"),
            "deprecated_reason": p.get("deprecated_reason", ""),
            "alternative_plugin_id": p.get("alternative_plugin_id", ""),
        }
        for p in plugins
    }


def latest_identifiers(plugin_ids: list[str]) -> dict[str, str]:
    """{plugin id: unique identifier of its latest version} for the ids the marketplace knows."""
    return {pid: info["unique_identifier"] for pid, info in latest_versions(plugin_ids).items() if info.get("unique_identifier")}


def download(unique_identifier: str) -> bytes:
    url = settings.MARKETPLACE_API_URL.rstrip("/") + "/api/v1/plugins/download"
    resp = httpx.get(url, params={"unique_identifier": unique_identifier}, timeout=120, follow_redirects=True)
    resp.raise_for_status()
    return resp.content
