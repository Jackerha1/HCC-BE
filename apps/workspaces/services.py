"""Workspace membership and the JSON shapes the console reads for workspaces and members."""

from django.conf import settings

from core.errors import ApiError, unauthorized
from core.timefmt import epoch, utcnow

from .models import Role, Tenant, TenantAccountJoin

ASSIGNABLE_ROLES = (Role.ADMIN, Role.EDITOR, Role.NORMAL)
# Self-hosted, without billing: every workspace reports the sandbox plan in lists.
WORKSPACE_LIST_PLAN = "sandbox"


def current_membership(account_id):
    """(account, tenant, role) for the workspace the account works in now."""
    from apps.accounts.models import Account

    account = Account.objects.filter(id=account_id).first()
    if account is None:
        raise unauthorized("Invalid token.")
    joins = TenantAccountJoin.objects.filter(account_id=account.id)
    join = joins.filter(current=True).first() or joins.order_by("created_at").first()
    if join is None:
        raise ApiError(401, "unauthorized", "Invalid token.")
    if not join.current:
        join.current = True
        join.save(update_fields=["current"])
    tenant = Tenant.objects.get(id=join.tenant_id)
    return account, tenant, join.role


def _brand(tenant: Tenant) -> dict | None:
    """The workspace's brand settings, shown only when CAN_REPLACE_LOGO allows them [Hợp đồng: measured on Dify, flows e
    and zz-otel-endpoints]."""
    from django.conf import settings

    if not settings.CAN_REPLACE_LOGO:
        return None
    from .views import custom_config_view

    return custom_config_view(tenant)


def tenant_info(tenant: Tenant, role: str) -> dict:
    return {
        "id": str(tenant.id),
        "name": tenant.name,
        "plan": None,
        "status": tenant.status,
        "created_at": epoch(tenant.created_at),
        "role": role,
        "in_trial": None,
        "trial_end_reason": None,
        "custom_config": _brand(tenant),
        "trial_credits": None,
        "trial_credits_used": None,
        "trial_credits_exhausted_at": None,
        "next_credit_reset_date": None,
    }


def workspace_list(account_id) -> list[dict]:
    joins = {j.tenant_id: j for j in TenantAccountJoin.objects.filter(account_id=account_id)}
    tenants = Tenant.objects.filter(id__in=joins.keys()).order_by("created_at")
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "plan": WORKSPACE_LIST_PLAN,
            "status": t.status,
            "created_at": epoch(t.created_at),
            "last_opened_at": epoch(joins[t.id].last_opened_at),
            "current": joins[t.id].current,
        }
        for t in tenants
    ]


def switch_workspace(account_id, tenant_id) -> Tenant | None:
    join = TenantAccountJoin.objects.filter(account_id=account_id, tenant_id=tenant_id).first()
    if join is None:
        return None
    TenantAccountJoin.objects.filter(account_id=account_id).exclude(id=join.id).update(current=False)
    join.current = True
    join.last_opened_at = utcnow()
    join.save(update_fields=["current", "last_opened_at"])
    return Tenant.objects.get(id=tenant_id)


def member_dict(account, join) -> dict:
    from apps.accounts.services import avatar_url

    return {
        "id": str(account.id),
        "name": account.name,
        "avatar": account.avatar,
        "avatar_url": avatar_url(account.avatar),
        "email": account.email,
        "last_login_at": epoch(account.last_login_at),
        "last_active_at": epoch(account.last_active_at),
        "created_at": epoch(account.created_at),
        "role": join.role,
        "roles": [{"id": join.role, "name": join.role}],
        "status": account.status,
    }


def members(tenant_id, roles=None) -> list[dict]:
    from apps.accounts.models import Account

    joins = TenantAccountJoin.objects.filter(tenant_id=tenant_id)
    if roles:
        joins = joins.filter(role__in=roles)
    by_account = {j.account_id: j for j in joins}
    accounts = Account.objects.filter(id__in=by_account.keys()).order_by("created_at")
    return [member_dict(a, by_account[a.id]) for a in accounts]


def add_member(tenant_id, account_id, role: str, invited_by=None) -> TenantAccountJoin:
    join, created = TenantAccountJoin.objects.get_or_create(
        tenant_id=tenant_id,
        account_id=account_id,
        defaults={"role": role, "invited_by": invited_by},
    )
    if not TenantAccountJoin.objects.filter(account_id=account_id, current=True).exists():
        join.current = True
        join.save(update_fields=["current"])
    return join


def create_workspace(name: str, owner_id) -> Tenant:
    """A new workspace owned by the account: with its encryption key pair (credentials are stored
    encrypted with it) and, once committed, the default plugins and models of new workspaces."""
    from django.db import transaction

    from core import encryption

    tenant = Tenant.objects.create(name=name)
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])
    TenantAccountJoin.objects.filter(account_id=owner_id).update(current=False)
    TenantAccountJoin.objects.create(tenant_id=tenant.id, account_id=owner_id, role=Role.OWNER, current=True)
    if settings.NEW_USER_DEFAULT_PLUGIN_IDS:
        from apps.plugins.tasks import install_default_plugins

        transaction.on_commit(lambda: install_default_plugins.delay(str(tenant.id)))
    return tenant
