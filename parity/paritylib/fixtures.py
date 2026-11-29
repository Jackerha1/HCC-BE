"""Fixture files: one gzip JSON-lines file per recording.

Layout: fixtures/<flow>/<recording>.jsonl.gz
  line 1   {"type": "meta", "flow", "recording", "started_at", "target", "dify_tag", "run_nonce"}
  line 2.. {"type": "exchange", "seq", "step", "poll", "request": {...}, "response": {...}}
Uploaded files are stored once under fixtures/blobs/<sha256>.gz (up to BLOB_LIMIT bytes); bigger
uploads keep only their digest and must be supplied again at replay time (see README).

Body encoding (request and response):
  {"kind": "empty"} | {"kind": "json", "value": ...} | {"kind": "text", "value": "..."}
  {"kind": "form", "value": [[k, v], ...]}
  {"kind": "multipart", "parts": [{"name", "filename", "content_type", "value" | "blob"}]}
  {"kind": "sse", "events": [{"event", "data", "id"}]}     (response only; data parsed as JSON when possible)
  {"kind": "binary", "blob", "size", "content_type"}
  {"kind": "zip", "blob", "size", "entries": [{"name", "text" | "blob", "size"}]}   (response only, e.g. .ifpkg)
"""

import gzip
import hashlib
import io
import json
import zipfile
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from urllib.parse import parse_qsl

from . import config

BLOB_LIMIT = 2 * 1024 * 1024


def put_blob(data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    path = config.BLOBS / f"{digest}.gz"
    if len(data) <= BLOB_LIMIT and not path.exists():
        config.BLOBS.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(data))
    return digest


def get_blob(digest: str) -> bytes:
    path = config.BLOBS / f"{digest}.gz"
    if not path.exists():
        raise FileNotFoundError(f"blob {digest} is not stored; supply the original upload (see README)")
    return gzip.decompress(path.read_bytes())


def fixture_path(flow: str, recording: str) -> Path:
    return config.FIXTURES / flow / f"{recording}.jsonl.gz"


def write_lines(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def read_fixture(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    meta = records[0] if records and records[0].get("type") == "meta" else {}
    return meta, [r for r in records if r.get("type") == "exchange"]


def list_recordings(flow: str):
    folder = config.FIXTURES / flow
    return sorted(folder.glob("*.jsonl.gz")) if folder.exists() else []


# ------------------------------------------------------------------ body codec


def _content_type(headers) -> str:
    for key, value in headers.items():
        if key.lower() == "content-type":
            return value
    return ""


def parse_sse(text: str):
    events, current = [], {}
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line:
            if current:
                events.append(current)
                current = {}
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "data":
            current["data"] = current["data"] + "\n" + value if "data" in current else value
        elif field in ("event", "id", "retry"):
            current[field] = value
    if current:
        events.append(current)
    for event in events:
        try:
            event["data"] = json.loads(event.get("data", ""))
        except (TypeError, ValueError):
            pass
    return events


def encode_body(data: bytes, headers, redactor=None, response=False) -> dict:
    ctype = _content_type(headers).lower()
    if not data:
        return {"kind": "empty"}
    if response and ctype.startswith("text/event-stream"):
        events = parse_sse(data.decode("utf-8", "replace"))
        if redactor:
            events = [redactor.json(e) for e in events]
        return {"kind": "sse", "events": events}
    if response and ctype.startswith(("application/zip", "application/x-zip")):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            archive = None
        if archive is not None:
            entries = []
            for info in archive.infolist():
                raw = archive.read(info)
                try:
                    text = raw.decode("utf-8")
                    entries.append({"name": info.filename, "size": info.file_size, "text": redactor.text(text) if redactor else text})
                except UnicodeDecodeError:
                    entries.append({"name": info.filename, "size": info.file_size, "blob": put_blob(raw)})
            # Entry timestamps inside the archive change on every export, so compare entries, not bytes.
            return {"kind": "zip", "blob": put_blob(data), "size": len(data), "entries": entries}
    if "json" in ctype:
        try:
            value = json.loads(data)
            return {"kind": "json", "value": redactor.json(value) if redactor else value}
        except ValueError:
            pass
    if ctype.startswith("application/x-www-form-urlencoded"):
        pairs = parse_qsl(data.decode("utf-8", "replace"), keep_blank_values=True)
        if redactor:
            pairs = [[k, redactor.json(v, k)] for k, v in pairs]
        return {"kind": "form", "value": [list(p) for p in pairs]}
    if ctype.startswith("multipart/form-data"):
        msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + data)
        parts = []
        for part in msg.iter_parts():
            payload = part.get_payload(decode=True) or b""
            entry = {"name": part.get_param("name", header="content-disposition"),
                     "filename": part.get_filename(), "content_type": part.get_content_type()}
            if entry["filename"]:
                entry["blob"], entry["size"] = put_blob(payload), len(payload)
            else:
                text = payload.decode("utf-8", "replace")
                entry["value"] = redactor.json(text, entry["name"] or "") if redactor else text
            parts.append(entry)
        return {"kind": "multipart", "parts": parts}
    if ctype.startswith("text/") or "yaml" in ctype or "xml" in ctype or "javascript" in ctype:
        text = data.decode("utf-8", "replace")
        return {"kind": "text", "value": redactor.text(text) if redactor else text}
    return {"kind": "binary", "blob": put_blob(data), "size": len(data), "content_type": ctype}
