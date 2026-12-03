"""Comments on a workflow canvas [Hợp đồng: routes, fields and messages as Dify 1.20.0 answers them, flow zt].

A comment sits at a position of the canvas; it has replies and mentions of workspace members (a mention of anyone else
is dropped). A member that the comment itself, or a reply, newly mentions gets the mention mail. Editing a comment
with `mentioned_user_ids` replaces its own mentions (the replies keep theirs); leaving the field out keeps them. The
list is newest first and carries counts and participants (the author, then everyone mentioned, then the repliers);
the detail carries every mention and the replies least recently changed first. Resolving twice keeps the first resolution.
"""

from django.conf import settings
from django.db import transaction
from pydantic import BaseModel

from apps.accounts.models import Account
from apps.accounts.services import avatar_url
from apps.applications.views import get_app
from apps.workspaces import services as workspaces
from apps.workspaces.models import TenantAccountJoin
from core.errors import not_found
from core.http import console, no_content, ok
from core.ids import lookup_id, uuid7
from core.payload import body
from core.timefmt import epoch, utcnow

from . import tasks
from .models import WorkflowComment, WorkflowCommentMention, WorkflowCommentReply


class CommentCreatePayload(BaseModel):
    content: str
    position_x: float
    position_y: float
    mentioned_user_ids: list[str] | None = None


class CommentUpdatePayload(BaseModel):
    content: str
    position_x: float | None = None
    position_y: float | None = None
    mentioned_user_ids: list[str] | None = None


class ReplyPayload(BaseModel):
    content: str
    mentioned_user_ids: list[str] | None = None


def _accounts(ids) -> dict:
    return {a.id: a for a in Account.objects.filter(id__in=set(ids))}


def _account(account) -> dict | None:
    if account is None:
        return None
    return {"id": str(account.id), "name": account.name, "email": account.email, "avatar_url": avatar_url(account.avatar)}


def _comment(ctx, app, comment_id) -> WorkflowComment:
    row = WorkflowComment.objects.filter(id=lookup_id(comment_id), tenant_id=ctx.tenant.id, app_id=app.id).first()
    if row is None:
        raise not_found("Comment not found")
    return row


def _reply(comment, reply_id) -> WorkflowCommentReply:
    row = WorkflowCommentReply.objects.filter(id=lookup_id(reply_id), comment=comment).first()
    if row is None:
        raise not_found("Reply not found")
    return row


def _members(ctx, ids) -> list:
    """The ids of workspace members among `ids`, in the order given, once each."""
    wanted = [lookup_id(i) for i in ids or []]
    found = {str(a) for a in TenantAccountJoin.objects.filter(tenant_id=ctx.tenant.id, account_id__in=wanted)
             .values_list("account_id", flat=True)}
    out = []
    for i in wanted:
        if i in found and i not in out:
            out.append(i)
    return out


def _mention(ctx, app, comment, ids, reply=None, content=""):
    """Replace the mentions of the comment itself (or of one reply) with `ids` (members only) and mail the members that
    one did not mention before, other than the author: an edit that keeps a mention mails no one, and a reply mailing a
    member the comment already mentions still mails them (flow zt)."""
    users = _members(ctx, ids)
    own = WorkflowCommentMention.objects.filter(comment=comment, reply=reply) if reply is not None else \
        WorkflowCommentMention.objects.filter(comment=comment, reply__isnull=True)
    before = {str(u) for u in own.values_list("mentioned_user_id", flat=True)}
    own.delete()
    for user in users:
        WorkflowCommentMention.objects.create(id=uuid7(), comment=comment, reply=reply, mentioned_user_id=user)
    fresh = [u for u in users if u not in before and u != str(ctx.account.id)]
    if not fresh:
        return
    url = f"{settings.CONSOLE_WEB_URL.rstrip('/')}/app/{app.id}/workflow"
    for account in _accounts(fresh).values():
        args = (account.interface_language or "en-US", account.email, account.name, ctx.account.name, app.name, content, url)
        transaction.on_commit(lambda a=args: tasks.send_workflow_comment_mention_email_task.delay(*a))


def _list_item(row, mentions, replies, accounts) -> dict:
    people = [row.created_by, *[m.mentioned_user_id for m in mentions], *[r.created_by for r in replies]]
    seen, participants = set(), []
    for person in people:
        if person not in seen and person in accounts:
            seen.add(person)
            participants.append(_account(accounts[person]))
    return {**_head(row, accounts), "mention_count": len(mentions), "reply_count": len(replies), "participants": participants}


def _head(row, accounts) -> dict:
    return {"id": str(row.id), "position_x": row.position_x, "position_y": row.position_y, "content": row.content,
            "created_by": str(row.created_by), "created_by_account": _account(accounts.get(row.created_by)),
            "created_at": epoch(row.created_at), "updated_at": epoch(row.updated_at), "resolved": row.resolved,
            "resolved_at": epoch(row.resolved_at), "resolved_by": str(row.resolved_by) if row.resolved_by else None,
            "resolved_by_account": _account(accounts.get(row.resolved_by)) if row.resolved_by else None}


def _detail(row) -> dict:
    mentions = list(WorkflowCommentMention.objects.filter(comment=row).order_by("id"))
    # least recently changed first: an edited reply moves to the end (probed on Dify: A, B -> edit A -> B, A)
    replies = list(WorkflowCommentReply.objects.filter(comment=row).order_by("updated_at", "created_at", "id"))
    accounts = _accounts([row.created_by, row.resolved_by, *[m.mentioned_user_id for m in mentions], *[r.created_by for r in replies]])
    return {**_head(row, accounts),
            "mentions": [{"mentioned_user_id": str(m.mentioned_user_id), "reply_id": str(m.reply_id) if m.reply_id else None,
                          "mentioned_user_account": _account(accounts.get(m.mentioned_user_id))} for m in mentions],
            "replies": [{"id": str(r.id), "content": r.content, "created_by": str(r.created_by),
                         "created_by_account": _account(accounts.get(r.created_by)), "created_at": epoch(r.created_at)}
                        for r in replies]}


@console
def comments(request, ctx, app_id):
    app = get_app(ctx, app_id)
    if request.method == "GET":
        rows = list(WorkflowComment.objects.filter(tenant_id=ctx.tenant.id, app_id=app.id).order_by("-created_at", "-id"))
        mentions, replies = {}, {}
        for m in WorkflowCommentMention.objects.filter(comment__in=rows).order_by("id"):
            mentions.setdefault(m.comment_id, []).append(m)
        for r in WorkflowCommentReply.objects.filter(comment__in=rows).order_by("created_at", "id"):
            replies.setdefault(r.comment_id, []).append(r)
        people = [p for row in rows for p in (row.created_by, row.resolved_by)]
        people += [m.mentioned_user_id for ms in mentions.values() for m in ms] + [r.created_by for rs in replies.values() for r in rs]
        accounts = _accounts(p for p in people if p)
        return ok({"data": [_list_item(row, mentions.get(row.id, []), replies.get(row.id, []), accounts) for row in rows]})
    payload = body(request, CommentCreatePayload)
    with transaction.atomic():
        row = WorkflowComment.objects.create(id=uuid7(), tenant_id=ctx.tenant.id, app_id=app.id, position_x=payload.position_x,
                                             position_y=payload.position_y, content=payload.content, created_by=ctx.account.id)
        _mention(ctx, app, row, payload.mentioned_user_ids, content=payload.content)
    return ok({"id": str(row.id), "created_at": epoch(row.created_at)}, status=201)


@console
def mention_users(request, ctx, app_id):
    get_app(ctx, app_id)
    return ok({"users": [{**member, "roles": []} for member in workspaces.members(ctx.tenant.id)]})


@console
def comment(request, ctx, app_id, comment_id):
    app = get_app(ctx, app_id)
    row = _comment(ctx, app, comment_id)
    if request.method == "GET":
        return ok(_detail(row))
    if request.method == "DELETE":
        row.delete()
        return no_content()
    payload = body(request, CommentUpdatePayload)
    with transaction.atomic():
        row.content = payload.content
        if payload.position_x is not None:
            row.position_x = payload.position_x
        if payload.position_y is not None:
            row.position_y = payload.position_y
        row.updated_at = utcnow()
        row.save(update_fields=["content", "position_x", "position_y", "updated_at"])
        if payload.mentioned_user_ids is not None:
            _mention(ctx, app, row, payload.mentioned_user_ids, content=payload.content)
    return ok({"id": str(row.id), "updated_at": epoch(row.updated_at)})


@console
def resolve(request, ctx, app_id, comment_id):
    row = _comment(ctx, get_app(ctx, app_id), comment_id)
    if not row.resolved:
        row.resolved, row.resolved_at, row.resolved_by = True, utcnow(), ctx.account.id
        row.updated_at = row.resolved_at
        row.save(update_fields=["resolved", "resolved_at", "resolved_by", "updated_at"])
    return ok({"id": str(row.id), "resolved": row.resolved, "resolved_at": epoch(row.resolved_at),
               "resolved_by": str(row.resolved_by) if row.resolved_by else None})


@console
def replies(request, ctx, app_id, comment_id):
    app = get_app(ctx, app_id)
    row = _comment(ctx, app, comment_id)
    payload = body(request, ReplyPayload)
    with transaction.atomic():
        reply = WorkflowCommentReply.objects.create(id=uuid7(), comment=row, content=payload.content, created_by=ctx.account.id)
        _mention(ctx, app, row, payload.mentioned_user_ids, reply=reply, content=payload.content)
    return ok({"id": str(reply.id), "created_at": epoch(reply.created_at)}, status=201)


@console
def reply(request, ctx, app_id, comment_id, reply_id):
    app = get_app(ctx, app_id)
    row = _comment(ctx, app, comment_id)
    if request.method == "DELETE":
        _reply(row, reply_id).delete()
        return no_content()
    payload = body(request, ReplyPayload)
    item = _reply(row, reply_id)
    with transaction.atomic():
        item.content, item.updated_at = payload.content, utcnow()
        item.save(update_fields=["content", "updated_at"])
        if payload.mentioned_user_ids is not None:
            _mention(ctx, app, row, payload.mentioned_user_ids, reply=item, content=payload.content)
    return ok({"id": str(item.id), "updated_at": epoch(item.updated_at)})
