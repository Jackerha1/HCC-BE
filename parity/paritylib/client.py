"""HTTP client the flow drivers use to drive Dify (or HCC-BE) through the recorder.

Adds the X-Parity-Step / X-Parity-Poll markers the recorder stores, sends the CSRF header the
console expects (copied from the csrf_token cookie), and talks to the recorder's control
endpoints to start and stop a recording.
"""

import base64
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

    def request(self, method, path, *, poll=False, expect=(200, 201, 202, 204), headers=None, csrf=True, **kwargs) -> httpx.Response:
        """csrf=False leaves out the X-CSRF-Token header (to record how the target rejects it)."""
        hdrs = {"X-Parity-Step": self.step_name}
        if self.actor:
            hdrs["X-Parity-Actor"] = self.actor
        if poll:
            hdrs["X-Parity-Poll"] = "1"
        if csrf and path.startswith("/console/api") and (token := self._csrf()):
            hdrs["X-CSRF-Token"] = token
        hdrs.update(headers or {})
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
