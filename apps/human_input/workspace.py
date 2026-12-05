"""Workspace settings of human input v2 (/console/api/workspaces/current/human-input/v2/...) [Hợp đồng:
paths, answers, error codes and texts, validation messages].

Measured on Dify 1.20.0, Community edition (flow ye-human-input):
- no email providers and the six IM providers in custom-app mode; the email channel routes answer 501
- with no IM channel configured: the IM routes answer 404 im_integration_not_configured ("Owner has no
  IM Channel" / "IM Channel is not configured"), an unknown channel "Channel not found.", workspace IM
  overrides 403; payloads are checked first (the pydantic messages of the models below)
- external contacts: create, list, options, read, rename and remove; an unknown contact answers
  "Contact not found" / "External Contact not found", removing one answers 422

The Contacts page (spec 05e §4, flow web-contacts): only admins and owners read or change the directory (403 otherwise).
It lists the workspace's members (type `workspace`, one contact identity per account, made when first listed) and its
external contacts, filtered by `group` and by a `keyword` in the name or email, 20 a page. An external contact's email
is unique in the workspace (409), it may carry an uploaded avatar (a signed file-preview URL), and members are removed
from the member management page, not here.
"""

import re
import uuid
from typing import Annotated, Literal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.accounts.models import Account
from apps.accounts.services import avatar_url
from apps.files.models import UploadFile
from apps.workspaces.models import TenantAccountJoin
from core.errors import ApiError, forbidden
from core.http import console, ok
from core.payload import json_body, query_dict, validate
from core.timefmt import epoch, utcnow

from .models import HumanInputContactIdentity, HumanInputExternalContactProfile

IM_PROVIDERS = ("slack", "feishu", "lark", "ding_talk", "ms_teams", "we_com")
NO_IM = "Owner has no IM Channel"
NOT_SUPPORTED = "The server does not support the action requested by the browser."


class _Credentials(BaseModel):
    model_config = ConfigDict(extra="allow")


class SlackCredentials(_Credentials):
    provider: Literal["slack"]


class FeishuCredentials(_Credentials):
    provider: Literal["feishu"]


class LarkCredentials(_Credentials):
    provider: Literal["lark"]


class DingTalkCredentials(_Credentials):
    provider: Literal["ding_talk"]


class MSTeamsCredentials(_Credentials):
    provider: Literal["ms_teams"]


class WeComCredentials(_Credentials):
    provider: Literal["we_com"]


Credentials = Annotated[
    SlackCredentials | FeishuCredentials | LarkCredentials | DingTalkCredentials | MSTeamsCredentials | WeComCredentials,
    Field(discriminator="provider"),
]
SECRET = ConfigDict(extra="forbid", hide_input_in_errors=True)  # these payloads carry credentials: inputs stay out of messages


class IMChannelCreatePayload(BaseModel):
    model_config = SECRET
    credentials: Credentials


class IMChannelTestPayload(BaseModel):
    model_config = SECRET
    credentials: Credentials


class IMChannelUpdatePayload(BaseModel):
    model_config = SECRET
    credentials: Credentials
    expected_config_version: int


class IMChannelReplacementPayload(BaseModel):
    model_config = SECRET
    credentials: Credentials
    expected_config_version: int


class ChannelDeleteQuery(BaseModel):
    model_config = SECRET
    expected_config_version: int


class ListLatestIMSyncRunResultsQuery(BaseModel):
    result: str


class BatchGetContactsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contact_ids: str | None = None


class CreateIMBindingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identity_id: str


class NodeDataMigrationPayload(BaseModel):
    nodes: list


class ExternalContactPayload(BaseModel):
    name: str
    email: str
    avatar: str | None = None


class ExternalContactUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    avatar: str | None = None  # an uploaded file's id; "" takes the avatar away


class ContactsQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    group: Literal["all", "workspace", "external", "platform"] | None = None
    keyword: str | None = None


class RemoveContactsPayload(BaseModel):
    contact_ids: list[str]


def _check(model, data):
    return validate(model, data, style="pydantic")


def _no_im(message: str = NO_IM):
    return ApiError(404, "im_integration_not_configured", message)


# ---------------------------------------------------------------------------- channels


@console
def channel_providers(request, ctx):
    return ok({"email_providers": [], "im_providers": [{"connection_mode": "custom_app", "provider": p} for p in IM_PROVIDERS]})


@console
def channels(request, ctx):
    return ok({"channels": []})


@console
def email_channel(request, ctx, channel_id=None):
    raise ApiError(501, "not_implemented", NOT_SUPPORTED)


@console
def im_channels(request, ctx):
    _check(IMChannelCreatePayload, json_body(request) or {})
    raise _no_im()


@console
def im_channel_test(request, ctx):
    _check(IMChannelTestPayload, json_body(request) or {})
    raise _no_im()


@console
def im_channel(request, ctx, channel_id):
    if request.method == "PUT":
        _check(IMChannelUpdatePayload, json_body(request) or {})
    elif request.method == "DELETE":
        _check(ChannelDeleteQuery, query_dict(request))
    raise ApiError(404, "not_found", "Channel not found.")


@console
def im_channel_replacement(request, ctx, channel_id):
    _check(IMChannelReplacementPayload, json_body(request) or {})
    raise ApiError(404, "not_found", "Channel not found.")


@console
def im_channel_check(request, ctx, channel_id):
    _check(IMChannelUpdatePayload, json_body(request) or {})  # the test of a saved channel takes the update payload (ye)
    raise ApiError(404, "not_found", "Channel not found.")


@console
def im_identities(request, ctx):
    raise _no_im()


@console
def im_sync_runs(request, ctx):
    raise _no_im()


@console
def im_sync_results(request, ctx):
    _check(ListLatestIMSyncRunResultsQuery, query_dict(request))
    raise _no_im()


@console
def node_data_migration(request, ctx):
    _check(NodeDataMigrationPayload, json_body(request) or {})
    return ok({"nodes": []})


def im_callback(request, provider):
    return HttpResponse(status=404)


# ---------------------------------------------------------------------------- contacts


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


DUPLICATE_EMAIL = "An external contact with this email already exists."
MEMBERS_ELSEWHERE = "Workspace members are removed from the member management page."


def _admin(ctx):
    if not ctx.is_admin_or_owner:
        raise forbidden()


def _profiles(ctx):
    return HumanInputExternalContactProfile.objects.filter(tenant_id=ctx.tenant.id)


def _avatar(file_id) -> str:
    return avatar_url(str(file_id)) or "" if file_id else ""


def contact_entity(row: HumanInputExternalContactProfile) -> dict:
    return {"avatar_url": _avatar(row.avatar_file_id), "created_at": epoch(row.created_at), "email": row.email,
            "id": str(row.contact_id), "im_bindings": [], "name": row.name, "type": "external"}


def member_entity(identity: HumanInputContactIdentity, account: Account, join: TenantAccountJoin) -> dict:
    return {"avatar_url": avatar_url(account.avatar) or "", "created_at": epoch(join.created_at), "email": account.email,
            "id": str(identity.id), "im_bindings": [], "name": account.name, "type": "workspace"}


def _members(ctx) -> list[tuple[HumanInputContactIdentity, Account, TenantAccountJoin]]:
    """The workspace's members as contacts; a member without a contact identity yet gets one."""
    joins = {j.account_id: j for j in TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id)}
    accounts = {a.id: a for a in Account.objects.filter(id__in=list(joins))}
    identities = {i.account_id: i for i in HumanInputContactIdentity.objects.filter(account_id__in=list(accounts))}
    now = utcnow()
    for account_id in accounts.keys() - identities.keys():
        try:
            with transaction.atomic():
                identities[account_id] = HumanInputContactIdentity.objects.create(
                    id=uuid.uuid4(), subject_type="account", account_id=account_id, created_at=now, updated_at=now)
        except IntegrityError:  # made meanwhile by another request
            identities[account_id] = HumanInputContactIdentity.objects.get(account_id=account_id)
    return [(identities[a], accounts[a], joins[a]) for a in accounts]


def _page(items: list, page: int = 1, limit: int = 20) -> dict:
    return {"data": items[(page - 1) * limit:page * limit], "limit": limit, "page": page, "total": len(items)}


def _find(ctx, contact_id) -> HumanInputExternalContactProfile | None:
    try:
        uuid.UUID(str(contact_id))
    except ValueError:
        return None
    return _profiles(ctx).filter(contact_id=contact_id).first()


def _find_member(ctx, contact_id):
    try:
        uuid.UUID(str(contact_id))
    except ValueError:
        return None
    return next((m for m in _members(ctx) if str(m[0].id) == str(contact_id)), None)


def _avatar_file(ctx, file_id: str | None):
    """The uploaded file an avatar names: its id, None for no avatar."""
    if not file_id:
        return None
    try:
        found = UploadFile.objects.filter(id=uuid.UUID(file_id), tenant_id=ctx.tenant.id).first()
    except ValueError:
        found = None
    if found is None:
        raise ApiError(404, "file_not_found", "File not found")
    return found.id


def _email_taken(ctx, email: str, exclude=None) -> bool:
    rows = _profiles(ctx).filter(normalized_email=_normalized(email))
    return (rows.exclude(contact_id=exclude) if exclude else rows).exists()


@console
def contacts(request, ctx):
    _admin(ctx)
    q = _check(ContactsQuery, query_dict(request))
    keyword = _normalized(q.keyword or "")
    group = q.group or "all"
    items: list[tuple[str, float, dict]] = []
    if group in ("all", "workspace"):
        for identity, account, join in _members(ctx):
            if keyword and keyword not in _normalized(account.name) and keyword not in _normalized(account.email):
                continue
            items.append((_normalized(account.name), join.created_at.timestamp(), member_entity(identity, account, join)))
    if group in ("all", "external"):
        rows = _profiles(ctx)
        if keyword:
            rows = rows.filter(Q(normalized_name__contains=keyword) | Q(normalized_email__contains=keyword))
        items += [(r.normalized_name, r.created_at.timestamp(), contact_entity(r)) for r in rows]
    items.sort(key=lambda x: (x[0], x[1]))
    return ok(_page([entity for _, _, entity in items], q.page, q.limit))


@console
def contacts_batch(request, ctx):
    q = _check(BatchGetContactsQuery, query_dict(request))
    ids = [i for i in (q.contact_ids or "").split(",") if i]
    return ok({"data": [contact_entity(r) for r in _profiles(ctx).filter(contact_id__in=ids)] if ids else []})


@console
def contact_options(request, ctx):
    rows = _profiles(ctx).order_by("normalized_name", "created_at")
    items = [{"avatar_url": None, "email": r.email, "id": str(r.contact_id), "im_providers": [], "name": r.name, "type": "external"}
             for r in rows]
    return ok({"data": items, "limit": 20, "page": 1, "total": len(items)})


@console
def contact_options_batch(request, ctx):
    return ok({"data": []})


@console
def contact(request, ctx, contact_id):
    _admin(ctx)
    row = _find(ctx, contact_id)
    if row is not None:
        return ok({"contact": contact_entity(row), "im_binding_details": []})
    member = _find_member(ctx, contact_id)
    if member is None:
        raise ApiError(404, "not_found", "Contact not found")
    return ok({"contact": member_entity(*member), "im_binding_details": []})


@console
def external_contacts(request, ctx):
    _admin(ctx)
    payload = _check(ExternalContactPayload, json_body(request) or {})
    avatar = _avatar_file(ctx, payload.avatar)
    if _email_taken(ctx, payload.email):
        raise ApiError(409, "external_contact_email_conflict", DUPLICATE_EMAIL)
    now = utcnow()
    contact_id = uuid.uuid4()
    try:
        with transaction.atomic():
            HumanInputContactIdentity.objects.create(
                id=contact_id, subject_type="external", account_id=None, created_at=now, updated_at=now)
            row = HumanInputExternalContactProfile.objects.create(
                contact_id=contact_id, tenant_id=ctx.tenant.id, name=payload.name, normalized_name=_normalized(payload.name),
                email=payload.email, normalized_email=_normalized(payload.email), avatar_file_id=avatar, created_at=now, updated_at=now)
    except IntegrityError:
        raise ApiError(409, "external_contact_email_conflict", DUPLICATE_EMAIL) from None
    return ok({"contact": contact_entity(row)})


@console
def external_contact(request, ctx, contact_id):
    _admin(ctx)
    row = _find(ctx, contact_id)
    payload = _check(ExternalContactUpdate, json_body(request) or {})
    if row is None:
        raise ApiError(404, "not_found", "External Contact not found")
    if payload.email is not None and _email_taken(ctx, payload.email, exclude=row.contact_id):
        raise ApiError(409, "external_contact_email_conflict", DUPLICATE_EMAIL)
    if payload.name is not None:
        row.name, row.normalized_name = payload.name, _normalized(payload.name)
    if payload.email is not None:
        row.email, row.normalized_email = payload.email, _normalized(payload.email)
    if payload.avatar is not None:
        row.avatar_file_id = _avatar_file(ctx, payload.avatar)
    row.updated_at = utcnow()
    row.save()
    return ok({"contact": contact_entity(row)})


@console
def remove_contacts(request, ctx):
    _admin(ctx)
    payload = _check(RemoveContactsPayload, json_body(request) or {})
    members = {str(m[0].id) for m in _members(ctx)}
    if members & set(payload.contact_ids):
        raise ApiError(400, "invalid_param", MEMBERS_ELSEWHERE)
    known = [i for i in payload.contact_ids if _find(ctx, i)]
    rows = {str(r.contact_id): r for r in _profiles(ctx).filter(contact_id__in=known)}
    if len(rows) != len(set(payload.contact_ids)):
        raise ApiError(422, "unprocessable_entity", "one or more Contacts are unavailable")
    for contact_id, row in rows.items():
        row.delete()
        HumanInputContactIdentity.objects.filter(id=contact_id).delete()
    return ok({"removed_contact_ids": list(payload.contact_ids)})


@console
def im_bindings(request, ctx, contact_id):
    if request.method == "PUT":
        _check(CreateIMBindingRequest, json_body(request) or {})
    raise _no_im("IM Channel is not configured")


@console
def im_override(request, ctx, contact_id):
    raise ApiError(403, "workspace_im_override_not_allowed", "Workspace IM overrides require centrally managed bindings.")



@console
def not_in_edition(request, ctx, *args, **kwargs):
    """Routes of other editions (organization candidates, platform contacts): the console's JSON 404 (ye)."""
    from core.errors import NOT_FOUND_MESSAGE

    raise ApiError(404, "not_found", NOT_FOUND_MESSAGE)
