"""Per-workspace encryption of stored credentials (model providers, plugin endpoint settings).

Each workspace has an RSA key pair: the public key (PEM) is the `tenants.encrypt_public_key` column,
the private key (PKCS#1 PEM) is the stored file privkeys/<tenant id>/private.pem. A value is encrypted
with a fresh AES-256-GCM key, which is itself encrypted with RSA-OAEP (SHA-256). The stored text is
"HCC1:" + base64(rsa(key) || nonce || ciphertext+tag).

Values written by Dify use Dify's own format and are not read by this module; moving encrypted
credentials from a Dify database is part of the data migration (Phase 12), not of the replay, where
every credential is created by HCC-BE itself.
"""

import base64
import os
from functools import lru_cache

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core import storage
from core.errors import ApiError

PREFIX = "HCC1:"
_OAEP = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def private_key_path(tenant_id) -> str:
    return f"privkeys/{tenant_id}/private.pem"


def generate_key_pair(tenant_id) -> str:
    """Create the workspace key pair; stores the private key and returns the public key PEM."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    storage.save(private_key_path(tenant_id), private_pem)
    _private_key.cache_clear()
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _public_key(tenant_id):
    from apps.workspaces.models import Tenant

    tenant = Tenant.objects.filter(id=tenant_id).only("encrypt_public_key").first()
    if tenant is None or not tenant.encrypt_public_key:
        raise ApiError(400, "invalid_param", f"Tenant with id {tenant_id} has no encrypt_public_key")
    return serialization.load_pem_public_key(tenant.encrypt_public_key.encode())


@lru_cache(maxsize=64)
def _private_key(tenant_id: str):
    try:
        pem = storage.load(private_key_path(tenant_id))
    except FileNotFoundError as exc:
        raise ApiError(400, "invalid_param", f"Private key of tenant {tenant_id} not found") from exc
    return serialization.load_pem_private_key(pem, password=None)


def encrypt(tenant_id, text: str) -> str:
    aes_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    sealed = AESGCM(aes_key).encrypt(nonce, text.encode(), None)
    wrapped = _public_key(tenant_id).encrypt(aes_key, _OAEP)
    return PREFIX + base64.b64encode(wrapped + nonce + sealed).decode()


def decrypt(tenant_id, token: str) -> str:
    if not token.startswith(PREFIX):
        raise ValueError("value was not encrypted by HCC-BE")
    raw = base64.b64decode(token[len(PREFIX) :])
    key = _private_key(str(tenant_id))
    size = key.key_size // 8
    aes_key = key.decrypt(raw[:size], _OAEP)
    nonce, sealed = raw[size : size + 12], raw[size + 12 :]
    return AESGCM(aes_key).decrypt(nonce, sealed, None).decode()


def obfuscate(token: str) -> str:
    """How a stored secret is shown back: first 6 and last 2 characters around 12 stars."""
    if not token:
        return token
    if len(token) <= 8:
        return "*" * 20
    return token[:6] + "*" * 12 + token[-2:]
