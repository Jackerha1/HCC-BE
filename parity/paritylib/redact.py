"""Remove credentials from recorded traffic while keeping it replayable.

Two kinds of placeholders replace sensitive values:
  {{secret:<name>}} / {{secret:<name>:b64}} - a value listed in .secrets.yaml (raw or base64).
      Replay puts the real value back from the same file.
  {{secret:h:<12 hex>}} - any other value under a sensitive key or in an Authorization header
      (API keys, invitation tokens, cookies). The hex part is an HMAC of the value with a local
      key, so one value always maps to the same placeholder within and across recordings.
      Replay learns the real value when the placeholder first shows up in a response; values the
      client sent itself (a password that is not in .secrets.yaml) are kept in .state/vault.json
      (git-ignored, mode 600) so replay can send them again. Fixtures never hold the raw value.
"""

import hashlib
import hmac
import json
import re

from . import config

SENSITIVE_KEY = re.compile(r"(pass(word)?|secret|api[_-]?key|token|credential|authorization|cookie)$", re.I)
NOT_SENSITIVE_KEY = re.compile(r"(_count|_type|tokens|_tokens|token_limit|max_tokens|tokenizer|token_usage)$", re.I)
PLACEHOLDER = re.compile(r"\{\{secret:[^}]+\}\}")
# A credential listed masked from its stored ciphertext (first 6 and last 2 characters around 12 stars):
# a mask, not the secret, so it is kept in clear and compared by the `maskedcipher` volatile rule.
MASKED_CIPHER = re.compile(r"[A-Za-z0-9+/=:]{6}\*{12}[A-Za-z0-9+/=]{2}")


VAULT = config.STATE / "vault.json"


def load_vault() -> dict:
    return json.loads(VAULT.read_text()) if VAULT.exists() else {}


class Redactor:
    def __init__(self, known: dict | None = None, keep_vault: bool = False):
        self._key = config.redaction_key()
        self._vault = load_vault() if keep_vault else None
        known = config.load_secrets() if known is None else known
        # Longest first so a value that contains another one is replaced whole.
        pairs = []
        for name, value in known.items():
            for suffix, variant in config.secret_variants(value):
                if len(variant) >= 6:
                    pairs.append((variant, f"{{{{secret:{name}{suffix}}}}}"))
        self._known = sorted(pairs, key=lambda p: -len(p[0]))

    def placeholder(self, value: str) -> str:
        if PLACEHOLDER.fullmatch(value) or MASKED_CIPHER.fullmatch(value):
            return value
        digest = hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()[:12]
        placeholder = f"{{{{secret:h:{digest}}}}}"
        if self._vault is not None and placeholder not in self._vault:
            self._vault[placeholder] = value
            VAULT.parent.mkdir(parents=True, exist_ok=True)
            # merged with what the file holds now: several recorder processes (the recorder and a direct recorder)
            # write the same vault, and a copy loaded at start would drop the others' entries (zy: "sai" lost)
            self._vault = {**load_vault(), **self._vault}
            VAULT.write_text(json.dumps(self._vault))
            VAULT.chmod(0o600)
        return placeholder

    def text(self, value: str) -> str:
        for raw, placeholder in self._known:
            if raw in value:
                value = value.replace(raw, placeholder)
        return value

    def header(self, name: str, value: str) -> str:
        lower = name.lower()
        if lower == "authorization":
            scheme, _, token = value.partition(" ")
            return f"{scheme} {self.placeholder(self.text(token))}" if token else self.placeholder(value)
        if lower in ("x-csrf-token", "x-api-key", "api-key", "x-inner-api-key"):
            return self.placeholder(value)
        return self.text(value)

    def json(self, value, key: str = ""):
        if isinstance(value, dict):
            return {k: self.json(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.json(v, key) for v in value]
        if isinstance(value, str):
            value = self.text(value)
            if value and SENSITIVE_KEY.search(key) and not NOT_SENSITIVE_KEY.search(key) and not PLACEHOLDER.fullmatch(value):
                return self.placeholder(value)
        return value


def unmask(value, vault: dict):
    """Recorded masks that an older recording redacted as secrets, put back in clear from the vault."""
    if isinstance(value, str):
        raw = vault.get(value) if PLACEHOLDER.fullmatch(value) else None
        return raw if isinstance(raw, str) and MASKED_CIPHER.fullmatch(raw) else value
    if isinstance(value, list):
        return [unmask(v, vault) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, vault) for k, v in value.items()}
    return value
