"""Tool providers of a workspace as the console lists them: the built-in providers, plugin tool providers
(read from the plugin daemon), `api` providers, workflow providers and MCP providers [Hợp đồng: list
entry fields, order: built-in, plugin, api, workflow, mcp]."""

import json

from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core.errors import ApiError

from . import builtin, openapi
from .builtin import i18n
from .models import ApiToolProvider, McpToolProvider, ToolLabelBinding, WorkflowToolProvider

LABEL_NAMES = ["search", "image", "videos", "weather", "finance", "design", "travel", "social", "news", "medical", "productivity",
               "education", "business", "entertainment", "utilities", "other", "rag"]


def mask(value: str) -> str:
    """How a stored tool secret is shown back: first and last two characters around stars."""
    if not isinstance(value, str) or not value:
        return value
    if len(value) <= 4:
        return "*" * len(value)
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_param", message)


# ------------------------------------------------------------------ plugin tool providers


def plugin_id_of(provider: str) -> tuple[str, str]:
    """"author/plugin/name" -> ("author/plugin", "name"); a bare name belongs to langgenius."""
    parts = provider.split("/")
    if len(parts) >= 3:
        return "/".join(parts[:2]), parts[-1]
    return f"langgenius/{provider}", provider


def plugin_providers(tenant_id) -> list:
    try:
        return daemon.request("GET", str(tenant_id), "management/tools", params={"page": 1, "page_size": 256}) or []
    except DaemonError:
        return []


def plugin_provider(tenant_id, provider: str) -> dict | None:
    plugin_id, short = plugin_id_of(provider)
    try:
        return daemon.request("GET", str(tenant_id), "management/tool", params={"provider": short, "plugin_id": plugin_id})
    except DaemonError:
        return None


def plugin_icon_url(tenant_id, filename: str | None) -> str:
    if not filename:
        return ""
    return f"/console/api/workspaces/current/plugin/icon?tenant_id={tenant_id}&filename={filename}"


def plugin_tool_entity(identity: dict, tool: dict, labels: list) -> dict:
    description = (tool.get("description") or {}).get("human") or {}
    return {"author": (tool.get("identity") or {}).get("author") or identity.get("author") or "",
            "description": _i18n4(description), "label": _i18n4((tool.get("identity") or {}).get("label") or {}),
            "labels": list(labels), "name": (tool.get("identity") or {}).get("name"), "output_schema": tool.get("output_schema") or {},
            "parameters": [_plugin_param(p) for p in tool.get("parameters") or []]}


def _i18n4(value) -> dict:
    value = value or {}
    en = value.get("en_US") or ""
    return {"en_US": en, "ja_JP": value.get("ja_JP") or en, "pt_BR": value.get("pt_BR") or en, "zh_Hans": value.get("zh_Hans") or en}


def _plugin_param(p: dict) -> dict:
    out = {"auto_generate": p.get("auto_generate"), "default": p.get("default"), "form": p.get("form"),
           "human_description": _i18n4(p.get("human_description")) if p.get("human_description") else None,
           "input_schema": p.get("input_schema"), "label": _i18n4(p.get("label")), "llm_description": p.get("llm_description"),
           "max": p.get("max"), "min": p.get("min"), "multiple": bool(p.get("multiple")), "name": p.get("name"),
           "options": [{"icon": o.get("icon"), "label": _i18n4(o.get("label")), "value": o.get("value")} for o in p.get("options") or []],
           "placeholder": _i18n4(p.get("placeholder")) if p.get("placeholder") else None, "precision": p.get("precision"),
           "required": bool(p.get("required")), "scope": p.get("scope"), "template": p.get("template"), "type": p.get("type")}
    return out


def plugin_provider_entity(tenant_id, item: dict, with_tools: bool = False) -> dict:
    declaration = item.get("declaration") or {}
    identity = declaration.get("identity") or {}
    plugin_id = item.get("plugin_id")
    name = f"{plugin_id}/{identity.get('name')}"
    labels = identity.get("tags") or []
    return {
        "allow_delete": False, "author": identity.get("author") or "", "description": _i18n4(identity.get("description")),
        "icon": plugin_icon_url(tenant_id, identity.get("icon")), "icon_dark": plugin_icon_url(tenant_id, identity.get("icon_dark")),
        "id": name, "is_team_authorization": not declaration.get("credentials_schema"), "label": _i18n4(identity.get("label")),
        "labels": list(labels), "name": name, "plugin_id": plugin_id, "plugin_unique_identifier": item.get("plugin_unique_identifier"),
        "team_credentials": {},
        "tools": [plugin_tool_entity(identity, t, labels) for t in declaration.get("tools") or []] if with_tools else [],
        "type": "builtin",
    }


# ------------------------------------------------------------------ labels


def labels_of(tool_id: str, tool_type: str) -> list:
    return list(ToolLabelBinding.objects.filter(tool_id=str(tool_id), tool_type=tool_type).values_list("label_name", flat=True))


def set_labels(tool_id: str, tool_type: str, labels: list):
    ToolLabelBinding.objects.filter(tool_id=str(tool_id), tool_type=tool_type).delete()
    for label in dict.fromkeys(label for label in labels or [] if label in LABEL_NAMES):
        ToolLabelBinding.objects.create(tool_id=str(tool_id), tool_type=tool_type, label_name=label)


# ------------------------------------------------------------------ api and workflow providers


def api_credentials(row: ApiToolProvider) -> dict:
    try:
        return json.loads(row.credentials_str or "{}")
    except ValueError:
        return {}


def masked_credentials(credentials: dict) -> dict:
    return {k: (mask(v) if k == "api_key_value" else v) for k, v in credentials.items()}


def api_icon(row) -> dict | str:
    try:
        return json.loads(row.icon)
    except ValueError:
        return row.icon


def api_provider_entity(row: ApiToolProvider, user_name: str, with_tools: bool = False) -> dict:
    labels = labels_of(row.id, "api")
    tools = json.loads(row.tools_str or "[]")
    return {
        "allow_delete": True, "author": user_name, "description": i18n(row.description or ""), "icon": api_icon(row), "icon_dark": "",
        "id": str(row.id), "is_team_authorization": True, "label": i18n(row.name), "labels": labels, "name": row.name, "plugin_id": None,
        "plugin_unique_identifier": None, "team_credentials": masked_credentials(api_credentials(row)) if with_tools else {},
        "tools": [openapi.tool_entity(t, labels) for t in tools] if with_tools else [], "type": "api",
    }


def workflow_parameters(row: WorkflowToolProvider) -> list:
    try:
        return json.loads(row.parameter_configuration or "[]")
    except ValueError:
        return []


def workflow_provider_entity(row: WorkflowToolProvider, user_name: str, with_tools: bool = False) -> dict:
    from . import workflow_tools

    labels = labels_of(row.id, "workflow")
    return {
        "allow_delete": True, "author": user_name, "description": i18n(row.description or ""), "icon": api_icon(row), "icon_dark": "",
        "id": str(row.id), "is_team_authorization": True, "label": i18n(row.label or row.name), "labels": labels,
        "name": row.label or row.name,
        "plugin_id": None, "plugin_unique_identifier": None, "team_credentials": {},
        "tools": [workflow_tools.tool_entity(row, user_name, labels)] if with_tools else [], "type": "workflow",
        **({"workflow_app_id": str(row.app_id)} if with_tools else {}),
    }


def user_name(user_id) -> str:
    from apps.accounts.models import Account

    account = Account.objects.filter(id=user_id).only("name").first()
    return account.name if account else ""


# ------------------------------------------------------------------ lists


def provider_list(tenant_id, kind: str | None = None, with_tools: bool = False) -> list:
    out = []
    if kind in (None, "builtin"):
        out += [builtin.provider_entity(p, with_tools) for p in builtin.PROVIDERS.values()]
        out += [plugin_provider_entity(tenant_id, item, with_tools) for item in plugin_providers(tenant_id)]
    if kind in (None, "api"):
        out += [api_provider_entity(r, user_name(r.user_id), with_tools)
                for r in ApiToolProvider.objects.filter(tenant_id=tenant_id).order_by("created_at", "name")]
    if kind in (None, "workflow"):
        out += [workflow_provider_entity(r, user_name(r.user_id), with_tools)
                for r in WorkflowToolProvider.objects.filter(tenant_id=tenant_id).order_by("created_at", "name")]
    if kind in (None, "mcp"):
        from . import mcp_providers

        # The MCP entries always carry their tools; the per-kind list (with_tools) leaves out the masked
        # headers and the OAuth client (yb-mcp: tool-providers keeps both, tools/mcp has neither).
        out += [mcp_providers.entity(r, user_name(r.user_id), sensitive=not with_tools)
                for r in McpToolProvider.objects.filter(tenant_id=tenant_id).order_by("name")]
    return out
