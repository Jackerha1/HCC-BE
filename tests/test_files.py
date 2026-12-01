"""Uploads, signed links, previews and the web app logo."""

import time
from urllib.parse import parse_qs, urlparse

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return account, tenant


def signed(url):
    parsed = urlparse(url)
    return parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}


def test_upload_preview_and_signed_link(owner, console, client):
    uploaded = console.upload("/console/api/files/upload", "notes.txt", "xin chào\n".encode())
    assert uploaded.status_code == 201
    body = uploaded.json()
    assert (body["extension"], body["mime_type"], body["size"]) == ("txt", "text/plain", len("xin chào\n".encode()))
    assert console.get(f"/console/api/files/{body['id']}/preview").json() == {"content": "xin chào\n"}
    path, params = signed(body["source_url"])
    resp = client.get(path, params)
    assert resp.status_code == 200 and resp.content == "xin chào\n".encode()
    attachment = client.get(path, {**params, "as_attachment": "true"})
    assert attachment["Content-Disposition"] == "attachment; filename*=UTF-8''notes.txt"
    tampered = client.get(path, {**params, "sign": "x" + params["sign"]})
    assert tampered.status_code == 404 and tampered.json()["message"] == "File not found or signature is invalid"
    assert client.get(path.replace("file-preview", "image-preview"), params).status_code == 404


def test_signed_link_expires(owner, console, client, settings, monkeypatch):
    body = console.upload("/console/api/files/upload", "a.txt", b"abc").json()
    path, params = signed(body["source_url"])
    later = time.time() + settings.FILES_ACCESS_TIMEOUT + 5
    monkeypatch.setattr("core.filesign.time.time", lambda: later)
    assert client.get(path, params).status_code == 404


def test_upload_rules(owner, console, settings):
    datasets = console.upload("/console/api/files/upload", "x.exe", b"MZ", "application/octet-stream", source="datasets")
    assert datasets.status_code == 415
    assert console.upload("/console/api/files/upload", "x.exe", b"MZ", "application/octet-stream").status_code == 201
    settings.UPLOAD_FILE_SIZE_LIMIT = 0
    too_big = console.upload("/console/api/files/upload", "big.txt", b"a")
    assert too_big.status_code == 413 and too_big.json()["code"] == "file_too_large"


def test_webapp_logo(owner, console, client):
    account, tenant = owner
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    logo = console.upload("/console/api/workspaces/custom-config/webapp-logo/upload", "logo.png", png, "image/png").json()
    assert client.get(f"/files/workspaces/{tenant.id}/webapp-logo").status_code == 404
    console.post("/console/api/workspaces/custom-config", {"replace_webapp_logo": logo["id"]})
    assert (
        console.get("/console/api/workspaces/custom-config").json()["replace_webapp_logo"] == f"/files/workspaces/{tenant.id}/webapp-logo"
    )
    served = client.get(f"/files/workspaces/{tenant.id}/webapp-logo")
    assert served.status_code == 200 and served.content == png


def test_remote_file_guard(owner, console):
    for url in ("http://127.0.0.1:9/x", "http://10.0.0.1/x", "http://localhost/x"):
        resp = console.post("/console/api/remote-files/upload", {"url": url})
        assert resp.json()["code"] == "remote_file_url_blocked", url
    for url in ("file:///etc/passwd", "not a url"):  # no http(s) host: refused as invalid, as Dify does for "not a url" (flow v)
        resp = console.post("/console/api/remote-files/upload", {"url": url})
        assert resp.json()["code"] == "remote_file_invalid_url", url
