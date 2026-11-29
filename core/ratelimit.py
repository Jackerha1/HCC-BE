"""Counters in Redis for the console's per-email and per-account limits."""

from . import kv


def hits(name: str) -> int:
    value = kv.client().get(kv.key(f"rate_limit:{name}"))
    return int(value) if value else 0


def hit(name: str, window_seconds: int) -> int:
    """Count one more event; the window starts at the first event (works on Redis 6, no EXPIRE NX)."""
    key = kv.key(f"rate_limit:{name}")
    count = int(kv.client().incr(key))
    if count == 1:
        kv.client().expire(key, max(int(window_seconds), 1))
    return count


def reset(name: str):
    kv.client().delete(kv.key(f"rate_limit:{name}"))


def once_per(name: str, window_seconds: int) -> bool:
    """True the first time within the window, False afterwards."""
    return bool(kv.client().set(kv.key(f"rate_limit:{name}"), "1", ex=max(int(window_seconds), 1), nx=True))
