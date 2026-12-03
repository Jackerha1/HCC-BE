"""Routes of human-input forms and paused runs [Hợp đồng: paths, answers, error codes and texts].

Measured on Dify 1.20.0 (flow ye-human-input):
- version 1 by token: the console opens the console and backstage tokens (others "form not found,
  token=<t>"), the web app any token (with the app's site), the Service API none ("Form not found");
  answering twice answers 412 human_input_form_submitted, a timed-out form 412 human_input_form_expired
- version 2: the web app form needs the visitor's passport (the run's initiator), the Service API reads
  it in the version-1 shape, the console and the public routes do not open it; answering twice 409
- the Service API (flow yg) reads and answers the forms of its key's app: version 2, and version 1 behind
  the web app recipient's token of a published run; answering needs `user` (400), `inputs` (422), a known
  action (400 invalid_form_data), any end user may answer, twice answers 412; the public route answers
  404 to every token (GET: the form is unavailable, POST: email verification)
- an upload token answers its expiry (the form's); uploading needs one (401 upload_token_required)
- pause-details: when the run paused and at which forms; nothing once it went on
"""

import json
import secrets

from pydantic import BaseModel, ConfigDict

from apps.service_api.auth import AppContext, app_api
from apps.web_api.views import WebContext, web_app
from apps.workflows.models import HumanInputDelivery as V2Delivery
from apps.workflows.models import HumanInputForm as V2Form
from apps.workflows.models import HumanInputRecipient as V2Recipient
from core.errors import ApiError
from core.http import console, ok
from core.payload import body, json_body, validate
from core.timefmt import epoch, utcnow

from . import forms
from .models import HumanInputForm, HumanInputFormRecipient, HumanInputFormUploadToken

NOT_ACCEPTED = "The approval could not be accepted."
UNAVAILABLE = "The form is unavailable or the submission could not be accepted."
CONSOLE_TYPES = ("console", "backstage")


class SubmitPayload(BaseModel):
    inputs: dict = {}
    action: str


def _recipient(token: str) -> HumanInputFormRecipient | None:
    return HumanInputFormRecipient.objects.filter(access_token=token).first() if token else None


def _form_of(recipient) -> HumanInputForm | None:
    return HumanInputForm.objects.filter(id=recipient.form_id).first() if recipient else None


def _definition(form: HumanInputForm) -> dict:
    return json.loads(form.form_definition or "{}")


def _expired(form) -> bool:
    return form.status in ("timeout", "expired") or form.expiration_time < utcnow().replace(tzinfo=None)


def _resume_later(run_id):
    from .tasks import resume_app_execution

    if run_id:
        resume_app_execution.delay(str(run_id))


def _submit_v1(form: HumanInputForm, recipient, payload: SubmitPayload, account_id=None, end_user_id=None):
    if form.status == "submitted":
        raise ApiError(412, "human_input_form_submitted", f"This form has already been submitted by another user, form_id={form.id}")
    if _expired(form):
        raise ApiError(412, "human_input_form_expired", f"This form has expired, form_id={form.id}")
    actions = {a.get("id") for a in _definition(form).get("user_actions") or []}
    if payload.action not in actions:
        raise ApiError(400, "invalid_form_data", f"Invalid action: {payload.action}")  # flow yg
    now = utcnow()
    form.status, form.selected_action_id, form.submitted_data = "submitted", payload.action, json.dumps(payload.inputs, ensure_ascii=False)
    form.submitted_at, form.completed_by_recipient_id, form.submission_user_id, form.updated_at = now, recipient.id, account_id, now
    if end_user_id is not None:
        form.submission_end_user_id = end_user_id
    form.save()
    _resume_later(form.workflow_run_id)


def _submit_v2(form, delivery, recipient, payload) -> None:
    """A version-2 answer through the Service API (flow yg): the same checks and codes as version 1, the
    submitter recorded as the token's recipient and delivery."""
    if form.status == "submitted":
        raise ApiError(412, "human_input_form_submitted", f"This form has already been submitted by another user, form_id={form.id}")
    if _expired(form):
        raise ApiError(412, "human_input_form_expired", f"This form has expired, form_id={form.id}")
    resolved = json.loads(form.resolved_form or "{}")
    if payload.action not in {a.get("id") for a in resolved.get("actions") or []}:
        raise ApiError(400, "invalid_form_data", "Unknown form action")
    _store_v2_answer(form, delivery, recipient, payload)


def _store_v2_answer(form, delivery, recipient, payload) -> None:
    now = utcnow()
    form.status, form.selected_action_id = "submitted", payload.action
    form.raw_submission_inputs = json.dumps(payload.inputs, ensure_ascii=False)
    form.normalized_submission_data = json.dumps({k: {"value": v, "value_type": forms.build_segment(v).value_type.value}
                                                  for k, v in payload.inputs.items()}, ensure_ascii=False)
    form.submitted_at, form.updated_at = now, now
    form.submitted_by_recipient_id, form.submitted_by_delivery_id = recipient.id if recipient else None, delivery.id
    form.save()
    _resume_later(form.workflow_run_id)


# ---------------------------------------------------------------------------- version 1


@console
def console_form(request, ctx, token):
    recipient = _recipient(token)
    form = _form_of(recipient) if recipient and recipient.recipient_type in CONSOLE_TYPES else None
    if form is None:
        raise ApiError(404, "not_found", f"form not found, token={token}")
    if request.method == "POST":
        _submit_v1(form, recipient, body(request, SubmitPayload), account_id=None)
        return ok({})
    definition = _definition(form)
    return ok({**definition, "expiration_time": epoch(form.expiration_time)})


def _site(app_id) -> dict:
    from apps.applications.models import App, Site
    from apps.service_api import views as service

    app = App.objects.get(id=app_id)
    site = service.site_dict(Site.objects.get(app_id=app.id))
    site["prompt_public"] = False
    from apps.web_api.views import logo_fields

    return {"app_id": str(app.id), "end_user_id": None, "enable_site": app.enable_site, "site": site, "model_config": None, "plan": "basic",
            **logo_fields(app.tenant_id), "mode": app.mode}


def web_form(request, token):
    recipient = _recipient(token)
    form = _form_of(recipient)
    if form is None:
        raise ApiError(404, "not_found", "Form not found")
    if request.method == "POST":
        _submit_v1(form, recipient, validate(SubmitPayload, json_body(request) or {}))
        return ok({})
    definition = _definition(form)
    return ok({"expiration_time": epoch(form.expiration_time), "form_content": form.rendered_content,
               "inputs": definition.get("inputs") or [],
               "resolved_default_values": {}, "user_actions": definition.get("user_actions") or [], "site": _site(form.app_id)})


def web_upload_token(request, token):
    recipient = _recipient(token)
    form = _form_of(recipient)
    if form is None:
        raise ApiError(404, "not_found", "Form not found")
    upload = HumanInputFormUploadToken.objects.create(
        id=forms.uuid7(), tenant_id=form.tenant_id, app_id=form.app_id, form_id=form.id, recipient_id=recipient.id,
        token=secrets.token_urlsafe(32), created_at=utcnow(), updated_at=utcnow())
    return ok({"expires_at": epoch(form.expiration_time), "upload_token": upload.token})


def form_files(request):
    """Uploading a file to a form needs an upload token (Authorization: Bearer <token>)."""
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    upload = HumanInputFormUploadToken.objects.filter(token=token).first() if token else None
    if upload is None:
        raise ApiError(401, "upload_token_required", "Upload token is required.")
    raise ApiError(400, "invalid_param", "No file uploaded.")


class ServiceSubmitPayload(BaseModel):
    inputs: dict
    action: str
    user: str | None = None


@app_api
def service_form(request, ctx: AppContext, token):
    """/v1/form/human_input/<token> (flows ye, yg): a form of the key's app, a version-2 form (read in the
    version-1 shape) or a version-1 form behind its web app recipient's token; version-1 tokens of the
    console, backstage or mail are not found. Answering needs `user` (any end user of the app may answer)."""
    from apps.service_api.auth import end_user

    payload = None
    if request.method == "POST":
        payload = validate(ServiceSubmitPayload, json_body(request) or {})
        if not payload.user:
            raise ApiError(400, "invalid_param", "Arg user must be provided.")
    v2, delivery = _v2_form(token)
    if v2 is not None and str(v2.app_id) == str(ctx.app.id):
        if payload is not None:
            _submit_v2(v2, delivery, V2Recipient.objects.filter(id=delivery.recipient_id).first(), payload)
            return ok({})
        resolved = json.loads(v2.resolved_form or "{}")
        return ok({"expiration_time": epoch(v2.expiration_time), "form_content": resolved.get("legacy_form_content") or "",
                   "inputs": _v2_inputs(resolved), "resolved_default_values": {}, "user_actions": resolved.get("actions") or []})
    recipient = _recipient(token)
    form = _form_of(recipient) if recipient is not None and recipient.recipient_type == "standalone_web_app" else None
    if form is None or str(form.app_id) != str(ctx.app.id):
        raise ApiError(404, "not_found", "Form not found")
    if payload is not None:
        _submit_v1(form, recipient, SubmitPayload(inputs=payload.inputs, action=payload.action),
                   end_user_id=end_user(ctx.app, payload.user).id)
        return ok({})
    definition = _definition(form)
    return ok({"expiration_time": epoch(form.expiration_time), "form_content": form.rendered_content,
               "inputs": definition.get("inputs") or [], "resolved_default_values": {},
               "user_actions": definition.get("user_actions") or []})


# ---------------------------------------------------------------------------- version 2


def _v2_form(token: str):
    delivery = V2Delivery.objects.filter(token_hash=forms.token_hash(token)).first() if token else None
    form = V2Form.objects.filter(id=delivery.form_id).first() if delivery else None
    return form, delivery


def _v2_inputs(resolved: dict) -> list:
    kinds = {v: k for k, v in forms.PART_TYPES.items()}
    return [{"default": p.get("default_config"), "output_variable_name": p.get("output_variable_name"),
             "type": kinds.get(p.get("type"), "paragraph")} for p in resolved.get("parts") or [] if p.get("type") != "markdown_fragment"]


def _v2_parts(resolved: dict) -> list:
    out = []
    for part in resolved.get("parts") or []:
        if part.get("type") == "markdown_fragment":
            out.append(part)
        else:
            out.append({"default_value": part.get("resolved_default_value", ""), "output_variable_name": part.get("output_variable_name"),
                        "type": part.get("type")})
    return out


def _v2_mine(token: str, subject_type: str, subject_id, missing: str):
    form, delivery = _v2_form(token)
    recipient = V2Recipient.objects.filter(id=delivery.recipient_id).first() if delivery else None
    if form is None or recipient is None or recipient.subject_type != subject_type or recipient.subject_value != str(subject_id):
        raise ApiError(404, "not_found", missing)
    return form, delivery, recipient


class V2SubmitPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    inputs: dict = {}
    action: str


def _v2_answer(request, form, delivery, recipient):
    """GET: the form as its recipient sees it; POST: the answer (once: then 409), the run goes on."""
    resolved = json.loads(form.resolved_form or "{}")
    if request.method == "POST":
        payload = validate(V2SubmitPayload, json_body(request) or {})
        if form.status != "waiting" or _expired(form):
            raise ApiError(409, "already_submitted", NOT_ACCEPTED)
        if payload.action not in {a.get("id") for a in resolved.get("actions") or []}:
            raise ApiError(400, "invalid_param", NOT_ACCEPTED)
        _store_v2_answer(form, delivery, recipient, payload)
        return ok({})
    return ok({"expiration_time": epoch(form.expiration_time),
               "resolved_form": {**{k: v for k, v in resolved.items() if k != "parts"}, "parts": _v2_parts(resolved)}})


@web_app
def v2_web_form(request, ctx: WebContext, token):
    return _v2_answer(request, *_v2_mine(token, "end_user", ctx.end_user.id, NOT_ACCEPTED))


@console
def v2_console_form(request, ctx, token):
    """The console opens forms whose recipient is the account (a debugger run: flow s); others are not found (ye)."""
    return _v2_answer(request, *_v2_mine(token, "account", ctx.account.id, "The form could not be retrieved."))


@web_app
def v2_files(request, ctx: WebContext):
    raise ApiError(401, "upload_token_required", "Upload token is required.")


def v2_public(request, token):
    raise ApiError(404, "human_input_form_not_found", UNAVAILABLE)


def v2_access_request(request, token):
    raise ApiError(404, "human_input_form_not_found", "Unable to complete email verification.")


# ---------------------------------------------------------------------------- paused runs


def _run_of(ctx, run_id):
    from apps.workflows.models import WorkflowRun

    run = WorkflowRun.objects.filter(id=run_id, tenant_id=ctx.tenant.id).first()
    if run is None:
        raise ApiError(404, "not_found", "Workflow run not found")  # flow s
    return run


@console
def pause_details(request, ctx, run_id):
    from apps.workflows.models import WorkflowNodeExecution, WorkflowPause, WorkflowPauseReason

    run = _run_of(ctx, run_id)
    pause = WorkflowPause.objects.filter(workflow_run_id=run.id, resumed_at__isnull=True).first() if run.status == "paused" else None
    if pause is None:
        return ok({"paused_at": None, "paused_nodes": []})
    nodes = []
    for reason in WorkflowPauseReason.objects.filter(pause_id=pause.id).order_by("created_at"):
        row = WorkflowNodeExecution.objects.filter(workflow_run_id=run.id, node_id=reason.node_id).order_by("-created_at").first()
        version = "2" if V2Form.objects.filter(id=reason.form_id).exists() else "1"
        nodes.append({"node_id": reason.node_id, "node_title": row.title if row else "",
                      "pause_type": {"type": "human_input", "form_id": reason.form_id, "form_version": version,
                                     "backstage_input_url": None}})
    return ok({"paused_at": pause.created_at.isoformat() + "Z", "paused_nodes": nodes})


@console
def run_events(request, ctx, run_id):
    from apps.applications.models import App
    from apps.workflows import service_api as wservice

    run = _run_of(ctx, run_id)
    return wservice.run_events(App.objects.get(id=run.app_id), str(run.id), None)

