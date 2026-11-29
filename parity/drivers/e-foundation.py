"""Flow (e): every Phase 2 console route that nginx serves, with its error branches.

See flows/e-foundation.md. The flow leaves the workspace as it found it: profile fields, password,
members, tokens and tags are put back or deleted; uploaded files stay (Dify has no delete route).
"""

import base64

ZERO = "00000000-0000-0000-0000-000000000000"
NOT_FOUND = (404,)


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def public(c, ctx):
    c.step("public")
    c.get("/console/api/ping")
    c.post("/console/api/ping", expect=(405,))
    c.get("/console/api/no-such-route", expect=NOT_FOUND)
    c.get("/console/api/version", params={"current_version": "1.0.0"})
    c.get("/console/api/version", params={"current_version": "1.20.0"})
    c.get("/console/api/version", expect=(422,))
    c.get("/console/api/app-dsl-version")
    c.get("/console/api/init")
    c.post("/console/api/init", json={}, expect=(422,))
    c.post("/console/api/init", json={"password": "parity-wrong"}, expect=(403,))
    c.get("/console/api/setup")
    c.post("/console/api/setup", json={}, expect=(422,))
    c.post("/console/api/setup", json={"email": "setup@example.com", "name": "x", "password": "Parity12345"}, expect=(403,))
    c.get("/console/api/system-features")
    c.get("/console/api/features", expect=(401,))
    c.get("/console/api/all-workspaces", expect=(401,))
    c.post("/console/api/refresh-token", expect=(401,))
    c.post("/console/api/logout")
    c.get("/console/api/oauth/login/github", expect=(403,))
    c.get("/console/api/oauth/authorize/github", expect=(403,))
    c.get("/console/api/oauth/login/no-such-provider", expect=(403,))
    c.post("/console/api/email-register/send-email", json={"email": f"reg-{ctx.nonce}@example.com"}, expect=(403,))
    c.post("/console/api/email-register/validity", json={"email": f"reg-{ctx.nonce}@example.com", "code": b64("123456"), "token": ZERO}, expect=(403,))
    c.post("/console/api/email-register", json={"token": ZERO, "new_password": "Parity12345", "password_confirm": "Parity12345"}, expect=(403,))
    c.get("/console/api/activate/check", params={"email": f"nobody-{ctx.nonce}@example.com", "token": "parity-no-token"})
    c.get("/console/api/activate/check", expect=(422,))
    c.post("/console/api/activate", json={}, expect=(422,))
    c.post("/console/api/activate", json={"email": f"nobody-{ctx.nonce}@example.com", "token": "parity-no-token", "name": "Nobody",
                                          "interface_language": "en-US", "timezone": "UTC"}, expect=(403,))


def login_errors(c, ctx):
    c.step("login-errors")
    c.post("/console/api/login", json={"email": f"nobody-{ctx.nonce}@example.com", "password": b64("x"), "remember_me": True}, expect=(401,))
    c.post("/console/api/login", json={"email": f"nobody-{ctx.nonce}@example.com", "password": "not base64!", "remember_me": True}, expect=(401,))
    c.post("/console/api/login", json={"email": "not-an-email", "password": b64("x")}, expect=(422,))
    c.post("/console/api/login", json={}, expect=(422,))
    c.step("login-lockout")
    for _ in range(6):
        c.post("/console/api/login", json={"email": f"lock-{ctx.nonce}@example.com", "password": b64("wrong"), "remember_me": True}, expect=(401,))
    c.post("/console/api/login", json={"email": f"lock-{ctx.nonce}@example.com", "password": b64("wrong"), "remember_me": True}, expect=(429,))


def code_flows(c, ctx):
    c.step("email-code-login")
    email = f"code-{ctx.nonce}@example.com"
    token = c.post("/console/api/email-code-login", json={"email": email, "language": "en-US"}).json()["data"]
    c.post("/console/api/email-code-login", json={}, expect=(422,))
    c.post("/console/api/email-code-login/validity", json={"email": email, "code": b64("000000"), "token": token}, expect=(400,))
    c.post("/console/api/email-code-login/validity", json={"email": f"other-{ctx.nonce}@example.com", "code": b64("000000"), "token": token}, expect=(400,))
    c.post("/console/api/email-code-login/validity", json={"email": email, "code": "not base64!", "token": token}, expect=(400,))
    c.post("/console/api/email-code-login/validity", json={"email": email, "code": b64("000000"), "token": ZERO}, expect=(400,))
    c.post("/console/api/email-code-login/validity", json={}, expect=(422,))

    c.step("forgot-password")
    email = f"forgot-{ctx.nonce}@example.com"
    token = c.post("/console/api/forgot-password", json={"email": email, "language": "en-US"}).json()["data"]
    c.post("/console/api/forgot-password", json={"email": email, "language": "en-US"}, expect=(429,))
    c.post("/console/api/reset-password", json={"email": f"reset-{ctx.nonce}@example.com"})
    c.post("/console/api/forgot-password", json={}, expect=(422,))
    c.post("/console/api/forgot-password/validity", json={"email": email, "code": b64("000000"), "token": token}, expect=(400,))
    c.post("/console/api/forgot-password/validity", json={"email": email, "code": b64("000000"), "token": ZERO}, expect=(400,))
    c.post("/console/api/forgot-password/validity", json={}, expect=(422,))
    c.post("/console/api/forgot-password/resets", json={"token": token, "new_password": "Parity12345", "password_confirm": "Parity12345"}, expect=(400,))
    c.post("/console/api/forgot-password/resets", json={"token": token, "new_password": "Parity12345", "password_confirm": "Parity54321"}, expect=(400,))
    c.post("/console/api/forgot-password/resets", json={"token": token, "new_password": "short", "password_confirm": "other"}, expect=(422,))


def auth_checks(c, ctx):
    c.step("auth-checks")
    c.get("/console/api/account/profile", csrf=False, expect=(401,))
    c.get("/console/api/account/profile", headers={"X-CSRF-Token": "parity-wrong-csrf"}, expect=(401,))
    c.post("/console/api/workspaces/info", json={"name": "unused"}, csrf=False, expect=(401,))
    bare = c.as_actor("bearer")
    try:
        bare.get("/console/api/account/profile", headers={"Authorization": "Bearer " + c.cookie("access_token")}, expect=(401,))
        bare.get("/console/api/account/profile", headers={"Authorization": "Bearer parity-bogus-token"}, expect=(401,))
        bare.get("/console/api/account/profile", headers={"Authorization": "parity-bogus-token"}, expect=(401,))
        bare.get("/console/api/account/profile", expect=(401,))
    finally:
        bare.close()
    c.post("/console/api/refresh-token")
    c.get("/console/api/account/profile")


def system(c, ctx):
    c.step("system")
    c.get("/console/api/features")
    c.get("/console/api/features/vector-space")
    c.get("/console/api/system-features/license")
    c.get("/console/api/trial-models")
    c.get("/console/api/spec/schema-definitions")
    c.get("/console/api/all-workspaces", expect=(401,))


def account(c, ctx):
    c.step("profile")
    profile = c.get("/console/api/account/profile").json()
    c.patch("/console/api/account/profile", json={"parity_bogus": 1}, expect=(422,))
    c.patch("/console/api/account/profile", json={"name": "A"}, expect=(422,))
    c.patch("/console/api/account/profile", json={"interface_language": "xx-XX"}, expect=(422,))
    c.patch("/console/api/account/profile", json={"timezone": "Mars/Base"}, expect=(422,))
    c.patch("/console/api/account/profile", json={"interface_theme": "neon"}, expect=(422,))
    c.patch("/console/api/account/profile", json={"avatar": None}, expect=(422,))
    c.patch("/console/api/account/profile", json={})
    try:
        c.patch("/console/api/account/profile", json={"name": f"Parity {ctx.nonce}", "interface_theme": "dark"})
        c.patch("/console/api/account/profile", json={"interface_language": "vi-VN", "timezone": "Asia/Ho_Chi_Minh"})
    finally:
        c.patch("/console/api/account/profile", json={key: profile[key] for key in ("name", "interface_language", "interface_theme", "timezone")})

    c.step("account-misc")
    c.get("/console/api/account/integrates")
    c.post("/console/api/account/init", json={"interface_language": "en-US", "timezone": "UTC"}, expect=(400,))
    c.get("/console/api/account/education", expect=NOT_FOUND)
    c.get("/console/api/account/education/verify", expect=NOT_FOUND)
    c.get("/console/api/account/education/autocomplete", params={"keywords": "parity"}, expect=NOT_FOUND)
    c.post("/console/api/account/education", json={"token": "x", "institution": "y", "role": "student"}, expect=NOT_FOUND)
    c.get("/console/api/account/avatar", expect=(422,))

    c.step("account-delete")
    c.get("/console/api/account/delete/verify", expect=None)
    c.post("/console/api/account/delete", json={"token": ZERO, "code": "000000"}, expect=(400,))
    c.post("/console/api/account/delete/feedback", json={"email": f"bye-{ctx.nonce}@example.com", "feedback": "parity"}, expect=None)

    c.step("change-email")
    c.post("/console/api/account/change-email", json={}, expect=None)
    c.post("/console/api/account/change-email/check-email-unique", json={"email": f"new-{ctx.nonce}@example.com"})
    c.post("/console/api/account/change-email/check-email-unique", json={"email": ctx.secret("console_email")}, expect=None)
    c.post("/console/api/account/change-email/check-email-unique", json={}, expect=(422,))
    c.post("/console/api/account/change-email/validity", json={"email": f"new-{ctx.nonce}@example.com", "code": b64("000000"), "token": ZERO}, expect=(400,))
    c.post("/console/api/account/change-email/reset", json={"new_email": f"new-{ctx.nonce}@example.com", "token": ZERO}, expect=(400,))

    c.step("password")
    current = ctx.secret("console_password")
    c.post("/console/api/account/password", json={}, expect=(422,))
    c.post("/console/api/account/password", json={"password": "x", "new_password": "Parity12345", "repeat_new_password": "Parity1234"}, expect=(400,))
    c.post("/console/api/account/password", json={"password": "parity-wrong", "new_password": "Parity12345", "repeat_new_password": "Parity12345"}, expect=(400,))
    c.post("/console/api/account/password", json={"password": current, "new_password": "short", "repeat_new_password": "short"}, expect=None)
    temporary = f"Parity{ctx.nonce}9"
    changed = c.post("/console/api/account/password", json={"password": current, "new_password": temporary, "repeat_new_password": temporary}, expect=None)
    if changed.status_code == 200:
        c.post("/console/api/account/password", json={"password": temporary, "new_password": current, "repeat_new_password": current})


def files(c, ctx):
    c.step("files")
    c.get("/console/api/files/upload")
    c.get("/console/api/files/support-type")
    text = c.post("/console/api/files/upload", files={"file": ("parity.txt", b"parity upload\nline 2\n", "text/plain")}, expect=(201,)).json()
    c.get(f"/console/api/files/{text['id']}/preview")
    c.get(f"/console/api/files/{ZERO}/preview", expect=NOT_FOUND)
    c.post("/console/api/files/upload", files={"file": ("parity.txt", b"for datasets\n", "text/plain")}, data={"source": "datasets"}, expect=(201,))
    c.post("/console/api/files/upload", files={"file": ("parity.exe", b"MZ", "application/octet-stream")}, data={"source": "datasets"}, expect=(415,))
    c.post("/console/api/files/upload", files={"file": ("parity.exe", b"MZ", "application/octet-stream")}, expect=(201,))
    c.post("/console/api/files/upload", files={"file": ("", b"abc", "text/plain")}, expect=(400,))
    c.post("/console/api/files/upload", expect=(400,))
    c.get(text["source_url"])
    c.get(text["source_url"] + "&as_attachment=true", expect=None)
    c.get(text["source_url"].replace("sign=", "sign=x"), expect=None)
    c.get(f"/files/{text['id']}/file-preview", expect=None)
    c.get(f"/files/{text['id']}/image-preview", expect=None)

    c.step("image")
    image = c.post("/console/api/files/upload", files={"file": ("parity.png", PNG, "image/png")}, expect=(201,)).json()
    c.get(image["source_url"])
    c.get(image["source_url"].replace("/file-preview?", "/image-preview?"), expect=None)
    c.get(f"/console/api/files/{image['id']}/preview", expect=None)
    c.get("/console/api/account/avatar", params={"avatar": image["id"]})
    c.get("/console/api/account/avatar", params={"avatar": f"missing-{ctx.nonce}"}, expect=None)

    c.step("remote-files")
    c.get("/console/api/remote-files/http://127.0.0.1:9/parity.txt", expect=(400,))
    c.post("/console/api/remote-files/upload", json={"url": "http://127.0.0.1:9/parity.txt"}, expect=(400,))
    c.post("/console/api/remote-files/upload", json={}, expect=(422,))


def workspace(c, ctx):
    c.step("workspace")
    workspaces = c.get("/console/api/workspaces").json()["workspaces"]
    current = next(w for w in workspaces if w.get("current"))
    c.get("/console/api/workspaces/current/summary")
    c.get("/console/api/workspaces/current/permission", expect=NOT_FOUND)
    c.get("/console/api/workspaces/current/dataset-operators")
    c.post("/console/api/workspaces/info", json={}, expect=(400,))
    c.post("/console/api/workspaces/switch", json={"tenant_id": current["id"]})
    c.post("/console/api/workspaces/switch", json={"tenant_id": ZERO}, expect=(403,))
    c.post("/console/api/workspaces/switch", json={}, expect=(400,))

    c.step("custom-config")
    c.get("/console/api/workspaces/custom-config")
    c.post("/console/api/workspaces/custom-config/webapp-logo/upload", files={"file": ("logo.png", PNG, "image/png")}, expect=None)
    c.post("/console/api/workspaces/custom-config/webapp-logo/upload", expect=None)
    c.post("/console/api/workspaces/custom-config/webapp-logo/upload", files={"file": ("logo.txt", b"not an image", "text/plain")}, expect=None)
    c.get(f"/files/workspaces/{current['id']}/webapp-logo", expect=None)
    # Setting replace_webapp_logo cannot be undone through the API (null is ignored), so the flow only
    # uploads a logo and leaves the setting alone.
    c.post("/console/api/workspaces/custom-config", json={"remove_webapp_brand": False})
    c.get("/console/api/workspaces/custom-config")


def members(c, ctx):
    me = c.get("/console/api/account/profile").json()["id"]
    email = f"member-{ctx.nonce}@example.com"
    c.step("invite-errors")
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [], "role": "normal"}, expect=(400,))
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [email], "role": "owner"}, expect=(400,))
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [email], "role": "parity"}, expect=(400,))
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": ["not-an-email"], "role": "normal"}, expect=(400,))
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [ctx.secret("console_email")], "role": "normal"}, expect=None)

    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [email], "role": "dataset_operator"}, expect=None)
    c.step("invite")
    invited = c.post("/console/api/workspaces/current/members/invite-email",
                     json={"emails": [email], "role": "normal", "language": "en-US"}).json()
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [email], "role": "normal", "language": "en-US"}, expect=None)
    listing = c.get("/console/api/workspaces/current/members").json()["accounts"]
    member = next(m for m in listing if m["email"] == email)
    try:
        c.get("/console/api/workspaces/current/dataset-operators")
        token = invited["invitation_results"][0]["url"].split("token=", 1)[1].split("&", 1)[0]
        c.get("/console/api/activate/check", params={"email": email, "token": token})
        c.get("/console/api/activate/check", params={"email": f"other-{ctx.nonce}@example.com", "token": token})

        c.step("member-errors")
        c.put(f"/console/api/workspaces/current/members/{me}/update-role", json={"role": "admin"}, expect=(400,))
        c.put(f"/console/api/workspaces/current/members/{member['id']}/update-role", json={"role": "parity"}, expect=(400,))
        # Not recorded on purpose: Dify accepts role "owner" here and hands the workspace to the member
        # (the old owner becomes "normal"); a run on 2026-11-29 did that and had to be undone by SQL.
        c.put(f"/console/api/workspaces/current/members/{ZERO}/update-role", json={"role": "admin"}, expect=NOT_FOUND)
        c.put(f"/console/api/workspaces/current/members/{member['id']}/update-role", json={"role": "dataset_operator"}, expect=None)
        c.get("/console/api/workspaces/current/dataset-operators")
        c.put(f"/console/api/workspaces/current/members/{member['id']}/update-role", json={"role": "admin"})
        c.get("/console/api/workspaces/current/members")
        c.delete(f"/console/api/workspaces/current/members/{me}", expect=(400,))
        c.delete(f"/console/api/workspaces/current/members/{ZERO}", expect=NOT_FOUND)

        c.step("owner-transfer")
        c.post(f"/console/api/workspaces/current/members/{me}/owner-transfer", json={"token": ZERO}, expect=(400,))
        c.post(f"/console/api/workspaces/current/members/{member['id']}/owner-transfer", json={"token": ZERO}, expect=(400,))
        c.post("/console/api/workspaces/current/members/owner-transfer-check", json={"code": "000000", "token": ZERO}, expect=(400,))
        sent = c.post("/console/api/workspaces/current/members/send-owner-transfer-confirm-email", json={"language": "en-US"}, expect=None)
        c.post("/console/api/workspaces/current/members/send-owner-transfer-confirm-email", json={"language": "en-US"}, expect=None)
        if sent.status_code == 200:
            c.post("/console/api/workspaces/current/members/owner-transfer-check", json={"code": "000000", "token": sent.json()["data"]}, expect=None)
    finally:
        c.step("remove-member")
        c.delete(f"/console/api/workspaces/current/members/{member['id']}")
        c.get("/console/api/workspaces/current/members")
        c.get("/console/api/activate/check", params={"email": email, "token": token})


def tokens(c, ctx):
    ids = ctx.state
    app_id, dataset_id = ids["proxy_app_id"], ids["proxy_dataset_id"]

    c.step("api-keys")
    c.get(f"/console/api/apps/{app_id}/api-keys")
    key = c.post(f"/console/api/apps/{app_id}/api-keys", expect=(201,)).json()
    c.get(f"/console/api/apps/{app_id}/api-keys")
    c.delete(f"/console/api/apps/{app_id}/api-keys/{key['id']}", expect=(204,))
    c.delete(f"/console/api/apps/{app_id}/api-keys/{key['id']}", expect=NOT_FOUND)
    c.get(f"/console/api/apps/{ZERO}/api-keys", expect=NOT_FOUND)
    c.post(f"/console/api/apps/{ZERO}/api-keys", expect=NOT_FOUND)
    c.get(f"/console/api/datasets/{dataset_id}/api-keys")
    key = c.post(f"/console/api/datasets/{dataset_id}/api-keys", expect=(201,)).json()
    c.get(f"/console/api/datasets/{dataset_id}/api-keys")
    c.delete(f"/console/api/datasets/{dataset_id}/api-keys/{key['id']}", expect=(204,))
    c.delete(f"/console/api/datasets/{dataset_id}/api-keys/{key['id']}", expect=NOT_FOUND)
    c.get(f"/console/api/datasets/{ZERO}/api-keys", expect=NOT_FOUND)

    c.step("personal-access-tokens")
    c.get("/console/api/account/personal-access-tokens")
    c.get("/console/api/account/personal-access-token-workspaces")
    c.get("/console/api/account/personal-access-token-resources")
    c.post("/console/api/account/personal-access-tokens", json={}, expect=(422,))
    c.post("/console/api/account/personal-access-tokens", json={"name": "x", "expiration": "parity"}, expect=(422,))
    c.post("/console/api/account/personal-access-tokens", json={"name": "x", "parity": 1}, expect=(422,))
    pat = c.post("/console/api/account/personal-access-tokens", json={"name": f"pat-{ctx.nonce}"}, expect=(201,)).json()
    pat2 = c.post("/console/api/account/personal-access-tokens", json={"name": f"pat2-{ctx.nonce}", "expiration": "never"}, expect=None)
    c.get(f"/console/api/account/personal-access-tokens/{pat['id']}")
    c.get(f"/console/api/account/personal-access-tokens/{ZERO}", expect=NOT_FOUND)
    c.patch(f"/console/api/account/personal-access-tokens/{pat['id']}", json={"name": "renamed"}, expect=(422,))
    c.patch(f"/console/api/account/personal-access-tokens/{pat['id']}", json={"name": f"pat-{ctx.nonce}-renamed", "version": 99}, expect=None)
    c.patch(f"/console/api/account/personal-access-tokens/{pat['id']}", json={"name": f"pat-{ctx.nonce}-renamed", "version": pat["version"]}, expect=None)
    c.get("/console/api/account/personal-access-tokens")
    c.get("/console/api/account/personal-access-tokens", params={"page": 1, "limit": 1})
    c.delete(f"/console/api/account/personal-access-tokens/{pat['id']}", expect=(204,))
    c.get(f"/console/api/account/personal-access-tokens/{pat['id']}", expect=None)
    c.delete(f"/console/api/account/personal-access-tokens/{pat['id']}", expect=None)
    if pat2.status_code == 201:
        c.delete(f"/console/api/account/personal-access-tokens/{pat2.json()['id']}", expect=(204,))
    c.get("/console/api/account/personal-access-tokens")

    c.step("resource-access-tokens")
    c.get("/console/api/resource-access-tokens")
    c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": []}, expect=(422,))
    c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{}]}, expect=(422,))
    c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{"type": "parity", "id": app_id}]}, expect=(422,))
    c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{"type": "app", "id": ZERO}]}, expect=NOT_FOUND)
    c.post("/console/api/resource-access-tokens", json={"name": "x", "resources": [{"type": "knowledge", "id": ZERO}]}, expect=None)
    created = c.post("/console/api/resource-access-tokens", json={"name": f"rat-{ctx.nonce}", "resources": [
        {"type": "app", "id": app_id}, {"type": "knowledge", "id": dataset_id}]}, expect=(201,)).json()
    token_id = created["data"][0]["token_id"]
    c.get("/console/api/resource-access-tokens")
    c.get("/console/api/resource-access-tokens", params={"page": 1, "limit": 1})
    c.patch(f"/console/api/resource-access-tokens/{token_id}", json={"name": "x"}, expect=(422,))
    c.patch(f"/console/api/resource-access-tokens/{token_id}", json={"name": f"rat-{ctx.nonce}-2", "resources": [{"type": "app", "id": app_id}]}, expect=None)
    c.patch(f"/console/api/resource-access-tokens/{ZERO}", json={"name": "x", "resources": [{"type": "app", "id": app_id}]}, expect=None)
    rows = c.get("/console/api/resource-access-tokens").json()["data"]
    for row in rows:
        if row["token_id"] == token_id:
            c.delete(f"/console/api/resource-access-tokens/{token_id}/relations/{row['relation_id']}", expect=None)
    c.delete(f"/console/api/resource-access-tokens/{token_id}/relations/{ZERO}", expect=None)
    c.get("/console/api/resource-access-tokens")


def tags(c, ctx):
    ids = ctx.state
    app_id, dataset_id = ids["proxy_app_id"], ids["proxy_dataset_id"]
    c.step("tags")
    c.get("/console/api/tags", expect=(422,))
    c.get("/console/api/tags", params={"type": "app"})
    first = c.post("/console/api/tags", json={"name": f"tag-a-{ctx.nonce}", "type": "app"}).json()
    second = c.post("/console/api/tags", json={"name": f"tag-b-{ctx.nonce}", "type": "app"}).json()
    knowledge = c.post("/console/api/tags", json={"name": f"tag-k-{ctx.nonce}", "type": "knowledge"}).json()
    try:
        c.post("/console/api/tags", json={"name": f"tag-a-{ctx.nonce}", "type": "app"}, expect=(400,))
        c.post("/console/api/tags", json={"name": f"tag-a-{ctx.nonce}", "type": "knowledge"}, expect=None)
        c.post("/console/api/tags", json={"name": "", "type": "app"}, expect=(422,))
        c.post("/console/api/tags", json={"name": "x", "type": "parity"}, expect=(422,))
        c.post("/console/api/tags", json={"name": "x" * 60, "type": "app"}, expect=None)
        c.get("/console/api/tags", params={"type": "app"})
        c.get("/console/api/tags", params={"type": "app", "keyword": f"tag-b-{ctx.nonce}"})
        c.patch(f"/console/api/tags/{first['id']}", json={"name": f"tag-a2-{ctx.nonce}"})
        c.patch(f"/console/api/tags/{first['id']}", json={"name": f"tag-b-{ctx.nonce}"}, expect=None)
        c.patch(f"/console/api/tags/{ZERO}", json={"name": "x"}, expect=NOT_FOUND)

        c.step("tag-bindings")
        c.post("/console/api/tag-bindings", json={"tag_ids": [first["id"], second["id"]], "target_id": app_id, "type": "app"})
        c.post("/console/api/tag-bindings", json={"tag_ids": [first["id"]], "target_id": app_id, "type": "app"})
        c.get("/console/api/tags", params={"type": "app"})
        c.post("/console/api/tag-bindings", json={"tag_ids": [first["id"]], "target_id": ZERO, "type": "app"}, expect=NOT_FOUND)
        c.post("/console/api/tag-bindings", json={"tag_ids": [knowledge["id"]], "target_id": dataset_id, "type": "knowledge"})
        c.post("/console/api/tag-bindings", json={"tag_ids": [knowledge["id"]], "target_id": ZERO, "type": "knowledge"}, expect=None)
        c.post("/console/api/tag-bindings", json={"tag_ids": [ZERO], "target_id": app_id, "type": "app"}, expect=None)
        c.post("/console/api/tag-bindings", json={"tag_ids": [knowledge["id"]], "target_id": ZERO, "type": "snippet"}, expect=None)
        c.post("/console/api/tag-bindings", json={"tag_ids": [knowledge["id"]], "target_id": ZERO, "type": "skill"}, expect=None)
        c.get("/console/api/tags", params={"type": "knowledge"})
        c.post("/console/api/tag-bindings/remove", json={"tag_id": first["id"], "target_id": app_id, "type": "app"}, expect=(422,))
        c.post("/console/api/tag-bindings/remove", json={"tag_ids": [first["id"], second["id"]], "target_id": app_id, "type": "app"})
        c.post("/console/api/tag-bindings/remove", json={"tag_ids": [knowledge["id"]], "target_id": dataset_id, "type": "knowledge"})
        c.get("/console/api/tags", params={"type": "app"})
    finally:
        c.step("tag-cleanup")
        for tag in (first, second, knowledge):
            c.delete(f"/console/api/tags/{tag['id']}", expect=(204,))
        for tag in c.get("/console/api/tags", params={"type": "app"}).json() + c.get("/console/api/tags", params={"type": "knowledge"}).json():
            if ctx.nonce in tag["name"] or tag["name"] == "x" * 60:
                c.delete(f"/console/api/tags/{tag['id']}", expect=(204,))
        c.delete(f"/console/api/tags/{first['id']}", expect=NOT_FOUND)
        c.get("/console/api/tags", params={"type": "app"})


def run(c, ctx):
    public(c, ctx)
    login_errors(c, ctx)
    code_flows(c, ctx)
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    auth_checks(c, ctx)
    system(c, ctx)
    account(c, ctx)
    files(c, ctx)
    workspace(c, ctx)
    members(c, ctx)
    tokens(c, ctx)
    tags(c, ctx)
    c.step("logout")
    c.post("/console/api/logout")
    c.get("/console/api/account/profile", expect=(401,))


def _png(width: int = 4, height: int = 4) -> bytes:
    """A small red PNG built in code (no external asset)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


PNG = _png()
