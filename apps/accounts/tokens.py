"""Personal access tokens of the signed-in account (/console/api/account/personal-access-token*)."""

import hashlib
import os
import secrets
import time
import uuid
from datetime import timedelta
from typing import Literal

from django.db import transaction
from pydantic import BaseModel, ConfigDict, Field

from apps.applications.models import App
from apps.datasets.models import Dataset
from apps.workspaces.models import Tenant, TenantAccountJoin
from core.errors import ApiError, not_found
from core.http import console, methods, no_content, ok
from core.payload import body, query
from core.timefmt import iso_z, utcnow

from .models import PersonalAccessToken, PersonalAccessTokenResource, PersonalAccessTokenWorkspace

SECRET_PREFIX = "dpat"
EXPIRATION_DAYS = {"30_days": 30, "90_days": 90, "180_days": 180, "365_days": 365, "never": None}
NOT_FOUND = "Personal access token not found."


def uuid7() -> uuid.UUID:
    """Time-ordered id (RFC 9562 version 7): 48-bit Unix milliseconds, then random bits."""
    value = (int(time.time() * 1000) & ((1 << 48) - 1)) << 80 | int.from_bytes(os.urandom(10), "big")
    value = (value & ~(0xF << 76)) | (0x7 << 76)
    value = (value & ~(0x3 << 62)) | (0x2 << 62)
    return uuid.UUID(int=value)


class ResourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_type: Literal["app", "dataset", "app_deployment"]
    resource_id: str


class ResourceScope(BaseModel):
    model_config = ConfigDict(extra="forbid", title="PersonalAccessTokenResourceScopePayload")
    mode: Literal["all", "selected", "none"] = "all"
    resources: list[ResourceRef] = Field(default_factory=list)


class WorkspaceScope(BaseModel):
    model_config = ConfigDict(extra="forbid", title="PersonalAccessTokenWorkspaceScopePayload")
    mode: Literal["all", "selected", "none"] = "all"
    workspace_ids: list[str] = Field(default_factory=list)


class CreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    expiration: Literal["30_days", "90_days", "180_days", "365_days", "never"] = "90_days"
    resource_scope: ResourceScope | None = None
    workspace_scope: WorkspaceScope | None = None


class UpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    resource_scope: ResourceScope | None = None
    workspace_scope: WorkspaceScope | None = None
    version: int


class PageQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


def _status(token: PersonalAccessToken) -> str:
    if token.revoked_at:
        return "revoked"
    if token.expires_at and token.expires_at <= utcnow():
        return "expired"
    return "active"


def _token_dict(token: PersonalAccessToken) -> dict:
    resources = PersonalAccessTokenResource.objects.filter(token_id=token.id)
    workspaces = PersonalAccessTokenWorkspace.objects.filter(token_id=token.id)
    return {
        "id": str(token.id),
        "name": token.name,
        "secret_last_four": token.secret_last_four,
        "created_at": iso_z(token.created_at),
        "expires_at": iso_z(token.expires_at),
        "last_used_at": iso_z(token.last_used_at),
        "resource_count": resources.count(),
        "workspace_count": workspaces.count(),
        "unavailable_count": sum(1 for r in resources if not _resource_available(r)),
        "resource_scope_mode": token.resource_scope_mode,
        "workspace_scope_mode": token.workspace_scope_mode,
        "status": _status(token),
        "version": token.version,
    }


def _resource_available(ref: PersonalAccessTokenResource) -> bool:
    model = Dataset if ref.resource_type == "dataset" else App
    return model.objects.filter(id=ref.resource_id, tenant_id=ref.workspace_id).exists()


def _detail(token: PersonalAccessToken) -> dict:
    resources = [
        {
            "resource_type": r.resource_type,
            "resource_id": str(r.resource_id),
            "workspace_id": str(r.workspace_id),
            "display_name": r.display_name_snapshot,
            "workspace_name": r.workspace_name_snapshot,
            "available": _resource_available(r),
            "reason": None if _resource_available(r) else "resource_not_found",
        }
        for r in PersonalAccessTokenResource.objects.filter(token_id=token.id).order_by("created_at")
    ]
    workspaces = [
        {
            "workspace_id": str(w.workspace_id),
            "display_name": w.display_name_snapshot,
            "available": TenantAccountJoin.objects.filter(account_id=token.account_id, tenant_id=w.workspace_id).exists(),
        }
        for w in PersonalAccessTokenWorkspace.objects.filter(token_id=token.id).order_by("created_at")
    ]
    return {"token": _token_dict(token), "resources": resources, "workspaces": workspaces}


def _owned(ctx, token_id, include_revoked=False) -> PersonalAccessToken:
    tokens = PersonalAccessToken.objects.filter(id=token_id, account_id=ctx.account.id)
    if not include_revoked:
        tokens = tokens.filter(revoked_at__isnull=True)
    token = tokens.first()
    if token is None:
        raise not_found(NOT_FOUND)
    return token


def _joined_workspaces(account_id) -> dict:
    joins = {j.tenant_id: j for j in TenantAccountJoin.objects.filter(account_id=account_id)}
    return {t.id: (t, joins[t.id]) for t in Tenant.objects.filter(id__in=joins.keys()).order_by("created_at")}


def _apply_scopes(ctx, token: PersonalAccessToken, resource_scope: ResourceScope | None, workspace_scope: WorkspaceScope | None):
    now = utcnow()
    joined = _joined_workspaces(ctx.account.id)
    if resource_scope is not None:
        token.resource_scope_mode = resource_scope.mode
        PersonalAccessTokenResource.objects.filter(token_id=token.id).delete()
        for ref in resource_scope.resources if resource_scope.mode == "selected" else []:
            model = Dataset if ref.resource_type == "dataset" else App
            item = model.objects.filter(id=ref.resource_id, tenant_id__in=joined.keys()).first()
            if item is None:
                raise not_found("App not found." if model is App else "Dataset not found.")
            tenant = joined[item.tenant_id][0]
            PersonalAccessTokenResource.objects.create(
                id=uuid7(),
                token_id=token.id,
                resource_id=item.id,
                resource_type=ref.resource_type,
                workspace_id=tenant.id,
                display_name_snapshot=item.name,
                workspace_name_snapshot=tenant.name,
                created_at=now,
                updated_at=now,
            )
    if workspace_scope is not None:
        token.workspace_scope_mode = workspace_scope.mode
        PersonalAccessTokenWorkspace.objects.filter(token_id=token.id).delete()
        for workspace_id in workspace_scope.workspace_ids if workspace_scope.mode == "selected" else []:
            found = next((v for k, v in joined.items() if str(k) == workspace_id), None)
            if found is None:
                raise ApiError(403, "account_not_link_tenant", "Account not link tenant")
            PersonalAccessTokenWorkspace.objects.create(
                id=uuid7(), token_id=token.id, workspace_id=found[0].id, display_name_snapshot=found[0].name, created_at=now, updated_at=now
            )


@console
def list_tokens(request, ctx):
    params = query(request, PageQuery)
    tokens = PersonalAccessToken.objects.filter(account_id=ctx.account.id, revoked_at__isnull=True).order_by("-created_at")
    total = tokens.count()
    page = tokens[(params.page - 1) * params.limit : params.page * params.limit]
    return ok(
        {
            "data": [_token_dict(t) for t in page],
            "page": params.page,
            "limit": params.limit,
            "total": total,
            "has_more": params.page * params.limit < total,
        }
    )


@console
def create_token(request, ctx):
    payload = body(request, CreatePayload)
    token_id = uuid7()
    secret = f"{SECRET_PREFIX}_{token_id.hex}_{secrets.token_urlsafe(32)}"
    now = utcnow()
    days = EXPIRATION_DAYS[payload.expiration]
    with transaction.atomic():
        token = PersonalAccessToken(
            id=token_id,
            account_id=ctx.account.id,
            name=payload.name,
            secret_digest=hashlib.sha256(secret.encode()).hexdigest(),
            secret_last_four=secret[-4:],
            expires_at=now + timedelta(days=days) if days else None,
            resource_scope_mode="all",
            workspace_scope_mode="all",
            version=1,
            created_at=now,
            updated_at=now,
        )
        token.save()
        _apply_scopes(ctx, token, payload.resource_scope, payload.workspace_scope)
        token.save()
    return ok({**_token_dict(token), "secret": secret}, status=201)


@console
def get_token(request, ctx, token_id):
    return ok(_detail(_owned(ctx, token_id)))


@console
def update_token(request, ctx, token_id):
    payload = body(request, UpdatePayload)
    with transaction.atomic():
        token = (
            PersonalAccessToken.objects.select_for_update().filter(id=token_id, account_id=ctx.account.id, revoked_at__isnull=True).first()
        )
        if token is None:
            raise not_found(NOT_FOUND)
        if token.version != payload.version:
            raise ApiError(409, "conflict", "Personal access token changed; reload before saving.")
        if payload.name is not None:
            token.name = payload.name
        _apply_scopes(ctx, token, payload.resource_scope, payload.workspace_scope)
        token.version += 1
        token.updated_at = utcnow()
        token.save()
    return ok(_detail(token))


@console
def delete_token(request, ctx, token_id):
    token = _owned(ctx, token_id, include_revoked=True)
    if token.revoked_at is None:
        token.revoked_at = utcnow()
        token.updated_at = token.revoked_at
        token.save(update_fields=["revoked_at", "updated_at"])
    return no_content()


@console
def token_workspaces(request, ctx):
    data = [
        {"workspace_id": str(t.id), "display_name": t.name, "available": True, "reason": None, "role": join.role}
        for t, join in _joined_workspaces(ctx.account.id).values()
    ]
    return ok({"data": data, "next_cursor": None, "has_more": False})


@console
def token_resources(request, ctx):
    data = []
    for tenant, _join in _joined_workspaces(ctx.account.id).values():
        items = [(kind, item) for kind, model in (("dataset", Dataset), ("app", App)) for item in model.objects.filter(tenant_id=tenant.id)]
        # Apps and knowledge bases of a workspace are listed together, by name.
        for kind, item in sorted(items, key=lambda pair: pair[1].name):
            data.append(
                {
                    "resource_type": kind,
                    "resource_id": str(item.id),
                    "workspace_id": str(tenant.id),
                    "display_name": item.name,
                    "workspace_name": tenant.name,
                    "available": True,
                    "reason": None,
                    "parent_app_id": None,
                    "app_deployments": [],
                }
            )
    return ok({"data": data, "next_cursor": None, "has_more": False})


tokens_view = methods(GET=list_tokens, POST=create_token)
token_view = methods(GET=get_token, PATCH=update_token, DELETE=delete_token)
