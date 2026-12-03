"""Flow (zz): the community telemetry heartbeat (`community_telemetry.send_heartbeat`) with the instance's setup row
seeded, its events sent to the fake HTTP server (TELEMETRY_ENDPOINT, TELEMETRY_FALLBACK_ENDPOINT).

  install    no install report yet and an old heartbeat: an "install" event, then a "heartbeat"
  same day   run again: nothing (the heartbeat is daily, by UTC date)
  next day   the last heartbeat on the previous UTC day: a "heartbeat"
  opt-outs   DISABLE_TELEMETRY, DO_NOT_TRACK, CI: nothing, whatever the stamps say
  fallback   the first endpoint cannot be reached: the event goes to the fallback endpoint
  timeout    the first endpoint answers after 3 seconds: with TELEMETRY_TIMEOUT_SECONDS=1 and =6

The setup row is left with fresh stamps, as a deployment that reported today.
"""

from paritylib import jobs

ACTIONS = dict(jobs.ACTIONS)
F = "http://host.docker.internal:8093/trace"
ENDPOINTS = {"TELEMETRY_ENDPOINT": f"{F}/telemetry", "TELEMETRY_FALLBACK_ENDPOINT": f"{F}/telemetry-fallback"}
SCOPE = ["telemetry", "telemetry-fallback", "telemetry-slow"]
OLD = "update dify_setups set last_heartbeat_at = now() - interval '2 days'"


def heartbeat(c, label: str, env: dict | None = None):
    jobs.traces_reset(c)
    jobs.job(c, "community_telemetry.send_heartbeat", env={**ENDPOINTS, **(env or {})})
    c.state(label, traces=SCOPE)


def run(c, ctx):
    c.step("install")
    jobs.sql(c, "update dify_setups set install_reported_at = NULL, last_heartbeat_at = now() - interval '2 days'")
    heartbeat(c, "install:sent")

    c.step("same-day")
    heartbeat(c, "same-day:sent")

    c.step("next-day")
    jobs.sql(c, "update dify_setups set last_heartbeat_at = date_trunc('day', now() at time zone 'utc') - interval '1 minute'")
    heartbeat(c, "next-day:sent")

    c.step("opt-outs")
    for name, value in (("DISABLE_TELEMETRY", "true"), ("DO_NOT_TRACK", "1"), ("CI", "true")):
        jobs.sql(c, OLD)
        heartbeat(c, f"opt-out:{name}", {name: value})

    c.step("fallback")
    jobs.sql(c, OLD)
    heartbeat(c, "fallback:sent", {"TELEMETRY_ENDPOINT": "http://host.docker.internal:9/v1/events"})

    c.step("timeout")
    for seconds in ("1", "6"):
        jobs.sql(c, OLD)
        heartbeat(c, f"timeout:{seconds}", {"TELEMETRY_ENDPOINT": f"{F}/telemetry-slow", "TELEMETRY_TIMEOUT_SECONDS": seconds})
