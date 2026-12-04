from dify_plugin.entities.trigger import EventDispatch, Subscription
from dify_plugin.errors.trigger import TriggerValidationError
from dify_plugin.interfaces.trigger import Trigger
from werkzeug import Request, Response


class TriggerProbe(Trigger):
    def _dispatch_event(self, subscription: Subscription, request: Request) -> EventDispatch:
        secret = subscription.properties.get("webhook_secret")
        if secret and request.headers.get("X-Parity-Secret") != secret:
            raise TriggerValidationError("wrong secret")
        payload = request.get_json(silent=True) or {}
        return EventDispatch(events=["message"], response=Response('{"ok": true}', mimetype="application/json"), payload=payload)
