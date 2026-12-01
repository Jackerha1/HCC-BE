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
if task is None:
    print("@@PARITY@@" + json.dumps({"state": "UNKNOWN", "error": "no task named " + name}))
    sys.exit(0)
result = task.apply(args=args, kwargs=kwargs)
error = None
if result.failed():
    error = "%s: %s" % (type(result.result).__name__, result.result)
print("@@PARITY@@" + json.dumps({"state": result.state, "error": error}))
'''


class JobError(RuntimeError):
    pass


def _profile(runner) -> str:
    return getattr(runner, "state_profile", None) or os.environ.get("PARITY_STATE_PROFILE", "dify")


def run(profile: str, name: str, args=(), kwargs=None, env=None, timeout: float = 900) -> dict:
    payload = [name, json.dumps(list(args)), json.dumps(kwargs or {}), profile]
    extra = {str(k): str(v) for k, v in (env or {}).items()}
    if profile == "dify":
        cmd = ["docker", "exec", "-i"]
        for key, value in extra.items():
            cmd += ["-e", f"{key}={value}"]
        cmd += [DIFY_WORKER, DIFY_PYTHON, "-", *payload]
        proc = subprocess.run(cmd, input=RUNNER, text=True, capture_output=True, timeout=timeout)
    else:
        environment = {**os.environ, "HCC_ENV_FILE": "local-dev.vars", "DJANGO_SETTINGS_MODULE": "config.settings", **extra}
        environment.pop("VIRTUAL_ENV", None)
        cmd = ["uv", "run", "--project", str(BACKEND), "python", "-", *payload]
        proc = subprocess.run(cmd, input=RUNNER, text=True, capture_output=True, timeout=timeout, cwd=BACKEND, env=environment)
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@PARITY@@")]
    if not marker:
        raise JobError(f"{name} on {profile}: no result (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-800:]}")
    result = json.loads(marker[-1][len("@@PARITY@@"):])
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


def sql_action(args: dict, runner=None) -> None:
    state_mod.execute(_profile(runner), args["statement"])


def mail_reset_action(args: dict, runner=None) -> None:
    state_mod.reset_mail()


ACTIONS = {"job": job_action, "sql": sql_action, "mail-reset": mail_reset_action}


# ------------------------------------------------------------------ driver helpers


def job(c, name: str, args=(), kwargs=None, env=None) -> dict:
    """Run a task by name on the recorded target and record the step (the state check follows)."""
    payload = {"name": name, "args": list(args), "kwargs": kwargs or {}, "env": env or {}}
    result = run(_profile(None), name, payload["args"], payload["kwargs"], payload["env"])
    c.action("job", {**payload, "expect": result["state"]})
    return result


def sql(c, statement: str):
    c.action("sql", {"statement": statement})
    sql_action({"statement": statement})


def mail_reset(c):
    c.action("mail-reset", {})
    mail_reset_action({})
