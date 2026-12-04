"""Socket.io frames of a console page (realtime collaboration on a canvas, Phase 11 step 0).

A web flow keeps the frames its page sent and received over socket.io next to its request fixture
(`fixtures/<flow>/<recording>.sockets.json`), as shapes, never values:
  - an event: direction, `event <name>`, the key paths of its payload; for `collaboration_event` and
    `collaboration_update` the value of `type`, which says what the event is about;
  - an acknowledgement: direction, `ack`, the `msg` value and the key paths of the rest;
  - binary attachments (the canvas's Loro document updates of `graph_event`): `<binary>`;
  - Engine.IO open, connect and disconnect packets; pings and pongs are left out.

Comparison is like the requests' (webshape.py): the steps in order with the same names; inside a step the frames as a
multiset, except frames that follow the pointer or a timer (the `mouse_move` events and their acknowledgements, TIMED),
which count once.
"""

import json
import re
from collections import Counter

from .webshape import key_paths

_EVENT = re.compile(r"^4([25])(\d+-)?(\d*)(\[.*)$", re.S)  # 42 event, 45 binary event (with "<n>-"), ack id digits
_ACK = re.compile(r"^4([36])(\d*)(\[.*)$", re.S)  # 43 ack, 46 binary ack
# the pointer's events and the acknowledgement every relayed collaboration event gets ("event_broadcasted"): how many
# depends on how the pointer moved
TIMED = ("event collaboration_event mouse_move", "event collaboration_update mouse_move", "ack event_broadcasted")
DISCRIMINATORS = ("type",)


def shape(direction: str, payload) -> str | None:
    """The shape of one frame, or None for frames that carry nothing of the protocol (pings, pongs)."""
    arrow = "->" if direction == "send" else "<-"
    if isinstance(payload, (bytes, bytearray)):
        return f"{arrow} <binary>"
    text = str(payload)
    if text in ("2", "3", "2probe", "3probe", "5", "6"):
        return None
    if text.startswith("0"):
        return f"{arrow} open"
    if text.startswith("40"):
        return f"{arrow} connect"
    if text.startswith("41"):
        return f"{arrow} disconnect"
    match = _EVENT.match(text)
    if match:
        body = json.loads(match.group(4))
        name = body[0] if body else ""
        data = body[1] if len(body) > 1 else None
        label = f"{arrow} event {name}"
        if isinstance(data, dict):
            for key in DISCRIMINATORS:
                if isinstance(data.get(key), str):
                    label += f" {data[key]}"
        fields = ",".join(sorted(key_paths(data))) if isinstance(data, (dict, list)) else type(data).__name__
        return f"{label} [{fields}]"
    match = _ACK.match(text)
    if match:
        body = json.loads(match.group(3))
        first = body[0] if body else None
        msg = first.get("msg") if isinstance(first, dict) else None
        rest = ",".join(sorted(k for k in key_paths(first) if k != "msg")) if isinstance(first, (dict, list)) else ""
        return f"{arrow} ack {msg or ''} [{rest}]".replace("  ", " ")
    return f"{arrow} <unknown {text[:2]}>"


def _timed(signature: str) -> bool:
    return any(t in signature for t in TIMED)


def steps(frames: list[dict]) -> list[tuple[str, Counter]]:
    """[(step, Counter of shapes)] in step order; timed shapes count once."""
    out: list[tuple[str, Counter]] = []
    for frame in frames:
        if not out or out[-1][0] != frame["step"]:
            out.append((frame["step"], Counter()))
        counter = out[-1][1]
        sig = frame["shape"]
        if _timed(sig):
            counter[sig] = 1
        else:
            counter[sig] += 1
    return out


def compare(expected: list[dict], actual: list[dict]) -> list[str]:
    exp, act = steps(expected), steps(actual)
    diffs = []
    names_e, names_a = [s for s, _ in exp], [s for s, _ in act]
    if names_e != names_a:
        diffs.append(f"socket steps differ: {names_e} / {names_a}")
        return diffs
    for (step, ce), (_, ca) in zip(exp, act):
        for sig in sorted(set(ce) | set(ca)):
            if ce[sig] != ca[sig]:
                diffs.append(f"[{step}] {sig}: expected x{ce[sig]}, got x{ca[sig]}")
    return diffs


def describe(frames: list[dict]) -> str:
    lines = []
    for step, counter in steps(frames):
        lines.append(f"- {step}")
        for sig, n in sorted(counter.items()):
            lines.append(f"    {sig}" + (f"  (x{n})" if n > 1 else ""))
    return "\n".join(lines)
