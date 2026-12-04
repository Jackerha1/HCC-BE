from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from dify_plugin.entities.datasource import DatasourceOAuthCredentials
from dify_plugin.errors.tool import DatasourceOAuthError, ToolProviderCredentialValidationError
from dify_plugin.interfaces.datasource import DatasourceProvider
from werkzeug import Request

API_KEY = "parity-datasource-key"
# The fake MCP server's consent page, as the browser asks for it (the flow forwards this host to it).
AUTHORIZE = "http://host.docker.internal:5019/app/authorize"


class DatasourceProbeProvider(DatasourceProvider):
    def _validate_credentials(self, credentials: Mapping[str, Any]) -> None:
        if credentials.get("api_key") != API_KEY:
            raise ToolProviderCredentialValidationError("API key is not valid")

    def _oauth_get_authorization_url(self, redirect_uri: str, system_credentials: Mapping[str, Any]) -> str:
        query = {"client_id": system_credentials.get("client_id", ""), "redirect_uri": redirect_uri, "response_type": "code"}
        return f"{AUTHORIZE}?{urlencode(query)}"

    def _oauth_get_credentials(
        self, redirect_uri: str, system_credentials: Mapping[str, Any], request: Request
    ) -> DatasourceOAuthCredentials:
        code = request.args.get("code", "")
        if not code:
            raise DatasourceOAuthError("no authorization code")
        return DatasourceOAuthCredentials(name="Parity workspace", credentials={"access_token": f"token-{code}"})

    def _oauth_refresh_credentials(
        self, redirect_uri: str, system_credentials: Mapping[str, Any], credentials: Mapping[str, Any]
    ) -> DatasourceOAuthCredentials:
        return DatasourceOAuthCredentials(name="Parity workspace", credentials=dict(credentials))
