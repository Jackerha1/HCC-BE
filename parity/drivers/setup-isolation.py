"""One-time, idempotent setup in Dify for the workspace isolation flow (not recorded).

Dify CE has no HTTP route that creates a second workspace, and its `flask create-tenant` command
refuses while registration is disabled (ALLOW_REGISTER=false, the default this stack runs with). So
the account, the workspace and the owner membership are inserted as three rows (same columns the
setup flow fills), and the password is set with Dify's own `flask reset-password`. The workspace has
no credential key pair, which the isolation flow does not need. Then, signed in
as B's owner, one app and one knowledge base are created through the console API so the flow has
resources of B to point at. The owner's password is generated here and kept in
.state/test-accounts.yaml (mode 600); ids go to .state/ids.yaml.
"""

import secrets
import subprocess

import yaml

from paritylib import config

EMAIL = "parity-tenant-b@example.com"
WORKSPACE = "Parity Workspace B"
APP_NAME = "Parity B app"
DATASET_NAME = "Parity B dataset"
CONTAINER = "docker-api-1"


def _flask(*args):
    proc = subprocess.run(["docker", "exec", CONTAINER, "sh", "-c", "cd /app/api && flask " + " ".join(args)],
                          capture_output=True, text=True)
    if proc.returncode:
        # Output may contain a generated password; report only the exit code and the last line shape.
        raise RuntimeError(f"flask {args[0]} failed with exit code {proc.returncode}")
    return proc.stdout


def _password() -> str:
    data = yaml.safe_load(config.TEST_ACCOUNTS_FILE.read_text()) if config.TEST_ACCOUNTS_FILE.exists() else {}
    data = data or {}
    if not data.get("tenant_b_password"):
        data["tenant_b_email"] = EMAIL
        # Letters and digits so it passes the console password rule.
        data["tenant_b_password"] = "Pb" + secrets.token_hex(10) + "9"
        config.STATE.mkdir(parents=True, exist_ok=True)
        config.TEST_ACCOUNTS_FILE.write_text(yaml.safe_dump(data))
        config.TEST_ACCOUNTS_FILE.chmod(0o600)
    return data["tenant_b_password"]


KEY_PAIR = """
from libs import rsa
from models.account import Tenant
from extensions.ext_database import db
t = db.session.get(Tenant, "{tenant_id}")
t.encrypt_public_key = t.encrypt_public_key or rsa.generate_key_pair(t.id)

db.session.commit()
print("key", bool(t.encrypt_public_key))
"""


def _ensure_key_pair(tenant_id: str, ctx):
    """A workspace made from SQL rows has no RSA key pair, which credentials of model providers and
    plugin settings need. Dify's own function makes one for this workspace only (`flask
    reset-encrypt-key-pair` would also purge the credentials of every other workspace)."""
    proc = subprocess.run(["docker", "exec", "-i", CONTAINER, "sh", "-c", "cd /app/api && flask shell"],
                          input=KEY_PAIR.format(tenant_id=tenant_id), capture_output=True, text=True)
    if "key True" not in proc.stdout:
        raise RuntimeError(f"could not give workspace B a key pair: {proc.stdout[-300:]} {proc.stderr[-300:]}")
    ctx.log("workspace B has an encryption key pair")


def run(c, ctx):
    password = _password()
    c.step("tenant-b")
    resp = c.console_login(EMAIL, password, expect=None)
    if resp.status_code != 200:
        exists = subprocess.run(["docker", "exec", "docker-db_postgres-1", "psql", "-U", "postgres", "-d", "dify", "-Atc",
                                 f"select count(*) from accounts where email = '{EMAIL}'"], capture_output=True, text=True).stdout.strip()
        if exists == "0":
            sql = (
                "with a as (insert into accounts (name, email, normalized_email, interface_language, interface_theme, timezone, status, initialized_at)"
                f" values ('Parity B', '{EMAIL}', '{EMAIL}', 'en-US', 'light', 'UTC', 'active', now()) returning id),"
                f" t as (insert into tenants (name, plan, status) values ('{WORKSPACE}', 'basic', 'normal') returning id)"
                " insert into tenant_account_joins (tenant_id, account_id, role, current) select t.id, a.id, 'owner', true from a, t"
            )
            subprocess.run(["docker", "exec", "docker-db_postgres-1", "psql", "-U", "postgres", "-d", "dify", "-v", "ON_ERROR_STOP=1", "-qc", sql],
                           check=True, capture_output=True)
            ctx.log(f"created account and workspace for {EMAIL}")
        _flask("reset-password", f"--email {EMAIL}", f"--new-password {password}", f"--password-confirm {password}")
        c.console_login(EMAIL, password)
    workspace = next(w for w in c.get("/console/api/workspaces").json()["workspaces"] if w.get("current"))
    _ensure_key_pair(workspace["id"], ctx)
    apps = c.get("/console/api/apps", params={"page": 1, "limit": 100}).json()["data"]
    app = next((a for a in apps if a["name"] == APP_NAME), None) or c.post(
        "/console/api/apps", json={"name": APP_NAME, "mode": "chat", "icon_type": "emoji", "icon": "🤖", "icon_background": "#FFEAD5"}).json()
    datasets = c.get("/console/api/datasets", params={"page": 1, "limit": 100}).json()["data"]
    dataset = next((d for d in datasets if d["name"] == DATASET_NAME), None) or c.post(
        "/console/api/datasets", json={"name": DATASET_NAME}).json()
    state = config.save_state({"tenant_b_workspace_id": workspace["id"], "tenant_b_app_id": app["id"], "tenant_b_dataset_id": dataset["id"]})
    ctx.log(f"workspace B {state['tenant_b_workspace_id']}, app {app['id']}, dataset {dataset['id']}")
    c.post("/console/api/logout")
