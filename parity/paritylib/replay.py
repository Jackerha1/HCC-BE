"""Replay a recorded flow against a target base URL and compare every response.

For each recorded exchange the replayer rebuilds the request with values learned so far
(ids, tokens and hashes the target returned in earlier responses, the new run nonce and the
local secrets), sends it, normalises both the recorded and the actual response with the same
rules, and records the differences. Consecutive exchanges marked as polls (same step) are
replayed as one wait: the request is repeated until the target reaches the recorded final state.
"""

import copy
import fnmatch
import json
import re
import runpy
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlencode

import httpx

from . import config, fixtures, normalize
from . import state as state_mod
from .redact import PLACEHOLDER, Redactor, load_vault, unmask

POLL_INTERVAL = 2.0
STATE_WAIT = float(__import__("os").environ.get("PARITY_STATE_WAIT", "90"))  # seconds a state check waits for the target's background tasks to reach the recorded state
MAX_GAP = 30.0  # seconds; longest recorded client think time replay waits before a request


def new_nonce() -> str:
    return "n" + secrets.token_hex(5)


@dataclass
class ExchangeResult:
    seq: int
    step: str
    method: str
    path: str
    recorded_status: int
    actual_status: int | None
    ok: bool
    diffs: list = field(default_factory=list)
    attempts: int = 1
    error: str = ""
    sides: list = field(default_factory=list)  # (direction, method, path, ok) of each compared side exchange


class Bindings:
    """Recorded value -> value the target produced (or a local secret).

    `vault` maps a redaction placeholder to the raw value seen at record time. A request is
    rebuilt in three passes: learned values, then placeholders back to their recorded raw value,
    then learned values again, so a token that the fixture only holds as a placeholder in the
    request (but raw inside a response URL) still resolves to the target's new token.
    """

    def __init__(self, rules, vault: dict | None = None):
        self.map: dict[str, str] = {}
        self.vault: dict[str, str] = dict(vault or {})
        parts = [PLACEHOLDER.pattern]
        parts += [v["pattern"] for v in rules["variables"]]
        # Volatile values marked `learn` are not compared but must still be carried into later
        # requests (the timestamp of a signed file URL is part of what the signature covers).
        parts += [v["pattern"] for v in rules.get("volatile", []) if v.get("learn")]
        self.var_re = re.compile("|".join(f"(?:{p})" for p in parts))

    def add(self, recorded: str, actual: str):
        if recorded and recorded != actual and recorded not in self.map:
            self.map[recorded] = actual

    @staticmethod
    def _replace(value: str, table: dict) -> str:
        for recorded in sorted(table, key=len, reverse=True):
            if recorded in value:
                value = value.replace(recorded, table[recorded])
        return value

    def _raw_learned(self) -> dict:
        """Raw recorded value -> target value, for values the recorder redacted where they appeared
        under a sensitive key (a form token in an SSE event) but kept raw elsewhere (the same token in
        a later request path). Only long values, so no short string is replaced by accident."""
        cached = getattr(self, "_raw_cache", None)
        if cached is None or cached[0] != len(self.map):
            cached = (len(self.map), {raw: self.map[placeholder] for placeholder, raw in self.vault.items()
                                      if placeholder in self.map and isinstance(raw, str) and len(raw) >= 16})
            self._raw_cache = cached
        return cached[1]

    def apply(self, value):
        if isinstance(value, str):
            # Raw recorded values first, on the recorded text only: run after the translation below it
            # could rewrite a value that translation had just produced (a signed URL's query in e rec-2).
            if self.vault and (raw := self._raw_learned()):
                value = self._replace(value, raw)
            value = self._replace(value, self.map)
            if self.vault and "{{secret:h:" in value:
                value = self._replace(self._replace(value, self.vault), self.map)
            return value
        if isinstance(value, list):
            return [self.apply(v) for v in value]
        if isinstance(value, dict):
            return {self.apply(k): self.apply(v) for k, v in value.items()}
        return value

    def _score(self, recorded, actual, depth: int = 0) -> int:
        """How many scalar fields agree once known values are translated (used to align lists), at any depth: two
        calls to the same endpoint differ only inside their bodies (zs: a message trace and a workflow trace)."""
        score = 0
        if isinstance(recorded, dict) and isinstance(actual, dict):
            for key in recorded.keys() & actual.keys():
                r, a = recorded[key], actual[key]
                if isinstance(r, (str, int, float)) and not isinstance(r, bool):
                    score += self.apply(r) == a
                elif depth < 8:
                    score += self._score(r, a, depth + 1)
        elif isinstance(recorded, list) and isinstance(actual, list) and depth < 8:
            score += sum(self._score(r, a, depth + 1) for r, a in zip(recorded, actual))
        return score

    def learn(self, recorded, actual):
        if isinstance(recorded, dict) and isinstance(actual, dict):
            for key in recorded.keys() & actual.keys():
                self.learn(recorded[key], actual[key])
        elif isinstance(recorded, list) and isinstance(actual, list):
            if recorded and all(isinstance(x, dict) for x in recorded) and all(isinstance(x, dict) for x in actual):
                # Align objects by content, not position: lists may come back in another order and a
                # positional pairing would bind one record's id to another's (e.g. owner vs invitee).
                free = list(range(len(actual)))
                for item in recorded:
                    if not free:
                        break
                    best = max(free, key=lambda i: self._score(item, actual[i]))
                    if self._score(item, actual[best]) > 0 or len(recorded) == len(actual) == 1:
                        free.remove(best)
                        self.learn(item, actual[best])
            elif len(recorded) == len(actual):
                for r, a in zip(recorded, actual):
                    self.learn(r, a)
        elif isinstance(recorded, str) and isinstance(actual, str) and recorded != actual:
            self._learn_text(recorded, actual)

    def learn_events(self, recorded: list, actual: list):
        """SSE events: pair each recorded event with the next actual event of the same kind (event
        name, node id), in order, then learn inside the pair. Events hold no scalar at the top level,
        so the content alignment of learn() cannot pair them."""

        def key(event):
            data = event.get("data") if isinstance(event, dict) and isinstance(event.get("data"), dict) else {}
            inner = data.get("data") if isinstance(data.get("data"), dict) else {}
            return data.get("event"), inner.get("node_id")

        pool = list(actual or [])
        for event in recorded or []:
            wanted = key(event)
            for index, candidate in enumerate(pool):
                if key(candidate) == wanted:
                    self.learn(event.get("data"), candidate.get("data"))
                    del pool[index]
                    break

    def learn_body(self, recorded: dict, actual: dict):
        if recorded.get("kind") == "sse" and actual.get("kind") == "sse":
            self.learn_events(recorded.get("events"), actual.get("events"))
        else:
            self.learn(recorded.get("value", recorded.get("events")), actual.get("value", actual.get("events")))

    def _learn_text(self, recorded: str, actual: str):
        # Translate what is already known (run nonce, learned ids, secrets) first, so the literal
        # parts of the recorded string line up with the actual one; unknown values stay as they were.
        if PLACEHOLDER.fullmatch(recorded):
            # A redacted value on its own (a form token under a sensitive key): bind the placeholder to
            # the target's value. apply() would put the recorded raw value back from the vault first.
            self.add(recorded, actual)
            return
        recorded = self.apply(recorded)
        pieces, variables, last = [], [], 0
        for match in self.var_re.finditer(recorded):
            pieces.append(re.escape(recorded[last:match.start()]))
            pieces.append("(.+?)")
            variables.append(match.group(0))
            last = match.end()
        if not variables:
            return
        pieces.append(re.escape(recorded[last:]))
        found = re.fullmatch("".join(pieces), actual, re.S)
        if found:
            for raw, value in zip(variables, found.groups()):
                self.add(raw, value)
                if "%" in raw:
                    # A value learned from a URL (sign=...%3D) comes back decoded as a query parameter.
                    self.add(unquote(raw), unquote(value))


def _form_dict(pairs) -> dict:
    """httpx takes form fields as a dict; repeated names become lists."""
    out: dict = {}
    for key, value in pairs:
        if key in out:
            out[key] = out[key] if isinstance(out[key], list) else [out[key]]
            out[key].append(value)
        else:
            out[key] = value
    return out


def _body_payload(body: dict, bindings: Bindings):
    kind = body.get("kind")
    if kind == "json":
        value = json.loads(body["order"]) if "order" in body else body["value"]
        # Written as the drivers' client (httpx) writes JSON: compact, UTF-8. A webhook trigger keeps the raw
        # request (its Content-Length shows in the run inputs, flow yd).
        return {"content": json.dumps(bindings.apply(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()}
    if kind == "text":
        return {"content": bindings.apply(body["value"]).encode()}
    if kind == "form":
        return {"data": _form_dict(bindings.apply(p) for p in body["value"])}
    if kind == "multipart":
        fields, files = [], []
        for part in body["parts"]:
            if part.get("filename"):
                files.append((part["name"], (bindings.apply(part["filename"]), fixtures.get_blob(part["blob"]), part["content_type"])))
            else:
                fields.append((part["name"], bindings.apply(part.get("value", ""))))
        return {"data": _form_dict(fields), "files": files}
    if kind == "binary":
        return {"content": fixtures.get_blob(body["blob"])}
    return {}


def _csrf(client: httpx.Client):
    for cookie in client.cookies.jar:
        if cookie.name.endswith("csrf_token"):
            return cookie.value
    return None


def _capture(resp: httpx.Response, redactor: Redactor):
    headers = {}
    for name, value in resp.headers.multi_items():
        lower = name.lower()
        if lower == "set-cookie":
            headers.setdefault(lower, []).append(value)
        else:
            headers[lower] = value
    raw_body = fixtures.encode_body(resp.content, resp.headers, None, response=True)
    redacted = {"status": resp.status_code, "headers": headers,
                "body": fixtures.encode_body(resp.content, resp.headers, redactor, response=True)}
    return raw_body, redacted


def _first_event(body: dict) -> dict:
    """An SSE body cut after its first event with data (keep-alive pings before it stay)."""
    if not isinstance(body, dict) or body.get("kind") != "sse":
        return body
    events, out = body.get("events") or [], []
    for event in events:
        out.append(event)
        if isinstance(event.get("data"), dict):
            break
    return {**body, "events": out}


def _unbound(value) -> list:
    text = json.dumps(value, ensure_ascii=False)
    return sorted(set(PLACEHOLDER.findall(text)))


UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


AGENT_DIRECTIONS = ("api->agent", "agent->api", "agent->sandbox", "sandbox->agent")
JOB_RE = re.compile(r"\b[0-9a-f]{16}\b")


def _side_key(side) -> tuple:
    """Order of side exchanges within one client exchange: the backend may make independent
    daemon calls in any order, so sort by direction, method and path (ids masked), keeping the
    recorded order among equal keys."""
    req = side["request"]
    return side["direction"], req["method"], UUID_RE.sub("<id>", req["path"])


def normalize_side(side: dict, canon, rules, step: str = "") -> dict:
    req = side["request"]
    # `own_content` rules naming a side call's request (and the step of its client exchange) apply to that call:
    # a prompt each backend words its own way is compared for presence only.
    own = normalize.for_request(rules, req["method"], req["path"], step).get("own_root") or frozenset()
    if own:
        rules = {**rules, "own_root": own}
    # The query is compared as one URL query string, so the rules written for URLs (signature,
    # timestamp and nonce of a signed URL) apply to it as they do inside response bodies.
    query = "?" + urlencode([tuple(pair) for pair in req.get("query", [])]) if req.get("query") else ""
    request = {"method": req["method"], "path": canon.text(req["path"]), "query": canon.text(query),
               "body": normalize.normalize_body(req["body"], canon, rules)}
    return {"direction": side["direction"], "request": request, "response": normalize.normalize_response(side["response"], canon, rules)}


_NUMBERED = re.compile(r"<([a-z]+):\d+>")


def _settled(differences) -> bool:
    """A poll has reached the recorded state when nothing differs but the numbers of placeholders
    (<uuid:12> against <uuid:14>): an earlier difference shifted the numbering, and waiting will not
    renumber it. The final comparison still reports those differences."""
    return all(
        isinstance(rec, str) and isinstance(act, str) and _NUMBERED.sub(r"<\1>", rec) == _NUMBERED.sub(r"<\1>", act)
        for _path, rec, act in differences
    )


class Replayer:
    def __init__(self, target: str, fixture: Path, poll_timeout: float = 600, recorder: str | None = None,
                 routes: dict | None = None, context=None, host: str | None = None, state_profile: str | None = None,
                 rewrites: dict | None = None):
        self.meta, steps, self.sides = fixtures.read_records(fixture)
        vault = load_vault()
        for record in [*steps, *self.sides]:
            if isinstance(record.get("response"), dict):
                record["response"] = unmask(record["response"], vault)
        self.exchanges = steps
        self.fixture = fixture
        # Side traffic (backend <-> plugin daemon) is compared when the fixture has it; the
        # recorder must then sit between the target and its daemon (`parity up recorder`).
        self.recorder = recorder.rstrip("/") if recorder and self.sides else None
        self.routes = dict(routes or {})  # path prefix -> base URL (Dify's nginx sends /e/ to the daemon)
        self.context = context
        self.actions = None
        # Host header the target sees. Dify answers behind its nginx as "localhost"; a target on another
        # port would otherwise build links from "localhost:8000" (account integrates, icons).
        self.host = host
        self.state_profile = state_profile or state_mod.profile_for(target)
        self.flow = self.meta.get("flow", fixture.parent.name)
        self.rules = normalize.load_rules(self.flow)
        self.redactor = Redactor()
        self.target = target.rstrip("/")
        self.poll_timeout = poll_timeout
        self.nonce = new_nonce()
        self.bindings = Bindings(self.rules, vault=load_vault())
        if self.meta.get("run_nonce"):
            self.bindings.add(self.meta["run_nonce"], self.nonce)
        for name, value in config.load_secrets().items():
            for suffix, variant in config.secret_variants(value):
                self.bindings.map[f"{{{{secret:{name}{suffix}}}}}"] = variant
        self.canon_rec = normalize.Canon(self.rules, {self.meta.get("run_nonce", ""): "<nonce>"})
        self.canon_act = normalize.Canon(self.rules, {self.nonce: "<nonce>"})
        # Addresses only the recorded side resolves (Dify's containers reach the host as
        # host.docker.internal): sent as the actual value, compared as the recorded one.
        for recorded, actual in (rewrites or {}).items():
            self.bindings.map[recorded] = actual
            self.canon_act.literals[actual] = recorded
        self.clients: dict[str, httpx.Client] = {}
        # Placeholder of the csrf_token cookie each actor held at record time. A recorded
        # X-CSRF-Token equal to it is replaced by the target's cookie; any other recorded value
        # (a deliberately wrong token) is sent as recorded.
        self.recorded_csrf: dict[str, str] = {}

    def _control(self, action: str, body: dict) -> dict:
        return httpx.post(f"{self.recorder}/__parity__/{action}", json=body, timeout=30).json()

    def _run_action(self, record) -> "ExchangeResult":
        result = ExchangeResult(record["seq"], record.get("step", ""), "ACTION", record["name"], 0, 0, False)
        if self.actions is None:
            from . import config as _config

            self.actions = runpy.run_path(str(_config.ROOT / "drivers" / f"{self.flow}.py")).get("ACTIONS", {})
        try:
            self.actions[record["name"]](self.bindings.apply(record.get("args") or {}), self)
            result.ok = True
        except Exception as exc:  # noqa: BLE001 - reported like an exchange
            result.error = f"{type(exc).__name__}: {exc}"
        return result

    def _state_diff(self, expected: dict, actual: dict, probe: bool, record: dict | None = None) -> list:
        rec_canon, act_canon = (copy.deepcopy(self.canon_rec), copy.deepcopy(self.canon_act)) if probe else (self.canon_rec, self.canon_act)
        # rules for one state check are matched as the request "STATE <label>"
        rules = normalize.for_request(self.rules, "STATE", record.get("label", ""), record.get("step", "")) if record else self.rules
        rec = normalize.normalize_body({"kind": "json", "value": expected}, rec_canon, rules)
        # the recorded snapshot was redacted as the recorder redacts traffic (keys like authorization, x-api-key):
        # the target's snapshot gets the same placeholders before the two are compared
        act = normalize.normalize_body({"kind": "json", "value": self.redactor.json(actual)}, act_canon, rules)
        return normalize.diff(rec, act, path="$state", limit=40)

    def _check_state(self, record) -> "ExchangeResult":
        """Take the recorded snapshot's twin on the target (dataset ids translated) and compare; wait
        while the target's background tasks may still be moving towards the recorded state."""
        result = ExchangeResult(record["seq"], record.get("step", ""), "STATE", record.get("label", ""), 0, 0, False)
        try:
            scope = self.bindings.apply(record.get("scope") or {})
            expected = state_mod.canonical(record["snapshot"])
            started, last = time.time(), None
            while "service" not in scope:  # a service probe runs once: its calls start and stop jobs
                actual = state_mod.canonical(state_mod.snapshot(self.state_profile, scope))
                if not self._state_diff(expected, actual, probe=True, record=record):
                    break
                if time.time() - started > STATE_WAIT and actual == last:
                    break
                if time.time() - started > 2 * STATE_WAIT:
                    break
                last = actual
                result.attempts += 1
                time.sleep(state_mod.SETTLE_INTERVAL)
            if "service" in scope:
                actual = state_mod.canonical(state_mod.snapshot(self.state_profile, scope))
            result.diffs = self._state_diff(expected, actual, probe=False, record=record)
            if "service" in scope:
                from . import services

                result.sides = services.checks(expected, actual, result.diffs)
            if __import__("os").environ.get("PARITY_VERBOSE") and result.diffs:
                print("    state diffs:", result.diffs[:3], flush=True)
            dump = __import__("os").environ.get("PARITY_DUMP_STATE")  # a folder: the target's snapshot of a failed state
            if dump and result.diffs:
                import pathlib

                folder = pathlib.Path(dump)
                folder.mkdir(parents=True, exist_ok=True)
                name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in record.get("label", "state"))
                (folder / f"{record['seq']}-{name}.json").write_text(json.dumps(actual, ensure_ascii=False, indent=1, default=str))
            result.ok = not result.diffs
            if result.ok:
                self.bindings.learn(expected, actual)
        except Exception as exc:  # noqa: BLE001 - reported like an exchange
            result.error = f"{type(exc).__name__}: {exc}"
        return result

    def _optional_side(self, step: str, side) -> bool:
        line = f"{side['request']['method']} {side['request']['path']}"
        return any((rule.get("step") or "") in ("", step) or fnmatch.fnmatchcase(step, rule["step"])
                   for rule in self.rules["side_optional"] if fnmatch.fnmatchcase(line, rule["request"]))

    def _compare_sides(self, seq: int, step: str, actual: list, unordered: bool = False) -> list:
        optional_checks = self._optional_presence(seq, step, actual)
        recorded = sorted((s for s in self.sides if s["parent"] == seq and s.get("attempt", 1) == 1
                           and not self._optional_side(step, s)), key=_side_key)
        actual = sorted((s for s in actual if not self._optional_side(step, s)), key=_side_key)
        if unordered:
            # Parallel branches call the sandbox (or the daemon) in any order: pair each recorded call
            # with the actual call whose normalised content is the same, as far as there is one.
            recorded, actual = self._pair_sides(recorded, actual, step)
        diffs = []
        if len(recorded) != len(actual):
            diffs.append(("sides.count", [" ".join(_side_key(s)) for s in recorded], [" ".join(_side_key(s)) for s in actual]))
        self._side_checks = []
        for index, (rec, act) in enumerate(zip(recorded, actual, strict=False)):
            found = normalize.diff(normalize_side(rec, self.canon_rec, self.rules, step), normalize_side(act, self.canon_act, self.rules, step))
            diffs += [(f"side[{index}] {rec['direction']} {rec['request']['method']} {rec['request']['path']}{where[1:]}", r, a)
                      for where, r, a in found]
            self._side_checks.append((rec["direction"], rec["request"]["method"], rec["request"]["path"], not found))
        for rec in recorded[len(actual):]:
            self._side_checks.append((rec["direction"], rec["request"]["method"], rec["request"]["path"], False))
        self._side_checks += optional_checks
        return diffs

    def _optional_presence(self, seq: int, step: str, actual: list) -> list:
        """Checks of the optional calls between the backend and its agent backend or sandbox (the model decides which
        happen, so their content is not compared): a recorded call that succeeded passes when the target made a call of
        the same route that succeeded with the same status; a recorded error (a model's wrong guess, such as an unknown
        file id) only needs a call of the same route. A call made judges its route in the matrix; one not made judges
        nothing. They never fail the exchange."""
        def route(side):
            return side["direction"], side["request"]["method"], UUID_RE.sub("<id>", JOB_RE.sub("<job>", side["request"]["path"]))

        made = [(route(s), s["response"]["status"]) for s in actual if s["direction"] in AGENT_DIRECTIONS and self._optional_side(step, s)]

        def seen(rec) -> bool:
            status = rec["response"]["status"]
            return (route(rec), status) in made if 200 <= int(status) < 300 else any(r == route(rec) for r, _ in made)

        if __import__("os").environ.get("PARITY_VERBOSE"):
            for rec in self.sides:
                if rec["parent"] == seq and rec["direction"] in AGENT_DIRECTIONS and self._optional_side(step, rec) and not seen(rec):
                    print(f"    optional call not made: {route(rec)} {rec['response']['status']}; made {sorted(set(made))}", flush=True)
        # a call the target's model did not make is no verdict on the route (the model chose differently); one it made is
        return [(rec["direction"], rec["request"]["method"], rec["request"]["path"], True)
                for rec in self.sides
                if rec["parent"] == seq and rec.get("attempt", 1) == 1 and rec["direction"] in AGENT_DIRECTIONS
                and self._optional_side(step, rec) and seen(rec)]

    def _dump(self, exchange, redacted):
        """PARITY_DUMP=<seq>,<seq>: write the target's answer of those exchanges next to the reports (debugging)."""
        import os

        wanted = {x for x in os.environ.get("PARITY_DUMP", "").split(",") if x}
        if str(exchange["seq"]) in wanted:
            out = config.REPORTS / f"dump-{self.flow}-{exchange['seq']}.json"
            out.write_text(json.dumps({"recorded": exchange["response"], "actual": redacted}, ensure_ascii=False, indent=1))

    def _pair_sides(self, recorded: list, actual: list, step: str = "") -> tuple[list, list]:
        def content(side, canon):
            return json.dumps(normalize_side(side, copy.deepcopy(canon), self.rules, step), sort_keys=True, ensure_ascii=False)

        free = list(actual)
        ordered = []
        for side in recorded:
            want = content(side, self.canon_rec)
            match = next((i for i, other in enumerate(free) if content(other, self.canon_act) == want), None)
            ordered.append(free.pop(match) if match is not None else None)
        rest = iter(free)
        ordered = [item if item is not None else next(rest, None) for item in ordered]
        return recorded, [item for item in ordered if item is not None] + list(rest)

    def _client(self, actor: str) -> httpx.Client:
        """One cookie jar per actor, as in the recording."""
        if actor not in self.clients:
            headers = {"Host": self.host} if self.host else None
            self.clients[actor] = httpx.Client(base_url=self.target, timeout=httpx.Timeout(600, connect=10), follow_redirects=False,
                                               headers=headers)
        return self.clients[actor]

    def _groups(self):
        group = []
        for exchange in self.exchanges:
            if exchange.get("type") in ("action", "state"):
                if group:
                    yield group
                yield [exchange]
                group = []
                continue
            if (group and exchange.get("poll") and group[-1].get("poll") and exchange.get("step") == group[-1].get("step")
                    and exchange["request"]["path"] == group[-1]["request"]["path"]):
                group.append(exchange)
                continue
            if group:
                yield group
            group = [exchange]
        if group:
            yield group

    def _send(self, exchange, stream=False):
        req = exchange["request"]
        client = self._client(exchange.get("actor", ""))
        path = self.bindings.apply(req["path"])
        params = [tuple(self.bindings.apply(p)) for p in req.get("query", [])]
        headers = {}
        actor = exchange.get("actor", "")
        for name, value in req.get("headers", {}).items():
            if name == "x-csrf-token":
                recorded_cookie = self.recorded_csrf.get(actor)
                if recorded_cookie is None or value == recorded_cookie:
                    token = _csrf(client)
                    if token:
                        headers[name] = token
                    continue
            if name == "content-type" and req["body"].get("kind") in ("multipart", "form"):
                continue  # httpx writes its own boundary
            headers[name] = self.bindings.apply(value)
        payload = _body_payload(req["body"], self.bindings)
        sent = payload["content"].decode("utf-8", "replace") if isinstance(payload.get("content"), bytes) else payload.get("data")
        leftovers = _unbound([path, params, headers, sent])
        if leftovers:
            raise RuntimeError(f"unbound placeholders in request: {leftovers}")
        for prefix, base in self.routes.items():
            if path.startswith(prefix):
                path = base.rstrip("/") + path
                break
        if stream:
            return client.build_request(req["method"], path, params=params, headers=headers, **payload), client
        return client.request(req["method"], path, params=params, headers=headers, **payload)

    # ------------------------------------------------------------ background (async) exchanges
    def _start_async(self, exchange) -> dict:
        """Send a request recorded with X-Parity-Async in a background thread. The first SSE event is
        learned as soon as it arrives (it carries the task id a later stop request uses), then
        `first` is set; the response is compared when the run is joined."""
        run = {"exchange": exchange, "first": threading.Event(), "chunks": [], "resp": None, "error": ""}
        recorded = (exchange["response"]["body"].get("events") or [])
        if self.recorder:
            self._control("inflight", {"seq": exchange["seq"], "attempt": 1})

        def work():
            try:
                request, client = self._send(exchange, stream=True)
                resp = client.send(request, stream=True)
                run["resp"] = resp
                buffer = b""
                wanted = next((e for e in recorded if isinstance(e.get("data"), dict)), None)
                for chunk in resp.iter_raw():
                    run["chunks"].append(chunk)
                    buffer += chunk
                    if run["first"].is_set() or b"\n\n" not in buffer:
                        continue
                    # The first event with data (keep-alive pings carry none) holds the task id.
                    complete = buffer[:buffer.rfind(b"\n\n")].decode("utf-8", "replace")
                    events = [e for e in fixtures.parse_sse(complete) if isinstance(e.get("data"), dict)]
                    if events or wanted is None:
                        if events and wanted is not None:
                            self.bindings.learn(wanted.get("data"), events[0].get("data"))
                        run["first"].set()
                        if exchange.get("disconnect"):
                            break  # the recorded client closed the stream after its first event
                resp.close()
            except Exception as exc:  # noqa: BLE001 - reported when joined
                run["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                run["first"].set()

        run["thread"] = threading.Thread(target=work, daemon=True)
        run["thread"].start()
        return run

    def _join_async(self, run) -> "ExchangeResult":
        final = run["exchange"]
        req = final["request"]
        result = ExchangeResult(final["seq"], final.get("step", ""), req["method"], req["path"], final["response"]["status"], None, False)
        run["thread"].join(self.poll_timeout)
        if run["thread"].is_alive() or run["error"] or run["resp"] is None:
            result.error = run["error"] or "background request did not finish"
            return result
        resp = run["resp"]
        built = httpx.Response(resp.status_code, headers=resp.headers, content=b"".join(run["chunks"]))
        raw_body, redacted = _capture(built, self.redactor)
        result.actual_status = resp.status_code
        if final.get("disconnect"):  # only the first event reached the client on both sides
            final = {**final, "response": {**final["response"], "body": _first_event(final["response"]["body"])}}
            raw_body, redacted = _first_event(raw_body), {**redacted, "body": _first_event(redacted["body"])}
        if resp.status_code == final["response"]["status"]:
            self.bindings.learn_body(final["response"]["body"], raw_body)
        result.diffs = self._compare(final, redacted)
        self._dump_exchange(final, redacted, result.diffs)
        if self.recorder and not final.get("disconnect"):  # the answer goes on after the client left: sides settle later
            sides = self._control("collect", {"seq": final["seq"], "attempt": 1})["sides"]
            rules = self._rules_for(final)
            result.diffs += self._compare_sides(final["seq"], final.get("step", ""), sides,
                                                rules.get("sse_unordered", False) or rules.get("side_unordered", False))
            result.sides = list(self._side_checks)
        result.ok = not result.diffs
        return result

    @staticmethod
    def _cookie_values(set_cookies):
        out = {}
        for item in set_cookies or []:
            pair = item.split(";", 1)[0]
            name, _, value = pair.partition("=")
            if value:
                out[name.strip()] = value.strip()
        return out

    def _learn_cookies(self, exchange, resp):
        """Recorded cookie placeholder -> cookie value the target set (e.g. an access token the
        flow later sends as a Bearer header)."""
        recorded = self._cookie_values(exchange["response"]["headers"].get("set-cookie"))
        actual = self._cookie_values(resp.headers.get_list("set-cookie"))
        for name, value in recorded.items():
            if name in actual and PLACEHOLDER.fullmatch(value):
                self.bindings.map[value] = actual[name]

    def _track_csrf(self, exchange):
        for name, value in self._cookie_values(exchange["response"]["headers"].get("set-cookie")).items():
            if name.endswith("csrf_token"):
                self.recorded_csrf[exchange.get("actor", "")] = value

    def _rules_for(self, exchange):
        return normalize.for_request(self.rules, exchange["request"]["method"], exchange["request"]["path"], exchange.get("step", ""))

    def _dump_exchange(self, exchange, redacted, diffs):
        """PARITY_DUMP_STATE (a folder): the target's answer to a failed exchange, as redacted, beside the recording's."""
        import os
        import pathlib

        dump = os.environ.get("PARITY_DUMP_STATE")
        if not dump or not diffs:
            return
        folder = pathlib.Path(dump)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{exchange['seq']}-exchange.json").write_text(json.dumps(
            {"recorded": exchange["response"], "actual": redacted}, ensure_ascii=False, indent=1, default=str))

    def _compare(self, exchange, redacted):
        rules = self._rules_for(exchange)
        rec = normalize.normalize_response(exchange["response"], self.canon_rec, rules)
        act = normalize.normalize_response(redacted, self.canon_act, rules)
        return normalize.diff(rec, act)

    def _probe(self, exchange, redacted):
        """Compare without consuming variable numbers (used while polling)."""
        rules = self._rules_for(exchange)
        rec_canon, act_canon = copy.deepcopy(self.canon_rec), copy.deepcopy(self.canon_act)
        rec = normalize.normalize_response(exchange["response"], rec_canon, rules)
        act = normalize.normalize_response(redacted, act_canon, rules)
        return normalize.diff(rec, act)

    def run(self):
        results = []
        if self.recorder:
            self._control("capture", {"on": True})
        after_state = False
        background: dict[str, dict] = {}  # async name -> run in flight

        def join(step=None):
            for name in [n for n, r in background.items() if step is None or r["exchange"].get("step", "") != step]:
                results.append(self._join_async(background.pop(name)))

        verbose = bool(__import__("os").environ.get("PARITY_VERBOSE"))
        for group in self._groups():
            final = group[-1]
            if verbose:
                what = final.get("label") or final.get("name") or (final.get("request") or {}).get("path", "")
                print(f"  #{final.get('seq')} {final.get('type')} [{final.get('step', '')}] {what}"[:160], flush=True)
            join(final.get("step", ""))  # a background run is joined once the flow has left its step
            if final.get("type") == "exchange" and final.get("async"):
                time.sleep(min(final.get("gap_ms", 0) / 1000, MAX_GAP))
                background[final["async"]] = self._start_async(final)
                continue
            if final.get("wait") in background:
                background[final["wait"]]["first"].wait(60)
            if final.get("type") == "state":
                results.append(self._check_state(final))
                after_state = True
                continue
            if final.get("type") == "action":
                results.append(self._run_action(final))
                if results[-1].error:
                    break
                continue
            req = final["request"]
            result = ExchangeResult(final["seq"], final.get("step", ""), req["method"], req["path"], final["response"]["status"], None, False)
            try:
                # Keep the client's think time: Dify behaves differently when two chat turns of one
                # conversation arrive within the same second (the new turn leaks into the history).
                # After a state check the target has already settled; the recorded gap there is mostly the
                # recording's own settling time, so it is not waited again.
                if not after_state:
                    time.sleep(min(group[0].get("gap_ms", 0) / 1000, MAX_GAP))
                after_state = False
                started = time.time()
                sides: list = []
                while True:
                    if self.recorder:
                        self._control("inflight", {"seq": final["seq"], "attempt": result.attempts})
                    try:
                        resp = self._send(final)
                    finally:
                        if self.recorder:
                            sides = self._control("inflight", {"seq": None})["sides"]
                    raw_body, redacted = _capture(resp, self.redactor)
                    result.actual_status = resp.status_code
                    if len(group) == 1 and not final.get("poll"):
                        break
                    if _settled(self._probe(final, redacted)) or time.time() - started > self.poll_timeout:
                        break
                    if resp.status_code >= 400 and resp.status_code != final["response"]["status"]:
                        break  # an error the recording never saw will not turn into the final state
                    result.attempts += 1
                    time.sleep(POLL_INTERVAL)
                # Learn ids only from a response of the recorded kind: an error body cannot be paired
                # with a success body without binding unrelated values.
                if resp.status_code == final["response"]["status"]:
                    self.bindings.learn_body(final["response"]["body"], raw_body)
                    # location: a redirect target; x-dify-catalog: the CLI API catalog's hash, sent back by every CLI call
                    for name in ("location", "x-dify-catalog"):
                        if name in final["response"]["headers"] and name in redacted["headers"]:
                            self.bindings.learn(final["response"]["headers"][name], redacted["headers"][name])
                    self._learn_cookies(final, resp)
                self._track_csrf(final)
                result.diffs = self._compare(final, redacted)
                self._dump_exchange(final, redacted, result.diffs)
                self._dump(final, redacted)
                if self.recorder:
                    rules = self._rules_for(final)
                    unordered = rules.get("sse_unordered", False) or rules.get("side_unordered", False)
                    result.diffs += self._compare_sides(final["seq"], final.get("step", ""), sides, unordered)
                    result.sides = list(self._side_checks)
                result.ok = not result.diffs
            except Exception as exc:  # noqa: BLE001 - reported per exchange
                result.error = f"{type(exc).__name__}: {exc}"
            results.append(result)
            if result.error:
                # A request that could not be built or sent means the learned values are broken;
                # later requests could hit the wrong resources, so stop here.
                for rest in self.exchanges[self.exchanges.index(final) + 1:]:
                    if rest.get("type") in ("action", "state"):
                        kind = "ACTION" if rest["type"] == "action" else "STATE"
                        results.append(ExchangeResult(rest["seq"], rest.get("step", ""), kind, rest.get("name") or rest.get("label", ""), 0,
                                                      None, False,
                                                      error=f"skipped: replay stopped after #{final['seq']}"))
                        continue
                    results.append(ExchangeResult(rest["seq"], rest.get("step", ""), rest["request"]["method"], rest["request"]["path"],
                                                  rest["response"]["status"], None, False, error=f"skipped: replay stopped after #{final['seq']}"))
                break
        join()
        results.sort(key=lambda r: r.seq)
        for client in self.clients.values():
            client.close()
        if self.recorder:
            self._control("capture", {"on": False})
        return results


def _short(value, limit=160):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


def write_report(flow: str, target: str, runs: list[tuple[Path, list[ExchangeResult]]], out_dir: Path | None = None) -> Path:
    out_dir = out_dir or config.REPORTS
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%y%m%d-%H%M")
    path = out_dir / f"parity-{stamp}-{flow}.md"
    lines = [f"# Parity report: {flow}", "", f"- Target: `{target}`", f"- Generated: {datetime.now().isoformat(timespec='seconds')}", ""]
    total_ok = total = 0
    for fixture, results in runs:
        ok = sum(r.ok for r in results)
        total_ok, total = total_ok + ok, total + len(results)
        lines += [f"## {fixture.parent.name}/{fixture.name}: {ok}/{len(results)} pass", "",
                  "| # | Step | Request | Status (rec → act) | Result |", "|---|---|---|---|---|"]
        for r in results:
            verdict = "pass" if r.ok else ("error" if r.error else f"fail ({len(r.diffs)} diff)")
            polls = f", {r.attempts} polls" if r.attempts > 1 else ""
            lines.append(f"| {r.seq} | {r.step or '-'} | `{r.method} {_short(r.path, 90)}` | {r.recorded_status} → {r.actual_status}{polls} | {verdict} |")
        failing = [r for r in results if not r.ok]
        if failing:
            lines += ["", "### Differences", ""]
            for r in failing:
                lines.append(f"- **#{r.seq} {r.method} {_short(r.path, 90)}**" + (f": {r.error}" if r.error else ""))
                for where, rec, act in r.diffs:
                    lines.append(f"  - `{where}`: recorded `{_short(rec)}` / actual `{_short(act)}`")
        lines.append("")
    lines.insert(4, f"- Result: **{total_ok}/{total} exchanges pass** ({'PASS' if total_ok == total else 'FAIL'})")
    path.write_text("\n".join(lines))
    return path
