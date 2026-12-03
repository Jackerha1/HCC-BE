"""Calls to an API-based extension [Hợp đồng: Dify's extension protocol (POST {"point", "params"} with the key as a
bearer token; `ping` answers {"result": "pong"}) and the messages Dify gives when a call fails, flow zp]."""

import httpx
from django.conf import settings

from core import encryption

from .models import APIBasedExtension

TIMEOUT = (10, 60)  # connect, read


class ExtensionError(Exception):
    pass


def _proxy(url: str) -> str | None:
    from apps.workflows.runtime.http import proxy_for

    return proxy_for(url)


def request(endpoint: str, api_key: str, point: str, params: dict | None = None) -> dict:
    """One call; any failure is an ExtensionError with Dify's wording."""
    body = {"point": point, "params": params or {}}
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    try:
        with httpx.Client(proxy=_proxy(endpoint), timeout=httpx.Timeout(TIMEOUT[1], connect=TIMEOUT[0])) as client:
            resp = client.post(endpoint, json=body, headers=headers)
    except (httpx.HTTPError, ValueError) as exc:
        raise ExtensionError("request connection error") from exc
    if resp.status_code != 200:
        raise ExtensionError(f"request error, status_code: {resp.status_code}, content: {resp.text}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ExtensionError(f"request error, status_code: {resp.status_code}, content: {resp.text}") from exc


def ping(endpoint: str, api_key: str) -> None:
    answer = request(endpoint, api_key, "ping")
    if answer.get("result") != "pong":
        raise ExtensionError(str(answer))


def call(extension: APIBasedExtension, point: str, params: dict) -> dict:
    """A call to a saved extension (moderation, external data tool)."""
    return request(extension.api_endpoint, encryption.decrypt(extension.tenant_id, extension.api_key), point, params)


__all__ = ["ExtensionError", "request", "ping", "call", "settings"]
