"""Calling a tool: the built-in tools (HCC-BE's own implementations), plugin tools through the daemon,
`api` tools, workflows published as tools and MCP tools. Used by the workflow tool node and by agents.

A call yields messages as (kind, payload) pairs, kinds: text, json, variable, blob, link, log.
Measured on Dify 1.20.0 (flows q, ya-tools, yc-agent):
- built-in time tools answer one text; simple_code runs the program in the sandbox (javascript runs
  as nodejs) and answers its stdout; webscraper asks HEAD then GET through the SSRF proxy and answers
  the page text
- an api tool answers its JSON when the response is JSON, then the response text as it came
- a workflow tool answers its outputs as JSON text, as json, and each output as a variable
- a plugin tool forwards the plugin's messages
"""

import datetime as dt
import html
import json
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from apps.plugins import daemon

from . import api_tools, builtin
from .models import ApiToolProvider, McpToolProvider, WorkflowToolProvider
from .providers import plugin_id_of, plugin_provider


class ToolInvokeError(Exception):
    pass


class ToolMissing(Exception):
    pass


@dataclass
class ToolTarget:
    """A resolved tool: kind builtin | plugin | api | workflow | mcp."""

    kind: str
    provider_id: str
    tool_name: str
    parameters: list = field(default_factory=list)  # declared parameters [{name, required, form, type, ...}]
    plugin_id: str | None = None
    plugin_unique_identifier: str | None = None
    provider_row: Any = None
    declaration: dict | None = None
    icon: Any = None


# ------------------------------------------------------------------ resolve


def resolve(tenant_id, provider_type: str, provider_id: str, tool_name: str) -> ToolTarget:
    if provider_type in ("builtin", "plugin"):
        found = builtin.PROVIDERS.get(provider_id)
        if found is not None:
            tool = next((t for t in found.tools if t.name == tool_name), None)
            if tool is None:
                raise ToolMissing(f"Tool {tool_name} not found")
            return ToolTarget("builtin", provider_id, tool_name, tool.parameters,
                              icon=f"/console/api/workspaces/current/tool-provider/builtin/{provider_id}/icon")
        item = plugin_provider(tenant_id, provider_id)
        if not item:
            raise ToolMissing(f"plugin provider {provider_id} not found")
        declaration = item.get("declaration") or {}
        tool = next((t for t in declaration.get("tools") or [] if (t.get("identity") or {}).get("name") == tool_name), None)
        if tool is None:
            raise ToolMissing(f"Tool {tool_name} not found")
        identity = declaration.get("identity") or {}
        from .providers import plugin_icon_url

        return ToolTarget("plugin", provider_id, tool_name, tool.get("parameters") or [], plugin_id=item.get("plugin_id"),
                          plugin_unique_identifier=item.get("plugin_unique_identifier"), declaration=tool,
                          icon=plugin_icon_url(tenant_id, identity.get("icon")))
    if provider_type == "api":
        api_row = ApiToolProvider.objects.filter(tenant_id=tenant_id, id=provider_id).first() if _uuid(provider_id) else None
        if api_row is None:
            raise ToolMissing(f"api provider {provider_id} not found")
        row = api_row
        bundle = api_tools.bundle_of(row, tool_name)
        if bundle is None:
            raise ToolMissing(f"Tool {tool_name} not found")
        return ToolTarget("api", provider_id, tool_name, bundle.get("parameters") or [], provider_row=row, declaration=bundle,
                          icon=json.loads(row.icon) if row.icon.startswith("{") else row.icon)
    if provider_type == "workflow":
        wf_row = WorkflowToolProvider.objects.filter(tenant_id=tenant_id, id=provider_id).first() if _uuid(provider_id) else None
        if wf_row is None:
            raise ToolMissing(f"workflow provider {provider_id} not found")
        from . import workflow_tools

        return ToolTarget("workflow", provider_id, tool_name, workflow_tools.tool_parameters(wf_row), provider_row=wf_row,
                          icon=json.loads(wf_row.icon) if wf_row.icon.startswith("{") else wf_row.icon)
    if provider_type == "mcp":
        mcp_row = McpToolProvider.objects.filter(tenant_id=tenant_id, id=provider_id).first() if _uuid(provider_id) else None
        if mcp_row is None:
            raise ToolMissing("MCP tool not found")
        tools = json.loads(mcp_row.tools or "[]")
        tool = next((t for t in tools if t.get("name") == tool_name), None)
        if tool is None:
            raise ToolMissing(f"Tool with name {tool_name} not found")
        from . import mcp_providers

        return ToolTarget("mcp", provider_id, tool_name, mcp_providers.tool_parameters(tool), provider_row=mcp_row, declaration=tool,
                          icon=mcp_providers.icon_value(mcp_row))
    raise ToolMissing(f"provider type {provider_type} not found")


def cached_resolve(cache: dict | None, tenant_id, provider_type: str, provider_id: str, tool_name: str) -> ToolTarget:
    """resolve() once per run and tool (a run asks the daemon for a plugin provider once, as Dify does)."""
    if cache is None:
        return resolve(tenant_id, provider_type, provider_id, tool_name)
    key = (str(provider_type), provider_id, tool_name)
    # the engine thread (the node's runtime) and the run's own thread (its started event) ask at the same moment
    with cache.setdefault("lock", threading.Lock()):
        if key in cache:
            found = cache[key]
            if isinstance(found, Exception):
                raise found
            return found
        try:
            found = resolve(tenant_id, provider_type, provider_id, tool_name)
        except ToolMissing as exc:
            cache[key] = exc
            raise
        cache[key] = found
        return found


def node_extras(tenant_id, data: dict, cache: dict | None = None, base: str = "") -> dict:
    """`extras` of a tool node's events and executions [Hợp đồng]: the provider icon; a workflow tool also
    says so."""
    provider_type = str(data.get("provider_type") or "")
    if provider_type == "builtin" and data.get("provider_id") in builtin.PROVIDERS:
        return {"icon": f"{base}/console/api/workspaces/current/tool-provider/builtin/{data.get('provider_id')}/icon"}
    try:
        target = cached_resolve(cache, tenant_id, provider_type, str(data.get("provider_id") or ""), str(data.get("tool_name") or ""))
    except ToolMissing:
        return {}
    extras: dict = {"icon": target.icon}
    if target.kind == "workflow":
        extras["workflow_tool"] = True
    return extras


def _uuid(value) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F-]{36}", str(value or "")))


# ------------------------------------------------------------------ invoke


@dataclass
class CallContext:
    tenant_id: str
    user_id: str
    app_id: str | None = None
    conversation_id: str | None = None
    message_id: str | None = None
    call_depth: int = 0
    invoke_from: str = "debugger"


def invoke(target: ToolTarget, parameters: dict, ctx: CallContext) -> Iterator[tuple[str, Any]]:
    if target.kind == "builtin":
        yield from _builtin(target, parameters, ctx)
    elif target.kind == "plugin":
        yield from _plugin(target, parameters, ctx)
    elif target.kind == "api":
        yield from _api(target, parameters)
    elif target.kind == "workflow":
        yield from _workflow(target, parameters, ctx)
    elif target.kind == "mcp":
        from . import mcp_client

        yield from mcp_client.call_tool_messages(target.provider_row, target.tool_name, parameters)


# built-in ----------------------------------------------------------------------------------

STAMP = "%Y-%m-%d %H:%M:%S"


def _zone(name) -> ZoneInfo:
    return ZoneInfo(name or "UTC")


def _time(tool: str, p: dict) -> str:
    try:
        if tool == "current_time":
            return dt.datetime.now(_zone(p.get("timezone"))).strftime(p.get("format") or "%Y-%m-%d %H:%M:%S %Z")
        if tool == "weekday":
            day = dt.date(int(p["year"]), int(p["month"]), int(p["day"]))
            return f"{day.strftime('%B')} {day.day}, {day.year} is {day.strftime('%A')}."
        if tool == "timezone_conversion":
            moment = dt.datetime.strptime(str(p["current_time"]), STAMP).replace(tzinfo=_zone(p.get("current_timezone")))
            return moment.astimezone(_zone(p.get("target_timezone"))).strftime(STAMP)
        if tool == "timestamp_to_localtime":
            return dt.datetime.fromtimestamp(float(p["timestamp"]), _zone(p.get("timezone"))).strftime(STAMP)
        if tool == "localtime_to_timestamp":
            moment = dt.datetime.strptime(str(p["localtime"]), STAMP).replace(tzinfo=_zone(p.get("timezone")))
            return str(int(moment.timestamp()))
    except (KeyError, TypeError, ValueError) as exc:
        if tool == "weekday":
            return "Invalid date."
        return f"Error: {exc}"
    raise ToolMissing(f"Tool {tool} not found")


def _page_text(body: str, content_type: str) -> str:
    if "html" not in content_type:
        return body
    body = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", body)
    body = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h[1-6]>|</li>", "\n", body)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _builtin(target: ToolTarget, p: dict, ctx: CallContext) -> Iterator[tuple[str, Any]]:
    if target.provider_id == "time":
        yield "text", _time(target.tool_name, p)
    elif target.provider_id == "code":
        from apps.workflows.runtime import sandbox

        language = "nodejs" if p.get("language") == "javascript" else str(p.get("language") or "python3")
        try:
            yield "text", sandbox.run(language, str(p.get("code") or ""))
        except sandbox.CodeExecutionError as exc:
            raise ToolInvokeError(str(exc)) from exc
    elif target.provider_id == "webscraper":
        url = str(p.get("url") or "")
        headers = {"User-Agent": str(p.get("user_agent") or builtin.DEFAULT_USER_AGENT)}
        try:
            head = api_tools.request("HEAD", url, headers=headers)
            page = api_tools.request("GET", url, headers=headers)
        except Exception as exc:  # noqa: BLE001 - reported as the tool's error
            raise ToolInvokeError(f"Failed to read {url}: {exc}") from exc
        yield "text", _page_text(page.text, page.headers.get("content-type") or head.headers.get("content-type") or "")
    elif target.provider_id == "audio":
        raise ToolInvokeError("No speech model is configured in this workspace.")
    else:
        raise ToolMissing(f"Tool {target.tool_name} not found")


# plugin ------------------------------------------------------------------------------------


def _cast(kind: str | None, value):
    """One parameter value as its declared type: a canvas constant arrives as text ("0", "True")."""
    if value is None:
        return None
    if kind == "number" and isinstance(value, str):
        try:
            return float(value) if "." in value else int(value)
        except ValueError:
            return value
    if kind == "number" and isinstance(value, bool):
        return int(value)
    if kind == "boolean" and isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "y", "1")
    if kind == "boolean" and isinstance(value, (int, float)):
        return bool(value)
    if kind in ("string", "secret-input", "select") and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


def _plugin_value(value):
    """Files go to a plugin as data it can download from; other values as they are."""
    from graphon.file import File

    from apps.workflows.runtime.files import plugin_file

    if isinstance(value, File):
        return plugin_file(value)
    if isinstance(value, list) and value and all(isinstance(v, File) for v in value):
        return [plugin_file(v) for v in value]
    return value


def cast_parameters(declared: list, params: dict) -> dict:
    """Parameters as the tool declares them, the way the plugin daemon receives them from Dify
    (za rec-1: chunk_overlap_length 0, replace_consecutive_spaces_newlines_tabs true)."""
    types = {p.get("name"): p.get("type") for p in declared or []}
    return {name: _plugin_value(_cast(types.get(name), value)) for name, value in params.items()}


def _plugin(target: ToolTarget, p: dict, ctx: CallContext) -> Iterator[tuple[str, Any]]:
    from .plugin_auth import default_values

    _, short = plugin_id_of(target.provider_id)
    # the provider's default credential (none for a provider that needs none)
    credentials, credential_type = default_values(ctx.tenant_id, ctx.user_id, target.provider_id)
    payload = {"user_id": ctx.user_id, "conversation_id": ctx.conversation_id, "app_id": ctx.app_id, "message_id": ctx.message_id,
               "data": {"provider": short, "tool": target.tool_name, "credentials": credentials, "credential_type": credential_type,
                        "tool_parameters": cast_parameters(target.parameters, p)}}
    try:
        for chunk in daemon.stream(str(ctx.tenant_id), "dispatch/tool/invoke", payload, plugin_id=target.plugin_id,
                                   plugin_unique_identifier=target.plugin_unique_identifier):
            yield from plugin_message(chunk)
    except daemon.DaemonError as exc:
        raise ToolInvokeError(exc.with_request_id()) from exc


def plugin_message(chunk: dict) -> Iterator[tuple[str, Any]]:
    kind, message = chunk.get("type"), chunk.get("message") or {}
    if kind == "text":
        yield "text", message.get("text") or ""
    elif kind == "json":
        yield "json", message.get("json_object")
    elif kind == "variable":
        yield "variable", (message.get("variable_name"), message.get("variable_value"))
    elif kind in ("link", "image_link", "image", "binary_link"):
        yield "link", message.get("text")
    elif kind == "blob":
        yield "blob", (message, chunk.get("meta") or {})
    elif kind == "log":
        yield "log", message


# api ---------------------------------------------------------------------------------------


def _api(target: ToolTarget, p: dict) -> Iterator[tuple[str, Any]]:
    import httpx

    try:
        resp = api_tools.call(target.declaration or {}, api_tools.credentials_of(target.provider_row), p)
    except httpx.HTTPError as exc:
        raise ToolInvokeError(f"Failed to invoke tool: {exc}") from exc
    if resp.status_code >= 400:
        raise ToolInvokeError(f"Request failed with status code {resp.status_code} and {resp.text}")
    # the JSON comes before the text (yc: an agent strategy got "tool response: <json>." then the text)
    if "json" in (resp.headers.get("content-type") or ""):
        try:
            yield "json", resp.json()
        except ValueError:
            pass
    yield "text", resp.text


# workflow ----------------------------------------------------------------------------------


def _workflow(target: ToolTarget, p: dict, ctx: CallContext) -> Iterator[tuple[str, Any]]:
    from django.conf import settings

    from apps.applications.models import App
    from apps.workflows import drafts, runner

    if ctx.call_depth >= settings.WORKFLOW_CALL_MAX_DEPTH:
        raise ToolInvokeError(f"Max workflow call depth {settings.WORKFLOW_CALL_MAX_DEPTH} reached.")
    row = target.provider_row
    app = App.objects.filter(id=row.app_id).first()
    published = drafts.get_published(app) if app else None
    if app is None or published is None:
        raise ToolInvokeError("Workflow not found")
    llm_names = {x.get("name") for x in target.parameters if x.get("form") == "llm"}
    inputs = {k: v for k, v in p.items() if k in llm_names}
    if _uuid(ctx.user_id):
        spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=published, inputs=inputs, account_id=ctx.user_id,
                              user_ref=ctx.user_id, invoke_from=ctx.invoke_from, triggered_from="app-run")
    else:  # an end user's session (Service API, web app): the nested run is theirs too
        from apps.service_api.auth import end_user

        user = end_user(app, ctx.user_id)
        spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=published, inputs=inputs, end_user=user,
                              user_ref=user.session_id, invoke_from=ctx.invoke_from, triggered_from="app-run")
    final = runner.run_blocking(runner.RunStream(spec))
    data = final.get("data") or {}
    if data.get("status") not in ("succeeded", "partial-succeeded"):
        raise ToolInvokeError(str(data.get("error") or "workflow failed"))
    outputs = data.get("outputs") or {}
    yield "text", json.dumps(outputs, ensure_ascii=False)
    yield "json", outputs
    for key, value in outputs.items():
        yield "variable", (key, value)
