#!/usr/bin/env python3
"""`dify-agent`: the command an agent runs in its sandbox to move files [Hợp đồng: command line and outputs observed in
Dify 1.20.0's agent runs, flows zc, zd].

  dify-agent file upload <path>                               -> {"transfer_method","reference","public_download_url"}
  dify-agent file download <transfer_method> <reference> [--to <dir>]
  dify-agent config files pull <name>...                       -> .dify_conf/files/<name>
  dify-agent config skills pull [--json] <name>...             -> .dify_conf/skills/<name>.zip and its folder
  dify-agent config note push <path>

It asks the agent backend's stub (DIFY_AGENT_STUB_API_BASE_URL, bearer DIFY_AGENT_STUB_AUTH_JWE) for signed URLs and
downloads or uploads with them. Errors go to the output prefixed "dify-agent: " with exit code 1.
"""

import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

STUB = os.environ.get("DIFY_AGENT_STUB_API_BASE_URL", "").rstrip("/")
TOKEN = os.environ.get("DIFY_AGENT_STUB_AUTH_JWE", "")
CONF = Path(".dify_conf")


class Failure(Exception):
    pass


def _stub(path: str, payload: dict, what: str, kind: str = "download") -> dict:
    request = urllib.request.Request(
        f"{STUB}{path}",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("message") or json.loads(detail).get("detail") or detail
        except ValueError:
            pass
        raise Failure(f"{what}: agent stub file {kind} request failed: HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise Failure(f"{what}: {exc.reason}") from exc


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read()


def file_upload(path: str):
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError:
        raise Failure(f"read file: open {target.resolve()}: no such file or directory") from None
    mimetype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    url = _stub("/files/upload-request", {"filename": target.name, "mimetype": mimetype}, "request file upload URL", "upload")["upload_url"]
    boundary = uuid.uuid4().hex
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{target.name}"\r\nContent-Type: {mimetype}\r\n\r\n'
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=120) as resp:
        uploaded = json.loads(resp.read())
    record = json.dumps({"record_id": uploaded["id"]}, separators=(",", ":")).encode()
    reference = "dify-file-ref:" + base64.b64encode(record).decode()
    # the link the user opens: asked for separately, as the file the agent hands over (for the frontend)
    found = _stub(
        "/files/download-request",
        {"file": {"reference": reference, "transfer_method": "tool_file"}, "for_frontend": True},
        "request file download URL",
    )
    print(
        json.dumps(
            {"transfer_method": "tool_file", "reference": reference, "public_download_url": found["download_url"]}, separators=(",", ":")
        )
    )


def file_download(transfer_method: str, reference: str, to: str):
    found = _stub(
        "/files/download-request",
        {"file": {"reference": reference, "transfer_method": transfer_method}, "for_frontend": False},
        "request file download URL",
    )
    folder = Path(to)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / found["filename"]
    target.write_bytes(_download(found["download_url"]))
    print(str(target))


def _config(kind: str, name: str) -> dict:
    return _stub("/files/download-request", {"config": {"kind": kind, "name": name}, "for_frontend": False}, "request config download URL")


def config_files_pull(names: list[str]):
    for name in names:
        found = _config("file", name)
        target = CONF / "files" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_download(found["download_url"]))
        print(str(target))


def config_skills_pull(names: list[str], as_json: bool):
    items = []
    for name in names:
        found = _config("skill", name)
        archive = CONF / "skills" / f"{name}.zip"
        folder = CONF / "skills" / name
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(_download(found["download_url"]))
        with zipfile.ZipFile(archive) as package:
            package.extractall(folder)
        skill_md = (folder / "SKILL.md").read_text("utf-8") if (folder / "SKILL.md").exists() else ""
        items.append({"name": name, "archive_path": str(archive), "directory_path": str(folder), "skill_md": skill_md})
        if not as_json:
            print(str(folder))
    if as_json:
        print(json.dumps({"items": items}, ensure_ascii=False, separators=(",", ":")))


def config_note_push(path: str):
    target = Path(path)
    try:
        note = target.read_text("utf-8")
    except OSError:
        raise Failure(f"read file: open {target.resolve()}: no such file or directory") from None
    _stub("/config/note", {"note": note}, "push config note", "note")
    print("ok")


def main(argv: list[str]) -> int:
    try:
        if argv[:2] == ["file", "upload"] and len(argv) == 3:
            file_upload(argv[2])
        elif argv[:2] == ["file", "download"] and len(argv) >= 4:
            to = argv[argv.index("--to") + 1] if "--to" in argv else "."
            file_download(argv[2], argv[3], to)
        elif argv[:3] == ["config", "files", "pull"]:
            config_files_pull(argv[3:])
        elif argv[:3] == ["config", "skills", "pull"]:
            rest = argv[3:]
            config_skills_pull([n for n in rest if n != "--json"], "--json" in rest)
        elif argv[:3] == ["config", "note", "push"] and len(argv) == 4:
            config_note_push(argv[3])
        else:
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
    except Failure as exc:
        print(f"dify-agent: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
