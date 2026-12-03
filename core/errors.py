"""Error responses with the bodies Dify 1.20.0 clients expect.

Three body shapes exist on the console API:
  {"code": "...", "message": "...", "status": 400}                 most routes ([Hợp đồng])
  {"error": {"type", "message", "status"[, "details"]}}           setup, init, version
  {"result": "fail", "message": "..."}                              refresh-token
Unknown paths and wrong methods answer with small HTML pages, like a plain WSGI server would.
"""

import json

from django.http import HttpResponse, JsonResponse

NOT_FOUND_MESSAGE = (
    "The requested URL was not found on the server. If you entered the URL manually please check your spelling and try again."
)
FORBIDDEN_MESSAGE = (
    "You don't have the permission to access the requested resource. It is either read-protected or not readable by the server."
)


class ApiError(Exception):
    """An error answered as {"code", "message", "status"}, with "details" when given."""

    def __init__(self, status: int, code: str, message: str, headers: dict | None = None, details: dict | list | None = None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.headers = headers or {}
        self.details = details

    def response(self) -> HttpResponse:
        data = {"code": self.code, "message": self.message, "status": self.status}
        if self.details is not None:
            data["details"] = self.details
        resp = JsonResponse(data, status=self.status)
        for key, value in self.headers.items():
            resp[key] = value
        return resp


def traced(status: int, code: str, message: str) -> ApiError:
    """An error that carries a request id in its details, as Dify 1.20.0's Explore routes answer a missing installed
    app, conversation or message (flow zq: {"details": {"request_id": "<10 hex>"}})."""
    import secrets

    return ApiError(status, code, message, details={"request_id": secrets.token_hex(5)})


class TypedError(Exception):
    """An error answered as {"error": {"type", "message", "status", ["details"]}}."""

    def __init__(self, status: int, kind: str, message: str, details: str | None = None):
        super().__init__(message)
        self.status, self.kind, self.message, self.details = status, kind, message, details

    def response(self) -> HttpResponse:
        error = {"type": self.kind, "message": self.message, "status": self.status}
        if self.details is not None:
            error["details"] = self.details
        return JsonResponse({"error": error}, status=self.status)


class RawJsonError(Exception):
    """An error with an arbitrary JSON body (used where Dify answers outside the usual shape)."""

    def __init__(self, status: int, body: dict):
        super().__init__(json.dumps(body))
        self.status, self.body = status, body

    def response(self) -> HttpResponse:
        return JsonResponse(self.body, status=self.status)


class HtmlError(Exception):
    """A plain HTML error page (unknown route, wrong method, admin key routes)."""

    TITLES = {401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed"}

    def __init__(self, status: int, description: str, headers: dict | None = None):
        super().__init__(description)
        self.status, self.description, self.headers = status, description, headers or {}

    def response(self) -> HttpResponse:
        title = self.TITLES.get(self.status, "Error")
        html = f"<!doctype html>\n<html lang=en>\n<title>{self.status} {title}</title>\n<h1>{title}</h1>\n<p>{self.description}</p>\n"
        resp = HttpResponse(html, status=self.status, content_type="text/html; charset=utf-8")
        for key, value in self.headers.items():
            resp[key] = value
        return resp


API_ERRORS = (ApiError, TypedError, RawJsonError, HtmlError)


# ----------------------------------------------------------------------------- shortcuts


def not_found(message: str = NOT_FOUND_MESSAGE) -> ApiError:
    return ApiError(404, "not_found", message)


def forbidden(message: str = FORBIDDEN_MESSAGE) -> ApiError:
    return ApiError(403, "forbidden", message)


def bad_request(code: str, message: str) -> ApiError:
    return ApiError(400, code, message)


def unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message)


def internal_error() -> ApiError:
    """What Dify answers when an unexpected exception escapes a handler."""
    return ApiError(500, "unknown", "Internal Server Error")


def route_not_found() -> HtmlError:
    return HtmlError(404, NOT_FOUND_MESSAGE)


def method_not_allowed(allowed: list[str]) -> HtmlError:
    methods = sorted({*allowed, "OPTIONS", *(["HEAD"] if "GET" in allowed else [])}, key=_method_order)
    return HtmlError(405, "The method is not allowed for the requested URL.", {"Allow": ", ".join(methods)})


def _method_order(method: str) -> tuple:
    order = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    return (order.index(method) if method in order else len(order), method)
