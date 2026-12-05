"""Small request/response helpers shared by the views."""

import json
from dataclasses import dataclass

from django.http import HttpResponse, JsonResponse

from . import auth
from .errors import ApiError, method_not_allowed, not_found


def ok(data, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, safe=False, json_dumps_params={"ensure_ascii": False})


def no_content(content_type: str = "application/json") -> HttpResponse:
    """An empty 204. Most Dify routes answer it as JSON; some (draft variables) as a plain text/html response."""
    return HttpResponse(status=204, content_type=content_type)


def success(**extra) -> JsonResponse:
    return ok({"result": "success", **extra})


def methods(_json_405: bool = False, **handlers):
    """One Django view per path; each HTTP method goes to its own function. A method the path does not take answers
    Flask's HTML 405 page, or a JSON 405 where Dify's route answers one (_json_405: its API spec routes)."""

    allowed = [m for m in handlers if handlers[m] is not None]

    def view(request, **kwargs):
        method = request.method
        if method == "HEAD" and "GET" in handlers:
            method = "GET"
        if method == "OPTIONS":
            resp = HttpResponse(status=200)
            resp["Allow"] = method_not_allowed(allowed).headers["Allow"]
            return resp
        handler = handlers.get(method)
        if handler is None:
            refusal = method_not_allowed(allowed)
            if _json_405:
                raise ApiError(405, "method_not_allowed", refusal.description, headers=refusal.headers)
            raise refusal
        return handler(request, **kwargs)

    return view


def client_ip(request) -> str:
    from django.conf import settings

    if settings.RESPECT_XFORWARD_HEADERS_ENABLED:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


@dataclass
class Console:
    """Who is calling a console route and in which workspace."""

    account: object
    tenant: object
    role: str
    session: auth.Session

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    @property
    def is_admin_or_owner(self) -> bool:
        return self.role in ("owner", "admin")

    @property
    def is_editor(self) -> bool:
        return self.role in ("owner", "admin", "editor")

    @property
    def is_dataset_editor(self) -> bool:
        return self.role in ("owner", "admin", "editor", "dataset_operator")


def console(handler, *, csrf: bool = True):
    """Require a signed-in console account; the view receives (request, ctx, **kwargs)."""

    def wrapped(request, **kwargs):
        from apps.workspaces.services import current_membership

        session = auth.authenticate(request, csrf=csrf)
        account, tenant, role = current_membership(session.account_id)
        ctx = Console(account, tenant, role, session)
        request.console = ctx
        return handler(request, ctx, **kwargs)

    wrapped.__name__ = getattr(handler, "__name__", "console_view")
    wrapped.__wrapped__ = handler  # type: ignore[attr-defined]  # callable with a caller already resolved
    return wrapped


def console_image(handler):
    """`console` for an image the page shows with <img> (icons, README pictures): the browser sends the sign-in cookie
    but not the CSRF header, so the header is not asked for. Read-only answers only."""
    return console(handler, csrf=False)


def read_json(request):
    if not request.body:
        return {}
    try:
        return json.loads(request.body)
    except ValueError:
        return {}


__all__ = ["ok", "no_content", "success", "methods", "console", "console_image", "Console", "client_ip", "not_found"]


def live_stream(iterator, on_gone=None):
    """An event stream that reaches the client while it is produced.

    Under ASGI Django reads a synchronous StreamingHttpResponse iterator to the end before sending
    anything, so a run's events would arrive only once the run is over (and a stop request sent
    while it runs would come too late). The iterator runs instead in a thread of its own (its own
    database connection, closed at the end) and each item is handed to the response as it comes.
    When the client goes away the thread still reads the iterator to its end (a workflow run
    finishes, as in Dify) and drops the items. `on_gone` is called first when the client goes away
    before the end: an app answer uses it to end there, unsaved, as Dify leaves it (flow t)."""
    import asyncio
    import queue
    import threading

    from django.db import connections

    items: queue.Queue = queue.Queue(maxsize=256)
    gone = threading.Event()
    done = object()

    def hand_over(item) -> None:
        while not gone.is_set():
            try:
                items.put(item, timeout=0.5)
                return
            except queue.Full:
                continue

    def produce():
        try:
            for item in iterator:
                if not gone.is_set():
                    hand_over(item)
        except BaseException as exc:  # noqa: BLE001 - re-raised on the response side
            hand_over(exc)
        finally:
            connections.close_all()
            hand_over(done)

    async def consume():
        threading.Thread(target=produce, name="event-stream", daemon=True).start()
        finished = False
        try:
            while True:
                item = await asyncio.to_thread(items.get)
                if item is done:
                    finished = True
                    return
                if isinstance(item, BaseException):
                    finished = True
                    raise item
                yield item
        finally:
            if not finished and on_gone is not None:
                on_gone()
            gone.set()

    return consume()


PING_SECONDS = 10


class Pings:
    """Keep-alive pings of an event stream: one each PING_SECONDS since the stream started, whether
    events came in between or not (Dify 1.20.0, flow t chat:ping: pings at 10 s and 20 s of an answer
    whose chunks came every 6 s, and of one silent for 22 s). A ping is {"event": "ping"}, written
    "event: ping" (sse_text)."""

    def __init__(self, started: float):
        self.started, self.sent = started, 0

    def due(self):
        import time

        while self.sent < int((time.perf_counter() - self.started) // PING_SECONDS):
            self.sent += 1
            yield {"event": "ping"}


def sse_text(event: dict) -> str:
    if event == {"event": "ping"}:
        return "event: ping\n\n"
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


def redirect_page(location: str, status: int = 302) -> HttpResponse:
    """A redirect with the small HTML page Flask/Werkzeug sends with it (Dify's redirects carry it)."""
    from html import escape

    target = escape(location)
    page = ("<!doctype html>\n<html lang=en>\n<title>Redirecting...</title>\n<h1>Redirecting...</h1>\n"
            f"<p>You should be redirected automatically to the target URL: <a href=\"{target}\">{target}</a>. If not, click the link.\n")
    resp = HttpResponse(page, status=status, content_type="text/html; charset=utf-8")
    resp["Location"] = location
    return resp
