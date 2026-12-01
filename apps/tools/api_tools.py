"""`api` tool providers: add, read, update, delete, fetch a document by URL, test an operation, and the
call a tool node or an agent makes. Every outgoing request goes through the SSRF proxy.

Measured on Dify 1.20.0 (flow ya-tools):
- credentials: auth_type none | api_key_header (header name, value, prefix basic | bearer | custom) |
  api_key_query (query parameter name, value); a value sent back as "[__HIDDEN__]" is stored as such
- a test call answers {"result": <the answer>}; a JSON answer is written back with json.dumps
- a tool call returns the answer text as it came (and its JSON as the node's json output)
- the query parameter of api_key_query comes before the operation's own parameters
"""

import base64
import json

import httpx

from apps.workflows.runtime.http import proxy_for

from . import openapi
from .models import ApiToolProvider
from .providers import api_credentials, invalid, set_labels

TIMEOUT = httpx.Timeout(60, connect=10)


def request(method: str, url: str, **kwargs) -> httpx.Response:
    with httpx.Client(proxy=proxy_for(url), timeout=TIMEOUT, follow_redirects=True) as client:
        return client.request(method.upper(), url, **kwargs)


def fetch_document(url: str) -> str:
    try:
        resp = request("GET", url, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            raise ValueError(f"Got status code {resp.status_code}")
        openapi.parse(resp.text)
        return resp.text
    except Exception as exc:  # noqa: BLE001 - every failure gives the same answer [Hợp đồng]
        raise invalid("invalid schema, please check the url you provided") from exc


def auth_parts(credentials: dict) -> tuple[dict, list]:
    """Headers and leading query pairs the credentials add to a call."""
    kind = credentials.get("auth_type") or "none"
    value = str(credentials.get("api_key_value") or "")
    if kind in ("api_key_header", "api_key"):
        header = credentials.get("api_key_header") or "Authorization"
        prefix = credentials.get("api_key_header_prefix") or "custom"
        if prefix == "bearer":
            value = f"Bearer {value}"
        elif prefix == "basic":
            value = f"Basic {base64.b64encode(value.encode()).decode()}" if ":" in value else f"Basic {value}"
        return {header: value}, []
    if kind == "api_key_query":
        return {}, [(credentials.get("api_key_query_param") or "key", value)]
    return {}, []


def call(bundle: dict, credentials: dict, parameters: dict) -> httpx.Response:
    headers, query = auth_parts(credentials)
    url = bundle["server_url"]
    operation = bundle.get("openapi") or {}
    json_body = None
    for spec in operation.get("parameters") or []:
        name, where = spec.get("name"), spec.get("in")
        if name not in parameters or parameters[name] is None:
            continue
        value = parameters[name]
        if where == "query":
            query.append((name, value))
        elif where == "path":
            url = url.replace("{" + name + "}", str(value))
        elif where == "header":
            headers[name] = str(value)
        elif where == "cookie":
            headers["Cookie"] = f"{name}={value}"
    content = ((operation.get("requestBody") or {}).get("content") or {})
    if content:
        body_names = {p["name"] for p in bundle.get("parameters") or []} - {s.get("name") for s in operation.get("parameters") or []}
        json_body = {k: parameters[k] for k in body_names if k in parameters}
    kwargs = {"headers": headers, "params": query or None}
    if json_body is not None:
        kwargs["json"] = json_body
    return request(bundle["method"], url, **kwargs)


def answer_text(resp: httpx.Response) -> str:
    return resp.text


def test(payload: dict) -> dict:
    try:
        _, tools = openapi.parse(payload.get("schema") or "")
    except openapi.SchemaError as exc:
        raise invalid(f"invalid schema: {exc}") from exc
    bundle = next((t for t in tools if t["operation_id"] == payload.get("tool_name")), None)
    if bundle is None:
        raise invalid(f"invalid tool name {payload.get('tool_name')}")
    try:
        resp = call(bundle, payload.get("credentials") or {}, payload.get("parameters") or {})
    except httpx.HTTPError as exc:
        return {"error": str(exc)}
    try:
        return {"result": json.dumps(resp.json(), ensure_ascii=False)}
    except ValueError:
        return {"result": resp.text}


def _check_schema(text: str) -> list:
    try:
        return openapi.parse(text)[1]
    except openapi.SchemaError as exc:
        raise invalid(f"invalid schema: {exc}") from exc


def _description(text: str) -> str:
    try:
        return str((openapi.load_document(text).get("info") or {}).get("description") or "")
    except openapi.SchemaError:
        return ""


def add(ctx, payload: dict):
    name = (payload.get("provider") or "").strip()
    if ApiToolProvider.objects.filter(tenant_id=ctx.tenant.id, name=name).exists():
        raise invalid(f"provider {name} already exists")
    tools = _check_schema(payload.get("schema") or "")
    row = ApiToolProvider.objects.create(
        name=name, schema=payload.get("schema") or "", schema_type_str=payload.get("schema_type") or "openapi", user_id=ctx.account.id,
        tenant_id=ctx.tenant.id, tools_str=json.dumps(tools, ensure_ascii=False),
        icon=json.dumps(payload.get("icon") or {}, ensure_ascii=False),
        credentials_str=json.dumps(payload.get("credentials") or {}, ensure_ascii=False),
        description=_description(payload.get("schema") or ""),
        privacy_policy=payload.get("privacy_policy") or "", custom_disclaimer=payload.get("custom_disclaimer") or "")
    set_labels(row.id, "api", payload.get("labels") or [])
    return row


def get_row(ctx, name: str) -> ApiToolProvider:
    row = ApiToolProvider.objects.filter(tenant_id=ctx.tenant.id, name=name).first()
    if row is None:
        raise invalid(f"you have not added provider {name}")
    return row


def update(ctx, payload: dict):
    row = get_row(ctx, payload.get("original_provider") or "")
    tools = _check_schema(payload.get("schema") or "")
    credentials = dict(payload.get("credentials") or {})
    row.name = (payload.get("provider") or row.name).strip()
    row.schema = payload.get("schema") or ""
    row.schema_type_str = payload.get("schema_type") or "openapi"
    row.tools_str = json.dumps(tools, ensure_ascii=False)
    row.icon = json.dumps(payload.get("icon") or {}, ensure_ascii=False)
    row.credentials_str = json.dumps(credentials, ensure_ascii=False)
    row.description = _description(row.schema)
    row.privacy_policy = payload.get("privacy_policy") or ""
    row.custom_disclaimer = payload.get("custom_disclaimer") or ""
    row.save()
    set_labels(row.id, "api", payload.get("labels") or [])


def delete(ctx, name: str):
    row = get_row(ctx, name)
    from .models import ToolLabelBinding

    ToolLabelBinding.objects.filter(tool_id=str(row.id), tool_type="api").delete()
    row.delete()


def bundle_of(row: ApiToolProvider, tool_name: str) -> dict | None:
    return next((t for t in json.loads(row.tools_str or "[]") if t["operation_id"] == tool_name), None)


def credentials_of(row: ApiToolProvider) -> dict:
    return api_credentials(row)
