"""The console's OAuth provider ("sign in with Dify") [Hợp đồng: routes, fields and messages as Dify 1.20.0 answers
them, flow zy].

A client app (oauth_provider_apps; the Community edition has no route that adds one) asks for its information with a
registered redirect URI; a signed-in console user authorizes it (an authorization code); the client exchanges the code
with its secret for an access token (12 hours) and a refresh token, refreshes, and reads the account behind a token.
Codes and tokens live in Redis.
"""

import secrets
import uuid

from django.http import JsonResponse
from pydantic import BaseModel, ValidationError

from apps.accounts.models import Account
from core import kv
from core.errors import ApiError, not_found
from core.http import console, ok
from core.payload import json_body
from core.timefmt import epoch

from .models import OAuthProviderApp

CODE_TTL = 60 * 3
ACCESS_TTL = 60 * 60 * 12
REFRESH_TTL = 60 * 60 * 24 * 30


def _key(kind: str, client_id: str, value: str) -> str:
    return kv.key(f"oauth_provider:{client_id}:{kind}:{value}")


def _validate(model, data):
    try:
        return model.model_validate(data if isinstance(data, dict) else {})
    except ValidationError as exc:
        raise ApiError(422, "unprocessable_entity", exc.json()) from exc


def _app(client_id: str) -> OAuthProviderApp:
    row = OAuthProviderApp.objects.filter(client_id=client_id).first()
    if row is None:
        raise not_found("client_id is invalid")
    return row


class ProviderPayload(BaseModel):
    client_id: str
    redirect_uri: str


def provider(request):
    payload = _validate(ProviderPayload, json_body(request))
    app = _app(payload.client_id)
    if payload.redirect_uri not in (app.redirect_uris or []):
        raise ApiError(400, "bad_request", "redirect_uri is invalid")
    return ok({"app_icon": app.app_icon, "app_label": app.app_label, "scope": app.scope, "auto_authorize": app.auto_authorize})


class AuthorizePayload(BaseModel):
    client_id: str


@console
def authorize(request, ctx):
    payload = _validate(AuthorizePayload, json_body(request))
    app = _app(payload.client_id)
    code = str(uuid.uuid4())
    kv.client().set(_key("code", app.client_id, code), str(ctx.account.id), ex=CODE_TTL)
    return ok({"code": code})


class TokenPayload(BaseModel):
    client_id: str
    grant_type: str
    code: str | None = None
    client_secret: str | None = None
    redirect_uri: str | None = None
    refresh_token: str | None = None


def _issue(app: OAuthProviderApp, account_id: str, refresh: str | None = None) -> dict:
    access = secrets.token_urlsafe(32)
    refresh = refresh or secrets.token_urlsafe(32)
    client = kv.client()
    client.set(_key("access_token", app.client_id, access), account_id, ex=ACCESS_TTL)
    client.set(_key("refresh_token", app.client_id, refresh), account_id, ex=REFRESH_TTL)
    return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL, "refresh_token": refresh}


def token(request):
    payload = _validate(TokenPayload, json_body(request))
    app = _app(payload.client_id)
    client = kv.client()
    if payload.grant_type == "authorization_code":
        if payload.client_secret != app.client_secret:
            raise ApiError(400, "bad_request", "client_secret is invalid")
        key = _key("code", app.client_id, payload.code or "")
        account_id = client.get(key)
        if not account_id:
            raise ApiError(400, "bad_request", "invalid code")
        if payload.redirect_uri not in (app.redirect_uris or []):
            raise ApiError(400, "bad_request", "redirect_uri is invalid")
        client.delete(key)
        return ok(_issue(app, account_id))
    if payload.grant_type == "refresh_token":
        account_id = client.get(_key("refresh_token", app.client_id, payload.refresh_token or ""))
        if not account_id:
            raise ApiError(400, "bad_request", "invalid refresh token")
        return ok(_issue(app, account_id, refresh=payload.refresh_token))
    raise ApiError(400, "bad_request", "invalid grant_type")


def account(request):
    payload = _validate(AuthorizePayload, json_body(request))
    app = _app(payload.client_id)
    header = request.headers.get("Authorization") or ""
    if not header:
        return JsonResponse({"error": "Authorization header is required"}, status=401)
    raw = header.split(" ", 1)[1].strip() if " " in header else ""
    account_id = kv.client().get(_key("access_token", app.client_id, raw)) if raw else None
    row = Account.objects.filter(id=account_id).first() if account_id else None
    if row is None:
        return JsonResponse({"error": "access_token or client_id is invalid"}, status=401)
    return ok({"id": str(row.id), "name": row.name, "email": row.email, "avatar": row.avatar,
               "interface_language": row.interface_language, "timezone": row.timezone, "created_at": epoch(row.created_at)})

