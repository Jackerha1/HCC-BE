"""OAuth device flow of the CLI (client `difyctl`) and its bearer tokens [Hợp đồng: Dify 1.20.0 answers, flow zu].

A device asks for a code pair: `device_code` (the device keeps it and polls) and `user_code` (the user types it in the
console). Polling before the user decides answers `authorization_pending`, polling faster than the interval
`slow_down`. Once the user approves, one poll gets the token (dfoa_...), which is kept only as its hash; a denied
code answers `access_denied`. Codes live in Redis for `expires_in` seconds.
"""

import hashlib
import json
import secrets
import string
import time
from datetime import timedelta

from core import kv
from core.timefmt import utcnow

CLIENTS = ("difyctl",)
EXPIRES_IN = 900
INTERVAL = 5
TOKEN_DAYS = 14
TOKEN_PREFIX = "dfoa_"
# letters and digits that cannot be mistaken for one another when read aloud or typed (no 0, 1, 2, I, O, Z)
USER_CODE_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "012IOZ")


def _code_key(device_code: str) -> str:
    return kv.key(f"oauth_device_code:{device_code}")


def _user_key(user_code: str) -> str:
    return kv.key(f"oauth_device_user_code:{user_code}")


def new_codes(client_id: str, device_label: str) -> dict:
    device_code = "dc_" + secrets.token_urlsafe(24)
    user_code = "-".join("".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(4)) for _ in range(2))
    state = {
        "client_id": client_id,
        "device_label": device_label,
        "user_code": user_code,
        "status": "pending",
        "account_id": None,
        "created": time.time(),
        "last_poll": 0.0,
    }
    client = kv.client()
    client.set(_code_key(device_code), json.dumps(state), ex=EXPIRES_IN)
    client.set(_user_key(user_code), device_code, ex=EXPIRES_IN)
    return {"device_code": device_code, "user_code": user_code, "expires_in": EXPIRES_IN, "interval": INTERVAL}


def by_device(device_code: str) -> dict | None:
    raw = kv.client().get(_code_key(device_code))
    return json.loads(raw) if raw else None


def by_user(user_code: str) -> tuple[str | None, dict | None]:
    device_code = kv.client().get(_user_key((user_code or "").upper()))
    return (device_code, by_device(device_code)) if device_code else (None, None)


def save(device_code: str, state: dict):
    ttl = kv.client().ttl(_code_key(device_code))
    kv.client().set(_code_key(device_code), json.dumps(state), ex=max(int(ttl or 1), 1))


def remaining(device_code: str) -> int:
    return max(int(kv.client().ttl(_code_key(device_code)) or 0), 0)


def forget(device_code: str, state: dict):
    kv.client().delete(_code_key(device_code), _user_key(state["user_code"]))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(account, client_id: str, device_label: str):
    """A new bearer token for the account; an older active token of the same device is revoked first."""
    from .models import OAuthAccessToken

    now = utcnow()
    OAuthAccessToken.objects.filter(
        subject_email=account.email, subject_issuer=None, client_id=client_id, device_label=device_label, revoked_at__isnull=True
    ).update(revoked_at=now)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = OAuthAccessToken.objects.create(
        subject_email=account.email,
        account_id=account.id,
        client_id=client_id,
        device_label=device_label,
        prefix=TOKEN_PREFIX,  # the list shows the token kind only (zu: "dfoa_")
        token_hash=hash_token(token),
        expires_at=now + timedelta(days=TOKEN_DAYS),
    )
    return token, row
