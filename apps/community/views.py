"""Console routes of services the Community edition does not run, answered as Dify 1.20.0 Community answers them
[Hợp đồng: flow zp].

- notification, billing, compliance, file scan, network access, workflow run archives: a signed-in caller gets 404
  not_found (the route exists; the service behind it is Cloud or Enterprise only). A few routes validate their body
  first (file scan providers and policies).
- evaluation: 404 not_found before the session is even looked at.
- RBAC with RBAC_ENABLED off: the built-in roles and the caller's permissions are answered here; a member's role is
  their workspace role (changing it changes the member's role); every route backed by the enterprise RBAC service
  fails with 500 (no service address is configured), after its body is validated.
- onboarding: the step-by-step tour state of the account.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apps.accounts.models import StepByStepTourState
from apps.workspaces.models import TenantAccountJoin
from core.errors import ApiError, internal_error, not_found
from core.http import console, ok
from core.payload import body, json_body, query_dict, validate
from core.timefmt import utcnow

from . import schemas

DATA = Path(__file__).with_name("data") / "rbac_builtin.json"


@lru_cache(maxsize=1)
def _rbac() -> dict:
    return json.loads(DATA.read_text())


# ------------------------------------------------------------------ services the Community edition does not run


@console
def community_not_found(request, ctx, **kwargs):
    raise not_found()


def evaluation_not_found(request, **kwargs):
    raise not_found()


def _validated_not_found(model):
    @console
    def view(request, ctx, **kwargs):
        body(request, model)
        raise not_found()

    return view


file_scan_policy_put = _validated_not_found(schemas.FileScanPolicyPayload)
file_scan_provider_create = _validated_not_found(schemas.FileScanProviderCreatePayload)


# ------------------------------------------------------------------ RBAC (off)


class _RolesListQuery(BaseModel):
    """Query of the role list [Hợp đồng: its name shows in validation messages]."""

    model_config = ConfigDict(extra="ignore")

    include_owner: int = Field(default=0, ge=0, le=1)
    language: str | None = None
    limit: int | None = Field(default=None, ge=1, le=99999)
    page: int | None = Field(default=None, ge=1)
    reverse: bool | None = None


@console
def rbac_enterprise(request, ctx, **kwargs):
    """A route the enterprise RBAC service answers: without its address configured, the call fails."""
    raise internal_error()


def _rbac_validated(model):
    @console
    def view(request, ctx, **kwargs):
        validate(model, json_body(request), style="pydantic")
        raise internal_error()

    return view


access_policy_create = _rbac_validated(schemas._AccessPolicyCreateRequest)
access_policy_update = _rbac_validated(schemas._AccessPolicyUpdateRequest)
role_upsert = _rbac_validated(schemas._RoleUpsertRequest)
resource_scope = _rbac_validated(schemas._ResourceAccessScopeRequest)


@console
def roles(request, ctx):
    if request.method == "POST":
        validate(schemas._RoleUpsertRequest, json_body(request), style="pydantic")
        raise internal_error()
    q = validate(_RolesListQuery, query_dict(request), style="pydantic")
    rows = list(_rbac()["roles"])
    if q.reverse:
        rows.reverse()
    total = len(rows)
    per_page = q.limit or total
    page = q.page or 1
    data = rows[(page - 1) * per_page: page * per_page] if per_page else rows
    pages = -(-total // per_page) if per_page else 1
    return ok({"data": data, "pagination": {"total_count": total, "per_page": per_page, "current_page": page, "total_pages": pages}})


@console
def my_permissions(request, ctx):
    return ok(_rbac()["owner_permissions"])


def _member_role(tenant_id, role: str) -> dict:
    keys = _rbac()["member_role_permissions"].get(role) or []
    return {"id": role, "tenant_id": str(tenant_id), "type": "", "category": "", "name": role, "description": "", "is_builtin": True,
            "permission_keys": keys, "role_tag": role}


@console
def member_roles(request, ctx, member_id):
    join = TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, account_id=member_id).first()
    if request.method == "PUT":
        role_ids = (json_body(request) or {}).get("role_ids") or []
        if not isinstance(role_ids, list) or len(role_ids) != 1:
            raise ApiError(400, "invalid_param", "Workspace member role update requires exactly one role.")
        role = role_ids[0]
        if join is None or role not in ("admin", "editor", "normal") or join.role == "owner":
            raise ApiError(400, "invalid_param", "")
        join.role = role
        join.save(update_fields=["role"])
    roles = [_member_role(ctx.tenant.id, join.role)] if join is not None else []
    return ok({"account_id": str(member_id), "roles": roles})


# ------------------------------------------------------------------ onboarding: the step-by-step tour


class StepByStepTourStatePatchPayload(BaseModel):
    """[Hợp đồng: the literal order shows in validation messages, flow zp]"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["skip", "complete_task", "uncomplete_task", "enable_current_workspace", "disable_current_workspace"]
    task_id: Literal["home", "studio", "knowledge", "integration"] | None = None

    @model_validator(mode="after")
    def _task(self):
        if self.action in ("complete_task", "uncomplete_task") and not self.task_id:
            raise ValueError("task_id is required for task actions")
        return self


def _tour(row: StepByStepTourState | None) -> dict:
    if row is None:
        return {"first_workspace_id": None, "skipped": False, "completed_task_ids": [], "manually_enabled_workspace_ids": [],
                "manually_disabled_workspace_ids": [], "updated_at": None}
    return {"first_workspace_id": str(row.first_workspace_id) if row.first_workspace_id else None, "skipped": row.skipped,
            "completed_task_ids": list(row.completed_task_ids or []),
            "manually_enabled_workspace_ids": list(row.manually_enabled_workspace_ids or []),
            "manually_disabled_workspace_ids": list(row.manually_disabled_workspace_ids or []),
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


@console
def tour_state(request, ctx):
    row = StepByStepTourState.objects.filter(account_id=ctx.account.id).first()
    if request.method == "GET":
        return ok(_tour(row))
    payload = _tour_payload(request)
    if row is None:
        row = StepByStepTourState(account_id=ctx.account.id, completed_task_ids=[], manually_enabled_workspace_ids=[],
                                  manually_disabled_workspace_ids=[])
    tenant = str(ctx.tenant.id)
    completed = list(row.completed_task_ids or [])
    enabled, disabled = list(row.manually_enabled_workspace_ids or []), list(row.manually_disabled_workspace_ids or [])
    action, task = payload.action, payload.task_id
    before = (completed, enabled, disabled, row.skipped)
    if action == "complete_task" and task not in completed:
        completed = completed + [task]
    elif action == "uncomplete_task":
        completed = [t for t in completed if t != task]
    elif action == "skip":
        row.skipped = True
    elif action == "disable_current_workspace":
        enabled, disabled = [w for w in enabled if w != tenant], [w for w in disabled if w != tenant] + [tenant]
    elif action == "enable_current_workspace":
        disabled, enabled = [w for w in disabled if w != tenant], [w for w in enabled if w != tenant] + [tenant]
        row.skipped = False
    changed = (completed, enabled, disabled, row.skipped) != before or row.pk is None or row._state.adding
    row.completed_task_ids, row.manually_enabled_workspace_ids, row.manually_disabled_workspace_ids = completed, enabled, disabled
    if changed:
        row.updated_at = utcnow()
        row.save()
    return ok(_tour(row))


def _tour_payload(request):
    return validate(StepByStepTourStatePatchPayload, json_body(request))
