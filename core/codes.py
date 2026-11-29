"""One-time tokens for flows that mail a code (login code, password reset, email change, owner
transfer, account deletion, invitations). The client gets the token; the code goes by mail."""

import secrets
import uuid

from . import kv


def _key(kind: str, token: str) -> str:
    return f"one_time_token:{kind}:{token}"


def new_code() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(6))


def issue(kind: str, data: dict, ttl_seconds: int) -> str:
    token = str(uuid.uuid4())
    kv.set_json(_key(kind, token), data, ttl_seconds)
    return token


def get(kind: str, token: str | None) -> dict | None:
    if not token:
        return None
    return kv.get_json(_key(kind, token))


def revoke(kind: str, token: str):
    kv.delete(_key(kind, token))
