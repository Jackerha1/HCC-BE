"""Service API authentication: an app's API key (Authorization: Bearer app-...) and the end user
named by the request's "user" [Hợp đồng: error texts of Dify 1.20.0]."""

import time

from apps.applications.models import App, EndUser
from apps.workspaces.models import ApiToken
from core import kv
from core.errors import ApiError, unauthorized
from core.timefmt import utcnow_seconds

# Hash of API key id -> epoch second of its last use; batch_update_api_token_last_used writes it to
# api_tokens.last_used_at (yf: the column stays empty until that job runs).
LAST_USED_KEY = "api_token_last_used"


class AppContext:
    def __init__(self, app: App, token: ApiToken):
        self.app, self.token = app, token


def app_api(handler):
    """Authenticate an app's Service API key; the view receives (request, AppContext, **kwargs)."""

    def wrapped(request, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise unauthorized("Authorization header must be provided and start with 'Bearer'")
        token = ApiToken.objects.filter(token=header[7:].strip(), type="app").first()
        if token is None:
            raise unauthorized("Access token is invalid")
        app = App.objects.filter(id=token.app_id).first()
        if app is None or app.status != "normal":
            raise ApiError(404, "not_found", "App not found")
        if not app.enable_api:
            raise ApiError(403, "forbidden", "The app's API service has been disabled.")
        kv.client().hset(kv.key(LAST_USED_KEY), str(token.id), int(time.time()))
        return handler(request, AppContext(app, token), **kwargs)

    wrapped.__name__ = getattr(handler, "__name__", "app_api_view")
    return wrapped


def end_user(app: App, session_id: str | None, kind: str = "service-api") -> EndUser:
    """The end user of a session; `kind` "trigger" is the caller of a webhook (session DEFAULT-USER)."""
    session = session_id or "DEFAULT-USER"
    user = EndUser.objects.filter(tenant_id=app.tenant_id, app_id=app.id, session_id=session, type=kind).first()
    if user is None:
        now = utcnow_seconds()
        user = EndUser.objects.create(tenant_id=app.tenant_id, app_id=app.id, type=kind, is_anonymous=session_id is None,
                                      session_id=session, external_user_id=session_id, created_at=now, updated_at=now)
    return user


def require_user(value) -> str:
    if not value:
        raise ApiError(400, "invalid_param", "Arg user must be provided.")
    return value
