"""Workspace settings of human input v2 (/console/api/workspaces/current/human-input/v2/...) [Hợp đồng:
paths, answers, error codes and texts, validation messages].

Measured on Dify 1.20.0, Community edition (flow ye-human-input):
- no email providers and the six IM providers in custom-app mode; the email channel routes answer 501
- with no IM channel configured: the IM routes answer 404 im_integration_not_configured ("Owner has no
  IM Channel" / "IM Channel is not configured"), an unknown channel "Channel not found.", workspace IM
  overrides 403; payloads are checked first (the pydantic messages of the models below)
- external contacts: create, list, options, read, rename and remove; an unknown contact answers
  "Contact not found" / "External Contact not found", removing one answers 422
"""

import re
import uuid
from typing import Annotated, Literal

from django.http import HttpResponse
from pydantic import BaseModel, ConfigDict, Field

from core.errors import ApiError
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


class ExternalContactUpdate(BaseModel):
    name: str | None = None
    email: str | None = None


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


def _profiles(ctx):
    return HumanInputExternalContactProfile.objects.filter(tenant_id=ctx.tenant.id)


def contact_entity(row: HumanInputExternalContactProfile) -> dict:
    return {"avatar_url": "", "created_at": epoch(row.created_at), "email": row.email, "id": str(row.contact_id), "im_bindings": [],
            "name": row.name, "type": "external"}


def _page(items: list) -> dict:
    return {"data": items, "limit": 20, "page": 1, "total": len(items)}


def _find(ctx, contact_id) -> HumanInputExternalContactProfile | None:
    try:
        uuid.UUID(str(contact_id))
    except ValueError:
        return None
    return _profiles(ctx).filter(contact_id=contact_id).first()


@console
def contacts(request, ctx):
    return ok(_page([contact_entity(r) for r in _profiles(ctx).order_by("normalized_name", "created_at")]))


@console
def contacts_batch(request, ctx):
    q = _check(BatchGetContactsQuery, query_dict(request))
    ids = [i for i in (q.contact_ids or "").split(",") if i]
    return ok({"data": [contact_entity(r) for r in _profiles(ctx).filter(contact_id__in=ids)] if ids else []})


@console
def contact_options(request, ctx):
    rows = _profiles(ctx).order_by("normalized_name", "created_at")
    return ok(_page([{"avatar_url": None, "email": r.email, "id": str(r.contact_id), "im_providers": [], "name": r.name, "type": "external"}
                     for r in rows]))


@console
def contact_options_batch(request, ctx):
    return ok({"data": []})


@console
def contact(request, ctx, contact_id):
    row = _find(ctx, contact_id)
    if row is None:
        raise ApiError(404, "not_found", "Contact not found")
    return ok({"contact": contact_entity(row), "im_binding_details": []})


@console
def external_contacts(request, ctx):
    payload = _check(ExternalContactPayload, json_body(request) or {})
    now = utcnow()
    contact_id = uuid.uuid4()
    HumanInputContactIdentity.objects.create(id=contact_id, subject_type="external", account_id=None, created_at=now, updated_at=now)
    row = HumanInputExternalContactProfile.objects.create(
        contact_id=contact_id, tenant_id=ctx.tenant.id, name=payload.name, normalized_name=_normalized(payload.name), email=payload.email,
        normalized_email=_normalized(payload.email), created_at=now, updated_at=now)
    return ok({"contact": contact_entity(row)})


@console
def external_contact(request, ctx, contact_id):
    row = _find(ctx, contact_id)
    payload = _check(ExternalContactUpdate, json_body(request) or {})
    if row is None:
        raise ApiError(404, "not_found", "External Contact not found")
    if payload.name is not None:
        row.name, row.normalized_name = payload.name, _normalized(payload.name)
    if payload.email is not None:
        row.email, row.normalized_email = payload.email, _normalized(payload.email)
    row.updated_at = utcnow()
    row.save()
    return ok({"contact": contact_entity(row)})


@console
def remove_contacts(request, ctx):
    payload = _check(RemoveContactsPayload, json_body(request) or {})
    rows = {str(r.contact_id): r for r in _profiles(ctx).filter(contact_id__in=[i for i in payload.contact_ids if _find(ctx, i)])}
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
