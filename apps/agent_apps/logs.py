"""Logs, messages and statistics of an agent app [Hợp đồng: answers recorded from Dify 1.20.0, flow zc].

Conversations are listed per source: the agent app's web app and API (`webapp:<app id>`) and, later, the workflow
nodes that run the agent. Statistics gather the daily charts of the app routes into one answer.
"""

from datetime import datetime
from decimal import Decimal

from django.db.models import Q
from pydantic import BaseModel, Field

from apps.applications import messages as views_msg
from apps.applications.models import App, Conversation, Message, MessageFeedback
from core.errors import ApiError
from core.ids import lookup_id
from core.payload import query
from core.timefmt import epoch, utcnow_seconds

from .models import Agent


def source_entry(app: App) -> dict:
    return {
        "id": f"webapp:{app.id}",
        "type": "webapp",
        "app_id": str(app.id),
        "app_name": app.name,
        "app_icon": app.icon,
        "app_icon_type": app.icon_type,
        "app_icon_background": app.icon_background,
        "node_id": None,
        "workflow_id": None,
        "workflow_version": None,
    }


def sources(agent: Agent, app: App) -> dict:
    entry = source_entry(app)
    return {
        "data": [entry],
        "groups": [{"type": "webapp", "label": "WEBAPP", "sources": [entry]}, {"type": "workflow", "label": "WORKFLOW", "sources": []}],
    }


class LogQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    keyword: str | None = None
    start: str | None = None
    end: str | None = None
    sort_by: str | None = None
    sort_order: str | None = None
    source: str | None = None
    sources: str | None = None
    status: str | None = None
    statuses: str | None = None


def _conversations(app: App):
    return Conversation.objects.filter(app_id=app.id, is_deleted=False).exclude(invoke_from="debugger")


def _status(messages) -> str:
    return "failed" if any(m.status == "error" for m in messages) else "success"


def _rates(message_ids: list, source: str) -> dict | None:
    """How a conversation's answers were rated by end users (`user`) or by operators (`admin`); None when unrated."""
    rows = MessageFeedback.objects.filter(message_id__in=message_ids, from_source=source)
    like, dislike = rows.filter(rating="like").count(), rows.filter(rating="dislike").count()
    return {"like": like, "dislike": dislike} if like or dislike else None


def _filtered(q: LogQuery, app: App):
    """The conversations a log query selects: by source, time range, keyword, in the asked order."""
    rows = _conversations(app)
    wanted = [s for s in (q.sources or q.source or "").split(",") if s]
    if wanted and source_entry(app)["id"] not in wanted:
        # the web app source holds every conversation of the agent app (web app and Service API); workflow
        # sources hold none until a workflow node runs the agent
        return rows.none()
    for value, lookup in ((q.start, "created_at__gte"), (q.end, "created_at__lte")):
        if value:
            try:
                rows = rows.filter(**{lookup: datetime.strptime(value, "%Y-%m-%d %H:%M")})
            except ValueError as exc:
                raise ApiError(400, "invalid_param", f"{value} is not a valid time.") from exc
    if q.keyword:
        matching = Message.objects.filter(app_id=app.id).filter(Q(query__icontains=q.keyword) | Q(answer__icontains=q.keyword))
        rows = rows.filter(Q(id__in=matching.values_list("conversation_id", flat=True)) | Q(name__icontains=q.keyword))
    field = "updated_at" if q.sort_by == "updated_at" else "created_at"
    descending = q.sort_order != "asc"
    return rows.order_by(f"{'-' if descending else ''}{field}", f"{'-' if descending else ''}id")


def conversations(request, agent: Agent, app: App) -> dict:
    q = query(request, LogQuery)
    rows = _filtered(q, app)
    total = rows.count()
    page = list(rows[(q.page - 1) * q.limit : q.page * q.limit])
    data = []
    for c in page:
        messages = list(Message.objects.filter(conversation_id=c.id).order_by("created_at"))
        first = messages[0] if messages else None
        ids = [m.id for m in messages]
        data.append(
            {
                "id": str(c.id),
                "conversation_id": str(c.id),
                "title": first.query if first else c.name,
                "end_user_id": str(c.from_end_user_id) if c.from_end_user_id else None,
                "message_count": len(messages),
                "status": _status(messages),
                "unread": c.read_at is None,
                "user_rate": _rates(ids, "user"),
                "operation_rate": _rates(ids, "admin"),
                "source": source_entry(app),
                "created_at": epoch(c.created_at),
                "updated_at": epoch(c.updated_at),
            }
        )
    return {"data": data, "page": q.page, "limit": q.limit, "total": total, "has_more": q.page * q.limit < total}


def _usage(message: Message) -> dict:
    meta = views_msg.usage_metadata(message) or {}
    return meta.get("usage") or {}


def conversation_messages(request, agent: Agent, app: App, conversation_id, account_id=None) -> dict:
    q = query(request, LogQuery)
    conversation = _conversations(app).filter(id=lookup_id(conversation_id)).first()
    if conversation is None:
        raise ApiError(404, "not_found", "Conversation Not Exists.")
    if conversation.read_at is None:
        Conversation.objects.filter(id=conversation.id).update(read_at=utcnow_seconds(), read_account_id=account_id)
    rows = Message.objects.filter(conversation_id=conversation.id)
    total = rows.count()
    page = rows.order_by("created_at")[(q.page - 1) * q.limit : q.page * q.limit]
    data = []
    for m in page:
        usage = _usage(m)
        data.append(
            {
                "id": str(m.id),
                "message_id": str(m.id),
                "conversation_id": str(m.conversation_id),
                "query": m.query,
                "answer": m.answer,
                "status": "failed" if m.status == "error" else "success",
                "error": m.error,
                "message_tokens": m.message_tokens,
                "answer_tokens": m.answer_tokens,
                "total_tokens": (m.message_tokens or 0) + (m.answer_tokens or 0),
                "total_price": usage.get("total_price", "0"),
                "currency": usage.get("currency", "USD"),
                "latency": m.provider_response_latency,
                "from_end_user_id": str(m.from_end_user_id) if m.from_end_user_id else None,
                "from_account_id": str(m.from_account_id) if m.from_account_id else None,
                "feedbacks": views_msg.feedback_list(m),
                "feedback_enabled": True,
                "created_at": epoch(m.created_at),
                "updated_at": epoch(m.updated_at),
            }
        )
    return {"data": data, "page": q.page, "limit": q.limit, "total": total, "has_more": q.page * q.limit < total}


def message_detail(app: App, message_id) -> dict:
    message = Message.objects.filter(id=lookup_id(message_id), app_id=app.id).first()
    if message is None:
        raise ApiError(404, "not_found", "Message Not Exists.")
    return views_msg.console_message(message)


def chat_history(app: App, conversation: Conversation, first_id, limit: int) -> dict:
    rows = Message.objects.filter(conversation_id=conversation.id).order_by("-created_at")
    if first_id:
        first = rows.filter(id=lookup_id(first_id)).first()
        if first is None:
            raise ApiError(404, "not_found", "First message not found")
        rows = rows.filter(created_at__lt=first.created_at)
    page = list(rows[: limit + 1])
    has_more = len(page) > limit
    return {"data": [views_msg.console_message(m) for m in reversed(page[:limit])], "limit": limit, "has_more": has_more}


class StatsQuery(BaseModel):
    start: str | None = None
    end: str | None = None
    source: str | None = None


def statistics(request, ctx, app: App) -> dict:
    """The daily charts of the app (all sources but the debugger, or only `api`) and their totals."""
    from apps.applications import console as app_console

    q = query(request, StatsQuery)
    source = q.source or "all"
    rows = app_console._stat_rows(app, request)
    if source == "api":
        rows = rows.filter(invoke_from="service-api")
    rows = list(rows)
    days = app_console._by_day(rows, ctx)
    charts: dict[str, list] = {
        k: []
        for k in (
            "daily_messages",
            "daily_conversations",
            "daily_end_users",
            "token_usage",
            "average_session_interactions",
            "user_satisfaction_rate",
            "average_response_time",
            "tokens_per_second",
        )
    }
    for day, items in days:
        conversations_of_day = {m.conversation_id for m in items}
        tokens = sum((m.message_tokens or 0) + (m.answer_tokens or 0) for m in items)
        price = sum((m.total_price for m in items if m.total_price is not None), Decimal(0))
        latency = sum(m.provider_response_latency or 0 for m in items)
        likes = MessageFeedback.objects.filter(message_id__in=[m.id for m in items], rating="like").count()
        charts["daily_messages"].append({"date": day, "message_count": len(items)})
        charts["daily_conversations"].append({"date": day, "conversation_count": len(conversations_of_day)})
        charts["daily_end_users"].append({"date": day, "terminal_count": len({m.from_end_user_id for m in items if m.from_end_user_id})})
        charts["token_usage"].append(
            {"date": day, "token_count": tokens, "total_price": str(price.normalize() if price else 0), "currency": "USD"}
        )
        charts["average_session_interactions"].append(
            {"date": day, "interactions": round(len(items) / max(len(conversations_of_day), 1), 2)}
        )
        charts["user_satisfaction_rate"].append({"date": day, "rate": round(likes * 1000 / max(len(items), 1), 2)})
        charts["average_response_time"].append({"date": day, "latency": round(latency / len(items) * 1000, 4)})
        charts["tokens_per_second"].append(
            {"date": day, "tps": round(sum(m.answer_tokens or 0 for m in items) / latency, 4) if latency else 0.0}
        )
    total_tokens = sum((m.message_tokens or 0) + (m.answer_tokens or 0) for m in rows)
    total_price = sum((m.total_price for m in rows if m.total_price is not None), Decimal(0))
    latency = sum(m.provider_response_latency or 0 for m in rows)
    conversations_all = {m.conversation_id for m in rows}
    likes = MessageFeedback.objects.filter(message_id__in=[m.id for m in rows], rating="like").count()
    summary = {
        "total_messages": len(rows),
        "total_conversations": len(conversations_all),
        "total_end_users": len({m.from_end_user_id for m in rows if m.from_end_user_id}),
        "total_tokens": total_tokens,
        "total_price": str(total_price.normalize() if total_price else 0),
        "currency": "USD",
        "average_session_interactions": round(len(rows) / max(len(conversations_all), 1), 2) if rows else 0.0,
        "user_satisfaction_rate": round(likes * 1000 / max(len(rows), 1), 2) if rows else 0.0,
        "average_response_time": round(latency / len(rows) * 1000, 4) if rows else 0.0,
        "tokens_per_second": round(sum(m.answer_tokens or 0 for m in rows) / latency, 4) if latency else 0.0,
    }
    return {"source": source, "summary": summary, "charts": charts}
