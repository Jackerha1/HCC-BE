"""GET /hello: the endpoint's settings, as JSON. The token (a secret setting) is answered too, so a flow can see
that editing an endpoint keeps a secret it sends back masked."""

import json
from collections.abc import Mapping

from dify_plugin import Endpoint
from werkzeug import Request, Response


class HelloEndpoint(Endpoint):
    def _invoke(self, r: Request, values: Mapping, settings: Mapping) -> Response:
        return Response(
            json.dumps({"greeting": settings.get("greeting", ""), "token": settings.get("token", "")}),
            status=200,
            content_type="application/json",
        )
