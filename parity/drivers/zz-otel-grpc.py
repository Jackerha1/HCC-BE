"""Flow (zz-otel-grpc): the backend's own OpenTelemetry export over gRPC with an API key, recorded with

  PARITY_ENABLE_OTEL=true PARITY_OTEL_EXPORTER_OTLP_PROTOCOL=grpc PARITY_OTLP_BASE_ENDPOINT=http://host.docker.internal:4317 \\
  PARITY_OTLP_API_KEY=parity-otlp-key PARITY_OTEL_SAMPLING_RATE=1.0 PARITY_OTEL_BATCH_EXPORT_SCHEDULE_DELAY=1000 \\
  PARITY_OTEL_METRIC_EXPORT_INTERVAL=5000 bin/parity sides up

then `bin/parity sides up` again for the defaults. HCC-BE replays it started with the same values (127.0.0.1:4317).
The fake collector answers the trace service only, so the state holds the server spans and the call metadata.
"""

import time

from paritylib import jobs
from paritylib.flowsteps import login_b

ACTIONS = dict(jobs.ACTIONS)
EXPORT_WAIT = 12


def run(c, ctx):
    login_b(c, ctx)
    c.step("requests")
    jobs.traces_reset(c)
    c.get("/console/api/apps", params={"page": 1, "limit": 5})
    c.get("/console/api/workspaces/current/members")
    c.get("/console/api/khong-co", expect=(404,))
    time.sleep(EXPORT_WAIT)
    c.state("otel:exported", otel={"provider": "grpc", "prefix": "/console/api/", "transport": True})
