"""Realtime collaboration on a workflow over socket.io (`/socket.io/`) [Hợp đồng: event names, payload fields and
acknowledgements as Dify 1.20.0 answers them, flow zt].

A browser connects with its console session cookie; a socket without a valid session is refused. `user_connect`
joins the socket to a workflow (an app of the account's workspace): the workflow's online users and its leader (the
earliest socket still there) go to everyone on it, `status` tells the new socket whether it leads. Collaboration and
graph events are relayed to the other sockets of the workflow; a resync request goes to the leader only. When the
leader leaves, a remaining socket leads.

Presence lives in Redis (one hash of sockets per workflow, the leader, each socket's workflow), so several ASGI
processes can serve the same workflow; socket.io's Redis manager relays their events.
"""

import json
import logging
import time

import socketio
from asgiref.sync import sync_to_async
from django.conf import settings

logger = logging.getLogger(__name__)

mgr = socketio.AsyncRedisManager(settings.REDIS_URL) if getattr(settings, "COLLABORATION_REDIS_MANAGER", True) else None
sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*", client_manager=mgr, logger=False, engineio_logger=False)

USERS = "workflow_online_users:{}"
LEADER = "workflow_leader:{}"
SOCKET = "ws_sid_map:{}"
TTL = 3600


def _kv():
    from core import kv

    return kv


def _cookie(environ: dict, name: str) -> str | None:
    for part in (environ.get("HTTP_COOKIE") or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def _account(environ: dict):
    from apps.accounts.models import Account
    from core import auth

    token = _cookie(environ, auth.ACCESS_COOKIE)
    session = auth.decode_access(token) if token else None
    if session is None:
        return None
    return Account.objects.filter(id=session.account_id).first()


def _workspace_app(account, workflow_id: str):
    """The app the socket joins: one of the account's current workspace (otherwise the join is unauthorized)."""
    import uuid

    from apps.applications.models import App
    from apps.workspaces.services import current_membership

    try:
        uuid.UUID(str(workflow_id))
    except ValueError:
        return None
    _, tenant, _ = current_membership(account.id)
    return App.objects.filter(id=workflow_id, tenant_id=tenant.id).first()


def _users(workflow_id: str) -> list[dict]:
    kv = _kv()
    raw = kv.client().hgetall(kv.key(USERS.format(workflow_id))) or {}
    users = [json.loads(v) for v in raw.values()]
    return sorted(users, key=lambda u: (u.get("connected_at") or 0, u.get("_order") or 0))


def _public(user: dict) -> dict:
    return {k: v for k, v in user.items() if not k.startswith("_")}


def _leader(workflow_id: str, users: list[dict]) -> str | None:
    """The workflow's leader: the socket that leads already, or else one of the sockets still there (Dify picks any of
    them; flow zt checks the handover with one socket left)."""
    kv = _kv()
    current = kv.client().get(kv.key(LEADER.format(workflow_id)))
    sids = [u["sid"] for u in users]
    if current in sids:
        return current
    leader = sids[-1] if sids else None
    if leader:
        kv.client().set(kv.key(LEADER.format(workflow_id)), leader, ex=TTL)
    else:
        kv.client().delete(kv.key(LEADER.format(workflow_id)))
    return leader


def _join(sid: str, workflow_id: str, user: dict) -> tuple[list[dict], str | None]:
    kv = _kv()
    client = kv.client()
    entry = {**user, "sid": sid, "connected_at": int(time.time()), "graph_active": True, "_order": time.time()}
    client.hset(kv.key(USERS.format(workflow_id)), sid, json.dumps(entry))
    client.expire(kv.key(USERS.format(workflow_id)), TTL)
    client.set(kv.key(SOCKET.format(sid)), json.dumps({"workflow_id": workflow_id, "user_id": user["user_id"]}), ex=TTL)
    users = _users(workflow_id)
    return users, _leader(workflow_id, users)


def _leave(sid: str) -> tuple[str | None, list[dict], str | None, str | None]:
    """(workflow, users left, leader now, leader before) of a socket that goes away."""
    kv = _kv()
    client = kv.client()
    raw = client.get(kv.key(SOCKET.format(sid)))
    if not raw:
        return None, [], None, None
    workflow_id = json.loads(raw)["workflow_id"]
    before = client.get(kv.key(LEADER.format(workflow_id)))
    client.hdel(kv.key(USERS.format(workflow_id)), sid)
    client.delete(kv.key(SOCKET.format(sid)))
    users = _users(workflow_id)
    return workflow_id, users, _leader(workflow_id, users), before


def _joined(sid: str) -> dict | None:
    kv = _kv()
    raw = kv.client().get(kv.key(SOCKET.format(sid)))
    return json.loads(raw) if raw else None


async def _online(workflow_id: str, users: list[dict], leader: str | None):
    await sio.emit("online_users", {"workflow_id": workflow_id, "users": [_public(u) for u in users], "leader": leader}, room=workflow_id)


@sio.event
async def connect(sid, environ, auth=None):
    account = await sync_to_async(_account, thread_sensitive=False)(environ)
    if account is None:
        logger.warning("Socket connect rejected: missing token (sid=%s)", sid)
        return False
    await sio.save_session(sid, {"user_id": str(account.id), "username": account.name, "avatar": account.avatar,
                                 "account_id": str(account.id)})
    return True


@sio.event
async def user_connect(sid, data):
    if not isinstance(data, dict) or not data.get("workflow_id"):
        return {"msg": "workflow_id is required"}, 400
    session = await sio.get_session(sid)
    from apps.accounts.models import Account

    account = await sync_to_async(Account.objects.filter(id=session["account_id"]).first, thread_sensitive=False)()
    app = await sync_to_async(_workspace_app, thread_sensitive=False)(account, data["workflow_id"]) if account else None
    if app is None:
        return {"msg": "unauthorized"}, 401
    workflow_id = str(app.id)
    await sio.enter_room(sid, workflow_id)
    user = {"user_id": session["user_id"], "username": session["username"], "avatar": session["avatar"]}
    users, leader = await sync_to_async(_join, thread_sensitive=False)(sid, workflow_id, user)
    await _online(workflow_id, users, leader)
    await sio.emit("status", {"isLeader": leader == sid}, to=sid)
    return {"msg": "connected", "user_id": session["user_id"], "sid": sid, "isLeader": leader == sid}


@sio.event
async def collaboration_event(sid, data):
    joined = await sync_to_async(_joined, thread_sensitive=False)(sid)
    if joined is None:
        return {"msg": "unauthorized"}, 401
    kind = data.get("type")  # a payload that is no object fails here and gets no acknowledgement, as on Dify
    if not kind:
        return {"msg": "invalid event type"}, 400
    session = await sio.get_session(sid)
    update = {"type": kind, "userId": session["user_id"], "data": data.get("data"), "timestamp": int(time.time())}
    if kind == "sync_request":
        return {"msg": "invalid sync_request"}, 400
    workflow_id = joined["workflow_id"]
    if kind == "graph_resync_request":
        users = await sync_to_async(_users, thread_sensitive=False)(workflow_id)
        leader = await sync_to_async(_leader, thread_sensitive=False)(workflow_id, users)
        if leader:
            await sio.emit("collaboration_update", update, to=leader)
        return {"msg": "graph_resync_request_forwarded"}, 200
    await sio.emit("collaboration_update", update, room=workflow_id, skip_sid=sid)
    return {"msg": "event_broadcasted"}, 200


@sio.event
async def graph_event(sid, data):
    if data is None:
        raise ValueError("graph_event without data")  # no acknowledgement, as on Dify
    joined = await sync_to_async(_joined, thread_sensitive=False)(sid)
    if joined is None:
        return {"msg": "unauthorized"}, 401
    await sio.emit("graph_update", data, room=joined["workflow_id"], skip_sid=sid)
    return {"msg": "graph_update_broadcasted"}, 200


@sio.event
async def get_online_user_avatars(sid, data):
    return {}


@sio.event
async def disconnect(sid, *args):
    workflow_id, users, leader, before = await sync_to_async(_leave, thread_sensitive=False)(sid)
    if workflow_id is None:
        return
    if leader and leader != before:
        # a new leader: every socket left on the workflow hears whether it leads now
        for user in users:
            await sio.emit("status", {"isLeader": user["sid"] == leader}, to=user["sid"])
    await _online(workflow_id, users, leader)
