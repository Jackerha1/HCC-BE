"""Flow (zy): what the Community edition answers for the enterprise and billing services, the OAuth provider of the
console ("sign in with Dify"), and the cleanup of OAuth access tokens. Recorded straight against the api process
(Dify's nginx refuses /inner), like flow zv:

  uv run mitmdump --mode reverse:http://localhost:15001 -p 8096 -q -s recorder/addon.py
  bin/parity record zy-oauth-enterprise --recording rec-1 --via http://localhost:8096

  inner       the enterprise inner API (apps, DSL, workspaces, members, mail, file grants), the billing mail and the agent
              tracing batches: without the inner key, with it, with the wrong method
  oauth       an OAuth client app added by SQL (Community has no route that creates one): unknown client, the app's
              information, authorize (signed in), code exchange, wrong secret, reuse of the code, refresh, the account
              behind a token, a bad token; the app is removed by SQL at the end
  tokens      clean_oauth_access_tokens_task: device-flow tokens of the CLI (oauth_access_tokens) expired or revoked
              long ago are removed after OAUTH_ACCESS_TOKEN_RETENTION_DAYS
  billing     refresh_billing_vector_space_task (Community: billing is off)
"""

import time

from paritylib import jobs, toolsteps
from paritylib.flowsteps import login_b

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
NO_ID = "00000000-0000-0000-0000-000000000000"
CLIENT = "parity-zy-client"
SECRET = "parity-zy-secret"
REDIRECT = "http://localhost:3000/callback"
INNER = [("GET", "/inner/api/enterprise/apps"), ("GET", f"/inner/api/enterprise/apps/{NO_ID}"),
         ("GET", f"/inner/api/enterprise/apps/{NO_ID}/dsl"), ("POST", "/inner/api/enterprise/file-grants"),
         ("POST", "/inner/api/enterprise/mail"), ("POST", "/inner/api/enterprise/workspace"),
         ("DELETE", f"/inner/api/enterprise/workspace/{NO_ID}/resources"), ("POST", "/inner/api/enterprise/workspace/member"),
         ("POST", "/inner/api/enterprise/workspace/ownerless"), ("POST", f"/inner/api/enterprise/workspaces/{NO_ID}/dsl/import"),
         ("POST", "/inner/api/billing/mail"), ("POST", "/inner/api/agent/tracing/batches")]


def inner(c, ctx):
    c.step("inner")
    # In the Community edition every one of these routes is off before the key is looked at (404), so a wrong key
    # and no key are enough; the right key differs between the two backends anyway.
    for method, path in INNER:
        body = None if method in ("GET", "DELETE") else {}
        c.request(method, path, json=body, csrf=False, **E)
        c.request(method, path, json=body, headers={"X-Inner-Api-Key": "sai-khoa"}, csrf=False, **E)
        wrong = "PUT" if method != "PUT" else "PATCH"
        c.request(wrong, path, json={}, csrf=False, **E)


def oauth(c, ctx):
    c.step("oauth:client")
    P = "/console/api/oauth/provider"
    rows = [{"table": "oauth_provider_apps", "column": "client_id", "ids": [CLIENT], "columns": ["client_id", "redirect_uris", "scope"]}]
    jobs.sql(c, f"delete from oauth_provider_apps where client_id = '{CLIENT}'")
    jobs.sql(c, "insert into oauth_provider_apps (app_icon, app_label, client_id, client_secret, redirect_uris) values "
                f"('🔑', '{{\"en-US\": \"Parity ZY\", \"vi-VN\": \"Ứng dụng ZY\"}}', '{CLIENT}', '{SECRET}', '[\"{REDIRECT}\"]')")
    c.state("oauth:app", rows=rows)
    anon = c.as_actor("oauth-app")
    for body in ({}, {"client_id": "khong-co", "redirect_uri": REDIRECT}, {"client_id": CLIENT, "redirect_uri": "http://khac/cb"},
                 {"client_id": CLIENT, "redirect_uri": REDIRECT}):
        anon.post(P, json=body, csrf=False, **E)
        c.post(P, json=body, **E)
    c.step("oauth:authorize")
    anon.post(f"{P}/authorize", json={"client_id": CLIENT}, csrf=False, **E)
    c.post(f"{P}/authorize", json={}, **E)
    c.post(f"{P}/authorize", json={"client_id": "khong-co"}, **E)
    code = (c.post(f"{P}/authorize", json={"client_id": CLIENT}).json() or {}).get("code", "khong-co")
    c.step("oauth:token")
    T = f"{P}/token"
    for body in ({}, {"client_id": CLIENT, "grant_type": "khong-co"},
                 {"client_id": CLIENT, "grant_type": "authorization_code", "code": code, "client_secret": "sai", "redirect_uri": REDIRECT},
                 {"client_id": CLIENT, "grant_type": "authorization_code", "code": "sai", "client_secret": SECRET, "redirect_uri": REDIRECT},
                 {"client_id": CLIENT, "grant_type": "authorization_code", "code": code, "client_secret": SECRET, "redirect_uri": "http://khac"}):
        anon.post(T, json=body, csrf=False, **E)
    issued = anon.post(T, json={"client_id": CLIENT, "grant_type": "authorization_code", "code": code, "client_secret": SECRET,
                                "redirect_uri": REDIRECT}, csrf=False, **E)
    anon.post(T, json={"client_id": CLIENT, "grant_type": "authorization_code", "code": code, "client_secret": SECRET,
                       "redirect_uri": REDIRECT}, csrf=False, **E)
    tokens = issued.json() if issued.status_code == 200 else {}
    access, refresh = tokens.get("access_token", "khong-co"), tokens.get("refresh_token", "khong-co")
    c.step("oauth:account")
    A = f"{P}/account"
    anon.post(A, json={"client_id": CLIENT}, csrf=False, **E)
    anon.post(A, json={"client_id": CLIENT}, headers={"Authorization": "Bearer sai"}, csrf=False, **E)
    anon.post(A, json={"client_id": CLIENT}, headers={"Authorization": f"Bearer {access}"}, csrf=False, **E)
    anon.post(A, json={"client_id": "khong-co"}, headers={"Authorization": f"Bearer {access}"}, csrf=False, **E)
    c.step("oauth:refresh")
    anon.post(T, json={"client_id": CLIENT, "grant_type": "refresh_token", "refresh_token": "sai"}, csrf=False, **E)
    renewed = anon.post(T, json={"client_id": CLIENT, "grant_type": "refresh_token", "refresh_token": refresh}, csrf=False, **E)
    anon.post(T, json={"client_id": CLIENT, "grant_type": "refresh_token", "refresh_token": refresh}, csrf=False, **E)
    fresh = (renewed.json() if renewed.status_code == 200 else {}).get("access_token", "khong-co")
    anon.post(A, json={"client_id": CLIENT}, headers={"Authorization": f"Bearer {fresh}"}, csrf=False, **E)
    anon.post(A, json={"client_id": CLIENT}, headers={"Authorization": f"Bearer {access}"}, csrf=False, **E)
    c.step("oauth:cleanup")
    jobs.sql(c, f"delete from oauth_provider_apps where client_id = '{CLIENT}'")
    c.post(P, json={"client_id": CLIENT, "redirect_uri": REDIRECT}, **E)


def tokens(c, account: str):
    c.step("tokens")
    rows = [{"table": "oauth_access_tokens", "column": "client_id", "ids": ["parity-zy"],
             "columns": ["device_label", "prefix", "revoked_at"]}]
    jobs.sql(c, "delete from oauth_access_tokens where client_id = 'parity-zy'")
    for label, expires, revoked in (("con-han", "now() + interval '10 days'", "null"),
                                    ("het-han-cu", "now() - interval '60 days'", "null"),
                                    ("het-han-moi", "now() - interval '1 day'", "null"),
                                    ("het-han-3-ngay", "now() - interval '3 days'", "null"),
                                    ("thu-hoi-cu", "now() + interval '10 days'", "now() - interval '60 days'"),
                                    ("thu-hoi-moi", "now() + interval '10 days'", "now() - interval '1 day'")):
        jobs.sql(c, "insert into oauth_access_tokens (subject_email, account_id, client_id, device_label, prefix, token_hash, expires_at,"
                    f" revoked_at) values ('parity-tenant-b@example.com', '{account}', 'parity-zy', '{label}', 'dfoa_zy', "
                    f"md5('{label}'), {expires}, {revoked})")
    c.state("tokens:before", rows=rows)
    jobs.job(c, "schedule.clean_oauth_access_tokens_task.clean_oauth_access_tokens_task")
    c.state("tokens:default", rows=rows)
    # the retention must be above 0 days (Dify refuses 0 when it starts): 2 days keeps the token expired a day ago
    jobs.job(c, "schedule.clean_oauth_access_tokens_task.clean_oauth_access_tokens_task",
             env={"ENABLE_CLEAN_OAUTH_ACCESS_TOKENS_TASK": "true", "OAUTH_ACCESS_TOKEN_RETENTION_DAYS": "2"})
    c.state("tokens:retention-2", rows=rows)
    jobs.sql(c, "delete from oauth_access_tokens where client_id = 'parity-zy'")


def billing(c, tenant: str):
    c.step("billing")
    jobs.job(c, "tasks.refresh_billing_vector_space_task.refresh_billing_vector_space_task", [tenant])
    c.state("billing", rows=[{"table": "tenants", "column": "id", "ids": [tenant], "columns": ["name", "plan", "status"]}])


def run(c, ctx):
    login_b(c, ctx)
    account = c.get("/console/api/account/profile").json()["id"]
    tenant = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    inner(c, ctx)
    oauth(c, ctx)
    time.sleep(1)
    tokens(c, account)
    billing(c, tenant)
