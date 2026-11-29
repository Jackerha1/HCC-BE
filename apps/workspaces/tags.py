"""Tags of a workspace and their bindings to apps, knowledge bases, snippets and skills."""

import uuid
from typing import Annotated

from django.db import transaction
from pydantic import BaseModel, StringConstraints

from apps.applications.models import App
from apps.datasets.models import Dataset
from core.errors import bad_request, forbidden, not_found
from core.http import console, methods, no_content, ok
from core.payload import body, query

from .models import Tag, TagBinding, TagType

TagName = Annotated[str, StringConstraints(min_length=1, max_length=50)]


class ListQuery(BaseModel):
    type: TagType
    keyword: str | None = None


class CreatePayload(BaseModel):
    name: TagName
    type: TagType


class UpdatePayload(BaseModel):
    name: TagName
    type: TagType | None = None


class BindingPayload(BaseModel):
    tag_ids: list[str]
    target_id: str
    type: TagType


def _tag_dict(tag: Tag, count: int) -> dict:
    return {"id": str(tag.id), "name": tag.name, "type": tag.type, "binding_count": str(count)}


def _count(ctx, tag: Tag) -> int:
    return TagBinding.objects.filter(tag_id=tag.id, tenant_id=ctx.tenant.id).count()


def _own_tag(ctx, tag_id) -> Tag:
    tag = Tag.objects.filter(id=tag_id, tenant_id=ctx.tenant.id).first()
    if tag is None:
        raise not_found("Tag not found")
    return tag


def _require_editor(ctx, tag_type: str):
    allowed = ctx.is_dataset_editor if tag_type == TagType.KNOWLEDGE else ctx.is_editor
    if not allowed:
        raise forbidden()


def _name_taken(ctx, name: str, tag_type: str, exclude=None) -> bool:
    tags = Tag.objects.filter(tenant_id=ctx.tenant.id, type=tag_type, name=name)
    if exclude is not None:
        tags = tags.exclude(id=exclude)
    return tags.exists()


@console
def tag_list(request, ctx):
    params = query(request, ListQuery)
    tags = Tag.objects.filter(tenant_id=ctx.tenant.id, type=params.type.value)
    if params.keyword:
        tags = tags.filter(name__icontains=params.keyword)
    return ok([_tag_dict(tag, _count(ctx, tag)) for tag in tags.order_by("-created_at")])


@console
def tag_create(request, ctx):
    payload = body(request, CreatePayload)
    _require_editor(ctx, payload.type.value)
    if _name_taken(ctx, payload.name, payload.type.value):
        raise bad_request("invalid_param", "Tag name already exists")
    tag = Tag.objects.create(tenant_id=ctx.tenant.id, type=payload.type.value, name=payload.name, created_by=ctx.account.id)
    return ok(_tag_dict(tag, 0))


@console
def tag_update(request, ctx, tag_id):
    payload = body(request, UpdatePayload)
    tag = _own_tag(ctx, tag_id)
    _require_editor(ctx, tag.type)
    if _name_taken(ctx, payload.name, tag.type, exclude=tag.id):
        raise bad_request("invalid_param", "Tag name already exists")
    tag.name = payload.name
    tag.save(update_fields=["name"])
    return ok(_tag_dict(tag, _count(ctx, tag)))


@console
def tag_delete(request, ctx, tag_id):
    tag = _own_tag(ctx, tag_id)
    _require_editor(ctx, tag.type)
    with transaction.atomic():
        TagBinding.objects.filter(tag_id=tag.id).delete()
        tag.delete()
    return no_content()


TARGETS: dict[TagType, tuple[type[App] | type[Dataset], str]] = {
    TagType.APP: (App, "App not found"),
    TagType.KNOWLEDGE: (Dataset, "Dataset not found"),
}
# Snippets and skills get their tables in later phases; until then no target of these types exists.
MISSING_TARGETS: dict[TagType, str] = {TagType.SNIPPET: "Snippet not found", TagType.SKILL: "Skill not found"}


def _check_target(ctx, tag_type: TagType, target_id: str):
    try:
        target = uuid.UUID(target_id)
    except ValueError:
        target = None
    if tag_type in MISSING_TARGETS:
        raise not_found(MISSING_TARGETS[tag_type])
    model, message = TARGETS[tag_type]
    if target is None or not model.objects.filter(id=target, tenant_id=ctx.tenant.id).exists():
        raise not_found(message)
    return target


def _own_tag_ids(ctx, tag_ids: list[str], tag_type: str) -> list:
    valid = []
    for value in tag_ids:
        try:
            valid.append(uuid.UUID(value))
        except ValueError:
            continue
    return list(Tag.objects.filter(id__in=valid, tenant_id=ctx.tenant.id, type=tag_type).values_list("id", flat=True))


@console
def bind(request, ctx):
    payload = body(request, BindingPayload)
    _require_editor(ctx, payload.type.value)
    target = _check_target(ctx, payload.type, payload.target_id)
    with transaction.atomic():
        for tag_id in _own_tag_ids(ctx, payload.tag_ids, payload.type.value):
            if not TagBinding.objects.filter(tenant_id=ctx.tenant.id, tag_id=tag_id, target_id=target).exists():
                TagBinding.objects.create(tenant_id=ctx.tenant.id, tag_id=tag_id, target_id=target, created_by=ctx.account.id)
    return ok({"result": "success"})


@console
def unbind(request, ctx):
    payload = body(request, BindingPayload)
    _require_editor(ctx, payload.type.value)
    target = _check_target(ctx, payload.type, payload.target_id)
    TagBinding.objects.filter(
        tenant_id=ctx.tenant.id, target_id=target, tag_id__in=_own_tag_ids(ctx, payload.tag_ids, payload.type.value)
    ).delete()
    return ok({"result": "success"})


tags_view = methods(GET=tag_list, POST=tag_create)
tag_view = methods(PATCH=tag_update, DELETE=tag_delete)
