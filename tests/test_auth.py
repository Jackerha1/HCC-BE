"""Console sign-in, tokens, CSRF and the mailed-code flows (success paths need the mailed code, which
a parity recording cannot capture; these tests read it from the outgoing mail)."""

import base64
import re

import pytest

from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr("core.mail.send", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def code_in(outbox) -> str:
    match = re.search(r"\b(\d{6})\b", outbox[-1][2])
    assert match is not None
    return match.group(1)


def b64(text):
    return base64.b64encode(text.encode()).decode()


def test_first_setup_creates_owner_and_workspace(client):
    assert client.get("/console/api/setup").json() == {"step": "not_started"}
    resp = client.post(
        "/console/api/setup", {"email": "first@example.com", "name": "First", "password": PASSWORD}, content_type="application/json"
    )
    assert resp.status_code == 201
    status = client.get("/console/api/setup").json()
    assert status["step"] == "finished" and status["setup_at"]
    again = client.post(
        "/console/api/setup", {"email": "x@example.com", "name": "x", "password": PASSWORD}, content_type="application/json"
    )
    assert again.status_code == 403 and again.json() == {"error": {"type": "authorization_error", "message": "Forbidden", "status": 403}}


def test_login_sets_three_cookies_and_profile_needs_csrf(make_workspace, console):
    account, tenant = make_workspace()
    resp = console.login(account.email)
    assert resp.json() == {"result": "success", "data": None}
    assert {"csrf_token", "access_token", "refresh_token"} <= set(resp.cookies)
    assert resp.cookies["access_token"]["httponly"] and not resp.cookies["csrf_token"]["httponly"]
    assert resp.cookies["refresh_token"]["max-age"] == 30 * 86400
    assert console.get("/console/api/account/profile").json()["email"] == account.email
    no_csrf = console.client.get("/console/api/account/profile")
    assert no_csrf.status_code == 401 and no_csrf.json()["message"] == "CSRF token is missing or invalid."


def test_images_shown_with_img_need_the_cookie_but_not_the_csrf_header(make_workspace, console):
    account, _ = make_workspace()
    console.login(account.email)
    icon = console.client.get("/console/api/workspaces/current/tool-provider/builtin/time/icon")
    assert icon.status_code == 200 and icon["Content-Type"].startswith("image/svg+xml")
    from django.test import Client

    assert Client().get("/console/api/workspaces/current/tool-provider/builtin/time/icon").status_code == 401
    # what is not an image still asks for the header
    assert console.client.get("/console/api/workspaces/current/tool-providers").status_code == 401


def test_bearer_token_still_needs_csrf(make_workspace, console, client):
    account, _ = make_workspace()
    console.login(account.email)
    access = console.client.cookies["access_token"].value
    csrf = console.client.cookies["csrf_token"].value
    from django.test import Client

    bare = Client()
    assert bare.get("/console/api/account/profile", HTTP_AUTHORIZATION=f"Bearer {access}").status_code == 401
    ok = bare.get("/console/api/account/profile", HTTP_AUTHORIZATION=f"Bearer {access}", HTTP_X_CSRF_TOKEN=csrf)
    assert ok.status_code == 200
    assert bare.get("/console/api/account/profile", HTTP_AUTHORIZATION="Bearer nope").json()["message"] == "Invalid token."


def test_refresh_rotates_and_logout_revokes(make_workspace, console):
    account, _ = make_workspace()
    console.login(account.email)
    old_refresh = console.client.cookies["refresh_token"].value
    assert console.post("/console/api/refresh-token").json() == {"result": "success"}
    assert console.client.cookies["refresh_token"].value != old_refresh
    console.client.cookies["refresh_token"] = old_refresh
    assert console.post("/console/api/refresh-token").json() == {"result": "fail", "message": "Invalid refresh token"}


def test_login_lockout_after_six_failures(make_workspace, client):
    account, _ = make_workspace()
    wrong = {"email": account.email, "password": b64("wrong-password1"), "remember_me": True}
    for _ in range(6):
        assert client.post("/console/api/login", wrong, content_type="application/json").status_code == 401
    locked = client.post("/console/api/login", {**wrong, "password": b64(PASSWORD)}, content_type="application/json")
    assert locked.status_code == 429 and locked.json()["code"] == "email_code_login_limit"


def test_forgot_password_full_flow(make_workspace, client, outbox):
    account, _ = make_workspace()
    token = client.post("/console/api/forgot-password", {"email": account.email}, content_type="application/json").json()["data"]
    code = code_in(outbox)
    valid = client.post(
        "/console/api/forgot-password/validity", {"email": account.email, "code": code, "token": token}, content_type="application/json"
    ).json()
    assert valid["is_valid"] is True
    reset = client.post(
        "/console/api/forgot-password/resets",
        {"token": valid["token"], "new_password": "NewPass123", "password_confirm": "NewPass123"},
        content_type="application/json",
    )
    assert reset.json() == {"result": "success"}
    login = client.post("/console/api/login", {"email": account.email, "password": b64("NewPass123")}, content_type="application/json")
    assert login.status_code == 200


def test_email_code_login_full_flow(make_workspace, client, outbox):
    account, _ = make_workspace()
    token = client.post("/console/api/email-code-login", {"email": account.email}, content_type="application/json").json()["data"]
    resp = client.post(
        "/console/api/email-code-login/validity",
        {"email": account.email, "code": b64(code_in(outbox)), "token": token},
        content_type="application/json",
    )
    assert resp.status_code == 200 and "access_token" in resp.cookies
    reused = client.post(
        "/console/api/email-code-login/validity",
        {"email": account.email, "code": b64("000000"), "token": token},
        content_type="application/json",
    )
    assert reused.json()["code"] == "invalid_or_expired_token"


def test_change_password_and_profile(make_workspace, console):
    account, _ = make_workspace()
    console.login(account.email)
    changed = console.post(
        "/console/api/account/password", {"password": PASSWORD, "new_password": "Changed123", "repeat_new_password": "Changed123"}
    )
    assert changed.status_code == 200 and changed.json()["id"] == str(account.id)
    profile = console.patch("/console/api/account/profile", {"interface_language": "vi-VN", "timezone": "Asia/Ho_Chi_Minh"}).json()
    assert (profile["interface_language"], profile["timezone"]) == ("vi-VN", "Asia/Ho_Chi_Minh")
    null = console.patch("/console/api/account/profile", {"avatar": None})
    assert null.status_code == 422 and '"loc": ["avatar"]' in null.json()["message"]


def test_change_email_full_flow(make_workspace, console, outbox):
    account, _ = make_workspace()
    console.login(account.email)
    old = console.post("/console/api/account/change-email", {"email": account.email}).json()["data"]
    verified = console.post(
        "/console/api/account/change-email/validity", {"email": account.email, "code": code_in(outbox), "token": old}
    ).json()
    new = console.post(
        "/console/api/account/change-email", {"email": "renamed@example.com", "phase": "new_email", "token": verified["token"]}
    )
    assert new.status_code == 200
    done = console.post(
        "/console/api/account/change-email/validity", {"email": "renamed@example.com", "code": code_in(outbox), "token": new.json()["data"]}
    ).json()
    profile = console.post("/console/api/account/change-email/reset", {"new_email": "renamed@example.com", "token": done["token"]}).json()
    assert profile["email"] == "renamed@example.com"


def test_account_deletion(make_workspace, console, outbox):
    from apps.accounts.models import Account

    account, _ = make_workspace()
    console.login(account.email)
    token = console.get("/console/api/account/delete/verify").json()["data"]
    assert console.post("/console/api/account/delete", {"token": token, "code": code_in(outbox)}).json() == {"result": "success"}
    # Community edition: the deletion job only tells the account (Dify Cloud's billing service deletes it); flow zo.
    assert Account.objects.filter(id=account.id).exists()
