"""Celery tasks of human input, under Dify's names [Hợp đồng: task names]:
  tasks.mail_human_input_delivery_task.dispatch_human_input_email_task      mail a form to its email recipients
  tasks.mail_human_input_delivery_task.dispatch_human_input_form_delivery_task  deliver a form (its mail)
  resume_app_execution                                                       go on with a paused run
  human_input_form_timeout.check_and_resume                                  (beat) time out late forms and go on
  human_input_v2_form_timeout.handle                                         the late version-2 forms of one run

Measured on Dify 1.20.0 (flow ye-human-input): a form past its expiration_time turns "timeout" and its run
goes on by the node's __timeout branch; a submitted or timed-out form cannot be answered again (412).
"""

import json
import logging

from celery import shared_task

from core import mail
from core.timefmt import utcnow

from . import forms
from .models import HumanInputForm, HumanInputFormDelivery, HumanInputFormRecipient

logger = logging.getLogger(__name__)


@shared_task(name="tasks.mail_human_input_delivery_task.dispatch_human_input_email_task")
def dispatch_human_input_email_task(form_id: str, *args, **kwargs):
    deliveries = {str(d.id): json.loads(d.channel_payload or "{}")
                  for d in HumanInputFormDelivery.objects.filter(form_id=form_id, delivery_method_type="email")}
    for recipient in HumanInputFormRecipient.objects.filter(form_id=form_id, recipient_type="email_external").order_by("created_at"):
        config = (deliveries.get(str(recipient.delivery_id)) or {}).get("config") or {}
        address = json.loads(recipient.recipient_payload or "{}").get("email")
        if not address:
            continue
        try:
            mail.send(address, config.get("subject") or "", "", html=forms.mail_html(config.get("body") or "", recipient.access_token))
        except Exception:  # noqa: BLE001 - one recipient's failure does not stop the others
            logger.exception("human input mail to %s failed", address)


@shared_task(name="tasks.mail_human_input_delivery_task.dispatch_human_input_form_delivery_task")
def dispatch_human_input_form_delivery_task(form_id: str, node_title: str | None = None, *args, **kwargs):
    """A version-1 form of a published run (flow yg): its email recipients get the mail."""
    dispatch_human_input_email_task(form_id)


@shared_task(name="resume_app_execution")
def resume_app_execution(workflow_run_id: str | None = None, *args, **kwargs):
    from apps.workflows.human_input import resume

    run_id = workflow_run_id or kwargs.get("workflow_run_id") or (args[0] if args else None)
    if run_id:
        resume(str(run_id))


@shared_task(name="human_input_form_timeout.check_and_resume")
def check_and_resume(limit: int = 100) -> int:
    """Version-1 forms past their expiration time out and their runs go on; each run with a version-2 form
    past a deadline is handed to human_input_v2_form_timeout.handle (flow yg: one task per run)."""
    from django.db.models import Q

    from apps.workflows.models import HumanInputForm as V2Form

    now = utcnow().replace(tzinfo=None)
    runs = []
    for form in HumanInputForm.objects.filter(status="waiting", expiration_time__lt=now)[:limit]:
        form.status, form.updated_at = "timeout", utcnow()
        form.save(update_fields=["status", "updated_at"])
        runs.append(form.workflow_run_id)
    for paused in dict.fromkeys(r for r in runs if r):
        resume_app_execution.delay(str(paused))
    late = V2Form.objects.filter(Q(expiration_time__lt=now) | Q(global_timeout_deadline__lt=now), status="waiting",
                                 workflow_run_id__isnull=False).order_by("created_at")[:limit]
    handed = dict.fromkeys((str(f.tenant_id), str(f.app_id), str(f.workflow_run_id)) for f in late)
    for tenant_id, app_id, run_id in handed:
        handle_v2_timeout.delay(tenant_id, app_id, run_id)
    return len(runs) + len(handed)


GLOBAL_TIMEOUT_ERROR = "Human input global timeout"


@shared_task(name="human_input_v2_form_timeout.handle")
def handle_v2_timeout(tenant_id: str, app_id: str, workflow_run_id: str) -> None:
    """The version-2 forms of one paused run past a deadline (flow yg). Past the node's deadline a form
    turns "timeout" and the run goes on by the node's __timeout branch; past the global deadline the form
    turns "expired" and the run stops (error "Human input global timeout"), its node left paused. A run
    that no longer exists is left alone (its forms stay waiting)."""
    from apps.workflows.models import HumanInputForm as V2Form
    from apps.workflows.models import WorkflowRun

    run = WorkflowRun.objects.filter(id=workflow_run_id, tenant_id=tenant_id, app_id=app_id).first()
    if run is None or run.status != "paused":
        return
    now = utcnow().replace(tzinfo=None)
    forms_late = list(V2Form.objects.filter(workflow_run_id=run.id, status="waiting"))
    if any(f.global_timeout_deadline < now for f in forms_late):
        for form in forms_late:
            form.status, form.updated_at = "expired", utcnow()
            form.save(update_fields=["status", "updated_at"])
        run.status, run.error, run.outputs = "stopped", GLOBAL_TIMEOUT_ERROR, None
        run.finished_at = utcnow().replace(microsecond=0)
        run.save(update_fields=["status", "error", "outputs", "finished_at"])
        return
    timed_out = [f for f in forms_late if f.expiration_time < now]
    for form in timed_out:
        form.status, form.updated_at = "timeout", utcnow()
        form.save(update_fields=["status", "updated_at"])
    if timed_out:
        resume_app_execution.delay(str(run.id))


IM_SYNC_STATUSES = ("queued", "running", "succeeded", "failed")


class IMSyncRunNotFoundError(Exception):
    pass


class IMChannelNotConfiguredError(Exception):
    pass


@shared_task(name="tasks.im_contact_sync_tasks.reconcile_im_contacts_task")
def reconcile_im_contacts_task(sync_run_id, scope_kind, tenant_id):
    """Reconcile a workspace's IM contacts with the IM provider's directory [Hợp đồng: measured on Dify with seeded
    rows - only the workspace scope is accepted; the run must exist and carry a known status; a finished run (succeeded
    or failed) is left alone; a queued or running one needs the workspace's IM channel]. Reading the provider's
    directory needs an IM provider account, which the Community edition never configures (its IM routes are
    enterprise), so this edition stops there."""
    from .models import HumanInputImChannel, HumanInputImSyncRun

    if scope_kind != "workspace":
        raise ValueError("invalid Organization scope payload")
    run = HumanInputImSyncRun.objects.filter(id=sync_run_id).first()
    if run is None:
        raise IMSyncRunNotFoundError("IM synchronization run was not found")
    if run.status not in IM_SYNC_STATUSES:
        raise ValueError(f"'{run.status}' is not a valid IMSyncRunStatus")
    if run.status in ("succeeded", "failed"):
        return None
    if not HumanInputImChannel.objects.filter(owner_key=f"workspace:{tenant_id}").exists():
        raise IMChannelNotConfiguredError("Owner has no IM Channel")
    raise NotImplementedError("the IM directory sync is an enterprise feature that this edition does not build")
