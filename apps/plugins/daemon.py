"""HTTP client of the plugin daemon (dify-plugin-daemon 0.6.15, Apache-2.0) [Hợp đồng].

Every call goes to PLUGIN_DAEMON_URL with the shared key in X-Api-Key. The daemon answers
HTTP 200 with an envelope {"code": 0, "message": "success", "data": ...}; a non-zero code carries
the error as a JSON string in "message": {"message", "error_type", "args"}. Streaming calls
(dispatch/...) answer server-sent events whose "data:" lines each hold one such envelope.
"""

import json
import secrets
from collections.abc import Iterator
from typing import Any

import httpx
from django.conf import settings

from core.errors import ApiError, internal_error


class DaemonError(Exception):
    """An error the daemon reported (error_type is the daemon's class name, e.g. PluginDaemonBadRequestError)."""

    def __init__(self, error_type: str, message: str, args: Any = None, code: int = -500):
        super().__init__(message)
        self.error_type, self.message, self.args_, self.code = error_type, message, args, code

    @property
    def is_bad_request(self) -> bool:
        return self.error_type in (
            "PluginDaemonBadRequestError",
            "PluginDaemonNotFoundError",
            "PluginNotFoundError",
            "PluginUniqueIdentifierError",
            "PluginPermissionDeniedError",
        )

    def as_plugin_error(self) -> ApiError:
        """How most console plugin routes report a daemon error: 400 plugin_error with the daemon's text;
        an internal error of the daemon is an unexpected exception (500)."""
        if self.error_type == "PluginDaemonInternalServerError" or not self.is_bad_request and self.code <= -500:
            return internal_error()
        return ApiError(400, "plugin_error", self.message)

    def with_request_id(self) -> str:
        """The text routes that wrap the daemon error in their own message use: a random request id,
        the daemon's error type and its message."""
        return f"req_id: {secrets.token_hex(5)} {self.error_type}: {self.message}"

    def as_invalid_param(self) -> ApiError:
        return ApiError(400, "invalid_param", self.with_request_id())


def _base() -> str:
    return settings.PLUGIN_DAEMON_URL.rstrip("/")


def _headers(extra: dict | None = None) -> dict:
    return {"X-Api-Key": settings.PLUGIN_DAEMON_KEY, **(extra or {})}


def _timeout() -> httpx.Timeout:
    return httpx.Timeout(settings.PLUGIN_DAEMON_TIMEOUT, connect=10)


def _unwrap(envelope: Any):
    if not isinstance(envelope, dict) or "code" not in envelope:
        raise DaemonError("PluginDaemonInternalServerError", "unexpected daemon response")
    if envelope["code"] != 0:
        try:
            detail = json.loads(envelope.get("message") or "{}")
        except ValueError:
            detail = {"message": envelope.get("message"), "error_type": "PluginDaemonInternalServerError"}
        raise DaemonError(
            detail.get("error_type") or "PluginDaemonInternalServerError", detail.get("message") or "", detail.get("args"), envelope["code"]
        )
    return envelope.get("data")


def request(method: str, tenant_id: str, path: str, *, params=None, json_body=None, files=None, data=None, headers: dict | None = None):
    """Call /plugin/<tenant>/<path> and return the envelope's data (raises DaemonError)."""
    url = f"{_base()}/plugin/{tenant_id}/{path}"
    resp = httpx.request(method, url, params=params, json=json_body, files=files, data=data, headers=_headers(headers), timeout=_timeout())
    try:
        envelope = resp.json()
    except ValueError as exc:
        raise DaemonError("PluginDaemonInternalServerError", f"daemon answered HTTP {resp.status_code}") from exc
    return _unwrap(envelope)


def raw(method: str, tenant_id: str, path: str, *, params=None) -> httpx.Response:
    """A call whose answer is not an envelope (plugin assets)."""
    return httpx.request(method, f"{_base()}/plugin/{tenant_id}/{path}", params=params, headers=_headers(), timeout=_timeout())


def stream(
    tenant_id: str, path: str, payload: dict, *, plugin_id: str | None = None, plugin_unique_identifier: str | None = None
) -> Iterator[Any]:
    """POST a dispatch call and yield the data of each streamed envelope (raises DaemonError)."""
    headers = {"Content-Type": "application/json"}
    if plugin_id:
        headers["X-Plugin-ID"] = plugin_id
    if plugin_unique_identifier:
        headers["X-Plugin-Unique-Identifier"] = plugin_unique_identifier
    url = f"{_base()}/plugin/{tenant_id}/{path}"
    with httpx.stream("POST", url, json=payload, headers=_headers(headers), timeout=_timeout()) as resp:
        for line in resp.iter_lines():
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            text = line[5:].strip()
            try:
                envelope = json.loads(text)
            except ValueError as exc:
                raise DaemonError("PluginDaemonInternalServerError", text) from exc
            yield _unwrap(envelope)


def stream_all(tenant_id: str, path: str, payload: dict, **kwargs) -> list:
    return list(stream(tenant_id, path, payload, **kwargs))
