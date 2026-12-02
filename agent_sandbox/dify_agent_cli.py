#!/usr/bin/env python3
"""`dify-agent`: the command an agent runs in its sandbox [Hợp đồng: commands, stub calls and outputs observed in Dify
1.20.0's agent runs, flows zc, zd, zh].

  dify-agent file upload PATH                       -> {"transfer_method","reference","public_download_url"}
  dify-agent file download TRANSFER_METHOD REFERENCE [--to DIR]
  dify-agent file public-url REFERENCE              -> a browser-visible link of a tool file
  dify-agent config manifest                        -> the run's configuration manifest (JSON)
  dify-agent config prompt pull [--to PATH] | push [PATH|-]
  dify-agent config note pull [--to PATH]   | push [PATH|-]
  dify-agent config env push PATH|-                 (dotenv text, sent as is)
  dify-agent config files pull [NAME]... [--to DIR] [--json] | push PATH... | delete NAME...
  dify-agent config skills pull [NAME]... [--to DIR] [--json] | push DIR... | delete NAME...
  dify-agent connect [ARGV]... [--json]

It calls the agent backend's stub (DIFY_AGENT_STUB_API_BASE_URL, bearer DIFY_AGENT_STUB_AUTH_JWE); files move through the
signed URLs the stub hands out. Errors go to the output prefixed "dify-agent: " with exit code 1. The default paths of
pull and push are under ./.dify_conf.
"""

import base64
import io
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

STUB = os.environ.get("DIFY_AGENT_STUB_API_BASE_URL", "").rstrip("/")
TOKEN = os.environ.get("DIFY_AGENT_STUB_AUTH_JWE", "")
CONF = Path(".dify_conf")


class Failure(Exception):
    pass


class StubError(Failure):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status, self.message = status, message


def _call(method: str, path: str, payload: dict | None = None, query: dict | None = None) -> dict:
    url = f"{STUB}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {TOKEN}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(text).get("detail", text)
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError):
            message = text
        raise StubError(exc.code, message or text) from exc
    except urllib.error.URLError as exc:
        raise Failure(str(exc.reason)) from exc


def _step(what: str, method: str, path: str, payload: dict | None = None, query: dict | None = None) -> dict:
    try:
        return _call(method, path, payload, query)
    except StubError as exc:
        raise Failure(f"{what} failed: {exc}") from exc


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read()


def _read(path: str | None, default: Path) -> str:
    if path == "-":
        return sys.stdin.read()
    target = Path(path) if path else default
    try:
        return target.read_text("utf-8")
    except OSError:
        raise Failure(f"read file: open {target.resolve()}: no such file or directory") from None


def _write(target: Path, data: bytes) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target.resolve()


def _reference(record_id: str) -> str:
    return "dify-file-ref:" + base64.b64encode(json.dumps({"record_id": record_id}, separators=(",", ":")).encode()).decode()


def _upload(name: str, data: bytes, mimetype: str) -> dict:
    """Upload bytes as a tool file of the run (a signed upload URL from the stub)."""
    url = _step(
        "agent stub file upload request",
        "POST",
        "/files/upload-request",
        {"filename": name, "mimetype": mimetype},
        {"expose_expiration": "true"},
    )["upload_url"]
    boundary = uuid.uuid4().hex
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mimetype}\r\n\r\n'.encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(request, timeout=120) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise Failure(f"upload file: HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc


def _public_url(reference: str) -> str:
    found = _step(
        "agent stub file download request",
        "POST",
        "/files/download-request",
        {"file": {"reference": reference, "transfer_method": "tool_file"}, "for_frontend": True},
    )
    return found["download_url"]


def _print_json(value):
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


# ------------------------------------------------------------------ files


def file_upload(path: str):
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError:
        raise Failure(f"read file: open {target.resolve()}: no such file or directory") from None
    uploaded = _upload(target.name, data, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    reference = _reference(uploaded["id"])
    _print_json({"transfer_method": "tool_file", "reference": reference, "public_download_url": _public_url(reference)})


def file_public_url(reference: str):
    _print_json({"reference": reference, "public_download_url": _public_url(reference)})


def file_download(transfer_method: str, reference: str, to: str):
    found = _step(
        "agent stub file download request",
        "POST",
        "/files/download-request",
        {"file": {"reference": reference, "transfer_method": transfer_method}, "for_frontend": False},
    )
    print(str(_write(Path(to) / found["filename"], _download(found["download_url"]))))


# ------------------------------------------------------------------ configuration


def _manifest() -> dict:
    return _step("agent stub config manifest", "GET", "/config/manifest")


def config_manifest():
    _print_json(_manifest())


def config_prompt_pull(to: str | None):
    found = _step("agent stub config prompt", "GET", "/config/prompt")
    print(str(_write(Path(to) if to else CONF / "prompt.md", (found.get("prompt") or "").encode())))


def config_prompt_push(path: str | None):
    _step("agent stub config prompt update", "PUT", "/config/prompt", {"prompt": _read(path, CONF / "prompt.md")})
    print("ok")


def config_note_pull(to: str | None):
    print(str(_write(Path(to) if to else CONF / "note.md", (_manifest().get("note") or "").encode())))


def config_note_push(path: str | None):
    _step("agent stub config note update", "PUT", "/config/note", {"note": _read(path, CONF / "note.md")})
    print("ok")


def config_env_push(path: str):
    _step("agent stub config env update", "PATCH", "/config/env", {"env_text": _read(path, CONF / ".env")})
    print("ok")


def _pull(kind: str, names: list[str], to: str | None, as_json: bool):
    visible = [item["name"] for item in (_manifest().get(f"{kind}s") or {}).get("items") or []]
    wanted = names or visible
    folder = Path(to) if to else CONF / f"{kind}s"
    items = []
    for name in wanted:
        found = _step(
            "agent stub config download request",
            "POST",
            "/files/download-request",
            {"config": {"kind": kind, "name": name}, "for_frontend": False},
        )
        data = _download(found["download_url"])
        if kind == "file":
            target = _write(folder / name, data)
            items.append({"name": name, "path": str(target)})
            continue
        archive = _write(folder / f"{name}.zip", data)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            package.extractall(folder / name)
        items.append({"name": name, "archive_path": str(archive), "directory_path": str((folder / name).resolve())})
    if as_json:
        _print_json({"items": items})
    elif not items:
        print(f"(No {kind}s found in {folder})")
    else:
        for item in items:
            print(item.get("path") or item["directory_path"])


def _push(what: str, files: list, skills: list):
    _step(
        f"{what}: agent stub config push" if files or skills else "agent stub config push",
        "POST",
        "/config/push",
        {"files": files, "skills": skills},
    )
    print("ok")


def config_files_push(paths: list[str]):
    files = []
    for path in paths:
        target = Path(path)
        try:
            data = target.read_bytes()
        except OSError:
            raise Failure(f"read file: open {target.resolve()}: no such file or directory") from None
        uploaded = _upload(target.name, data, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        files.append({"file_ref": {"id": uploaded["id"], "kind": "tool_file"}, "name": target.name})
    _push("push config files", files, [])


def config_skills_push(folders: list[str]):
    skills = []
    for folder in folders:
        root = Path(folder)
        if not (root / "SKILL.md").is_file():
            raise Failure(f"skill directory {root.resolve()} has no SKILL.md")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as package:
            for path in sorted(p for p in root.rglob("*") if p.is_file()):
                package.write(path, f"{root.name}/{path.relative_to(root).as_posix()}")
        uploaded = _upload(f"skill-archive-{uuid.uuid4().int % 10**10}.zip", buf.getvalue(), "application/zip")
        skills.append({"file_ref": {"id": uploaded["id"], "kind": "tool_file"}, "name": root.name})
    _push("push config skills", [], skills)


def config_delete(kind: str, names: list[str]):
    entries = [{"file_ref": None, "name": name} for name in names]
    try:
        _call("POST", "/config/push", {"files": entries if kind == "file" else [], "skills": entries if kind == "skill" else []})
    except StubError as exc:
        raise Failure(f"agent stub config push failed: {exc}") from exc
    print("ok")


# ------------------------------------------------------------------ connection


def connect(argv: list[str], as_json: bool):
    found = _step("agent stub connection", "POST", "/connections", {"argv": argv, "metadata": {}})
    if as_json:
        _print_json(found)
    else:
        print(found.get("connection_id", ""))


# ------------------------------------------------------------------ command line


def _option(args: list[str], name: str) -> tuple[str | None, list[str]]:
    if name in args:
        at = args.index(name)
        return (args[at + 1] if at + 1 < len(args) else None), args[:at] + args[at + 2 :]
    return None, args


def main(argv: list[str]) -> int:
    try:
        as_json = "--json" in argv
        args = [a for a in argv if a != "--json"]
        to, args = _option(args, "--to")
        head = args[:3]
        if args[:2] == ["file", "upload"] and len(args) == 3:
            file_upload(args[2])
        elif args[:2] == ["file", "download"] and len(args) >= 4:
            file_download(args[2], args[3], to or ".")
        elif args[:2] == ["file", "public-url"] and len(args) == 3:
            file_public_url(args[2])
        elif args[:2] == ["config", "manifest"]:
            config_manifest()
        elif head == ["config", "prompt", "pull"]:
            config_prompt_pull(to)
        elif head == ["config", "prompt", "push"]:
            config_prompt_push(args[3] if len(args) > 3 else None)
        elif head == ["config", "note", "pull"]:
            config_note_pull(to)
        elif head == ["config", "note", "push"]:
            config_note_push(args[3] if len(args) > 3 else None)
        elif head == ["config", "env", "push"]:
            if len(args) != 4:
                raise Failure(f"accepts 1 arg(s), received {len(args) - 3}")
            config_env_push(args[3])
        elif head in (["config", "files", "pull"], ["config", "skills", "pull"]):
            _pull(args[1][:-1], args[3:], to, as_json)
        elif head == ["config", "files", "push"]:
            config_files_push(args[3:])
        elif head == ["config", "skills", "push"]:
            config_skills_push(args[3:])
        elif head in (["config", "files", "delete"], ["config", "skills", "delete"]):
            config_delete(args[1][:-1], args[3:])
        elif args[:1] == ["connect"]:
            connect(args[1:], as_json)
        else:
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
    except Failure as exc:
        print(f"dify-agent: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
