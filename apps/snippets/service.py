"""Snippets as the workflow code sees them, and their console fields [Hợp đồng: Dify 1.20.0 answers, flow zr]."""

import json
from contextvars import ContextVar

from apps.workflows.runner import account_brief
from core.errors import ApiError, not_found
from core.ids import lookup_id
from core.timefmt import epoch

from .models import CustomizedSnippet

# The snippet a snippet route works on (the draft detail shows its input fields).
CURRENT: ContextVar[CustomizedSnippet | None] = ContextVar("current_snippet", default=None)
FORBIDDEN_NODES = ("start", "human-input", "knowledge-retrieval")


def snippet_of(ctx, snippet_id) -> CustomizedSnippet:
    row = CustomizedSnippet.objects.filter(id=lookup_id(snippet_id), tenant_id=ctx.tenant.id).first()
    if row is None:
        raise not_found("Snippet not found")
    CURRENT.set(row)
    return row


def check_graph(graph: dict):
    found = [f"{n.get('id')}:{(n.get('data') or {}).get('type')}" for n in graph.get("nodes") or []
             if (n.get("data") or {}).get("type") in FORBIDDEN_NODES]
    if found:
        raise ApiError(400, "invalid_param", "Snippet workflow cannot contain start, human-input, or knowledge-retrieval nodes. "
                                             f"Found: {', '.join(found)}")


def _icon(row: CustomizedSnippet):
    return {"icon_url": None, **row.icon_info} if isinstance(row.icon_info, dict) else None


FIELD_KEYS = ("type", "label", "required", "max_length", "options", "default", "placeholder", "hint")


def field_view(field: dict) -> dict:
    """An input field as the snippet's detail shows it (its variable name left out, every other key present)."""
    return {key: field.get(key) if key != "required" else bool(field.get("required")) for key in FIELD_KEYS}


def tags_of(tenant_id, snippet_ids: list) -> dict:
    """The `snippet` tags bound to each snippet, by snippet id."""
    from apps.workspaces.models import Tag, TagBinding

    bindings = list(TagBinding.objects.filter(tenant_id=tenant_id, target_id__in=snippet_ids).values_list("target_id", "tag_id"))
    tags = {t.id: t for t in Tag.objects.filter(tenant_id=tenant_id, type="snippet", id__in=[tag for _, tag in bindings])}
    out: dict = {}
    for target, tag_id in bindings:
        if tag_id in tags:
            out.setdefault(target, []).append({"id": str(tag_id), "name": tags[tag_id].name, "type": "snippet"})
    return out


def list_item(row: CustomizedSnippet, author: str | None, tags: list | None = None) -> dict:
    return {"id": str(row.id), "name": row.name, "description": row.description or "", "type": row.type, "icon_info": _icon(row),
            "is_published": row.is_published, "version": row.version, "use_count": row.use_count, "tags": tags or [],
            "author_name": author, "created_by": str(row.created_by) if row.created_by else None,
            "updated_by": str(row.updated_by) if row.updated_by else None, "created_at": epoch(row.created_at),
            "updated_at": epoch(row.updated_at)}


def detail(row: CustomizedSnippet) -> dict:
    from apps.workflows.models import Workflow

    published = Workflow.objects.filter(id=row.workflow_id).first() if row.workflow_id else None
    graph = json.loads(published.graph or "{}") if published else {}
    return {"id": str(row.id), "name": row.name, "description": row.description or "", "type": row.type, "icon_info": _icon(row),
            "graph": graph, "input_fields": row.fields(), "is_published": row.is_published,
            "version": row.version, "use_count": row.use_count, "tags": [], "created_by": account_brief(row.created_by) or None,
            "updated_by": account_brief(row.updated_by) if row.updated_by else None, "created_at": epoch(row.created_at),
            "updated_at": epoch(row.updated_at)}
