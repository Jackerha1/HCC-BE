"""Fixtures. Test settings live in config/test_settings.py (Redis database 15, temporary storage)."""

import base64

import pytest

PASSWORD = "Parity12345"


@pytest.fixture(autouse=True, scope="session")
def _eager_tasks():
    """Run Celery tasks inline so tests see the mail they send."""
    from config.celery import app

    app.conf.task_always_eager = True
    app.conf.task_eager_propagates = True


@pytest.fixture(autouse=True)
def _clean_redis():
    from core import kv

    kv.client().flushdb()
    yield
    kv.client().flushdb()


@pytest.fixture
def make_workspace(db):
    """(account, tenant) of a new owner with a password."""
    from apps.accounts.services import create_account
    from apps.workspaces.services import create_workspace

    def build(email="owner@example.com", name="Owner"):
        account = create_account(email, name, password=PASSWORD)
        tenant = create_workspace(f"{name}'s Workspace", account.id)
        return account, tenant

    return build


class ConsoleClient:
    """Django test client that signs in like the console does (base64 password, X-CSRF-Token)."""

    def __init__(self, client):
        self.client = client

    def login(self, email, password=PASSWORD):
        resp = self.client.post(
            "/console/api/login",
            {"email": email, "password": base64.b64encode(password.encode()).decode(), "remember_me": True},
            content_type="application/json",
        )
        assert resp.status_code == 200, resp.content
        return resp

    def _headers(self):
        token = self.client.cookies.get("csrf_token")
        return {"HTTP_X_CSRF_TOKEN": token.value} if token else {}

    def get(self, path, **params):
        return self.client.get(path, params, **self._headers())

    def send(self, method, path, data=None):
        return getattr(self.client, method)(path, data or {}, content_type="application/json", **self._headers())

    def post(self, path, data=None):
        return self.send("post", path, data)

    def patch(self, path, data=None):
        return self.send("patch", path, data)

    def put(self, path, data=None):
        return self.send("put", path, data)

    def delete(self, path):
        return self.client.delete(path, **self._headers())

    def upload(self, path, name, content, content_type="text/plain", **fields):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(path, {"file": SimpleUploadedFile(name, content, content_type=content_type), **fields}, **self._headers())


@pytest.fixture
def console(client):
    return ConsoleClient(client)


@pytest.fixture
def other_console():
    from django.test import Client

    return ConsoleClient(Client())
