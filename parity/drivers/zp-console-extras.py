"""Flow (zp): console modules that Dify 1.20.0 Community answers without an enterprise service, in workspace B.

  sweep       every route of the modules below without a session (401), then signed in with an empty body
  onboarding  the step-by-step tour state: every action, wrong actions, the state row
  extensions  API-based extensions (create against the fake HTTP server's extension endpoint, a wrong ping, a
              failing endpoint, duplicate name, read with the masked key, update, delete) and code-based extensions
  community   notification, billing, compliance, file scan, evaluation, network access, workflow run archives:
              routes Community answers 404 (or a validation error first) with valid bodies too
  rbac        RBAC with RBAC_ENABLED off: built-in roles, my permissions, a member's roles (on an invited member,
              never the owner), every policy / role / binding route with a valid body (the enterprise service is
              not configured, so Dify answers 500) and with an invalid one (400)
"""

import csv
import re

from paritylib import jobs, toolsteps
from paritylib.config import ROOT
from paritylib.flowsteps import login_b

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
MODULES = ("admin-notices", "billing", "file-scan", "evaluation", "network-access", "workflow-run-archive", "extensions", "rbac")
OTHER = "11111111-2222-3333-4444-555555555555"
EXT = "http://host.docker.internal:5018"
R = "/console/api/workspaces/current/rbac"
MEMBER_EMAIL = "parity-zp-member@example.com"


def routes() -> list[tuple[str, str]]:
    with open(ROOT / "matrix.csv", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["surface"] == "http" and r["module"] in MODULES and r["path"].startswith("/console/")
                and r["status"] != "out-of-scope"]  # KnowledgeFS routes of the file scan module are left out of the plan
    return sorted((r["method"], r["path"]) for r in rows)


def fill(path: str, ids: dict) -> str:
    def sub(m):
        kind, name = m.group(1), m.group(2)
        if name in ids:
            return ids[name]
        if kind == "int":
            return "2026" if name == "year" else "11"
        if name == "evaluate_target_type":
            return "apps"
        return OTHER if kind == "uuid" else "x1"
    return re.sub(r"<(\w+):(\w+)>", sub, path)


def sweep(c, anon, ids):
    c.step("sweep:anonymous")
    for method, path in routes():
        anon.request(method, fill(path, ids), json=None if method in ("GET", "DELETE") else {}, csrf=False, **E)
    c.step("sweep:signed-in")
    for method, path in routes():
        c.request(method, fill(path, ids), json=None if method in ("GET",) else {}, **E)


def onboarding(c, account_id):
    c.step("onboarding")
    T = "/console/api/onboarding/step-by-step-tour/state"
    rows = [{"table": "account_step_by_step_tour_states", "column": "account_id", "ids": [account_id]}]
    jobs.sql(c, f"delete from account_step_by_step_tour_states where account_id = '{account_id}'")
    c.get(T)
    for body in ({}, {"action": "bogus"}, {"action": "complete_task"}, {"action": "complete_task", "task_id": "nowhere"},
                 {"action": "skip", "extra": 1}):
        c.patch(T, json=body, **E)
    for body in ({"action": "complete_task", "task_id": "home"}, {"action": "complete_task", "task_id": "knowledge"},
                 {"action": "complete_task", "task_id": "home"}, {"action": "uncomplete_task", "task_id": "home"},
                 {"action": "uncomplete_task", "task_id": "studio"}, {"action": "disable_current_workspace"},
                 {"action": "enable_current_workspace"}, {"action": "disable_current_workspace"}, {"action": "skip"},
                 {"action": "complete_task", "task_id": "integration"}, {"action": "enable_current_workspace"}):
        c.patch(T, json=body, **E)
        c.get(T)
    c.state("onboarding", rows=rows)
    jobs.sql(c, f"delete from account_step_by_step_tour_states where account_id = '{account_id}'")
    c.get(T)


def extensions(c, ctx, tenant):
    c.step("extensions")
    rows = [{"table": "api_based_extensions", "column": "tenant_id", "ids": [tenant], "columns": ["name", "api_endpoint"]}]
    X = "/console/api/api-based-extension"
    name = f"parity zp {ctx.nonce}"
    c.get(X)
    for body in ({}, {"name": name}, {"name": name, "api_endpoint": "khong-phai-url", "api_key": "parity-ext-key"},
                 {"name": name, "api_endpoint": f"{EXT}/extension-bad", "api_key": "parity-ext-key"},
                 {"name": name, "api_endpoint": f"{EXT}/extension-500", "api_key": "parity-ext-key"},
                 {"name": name, "api_endpoint": f"{EXT}/extension", "api_key": "sai-khoa"},
                 {"name": name, "api_endpoint": f"{EXT}/extension", "api_key": "abc"}):
        c.post(X, json=body, **E)
    created = c.post(X, json={"name": name, "api_endpoint": f"{EXT}/extension", "api_key": "parity-ext-key"}, **E)
    ext = (created.json() or {}).get("id") if created.status_code < 300 else None
    c.post(X, json={"name": name, "api_endpoint": f"{EXT}/extension", "api_key": "parity-ext-key"}, **E)
    c.get(X)
    if ext:
        try:
            got = c.get(f"{X}/{ext}").json()
            c.post(f"{X}/{ext}", json={"name": name + " sửa", "api_endpoint": f"{EXT}/extension", "api_key": got.get("api_key")}, **E)
            c.get(f"{X}/{ext}")
            c.post(f"{X}/{ext}", json={"name": name + " sửa", "api_endpoint": f"{EXT}/extension-bad", "api_key": "parity-ext-key"}, **E)
            c.post(f"{X}/{ext}", json={}, **E)
            c.post(f"{X}/{ext}", json={"name": name, "api_endpoint": f"{EXT}/extension", "api_key": "parity-ext-key"}, **E)
            c.get(X)
            c.state("extensions:saved", rows=rows)
        finally:
            c.delete(f"{X}/{ext}", **E)
    c.get(f"{X}/{ext or OTHER}", **E)
    c.delete(f"{X}/{ext or OTHER}", **E)
    c.get(X)
    c.state("extensions:deleted", rows=rows)
    for module in (None, "moderation", "external_data_tool", "khong-co"):
        c.get("/console/api/code-based-extension", params={"module": module} if module else None, **E)


def community(c, ids):
    c.step("community")
    app, dataset = ids["app_id"], ids["dataset_id"]
    calls = [
        ("GET", "/console/api/notification", {"language": "vi-VN"}, None),
        ("POST", "/console/api/notification/dismiss", None, {"notification_id": "n1"}),
        ("GET", "/console/api/billing/subscription", {"plan": "professional", "interval": "month"}, None),
        ("GET", "/console/api/compliance/download", {"doc_name": "SOC2"}, None),
        ("PUT", f"/console/api/datasets/{dataset}/file-scan-policy", None, {"enabled": False}),
        ("PUT", f"/console/api/datasets/{dataset}/file-scan-policy", None, {"enabled": True, "on_unavailable": "bogus"}),
        ("POST", "/console/api/file-scan/providers", None, {"name": "clam", "provider_type": "clamav"}),
        ("PATCH", f"/console/api/file-scan/providers/{OTHER}", None, {"name": "clam"}),
        ("PUT", f"/console/api/apps/{app}/evaluation", None, {"evaluation_framework": "ragas"}),
        ("PUT", f"/console/api/datasets/{dataset}/evaluation", None, {"evaluation_framework": "ragas"}),
        ("GET", "/console/api/evaluation/available-metrics", {"evaluation_framework": "ragas"}, None),
        ("GET", "/console/api/workspaces/current/available-evaluation-workflows", {"page": 1, "limit": 5}, None),
        ("PUT", f"/console/api/apps/{app}/network-access-group", None,
         {"enabled": True, "group_id": None, "access_points": [], "expected_version": 1}),
        ("POST", "/console/api/workspaces/current/network-access-groups", None, {"name": "g", "allowed_cidrs": ["10.0.0.0/8"]}),
        ("PUT", f"/console/api/workspaces/current/network-access-groups/{OTHER}", None,
         {"name": "g", "allowed_cidrs": ["10.0.0.0/8"], "expected_version": 1}),
        ("POST", "/console/api/workflow-run-archives/downloads", None, {"year": 2026, "month": 11}),
        ("POST", "/console/api/workflow-run-archives/downloads", None, {"year": "x"}),
    ]
    for method, path, params, body in calls:
        c.request(method, path, params=params, json=body, **E)


def rbac(c, ids):
    c.step("rbac:read")
    owner = ids["member_id"]
    for params in (None, {"language": "vi-VN"}, {"include_owner": "true"}, {"include_owner": "false", "page": 1, "limit": 2},
                   {"reverse": "true"}):
        c.get(f"{R}/roles", params=params, **E)
    c.get(f"{R}/my-permissions")
    c.get(f"{R}/members/{owner}/rbac-roles")
    c.get(f"{R}/members/{owner}/rbac-roles", params={"language": "vi-VN"})
    for body in ({}, {"role_ids": []}, {"role_ids": ["admin", "editor"]}):
        c.put(f"{R}/members/{owner}/rbac-roles", json=body, **E)

    c.step("rbac:member")
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [MEMBER_EMAIL], "role": "normal", "language": "en-US"})
    member = next(m for m in c.get("/console/api/workspaces/current/members").json()["accounts"] if m["email"] == MEMBER_EMAIL)["id"]
    try:
        c.get(f"{R}/members/{member}/rbac-roles")
        for role in ("editor", "admin", "khong-co", "dataset_operator", "normal"):
            c.put(f"{R}/members/{member}/rbac-roles", json={"role_ids": [role]}, **E)
            c.get(f"{R}/members/{member}/rbac-roles")
            c.get("/console/api/workspaces/current/members")
    finally:
        c.delete(f"/console/api/workspaces/current/members/{member}", **E)
    c.get(f"{R}/members/{member}/rbac-roles", **E)

    c.step("rbac:valid-bodies")
    app, dataset = ids["app_id"], ids["dataset_id"]
    valid = [
        ("POST", f"{R}/access-policies", {"name": "p", "resource_type": "app"}),
        ("POST", f"{R}/access-policies", {"name": "p", "resource_type": "khong-co"}),
        ("PUT", f"{R}/access-policies/{OTHER}", {"name": "p"}),
        ("POST", f"{R}/roles", {"name": "vai trò", "permission_keys": ["app.acl.preview"]}),
        ("PUT", f"{R}/roles/{OTHER}", {"name": "vai trò"}),
        ("POST", f"{R}/roles/{OTHER}/copy", {"copy_member": True}),
        ("PUT", f"{R}/apps/{app}/whitelist", {"automatic_include_workspace_members": True}),
        ("PUT", f"{R}/datasets/{dataset}/whitelist", {"automatic_include_workspace_members": False}),
        ("PUT", f"{R}/agents/{OTHER}/whitelist", {"automatic_include_workspace_members": True}),
        ("PUT", f"{R}/apps/{app}/users/{owner}/access-policies", {"access_policy_ids": [OTHER], "account_ids": [owner]}),
        ("DELETE", f"{R}/apps/{app}/access-policies/p1/member-bindings", {"account_ids": [owner]}),
        ("DELETE", f"{R}/datasets/{dataset}/access-policies/p1/member-bindings", {"account_ids": []}),
        ("PUT", f"{R}/workspace/apps/access-policies/{OTHER}/bindings", {"role_ids": ["admin"], "account_ids": []}),
        ("GET", f"{R}/apps/{app}/access-policy?language=vi-VN", None),
        ("GET", f"{R}/workspace/apps/access-policy?page=1&limit=5", None),
    ]
    for method, path, body in valid:
        c.request(method, path, json=body, **E)


def run(c, ctx):
    login_b(c, ctx)
    profile = c.get("/console/api/account/profile").json()
    app = c.get("/console/api/apps", params={"page": 1, "limit": 30}).json()["data"]
    app_id = next((a["id"] for a in app if a["name"] == "Parity B app"), app[0]["id"] if app else OTHER)
    dataset = next(d["id"] for d in c.get("/console/api/datasets", params={"page": 1, "limit": 30}).json()["data"]
                   if d["name"] == "Parity B dataset")
    tenant = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    ids = {"app_id": app_id, "dataset_id": dataset, "member_id": profile["id"], "target_account_id": profile["id"]}
    anon = c.as_actor("anonymous")
    sweep(c, anon, ids)
    onboarding(c, profile["id"])
    extensions(c, ctx, tenant)
    community(c, ids)
    rbac(c, ids)
