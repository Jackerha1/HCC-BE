"""mitmproxy addon that records Dify traffic into parity fixtures.

Run (reverse proxy in front of Dify's nginx):
    uv run mitmdump --mode reverse:http://localhost:80 -p 8090 -s recorder/addon.py

Control endpoints answered by the addon itself (never forwarded):
    POST /__parity__/begin  {"flow": "...", "recording": "rec-1", "run_nonce": "..."}
    POST /__parity__/end    -> writes fixtures/<flow>/<recording>.jsonl.gz
Per-request headers (stripped before forwarding):
    X-Parity-Step: <name>   groups requests into named steps of the flow
    X-Parity-Poll: 1        marks a status poll; replay repeats it until the final state matches
    X-Parity-Actor: <name>  a second user in the same flow (own cookie jar at replay), e.g. an invitee
Without an active recording, set PARITY_FLOW (and optionally PARITY_RECORDING) to record a manual
browser session; otherwise traffic passes through unrecorded.

Server-sent events are streamed through to the client while every event is kept in order.
"""

import json
import os
import sys
import time
from pathlib import Path

from mitmproxy import ctx, http

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paritylib import config, fixtures  # noqa: E402
from paritylib.redact import Redactor  # noqa: E402

DROP_REQUEST_HEADERS = {
    "host", "content-length", "connection", "cookie", "user-agent", "accept-encoding", "origin", "referer",
    "cache-control", "pragma", "dnt", "if-none-match", "if-modified-since", "priority", "upgrade-insecure-requests",
}
DROP_RESPONSE_HEADERS = {
    "date", "server", "content-length", "connection", "transfer-encoding", "keep-alive", "vary", "etag",
    "last-modified", "x-accel-buffering", "strict-transport-security",
}


def _headers(items, drop, redactor):
    out = {}
    for name, value in items:
        lower = name.lower()
        if lower in drop or lower.startswith(("sec-", "x-forwarded-", "x-parity-", "access-control-")):
            continue
        if lower == "set-cookie":
            cookie, _, attrs = value.partition(";")
            key, _, val = cookie.partition("=")
            value = f"{key.strip()}={redactor.placeholder(val) if val else ''};{attrs}"
            out.setdefault(lower, []).append(value)
            continue
        out[lower] = redactor.header(lower, value)
    return out


class Recording:
    def __init__(self, flow_name, recording, nonce, target):
        self.flow, self.recording = flow_name, recording
        self.meta = {"type": "meta", "flow": flow_name, "recording": recording, "run_nonce": nonce,
                     "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "target": target, "dify_tag": config.DIFY_TAG}
        self.exchanges = []
        self.next_seq = 1
        self.last_end = None  # when the previous response finished, to record client think time

    def write(self):
        path = fixtures.fixture_path(self.flow, self.recording)
        rows = sorted(self.exchanges, key=lambda e: e["seq"])
        fixtures.write_lines(path, [self.meta, *rows])
        return path, len(rows)


class ParityRecorder:
    def __init__(self):
        self.redactor = Redactor(keep_vault=True)
        self.active = None
        if os.environ.get("PARITY_FLOW"):
            self.active = Recording(os.environ["PARITY_FLOW"], os.environ.get("PARITY_RECORDING", "manual"), "", "manual")

    # -------------------------------------------------------------- control
    def _control(self, flow: http.HTTPFlow):
        action = flow.request.path.split("?")[0].rsplit("/", 1)[-1]
        if action == "begin":
            body = json.loads(flow.request.get_text() or "{}")
            target = f"{flow.request.scheme}://{flow.request.host}:{flow.request.port}"
            self.active = Recording(body["flow"], body.get("recording", "rec-1"), body.get("run_nonce", ""), target)
            payload = {"result": "recording", "flow": body["flow"], "recording": self.active.recording}
        elif action == "end" and self.active:
            path, count = self.active.write()
            payload = {"result": "saved", "path": str(path), "exchanges": count}
            ctx.log.info(f"parity: saved {count} exchanges to {path}")
            self.active = None
        else:
            payload = {"result": "idle"}
        flow.response = http.Response.make(200, json.dumps(payload), {"Content-Type": "application/json"})

    # -------------------------------------------------------------- hooks
    def request(self, flow: http.HTTPFlow):
        if flow.request.path.startswith("/__parity__/"):
            flow.metadata["parity_control"] = True
            self._control(flow)
            return
        if not self.active:
            return
        headers = flow.request.headers
        flow.metadata["parity"] = {
            "recording": self.active,
            "seq": self.active.next_seq,
            "step": headers.get("X-Parity-Step", ""),
            "actor": headers.get("X-Parity-Actor", ""),
            "poll": headers.get("X-Parity-Poll", "") == "1",
            "started": time.time(),
            "gap_ms": round((time.time() - self.active.last_end) * 1000) if self.active.last_end else 0,
        }
        self.active.next_seq += 1
        for name in [n for n in headers.keys() if n.lower().startswith("x-parity-")]:
            del headers[name]

    def responseheaders(self, flow: http.HTTPFlow):
        info = flow.metadata.get("parity")
        if not info or not flow.response:
            return
        if flow.response.headers.get("content-type", "").startswith("text/event-stream"):
            chunks = info["chunks"] = []

            def tee(data: bytes) -> bytes:
                chunks.append(data)
                return data

            flow.response.stream = tee

    def response(self, flow: http.HTTPFlow):
        info = flow.metadata.get("parity")
        if not info or flow.metadata.get("parity_control"):
            return
        req, resp = flow.request, flow.response
        body = b"".join(info["chunks"]) if "chunks" in info else (resp.raw_content and resp.get_content(strict=False)) or b""
        path, _, _ = req.path.partition("?")
        exchange = {
            "type": "exchange",
            "seq": info["seq"],
            "step": info["step"],
            "poll": info["poll"],
            "actor": info["actor"],
            "elapsed_ms": round((time.time() - info["started"]) * 1000),
            "gap_ms": info["gap_ms"],
            "request": {
                "method": req.method,
                "path": self.redactor.text(path),
                "query": [[k, self.redactor.json(v, k)] for k, v in req.query.items(multi=True)],
                "headers": _headers(req.headers.items(multi=True), DROP_REQUEST_HEADERS, self.redactor),
                "body": fixtures.encode_body(req.get_content(strict=False) or b"", req.headers, self.redactor),
            },
            "response": {
                "status": resp.status_code,
                "headers": _headers(resp.headers.items(multi=True), DROP_RESPONSE_HEADERS, self.redactor),
                "body": fixtures.encode_body(body, resp.headers, self.redactor, response=True),
            },
        }
        info["recording"].exchanges.append(exchange)
        info["recording"].last_end = time.time()

    def done(self):
        if self.active and self.active.exchanges:
            path, count = self.active.write()
            ctx.log.info(f"parity: saved {count} exchanges to {path} on shutdown")


addons = [ParityRecorder()]
