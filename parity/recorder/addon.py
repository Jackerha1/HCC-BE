"""mitmproxy addon that records Dify traffic into parity fixtures.

Run (reverse proxy in front of Dify's nginx; `parity up recorder` builds this command):
    uv run mitmdump --mode reverse:http://localhost:80@8090 -s recorder/addon.py

With side ports (PARITY_SIDES="5012=api->daemon,5011=daemon->api", one extra --mode per port) the
same process also records the traffic between the backend and the plugin daemon, both ways:
  api->daemon   the backend (api and worker) calling PLUGIN_DAEMON_URL
  daemon->api   the plugin daemon calling the backend's inner API (DIFY_INNER_API_URL)
Each side exchange is tied to the client exchange in flight when it started (`parent` = its seq),
so a replay can compare what the target sent to the daemon, and answered it, for the same client
request. Side traffic while no client request is in flight is kept with parent null (background).

Control endpoints answered by the addon itself on the client port (never forwarded):
    POST /__parity__/begin  {"flow": "...", "recording": "rec-1", "run_nonce": "..."}
    POST /__parity__/end    -> writes fixtures/<flow>/<recording>.jsonl.gz
    POST /__parity__/action {"name": "...", "args": {...}}  a harness step the replay repeats
    POST /__parity__/state {"label", "step", "scope", "snapshot"}  internal state the replay compares
    POST /__parity__/capture {"on": true|false}  replay: collect side traffic instead of recording
    POST /__parity__/inflight {"seq": N, "attempt": K} | {"seq": null}
         replay: the client exchange now in flight; clearing it returns its side exchanges
    POST /__parity__/collect {"seq": N, "attempt": K}
         replay: the side exchanges of a background (async) client exchange, which is no longer the
         one in flight once the flow has moved on to the next request
    POST /__parity__/step {"name": "..."}  browser flows: the step label of the requests that follow
Per-request headers (stripped before forwarding):
    X-Parity-Step: <name>   groups requests into named steps of the flow
    X-Parity-Poll: 1        marks a status poll; replay repeats it until the final state matches
    X-Parity-Actor: <name>  a second user in the same flow (own cookie jar at replay), e.g. an invitee
    X-Parity-Async: <name>  sent in the background (a long run the flow acts on while it runs)
    X-Parity-Wait: <name>   sent once the background request <name> has delivered its first event
Without an active recording, set PARITY_FLOW (and optionally PARITY_RECORDING) to record a manual
browser session; otherwise traffic passes through unrecorded.

Server-sent events (and every side response) are streamed through while every chunk is kept.

Browser UI flows (name `web-*`, Phase 10 step 0) keep only the request shapes of the API calls a page
makes (paritylib/webshape.py): method, path, query parameter names, body field names, status. Pages,
scripts and images pass through unrecorded; a browser cannot send X-Parity-Step, so the driver sets the
step label with /__parity__/step.
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mitmproxy import ctx, http

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paritylib import config, fixtures, webshape  # noqa: E402
from paritylib.redact import Redactor  # noqa: E402

DROP_REQUEST_HEADERS = {
    "host", "content-length", "connection", "cookie", "user-agent", "accept-encoding", "origin", "referer",
    "cache-control", "pragma", "dnt", "if-none-match", "if-modified-since", "priority", "upgrade-insecure-requests",
    "traceparent", "tracestate", "baggage",
}
DROP_RESPONSE_HEADERS = {
    "date", "server", "content-length", "connection", "transfer-encoding", "keep-alive", "vary", "etag",
    "last-modified", "x-accel-buffering", "strict-transport-security",
}
SIDE_WAIT = 10.0  # seconds a cleared in-flight exchange waits for its unfinished side exchanges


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


def _side_ports() -> dict[int, str]:
    out = {}
    for item in filter(None, os.environ.get("PARITY_SIDES", "").split(",")):
        port, _, direction = item.partition("=")
        out[int(port)] = direction
    return out


class Recording:
    def __init__(self, flow_name, recording, nonce, target):
        self.flow, self.recording = flow_name, recording
        self.meta = {"type": "meta", "flow": flow_name, "recording": recording, "run_nonce": nonce,
                     "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "target": target, "dify_tag": config.DIFY_TAG}
        self.exchanges = []
        self.sides = []
        self.next_seq = 1
        self.last_end = None  # when the previous response finished, to record client think time
        self.web = flow_name.startswith("web-")  # browser UI flow: request shapes only
        self.step = ""  # step label set by /__parity__/step (browser flows)
        self.t0 = time.time()

    def write(self):
        path = fixtures.fixture_path(self.flow, self.recording)
        rows = sorted(self.exchanges, key=lambda e: e["seq"])
        fixtures.write_lines(path, [self.meta, *rows, *self.sides])
        return path, len(rows)


class ParityRecorder:
    def __init__(self):
        self.redactor = Redactor(keep_vault=True)
        self.active = None
        self.side_ports = _side_ports()
        self.capture = None  # replay: list of side exchanges not yet handed back
        self.inflight = None  # {"seq", "attempt"} of the client exchange in flight
        self.pending: dict[tuple, int] = {}  # (seq, attempt) -> side exchanges started, not finished
        self.next_side = 1
        if os.environ.get("PARITY_FLOW"):
            self.active = Recording(os.environ["PARITY_FLOW"], os.environ.get("PARITY_RECORDING", "manual"), "", "manual")

    def _side(self, flow: http.HTTPFlow) -> str | None:
        return self.side_ports.get(flow.client_conn.sockname[1]) if flow.client_conn.sockname else None

    # -------------------------------------------------------------- control
    async def _control(self, flow: http.HTTPFlow):
        action = flow.request.path.split("?")[0].rsplit("/", 1)[-1]
        body = json.loads(flow.request.get_text() or "{}") if flow.request.method == "POST" else {}
        if action == "begin":
            target = f"{flow.request.scheme}://{flow.request.host}:{flow.request.port}"
            self.active = Recording(body["flow"], body.get("recording", "rec-1"), body.get("run_nonce", ""), target)
            self.active.meta.update(body.get("meta") or {})
            self.next_side = 1
            payload = {"result": "recording", "flow": body["flow"], "recording": self.active.recording}
        elif action == "end" and self.active:
            await self._settle(None)
            path, count = self.active.write()
            payload = {"result": "saved", "path": str(path), "exchanges": count, "sides": len(self.active.sides)}
            ctx.log.info(f"parity: saved {count} exchanges and {len(self.active.sides)} side exchanges to {path}")
            self.active = None
        elif action == "action" and self.active:
            record = {"type": "action", "seq": self.active.next_seq, "step": body.get("step", ""),
                      "name": body["name"], "args": self.redactor.json(body.get("args") or {})}
            self.active.next_seq += 1
            self.active.exchanges.append(record)
            payload = {"result": "action", "seq": record["seq"]}
        elif action == "state" and self.active:
            record = {"type": "state", "seq": self.active.next_seq, "step": body.get("step", ""), "label": body["label"],
                      "scope": self.redactor.json(body.get("scope") or {}), "snapshot": self.redactor.json(body.get("snapshot") or {})}
            self.active.next_seq += 1
            self.active.exchanges.append(record)
            payload = {"result": "state", "seq": record["seq"]}
        elif action == "step" and self.active:
            self.active.step = body.get("name", "")
            payload = {"result": "step", "name": self.active.step}
        elif action == "capture":
            self.capture = [] if body.get("on") else None
            self.inflight = None
            self.next_side = 1
            payload = {"result": "capture", "on": self.capture is not None}
        elif action == "collect":
            key = (body["seq"], body.get("attempt", 1))
            sides = []
            if self.capture is not None:
                await self._settle(key)
                sides = [s for s in self.capture if (s["parent"], s["attempt"]) == key]
                self.capture = [s for s in self.capture if (s["parent"], s["attempt"]) != key]
            payload = {"result": "collected", "sides": sides}
        elif action == "inflight":
            if body.get("seq") is None:
                done = self.inflight
                self.inflight = None
                sides = []
                if done and self.capture is not None:
                    key = (done["seq"], done.get("attempt", 1))
                    await self._settle(key)
                    sides = [s for s in self.capture if (s["parent"], s["attempt"]) == key]
                    self.capture = [s for s in self.capture if (s["parent"], s["attempt"]) != key]
                payload = {"result": "cleared", "sides": sides}
            else:
                self.inflight = {"seq": body["seq"], "attempt": body.get("attempt", 1)}
                payload = {"result": "inflight", **self.inflight}
        else:
            payload = {"result": "idle"}
        flow.response = http.Response.make(200, json.dumps(payload, ensure_ascii=False), {"Content-Type": "application/json"})

    async def _settle(self, key):
        """Wait until the side exchanges of `key` (all when None) have finished."""
        deadline = time.time() + SIDE_WAIT
        while time.time() < deadline and any(n > 0 and (key is None or k == key) for k, n in self.pending.items()):
            await asyncio.sleep(0.05)

    # -------------------------------------------------------------- hooks
    async def request(self, flow: http.HTTPFlow):
        side = self._side(flow)
        if side:
            if not self.active and self.capture is None:
                return
            parent = self.inflight
            key = (parent["seq"], parent.get("attempt", 1)) if parent else (None, 1)
            self.pending[key] = self.pending.get(key, 0) + 1
            flow.metadata["parity_side"] = {"direction": side, "key": key, "started": time.time(), "chunks": []}
            return
        if flow.request.path.startswith("/__parity__/"):
            flow.metadata["parity_control"] = True
            await self._control(flow)
            return
        if not self.active:
            return
        if flow.request.path.startswith("/socket.io/"):
            # Socket.io (realtime collaboration) passes through unrecorded: a socket step of the flow records what each
            # socket sent and received (paritylib/sockets.py).
            return
        if self.active.web and not webshape.is_api(flow.request.path.split("?")[0]):
            return  # a page, script, style or image of the UI itself
        headers = flow.request.headers
        flow.metadata["parity"] = {
            "recording": self.active,
            "seq": self.active.next_seq,
            "step": headers.get("X-Parity-Step", "") or self.active.step,
            "actor": headers.get("X-Parity-Actor", ""),
            "poll": headers.get("X-Parity-Poll", "") == "1",
            "async": headers.get("X-Parity-Async", ""),
            "disconnect": headers.get("X-Parity-Disconnect", "") == "1",
            "wait": headers.get("X-Parity-Wait", ""),
            "started": time.time(),
            "gap_ms": round((time.time() - self.active.last_end) * 1000) if self.active.last_end else 0,
        }
        self.inflight = {"seq": self.active.next_seq, "attempt": 1}
        self.active.next_seq += 1
        for name in [n for n in headers.keys() if n.lower().startswith("x-parity-")]:
            del headers[name]

    def responseheaders(self, flow: http.HTTPFlow):
        info = flow.metadata.get("parity") or flow.metadata.get("parity_side")
        if not flow.response:
            return
        if not info:
            # Outside a recording an event stream still has to pass through as it comes (an MCP
            # client waits for the first event of a stream that never ends).
            if flow.response.headers.get("content-type", "").startswith("text/event-stream"):
                flow.response.stream = True
            return
        if "direction" in info or flow.response.headers.get("content-type", "").startswith("text/event-stream"):
            chunks = info["chunks"] = []

            def tee(data: bytes) -> bytes:
                chunks.append(data)
                return data

            flow.response.stream = tee

    def _message(self, req, resp, body: bytes) -> dict:
        path, _, _ = req.path.partition("?")
        return {
            "request": {
                "method": req.method,
                "path": self.redactor.text(path),
                "query": [[k, self.redactor.json(v, k)] for k, v in req.query.items(multi=True)],
                "headers": _headers(req.headers.items(multi=True), DROP_REQUEST_HEADERS, self.redactor),
                "body": fixtures.encode_body(req.get_content(strict=False) or b"", req.headers, self.redactor),
            },
            "response": {
                "status": resp.status_code if resp else 0,
                "headers": _headers(resp.headers.items(multi=True), DROP_RESPONSE_HEADERS, self.redactor) if resp else {},
                "body": fixtures.encode_body(body, resp.headers, self.redactor, response=True) if resp else {"kind": "empty"},
            },
        }

    def _finish_side(self, flow: http.HTTPFlow, error: str = ""):
        info = flow.metadata.pop("parity_side", None)
        if not info:
            return
        key = info["key"]
        self.pending[key] = max(0, self.pending.get(key, 1) - 1)
        resp = flow.response
        if info["chunks"]:
            body = b"".join(info["chunks"])
        else:
            body = (resp.raw_content and resp.get_content(strict=False)) or b"" if resp else b""
        if self.active and self.active.web and self.capture is None:
            return  # browser flows keep only what the page sends
        record = {"type": "side", "parent": key[0], "attempt": key[1], "side_seq": self.next_side, "direction": info["direction"],
                  "elapsed_ms": round((time.time() - info["started"]) * 1000), **self._message(flow.request, resp, body)}
        if error:
            record["error"] = error
        self.next_side += 1
        if self.capture is not None:
            self.capture.append(record)
        elif self.active:
            self.active.sides.append(record)

    def response(self, flow: http.HTTPFlow):
        if "parity_side" in flow.metadata:
            self._finish_side(flow)
            return
        info = flow.metadata.get("parity")
        if not info or flow.metadata.get("parity_control"):
            return
        self._finish_exchange(flow, info)

    def _finish_exchange(self, flow: http.HTTPFlow, info: dict):
        resp = flow.response
        if info["recording"].web:
            req = flow.request
            info["recording"].exchanges.append(webshape.request_record(
                info["seq"], info["step"], req.method, self.redactor.text(req.path.partition("?")[0]),
                req.query.keys(), req.get_content(strict=False) or b"", req.headers.get("content-type", ""),
                resp.status_code if resp else 0, round((info["started"] - info["recording"].t0) * 1000),
                round((time.time() - info["started"]) * 1000)))
            if self.inflight and self.inflight["seq"] == info["seq"]:
                self.inflight = None
            return
        body = b"".join(info["chunks"]) if "chunks" in info else (resp.raw_content and resp.get_content(strict=False)) or b""
        exchange = {
            "type": "exchange",
            "seq": info["seq"],
            "step": info["step"],
            "poll": info["poll"],
            "actor": info["actor"],
            **({"async": info["async"]} if info["async"] else {}),
            **({"wait": info["wait"]} if info["wait"] else {}),
            **({"disconnect": True} if info.get("disconnect") else {}),
            "elapsed_ms": round((time.time() - info["started"]) * 1000),
            "gap_ms": info["gap_ms"],
            **self._message(flow.request, resp, body),
        }
        info["recording"].exchanges.append(exchange)
        info["recording"].last_end = time.time()
        if self.inflight and self.inflight["seq"] == info["seq"]:
            self.inflight = None

    def error(self, flow: http.HTTPFlow):
        if "parity_side" in flow.metadata:
            self._finish_side(flow, error=str(flow.error))
            return
        info = flow.metadata.get("parity")
        if info and info.get("disconnect") and flow.response is not None:
            self._finish_exchange(flow, info)  # the client closed the stream on purpose: keep what it received
            return
        if info and self.inflight and self.inflight["seq"] == info["seq"]:
            self.inflight = None

    def done(self):
        if self.active and self.active.exchanges:
            path, count = self.active.write()
            ctx.log.info(f"parity: saved {count} exchanges to {path} on shutdown")


addons = [ParityRecorder()]
