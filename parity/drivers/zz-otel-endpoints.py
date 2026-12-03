"""Flow (zz-otel-endpoints): the backend's own OpenTelemetry export over HTTP to its own trace and metric endpoints with
an API key, and two console switches, recorded with

  PARITY_ENABLE_OTEL=true PARITY_OTEL_SAMPLING_RATE=1.0 PARITY_OTEL_BATCH_EXPORT_SCHEDULE_DELAY=1000 \\
  PARITY_OTEL_METRIC_EXPORT_INTERVAL=5000 PARITY_OTLP_API_KEY=parity-otlp-key \\
  PARITY_OTLP_TRACE_ENDPOINT=http://host.docker.internal:8093/trace/otelown/t/traces \\
  PARITY_OTLP_METRIC_ENDPOINT=http://host.docker.internal:8093/trace/otelown/m/metrics \\
  PARITY_CAN_REPLACE_LOGO=true PARITY_WEBAPP_PUBLIC_ACCESS_ENABLED=false bin/parity sides up

(OTLP_BASE_ENDPOINT stays at its default, where nothing listens), then `bin/parity sides up` again for the defaults.
HCC-BE replays it started with the same values (endpoints on 127.0.0.1:8093).

The console's feature lists (where the switches show), a few console requests, then what the collector received: the
resource, the server spans, the HTTP metrics, the paths the exports went to and their authorization (state scope `otel`).
Before them, what CAN_REPLACE_LOGO opens: the workspace's custom config, a web app logo upload, the brand switch, and the
web app's site as a visitor sees it.
"""

import time

from paritylib import jobs
from paritylib.flowsteps import login_b


def _pause(args: dict, runner=None) -> None:
    time.sleep(float(args.get("seconds") or 0))


ACTIONS = {**jobs.ACTIONS, "pause": _pause}
EXPORT_WAIT = 12  # seconds: one span batch (1 s) and two metric exports (5 s) after the last request


def run(c, ctx):
    c.step("public")
    c.get("/console/api/system-features")
    c.get("/api/system-features")
    login_b(c, ctx)
    c.step("features")
    c.get("/console/api/features")
    c.get("/console/api/system-features")
    # before the measured requests: the counted responses are a running total of the process, so every run must reach
    # the same routes before the snapshot; the pause lets these spans leave before the collector is reset
    logo(c)
    c.action("pause", {"seconds": 4})  # recorded, so the replay waits as well
    _pause({"seconds": 4})
    c.step("requests")
    jobs.traces_reset(c)
    c.get("/console/api/apps", params={"page": 1, "limit": 5})
    c.get("/console/api/workspaces/current/members")
    c.get("/console/api/khong-co", expect=(404,))
    time.sleep(EXPORT_WAIT)
    c.state("otel:exported", otel={"provider": "otelown", "prefix": "/console/api/", "transport": True})


def _png() -> bytes:
    """A small red PNG built in code (as flow e)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 4 for _ in range(4))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def logo(c):
    c.step("logo")
    W = "/console/api/workspaces/custom-config"
    workspace = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    c.get(W)
    c.post(f"{W}/webapp-logo/upload", files={"file": ("logo.png", _png(), "image/png")}, expect=None)
    c.get(f"/files/workspaces/{workspace}/webapp-logo", expect=None)
    c.post(W, json={"remove_webapp_brand": True}, expect=None)
    c.get(W)
    app = next(a for a in c.get("/console/api/apps", params={"page": 1, "limit": 30}).json()["data"] if a["name"] == "Parity B app")
    code = c.get(f"/console/api/apps/{app['id']}").json()["site"]["code"]
    visitor = c.as_actor("visitor")
    passport = visitor.get("/api/passport", headers={"X-App-Code": code}, expect=(200, 401, 403, 404))
    if passport.status_code == 200:
        visitor.get("/api/site", headers={"X-App-Code": code, "X-App-Passport": passport.json()["access_token"]})
    c.post(W, json={"remove_webapp_brand": False}, expect=None)
    c.get(W)
