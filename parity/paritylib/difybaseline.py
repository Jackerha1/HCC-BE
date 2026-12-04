"""Save and restore a data baseline of the running Dify (Phase 10 step 0: browser UI recordings).

A UI flow changes Dify's data (it creates apps, uploads files, installs plugins), and the next recording
must start from the same data, or its request sequence differs (Phase 9 had to re-record 5 flows after
Dify's data drifted). `save` keeps:
  - a `pg_dump -Fc` of each Dify database (dify, dify_plugin) in the backup folder, the durable copy;
  - a template copy of each database inside Dify's Postgres (`<db>__<name>`), which restores in seconds;
  - copies of the Weaviate data, the api file storage and the plugin daemon storage (APFS clones);
  - tar files of the agent sandbox volumes.
`restore` stops every Dify container that writes data, recreates the databases from the templates (from
the dumps when a template is missing), puts the folders and volumes back, empties Redis (caches, rate
limits, sessions, queues) and starts the containers again.

`restore --empty` instead starts Dify on an empty `dify` database (the api container migrates it on
start): the state of a new installation, for the first-time setup flow.
"""

import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from . import config
from .state import _redis_password

DIFY_DOCKER = config.ROOT.parents[1] / "dify" / "docker"
BACKUPS = config.ROOT.parents[1] / "backups"  # HCC/backups
PG = "docker-db_postgres-1"
REDIS = "docker-redis-1"
DATABASES = ["dify", "dify_plugin"]
# Containers that write Dify data, stopped while the data is copied (in this order; started in reverse).
WRITERS = ["docker-web-1", "docker-nginx-1", "docker-worker_beat-1", "docker-worker-1", "docker-api_websocket-1",
           "docker-api-1", "docker-agent_backend-1", "docker-local_sandbox-1", "docker-plugin_daemon-1", "docker-weaviate-1"]
FOLDERS = {"weaviate": "volumes/weaviate", "storage": "volumes/app/storage", "plugin_daemon": "volumes/plugin_daemon"}
VOLUMES = ["docker_dify_agent_local_sandbox_workspace", "docker_dify_agent_local_sandbox_home"]


def _run(*cmd, check=True, **kw) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=check, **kw).stdout


def _psql(sql: str, database: str = "postgres") -> str:
    return _run("docker", "exec", PG, "psql", "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1", "-At", "-c", sql)


def backup_dir(name: str) -> Path:
    return BACKUPS / f"dify-baseline-{name}"


def _template(db: str, name: str) -> str:
    return f"{db}__{name.replace('-', '_')}"


def _stop():
    running = set(_run("docker", "ps", "--format", "{{.Names}}").split())
    stop = [c for c in WRITERS if c in running]
    if stop:  # none after an interrupted restore
        _run("docker", "stop", *stop)


def _start():
    _run("docker", "start", *reversed(WRITERS))
    wait_ready()


def wait_ready(timeout: float = 300):
    """api healthy, the console answering through nginx, the plugin daemon listening."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        health = _run("docker", "inspect", "docker-api-1", "--format", "{{.State.Health.Status}}", check=False).strip()
        if health == "healthy":
            try:
                if httpx.get("http://localhost/console/api/setup", timeout=5).status_code == 200 and \
                        httpx.get("http://localhost/apps", timeout=10).status_code in (200, 307, 308):
                    break
            except httpx.HTTPError:
                pass
        time.sleep(2)
    else:
        raise RuntimeError("Dify did not become ready after the baseline restore")
    # every installed plugin's runtime started (the model and tool lists come from the plugins)
    wanted = set(_psql("SELECT DISTINCT split_part(plugin_unique_identifier, '@', 1) FROM plugin_installations",
                       "dify_plugin").split())
    since = _run("docker", "inspect", "docker-plugin_daemon-1", "--format", "{{.State.StartedAt}}").strip()
    while time.time() < deadline:
        logs = subprocess.run(["docker", "logs", "--since", since, "docker-plugin_daemon-1"], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True).stdout
        ready = {line.split("plugin=", 1)[1].split("@")[0].split()[0] for line in logs.splitlines()
                 if "local runtime ready" in line and "plugin=" in line}
        if wanted <= ready:
            break
        time.sleep(1)
    else:
        raise RuntimeError(f"plugin runtimes not ready: {sorted(wanted - ready)}")
    time.sleep(2)


def _flush_redis():
    auth = _redis_password(REDIS)
    extra = ["-e", f"REDISCLI_AUTH={auth}"] if auth else []
    out = _run("docker", "exec", *extra, REDIS, "sh", "-c", 'redis-cli ${REDIS_PASSWORD:+-a "$REDIS_PASSWORD"} --no-auth-warning FLUSHALL')
    if "OK" not in out:
        raise RuntimeError(f"Redis FLUSHALL failed: {out.strip()[:200]}")


def save(name: str):
    target = backup_dir(name)
    target.mkdir(parents=True, exist_ok=True)
    print(f"saving the Dify baseline '{name}' to {target}", flush=True)
    _stop()
    try:
        for db in DATABASES:
            tmpl = _template(db, name)
            _psql(f'DROP DATABASE IF EXISTS "{tmpl}"')
            _psql(f'CREATE DATABASE "{tmpl}" TEMPLATE "{db}"')
            with open(target / f"{db}.dump", "wb") as fh:
                subprocess.run(["docker", "exec", PG, "pg_dump", "-U", "postgres", "-Fc", db], stdout=fh, check=True)
        for label, rel in FOLDERS.items():
            dest = target / label
            if dest.exists():
                shutil.rmtree(dest)
            _run("cp", "-cR", str(DIFY_DOCKER / rel), str(dest))
        for volume in VOLUMES:
            _run("docker", "run", "--rm", "-v", f"{volume}:/v", "-v", f"{target}:/b", "busybox:latest",
                 "tar", "-cf", f"/b/{volume}.tar", "-C", "/v", ".")
        (target / "baseline.json").write_text(json.dumps({
            "name": name, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "databases": DATABASES,
            "folders": FOLDERS, "volumes": VOLUMES, "dify_tag": config.DIFY_TAG}, indent=2))
    finally:
        _start()
    print("saved", flush=True)


def restore(name: str, empty: bool = False):
    source = backup_dir(name)
    if not empty and not (source / "baseline.json").exists():
        raise SystemExit(f"no baseline '{name}' at {source}; run `parity baseline save {name}` first")
    started = time.time()
    _stop()
    try:
        existing = set(_psql("SELECT datname FROM pg_database").split())
        for db in DATABASES if not empty else ["dify"]:
            _psql(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            tmpl = _template(db, name)
            if empty:
                _psql(f'CREATE DATABASE "{db}"')
            elif tmpl in existing:
                _psql(f'CREATE DATABASE "{db}" TEMPLATE "{tmpl}"')
            else:
                _psql(f'CREATE DATABASE "{db}"')
                with open(source / f"{db}.dump", "rb") as fh:
                    subprocess.run(["docker", "exec", "-i", PG, "pg_restore", "-U", "postgres", "-d", db, "--no-owner"],
                                   stdin=fh, check=True, capture_output=True)
        _flush_redis()
        if not empty:
            for label, rel in FOLDERS.items():
                _run("rsync", "-a", "--delete", f"{source / label}/", f"{DIFY_DOCKER / rel}/")
            for volume in VOLUMES:
                _run("docker", "run", "--rm", "-v", f"{volume}:/v", "-v", f"{source}:/b", "busybox:latest",
                     "sh", "-c", f"find /v -mindepth 1 -delete && tar -xf /b/{volume}.tar -C /v")
    finally:
        _start()
    print(f"restored Dify baseline '{'empty' if empty else name}' in {time.time() - started:.0f} s", flush=True)
