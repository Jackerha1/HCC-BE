"""Workflows published as tools: create, read, update, delete, and the call a tool node makes.

Measured on Dify 1.20.0 (flow ya-tools):
- the tool name must be letters, digits and underscores; one tool per app and per name
- the tool parameters are the start node's variables with the description and form configured
  for each (llm or form); their placeholder is empty
- the output schema lists the end node's outputs, each of type "any"
- the provider list shows the label as the provider name
- calling the tool runs the app's published workflow with the llm parameters and returns its outputs
  as JSON text, as json, and each output under its own name
"""

import json
import re

from apps.applications.models import App
from core.errors import ApiError

from .builtin import i18n
from .models import ToolLabelBinding, WorkflowToolProvider
from .providers import invalid, labels_of, set_labels, workflow_parameters

NAME = re.compile(r"^[a-zA-Z0-9_]+$")
VAR_TYPES = {"text-input": "string", "paragraph": "string", "select": "select", "number": "number", "checkbox": "boolean",
             "file": "file", "file-list": "files", "json_object": "object"}


def _graph(app) -> dict:
    from apps.workflows import drafts

    workflow = drafts.get_published(app) if app is not None else None
    return json.loads(workflow.graph or "{}") if workflow is not None else {}


def _nodes(graph: dict, node_type: str) -> list:
    return [n for n in graph.get("nodes") or [] if (n.get("data") or {}).get("type") == node_type]


def output_schema(app) -> dict:
    outputs = {}
    for node in _nodes(_graph(app), "end"):
        for item in (node.get("data") or {}).get("outputs") or []:
            outputs[item.get("variable")] = {"description": "", "type": "any"}
    return {"properties": outputs, "type": "object"}


def tool_parameters(row: WorkflowToolProvider) -> list:
    app = App.objects.filter(id=row.app_id).first()
    config = {p.get("name"): p for p in workflow_parameters(row)}
    out = []
    starts = _nodes(_graph(app), "start") if app else []
    for var in (starts[0].get("data") or {}).get("variables") or [] if starts else []:
        name = var.get("variable")
        conf = config.get(name) or {}
        description = conf.get("description") or ""
        out.append({"auto_generate": None, "default": var.get("default"), "form": conf.get("form") or "llm",
                    "human_description": i18n(description), "input_schema": None, "label": i18n(name), "llm_description": description,
                    "max": None, "min": None, "multiple": False, "name": name,
                    "options": [{"icon": None, "label": i18n(o), "value": o} for o in var.get("options") or []],
                    "placeholder": i18n(""), "precision": None, "required": bool(var.get("required")), "scope": None, "template": None,
                    "type": VAR_TYPES.get(var.get("type"), "string")})
    return out


def tool_entity(row: WorkflowToolProvider, user_name: str, labels: list) -> dict:
    app = App.objects.filter(id=row.app_id).first()
    return {"author": user_name, "description": i18n(row.description or ""), "label": i18n(row.label or ""), "labels": list(labels),
            "name": row.name, "output_schema": output_schema(app) if app else {"properties": {}, "type": "object"},
            "parameters": tool_parameters(row)}


def detail(row: WorkflowToolProvider, user_name: str) -> dict:
    from apps.workflows import drafts

    app = App.objects.filter(id=row.app_id).first()
    published = drafts.get_published(app) if app else None
    labels = labels_of(row.id, "workflow")
    return {"description": row.description, "icon": json.loads(row.icon) if row.icon.startswith("{") else row.icon, "label": row.label,
            "name": row.name, "output_schema": output_schema(app) if app else {}, "parameters": workflow_parameters(row),
            "privacy_policy": row.privacy_policy or "", "synced": published is not None and str(published.version) == str(row.version),
            "tool": tool_entity(row, user_name, labels), "workflow_app_id": str(row.app_id), "workflow_tool_id": str(row.id)}


def _check_name(name: str):
    if not NAME.match(name or ""):
        errors = [{"type": "value_error", "loc": ["name"], "msg": f"Value error, {name} is not a valid alphanumeric value"}]
        raise ApiError(422, "unprocessable_entity", json.dumps(errors))


def create(ctx, payload: dict) -> WorkflowToolProvider:
    from apps.workflows import drafts

    name = payload.get("name") or ""
    _check_name(name)
    app_id = str(payload.get("workflow_app_id") or "")
    if WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id, name=name).exists() or \
            WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id, app_id=app_id).exists():
        raise invalid(f"Tool with name {name} or app_id {app_id} already exists")
    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id).first()
    if app is None:
        raise invalid(f"App {app_id} not found")
    published = drafts.get_published(app)
    if published is None:
        raise invalid(f"Workflow not found for app {app_id}")
    row = WorkflowToolProvider.objects.create(
        name=name, label=payload.get("label") or "", icon=json.dumps(payload.get("icon") or {}, ensure_ascii=False), app_id=app.id,
        user_id=ctx.account.id, tenant_id=ctx.tenant.id, description=payload.get("description") or "",
        parameter_configuration=json.dumps(payload.get("parameters") or [], ensure_ascii=False),
        privacy_policy=payload.get("privacy_policy") or "", version=str(published.version))
    set_labels(row.id, "workflow", payload.get("labels") or [])
    return row


def update(ctx, payload: dict):
    from apps.workflows import drafts

    row = WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id, id=str(payload.get("workflow_tool_id") or "")).first()
    if row is None:
        raise invalid(f"Tool {payload.get('workflow_tool_id')} not found")
    name = payload.get("name") or row.name
    _check_name(name)
    if WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id, name=name).exclude(id=row.id).exists():
        raise invalid(f"Tool with name {name} already exists")
    app = App.objects.filter(id=row.app_id).first()
    published = drafts.get_published(app) if app else None
    row.name, row.label = name, payload.get("label") or ""
    row.icon = json.dumps(payload.get("icon") or {}, ensure_ascii=False)
    row.description = payload.get("description") or ""
    row.parameter_configuration = json.dumps(payload.get("parameters") or [], ensure_ascii=False)
    row.privacy_policy = payload.get("privacy_policy") or ""
    if published is not None:
        row.version = str(published.version)
    row.save()
    set_labels(row.id, "workflow", payload.get("labels") or [])


def delete(ctx, tool_id):
    WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id, id=tool_id).delete()
    ToolLabelBinding.objects.filter(tool_id=str(tool_id), tool_type="workflow").delete()


def find(ctx, tool_id=None, app_id=None) -> WorkflowToolProvider:
    rows = WorkflowToolProvider.objects.filter(tenant_id=ctx.tenant.id)
    row = rows.filter(id=tool_id).first() if tool_id else rows.filter(app_id=app_id).first()
    if row is None:
        raise invalid("Tool not found")
    return row
