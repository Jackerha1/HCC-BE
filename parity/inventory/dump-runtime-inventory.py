"""Dump contract metadata from a running Dify API process.

Runs INSIDE the `dify-api` container (stdlib + the Dify app only):
    docker exec -w /app/api -e PYTHONPATH=/app/api docker-api-1 \
        .venv/bin/python /tmp/dump-runtime-inventory.py > runtime.json

Output is metadata only: HTTP method, URL rule, handler location (file:line),
socket.io event names, Celery task names and settings field names with their
declared defaults. No function bodies and no live configuration values.
"""

import inspect
import json
import sys

API_ROOT = "/app/api/"


def _relpath(path: str) -> str:
    return path.replace(API_ROOT, "") if path else ""


def _inner_callables(func):
    wrapped = getattr(func, "__wrapped__", None)
    if wrapped is not None:
        yield wrapped
    for cell in getattr(func, "__closure__", None) or ():
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if callable(value):
            yield value


def _origin(view, endpoint):
    """Return the controller object behind a Flask view (class or function).

    Function views are often wrapped by decorators (auth, rate limit, fastopenapi);
    walk __wrapped__ and closures until the function named after the endpoint shows up.
    """
    cls = getattr(view, "view_class", None)
    if cls is not None:
        return cls
    wanted = endpoint.rsplit(".", 1)[-1]
    best, seen, queue = None, set(), [view]
    while queue:
        func = queue.pop(0)
        if id(func) in seen:
            continue
        seen.add(id(func))
        # functools.wraps copies __name__ onto every wrapper; the deepest match is the real one.
        if getattr(func, "__name__", "") == wanted and (getattr(func, "__module__", "") or "").startswith("controllers"):
            best = func
        queue.extend(_inner_callables(func))
    return best or inspect.unwrap(view)


def _location(obj):
    try:
        path = inspect.getsourcefile(obj) or ""
        line = inspect.getsourcelines(obj)[1]
    except (OSError, TypeError):
        # Classes built with type() have no source lines; fall back to their module file.
        module = sys.modules.get(getattr(obj, "__module__", "") or "")
        path, line = getattr(module, "__file__", "") or "", 0
    return _relpath(path), line


def dump_routes(flask_app):
    rows = []
    for rule in flask_app.url_map.iter_rules():
        view = flask_app.view_functions.get(rule.endpoint)
        origin = _origin(view, rule.endpoint) if view else None
        path, line = _location(origin) if origin else ("", 0)
        for method in sorted((rule.methods or set()) - {"HEAD", "OPTIONS"}):
            rows.append(
                {
                    "method": method,
                    "rule": rule.rule,
                    "endpoint": rule.endpoint,
                    "handler": getattr(origin, "__qualname__", ""),
                    "file": path,
                    "line": line,
                }
            )
    return rows


def dump_socket_handlers():
    from extensions.ext_socketio import sio

    rows = []
    for namespace, handlers in (getattr(sio, "handlers", {}) or {}).items():
        for event, handler in handlers.items():
            path, line = _location(inspect.unwrap(handler))
            rows.append({"namespace": namespace, "event": event, "file": path, "line": line})
    return rows


def dump_celery_tasks(flask_app):
    celery_app = flask_app.extensions["celery"]
    rows = []
    for name, task in sorted(celery_app.tasks.items()):
        if name.startswith("celery."):
            continue
        run = getattr(task, "run", None)
        path, line = _location(inspect.unwrap(run)) if run else ("", 0)
        rows.append({"name": name, "queue": getattr(task, "queue", None) or "", "file": path, "line": line})
    return rows


def _default_repr(field):
    if field.default_factory is not None:
        return "<factory>"
    value = field.default
    if value is None or isinstance(value, (bool, int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value) if len(value) <= 120 else "<long string>"
    return type(value).__name__


def dump_config_fields():
    from configs.app_config import DifyConfig

    rows = []
    for name, field in DifyConfig.model_fields.items():
        owner = next((klass for klass in DifyConfig.__mro__ if name in getattr(klass, "__annotations__", {})), None)
        path, line = _location(owner) if owner else ("", 0)
        rows.append(
            {
                "name": name,
                "alias": field.alias or "",
                "type": str(field.annotation).replace("typing.", ""),
                "default": _default_repr(field),
                "class": owner.__name__ if owner else "",
                "file": path,
                "line": line,
            }
        )
    return rows


def main():
    from app_factory import create_app

    _, flask_app = create_app()
    with flask_app.app_context():
        result = {
            "routes": dump_routes(flask_app),
            "socket_handlers": dump_socket_handlers(),
            "celery_tasks": dump_celery_tasks(flask_app),
            "config_fields": dump_config_fields(),
        }
    json.dump(result, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
