"""Background jobs of the accounts layer: every mail the console sends, and account deletion."""

import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction

from core import mail

logger = logging.getLogger(__name__)


def _send(to: str, template: str, language: str | None, **context):
    subject, body = mail.render(template, language, context)
    mail.send(to, subject, body)


@shared_task(name="accounts.send_login_code")
def send_login_code(email: str, code: str, language: str | None = None):
    _send(email, "login-code", language, code=code, minutes=settings.EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES)


@shared_task(name="accounts.send_password_reset_code")
def send_password_reset_code(email: str, code: str, language: str | None = None, account_exists: bool = True):
    if account_exists:
        _send(email, "password-reset", language, code=code, minutes=settings.RESET_PASSWORD_TOKEN_EXPIRY_MINUTES)
    else:
        _send(email, "password-reset-no-account", language)


@shared_task(name="accounts.send_register_code")
def send_register_code(email: str, code: str, language: str | None = None, account_exists: bool = False):
    if account_exists:
        _send(email, "register-account-exists", language)
    else:
        _send(email, "register-code", language, code=code, minutes=settings.EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES)


@shared_task(name="workspaces.send_invitation")
def send_invitation(email: str, inviter: str, workspace: str, url: str, language: str | None = None):
    _send(email, "invitation", language, inviter=inviter, workspace=workspace, url=url, hours=settings.INVITE_EXPIRY_HOURS)


@shared_task(name="accounts.send_change_email_code")
def send_change_email_code(email: str, code: str, language: str | None = None):
    _send(email, "change-email-code", language, code=code, minutes=settings.CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES)


@shared_task(name="accounts.send_change_email_done")
def send_change_email_done(email: str, language: str | None = None):
    _send(email, "change-email-done", language, email=email)


@shared_task(name="workspaces.send_owner_transfer_code")
def send_owner_transfer_code(email: str, code: str, workspace: str, language: str | None = None):
    _send(email, "owner-transfer-code", language, code=code, workspace=workspace, minutes=settings.OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES)


@shared_task(name="workspaces.send_owner_transfer_notices")
def send_owner_transfer_notices(old_owner_email: str, new_owner_email: str, workspace: str, language: str | None = None):
    _send(old_owner_email, "owner-transfer-old-owner", language, workspace=workspace, new_owner=new_owner_email)
    _send(new_owner_email, "owner-transfer-new-owner", language, workspace=workspace, old_owner=old_owner_email)


@shared_task(name="accounts.send_account_deletion_code")
def send_account_deletion_code(email: str, code: str, language: str | None = None):
    _send(email, "account-deletion-code", language, code=code, minutes=settings.ACCOUNT_DELETION_TOKEN_EXPIRY_MINUTES)


@shared_task(name="accounts.send_account_deleted")
def send_account_deleted(email: str, language: str | None = None):
    _send(email, "account-deleted", language)


@shared_task(name="mail.send_plain")
def send_plain(to: list[str], subject: str, body: str):
    """Mail with a ready subject and body (used by features that compose their own messages)."""
    for address in to:
        mail.send(address, subject, body)


@shared_task(name="accounts.delete_account")
def delete_account(account_id: str):
    """Remove an account, its memberships and its personal tokens; workspaces it owned alone stay."""
    from apps.accounts.models import (
        Account,
        AccountIntegrate,
        PersonalAccessToken,
        PersonalAccessTokenResource,
        PersonalAccessTokenWorkspace,
    )
    from apps.workspaces.models import TenantAccountJoin

    with transaction.atomic():
        account = Account.objects.filter(id=account_id).first()
        if account is None:
            return
        email, language = account.email, account.interface_language
        tokens = list(PersonalAccessToken.objects.filter(account_id=account_id).values_list("id", flat=True))
        PersonalAccessTokenResource.objects.filter(token_id__in=tokens).delete()
        PersonalAccessTokenWorkspace.objects.filter(token_id__in=tokens).delete()
        PersonalAccessToken.objects.filter(id__in=tokens).delete()
        AccountIntegrate.objects.filter(account_id=account_id).delete()
        TenantAccountJoin.objects.filter(account_id=account_id).delete()
        account.delete()
    send_account_deleted.delay(email, language)
