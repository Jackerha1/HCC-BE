"""Paths and local secrets for the parity harness.

Everything sensitive lives in git-ignored files next to the harness:
  .secrets.yaml   - values the flows need (console login, model provider key); see README
  .state/         - redaction key and the persistent ids created by setup scripts
"""

import base64
import os
import secrets
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
BLOBS = FIXTURES / "blobs"
STATE = ROOT / ".state"
SECRETS_FILE = ROOT / ".secrets.yaml"
# Passwords of test accounts the harness creates itself (tenant B of the isolation flow). Generated
# locally by `parity setup-isolation`, never typed into a chat; merged into the secrets below.
TEST_ACCOUNTS_FILE = STATE / "test-accounts.yaml"
MODEL_CACHE = Path(os.environ.get("PARITY_MODEL_CACHE", ROOT / "model-proxy" / "cache"))
NORMALIZE_RULES = ROOT / "normalize-rules.yaml"
# Reports go to the plans folder of the workspace (HCC/plans/reports), outside the BE repo.
REPORTS = Path(os.environ.get("PARITY_REPORTS", ROOT.parents[1] / "plans" / "reports"))

DIFY_TAG = "1.20.0"


def load_secrets() -> dict:
    data: dict = {}
    for path in (TEST_ACCOUNTS_FILE, SECRETS_FILE):
        if path.exists():
            data.update(yaml.safe_load(path.read_text()) or {})
    return {str(k): str(v) for k, v in data.items() if v not in (None, "")}


def secret_variants(value: str):
    """A secret may travel raw or base64-encoded (Dify login sends the password base64)."""
    yield "", value
    yield ":b64", base64.b64encode(value.encode()).decode()


def redaction_key() -> bytes:
    STATE.mkdir(parents=True, exist_ok=True)
    path = STATE / "redact.key"
    if not path.exists():
        path.write_bytes(secrets.token_bytes(32))
        path.chmod(0o600)
    return path.read_bytes()


def load_state() -> dict:
    path = STATE / "ids.yaml"
    return yaml.safe_load(path.read_text()) or {} if path.exists() else {}


def save_state(update: dict) -> dict:
    STATE.mkdir(parents=True, exist_ok=True)
    state = load_state()
    state.update(update)
    (STATE / "ids.yaml").write_text(yaml.safe_dump(state, allow_unicode=True, sort_keys=True))
    return state
