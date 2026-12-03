"""HTTP client the flow drivers use to drive Dify (or HCC-BE) through the recorder.

Adds the X-Parity-Step / X-Parity-Poll markers the recorder stores, sends the CSRF header the
console expects (copied from the csrf_token cookie), and talks to the recorder's control
endpoints to start and stop a recording.
"""

import base64
import threading
import time

import httpx


class FlowError(RuntimeError):
    pass


class FlowClient:
    def __init__(self, base_url: str, timeout: float = 600, actor: str = ""):
        self.base_url = base_url.rstrip("/")
        self.http = httpx.Client(base_url=self.base_url, timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False)
        self.step_name = ""
        self.actor = actor

    def as_actor(self, actor: str) -> "FlowClient":
        """A second user in the same recording: separate cookies, marked with X-Parity-Actor."""
        other = FlowClient(self.base_url, actor=actor)
        other.step_name = self.step_name
        return other

    # ------------------------------------------------------------ recorder control
    def begin(self, flow: str, recording: str, nonce: str):
        resp = self.http.post("/__parity__/begin", json={"flow": flow, "recording": recording, "run_nonce": nonce})
        if resp.headers.get("content-type", "").startswith("application/json") and resp.json().get("result") == "recording":
            return True
        raise FlowError("recorder is not running in front of the target (POST /__parity__/begin failed)")

    def end(self) -> dict:
        return self.http.post("/__parity__/end").json()

    def state(self, label: str, **scope) -> dict:
        """Record the target's internal state (knowledge tables, Weaviate) at this point of the flow;
        replay takes the same snapshot on its target and compares (see paritylib/state.py).
        Scope: datasets=[ids]. The snapshot waits until background tasks have settled."""
        import os

        from . import state as state_mod

        snap = state_mod.settled_snapshot(os.environ.get("PARITY_STATE_PROFILE", "dify"), scope)
        return self.http.post("/__parity__/state", json={"label": label, "step": self.step_name, "scope": scope, "snapshot": snap},
                              timeout=120).json()

    def action(self, name: str, args: dict) -> dict:
        """Record a harness step (see ACTIONS in the flow driver); the replay runs it at the same point."""
        return self.http.post("/__parity__/action", json={"name": name, "args": args, "step": self.step_name}).json()

    # ------------------------------------------------------------ requests
    def step(self, name: str):
        self.step_name = name
        return self

    def _csrf(self):
        for cookie in self.http.cookies.jar:
            if cookie.name.endswith("csrf_token"):
                return cookie.value
        return None

    def _headers(self, path, poll=False, wait="", csrf=True, extra=None) -> dict:
        hdrs = {"X-Parity-Step": self.step_name}
        if self.actor:
            hdrs["X-Parity-Actor"] = self.actor
        if poll:
            hdrs["X-Parity-Poll"] = "1"
        if wait:
            hdrs["X-Parity-Wait"] = wait
        # The console session's routes check the CSRF token: the console API and the device approval of the CLI API
        # (zu rec-1: approve without it -> 401 "CSRF token is missing or invalid.").
        if csrf and path.startswith(("/console/api", "/openapi/v1/oauth/device/")) and (token := self._csrf()):
            hdrs["X-CSRF-Token"] = token
        hdrs.update(extra or {})
        return hdrs

    def start_async(self, name: str, method: str, path: str, *, headers=None, disconnect=False, **kwargs) -> "AsyncRequest":
        """Send a request in the background (a long streaming run the flow acts on while it runs, for
        example to stop it). The recorder marks it X-Parity-Async: <name>; the replay sends it in the
        background too and joins it when the step ends. A later request made with wait=<name> is
        sent only once the background response has delivered its first event.
        disconnect=True: the client closes the connection after the first event (a browser tab closed
        while the answer streams); the recorder keeps the exchange (X-Parity-Disconnect) and the
        replay does the same."""
        extra = {"X-Parity-Async": name, **({"X-Parity-Disconnect": "1"} if disconnect else {}), **(headers or {})}
        return AsyncRequest(self.http, method, path, self._headers(path, extra=extra), kwargs, disconnect)

    def request(self, method, path, *, poll=False, expect=(200, 201, 202, 204), headers=None, csrf=True, wait="",
                **kwargs) -> httpx.Response:
        """csrf=False leaves out the X-CSRF-Token header (to record how the target rejects it).
        wait=<name>: the replay sends this request only after the background request <name>
        (start_async) has delivered its first event."""
        hdrs = self._headers(path, poll=poll, wait=wait, csrf=csrf, extra=headers)
        resp = self.http.request(method, path, headers=hdrs, **kwargs)
        if expect and resp.status_code not in expect:
            raise FlowError(f"{method} {path} -> {resp.status_code}: {resp.text[:500]}")
        return resp

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)

    def patch(self, path, **kw):
        return self.request("PATCH", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)

    def poll(self, path, done, *, interval=2.0, timeout=900, method="GET", **kw) -> httpx.Response:
        """Repeat a status request until done(json) is true; every attempt is marked as a poll."""
        started = time.time()
        while True:
            resp = self.request(method, path, poll=True, **kw)
            body = resp.json()
            if done(body):
                return resp
            if time.time() - started > timeout:
                raise FlowError(f"timeout waiting on {path}: {str(body)[:300]}")
            time.sleep(interval)

    # ------------------------------------------------------------ console helpers
    def console_login(self, email: str, password: str, **kw):
        body = {"email": email, "password": base64.b64encode(password.encode()).decode(), "remember_me": True}
        return self.post("/console/api/login", json=body, **kw)

    def cookie(self, name: str):
        for cookie in self.http.cookies.jar:
            if cookie.name == name:
                return cookie.value
        return None

    def close(self):
        self.http.close()


class AsyncRequest:
    """A request streamed from a background thread; `first` is set once the first SSE data line (or
    the end of the response) has arrived."""

    def __init__(self, http: httpx.Client, method: str, path: str, headers: dict, kwargs: dict, disconnect: bool = False):
        self.disconnect = disconnect
        self.first = threading.Event()
        self.lines: list[str] = []
        self.status: int | None = None
        self.error: Exception | None = None
        self._thread = threading.Thread(target=self._run, args=(http, method, path, headers, kwargs), daemon=True)
        self._thread.start()

    def _run(self, http, method, path, headers, kwargs):
        try:
            with http.stream(method, path, headers=headers, **kwargs) as resp:
                self.status = resp.status_code
                for line in resp.iter_lines():
                    self.lines.append(line)
                    if line.startswith("data:"):
                        self.first.set()
                        if self.disconnect:
                            break  # leaving the block closes the connection
        except Exception as exc:  # noqa: BLE001 - surfaced by join()
            self.error = exc
        finally:
            self.first.set()

    def wait_first(self, timeout: float = 60) -> "AsyncRequest":
        if not self.first.wait(timeout):
            raise FlowError("background request sent no event in time")
        return self

    def join(self, timeout: float = 600) -> str:
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise FlowError("background request did not finish in time")
        if self.error:
            raise FlowError(f"background request failed: {self.error}")
        return "\n".join(self.lines)
