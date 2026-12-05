"""Console sign-in, password recovery, invitations and the signed-in account's own settings."""

from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.db import transaction
from django.http import HttpResponseRedirect
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from apps.workspaces.models import Tenant, TenantAccountJoin
from core import auth, codes, ratelimit, validators
from core.errors import ApiError, RawJsonError, bad_request, forbidden, internal_error, not_found
from core.http import client_ip, console, ok, success
from core.payload import NoneValue, body, query
from core.timefmt import epoch, utcnow

from . import services, tasks
from .models import Account, AccountIntegrate, AccountStatus

LOGIN_FAILURE_LIMIT = 5  # the 6th failure in a row is still answered; from the 7th try on, sign-in is locked
CODE_KIND_LOGIN, CODE_KIND_RESET, CODE_KIND_INVITE = "email_code_login", "reset_password", "invitation"
CODE_KIND_CHANGE_EMAIL, CODE_KIND_DELETE, CODE_KIND_REGISTER = "change_email", "account_deletion", "email_register"


def _email(cls, value):
    return validators.email(value)


class EmailPayload(BaseModel):
    email: str
    language: str | None = None

    _check = field_validator("email")(_email)


class LoginPayload(BaseModel):
    email: str
    password: str
    remember_me: bool = False
    invite_token: str | None = None

    _check = field_validator("email")(_email)


class CodeValidityPayload(BaseModel):
    email: str
    code: str
    token: str

    _check = field_validator("email")(_email)


class ResetPayload(BaseModel):
    token: str
    new_password: str
    password_confirm: str

    @field_validator("new_password", "password_confirm")
    @classmethod
    def _rule(cls, value):
        return validators.password(value)


def _login_response(account: Account, request):
    services.record_login(account, client_ip(request))
    ratelimit.reset(f"login_error:{services.normalize_email(account.email)}")
    tokens = auth.issue(str(account.id))
    resp = ok({"result": "success", "data": None})
    auth.set_cookies(resp, tokens)
    return resp


# ============================================================================ sign in and out


def login(request):
    payload = body(request, LoginPayload)
    if not settings.ENABLE_EMAIL_PASSWORD_LOGIN or settings.LOGIN_DISABLED:
        raise forbidden()
    limit_key = f"login_error:{services.normalize_email(payload.email)}"
    if ratelimit.hits(limit_key) > LOGIN_FAILURE_LIMIT:
        raise ApiError(429, "email_code_login_limit", "Too many incorrect password attempts. Please try again later.")
    password = services.decode_b64(payload.password)
    if password is None:
        raise ApiError(401, "authentication_failed", "Invalid encrypted data")
    account = services.find_by_email(payload.email)
    if account is not None and payload.invite_token and _first_invited_sign_in(account, payload.invite_token, password):
        services.set_password(account, password)
        account.save(update_fields=["password", "password_salt", "updated_at"])
    if account is None or not services.verify_password(account, password):
        ratelimit.hit(limit_key, settings.LOGIN_LOCKOUT_DURATION)
        raise ApiError(401, "authentication_failed", "Invalid email or password.")
    if account.status == AccountStatus.BANNED:
        raise ApiError(403, "account_banned", "Account is banned.")
    if account.status == AccountStatus.CLOSED:
        raise ApiError(403, "account_closed", "Account is closed.")
    return _login_response(account, request)


def logout(request):
    auth.revoke(request.COOKIES.get(auth.REFRESH_COOKIE))
    resp = success()
    auth.clear_cookies(resp)
    return resp


def refresh_token(request):
    token = request.COOKIES.get(auth.REFRESH_COOKIE)
    if not token:
        raise RawJsonError(401, {"result": "fail", "message": "No refresh token provided"})
    tokens = auth.rotate(token)
    if tokens is None:
        raise RawJsonError(401, {"result": "fail", "message": "Invalid refresh token"})
    resp = success()
    auth.set_cookies(resp, tokens)
    return resp


# ============================================================================ email code sign-in


def email_code_login(request):
    payload = body(request, EmailPayload)
    code = codes.new_code()
    token = codes.issue(CODE_KIND_LOGIN, {"email": payload.email, "code": code}, settings.EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES * 60)
    tasks.send_email_code_login_mail_task.delay(payload.language or "en-US", payload.email, code)
    return success(data=token)


def email_code_login_validity(request):
    payload = body(request, CodeValidityPayload)
    code = services.decode_b64(payload.code)
    if code is None:
        raise bad_request("email_code_error", "Invalid encrypted code")
    data = codes.get(CODE_KIND_LOGIN, payload.token)
    if data is None or data["email"] != payload.email:
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    attempts_key = f"email_code_login_attempts:{payload.token}"
    if data["code"] != code:
        if ratelimit.hit(attempts_key, settings.EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES * 60) >= settings.EMAIL_CODE_LOGIN_MAX_ATTEMPTS:
            codes.revoke(CODE_KIND_LOGIN, payload.token)
        raise bad_request("email_code_error", "Email code is invalid or expired.")
    codes.revoke(CODE_KIND_LOGIN, payload.token)
    account = services.find_by_email(payload.email)
    if account is None:
        if not settings.ALLOW_REGISTER:
            raise ApiError(400, "account_not_found", "Account not found.")
        account = services.create_account(payload.email, payload.email.split("@")[0])
        if settings.ALLOW_CREATE_WORKSPACE:
            from apps.workspaces.services import create_workspace

            create_workspace(f"{account.name}'s Workspace", account.id)
    return _login_response(account, request)


# ============================================================================ registration (off by default)


def _registration_open():
    if not settings.ALLOW_REGISTER:
        raise forbidden()


class RegisterPayload(BaseModel):
    token: str
    new_password: str
    password_confirm: str


def _send_register_mail(payload, code: str):
    language = payload.language or "en-US"
    existing = services.find_by_email(payload.email)
    if existing is not None:
        tasks.send_email_register_mail_task_when_account_exist.delay(language, payload.email, existing.name)
    else:
        tasks.send_email_register_mail_task.delay(language, payload.email, code)


def _send_reset_mail(payload, code: str, account):
    language = payload.language or "en-US"
    if account is not None:
        tasks.send_reset_password_mail_task.delay(language, payload.email, code)
    else:
        tasks.send_reset_password_mail_task_when_account_not_exist.delay(language, payload.email, settings.ALLOW_REGISTER)


def email_register_send(request):
    _registration_open()
    payload = body(request, EmailPayload)
    code = codes.new_code()
    token = codes.issue(
        CODE_KIND_REGISTER, {"email": payload.email, "code": code, "phase": "send"}, settings.EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES * 60
    )
    _send_register_mail(payload, code)
    return success(data=token)


def email_register_validity(request):
    _registration_open()
    payload = body(request, CodeValidityPayload)
    data = codes.get(CODE_KIND_REGISTER, payload.token)
    if data is None or data["email"] != payload.email:
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    code = services.decode_b64(payload.code) or payload.code
    if data["code"] != code:
        raise bad_request("email_code_error", "Email code is invalid or expired.")
    codes.revoke(CODE_KIND_REGISTER, payload.token)
    token = codes.issue(
        CODE_KIND_REGISTER, {"email": payload.email, "code": code, "phase": "register"}, settings.EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES * 60
    )
    return ok({"is_valid": True, "email": payload.email, "token": token})


def email_register(request):
    _registration_open()
    payload = body(request, RegisterPayload)
    if payload.new_password != payload.password_confirm:
        raise bad_request("password_mismatch", "The passwords do not match.")
    data = codes.get(CODE_KIND_REGISTER, payload.token)
    if data is None or data.get("phase") != "register":
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    if services.find_by_email(data["email"]) is not None:
        raise bad_request("email_already_in_use", "A user with this email already exists.")
    codes.revoke(CODE_KIND_REGISTER, payload.token)
    account = services.create_account(data["email"], data["email"].split("@")[0], password=payload.new_password)
    if settings.ALLOW_CREATE_WORKSPACE:
        from apps.workspaces.services import create_workspace

        create_workspace(f"{account.name}'s Workspace", account.id)
    return _login_response(account, request)


# ============================================================================ password recovery


def forgot_password(request):
    payload = body(request, EmailPayload)
    if not ratelimit.once_per(f"reset_password_mail:{services.normalize_email(payload.email)}", 60):
        raise ApiError(
            429, "password_reset_rate_limit_exceeded", "Too many password reset emails have been sent. Please try again in 1 minutes."
        )
    account = services.find_by_email(payload.email)
    code = codes.new_code()
    token = codes.issue(
        CODE_KIND_RESET, {"email": payload.email, "code": code, "phase": "send"}, settings.RESET_PASSWORD_TOKEN_EXPIRY_MINUTES * 60
    )
    _send_reset_mail(payload, code, account)
    return success(data=token)


def forgot_password_validity(request):
    payload = body(request, CodeValidityPayload)
    data = codes.get(CODE_KIND_RESET, payload.token)
    if data is None or data["email"] != payload.email or data.get("phase") != "send":
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    lock_key = f"forgot_password_error:{services.normalize_email(payload.email)}"
    if ratelimit.hits(lock_key) > LOGIN_FAILURE_LIMIT:
        raise ApiError(429, "email_password_reset_limit", "Too many failed password reset attempts. Please try again in 24 hours.")
    code = services.decode_b64(payload.code) or payload.code
    if data["code"] != code:
        ratelimit.hit(lock_key, settings.FORGOT_PASSWORD_LOCKOUT_DURATION)
        raise bad_request("email_code_error", "Email code is invalid or expired.")
    codes.revoke(CODE_KIND_RESET, payload.token)
    ratelimit.reset(lock_key)
    token = codes.issue(
        CODE_KIND_RESET, {"email": payload.email, "code": code, "phase": "reset"}, settings.RESET_PASSWORD_TOKEN_EXPIRY_MINUTES * 60
    )
    return ok({"is_valid": True, "email": payload.email, "token": token})


def forgot_password_resets(request):
    payload = body(request, ResetPayload)
    if payload.new_password != payload.password_confirm:
        raise bad_request("password_mismatch", "The passwords do not match.")
    data = codes.get(CODE_KIND_RESET, payload.token)
    if data is None or data.get("phase") != "reset":
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    codes.revoke(CODE_KIND_RESET, payload.token)
    account = services.find_by_email(data["email"])
    if account is None:
        raise ApiError(400, "account_not_found", "Account not found.")
    services.set_password(account, payload.new_password)
    account.save(update_fields=["password", "password_salt", "updated_at"])
    return success()


# ============================================================================ invitations


class ActivateCheckQuery(BaseModel):
    token: str
    email: str | None = None
    workspace_id: str | None = None


class ActivatePayload(BaseModel):
    token: str
    email: str | None = None
    workspace_id: str | None = None
    name: str | None = None
    interface_language: str | None = None
    timezone: str | None = None


def invitation_data(token: str, email: str | None = None):
    data = codes.get(CODE_KIND_INVITE, token)
    if data is None:
        return None
    account = Account.objects.filter(id=data["account_id"]).first()
    tenant = Tenant.objects.filter(id=data["workspace_id"]).first()
    if account is None or tenant is None:
        return None
    if not TenantAccountJoin.objects.filter(tenant_id=tenant.id, account_id=account.id).exists():
        return None
    return data, account, tenant


def activate_check(request):
    params = query(request, ActivateCheckQuery)
    found = invitation_data(params.token, params.email)
    if found is None:
        return ok({"is_valid": False})
    data, account, tenant = found
    return ok(
        {
            "is_valid": True,
            "data": {
                "workspace_name": tenant.name,
                "workspace_id": str(tenant.id),
                "email": account.email,
                "account_status": account.status,
                "requires_setup": account.status == AccountStatus.PENDING,
            },
        }
    )


def activate(request):
    payload = body(request, ActivatePayload)
    # The invitation is what counts, not the account's status: an invited person's first sign-in already made the
    # account active (flow web-workspace-members), and spending the token keeps activation to one use.
    found = invitation_data(payload.token, payload.email)
    if found is None:
        raise ApiError(403, "already_activate", "Auth Token is invalid or account already activated, please check again.")
    _, account, _ = found
    codes.revoke(CODE_KIND_INVITE, payload.token)
    if payload.name:
        account.name = payload.name
    account.interface_language = payload.interface_language or account.interface_language
    account.timezone = payload.timezone or account.timezone
    account.interface_theme = account.interface_theme or "light"
    account.status = AccountStatus.ACTIVE
    account.initialized_at = account.initialized_at or utcnow()
    account.save()
    return success()


def _first_invited_sign_in(account: Account, token: str, password: str) -> bool:
    """An invited person signs in before having a password: the password they type becomes theirs (as on Dify 1.20,
    flow web-workspace-members). Only with an invitation of this very account, and a password that follows the rule.
    The invitation stays valid: the account settings page after sign-in checks it and activation spends it."""
    if account.password or not validators.is_valid_password(password):
        return False
    found = invitation_data(token)
    return found is not None and found[1].id == account.id


# ============================================================================ social sign-in

PROVIDERS: dict[str, dict[str, Any]] = {
    "github": {
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "scope": "user:email",
        "client": lambda: (settings.GITHUB_CLIENT_ID, settings.GITHUB_CLIENT_SECRET),
    },
    "google": {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "scope": "openid email profile",
        "client": lambda: (settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET),
    },
}


def _provider(name: str) -> dict:
    provider = PROVIDERS.get(name)
    if provider is None or not settings.ENABLE_SOCIAL_OAUTH_LOGIN or not all(provider["client"]()):
        raise forbidden()
    return provider


def _redirect_uri(request, name: str) -> str:
    base = settings.CONSOLE_API_URL or f"{request.scheme}://{request.get_host()}"
    return f"{base.rstrip('/')}{settings.OAUTH_REDIRECT_PATH}/{name}"


def oauth_login(request, provider):
    config = _provider(provider)
    client_id, _ = config["client"]()
    state = codes.issue("oauth_state", {"provider": provider}, 600)
    params = {
        "client_id": client_id,
        "redirect_uri": _redirect_uri(request, provider),
        "scope": config["scope"],
        "state": state,
        "response_type": "code",
    }
    return HttpResponseRedirect(f"{config['authorize']}?{urlencode(params)}")


def _oauth_identity(provider: str, access_token: str) -> tuple[str, str, str]:
    """(open_id, email, name) of the provider account."""
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    if provider == "github":
        user = httpx.get("https://api.github.com/user", headers=headers, timeout=10).json()
        email = user.get("email")
        if not email:
            emails = httpx.get("https://api.github.com/user/emails", headers=headers, timeout=10).json()
            email = next((e["email"] for e in emails if e.get("primary")), None)
        return str(user["id"]), email or "", user.get("name") or user.get("login") or ""
    info = httpx.get("https://openidconnect.googleapis.com/v1/userinfo", headers=headers, timeout=10).json()
    return info["sub"], info.get("email", ""), info.get("name", "")


def oauth_authorize(request, provider):
    config = _provider(provider)
    client_id, client_secret = config["client"]()
    code = request.GET.get("code")
    console_web = settings.CONSOLE_WEB_URL.rstrip("/")
    state = codes.get("oauth_state", request.GET.get("state"))
    if not code or state is None or state.get("provider") != provider:
        return HttpResponseRedirect(f"{console_web}/signin?message=OAuth%20failed")
    codes.revoke("oauth_state", request.GET["state"])
    token_resp = httpx.post(
        config["token"],
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": _redirect_uri(request, provider),
            "grant_type": "authorization_code",
        },
        headers={"Accept": "application/json"},
        timeout=10,
    )
    access_token = token_resp.json().get("access_token")
    if not access_token:
        return HttpResponseRedirect(f"{console_web}/signin?message=OAuth%20failed")
    open_id, email, name = _oauth_identity(provider, access_token)
    with transaction.atomic():
        link = AccountIntegrate.objects.filter(provider=provider, open_id=open_id).first()
        account = Account.objects.filter(id=link.account_id).first() if link else services.find_by_email(email)
        if account is None:
            if not settings.ALLOW_REGISTER:
                return HttpResponseRedirect(f"{console_web}/signin?message=Account%20not%20found")
            account = services.create_account(email, name or email.split("@")[0])
        AccountIntegrate.objects.update_or_create(
            account_id=account.id, provider=provider, defaults={"open_id": open_id, "encrypted_token": ""}
        )
    services.record_login(account, client_ip(request))
    tokens = auth.issue(str(account.id))
    resp = HttpResponseRedirect(f"{console_web}/apps")
    auth.set_cookies(resp, tokens)
    return resp


# ============================================================================ the signed-in account


class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=3, max_length=30)] | NoneValue = None
    avatar: str | NoneValue = None
    interface_language: str | NoneValue = None
    interface_theme: Literal["light", "dark"] | NoneValue = None
    timezone: str | NoneValue = None

    @field_validator("name", "avatar", "interface_language", "interface_theme", "timezone")
    @classmethod
    def _not_null(cls, value, info):
        if value is None:
            raise ValueError("Account profile fields cannot be null")
        if info.field_name == "interface_language":
            return validators.language(value)
        if info.field_name == "timezone":
            return validators.timezone(value)
        return value


@console
def profile_get(request, ctx):
    return ok(services.profile(ctx.account))


@console
def profile_patch(request, ctx):
    payload = body(request, ProfilePatch)
    account = ctx.account
    for field in payload.model_fields_set:
        setattr(account, field, getattr(payload, field))
    if payload.model_fields_set:
        account.save()
    return ok(services.profile(account))


class AvatarQuery(BaseModel):
    avatar: str


@console
def avatar(request, ctx):
    from apps.files.models import UploadFile

    params = query(request, AvatarQuery)
    if not services.UUID_RE.match(params.avatar):
        # Dify looks the value up as a file id without checking its form first and fails.
        raise internal_error()
    file = UploadFile.objects.filter(id=params.avatar, tenant_id=ctx.tenant.id).first()
    if file is None:
        raise not_found("Avatar file not found")
    return ok({"avatar_url": services.avatar_url(str(file.id))})


@console
def integrates(request, ctx):
    linked = {i.provider: i for i in AccountIntegrate.objects.filter(account_id=ctx.account.id)}
    base = settings.CONSOLE_API_URL or f"{request.scheme}://{request.get_host()}"
    data = []
    for provider in ("github", "google"):
        link = linked.get(provider)
        data.append(
            {
                "provider": provider,
                "created_at": epoch(link.created_at) if link else None,
                "is_bound": link is not None,
                "link": f"{base.rstrip('/')}/console/api/oauth/login/{provider}",
            }
        )
    return ok({"data": data})


class AccountInitPayload(BaseModel):
    interface_language: str
    timezone: str
    invitation_code: str | None = None


@console
def account_init(request, ctx):
    if ctx.account.status == AccountStatus.ACTIVE:
        raise bad_request("account_already_inited", "The account has been initialized. Please refresh the page.")
    payload = body(request, AccountInitPayload)
    ctx.account.interface_language = validators.language(payload.interface_language)
    ctx.account.timezone = validators.timezone(payload.timezone)
    ctx.account.status = AccountStatus.ACTIVE
    ctx.account.initialized_at = utcnow()
    ctx.account.save()
    return success()


@console
def education(request, ctx, **_):
    if not settings.EDUCATION_ENABLED:
        raise not_found()
    raise not_found()


class PasswordPayload(BaseModel):
    password: str | None = None
    new_password: str
    repeat_new_password: str


@console
def change_password(request, ctx):
    payload = body(request, PasswordPayload)
    if payload.new_password != payload.repeat_new_password:
        raise bad_request("repeat_password_not_match", "New password and repeat password does not match.")
    account = ctx.account
    if account.is_password_set:
        if payload.password is None:
            raise internal_error()  # Dify fails the same way when the current password is left out
        if not services.verify_password(account, payload.password):
            raise bad_request("current_password_incorrect", "Current password is incorrect.")
    if not validators.is_valid_password(payload.new_password):
        raise bad_request("invalid_account_password", validators.PASSWORD_RULE)
    services.set_password(account, payload.new_password)
    account.save(update_fields=["password", "password_salt", "updated_at"])
    return ok(services.profile(account))


# ---------------------------------------------------------------------------- change email


class ChangeEmailSendPayload(BaseModel):
    email: str
    language: str | None = None
    phase: str | None = None
    token: str | None = None

    _check = field_validator("email")(_email)


class ChangeEmailResetPayload(BaseModel):
    new_email: str
    token: str

    _check = field_validator("new_email")(_email)


class EmailOnlyPayload(BaseModel):
    email: str

    _check = field_validator("email")(_email)


def _change_email_enabled():
    if not settings.ENABLE_CHANGE_EMAIL:
        raise forbidden()


@console
def change_email_send(request, ctx):
    _change_email_enabled()
    payload = body(request, ChangeEmailSendPayload)
    account = ctx.account
    if payload.phase == "new_email":
        previous = codes.get(CODE_KIND_CHANGE_EMAIL, payload.token)
        if previous is None or previous.get("phase") != "old_email_verified":
            raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
        target, phase = payload.email, "new_email"
    else:
        if services.normalize_email(payload.email) != services.normalize_email(account.email):
            raise bad_request("invalid_email", "The email address is not valid.")
        target, phase = account.email, "old_email"
    if not ratelimit.once_per(f"change_email_mail:{services.normalize_email(target)}", 60):
        raise ApiError(
            429, "email_change_rate_limit_exceeded", "Too many email change emails have been sent. Please try again in 1 minutes."
        )
    code = codes.new_code()
    token = codes.issue(
        CODE_KIND_CHANGE_EMAIL,
        {"email": target, "code": code, "phase": phase, "account_id": str(account.id)},
        settings.CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES * 60,
    )
    tasks.send_change_mail_task.delay(payload.language or "en-US", target, code, payload.phase or "")
    return success(data=token)


@console
def change_email_validity(request, ctx):
    _change_email_enabled()
    payload = body(request, CodeValidityPayload)
    data = codes.get(CODE_KIND_CHANGE_EMAIL, payload.token)
    if data is None or data["email"] != payload.email or data.get("account_id") != str(ctx.account.id):
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    lock_key = f"change_email_error:{ctx.account.id}"
    if ratelimit.hits(lock_key) > LOGIN_FAILURE_LIMIT:
        raise ApiError(429, "email_change_limit", "Too many failed email change attempts. Please try again in 24 hours.")
    code = services.decode_b64(payload.code) or payload.code
    if data["code"] != code:
        ratelimit.hit(lock_key, settings.CHANGE_EMAIL_LOCKOUT_DURATION)
        raise bad_request("email_code_error", "Email code is invalid or expired.")
    codes.revoke(CODE_KIND_CHANGE_EMAIL, payload.token)
    phase = "old_email_verified" if data["phase"] == "old_email" else "new_email_verified"
    token = codes.issue(CODE_KIND_CHANGE_EMAIL, {**data, "phase": phase}, settings.CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES * 60)
    return ok({"is_valid": True, "email": payload.email, "token": token})


@console
def change_email_reset(request, ctx):
    _change_email_enabled()
    payload = body(request, ChangeEmailResetPayload)
    data = codes.get(CODE_KIND_CHANGE_EMAIL, payload.token)
    if data is None or data.get("phase") != "new_email_verified" or data["email"] != payload.new_email:
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    if services.find_by_email(payload.new_email) is not None:
        raise bad_request("email_already_in_use", "A user with this email already exists.")
    codes.revoke(CODE_KIND_CHANGE_EMAIL, payload.token)
    account = ctx.account
    account.email = payload.new_email
    account.normalized_email = services.normalize_email(payload.new_email)
    account.save(update_fields=["email", "normalized_email"])
    tasks.send_change_mail_completed_notification_task.delay(account.interface_language or "en-US", payload.new_email)
    return ok(services.profile(account))


@console
def check_email_unique(request, ctx):
    payload = body(request, EmailOnlyPayload)
    if services.find_by_email(payload.email) is not None:
        raise bad_request("email_already_in_use", "A user with this email already exists.")
    return success()


# ---------------------------------------------------------------------------- delete account


class DeletePayload(BaseModel):
    token: str
    code: str


class DeleteFeedbackPayload(BaseModel):
    email: str
    feedback: str


@console
def delete_verify(request, ctx):
    account = ctx.account
    if not ratelimit.once_per(f"account_deletion_mail:{account.id}", 60):
        raise ApiError(
            429,
            "email_code_account_deletion_rate_limit_exceeded",
            "Too many account deletion emails have been sent. Please try again in 1 minutes.",
        )
    code = codes.new_code()
    token = codes.issue(
        CODE_KIND_DELETE, {"account_id": str(account.id), "code": code}, settings.ACCOUNT_DELETION_TOKEN_EXPIRY_MINUTES * 60
    )
    tasks.send_account_deletion_verification_code.delay(account.email, code, account.interface_language or "en-US")
    return success(data=token)


@console
def delete_account(request, ctx):
    payload = body(request, DeletePayload)
    data = codes.get(CODE_KIND_DELETE, payload.token)
    if data is None or data["account_id"] != str(ctx.account.id) or data["code"] != payload.code:
        raise bad_request("invalid_account_deletion_code", "Invalid account deletion code.")
    codes.revoke(CODE_KIND_DELETE, payload.token)
    tasks.delete_account_task.delay(str(ctx.account.id))
    return success()


@console
def delete_feedback(request, ctx):
    body(request, DeleteFeedbackPayload)
    # Self-hosted Dify forwards this to its billing service, which a self-hosted install does not
    # run, and answers with an internal error. Same answer here.
    raise internal_error()
