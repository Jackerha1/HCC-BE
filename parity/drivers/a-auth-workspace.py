"""Flow (a): sign in, workspace, invite and activate a member, change role, remove. See flows/a-auth-workspace.md."""


def run(c, ctx):
    email = f"parity-{ctx.nonce}@example.com"

    c.step("login")
    c.get("/console/api/system-features")
    c.get("/console/api/setup")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))

    c.step("profile")
    c.get("/console/api/account/profile")
    c.get("/console/api/features")
    workspaces = c.get("/console/api/workspaces").json()["workspaces"]
    current = next(w for w in workspaces if w.get("current"))
    c.get("/console/api/workspaces/current/permission", expect=(200, 404))  # self-hosted Dify answers 404
    c.get("/console/api/workspaces/current/members")

    original_name = current["name"]
    try:
        c.step("rename-workspace")
        c.post("/console/api/workspaces/info", json={"name": f"{original_name} {ctx.nonce}"})
        c.get("/console/api/workspaces")

        c.step("invite")
        invite = c.post("/console/api/workspaces/current/members/invite-email",
                        json={"emails": [email], "role": "normal", "language": "en-US"}).json()
        url = invite["invitation_results"][0]["url"]
        token = url.split("token=", 1)[1].split("&", 1)[0]

        invitee = c.as_actor("invitee")
        try:
            invitee.step("activate")
            invitee.get("/console/api/activate/check", params={"email": email, "token": token})
            invitee.post("/console/api/activate", json={"email": email, "token": token, "name": f"Parity {ctx.nonce}",
                                                        "interface_language": "en-US", "timezone": "Asia/Ho_Chi_Minh"})
        finally:
            invitee.close()

        c.step("members")
        members = c.get("/console/api/workspaces/current/members").json()["accounts"]
        member = next(m for m in members if m["email"] == email)

        c.step("update-role")
        c.put(f"/console/api/workspaces/current/members/{member['id']}/update-role", json={"role": "editor"})
        c.get("/console/api/workspaces/current/members")

        c.step("remove-member")
        c.delete(f"/console/api/workspaces/current/members/{member['id']}")
        c.get("/console/api/workspaces/current/members")
    finally:
        c.step("restore-workspace")
        c.post("/console/api/workspaces/info", json={"name": original_name})

    c.step("logout")
    c.post("/console/api/logout")
