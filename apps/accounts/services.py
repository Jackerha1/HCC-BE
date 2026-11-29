"""Account operations shared by the console views."""

import base64
import re
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password

from core import filesign
from core.timefmt import epoch, utcnow, utcnow_seconds

from .models import Account, AccountStatus

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def find_by_email(email: str) -> Account | None:
    normalized = normalize_email(email)
    return Account.objects.filter(normalized_email=normalized).first() or Account.objects.filter(email__iexact=email.strip()).first()


def _peppered(raw: str) -> str:
    return raw + (settings.PASSWORD_PEPPER or "")


def set_password(account: Account, raw: str):
    salt = secrets.token_hex(16)
    account.password = make_password(_peppered(raw), salt=salt)
    account.password_salt = salt
    account.updated_at = utcnow_seconds()


def verify_password(account: Account, raw: str) -> bool:
    return bool(account.password) and check_password(_peppered(raw), account.password)


def decode_b64(value: str) -> str | None:
    """Passwords and codes travel base64-encoded from the console; None when it does not decode."""
    try:
        return base64.b64decode(value, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def avatar_url(avatar: str | None) -> str | None:
    if avatar is None:
        return None
    if avatar.startswith(("http://", "https://")):
        return avatar
    return filesign.signed_url(avatar)


def profile(account: Account) -> dict:
    return {
        "id": str(account.id),
        "name": account.name,
        "avatar": account.avatar,
        "avatar_url": avatar_url(account.avatar),
        "email": account.email,
        "is_password_set": account.is_password_set,
        "interface_language": account.interface_language,
        "interface_theme": account.interface_theme,
        "timezone": account.timezone,
        "last_login_at": epoch(account.last_login_at),
        "last_login_ip": account.last_login_ip,
        "created_at": epoch(account.created_at),
    }


def record_login(account: Account, ip: str):
    account.last_login_at = utcnow()
    account.last_login_ip = ip
    if account.status == AccountStatus.PENDING:
        account.status = AccountStatus.ACTIVE
    account.save(update_fields=["last_login_at", "last_login_ip", "status"])


def create_account(
    email: str,
    name: str,
    *,
    password: str | None = None,
    language: str = "en-US",
    timezone: str = "UTC",
    status: str = AccountStatus.ACTIVE,
) -> Account:
    account = Account(
        email=email,
        normalized_email=normalize_email(email),
        name=name,
        interface_language=language,
        interface_theme="light",
        timezone=timezone,
        status=status,
    )
    if password:
        set_password(account, password)
    if status == AccountStatus.ACTIVE:
        account.initialized_at = utcnow()
    account.save()
    return account
