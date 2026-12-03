"""The "run a job" step of the harness: call a Celery task (or the task behind a beat entry) by name on
the target, synchronously, then let a state snapshot show what it changed.

A flow driver records the step with `job(c, name, args=..., kwargs=..., env=...)`; replay runs the
same task by name on its target (ids in the arguments are translated like request values) and the
`state` record that follows compares the internal data. Both backends register their tasks under the
same names (Dify's task names are the contract HCC-BE keeps), so the step needs no per-task code.

How a task runs, per state profile:
  dify  `docker exec docker-worker-1` runs Dify's own Celery app in a fresh Python process and calls
        task.apply(): the task body runs in that process, with the worker's configuration; `env`
        adds variables for that process only (a retention switch, a shorter period).
  hcc   `uv run python` in HCC-BE with the dev settings (HCC_ENV_FILE=local-dev.vars) does the same
        with HCC-BE's Celery app.
Tasks the job enqueues itself (`.delay()`) go to the running worker as usual; the snapshot after the
job waits until the data stops changing.

`sql(c, statement)` records a SQL statement that prepares data for a job on both sides (for example
moving `created_at` back so a retention job sees old rows). It runs as the database owner.
"""

import json
import os
import subprocess

from . import state as state_mod
from .config import ROOT

BACKEND = ROOT.parent  # HCC-BE
DIFY_WORKER = "docker-worker-1"
DIFY_PYTHON = "/app/api/.venv/bin/python"

RUNNER = r'''
import json, os, sys
name, args, kwargs = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
if sys.argv[4] == "dify":
    sys.path.insert(0, "/app/api")
    os.chdir("/app/api")
    from celery_entrypoint import celery as app
else:
    import django
    django.setup()
    from config.celery import app
app.loader.import_default_modules()
task = app.tasks.get(name)
if task is None and "." in name:
    # Modules only a producer imports (a beat job behind its switch, a task the API enqueues by import) are not
    # among the worker's default modules: import the module the name points to, as the producer would.
    import importlib
    try:
        importlib.import_module(name.rsplit(".", 1)[0])
    except ImportError:
        pass
    task = app.tasks.get(name)
if task is None and "." in name:
    # a task whose name is not its module's: community_telemetry.send_heartbeat lives in tasks.community_telemetry_task
    try:
        importlib.import_module("tasks." + name.split(".", 1)[0] + "_task")
    except ImportError:
        pass
    task = app.tasks.get(name)
if task is None:
    print("@@PARITY@@" + json.dumps({"state": "UNKNOWN", "error": "no task named " + name}))
    sys.exit(0)
result = task.apply(args=args, kwargs=kwargs)
error = None
if result.failed():
    error = "%s: %s" % (type(result.result).__name__, result.result)
print("@@PARITY@@" + json.dumps({"state": result.state, "error": error}))
'''


BEAT_RUNNER = r'''
import json, os, sys
if sys.argv[1] == "dify":
    sys.path.insert(0, "/app/api")
    os.chdir("/app/api")
    from celery_entrypoint import celery as app
else:
    import django
    django.setup()
    from config.celery import app
out = {}
for name, entry in (app.conf.beat_schedule or {}).items():
    out[name] = {"task": entry.get("task"), "schedule": str(entry.get("schedule"))}
print("@@PARITY@@" + json.dumps(out, sort_keys=True))
'''


class JobError(RuntimeError):
    pass


def _profile(runner) -> str:
    return getattr(runner, "state_profile", None) or os.environ.get("PARITY_STATE_PROFILE", "dify")


def _python(profile: str, script: str, payload: list[str], env=None, timeout: float = 900) -> dict:
    """Run a script in the target's backend process environment and return its @@PARITY@@ result."""
    extra = {str(k): str(v) for k, v in (env or {}).items()}
    if profile == "dify":
        cmd = ["docker", "exec", "-i"]
        for key, value in extra.items():
            cmd += ["-e", f"{key}={value}"]
        cmd += [DIFY_WORKER, DIFY_PYTHON, "-", *payload]
        proc = subprocess.run(cmd, input=script, text=True, capture_output=True, timeout=timeout)
    else:
        environment = {**os.environ, "HCC_ENV_FILE": "local-dev.vars", "DJANGO_SETTINGS_MODULE": "config.settings", **extra}
        environment.pop("VIRTUAL_ENV", None)
        cmd = ["uv", "run", "--project", str(BACKEND), "python", "-", *payload]
        proc = subprocess.run(cmd, input=script, text=True, capture_output=True, timeout=timeout, cwd=BACKEND, env=environment)
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@PARITY@@")]
    if not marker:
        raise JobError(f"{payload[:1]} on {profile}: no result (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-800:]}")
    return json.loads(marker[-1][len("@@PARITY@@"):])


def beat_schedule(profile: str, env=None) -> dict:
    """The periodic jobs the target's Celery app schedules with the given switches: entry name -> task and schedule."""
    return _python(profile, BEAT_RUNNER, [profile], env)


def run(profile: str, name: str, args=(), kwargs=None, env=None, timeout: float = 900) -> dict:
    payload = [name, json.dumps(list(args)), json.dumps(kwargs or {}), profile]
    result = _python(profile, RUNNER, payload, env, timeout)
    if result["state"] == "UNKNOWN":
        raise JobError(f"{name} on {profile}: {result['error']}")
    return result


def job_action(args: dict, runner=None) -> dict:
    """Action `job`: {"name", "args", "kwargs", "env", "expect"}; `expect` is the task state the
    recording saw (SUCCESS or FAILURE), so a replay that fails where Dify succeeded is reported."""
    result = run(_profile(runner), args["name"], args.get("args") or [], args.get("kwargs") or {}, args.get("env") or {})
    if args.get("expect") and result["state"] != args["expect"]:
        raise JobError(f"{args['name']}: state {result['state']} ({result.get('error')}), recorded {args['expect']}")
    return result


def beat_action(args: dict, runner=None) -> dict:
    """Action `beat`: {"env", "expect"}; the target's beat schedule with those switches must name the same
    entries, tasks and schedules as the recording saw."""
    got = beat_schedule(_profile(runner), args.get("env") or {})
    expect = args.get("expect") or {}
    if got != expect:
        lines = []
        for key in sorted(set(got) | set(expect)):
            if got.get(key) != expect.get(key):
                lines.append(f"{key}: recorded {expect.get(key)}, target {got.get(key)}")
        raise JobError("beat schedule differs: " + "; ".join(lines))
    return got


def sql_action(args: dict, runner=None) -> None:
    state_mod.execute(_profile(runner), args["statement"])


def kv_reset_action(args: dict, runner=None) -> None:
    state_mod.clear_keys(_profile(runner), args["patterns"])


def mail_reset_action(args: dict, runner=None) -> None:
    state_mod.reset_mail()


def traces_reset_action(args: dict, runner=None) -> None:
    state_mod.reset_traces()


ACTIONS = {"job": job_action, "sql": sql_action, "mail-reset": mail_reset_action, "beat": beat_action,
           "traces-reset": traces_reset_action, "kv-reset": kv_reset_action}


# ------------------------------------------------------------------ driver helpers


def job(c, name: str, args=(), kwargs=None, env=None) -> dict:
    """Run a task by name on the recorded target and record the step (the state check follows)."""
    payload = {"name": name, "args": list(args), "kwargs": kwargs or {}, "env": env or {}}
    result = run(_profile(None), name, payload["args"], payload["kwargs"], payload["env"])
    c.action("job", {**payload, "expect": result["state"]})
    return result


def beat(c, env=None) -> dict:
    """Record the target's beat schedule with the given switches (the replay compares its own)."""
    got = beat_schedule(_profile(None), env or {})
    c.action("beat", {"env": env or {}, "expect": got})
    return got


def sql(c, statement: str):
    c.action("sql", {"statement": statement})
    sql_action({"statement": statement})


def kv_reset(c, patterns: list[str]):
    """Clear Redis keys (by pattern, any prefix) on the recorded target and record the step."""
    c.action("kv-reset", {"patterns": patterns})
    kv_reset_action({"patterns": patterns})


def mail_reset(c):
    c.action("mail-reset", {})
    mail_reset_action({})


def traces_reset(c):
    c.action("traces-reset", {})
    traces_reset_action({})
