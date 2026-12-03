"""Flow (zz-otel): the backend's own OpenTelemetry export, recorded with the export on and pointed at the fake HTTP
server:

  PARITY_ENABLE_OTEL=true PARITY_OTLP_BASE_ENDPOINT=http://host.docker.internal:8093/trace/otelbase \\
  PARITY_OTEL_SAMPLING_RATE=1.0 PARITY_OTEL_BATCH_EXPORT_SCHEDULE_DELAY=1000 PARITY_OTEL_METRIC_EXPORT_INTERVAL=5000 \\
  bin/parity sides up
  bin/parity record zz-otel --recording rec-1

then `bin/parity sides up` again for the defaults. HCC-BE replays it started with the same values (ENABLE_OTEL=true,
OTLP_BASE_ENDPOINT=http://127.0.0.1:8093/trace/otelbase, ...).

A few console requests (a list, a member list, a route that does not exist), then what the collector received for
them: the resource, one server span per request, the counted responses and the HTTP metrics (state scope `otel`).
"""

import time

from paritylib import jobs
from paritylib.flowsteps import login_b

ACTIONS = dict(jobs.ACTIONS)
EXPORT_WAIT = 12  # seconds: one span batch (1 s) and two metric exports (5 s) after the last request


def run(c, ctx):
    login_b(c, ctx)
    c.step("requests")
    jobs.traces_reset(c)
    c.get("/console/api/apps", params={"page": 1, "limit": 5})
    c.get("/console/api/workspaces/current/members")
    c.get("/console/api/khong-co", expect=(404,))
    time.sleep(EXPORT_WAIT)
    c.state("otel:exported", otel={"provider": "otelbase", "prefix": "/console/api/"})
