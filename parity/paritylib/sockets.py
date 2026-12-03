"""Socket.io steps of the harness (realtime collaboration on a workflow, flow zt).

Dify serves its collaboration events over socket.io (`/socket.io/`, the `api_websocket` service behind
nginx); a browser signs in with its console session cookie. A flow driver records a socket step with
`script(c, label, ops, actors)`: the harness runs a fixed script of socket operations, with one socket.io
client per actor (each with that actor's console cookies), and logs every event each client receives and
every acknowledgement a call gets. The log is stored in the fixture as an action; replay runs the same
script against its target with the replay's own sessions of those actors and compares the two logs.

Operations (tuples):
  ("connect", sock, session)             open socket `sock` with the console cookies of the flow actor `session`
                                         ("" is the flow's main actor); one actor may hold several sockets
  ("connect-anonymous", sock)            open a socket without cookies
  ("call", actor, event, payload[, s])   emit and wait for the acknowledgement (timeout s, default 5)
  ("emit", actor, event, payload)        emit without waiting
  ("wait", seconds)                      let events arrive
  ("disconnect", actor)

Comparison: events are grouped by the operation they arrived after (the order of two clients' events
within one operation depends on scheduling); within one actor of one operation, events keep their order.
Socket session ids (20 letters, digits, - and _), epoch timestamps and UUIDs are numbered by first
appearance on each side, so references between events (the leader's sid, a user's id) are still compared.
"""

import json
import re
import threading
import time

PAUSE = 0.6  # seconds after each operation, for the events it causes to arrive
SID = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{20}(?![A-Za-z0-9_-])")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EPOCH = re.compile(r"(?<![0-9])1[6-9][0-9]{8}(?:\.[0-9]+)?(?![0-9])")


class SocketMismatch(AssertionError):
    pass


def run_script(base_url: str, cookies: dict[str, str], ops: list) -> list[dict]:
    import socketio

    clients: dict = {}
    log: list[dict] = []
    lock = threading.Lock()
    position = {"op": -1}

    def make(actor: str):
        client = socketio.Client(reconnection=False)

        @client.on("*")
        def _any(event, *data):
            with lock:
                log.append({"op": position["op"], "actor": actor, "event": event, "data": list(data)})

        @client.on("disconnect")
        def _gone(*args):
            with lock:
                log.append({"op": position["op"], "actor": actor, "event": "<disconnected>", "data": [str(a) for a in args]})

        return client

    for index, op in enumerate(ops):
        position["op"] = index
        kind = op[0]
        if kind in ("connect", "connect-anonymous"):
            actor = op[1]
            client = make(actor)
            clients[actor] = client
            session = op[2] if len(op) > 2 else ""
            headers = {"Cookie": cookies.get(session, "")} if kind == "connect" else {}
            try:
                client.connect(base_url, headers=headers, transports=["websocket"], wait_timeout=10)
                entry = {"op": index, "actor": actor, "event": "<connected>"}
            except Exception as exc:  # noqa: BLE001 - socketio raises ConnectionError with the server's reason
                entry = {"op": index, "actor": actor, "event": "<connect_error>", "data": [str(exc)]}
                clients.pop(actor, None)
            with lock:
                log.append(entry)
        elif kind == "call":
            actor, event, payload = op[1], op[2], op[3]
            timeout = op[4] if len(op) > 4 else 5
            client = clients.get(actor)
            if client is None:
                ack = "<not connected>"
            else:
                try:
                    ack = client.call(event, payload, timeout=timeout)
                except Exception as exc:  # noqa: BLE001 - a call the server never acknowledges times out
                    ack = f"<{type(exc).__name__}>"
            with lock:
                log.append({"op": index, "actor": actor, "call": event, "ack": ack})
        elif kind == "emit":
            client = clients.get(op[1])
            if client is not None:
                client.emit(op[2], op[3])
        elif kind == "wait":
            time.sleep(op[1])
            continue
        elif kind == "disconnect":
            client = clients.pop(op[1], None)
            if client is not None:
                client.disconnect()
        time.sleep(PAUSE)
    position["op"] = len(ops)
    for client in clients.values():
        client.disconnect()
    time.sleep(PAUSE)
    # Closing the sockets left at the end is one step: what a socket still open hears from another one closing first
    # depends on the order the closes reach the server (zt self-replay into Dify, join script), so only the closes
    # themselves are kept.
    # Likewise a socket that is closing may still hear the presence broadcast its own leave causes (zt self-replay,
    # leader script): for the actor of a close, only the close is kept.
    closing = {(i, op[1]) for i, op in enumerate(ops) if op[0] == "disconnect"}
    return [e for e in log if (e["op"] < len(ops) or e.get("event") == "<disconnected>")
            and ((e["op"], e["actor"]) not in closing or e.get("event") == "<disconnected>")]


def canonical(log: list[dict]) -> list:
    """Number sids, UUIDs and timestamps by first appearance; group events by operation and actor."""
    numbers: dict[str, dict[str, int]] = {"sid": {}, "uuid": {}}

    def label(kind: str, value: str) -> str:
        table = numbers[kind]
        table.setdefault(value, len(table) + 1)
        return f"<{kind}:{table[value]}>"

    def walk(value):
        if isinstance(value, dict):
            return {k: walk(v) for k, v in sorted(value.items())}
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return "<epoch>" if EPOCH.fullmatch(str(value)) else value
        if isinstance(value, str):
            text = UUID.sub(lambda m: label("uuid", m.group(0)), value)
            text = SID.sub(lambda m: label("sid", m.group(0)), text)
            return EPOCH.sub("<epoch>", text)
        return value

    groups: dict[tuple, list] = {}
    for entry in log:
        key = (entry["op"], entry["actor"])
        body = {k: v for k, v in entry.items() if k not in ("op", "actor")}
        groups.setdefault(key, []).append(walk(body))
    return [{"op": op, "actor": actor, "entries": entries} for (op, actor), entries in sorted(groups.items())]


def _cookie_header(jar) -> str:
    return "; ".join(f"{name}={value}" for name, value in jar.items())


def socket_action(args: dict, runner=None) -> list:
    cookies = {actor: _cookie_header(runner._client(actor).cookies) for actor in args.get("sessions") or []}
    # through JSON, as the recording was stored: an acknowledgement with a status arrives as a tuple, recorded as a list
    got = json.loads(json.dumps(canonical(run_script(runner.target, cookies, args["ops"]))))
    expect = args.get("expect") or []
    if got != expect:
        lines = []
        for want, have in zip(expect, got):
            if want != have:
                lines.append(f"op {want['op']} {want['actor']}: recorded {json.dumps(want['entries'], ensure_ascii=False)[:600]}"
                             f" / target {json.dumps(have['entries'], ensure_ascii=False)[:600]}")
        if len(expect) != len(got):
            lines.append(f"{len(expect)} groups recorded, {len(got)} on the target")
        raise SocketMismatch(f"socket step {args.get('label')}: " + " | ".join(lines[:6]))
    return got


ACTIONS = {"socket": socket_action}


def script(c, label: str, ops: list, sessions: dict) -> list:
    """Run a socket script on the recorded target and record it. sessions: flow actor name ("" for the main
    actor) -> the FlowClient signed in as that actor."""
    cookies = {name: _cookie_header(client.http.cookies) for name, client in sessions.items()}
    got = canonical(run_script(c.base_url, cookies, ops))
    c.action("socket", {"label": label, "ops": ops, "sessions": sorted(sessions), "expect": got})
    return got
