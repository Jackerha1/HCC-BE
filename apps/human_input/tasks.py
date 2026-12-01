"""Celery tasks of human input, under Dify's names [Hợp đồng: task names]:
  tasks.mail_human_input_delivery_task.dispatch_human_input_email_task      mail a form to its email recipients
  tasks.mail_human_input_delivery_task.dispatch_human_input_form_delivery_task  deliver a form (its mail)
  resume_app_execution                                                       go on with a paused run
  human_input_form_timeout.check_and_resume                                  (beat) time out late forms and go on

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
def dispatch_human_input_form_delivery_task(form_id: str, *args, **kwargs):
    dispatch_human_input_email_task(form_id)


@shared_task(name="resume_app_execution")
def resume_app_execution(workflow_run_id: str | None = None, *args, **kwargs):
    from apps.workflows.human_input import resume

    run_id = workflow_run_id or kwargs.get("workflow_run_id") or (args[0] if args else None)
    if run_id:
        resume(str(run_id))


@shared_task(name="human_input_form_timeout.check_and_resume")
def check_and_resume() -> int:
    """Forms past their expiration (and version-2 forms past the global deadline) time out; their runs go on."""
    from django.db.models import Q

    from apps.workflows.human_input import resume
    from apps.workflows.models import HumanInputForm as V2Form

    now = utcnow().replace(tzinfo=None)
    runs = []
    for form in HumanInputForm.objects.filter(status="waiting", expiration_time__lt=now):
        form.status, form.updated_at = "timeout", utcnow()
        form.save(update_fields=["status", "updated_at"])
        runs.append(form.workflow_run_id)
    for v2 in V2Form.objects.filter(Q(expiration_time__lt=now) | Q(global_timeout_deadline__lt=now), status="waiting"):
        v2.status, v2.updated_at = "timeout", utcnow()
        v2.save(update_fields=["status", "updated_at"])
        runs.append(v2.workflow_run_id)
    for run_id in dict.fromkeys(r for r in runs if r):
        resume(str(run_id))
    return len(runs)
