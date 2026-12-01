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

from apps.service_api.auth import AppContext, app_api, end_user
from core.errors import ApiError
from core.http import ok
from core.payload import body

from . import drafts, runner


class WorkflowRunPayload(BaseModel):
    inputs: dict
    files: list[dict] | None = None
    response_mode: Literal["blocking", "streaming"] | None = None
    user: str | None = None


def _require_workflow(app):
    if app.mode != "workflow":
        raise ApiError(400, "not_workflow_app", "Please check if your app mode matches the right API route.")


@app_api
def workflow_run(request, ctx: AppContext):
    _require_workflow(ctx.app)
    published = drafts.get_published(ctx.app)
    if published is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    return _run(request, ctx, published)


@app_api
def workflow_version_run(request, ctx: AppContext, workflow_id):
    """POST /v1/workflows/<workflow_id>/run: a given published version of the workflow."""
    import uuid

    from .models import Workflow

    _require_workflow(ctx.app)
    try:
        uuid.UUID(str(workflow_id))
        workflow = Workflow.objects.filter(id=workflow_id, app_id=ctx.app.id).exclude(version="draft").first()
    except ValueError:
        workflow = None
    if workflow is None:
        raise ApiError(404, "not_found", f"Workflow not found with id: {workflow_id}")
    return _run(request, ctx, workflow)


def _run(request, ctx: AppContext, published):
    app = ctx.app
    payload = body(request, WorkflowRunPayload, style="pydantic")
    if not payload.user:
        raise ApiError(400, "invalid_param", "Arg user must be provided.")
    user = end_user(app, payload.user)
    spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=published, inputs=payload.inputs or {},
                          files=payload.files or [], end_user=user, user_ref=user.session_id, invoke_from="service-api",
                          triggered_from="app-run", app_log_from="service-api")
    try:
        runner.validate_inputs(spec, runner.graph_of(spec))
    except runner.InputError as exc:
        raise ApiError(400, "invalid_param", exc.message) from exc
    if payload.response_mode == "streaming":
        from .execution import stream_in_worker

        return stream_in_worker(spec)
    final = runner.run_blocking(runner.RunStream(spec))
    data = dict(final.get("data") or {})
    for key in ("created_by", "exceptions_count", "files"):
        data.pop(key, None)
    if final.get("event") == "workflow_paused":  # a run waiting at a form (ye): the run so far, not finished
        data.pop("workflow_run_id", None)
        data.update(id=final.get("workflow_run_id"), workflow_id=str(published.id), error=None, finished_at=None)
    return ok({"task_id": final.get("task_id"), "workflow_run_id": final.get("workflow_run_id"), "data": data})


def run_detail_dict(run) -> dict:
    import json

    return {"id": str(run.id), "workflow_id": str(run.workflow_id), "status": run.status, "inputs": run.inputs,
            "outputs": json.loads(run.outputs) if run.outputs else {}, "error": run.error, "total_steps": run.total_steps,
            "total_tokens": run.total_tokens, "created_at": runner.epoch(run.created_at), "finished_at": runner.epoch(run.finished_at),
            "elapsed_time": run.elapsed_time}


@app_api
def workflow_run_detail(request, ctx: AppContext, workflow_run_id):
    from .models import WorkflowRun

    run = _find_run(ctx.app, workflow_run_id)
    if run is None:
        raise ApiError(404, "not_found", "Workflow run not found.")
    assert isinstance(run, WorkflowRun)
    return ok(run_detail_dict(run))


def _find_run(app, run_id):
    import uuid

    from .models import WorkflowRun

    try:
        uuid.UUID(str(run_id))
    except ValueError:
        return None
    return WorkflowRun.objects.filter(id=run_id, app_id=app.id).first()


def run_events(app, run_id, user):
    """The event stream of a run: a finished run answers its workflow_finished event (task id = run id)."""
    import json

    from django.http import StreamingHttpResponse

    run = _find_run(app, run_id)
    if run is None:
        raise ApiError(404, "not_found", f"WorkflowRun not found, id={run_id}")
    created_by = {"id": str(user.id),
                  "user": user.session_id} if run.created_by_role == "end_user" else runner.account_brief(run.created_by)
    data = {"id": str(run.id), "workflow_id": str(run.workflow_id), "status": run.status,
            "outputs": json.loads(run.outputs) if run.outputs else None, "error": run.error, "elapsed_time": run.elapsed_time,
            "total_tokens": run.total_tokens, "total_steps": run.total_steps, "created_by": created_by,
            "created_at": runner.epoch(run.created_at), "finished_at": runner.epoch(run.finished_at),
            "exceptions_count": run.exceptions_count,
            "files": []}
    event = {"event": "workflow_finished", "workflow_run_id": str(run.id), "task_id": str(run.id), "data": data}
    resp = StreamingHttpResponse(iter([runner.sse(event)]), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    return resp


@app_api
def workflow_events(request, ctx: AppContext, workflow_run_id):
    _require_workflow(ctx.app)
    return run_events(ctx.app, workflow_run_id, end_user(ctx.app, request.GET.get("user")))


@app_api
def workflow_logs(request, ctx: AppContext):
    from . import monitoring

    _require_workflow(ctx.app)
    return ok(monitoring.app_logs(request, ctx.app, service=True))
