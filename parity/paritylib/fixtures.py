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
  {"kind": "lp", "events": [...]}   (response only) length-prefixed frames, the stream format of the
      inner API answering the plugin daemon: per frame 0x0f, 0x00, header length 0x000a (LE),
      data length (4 bytes LE), 6 reserved bytes, then the JSON data

Side records (traffic between the backend and the plugin daemon, see recorder/addon.py):
  {"type": "side", "parent": <seq of the client exchange in flight> | null, "side_seq", "attempt",
   "direction": "api->daemon" | "daemon->api", "request": {...}, "response": {...}}
Action records (a harness step between two requests, e.g. starting the probe plugin):
  {"type": "action", "seq", "step", "name", "args"}
State records (internal state of the target at that point: knowledge tables and Weaviate, see state.py):
  {"type": "state", "seq", "step", "label", "scope": {"datasets": [...]}, "snapshot": {...}}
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
    meta, steps, _sides = read_records(path)
    return meta, [r for r in steps if r.get("type") == "exchange"]


def read_records(path: Path):
    """meta, client exchanges and actions in seq order, side exchanges in side_seq order."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    meta = records[0] if records and records[0].get("type") == "meta" else {}
    steps = sorted((r for r in records if r.get("type") in ("exchange", "action", "state")), key=lambda r: r["seq"])
    sides = sorted((r for r in records if r.get("type") == "side"), key=lambda r: r["side_seq"])
    return meta, steps, sides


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


LP_MAGIC = 0x0F


def parse_length_prefixed(data: bytes):
    """Frames of the length-prefixed stream (see module docstring), or None if data is not one."""
    frames, pos = [], 0
    while pos < len(data):
        if len(data) - pos < 14 or data[pos] != LP_MAGIC or int.from_bytes(data[pos + 2:pos + 4], "little") != 0x0A:
            return None
        length = int.from_bytes(data[pos + 4:pos + 8], "little")
        start = pos + 14
        if start + length > len(data):
            return None
        frames.append(data[start:start + length])
        pos = start + length
    return frames


def encode_length_prefixed(payloads) -> bytes:
    out = bytearray()
    for payload in payloads:
        out += bytes([LP_MAGIC, 0]) + (0x0A).to_bytes(2, "little") + len(payload).to_bytes(4, "little") + bytes(6) + payload
    return bytes(out)


def encode_body(data: bytes, headers, redactor=None, response=False) -> dict:
    ctype = _content_type(headers).lower()
    if not data:
        return {"kind": "empty"}
    if response and data[0] == LP_MAGIC and (frames := parse_length_prefixed(data)) is not None:
        events = []
        for frame in frames:
            try:
                event = json.loads(frame)
            except ValueError:
                event = frame.decode("utf-8", "replace")
            events.append(redactor.json(event) if redactor else event)
        return {"kind": "lp", "events": events}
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
        except ValueError:
            pass
        else:
            value = redactor.json(value) if redactor else value
            if response or not isinstance(value, dict):
                return {"kind": "json", "value": value}
            # Fixtures are written with sorted keys; keep the client's key order for the replay, since
            # validation errors list unexpected fields in the order the client sent them.
            return {"kind": "json", "value": value, "order": json.dumps(value, ensure_ascii=False)}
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
