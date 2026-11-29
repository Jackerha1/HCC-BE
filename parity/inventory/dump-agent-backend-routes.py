"""Dump the HTTP routes of the Dify agent backend (FastAPI) as JSON.

Runs INSIDE the `dify-agent-backend` container:
    docker exec -w /app/api docker-agent_backend-1 .venv/bin/python /tmp/dump-agent-backend-routes.py
Metadata only: method, path and the handler's file:line.
"""

import inspect
import json
import sys


def main():
    from dify_agent.server.app import app

    rows = []
    for route in app.routes:
        methods = sorted((getattr(route, "methods", None) or set()) - {"HEAD", "OPTIONS"})
        endpoint = getattr(route, "endpoint", None)
        try:
            path = inspect.getsourcefile(endpoint) or ""
            line = inspect.getsourcelines(endpoint)[1]
        except (OSError, TypeError):
            path, line = "", 0
        marker = "site-packages/"
        path = path.split(marker, 1)[-1]
        for method in methods or ["WS"]:
            rows.append({"method": method, "rule": route.path, "handler": getattr(endpoint, "__qualname__", ""), "file": path, "line": line})
    json.dump(rows, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
