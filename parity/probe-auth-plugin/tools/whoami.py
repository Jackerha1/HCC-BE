from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class WhoamiTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        kind = "oauth" if "access_token" in (self.runtime.credentials or {}) else "api-key"
        yield self.create_json_message({"credential": kind, "note": str(tool_parameters.get("note", ""))})
