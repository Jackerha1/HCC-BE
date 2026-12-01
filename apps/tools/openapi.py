"""`api` tool providers: an OpenAPI 3 document becomes one tool per operation.

Measured on Dify 1.20.0 (flow ya-tools):
- the document is read as JSON, then as YAML; when both fail the error names both parsers
- each operation needs an `operationId`; its tool parameters are the operation's parameters and the
  properties of a JSON request body, each with form "llm", the description as human description,
  placeholder and model description, the name as label
- the server URL of a tool is the first server plus the path
- fetching a document by URL goes through the SSRF proxy; any failure (status, network, a document
  without servers) answers "invalid schema, please check the url you provided"
"""

import json

import yaml

from .builtin import i18n

TYPE_MAP = {"integer": "number", "number": "number", "boolean": "boolean", "string": "string", "array": "array", "object": "object"}
METHODS = ("get", "post", "put", "delete", "patch", "head", "options", "trace")


class SchemaError(ValueError):
    pass


def load_document(text: str) -> dict:
    """JSON first, then YAML; the error message carries both parsers' errors [Hợp đồng: message text].
    Surrounding blanks are dropped first (Dify's error positions count from the first character)."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError as exc:
        json_error = str(exc)
    yaml_error = None
    try:
        loaded = yaml.safe_load(text)
        if isinstance(loaded, dict):
            return loaded
    except yaml.YAMLError as exc:
        yaml_error = str(exc)
    raise SchemaError(f"Invalid api schema, schema is neither json nor yaml. json error: {json_error}, yaml error: {yaml_error}")


def _param_type(schema: dict) -> str:
    return TYPE_MAP.get(str((schema or {}).get("type") or "string"), "string")


def _parameter(name: str, description: str, required: bool, schema: dict) -> dict:
    default = (schema or {}).get("default")
    return {
        "auto_generate": None, "default": default, "form": "llm", "human_description": i18n(description), "input_schema": None,
        "label": i18n(name), "llm_description": description, "max": None, "min": None, "multiple": False, "name": name,
        "options": [{"icon": None, "label": i18n(str(v)), "value": str(v)} for v in (schema or {}).get("enum") or []],
        "placeholder": i18n(description), "precision": None, "required": required, "scope": None, "template": None,
        "type": _param_type(schema),
    }


def _resolve(document: dict, node) -> dict:
    """Follow a local $ref (#/components/...)."""
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 20:
        path = str(node["$ref"]).lstrip("#/").split("/")
        target: object = document
        for part in path:
            target = (target or {}).get(part) if isinstance(target, dict) else None
        node, seen = target or {}, seen + 1
    return node if isinstance(node, dict) else {}


def bundles(document: dict) -> list:
    """The tools of a document [Hợp đồng: parameters_schema entry fields]."""
    servers = document.get("servers")
    if not servers:
        raise SchemaError("'servers'")
    base = str(servers[0].get("url") or "").rstrip("/")
    tools = []
    for path, item in (document.get("paths") or {}).items():
        for method in METHODS:
            operation = (item or {}).get(method)
            if not isinstance(operation, dict):
                continue
            if not operation.get("operationId"):
                raise SchemaError(f"No operationId found in operation {method} {path}.")
            params = []
            for raw in list((item or {}).get("parameters") or []) + list(operation.get("parameters") or []):
                spec = _resolve(document, raw)
                schema = _resolve(document, spec.get("schema") or {})
                params.append(_parameter(spec.get("name", ""), spec.get("description") or "", bool(spec.get("required")), schema))
            body = _resolve(document, operation.get("requestBody") or {})
            content = (body.get("content") or {}) if isinstance(body, dict) else {}
            for media in content.values():
                schema = _resolve(document, (media or {}).get("schema") or {})
                required = set(schema.get("required") or [])
                for name, prop in (schema.get("properties") or {}).items():
                    prop = _resolve(document, prop)
                    params.append(_parameter(name, prop.get("description") or "", name in required, prop))
                break
            tools.append({"author": "", "icon": None, "method": method, "openapi": operation, "operation_id": operation["operationId"],
                          "output_schema": {}, "parameters": params, "server_url": f"{base}{path}",
                          "summary": operation.get("summary") or operation.get("description") or ""})
    return tools


def parse(text: str) -> tuple[dict, list]:
    document = load_document(text)
    return document, bundles(document)


CREDENTIALS_SCHEMA = [
    {"default": "none", "help": None, "label": None, "multiple": False, "name": "auth_type",
     "options": [{"label": i18n("No authentication"), "value": "none"}, {"label": i18n("API key"), "value": "api_key"}],
     "placeholder": i18n("Choose how calls authenticate"), "required": True, "scope": None, "type": "select", "url": None},
    {"default": "api_key", "help": i18n("Name of the header that carries the key"), "label": None, "multiple": False,
     "name": "api_key_header", "options": None, "placeholder": i18n("Header name"), "required": False, "scope": None,
     "type": "text-input", "url": None},
    {"default": "", "help": None, "label": None, "multiple": False, "name": "api_key_value", "options": None,
     "placeholder": i18n("Key"), "required": False, "scope": None, "type": "text-input", "url": None},
]


def tool_entity(bundle: dict, labels: list) -> dict:
    """A tool of an api provider in the provider lists [Hợp đồng]."""
    return {"author": bundle.get("author") or "", "description": i18n(bundle.get("summary") or ""), "label": i18n(bundle["operation_id"]),
            "labels": list(labels), "name": bundle["operation_id"], "output_schema": bundle.get("output_schema") or {},
            "parameters": bundle.get("parameters") or []}
