"""Background jobs of the accounts layer: every mail the console sends, and the account deletion notice.

Each job is registered under the task name and takes the arguments of the matching Dify 1.20.0 job
([Hợp đồng]: the harness runs jobs by name). The wording of every mail is this backend's own
(templates/mail/); a job only decides who gets which message with which values.
"""

import logging
from urllib.parse import quote

from celery import shared_task
from django.conf import settings
from jinja2.sandbox import SandboxedEnvironment

from core import mail

logger = logging.getLogger(__name__)

# Dify 1.20.0 has no Chinese template for the account deletion code: asked for zh-Hans, the job logs the
# missing template and sends nothing (measured, flow zo). Every other job falls back to its default wording.
NO_TEMPLATE = {("account-deletion-code", "zh-Hans")}


def _send(to: str, template: str, language: str | None, **context):
    if (template, language) in NO_TEMPLATE:
        logger.error("mail template %s is not available in %s; nothing sent to %s", template, language, to)
        return
    subject, body = mail.render(template, language, context)
    mail.send(to, subject, body)


@shared_task(name="tasks.mail_email_code_login.send_email_code_login_mail_task")
def send_email_code_login_mail_task(language: str, to: str, code: str):
    _send(to, "login-code", language, code=code, minutes=settings.EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_reset_password_task.send_reset_password_mail_task")
def send_reset_password_mail_task(language: str, to: str, code: str):
    _send(to, "password-reset", language, code=code, minutes=settings.RESET_PASSWORD_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_reset_password_task.send_reset_password_mail_task_when_account_not_exist")
def send_reset_password_mail_task_when_account_not_exist(language: str, to: str, is_allow_register: bool):
    _send(to, "password-reset-no-account", language, allow_register=is_allow_register)


@shared_task(name="tasks.mail_register_task.send_email_register_mail_task")
def send_email_register_mail_task(language: str, to: str, code: str):
    _send(to, "register-code", language, code=code, minutes=settings.EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_register_task.send_email_register_mail_task_when_account_exist")
def send_email_register_mail_task_when_account_exist(language: str, to: str, account_name: str):
    _send(to, "register-account-exists", language, account_name=account_name)


def invite_url(email: str, token: str) -> str:
    base = settings.CONSOLE_WEB_URL.rstrip("/")
    return f"{base}/activate?email={quote(email, safe='')}&token={token}"


@shared_task(name="tasks.mail_invite_member_task.send_invite_member_mail_task")
def send_invite_member_mail_task(language: str, to: str, token: str, inviter_name: str, workspace_name: str):
    _send(to, "invitation", language, inviter=inviter_name, workspace=workspace_name, url=invite_url(to, token),
          hours=settings.INVITE_EXPIRY_HOURS)


@shared_task(name="tasks.mail_change_mail_task.send_change_mail_task")
def send_change_mail_task(language: str, to: str, code: str, phase: str):
    """phase old_email: confirm the current address; new_email: confirm the new one."""
    _send(to, "change-email-code", language, code=code, phase=phase, minutes=settings.CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_change_mail_task.send_change_mail_completed_notification_task")
def send_change_mail_completed_notification_task(language: str, to: str):
    _send(to, "change-email-done", language, email=to)


@shared_task(name="tasks.mail_owner_transfer_task.send_owner_transfer_confirm_task")
def send_owner_transfer_confirm_task(language: str, to: str, code: str, workspace: str):
    _send(to, "owner-transfer-code", language, code=code, workspace=workspace, minutes=settings.OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_owner_transfer_task.send_old_owner_transfer_notify_email_task")
def send_old_owner_transfer_notify_email_task(language: str, to: str, workspace: str, new_owner_email: str):
    _send(to, "owner-transfer-old-owner", language, workspace=workspace, new_owner=new_owner_email)


@shared_task(name="tasks.mail_owner_transfer_task.send_new_owner_transfer_notify_email_task")
def send_new_owner_transfer_notify_email_task(language: str, to: str, workspace: str):
    _send(to, "owner-transfer-new-owner", language, workspace=workspace)


@shared_task(name="tasks.mail_account_deletion_task.send_account_deletion_verification_code")
def send_account_deletion_verification_code(to: str, code: str, language: str = "en-US"):
    _send(to, "account-deletion-code", language, code=code, minutes=settings.ACCOUNT_DELETION_TOKEN_EXPIRY_MINUTES)


@shared_task(name="tasks.mail_account_deletion_task.send_deletion_success_task")
def send_deletion_success_task(to: str, language: str = "en-US"):
    _send(to, "account-deleted", language)


@shared_task(name="tasks.mail_inner_task.send_inner_email_task")
def send_inner_email_task(to: list[str], subject: str, body: str, substitutions: dict):
    """Mail composed by the caller (the inner API): the body is a template rendered with the substitutions and
    sent as HTML; the subject is sent as given."""
    html = SandboxedEnvironment().from_string(body).render(**(substitutions or {}))
    for address in to:
        mail.send(address, subject, "", html=html)


@shared_task(name="tasks.delete_account_task.delete_account_task")
def delete_account_task(account_id):
    """Community edition: an account deletion only notifies the account (the deletion itself belongs to the
    billing service of Dify Cloud, which this backend does not have). The account and its memberships stay."""
    from apps.accounts.models import Account

    account = Account.objects.filter(id=account_id).first()
    if account is None:
        logger.warning("account %s not found for deletion", account_id)
        return
    send_deletion_success_task(account.email, account.interface_language or "en-US")
