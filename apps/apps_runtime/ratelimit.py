"""Concurrent answers per app: the app's max_active_requests, with the deployment defaults.

The limit is the app's own value when it has one, else APP_DEFAULT_ACTIVE_REQUESTS; a non-zero
APP_MAX_ACTIVE_REQUESTS caps it for every app. 0 means no limit. Each answer holds a slot (a field
of a Redis hash per app) from before its conversation and message are made until it ends; slots
older than ACTIVE_SECONDS are freed (a process that died while answering).

Measured on Dify 1.20.0 (flow t, chat:rate-limit): with the app's limit at 1, a second request
while the first one streams is answered 400 invalid_param "Too many requests. Please try again
later. The current maximum concurrent requests allowed for <app id> is 1.", from the debugger
(streaming) and from the Service API (blocking). The slot is free again once the first answer is
stopped.
"""

import time
import uuid

from django.conf import settings

from core import kv
from core.errors import ApiError

ACTIVE_SECONDS = 600

# Drop stale slots, refuse when the app is full, else take a slot (one atomic step).
ENTER = """
local stale = tonumber(ARGV[1]) - tonumber(ARGV[2])
local fields = redis.call('HGETALL', KEYS[1])
for i = 1, #fields, 2 do
  if tonumber(fields[i + 1]) < stale then redis.call('HDEL', KEYS[1], fields[i]) end
end
if redis.call('HLEN', KEYS[1]) >= tonumber(ARGV[3]) then return 0 end
redis.call('HSET', KEYS[1], ARGV[4], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""


def limit_for(max_active_requests: int | None) -> int:
    limit = max_active_requests or settings.APP_DEFAULT_ACTIVE_REQUESTS or 0
    cap = settings.APP_MAX_ACTIVE_REQUESTS or 0
    if cap:
        limit = min(limit, cap) if limit else cap
    return limit


def _key(app_id) -> str:
    return kv.key(f"app_active_requests:{app_id}")


def enter(app) -> str | None:
    """Take a slot for one answer of `app`; None when the app has no limit."""
    limit = limit_for(app.max_active_requests)
    if not limit:
        return None
    slot = uuid.uuid4().hex
    if not kv.client().eval(ENTER, 1, _key(app.id), int(time.time()), ACTIVE_SECONDS, limit, slot):
        raise ApiError(400, "invalid_param", "Too many requests. Please try again later. The current maximum concurrent "
                                             f"requests allowed for {app.id} is {limit}.")
    return slot


def leave(app, slot: str | None):
    if slot:
        kv.client().hdel(_key(app.id), slot)
