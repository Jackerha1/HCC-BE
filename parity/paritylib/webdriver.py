"""Playwright runtime of the browser UI flows (`web-*`, Phase 10 step 0).

A driver `drivers/web-<name>.py` defines `run(w, ctx)` and optionally `BASELINE` (the Dify data baseline
restored before each recording, default "web"; "empty" = a new installation). `w` is a WebFlow:

    with w.step("open-apps"):          # names the step of the requests the page sends meanwhile,
        w.goto("/apps")                # then waits until the page is quiet (no API request in flight)
    w.shot("apps-list")                # screenshot for the UI spec (rec-1 only), account email masked

The browser talks to Dify through the recorder (http://localhost:8090), so every API call the page makes
is recorded as a request shape (paritylib/webshape.py). The browser cannot resolve any host other than
localhost: nothing leaves the machine (marketplace, update checks, telemetry, fonts).

Rule of the clean-room split (plan phase 10, step 0): drivers observe the running UI only (roles, labels,
texts of the rendered page). They never read Dify's web source or its built scripts.
"""

import contextlib
import fnmatch
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import webframes, webshape

RECORDER = "http://localhost:8090"
DIFY = "http://localhost"  # Dify's nginx, straight: setup calls of a driver that must not be recorded
SHOTS = Path(__file__).resolve().parents[3] / "plans" / "261129-0826-hcc-clean-room-spec" / "spec-05-assets"
VIEWPORT = {"width": 1440, "height": 900}
# The browser's clock starts here on every recording and runs on from it: date ranges the UI computes from
# "now" (last 7 days of logs and statistics, "edited 3 hours ago") stay the same on any later replay day.
# An HCC-FE run sets the same start time (fixture meta `clock`). Dify itself keeps the real time.
CLOCK = "2026-12-03T12:00:00+07:00"


class WebFlow:
    def __init__(self, context, page, flow: str, recording: str, secrets: dict, state: dict, shots: bool):
        self.context, self.page = context, page
        self.flow, self.recording = flow, recording
        self.secrets, self.state = secrets, state
        self.take_shots = shots
        self.control = httpx.Client(base_url=RECORDER, timeout=30)
        self.inflight: dict[int, tuple[str, float]] = {}
        self.last_seen = 0.0  # when an API request last started or finished (one may do both between two checks)
        self.ignore_settle: list[str] = []  # path globs never waited for (long-lived streams)
        self.answered: list[str] = []  # "METHOD path" of the API requests answered since the step began
        self.frames: list[dict] = []  # socket.io frames of the page (realtime collaboration), as shapes (webframes.py)
        self.step_name = ""
        context.on("request", self._on_request)
        context.on("requestfinished", self._on_done)
        context.on("requestfailed", self._on_done)

    # ------------------------------------------------------------ network tracking
    def _api(self, request) -> str | None:
        url = urlparse(request.url)
        if f"{url.scheme}://{url.netloc}" != RECORDER or not webshape.is_api(url.path):
            return None
        return url.path

    def _on_request(self, request):
        path = self._api(request)
        if path and not any(fnmatch.fnmatchcase(path, g) for g in self.ignore_settle):
            self.inflight[id(request)] = (f"{request.method} {path}", time.time())
            self.last_seen = time.time()

    def _on_done(self, request):
        if self.inflight.pop(id(request), None):
            self.last_seen = time.time()
            self.answered.append(f"{request.method} {urlparse(request.url).path}")

    def record_sockets(self):
        """Keep the page's socket.io frames (a flow about realtime collaboration: its driver sets SOCKETS = True)."""
        self.page.on("websocket", self._on_socket)

    def _on_socket(self, socket):
        if "/socket.io/" not in socket.url:
            return

        def keep(direction):
            def handler(payload):
                sig = webframes.shape(direction, payload)
                if sig:
                    self.frames.append({"step": self.step_name, "shape": sig})
            return handler

        socket.on("framesent", keep("send"))
        socket.on("framereceived", keep("recv"))

    def wait_frame(self, pattern: str, timeout: float = 30):
        """Wait until the page sent or received a socket.io frame whose shape contains `pattern` in this step."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if any(pattern in f["shape"] for f in self.frames if f["step"] == self.step_name):
                return
            self.page.wait_for_timeout(100)
        raise TimeoutError(f"[{self.step_name}] no socket frame like {pattern!r} within {timeout} s")

    def settle(self, quiet: float = 0.8, timeout: float = 60):
        """Wait until no API request has been in flight for `quiet` seconds. A request that starts and ends between
        two checks (a fast answer) counts too: the quiet time runs from when it finished."""
        deadline = time.time() + timeout
        last_busy = time.time()
        while time.time() < deadline:
            self.page.wait_for_timeout(100)
            if self.inflight:
                last_busy = time.time()
                continue
            last_busy = max(last_busy, self.last_seen)
            if time.time() - last_busy >= quiet:
                return
        stuck = ", ".join(sorted(v[0] for v in self.inflight.values()))
        raise TimeoutError(f"[{self.step_name}] page not quiet after {timeout} s; in flight: {stuck}")

    # ------------------------------------------------------------ steps
    @contextlib.contextmanager
    def step(self, name: str, quiet: float = 0.8, timeout: float = 60):
        self.settle(quiet=0.3, timeout=timeout)  # what the previous step started belongs to it
        self.step_name = name
        self.answered = []
        self.control.post("/__parity__/step", json={"name": name})
        print(f"  · {name}", flush=True)
        yield self.page
        self.settle(quiet=quiet, timeout=timeout)

    def wait_request(self, method: str, pattern: str, count: int = 1, timeout: float = 30):
        """Wait until the page has sent `count` requests METHOD + path glob in this step and got their answers. A
        canvas saves its draft about 5 s after the last change: a step that edits the graph waits for that save, so it
        belongs to the step on every run."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            seen = sum(1 for r in self.answered if fnmatch.fnmatchcase(r, f"{method} {pattern}"))
            if seen >= count:
                return
            self.page.wait_for_timeout(100)
        raise TimeoutError(f"[{self.step_name}] no {method} {pattern} within {timeout} s (answered: {self.answered})")

    def goto(self, path: str, wait: str = "domcontentloaded"):
        self.page.goto(RECORDER + path, wait_until=wait)

    def url_path(self) -> str:
        return urlparse(self.page.url).path

    def wait_path(self, pattern: str, timeout: float = 30):
        """Wait until the page URL path matches a glob (`/app/*/workflow`)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if fnmatch.fnmatchcase(self.url_path(), pattern):
                return self.url_path()
            self.page.wait_for_timeout(100)
        raise TimeoutError(f"[{self.step_name}] URL {self.page.url} never matched {pattern}")

    # ------------------------------------------------------------ screenshots
    def shot(self, name: str, full_page: bool = False, locator=None, page=None):
        """Screenshot for spec-05 (only when the recording takes shots) of the flow's page, or of `page` (another tab).
        Personal data is masked."""
        if not self.take_shots:
            return
        SHOTS.mkdir(parents=True, exist_ok=True)
        page = page or self.page
        page.wait_for_timeout(400)
        secrets = [v for k, v in self.secrets.items() if k.endswith("_email") and v]
        page.evaluate("""(values) => {
            const hit = (s) => s && values.some(v => s.includes(v));
            document.querySelectorAll('[data-parity-mask]').forEach(e => e.removeAttribute('data-parity-mask'));
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) {
                if (hit(walker.currentNode.nodeValue)) walker.currentNode.parentElement.setAttribute('data-parity-mask', '1');
            }
            document.querySelectorAll('input, textarea').forEach(e => { if (hit(e.value)) e.setAttribute('data-parity-mask', '1'); });
        }""", secrets)
        target = SHOTS / f"{self.flow}--{name}.png"
        mask = [page.locator("[data-parity-mask]")]
        if locator is not None:
            locator.screenshot(path=str(target), mask=mask, animations="disabled")
        else:
            page.screenshot(path=str(target), full_page=full_page, mask=mask, animations="disabled")

    # ------------------------------------------------------------ setup data
    def seed(self, method: str, path: str, json=None, multipart=None, token: str | None = None):
        """Prepare data the flow needs by calling Dify directly (not through the recorder): the call is not
        part of the recorded flow. Console calls reuse the browser's session cookies and CSRF token (sign in
        first); `token` sends a service API key instead. Returns the parsed JSON answer."""
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        else:
            cookies = {c["name"]: c["value"] for c in self.context.cookies(DIFY)}
            csrf = next((v for k, v in cookies.items() if k.endswith("csrf_token")), "")
            headers["X-CSRF-Token"] = csrf
        response = self.context.request.fetch(DIFY + path, method=method, headers=headers, data=json,
                                              multipart=multipart, timeout=120_000)
        if not response.ok:
            raise RuntimeError(f"seed {method} {path}: HTTP {response.status} {response.text()[:300]}")
        text = response.text()
        return response.json() if text.strip().startswith(("{", "[")) else text

    # ------------------------------------------------------------ common actions
    def login(self, email_key: str = "console_email", password_key: str = "console_password", step: str = "login",
              email: str | None = None, password: str | None = None):
        """Sign in through the sign-in form; the console opens on its home page. `email` and `password` give
        credentials a flow set itself (a changed email or password) instead of the secrets' keys."""
        with self.step(f"{step}:open"):
            self.goto("/signin")
            self.page.get_by_role("textbox", name="Email address").wait_for()
        with self.step(step):
            self.page.get_by_role("textbox", name="Email address").fill(email or self.secrets[email_key])
            self.page.get_by_role("textbox", name="Password").fill(password or self.secrets[password_key])
            self.page.get_by_role("button", name="Sign in").click()
            self.wait_path("/")


def launch(playwright, headed: bool = False, clock: str = CLOCK):
    browser = playwright.chromium.launch(
        headless=not headed,
        # Only localhost resolves: the UI cannot reach the marketplace, update checks, telemetry or web fonts.
        # A fake microphone, allowed without a prompt: voice input records a test tone (web-explore-installed).
        args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost , EXCLUDE 127.0.0.1",
              "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
    )
    context = browser.new_context(viewport=VIEWPORT, locale="en-US", timezone_id="Asia/Ho_Chi_Minh",
                                  accept_downloads=True)
    context.set_default_timeout(30_000)
    from datetime import datetime

    context.clock.install(time=datetime.fromisoformat(clock))
    return browser, context
