from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from dify_plugin.entities.oauth import TriggerOAuthCredentials
from dify_plugin.entities.provider_config import CredentialType
from dify_plugin.entities.trigger import Subscription, UnsubscribeResult
from dify_plugin.errors.trigger import TriggerProviderCredentialValidationError
from dify_plugin.interfaces.trigger import TriggerSubscriptionConstructor
from werkzeug import Request

API_KEY = "parity-trigger-key"
# The fake MCP server's consent page, as the browser asks for it (the flow forwards this host to it).
AUTHORIZE = "http://host.docker.internal:5019/app/authorize"


class TriggerProbeConstructor(TriggerSubscriptionConstructor):
    def _validate_api_key(self, credentials: Mapping[str, Any]) -> None:
        if credentials.get("api_key") != API_KEY:
            raise TriggerProviderCredentialValidationError("API key is not valid")

    def _oauth_get_authorization_url(self, redirect_uri: str, system_credentials: Mapping[str, Any]) -> str:
        query = {"client_id": system_credentials.get("client_id", ""), "redirect_uri": redirect_uri, "response_type": "code"}
        return f"{AUTHORIZE}?{urlencode(query)}"

    def _oauth_get_credentials(self, redirect_uri: str, system_credentials: Mapping[str, Any], request: Request) -> TriggerOAuthCredentials:
        return TriggerOAuthCredentials(credentials={"access_token": f"token-{request.args.get('code', '')}"}, expires_at=-1)

    def _oauth_refresh_credentials(self, redirect_uri: str, system_credentials: Mapping[str, Any], credentials: Mapping[str, Any]):
        return TriggerOAuthCredentials(credentials=dict(credentials), expires_at=-1)

    def _create_subscription(
        self, endpoint: str, parameters: Mapping[str, Any], credentials: Mapping[str, Any], credential_type: CredentialType
    ) -> Subscription:
        # A real provider registers `endpoint` as a webhook with the external service here.
        return Subscription(endpoint=endpoint, parameters=parameters, properties={"external_id": f"room-{parameters.get('room', '')}"})

    def _delete_subscription(
        self, subscription: Subscription, credentials: Mapping[str, Any], credential_type: CredentialType
    ) -> UnsubscribeResult:
        return UnsubscribeResult(success=True, message="removed")

    def _refresh_subscription(
        self, subscription: Subscription, credentials: Mapping[str, Any], credential_type: CredentialType
    ) -> Subscription:
        return subscription
