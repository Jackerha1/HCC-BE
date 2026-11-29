"""Replay a recorded flow against a target base URL and compare every response.

For each recorded exchange the replayer rebuilds the request with values learned so far
(ids, tokens and hashes the target returned in earlier responses, the new run nonce and the
local secrets), sends it, normalises both the recorded and the actual response with the same
rules, and records the differences. Consecutive exchanges marked as polls (same step) are
replayed as one wait: the request is repeated until the target reaches the recorded final state.
"""

import copy
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import httpx

from . import config, fixtures, normalize
from .redact import PLACEHOLDER, Redactor, load_vault

POLL_INTERVAL = 2.0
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

    def apply(self, value):
        if isinstance(value, str):
            value = self._replace(value, self.map)
            if self.vault and "{{secret:h:" in value:
                value = self._replace(self._replace(value, self.vault), self.map)
            return value
        if isinstance(value, list):
            return [self.apply(v) for v in value]
        if isinstance(value, dict):
            return {self.apply(k): self.apply(v) for k, v in value.items()}
        return value

    def _score(self, recorded: dict, actual: dict) -> int:
        """How many scalar fields agree once known values are translated (used to align lists)."""
        score = 0
        for key in recorded.keys() & actual.keys():
            r, a = recorded[key], actual[key]
            if isinstance(r, (str, int, float)) and not isinstance(r, bool) and self.apply(r) == a:
                score += 1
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

    def _learn_text(self, recorded: str, actual: str):
        # Translate what is already known (run nonce, learned ids, secrets) first, so the literal
        # parts of the recorded string line up with the actual one; unknown values stay as they were.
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
        return {"content": json.dumps(bindings.apply(body["value"]), ensure_ascii=False).encode()}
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


def _unbound(value) -> list:
    text = json.dumps(value, ensure_ascii=False)
    return sorted(set(PLACEHOLDER.findall(text)))


class Replayer:
    def __init__(self, target: str, fixture: Path, poll_timeout: float = 600):
        self.meta, self.exchanges = fixtures.read_fixture(fixture)
        self.fixture = fixture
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
        self.clients: dict[str, httpx.Client] = {}
        # Placeholder of the csrf_token cookie each actor held at record time. A recorded
        # X-CSRF-Token equal to it is replaced by the target's cookie; any other recorded value
        # (a deliberately wrong token) is sent as recorded.
        self.recorded_csrf: dict[str, str] = {}

    def _client(self, actor: str) -> httpx.Client:
        """One cookie jar per actor, as in the recording."""
        if actor not in self.clients:
            self.clients[actor] = httpx.Client(base_url=self.target, timeout=httpx.Timeout(600, connect=10), follow_redirects=False)
        return self.clients[actor]

    def _groups(self):
        group = []
        for exchange in self.exchanges:
            if (group and exchange.get("poll") and group[-1].get("poll") and exchange.get("step") == group[-1].get("step")
                    and exchange["request"]["path"] == group[-1]["request"]["path"]):
                group.append(exchange)
                continue
            if group:
                yield group
            group = [exchange]
        if group:
            yield group

    def _send(self, exchange):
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
        return client.request(req["method"], path, params=params, headers=headers, **payload)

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

    def _compare(self, exchange, redacted):
        rec = normalize.normalize_response(exchange["response"], self.canon_rec, self.rules)
        act = normalize.normalize_response(redacted, self.canon_act, self.rules)
        return normalize.diff(rec, act)

    def _probe(self, exchange, redacted):
        """Compare without consuming variable numbers (used while polling)."""
        rec_canon, act_canon = copy.deepcopy(self.canon_rec), copy.deepcopy(self.canon_act)
        rec = normalize.normalize_response(exchange["response"], rec_canon, self.rules)
        act = normalize.normalize_response(redacted, act_canon, self.rules)
        return normalize.diff(rec, act)

    def run(self):
        results = []
        for group in self._groups():
            final = group[-1]
            req = final["request"]
            result = ExchangeResult(final["seq"], final.get("step", ""), req["method"], req["path"], final["response"]["status"], None, False)
            try:
                # Keep the client's think time: Dify behaves differently when two chat turns of one
                # conversation arrive within the same second (the new turn leaks into the history).
                time.sleep(min(group[0].get("gap_ms", 0) / 1000, MAX_GAP))
                started = time.time()
                while True:
                    resp = self._send(final)
                    raw_body, redacted = _capture(resp, self.redactor)
                    result.actual_status = resp.status_code
                    if len(group) == 1 and not final.get("poll"):
                        break
                    if not self._probe(final, redacted) or time.time() - started > self.poll_timeout:
                        break
                    if resp.status_code >= 400 and resp.status_code != final["response"]["status"]:
                        break  # an error the recording never saw will not turn into the final state
                    result.attempts += 1
                    time.sleep(POLL_INTERVAL)
                # Learn ids only from a response of the recorded kind: an error body cannot be paired
                # with a success body without binding unrelated values.
                if resp.status_code == final["response"]["status"]:
                    self.bindings.learn(final["response"]["body"].get("value", final["response"]["body"].get("events")),
                                        raw_body.get("value", raw_body.get("events")))
                    for name in ("location",):
                        if name in final["response"]["headers"] and name in redacted["headers"]:
                            self.bindings.learn(final["response"]["headers"][name], redacted["headers"][name])
                    self._learn_cookies(final, resp)
                self._track_csrf(final)
                result.diffs = self._compare(final, redacted)
                result.ok = not result.diffs
            except Exception as exc:  # noqa: BLE001 - reported per exchange
                result.error = f"{type(exc).__name__}: {exc}"
            results.append(result)
            if result.error:
                # A request that could not be built or sent means the learned values are broken;
                # later requests could hit the wrong resources, so stop here.
                for rest in self.exchanges[self.exchanges.index(final) + 1:]:
                    results.append(ExchangeResult(rest["seq"], rest.get("step", ""), rest["request"]["method"], rest["request"]["path"],
                                                  rest["response"]["status"], None, False, error=f"skipped: replay stopped after #{final['seq']}"))
                break
        for client in self.clients.values():
            client.close()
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
