"""Customized snippets on the console [Hợp đồng: routes, fields, filters and messages as Dify 1.20.0 answers them,
flow zr].

- /workspaces/current/customized-snippets: list (newest first; keyword in the name or description, published, creators,
  tags of type `snippet` (flow web-snippets); pages), create (a
  group may bring its graph, kept as the draft), detail (graph of the published version), update, delete (with its
  workflows and runs), use count, dependency check, DSL export (kind snippet, version 0.2.0) and import (content or
  URL; a newer DSL waits for confirmation, an older one imports with warnings).
- /snippets/<id>/workflows...: the workflow routes of an app, run for the snippet (apps.workflows views under
  SNIPPET_ROUTE): its draft may hold no start, human-input or knowledge-retrieval node; a run goes behind a start node
  built from the snippet's input fields.
"""

import json
import uuid
from typing import Literal

import httpx
import yaml
from django.db import transaction
from django.db.models import Q
from pydantic import BaseModel, Field

from apps.accounts.models import Account
from apps.workflows import drafts, dsl
from apps.workflows import views as wf
from apps.workflows.models import Workflow, WorkflowNodeExecution, WorkflowRun
from apps.workspaces.models import TagBinding
from core import kv
from core.errors import ApiError, not_found
from core.http import console, no_content, ok
from core.ids import lookup_id
from core.payload import body, query
from core.timefmt import utcnow_seconds

from . import service
from .models import CustomizedSnippet

DSL_VERSION = "0.2.0"
PENDING_TTL = 600


def as_snippet(view):
    """A workflow view run for a snippet (its id in place of the app id)."""

    def handler(request, snippet_id, **kwargs):
        token = wf.SNIPPET_ROUTE.set(True)
        try:
            return view(request, app_id=snippet_id, **kwargs)
        finally:
            wf.SNIPPET_ROUTE.reset(token)

    return handler


# ------------------------------------------------------------------------------------- CRUD


class ListQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    keyword: str | None = None
    is_published: Literal["true", "false"] | None = None
    creators: str | None = None
    tag_ids: str | None = None


class CreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    type: Literal["node", "group"] = "node"
    icon_info: dict | None = None
    input_fields: list[dict] | None = None
    graph: dict | None = None


class UpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    icon_info: dict | None = None
    input_fields: list[dict] | None = None


def _get(ctx, snippet_id) -> CustomizedSnippet:
    return service.snippet_of(ctx, snippet_id)


@console
def snippets(request, ctx):
    if request.method == "POST":
        payload = body(request, CreatePayload)
        with transaction.atomic():
            row = CustomizedSnippet.objects.create(tenant_id=ctx.tenant.id, name=payload.name, description=payload.description or "",
                                                   type=payload.type, icon_info=payload.icon_info,
                                                   # kept in the detail's form (zr: no variable, every key present); a
                                                   # draft sync later stores the fields as it sends them
                                                   input_fields=json.dumps([service.field_view(f) for f in payload.input_fields or []],
                                                                           ensure_ascii=False),
                                                   created_by=ctx.account.id)
            if payload.graph:
                drafts.save_draft(row, ctx.account.id, graph=payload.graph, features={})
        return ok(service.detail(row), status=201)
    q = query(request, ListQuery)
    rows = CustomizedSnippet.objects.filter(tenant_id=ctx.tenant.id)
    if q.keyword:
        rows = rows.filter(Q(name__icontains=q.keyword) | Q(description__icontains=q.keyword))
    if q.is_published is not None:
        rows = rows.filter(is_published=q.is_published == "true")
    if q.creators:
        rows = rows.filter(created_by__in=[c for c in q.creators.split(",") if c])
    if q.tag_ids:
        tag_ids = [t for t in q.tag_ids.split(",") if _is_uuid(t)]
        bound = TagBinding.objects.filter(tenant_id=ctx.tenant.id, tag_id__in=tag_ids).values_list("target_id", flat=True)
        rows = rows.filter(id__in=bound)
    total = rows.count()
    page = list(rows.order_by("-created_at", "-id")[(q.page - 1) * q.limit: q.page * q.limit])
    authors = dict(Account.objects.filter(id__in=[r.created_by for r in page if r.created_by]).values_list("id", "name"))
    tags = service.tags_of(ctx.tenant.id, [r.id for r in page])
    return ok({"data": [service.list_item(r, authors.get(r.created_by), tags.get(r.id, [])) for r in page], "page": q.page,
               "limit": q.limit, "total": total, "has_more": q.page * q.limit < total})


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


@console
def snippet(request, ctx, snippet_id):
    row = _get(ctx, snippet_id)
    if request.method == "GET":
        return ok(service.detail(row))
    if request.method == "DELETE":
        snippet_pk = row.id  # Model.delete() clears row.id
        with transaction.atomic():
            WorkflowNodeExecution.objects.filter(app_id=snippet_pk).delete()
            WorkflowRun.objects.filter(app_id=snippet_pk).delete()
            Workflow.objects.filter(app_id=snippet_pk).delete()
            TagBinding.objects.filter(tenant_id=ctx.tenant.id, target_id=snippet_pk).delete()
            row.delete()
        # the agents of its agent nodes and their bindings go with it, as an app's do (zr: none left in the app list)
        from apps.agent_apps.node_composer import delete_app_agents

        delete_app_agents(snippet_pk)
        return no_content()
    payload = body(request, UpdatePayload)
    data = payload.model_dump(exclude_unset=True)
    if "input_fields" in data:
        data["input_fields"] = json.dumps(data["input_fields"] or [], ensure_ascii=False)
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_by, row.updated_at = ctx.account.id, utcnow_seconds()
    row.save()
    return ok(service.detail(row))


@console
def use_count(request, ctx, snippet_id):
    row = _get(ctx, snippet_id)
    CustomizedSnippet.objects.filter(id=row.id).update(use_count=row.use_count + 1)
    return ok({"result": "success", "use_count": row.use_count + 1})


@console
def check_dependencies(request, ctx, snippet_id):
    row = _get(ctx, snippet_id)
    draft = drafts.get_draft(row)
    deps = dsl.dependencies(str(row.tenant_id), json.loads(draft.graph or "{}")) if draft else []
    return ok({"leaked_dependencies": dsl.leaked(str(row.tenant_id), deps)})


# ------------------------------------------------------------------------------------- DSL


class ExportQuery(BaseModel):
    include_secret: bool = False
    workflow_id: str | None = None


def export_yaml(row: CustomizedSnippet, workflow: Workflow, include_secret: bool = False) -> str:
    graph = json.loads(workflow.graph or "{}")
    data = {"dependencies": dsl.dependencies(str(row.tenant_id), graph), "kind": "snippet",
            "snippet": {"description": row.description or "", "icon_info": service._icon(row), "input_fields": row.fields(),
                        "name": row.name, "type": row.type},
            "version": DSL_VERSION,
            "workflow": {"conversation_variables": json.loads(workflow.conversation_variables or "[]"),
                         "environment_variables": dsl._environment(workflow, include_secret),
                         "features": json.loads(workflow.features or "{}"), "graph": graph,
                         "rag_pipeline_variables": json.loads(workflow.rag_pipeline_variables or "[]") or []}}
    return yaml.dump(data, allow_unicode=True)


@console
def export(request, ctx, snippet_id):
    row = _get(ctx, snippet_id)
    q = query(request, ExportQuery)
    if q.workflow_id:
        workflow = Workflow.objects.filter(app_id=row.id, id=lookup_id(q.workflow_id)).exclude(version="draft").first()
        if workflow is None:
            raise not_found(f"Missing published workflow {q.workflow_id}, please check.")
    else:
        workflow = drafts.get_draft(row)
        if workflow is None:
            raise not_found("Missing draft workflow configuration, please check.")
    # the DSL as a YAML file to save (zr: application/x-yaml, attachment "<name>.snippet")
    from urllib.parse import quote

    from django.http import HttpResponse

    resp = HttpResponse(export_yaml(row, workflow, q.include_secret), content_type="application/x-yaml")
    resp["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(row.name + '.snippet')}"
    return resp


class ImportPayload(BaseModel):
    mode: str
    yaml_content: str | None = None
    yaml_url: str | None = None
    snippet_id: str | None = None
    name: str | None = None
    description: str | None = None


def _answer(import_id: str, status: str, *, snippet=None, imported: str = "", error: str = "") -> dict:
    return {"id": import_id, "status": status, "snippet_id": str(snippet.id) if snippet else None, "current_dsl_version": DSL_VERSION,
            "imported_dsl_version": imported, "error": error, "warnings": []}


def _version(text: str) -> tuple:
    try:
        return tuple(int(p) for p in str(text).split(".")[:3])
    except ValueError:
        return (0, 0, 0)


def _pending_key(import_id: str) -> str:
    return f"snippet_import_info:{import_id}"


def _build(ctx, data: dict, payload: dict) -> CustomizedSnippet:
    section = data.get("snippet") or {}
    workflow = data.get("workflow") or {}
    with transaction.atomic():
        given = payload.get("snippet_id")
        row = CustomizedSnippet.objects.filter(id=given, tenant_id=ctx.tenant.id).first() if given else None
        name = payload.get("name") or section.get("name") or ""
        description = payload["description"] if payload.get("description") is not None else section.get("description") or ""
        fields = json.dumps(section.get("input_fields") or [], ensure_ascii=False)
        icon = {k: v for k, v in (section.get("icon_info") or {}).items() if k != "icon_url"} or None
        if row is None:
            # an imported snippet names its importer as the last editor too (zr: updated_by set, unlike a created one)
            row = CustomizedSnippet.objects.create(tenant_id=ctx.tenant.id, name=name, description=description,
                                                   type=section.get("type") or "node", icon_info=icon, input_fields=fields,
                                                   created_by=ctx.account.id, updated_by=ctx.account.id)
        else:
            row.name, row.description, row.input_fields, row.icon_info = name or row.name, description, fields, icon
            row.type = section.get("type") or row.type
            row.updated_by, row.updated_at = ctx.account.id, utcnow_seconds()
            row.save()
        graph = workflow.get("graph") or {}
        service.check_graph(graph)
        drafts.save_draft(row, ctx.account.id, graph=graph, features=workflow.get("features") or {},
                          conversation_variables=workflow.get("conversation_variables") or [])
    return row


@console
def imports(request, ctx):
    payload = body(request, ImportPayload)
    if payload.mode not in ("yaml-content", "yaml-url"):
        raise ApiError(400, "invalid_param", f"Invalid import_mode: {payload.mode}")
    import_id = str(uuid.uuid4())
    text = payload.yaml_content
    if payload.mode == "yaml-content" and not text:
        return ok(_answer(import_id, "failed", error="yaml_content is required when import_mode is yaml-content"), status=400)
    if payload.mode == "yaml-url":
        if not payload.yaml_url:
            return ok(_answer(import_id, "failed", error="yaml_url is required when import_mode is yaml-url"), status=400)
        try:
            from apps.workflows.runtime.http import proxy_for

            with httpx.Client(proxy=proxy_for(payload.yaml_url), timeout=30, follow_redirects=True) as client:
                resp = client.get(payload.yaml_url)
        except httpx.HTTPError as exc:
            return ok(_answer(import_id, "failed", error=f"Failed to fetch YAML from URL: {exc}"), status=400)
        if resp.status_code != 200:
            return ok(_answer(import_id, "failed", error=f"Failed to fetch YAML from URL: {resp.status_code}"), status=400)
        text = resp.text
    try:
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise yaml.YAMLError("content must be a mapping")
    except yaml.YAMLError as exc:
        return ok(_answer(import_id, "failed", error=f"Invalid YAML format: {exc}"), status=400)
    kind = data.get("kind") or "app"
    if kind != "snippet":
        return ok(_answer(import_id, "failed", error=f"Invalid DSL kind: expected 'snippet', got '{kind}'. This DSL is for {kind}, "
                                                     "not snippet."), status=400)
    version = str(data.get("version") or "0.1.0")
    request_data = payload.model_dump()
    if _version(version)[:2] > _version(DSL_VERSION)[:2]:
        kv.client().setex(kv.key(_pending_key(import_id)), PENDING_TTL, json.dumps({"yaml": text, "payload": request_data}))
        return ok(_answer(import_id, "pending", imported=version), status=202)
    try:
        row = _build(ctx, data, request_data)
    except ApiError as exc:
        return ok(_answer(import_id, "failed", imported=version, error=exc.message), status=400)
    status = "completed-with-warnings" if _version(version) < _version(DSL_VERSION) else "completed"
    return ok(_answer(import_id, status, snippet=row, imported=version))


@console
def import_confirm(request, ctx, import_id):
    key = kv.key(_pending_key(import_id))
    raw = kv.client().get(key)
    if not raw:
        return ok(_answer(import_id, "failed", error="Import information expired or does not exist"), status=400)
    kv.client().delete(key)
    pending = json.loads(raw)
    data = yaml.safe_load(pending["yaml"]) or {}
    row = _build(ctx, data, pending.get("payload") or {})
    return ok(_answer(import_id, "completed", snippet=row, imported=str(data.get("version") or "")))


@console
def draft_config(request, ctx, snippet_id):
    _get(ctx, snippet_id)
    return ok({"parallel_depth_limit": 3})
