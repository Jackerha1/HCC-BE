"""Redis access with the deployment's key prefix (REDIS_KEY_PREFIX)."""

import json
from functools import lru_cache

import redis
from django.conf import settings


@lru_cache(maxsize=1)
def client() -> redis.Redis:
    return redis.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        socket_connect_timeout=settings.REDIS_SOCKET_CONNECT_TIMEOUT,
        health_check_interval=settings.REDIS_HEALTH_CHECK_INTERVAL or 0,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
    )


def key(name: str) -> str:
    return f"{settings.REDIS_KEY_PREFIX}{name}"


def get_json(name: str):
    raw = client().get(key(name))
    return json.loads(raw) if raw else None


def set_json(name: str, value, ttl_seconds: int):
    client().set(key(name), json.dumps(value), ex=max(int(ttl_seconds), 1))


def delete(name: str):
    client().delete(key(name))
