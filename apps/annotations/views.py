"""Annotation routes of the console and the Service API [Hợp đồng: paths, fields, job statuses and
error texts of Dify 1.20.0, flow x].

- the reply switch (enable/disable) always takes {score_threshold, embedding_provider_name,
  embedding_model_name} and answers {job_id, job_status: "waiting"}; the status route answers
  {job_id, job_status, error_msg} or 404 "The job does not exist."
- disabling a switch that is already off queues nothing: its status stays "waiting"
- lists are newest first: {data, has_more, limit, total, page}; export is {data} of every annotation
- a batch import takes a CSV file (header question,answer) and answers its record count
"""

import csv
import io
import uuid
from typing import Literal

from django.db.models import Q
from pydantic import BaseModel, TypeAdapter, ValidationError

from apps.applications.models import Conversation, Message
from core.errors import ApiError
from core.http import console, no_content, ok
from core.ids import lookup_id
from core.payload import body, json_body, validate
from core.timefmt import epoch, utcnow

from . import tasks
from .models import AppAnnotationHitHistory, AppAnnotationSetting, MessageAnnotation

NOT_FOUND = "Annotation not found"


class ReplyPayload(BaseModel):
    score_threshold: float
    embedding_provider_name: str
    embedding_model_name: str


class AnnotationReplyStatusQuery(BaseModel):
    action: Literal["enable", "disable"]


def item(row: MessageAnnotation) -> dict:
    return {"id": str(row.id), "question": row.question, "answer": row.content, "hit_count": row.hit_count,
            "created_at": epoch(row.created_at)}


def setting_dict(app) -> dict:
    from apps.datasets.models import DatasetCollectionBinding

    setting = AppAnnotationSetting.objects.filter(app_id=app.id).first()
    if setting is None:
        return {"enabled": False, "id": None, "score_threshold": None, "embedding_model": None}
    binding = DatasetCollectionBinding.objects.filter(id=setting.collection_binding_id).first()
    model = {"embedding_provider_name": binding.provider_name, "embedding_model_name": binding.model_name} if binding else {}
    return {"enabled": True, "id": str(setting.id), "score_threshold": setting.score_threshold, "embedding_model": model}


def _uuid(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------- shared


def switch(app, account_id, action: str, request) -> dict:
    payload = body(request, ReplyPayload)
    job_id = str(uuid.uuid4())
    tasks.set_status(action, job_id, "waiting")
    if action == "enable":
        tasks.enable_annotation_reply_task.delay(job_id, str(app.id), str(account_id), payload.score_threshold,
                                                 payload.embedding_provider_name, payload.embedding_model_name)
    elif AppAnnotationSetting.objects.filter(app_id=app.id).exists():
        tasks.disable_annotation_reply_task.delay(job_id, str(app.id))
    return {"job_id": job_id, "job_status": "waiting"}


def job_status(kind: str, job_id) -> dict:
    status = tasks.status(kind, str(job_id))
    if status is None:
        raise ApiError(404, "not_found", "The job does not exist.")
    return {"job_id": str(job_id), "job_status": status["status"], "error_msg": status.get("error") or ""}


def page_of(app, request) -> dict:
    page = max(int(request.GET.get("page") or 1), 1)
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    rows = MessageAnnotation.objects.filter(app_id=app.id)
    keyword = request.GET.get("keyword") or ""
    if keyword:
        rows = rows.filter(Q(question__icontains=keyword) | Q(content__icontains=keyword))
    total = rows.count()
    items = list(rows.order_by("-created_at", "-id")[(page - 1) * limit : page * limit])
    return {"data": [item(r) for r in items], "has_more": page * limit < total, "limit": limit, "total": total, "page": page}


def _index_later(row: MessageAnnotation, app):
    if AppAnnotationSetting.objects.filter(app_id=app.id).exists():
        tasks.add_annotation_to_index_task.delay(str(row.id), str(app.id))


def create(app, account_id, data: dict) -> MessageAnnotation:
    message_id = data.get("message_id")
    question = data.get("question")
    answer = data.get("answer") or data.get("content") or ""
    if message_id:
        message = Message.objects.filter(id=lookup_id(message_id), app_id=app.id).first() if _uuid(message_id) else None
        if message is None:
            raise ApiError(404, "not_found", "Message Not Exists.")
        row = MessageAnnotation.objects.filter(app_id=app.id, message_id=message.id).first()
        if row is None:
            row = MessageAnnotation(app_id=app.id, conversation_id=message.conversation_id, message_id=message.id, account_id=account_id)
        row.question, row.content = question or message.query, answer
        row.account_id = account_id
        row.save()
    else:
        if not question:
            raise ApiError(400, "invalid_param", "'question' is required when 'message_id' is not provided")
        row = MessageAnnotation.objects.create(app_id=app.id, question=question, content=answer, account_id=account_id)
    _index_later(row, app)
    return row


def update(app, annotation_id, data: dict) -> MessageAnnotation:
    row = MessageAnnotation.objects.filter(id=lookup_id(annotation_id), app_id=app.id).first() if _uuid(annotation_id) else None
    if row is None:
        raise ApiError(404, "not_found", NOT_FOUND)
    row.question = data.get("question", row.question)
    row.content = data.get("answer", row.content)
    row.updated_at = utcnow().replace(microsecond=0)
    row.save()
    if AppAnnotationSetting.objects.filter(app_id=app.id).exists():
        tasks.update_annotation_to_index_task.delay(str(row.id), str(app.id))
    return row


def delete(app, ids: list) -> None:
    ids = [str(i) for i in ids]
    MessageAnnotation.objects.filter(app_id=app.id, id__in=ids).delete()
    AppAnnotationHitHistory.objects.filter(app_id=app.id, annotation_id__in=ids).delete()
    if ids and AppAnnotationSetting.objects.filter(app_id=app.id).exists():
        tasks.delete_annotation_index_task.delay(ids, str(app.id))


def delete_one(app, annotation_id) -> None:
    row = MessageAnnotation.objects.filter(id=lookup_id(annotation_id), app_id=app.id).first() if _uuid(annotation_id) else None
    if row is None:
        raise ApiError(404, "not_found", NOT_FOUND)
    delete(app, [row.id])


# ------------------------------------------------------------------------------------- console


def _app(ctx, app_id):
    from apps.applications.views import get_app, require_editor

    require_editor(ctx)
    return get_app(ctx, app_id)


@console
def reply_switch(request, ctx, app_id, action):
    app = _app(ctx, app_id)
    validate(AnnotationReplyStatusQuery, {"action": action}, style="pydantic")
    return ok(switch(app, ctx.account.id, action, request))


@console
def reply_status(request, ctx, app_id, action, job_id):
    _app(ctx, app_id)
    validate(AnnotationReplyStatusQuery, {"action": action}, style="pydantic")
    return ok(job_status(action, job_id))


@console
def setting_get(request, ctx, app_id):
    return ok(setting_dict(_app(ctx, app_id)))


class SettingPayload(BaseModel):
    score_threshold: float


@console
def setting_update(request, ctx, app_id, annotation_setting_id):
    app = _app(ctx, app_id)
    payload = body(request, SettingPayload)
    setting = AppAnnotationSetting.objects.filter(id=annotation_setting_id, app_id=app.id).first()
    if setting is None:
        raise ApiError(404, "not_found", "App annotation not found")
    setting.score_threshold, setting.updated_user_id = payload.score_threshold, ctx.account.id
    setting.updated_at = utcnow().replace(microsecond=0)
    setting.save()
    return ok(setting_dict(app))


@console
def annotations_view(request, ctx, app_id):
    app = _app(ctx, app_id)
    if request.method == "GET":
        return ok(page_of(app, request))
    if request.method == "POST":
        return ok(item(create(app, ctx.account.id, json_body(request) or {})), status=201)
    ids = request.GET.getlist("annotation_id")
    if ids:
        delete(app, [i for i in (_uuid(x) for x in ids) if i])
    else:
        delete(app, list(MessageAnnotation.objects.filter(app_id=app.id).values_list("id", flat=True)))
    return no_content()


@console
def annotation_view(request, ctx, app_id, annotation_id):
    app = _app(ctx, app_id)
    if request.method == "DELETE":
        delete_one(app, annotation_id)
        return no_content()
    return ok(item(update(app, annotation_id, json_body(request) or {})))


@console
def annotation_count(request, ctx, app_id):
    app = _app(ctx, app_id)
    return ok({"count": MessageAnnotation.objects.filter(app_id=app.id).count()})


@console
def annotation_export(request, ctx, app_id):
    app = _app(ctx, app_id)
    rows = MessageAnnotation.objects.filter(app_id=app.id).order_by("-created_at", "-id")
    return ok({"data": [item(r) for r in rows]})


@console
def hit_histories(request, ctx, app_id, annotation_id):
    app = _app(ctx, app_id)
    annotation = MessageAnnotation.objects.filter(id=annotation_id, app_id=app.id).first()
    if annotation is None:
        raise ApiError(404, "not_found", NOT_FOUND)
    page = max(int(request.GET.get("page") or 1), 1)
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    rows = AppAnnotationHitHistory.objects.filter(app_id=app.id, annotation_id=annotation.id)
    total = rows.count()
    items = rows.order_by("-created_at")[(page - 1) * limit : page * limit]
    data = [{"id": str(h.id), "source": h.source, "score": h.score, "question": h.question, "created_at": epoch(h.created_at),
             "match": h.annotation_question, "response": h.annotation_content} for h in items]
    return ok({"data": data, "has_more": page * limit < total, "limit": limit, "total": total, "page": page})


@console
def batch_import(request, ctx, app_id):
    app = _app(ctx, app_id)
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    if not (upload.name or "").lower().endswith(".csv"):
        raise ApiError(400, "invalid_param", "Invalid file type. Only CSV files are allowed")
    text = upload.read().decode("utf-8-sig", "replace")
    rows = []
    for index, record in enumerate(csv.reader(io.StringIO(text))):
        if index == 0 or len(record) < 2:
            continue
        rows.append({"question": record[0], "answer": record[1]})
    if not rows:
        raise ApiError(400, "invalid_param", "The CSV file is empty.")
    job_id = str(uuid.uuid4())
    tasks.set_status("batch_import", job_id, "waiting")
    tasks.batch_import_annotations_task.delay(job_id, rows, str(app.id), str(app.tenant_id), str(ctx.account.id))
    return ok({"job_id": job_id, "job_status": "waiting", "record_count": len(rows), "error_msg": None})


@console
def batch_import_status(request, ctx, app_id, job_id):
    _app(ctx, app_id)
    return ok(job_status("batch_import", job_id))


# ------------------------------------------------------------------------------------- Service API


def _service_action(action: str):
    try:
        TypeAdapter(Literal["enable", "disable"]).validate_python(action)
    except ValidationError as exc:
        raise ApiError(400, "invalid_param", str(exc)) from exc


def service_reply_switch(request, ctx, action):
    _service_action(action)
    return ok(switch(ctx.app, ctx.app.created_by or ctx.app.maintainer, action, request))


def service_reply_status(request, ctx, action, job_id):
    _service_action(action)
    return ok(job_status(action, job_id))


class ServiceAnnotationPayload(BaseModel):
    question: str
    answer: str


def service_annotations(request, ctx):
    if request.method == "GET":
        return ok(page_of(ctx.app, request))
    payload = body(request, ServiceAnnotationPayload)
    row = create(ctx.app, ctx.app.created_by or ctx.app.maintainer, {"question": payload.question, "answer": payload.answer})
    return ok(item(row), status=201)


def service_annotation(request, ctx, annotation_id):
    if request.method == "DELETE":
        delete_one(ctx.app, annotation_id)
        return no_content()
    payload = body(request, ServiceAnnotationPayload)
    return ok(item(update(ctx.app, annotation_id, {"question": payload.question, "answer": payload.answer})))


def message_annotation(message) -> dict | None:
    """A message's annotation as the console shows it on the message."""
    from apps.accounts.models import Account

    row = MessageAnnotation.objects.filter(message_id=message.id).first()
    if row is None:
        return None
    account = Account.objects.filter(id=row.account_id).first()
    return {"id": str(row.id), "question": row.question, "content": row.content, "created_at": epoch(row.created_at),
            "account": {"id": str(account.id), "name": account.name, "email": account.email} if account else None}


def message_hit(message) -> dict | None:
    from apps.accounts.models import Account

    hit = AppAnnotationHitHistory.objects.filter(message_id=message.id).first()
    if hit is None:
        return None
    annotation = MessageAnnotation.objects.filter(id=hit.annotation_id).first()
    account = Account.objects.filter(id=annotation.account_id).first() if annotation else None
    return {"annotation_id": str(hit.annotation_id),
            "annotation_create_account": {"id": str(account.id), "name": account.name, "email": account.email} if account else None,
            "created_at": epoch(annotation.created_at) if annotation else None}


def conversation_annotated(conversation: Conversation) -> bool:
    return MessageAnnotation.objects.filter(conversation_id=conversation.id).exists()
