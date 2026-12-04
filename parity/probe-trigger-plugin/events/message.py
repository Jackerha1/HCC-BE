from collections.abc import Mapping
from typing import Any

from dify_plugin.errors.trigger import EventIgnoreError
from dify_plugin.interfaces.trigger import Event, Variables
from werkzeug import Request


class MessageEvent(Event):
    def _on_event(self, request: Request, parameters: Mapping[str, Any], payload: Mapping[str, Any]) -> Variables:
        text = str(payload.get("text", ""))
        keyword = parameters.get("keyword")
        if keyword and keyword not in text:
            raise EventIgnoreError()
        return Variables(variables={"text": text})
