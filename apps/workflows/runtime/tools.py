"""Tool runtime of the tool node. Phase 5 serves the built-in `time` provider (tool names, parameter
names and output texts are the contract; the implementation is HCC-BE's own). Tool providers,
plugin tools and the other built-in providers come with the tools module."""

import datetime as dt
from collections.abc import Generator, Mapping
from typing import Any, cast
from zoneinfo import ZoneInfo

from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.nodes.tool_runtime_entities import ToolRuntimeHandle, ToolRuntimeMessage, ToolRuntimeParameter

from . import files

STAMP = "%Y-%m-%d %H:%M:%S"


def _text(text: str) -> ToolRuntimeMessage:
    return ToolRuntimeMessage(type=ToolRuntimeMessage.MessageType.TEXT, message=ToolRuntimeMessage.TextMessage(text=text))


def _zone(name: str | None) -> ZoneInfo:
    return ZoneInfo(name or "UTC")


def current_time(p: Mapping[str, Any]) -> str:
    return dt.datetime.now(_zone(p.get("timezone"))).strftime(p.get("format") or "%Y-%m-%d %H:%M:%S %Z")


def weekday(p: Mapping[str, Any]) -> str:
    try:
        day = dt.date(int(p["year"]), int(p["month"]), int(p["day"]))
    except (KeyError, TypeError, ValueError):
        return "Invalid date."
    return f"{day.strftime('%B')} {day.day}, {day.year} is {day.strftime('%A')}."


def timezone_conversion(p: Mapping[str, Any]) -> str:
    try:
        moment = dt.datetime.strptime(str(p["current_time"]), STAMP).replace(tzinfo=_zone(p.get("current_timezone")))
        return moment.astimezone(_zone(p.get("target_timezone"))).strftime(STAMP)
    except (KeyError, ValueError) as exc:
        return f"Error: {exc}"


def timestamp_to_localtime(p: Mapping[str, Any]) -> str:
    try:
        return dt.datetime.fromtimestamp(float(p["timestamp"]), _zone(p.get("timezone"))).strftime(STAMP)
    except (KeyError, TypeError, ValueError) as exc:
        return f"Error: {exc}"


def localtime_to_timestamp(p: Mapping[str, Any]) -> str:
    try:
        moment = dt.datetime.strptime(str(p["localtime"]), STAMP).replace(tzinfo=_zone(p.get("timezone")))
        return str(int(moment.timestamp()))
    except (KeyError, ValueError) as exc:
        return f"Error: {exc}"


TIME_TOOLS = {
    "current_time": (current_time, [("format", False), ("timezone", False)]),
    "weekday": (weekday, [("year", True), ("month", True), ("day", True)]),
    "timezone_conversion": (timezone_conversion, [("current_time", True), ("current_timezone", True), ("target_timezone", True)]),
    "timestamp_to_localtime": (timestamp_to_localtime, [("timestamp", True), ("timezone", False)]),
    "localtime_to_timestamp": (localtime_to_timestamp, [("localtime", True), ("timezone", False)]),
}
BUILTIN = {"time": TIME_TOOLS}


class ToolNotFound(Exception):
    pass


class ToolRuntime:
    def __init__(self, services):
        self.services = services

    def get_runtime(self, *, node_id: str, node_data, variable_pool=None, node_execution_id: str | None = None) -> ToolRuntimeHandle:
        provider = BUILTIN.get(node_data.provider_id) if node_data.provider_type == "builtin" else None
        if provider is None or node_data.tool_name not in provider:
            raise ToolNotFound(f"tool {node_data.provider_id}/{node_data.tool_name} not found")
        return ToolRuntimeHandle(raw=provider[node_data.tool_name])

    def get_runtime_parameters(self, *, tool_runtime: ToolRuntimeHandle):
        return [ToolRuntimeParameter(name=name, required=required) for name, required in cast(Any, tool_runtime.raw)[1]]

    def invoke(self, *, tool_runtime: ToolRuntimeHandle, tool_parameters: Mapping[str, Any], workflow_call_depth: int,
               provider_name: str) -> Generator[ToolRuntimeMessage]:
        yield _text(cast(Any, tool_runtime.raw)[0](tool_parameters))

    def get_usage(self, *, tool_runtime: ToolRuntimeHandle) -> LLMUsage:
        return LLMUsage.empty_usage()

    def build_file_reference(self, *, mapping: Mapping[str, Any]):
        return files.from_mapping(self.services.tenant_id, mapping)
