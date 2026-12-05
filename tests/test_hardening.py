"""Guards that a parity recording cannot show: storage keys, remote fetch redirects and size, OAuth state."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return account, tenant


@pytest.fixture
def local_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "http://internal.test/secret")
                self.end_headers()
                return
            body = b"x" * 4096
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_storage_key_ignores_path_in_file_name(owner, console):
    from apps.files.models import UploadFile

    body = console.upload("/console/api/files/upload", "evil./../../escape", b"data").json()
    key = UploadFile.objects.get(id=body["id"]).key
    assert ".." not in key and key.count("/") == 2


def test_remote_fetch_checks_redirect_target(owner, console, local_server, monkeypatch):
    monkeypatch.setattr("apps.files.views._blocked", lambda url: "internal" in url)
    resp = console.post("/console/api/remote-files/upload", {"url": f"{local_server}/redirect"})
    assert resp.status_code == 400 and resp.json()["code"] == "remote_file_url_blocked"


def test_remote_fetch_that_cannot_reach_the_address_is_a_bad_request(owner, console, monkeypatch):
    import socket

    monkeypatch.setattr("apps.files.views._blocked", lambda url: False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nothing listens there once closed
    resp = console.post("/console/api/remote-files/upload", {"url": f"http://127.0.0.1:{port}/favicon.png"})
    assert resp.status_code == 400 and resp.json()["code"] == "remote_file_upload_error"


def test_remote_fetch_stops_at_size_limit(owner, console, local_server, monkeypatch, settings):
    monkeypatch.setattr("apps.files.views._blocked", lambda url: False)
    for name in ("UPLOAD_FILE_SIZE_LIMIT", "UPLOAD_IMAGE_FILE_SIZE_LIMIT", "UPLOAD_VIDEO_FILE_SIZE_LIMIT", "UPLOAD_AUDIO_FILE_SIZE_LIMIT"):
        setattr(settings, name, 0)
    resp = console.post("/console/api/remote-files/upload", {"url": f"{local_server}/file.txt"})
    assert resp.status_code == 413
    settings.UPLOAD_FILE_SIZE_LIMIT = 1
    settings.UPLOAD_IMAGE_FILE_SIZE_LIMIT = 1
    ok = console.post("/console/api/remote-files/upload", {"url": f"{local_server}/file.txt"})
    assert ok.status_code == 201 and ok.json()["name"] == "file.txt" and ok.json()["size"] == 4096


def test_oauth_state_must_round_trip(client, settings):
    settings.ENABLE_SOCIAL_OAUTH_LOGIN = True
    settings.GITHUB_CLIENT_ID, settings.GITHUB_CLIENT_SECRET = "id", "secret"
    start = client.get("/console/api/oauth/login/github")
    assert start.status_code == 302 and "state=" in start["Location"]
    forged = client.get("/console/api/oauth/authorize/github", {"code": "x", "state": "forged"})
    assert forged.status_code == 302 and "OAuth%20failed" in forged["Location"]
