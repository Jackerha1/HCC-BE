"""Service API keys of apps and knowledge bases, and workspace resource access tokens."""

import enum
import secrets
import string
import uuid

from django.db import transaction
from pydantic import BaseModel, Field

from apps.applications.models import App
from apps.datasets.models import Dataset, DatasetApiTokenBinding
from core.errors import ApiError, forbidden, not_found
from core.http import console, methods, no_content, ok
from core.payload import body, query
from core.timefmt import epoch

from .models import ApiToken, ResourceAccessToken, ResourceAccessTokenRelation

MAX_KEYS_PER_RESOURCE = 10
KEY_ALPHABET = string.ascii_letters + string.digits


def _random_key(prefix: str) -> str:
    return prefix + "".join(secrets.choice(KEY_ALPHABET) for _ in range(24))


def _mask(token: str, head: int) -> str:
    return f"{token[:head]}...{token[-4:]}"


# ============================================================================ app and dataset keys


def _app(ctx, app_id) -> App:
    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id).first()
    if app is None:
        raise not_found("App not found.")
    return app


def _dataset(ctx, dataset_id) -> Dataset:
    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=ctx.tenant.id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    return dataset


def _key_dict(key: ApiToken, *, dataset_ids=(), masked=False) -> dict:
    return {
        "id": str(key.id),
        "type": key.type,
        "token": _mask(key.token, 5) if masked else key.token,
        "dataset_ids": [str(d) for d in dataset_ids],
        "knowledge_space_ids": [],
        "last_used_at": epoch(key.last_used_at),
        "created_at": epoch(key.created_at),
    }


def _require_editor(ctx):
    if not ctx.is_editor:
        raise forbidden()


@console
def app_keys(request, ctx, resource_id):
    app = _app(ctx, resource_id)
    keys = ApiToken.objects.filter(app_id=app.id, type="app").order_by("created_at")
    return ok({"data": [_key_dict(k) for k in keys]})


@console
def app_key_create(request, ctx, resource_id):
    app = _app(ctx, resource_id)
    _require_editor(ctx)
    if ApiToken.objects.filter(app_id=app.id, type="app").count() >= MAX_KEYS_PER_RESOURCE:
        raise ApiError(400, "max_keys_exceeded", f"Cannot create more than {MAX_KEYS_PER_RESOURCE} API keys for this resource type.")
    key = ApiToken.objects.create(app_id=app.id, tenant_id=ctx.tenant.id, type="app", token=_random_key("app-"))
    return ok(_key_dict(key), status=201)


@console
def app_key_delete(request, ctx, resource_id, api_key_id):
    app = _app(ctx, resource_id)
    _require_editor(ctx)
    deleted, _ = ApiToken.objects.filter(id=api_key_id, app_id=app.id, type="app").delete()
    if not deleted:
        raise not_found("API key not found")
    return no_content()


def _dataset_keys(dataset):
    ids = DatasetApiTokenBinding.objects.filter(dataset_id=dataset.id, resource_type="dataset").values_list("api_token_id", flat=True)
    return ApiToken.objects.filter(id__in=list(ids), type="dataset").order_by("created_at")


@console
def dataset_keys(request, ctx, resource_id):
    dataset = _dataset(ctx, resource_id)
    return ok({"data": [_key_dict(k, dataset_ids=[dataset.id], masked=True) for k in _dataset_keys(dataset)]})


@console
def dataset_key_create(request, ctx, resource_id):
    dataset = _dataset(ctx, resource_id)
    if not ctx.is_dataset_editor:
        raise forbidden()
    if _dataset_keys(dataset).count() >= MAX_KEYS_PER_RESOURCE:
        raise ApiError(400, "max_keys_exceeded", f"Cannot create more than {MAX_KEYS_PER_RESOURCE} API keys for this resource type.")
    with transaction.atomic():
        key = ApiToken.objects.create(tenant_id=ctx.tenant.id, type="dataset", token=_random_key("ds-"))
        DatasetApiTokenBinding.objects.create(api_token=key, dataset=dataset, resource_type="dataset")
    return ok(_key_dict(key, dataset_ids=[dataset.id]), status=201)


@console
def dataset_key_delete(request, ctx, resource_id, api_key_id):
    dataset = _dataset(ctx, resource_id)
    if not ctx.is_dataset_editor:
        raise forbidden()
    key = _dataset_keys(dataset).filter(id=api_key_id).first()
    if key is None:
        raise not_found("API key not found")
    key.delete()  # its binding rows go with it (ON DELETE CASCADE)
    return no_content()


app_keys_view = methods(GET=app_keys, POST=app_key_create)
dataset_keys_view = methods(GET=dataset_keys, POST=dataset_key_create)


# ============================================================================ resource access tokens


class ResourceKind(enum.StrEnum):
    APP = "app"
    KNOWLEDGE = "knowledge"


class ResourceRef(BaseModel):
    type: ResourceKind
    id: str


class CreateTokenPayload(BaseModel):
    name: str
    resources: list[ResourceRef] = Field(min_length=1)


class PageQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


TOKEN_NOT_FOUND = "Resource access token not found."


def _as_uuid(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _resolve(ctx, refs: list[ResourceRef]) -> list[tuple[str, App | Dataset]]:
    resolved: list[tuple[str, App | Dataset]] = []
    for ref in refs:
        model: type[App] | type[Dataset]
        model, missing = (App, "App not found.") if ref.type == ResourceKind.APP else (Dataset, "Knowledge base not found.")
        item_id = _as_uuid(ref.id)
        item = model.objects.filter(id=item_id, tenant_id=ctx.tenant.id).first() if item_id else None
        if item is None:
            raise not_found(missing)
        resolved.append((ref.type.value, item))
    return resolved


def _rows(token: ResourceAccessToken, *, plain: str | None = None) -> list[dict]:
    relations = sorted(ResourceAccessTokenRelation.objects.filter(token_id=token.id), key=lambda r: r.resource_type, reverse=True)
    apps = {a.id: a.name for a in App.objects.filter(id__in=[r.app_id for r in relations if r.app_id])}
    datasets = {d.id: d.name for d in Dataset.objects.filter(id__in=[r.dataset_id for r in relations if r.dataset_id])}
    rows = []
    for relation in relations:
        resource_id = relation.app_id if relation.resource_type == "app" else relation.dataset_id
        rows.append(
            {
                "token_id": str(token.id),
                "relation_id": str(relation.id),
                "name": token.name,
                "track_id": token.track_id,
                "token": plain,
                "masked_token": _mask(token.token, 8),
                "resource_type": relation.resource_type,
                "resource_id": str(resource_id),
                "resource_name": (apps if relation.resource_type == "app" else datasets).get(resource_id),
                "created_at": epoch(token.created_at),
                "last_used_at": epoch(token.last_used_at),
            }
        )
    return rows


def _set_relations(token: ResourceAccessToken, resolved):
    wanted = {(kind, item.id) for kind, item in resolved}
    for relation in ResourceAccessTokenRelation.objects.filter(token_id=token.id):
        key = (relation.resource_type, relation.app_id if relation.resource_type == "app" else relation.dataset_id)
        if key in wanted:
            wanted.discard(key)
        else:
            relation.delete()
    for kind, item_id in wanted:
        ResourceAccessTokenRelation.objects.create(
            token_id=token.id,
            resource_type=kind,
            app_id=item_id if kind == "app" else None,
            dataset_id=item_id if kind == "knowledge" else None,
        )


@console
def resource_tokens(request, ctx):
    params = query(request, PageQuery)
    tokens = ResourceAccessToken.objects.filter(tenant_id=ctx.tenant.id).order_by("-created_at")
    total = tokens.count()
    data = [row for token in tokens[(params.page - 1) * params.limit : params.page * params.limit] for row in _rows(token)]
    return ok({"data": data, "page": params.page, "limit": params.limit, "total": total, "has_more": params.page * params.limit < total})


@console
def resource_token_create(request, ctx):
    payload = body(request, CreateTokenPayload)
    if not ctx.is_editor:
        raise forbidden()
    resolved = _resolve(ctx, payload.resources)
    plain = f"sk-{uuid.uuid4()}"
    with transaction.atomic():
        token = ResourceAccessToken.objects.create(
            tenant_id=ctx.tenant.id, name=payload.name, track_id=uuid.uuid4().hex, token=plain, created_by=ctx.account.id
        )
        _set_relations(token, resolved)
    return ok({"token": plain, "data": _rows(token, plain=plain)}, status=201)


@console
def resource_token_update(request, ctx, token_id):
    payload = body(request, CreateTokenPayload)
    token = ResourceAccessToken.objects.filter(id=token_id, tenant_id=ctx.tenant.id).first()
    if token is None:
        raise not_found(TOKEN_NOT_FOUND)
    if not ctx.is_editor:
        raise forbidden()
    resolved = _resolve(ctx, payload.resources)
    with transaction.atomic():
        token.name = payload.name
        token.save(update_fields=["name"])
        _set_relations(token, resolved)
    rows = _rows(token)
    return ok({"data": rows, "page": 1, "limit": len(rows), "total": len(rows), "has_more": False})


@console
def resource_token_relation_delete(request, ctx, token_id, relation_id):
    token = ResourceAccessToken.objects.filter(id=token_id, tenant_id=ctx.tenant.id).first()
    if token is None or not ResourceAccessTokenRelation.objects.filter(id=relation_id, token_id=token.id).exists():
        raise not_found(TOKEN_NOT_FOUND)
    if not ctx.is_editor:
        raise forbidden()
    with transaction.atomic():
        # Removing a token's relation revokes the token itself (all of its relations go).
        ResourceAccessTokenRelation.objects.filter(token_id=token.id).delete()
        token.delete()
    return no_content()


resource_tokens_view = methods(GET=resource_tokens, POST=resource_token_create)


# ============================================================================ workspace knowledge API keys
# /console/api/datasets/api-keys: Service API keys for the knowledge API of the whole workspace (Phase 4
# rows of the matrix; flow i-model-providers needs one for the Service API model list). A key opens every
# knowledge base of the workspace, or only the ones chosen when it was made: those are bound to it. The
# keys of one knowledge base (datasets/<id>/api-keys, prefix "ds-") are not listed here.

WORKSPACE_KEY_PREFIX = "dataset-"


def _workspace_dataset_keys(ctx):
    return ApiToken.objects.filter(tenant_id=ctx.tenant.id, type="dataset", token__startswith=WORKSPACE_KEY_PREFIX).order_by("created_at")


def _scopes(keys) -> dict:
    scopes: dict = {}
    rows = DatasetApiTokenBinding.objects.filter(api_token_id__in=[k.id for k in keys], resource_type="dataset").order_by("created_at")
    for token_id, dataset_id in rows.values_list("api_token_id", "dataset_id"):
        scopes.setdefault(token_id, []).append(dataset_id)
    return scopes


def workspace_key_scope(token: ApiToken) -> frozenset[str] | None:
    """The knowledge bases a workspace key may open through the Service API; None: all of them."""
    if not token.token.startswith(WORKSPACE_KEY_PREFIX):
        return None
    ids = _scopes([token]).get(token.id)
    return frozenset(str(i) for i in ids) if ids else None


def drop_keys_scoped_to(dataset_id) -> None:
    """A workspace key chosen for this knowledge base alone goes with it, so it never widens to every knowledge base."""
    bound = DatasetApiTokenBinding.objects.filter(dataset_id=dataset_id, resource_type="dataset").values_list("api_token_id", flat=True)
    keys = ApiToken.objects.filter(id__in=list(bound), token__startswith=WORKSPACE_KEY_PREFIX)
    others = DatasetApiTokenBinding.objects.filter(api_token_id__in=[k.id for k in keys]).exclude(dataset_id=dataset_id)
    keys.exclude(id__in=list(others.values_list("api_token_id", flat=True))).delete()


class WorkspaceKeyPayload(BaseModel):
    dataset_ids: list[uuid.UUID] = Field(default_factory=list)
    knowledge_space_ids: list[str] = Field(default_factory=list)


@console
def workspace_dataset_keys(request, ctx):
    keys = list(_workspace_dataset_keys(ctx))
    scopes = _scopes(keys)
    return ok({"data": [_key_dict(k, dataset_ids=scopes.get(k.id, ()), masked=True) for k in keys]})


@console
def workspace_dataset_key_create(request, ctx):
    if not ctx.is_dataset_editor:
        raise forbidden()
    payload = body(request, WorkspaceKeyPayload)
    if _workspace_dataset_keys(ctx).count() >= MAX_KEYS_PER_RESOURCE:
        raise ApiError(400, "max_keys_exceeded", f"Cannot create more than {MAX_KEYS_PER_RESOURCE} API keys for this resource type.")
    chosen = list(dict.fromkeys(payload.dataset_ids))
    if Dataset.objects.filter(id__in=chosen, tenant_id=ctx.tenant.id).count() != len(chosen):
        raise not_found("Dataset not found.")
    with transaction.atomic():
        key = ApiToken.objects.create(tenant_id=ctx.tenant.id, type="dataset", token=_random_key(WORKSPACE_KEY_PREFIX))
        DatasetApiTokenBinding.objects.bulk_create(
            [DatasetApiTokenBinding(api_token=key, dataset_id=d, resource_type="dataset") for d in chosen]
        )
    return ok(_key_dict(key, dataset_ids=chosen))


@console
def workspace_dataset_key_delete(request, ctx, api_key_id):
    if not ctx.is_dataset_editor:
        raise forbidden()
    key = _workspace_dataset_keys(ctx).filter(id=api_key_id).first()
    if key is None:
        raise not_found("API key not found")
    key.delete()
    return no_content()
