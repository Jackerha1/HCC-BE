"""Service API of a workflow app: POST /v1/workflows/run with an app key [Hợp đồng: request fields inputs,
response_mode, user, files; blocking answer task_id, workflow_run_id, data].

Measured on Dify 1.20.0 (flow s):
- the published workflow runs as the end user named by "user" (an end user of type "service-api",
  not anonymous, created the first time that session id is seen); sys.user_id is that session id
- the run is triggered_from "app-run"; a workflow app log (created_from "service-api") is written when
  the run ends
- blocking answers {task_id, workflow_run_id, data: {id, workflow_id, status, outputs, error,
  elapsed_time, total_tokens, total_steps, created_at, finished_at}}; streaming answers the console's
  events, with workflow_finished.created_by {id, user}
- inputs that fail the start form are refused before the run with 400 invalid_param (no run is kept)
"""

from typing import Literal

from pydantic import BaseModel

from apps.applications.models import App, EndUser
from apps.workspaces.models import ApiToken
from core.errors import ApiError, unauthorized
from core.http import ok
from core.payload import body
from core.timefmt import utcnow_seconds

from . import drafts, runner


class AppContext:
    def __init__(self, app: App, token: ApiToken):
        self.app, self.token = app, token


def app_api(handler):
    """Authenticate an app's Service API key (Authorization: Bearer app-...)."""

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
            raise ApiError(403, "forbidden", "The service API of this app is disabled.")
        token.last_used_at = utcnow_seconds()
        token.save(update_fields=["last_used_at"])
        return handler(request, AppContext(app, token), **kwargs)

    wrapped.__name__ = getattr(handler, "__name__", "app_api_view")
    return wrapped


def end_user(app: App, session_id: str | None) -> EndUser:
    session = session_id or "DEFAULT-USER"
    user = EndUser.objects.filter(tenant_id=app.tenant_id, app_id=app.id, session_id=session, type="service-api").first()
    if user is None:
        now = utcnow_seconds()
        user = EndUser.objects.create(tenant_id=app.tenant_id, app_id=app.id, type="service-api", is_anonymous=session_id is None,
                                      session_id=session, created_at=now, updated_at=now)
    return user


class WorkflowRunPayload(BaseModel):
    inputs: dict
    files: list[dict] | None = None
    response_mode: Literal["blocking", "streaming"] | None = None
    user: str | None = None


@app_api
def workflow_run(request, ctx: AppContext):
    app = ctx.app
    if app.mode != "workflow":
        raise ApiError(400, "not_workflow_app", "Please check if your app mode matches the right API route.")
    payload = body(request, WorkflowRunPayload, style="pydantic")
    published = drafts.get_published(app)
    if published is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    user = end_user(app, payload.user)
    spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=published, inputs=payload.inputs or {},
                          files=payload.files or [], end_user=user, user_ref=user.session_id, invoke_from="service-api",
                          triggered_from="app-run", app_log_from="service-api")
    try:
        runner.validate_inputs(spec, runner.graph_of(spec))
    except runner.InputError as exc:
        raise ApiError(400, "invalid_param", exc.message) from exc
    stream = runner.RunStream(spec)
    if payload.response_mode == "streaming":
        return runner.stream_response(stream)
    final = runner.run_blocking(stream)
    data = dict(final.get("data") or {})
    for key in ("created_by", "exceptions_count", "files"):
        data.pop(key, None)
    return ok({"task_id": final.get("task_id"), "workflow_run_id": final.get("workflow_run_id"), "data": data})
