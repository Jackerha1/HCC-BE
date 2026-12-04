from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from dify_plugin import ToolProvider
from dify_plugin.entities.oauth import ToolOAuthCredentials
from dify_plugin.errors.tool import ToolProviderCredentialValidationError
from werkzeug import Request

API_KEY = "parity-tool-key"
# The fake MCP server's consent page, as the browser asks for it (the flow forwards this host to the
# fake server; Dify's containers reach the same address through the recorder).
AUTHORIZE = "http://host.docker.internal:5019/app/authorize"


class AuthProbeProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        if credentials.get("api_key") != API_KEY:
            raise ToolProviderCredentialValidationError("API key is not valid")

    def _oauth_get_authorization_url(self, redirect_uri: str, system_credentials: Mapping[str, Any]) -> str:
        query = {"client_id": system_credentials.get("client_id", ""), "redirect_uri": redirect_uri, "response_type": "code"}
        return f"{AUTHORIZE}?{urlencode(query)}"

    def _oauth_get_credentials(self, redirect_uri: str, system_credentials: Mapping[str, Any], request: Request) -> ToolOAuthCredentials:
        code = request.args.get("code", "")
        if not code:
            raise ToolProviderCredentialValidationError("no authorization code")
        return ToolOAuthCredentials(credentials={"access_token": f"token-{code}"}, expires_at=-1)

    def _oauth_refresh_credentials(
        self, redirect_uri: str, system_credentials: Mapping[str, Any], credentials: Mapping[str, Any]
    ) -> ToolOAuthCredentials:
        return ToolOAuthCredentials(credentials=dict(credentials), expires_at=-1)
