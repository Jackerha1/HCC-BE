from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities import I18nObject, ParameterOption
from dify_plugin.entities.tool import ToolInvokeMessage


class EchoTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        text = str(tool_parameters.get("text", ""))
        yield self.create_text_message(text)
        yield self.create_json_message({"echo": text, "length": len(text)})

    def fetch_parameter_options(self, parameter: str) -> list[ParameterOption]:
        if parameter != "color":
            return []
        return [ParameterOption(value=v, label=I18nObject(en_US=v.title())) for v in ("red", "green", "blue")]
