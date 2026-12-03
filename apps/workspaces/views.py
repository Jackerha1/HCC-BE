"""Workspace, member and workspace-settings routes of the console."""

import json
import uuid

from django.conf import settings
from django.db import transaction
from pydantic import BaseModel, ConfigDict, Field

from apps.accounts import tasks as account_tasks
from apps.accounts.models import Account, AccountStatus
from apps.accounts.services import create_account, find_by_email, normalize_email
from apps.accounts.views import CODE_KIND_INVITE, LOGIN_FAILURE_LIMIT
from apps.files.services import save_upload
from core import auth, codes, ratelimit, validators
from core.errors import ApiError, bad_request, forbidden, not_found
from core.http import console, ok, success
from core.payload import body

from . import services
from .models import Role, TenantAccountJoin

CODE_KIND_OWNER_TRANSFER = "owner_transfer"


# ============================================================================ workspaces


@console
def workspace_list(request, ctx):
    return ok({"workspaces": services.workspace_list(ctx.account.id)})


def all_workspaces(request):
    """Every workspace of the install, for the ADMIN_API_KEY holder."""
    if not auth.admin_api_key_valid(request):
        raise auth.AdminKeyError()
    from .models import Tenant

    page = max(int(request.GET.get("page", 1) or 1), 1)
    limit = min(max(int(request.GET.get("limit", 20) or 20), 1), 100)
    tenants = Tenant.objects.order_by("-created_at")
    total = tenants.count()
    rows = [
        {"id": str(t.id), "name": t.name, "status": t.status, "plan": services.WORKSPACE_LIST_PLAN}
        for t in tenants[(page - 1) * limit : page * limit]
    ]
    return ok({"data": rows, "has_more": page * limit < total, "limit": limit, "page": page, "total": total})


class SwitchPayload(BaseModel):
    model_config = ConfigDict(title="SwitchWorkspacePayload")
    tenant_id: str


@console
def switch(request, ctx):
    payload = body(request, SwitchPayload, style="pydantic")
    try:
        tenant_id = uuid.UUID(payload.tenant_id)
    except ValueError:
        raise ApiError(403, "account_not_link_tenant", "Account not link tenant") from None
    tenant = services.switch_workspace(ctx.account.id, tenant_id)
    if tenant is None:
        raise ApiError(403, "account_not_link_tenant", "Account not link tenant")
    role = TenantAccountJoin.objects.get(account_id=ctx.account.id, tenant_id=tenant.id).role
    return success(new_tenant=services.tenant_info(tenant, role))


class WorkspaceInfoPayload(BaseModel):
    model_config = ConfigDict(title="WorkspaceInfoPayload")
    name: str


@console
def info(request, ctx):
    payload = body(request, WorkspaceInfoPayload, style="pydantic")
    if not ctx.is_admin_or_owner:
        raise forbidden()
    ctx.tenant.name = payload.name
    ctx.tenant.save(update_fields=["name"])
    return success(tenant=services.tenant_info(ctx.tenant, ctx.role))


@console
def summary(request, ctx):
    return ok({"id": str(ctx.tenant.id), "name": ctx.tenant.name, "role": ctx.role, "plan": None, "credits": None})


@console
def permission(request, ctx):
    # Workspace permission settings belong to the enterprise edition; self-hosted answers 404.
    raise not_found()


# ============================================================================ custom config


class CustomConfigPayload(BaseModel):
    remove_webapp_brand: bool | None = None
    replace_webapp_logo: str | None = None


def custom_config_view(tenant) -> dict:
    config = tenant.custom_config_dict
    logo = config.get("replace_webapp_logo")
    base = (settings.FILES_URL or "").rstrip("/")
    return {
        "remove_webapp_brand": bool(config.get("remove_webapp_brand", False)),
        "replace_webapp_logo": f"{base}/files/workspaces/{tenant.id}/webapp-logo" if logo else None,
    }


@console
def custom_config_get(request, ctx):
    return ok(custom_config_view(ctx.tenant))


@console
def custom_config_post(request, ctx):
    payload = body(request, CustomConfigPayload)
    if not ctx.is_admin_or_owner:
        raise forbidden()
    config = ctx.tenant.custom_config_dict
    config = {"remove_webapp_brand": config.get("remove_webapp_brand", False), "replace_webapp_logo": config.get("replace_webapp_logo")}
    if payload.remove_webapp_brand is not None:
        config["remove_webapp_brand"] = payload.remove_webapp_brand
    if payload.replace_webapp_logo is not None:
        config["replace_webapp_logo"] = payload.replace_webapp_logo
    ctx.tenant.custom_config = json.dumps(config)
    ctx.tenant.save(update_fields=["custom_config"])
    return success(tenant=services.tenant_info(ctx.tenant, ctx.role))


LOGO_EXTENSIONS = ("svg", "png")


@console
def webapp_logo_upload(request, ctx):
    upload = request.FILES.get("file")
    if upload is None or not upload.name:
        raise bad_request("no_file_uploaded", "Please upload your file.")
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in LOGO_EXTENSIONS:
        raise ApiError(415, "unsupported_file_type", "File type not allowed.")
    file = save_upload(ctx, upload.name, upload.read(), upload.content_type)
    return ok({"id": str(file.id)}, status=201)


# ============================================================================ members


@console
def member_list(request, ctx):
    return ok({"accounts": services.members(ctx.tenant.id)})


@console
def dataset_operators(request, ctx):
    return ok({"accounts": services.members(ctx.tenant.id, roles=[Role.DATASET_OPERATOR])})


class InvitePayload(BaseModel):
    model_config = ConfigDict(title="MemberInvitePayload")
    emails: list[validators.EmailStr] = Field(min_length=1)
    role: str
    language: str | None = None


def _invite_url(email: str, token: str) -> str:
    return account_tasks.invite_url(email, token)


@console
def invite(request, ctx):
    payload = body(request, InvitePayload, style="pydantic")
    if payload.role not in (Role.ADMIN, Role.EDITOR, Role.NORMAL):
        raise bad_request("invalid_role", "Invalid role.")
    if not ctx.is_admin_or_owner:
        raise forbidden("No permission to invite member.")
    results = []
    for email in payload.emails:
        if normalize_email(email) == normalize_email(ctx.account.email):
            results.append({"email": email, "status": "failed", "message": "Cannot operate self."})
            continue
        with transaction.atomic():
            account = find_by_email(email)
            if account is None:
                account = create_account(email, email.split("@")[0], language=payload.language or "en-US", status=AccountStatus.PENDING)
            join = TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, account_id=account.id).first()
            if join is not None and account.status != AccountStatus.PENDING:
                results.append({"email": email, "status": "failed", "message": "Member already in workspace."})
                continue
            if join is None:
                services.add_member(ctx.tenant.id, account.id, payload.role, invited_by=ctx.account.id)
        token = codes.issue(
            CODE_KIND_INVITE,
            {"account_id": str(account.id), "email": account.email, "workspace_id": str(ctx.tenant.id)},
            settings.INVITE_EXPIRY_HOURS * 3600,
        )
        url = _invite_url(account.email, token)
        account_tasks.send_invite_member_mail_task.delay(
            payload.language or "en-US", account.email, token, ctx.account.name, ctx.tenant.name
        )
        results.append({"email": email, "status": "success", "url": url})
    return ok({"result": "success", "invitation_results": results, "tenant_id": str(ctx.tenant.id)}, status=201)


class RolePayload(BaseModel):
    role: str


def _member(ctx, member_id) -> tuple[Account, TenantAccountJoin]:
    account = Account.objects.filter(id=member_id).first()
    if account is None:
        raise not_found()
    join = TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, account_id=account.id).first()
    if join is None:
        raise ApiError(404, "member_not_found", "Member not in tenant.")
    return account, join


@console
def update_role(request, ctx, member_id):
    payload = body(request, RolePayload)
    if payload.role not in (Role.OWNER, Role.ADMIN, Role.EDITOR, Role.NORMAL):
        raise bad_request("invalid_role", "Invalid role.")
    if str(member_id) == str(ctx.account.id):
        raise bad_request("cannot_operate_self", "Cannot operate self.")
    account, join = _member(ctx, member_id)
    if not ctx.is_admin_or_owner or (join.role == Role.OWNER and not ctx.is_owner):
        raise forbidden("No permission to update member.")
    with transaction.atomic():
        if payload.role == Role.OWNER:
            # Giving the owner role hands the workspace over; the previous owner keeps "normal".
            if not ctx.is_owner:
                raise forbidden("No permission to update member.")
            TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, role=Role.OWNER).update(role=Role.NORMAL)
        join.role = payload.role
        join.save(update_fields=["role"])
    return success()


@console
def remove_member(request, ctx, member_id):
    if str(member_id) == str(ctx.account.id):
        raise bad_request("cannot_operate_self", "Cannot operate self.")
    account, join = _member(ctx, member_id)
    if not ctx.is_admin_or_owner or join.role == Role.OWNER:
        raise forbidden("No permission to remove member.")
    with transaction.atomic():
        join.delete()
        if account.status == AccountStatus.PENDING and not TenantAccountJoin.objects.filter(account_id=account.id).exists():
            account.delete()
        elif not TenantAccountJoin.objects.filter(account_id=account.id, current=True).exists():
            other = TenantAccountJoin.objects.filter(account_id=account.id).order_by("created_at").first()
            if other:
                other.current = True
                other.save(update_fields=["current"])
    return success(tenant_id=str(ctx.tenant.id))


# ============================================================================ owner transfer


class TransferMailPayload(BaseModel):
    language: str | None = None


class TransferCheckPayload(BaseModel):
    code: str
    token: str


class TransferPayload(BaseModel):
    token: str


def _transfer_lock_key(ctx) -> str:
    return f"owner_transfer_error:{ctx.account.id}"


@console
def send_owner_transfer_mail(request, ctx):
    payload = body(request, TransferMailPayload)
    if not ctx.is_owner:
        raise forbidden("Only the workspace owner can transfer ownership.")
    if not ratelimit.once_per(f"owner_transfer_mail:{ctx.account.id}", 60):
        raise ApiError(
            429, "owner_transfer_rate_limit_exceeded", "Too many owner transfer emails have been sent. Please try again in 1 minutes."
        )
    code = codes.new_code()
    token = codes.issue(
        CODE_KIND_OWNER_TRANSFER,
        {"account_id": str(ctx.account.id), "tenant_id": str(ctx.tenant.id), "code": code, "phase": "send"},
        settings.OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES * 60,
    )
    account_tasks.send_owner_transfer_confirm_task.delay(payload.language or "en-US", ctx.account.email, code, ctx.tenant.name)
    return success(data=token)


@console
def owner_transfer_check(request, ctx):
    payload = body(request, TransferCheckPayload)
    if ratelimit.hits(_transfer_lock_key(ctx)) > LOGIN_FAILURE_LIMIT:
        raise ApiError(429, "owner_transfer_limit", "Too many failed owner transfer attempts. Please try again in 24 hours.")
    data = codes.get(CODE_KIND_OWNER_TRANSFER, payload.token)
    if data is None or data["account_id"] != str(ctx.account.id) or data.get("phase") != "send":
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    if data["code"] != payload.code:
        ratelimit.hit(_transfer_lock_key(ctx), settings.OWNER_TRANSFER_LOCKOUT_DURATION)
        raise bad_request("email_code_error", "Email code is invalid or expired.")
    codes.revoke(CODE_KIND_OWNER_TRANSFER, payload.token)
    ratelimit.reset(_transfer_lock_key(ctx))
    token = codes.issue(CODE_KIND_OWNER_TRANSFER, {**data, "phase": "verified"}, settings.OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES * 60)
    return ok({"is_valid": True, "email": ctx.account.email, "token": token})


@console
def owner_transfer(request, ctx, member_id):
    payload = body(request, TransferPayload)
    if str(member_id) == str(ctx.account.id):
        raise bad_request("cannot_transfer_owner_to_self", "You cannot transfer ownership to yourself.")
    data = codes.get(CODE_KIND_OWNER_TRANSFER, payload.token)
    if data is None or data.get("phase") != "verified" or data["account_id"] != str(ctx.account.id):
        raise bad_request("invalid_or_expired_token", "The token is invalid or has expired.")
    if not ctx.is_owner:
        raise forbidden("Only the workspace owner can transfer ownership.")
    account, join = _member(ctx, member_id)
    with transaction.atomic():
        codes.revoke(CODE_KIND_OWNER_TRANSFER, payload.token)
        TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, account_id=ctx.account.id).update(role=Role.ADMIN)
        join.role = Role.OWNER
        join.save(update_fields=["role"])
    language = ctx.account.interface_language or "en-US"
    account_tasks.send_old_owner_transfer_notify_email_task.delay(language, ctx.account.email, ctx.tenant.name, account.email)
    account_tasks.send_new_owner_transfer_notify_email_task.delay(language, account.email, ctx.tenant.name)
    return success()
