"""Signed, expiring file URLs: /files/<id>/<kind>?timestamp=&nonce=&sign= ([Hợp đồng] query names).

The signature is this backend's own (HMAC-SHA256 of kind, id, timestamp and nonce with SECRET_KEY);
a URL stays valid for FILES_ACCESS_TIMEOUT seconds.
"""

import base64
import hashlib
import hmac
import os
import time
from urllib.parse import quote

from django.conf import settings


def _signature(kind: str, file_id: str, timestamp: str, nonce: str) -> str:
    message = f"{kind}|{file_id}|{timestamp}|{nonce}".encode()
    digest = hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode()


def signed_url(file_id, kind: str = "file-preview", base: str | None = None) -> str:
    timestamp = str(int(time.time()))
    nonce = os.urandom(16).hex()
    sign = _signature(kind, str(file_id), timestamp, nonce)
    base = (settings.FILES_URL if base is None else base or "").rstrip("/")
    return f"{base}/files/{file_id}/{kind}?timestamp={timestamp}&nonce={nonce}&sign={quote(sign, safe='')}"


def verify(file_id, kind: str, timestamp: str, nonce: str, sign: str) -> bool:
    expected = _signature(kind, str(file_id), timestamp, nonce)
    if not hmac.compare_digest(expected, sign):
        return False
    try:
        return int(time.time()) - int(timestamp) <= settings.FILES_ACCESS_TIMEOUT
    except ValueError:
        return False


def sign(kind: str, subject: str) -> tuple[str, str, str]:
    """(timestamp, nonce, signature) for a signed URL of another shape (tool files, plugin uploads)."""
    timestamp = str(int(time.time()))
    nonce = os.urandom(16).hex()
    return timestamp, nonce, _signature(kind, subject, timestamp, nonce)
