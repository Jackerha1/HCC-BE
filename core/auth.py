"""Console sign-in state.

Contract kept from Dify 1.20.0 (cookie names, lifetimes, attributes, the X-CSRF-Token header and the
401 messages). The token format is this backend's own:
  access_token   signed {account id, session id}, valid ACCESS_TOKEN_EXPIRE_MINUTES
  refresh_token  random, stored in Redis for REFRESH_TOKEN_EXPIRE_DAYS, rotated on refresh
  csrf_token     HMAC of the session id; every authenticated console request must echo it in
                 the X-CSRF-Token header (also when the access token comes as a Bearer header)
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.core import signing

from . import kv
from .errors import ApiError, unauthorized

ACCESS_SALT = "hcc.console.access"
ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE = "access_token", "refresh_token", "csrf_token"
CSRF_HEADER = "HTTP_X_CSRF_TOKEN"


@dataclass
class Session:
    account_id: str
    session_id: str


@dataclass
class Tokens:
    access: str
    refresh: str
    csrf: str


def _csrf_for(session_id: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"csrf:{session_id}".encode(), hashlib.sha256).hexdigest()


def _refresh_key(token: str) -> str:
    return "console:refresh_token:" + hashlib.sha256(token.encode()).hexdigest()


def _refresh_ttl() -> int:
    return int(float(settings.REFRESH_TOKEN_EXPIRE_DAYS) * 86400)


def issue(account_id: str) -> Tokens:
    session_id = secrets.token_hex(16)
    access = signing.dumps({"a": str(account_id), "s": session_id}, salt=ACCESS_SALT)
    refresh = secrets.token_urlsafe(48)
    kv.set_json(_refresh_key(refresh), {"a": str(account_id)}, _refresh_ttl())
    return Tokens(access, refresh, _csrf_for(session_id))


def rotate(refresh: str) -> Tokens | None:
    data = kv.get_json(_refresh_key(refresh))
    if not data:
        return None
    kv.delete(_refresh_key(refresh))
    return issue(data["a"])


def revoke(refresh: str | None):
    if refresh:
        kv.delete(_refresh_key(refresh))


def decode_access(token: str) -> Session | None:
    try:
        data = signing.loads(token, salt=ACCESS_SALT, max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60)
    except signing.BadSignature:
        return None
    return Session(data["a"], data["s"])


def authenticate(request, csrf: bool = True) -> Session:
    """The signed-in console session, or a 401 with the message Dify gives for that case.

    `csrf=False` is for images the page shows with <img>: the browser sends the sign-in cookie but cannot add the
    X-CSRF-Token header. Only read-only answers may skip it."""
    header = request.META.get("HTTP_AUTHORIZATION", "")
    token = None
    if header.startswith("Bearer "):
        token = header[len("Bearer ") :].strip()
    if not token:
        token = request.COOKIES.get(ACCESS_COOKIE)
    if not token:
        raise unauthorized("Invalid Authorization token.")
    session = decode_access(token)
    if session is None:
        raise unauthorized("Invalid token.")
    if not csrf:
        return session
    sent = request.META.get(CSRF_HEADER, "")
    if not sent or not hmac.compare_digest(sent, _csrf_for(session.session_id)):
        raise unauthorized("CSRF token is missing or invalid.")
    return session


# ----------------------------------------------------------------------------- cookies


def _cookie_args(max_age: int, httponly: bool) -> dict:
    return {
        "max_age": max_age,  # Django writes the matching Expires attribute itself
        "path": "/",
        "domain": settings.COOKIE_DOMAIN or None,
        "httponly": httponly,
        "samesite": "Lax",
        "secure": False,
    }


def set_cookies(response, tokens: Tokens):
    access_age = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    response.set_cookie(CSRF_COOKIE, tokens.csrf, **_cookie_args(access_age, httponly=False))
    response.set_cookie(ACCESS_COOKIE, tokens.access, **_cookie_args(access_age, httponly=True))
    response.set_cookie(REFRESH_COOKIE, tokens.refresh, **_cookie_args(_refresh_ttl(), httponly=True))


def clear_cookies(response):
    domain = settings.COOKIE_DOMAIN or None
    for name in (ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", domain=domain, samesite="Lax")


def admin_api_key_valid(request) -> bool:
    """Routes reserved for the ADMIN_API_KEY (Authorization: Bearer <key>)."""
    if not settings.ADMIN_API_KEY_ENABLE or not settings.ADMIN_API_KEY:
        return False
    header = request.META.get("HTTP_AUTHORIZATION", "")
    return header.startswith("Bearer ") and hmac.compare_digest(header[7:].strip(), settings.ADMIN_API_KEY)


class AdminKeyError(ApiError):
    def __init__(self):
        super().__init__(401, "unauthorized", "API key is invalid.")
