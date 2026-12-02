"""Service API routes of apps (/v1, app keys) [Hợp đồng: Dify 1.20.0 paths, fields and errors, flows
c, u, x].

Measured on Dify 1.20.0 (flow u):
- chat routes on a completion or workflow app answer 400 not_chat_app, completion routes on a chat
  app 400 app_unavailable, workflow routes on another app 400 not_workflow_app
- conversations are listed per end user (newest updated first by default; a missing last_id is 404
  conversation_cursor_not_found); messages oldest first, paged back with first_id
- a message of a Service API chat has parent_message_id 00000000-0000-0000-0000-000000000000
- feedback rows list with ISO dates; GET /v1/end-users/<id> answers the end user row
"""

import json
import uuid
from typing import Literal

from django.conf import settings
from pydantic import BaseModel, Field, model_validator

from apps.applications import fields
from apps.applications import messages as msgs
from apps.applications.models import AppModelConfig, Conversation, EndUser, Message, MessageFeedback, Site
from apps.apps_runtime import generate as gen
from core.errors import ApiError
from core.http import no_content, ok, success
from core.ids import lookup_id
from core.payload import body, json_body, query_dict, validate
from core.timefmt import epoch, iso_seconds, utcnow_seconds

from .auth import AppContext, app_api, end_user, require_user

CHAT_APPS = ("chat", "agent-chat", "advanced-chat", "agent")


def _not_chat():
    return ApiError(400, "not_chat_app", "Please check if your app mode matches the right API route.")


def require_chat(app):
    if app.mode not in CHAT_APPS:
        raise _not_chat()


def _uuid(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------- app info


def root(request):
    return ok({"welcome": "Dify OpenAPI", "api_version": "v1", "server_version": "1.20.0"})


def app_features(app) -> dict:
    """The features of an app as /parameters shows them: from the app config, or the workflow's features."""
    if app.mode in ("workflow", "advanced-chat"):
        from apps.workflows import drafts

        workflow = drafts.get_published(app)
        features = json.loads(workflow.features or "{}") if workflow is not None else {}
        start = None
        if workflow is not None:
            graph = json.loads(workflow.graph or "{}")
            start = next((n for n in graph.get("nodes", []) if (n.get("data") or {}).get("type") == "start"), None)
        form = [{variable.get("type"): dict(variable)} for variable in ((start or {}).get("data") or {}).get("variables") or []]
        return {**features, "file_upload": features.get("file_upload", {}), "user_input_form": form, "_workflow": True}
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    return fields.model_config_dict(config) or {}


def parameters_dict(app, raw: bool = False) -> dict:
    """The app's parameters; raw keeps moderation and text-to-speech as the config has them (inner API)."""
    features = app_features(app)
    moderation = features.get("sensitive_word_avoidance") or {"enabled": False}
    tts = features.get("text_to_speech") or {"enabled": False}
    out = {
        "opening_statement": features.get("opening_statement") or None,
        "suggested_questions": features.get("suggested_questions") or [],
        "suggested_questions_after_answer": features.get("suggested_questions_after_answer") or {"enabled": False},
        "speech_to_text": features.get("speech_to_text") or {"enabled": False},
        "text_to_speech": {"enabled": bool(tts.get("enabled")), "voice": tts.get("voice", ""), "language": tts.get("language", "")}
        if "voice" in tts or "language" in tts else tts,
        "retriever_resource": features.get("retriever_resource") or {"enabled": False},
        "show_thoughts": {"enabled": False},
        "annotation_reply": {"enabled": _annotation_enabled(app)},
        "more_like_this": features.get("more_like_this") or {"enabled": False},
        "user_input_form": features.get("user_input_form") or [],
        "sensitive_word_avoidance": {"enabled": bool(moderation.get("enabled"))},
        "file_upload": features["file_upload"] if features.get("file_upload") is not None else {
            "image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}},
        "system_parameters": {"image_file_size_limit": settings.UPLOAD_IMAGE_FILE_SIZE_LIMIT,
                              "video_file_size_limit": settings.UPLOAD_VIDEO_FILE_SIZE_LIMIT,
                              "audio_file_size_limit": settings.UPLOAD_AUDIO_FILE_SIZE_LIMIT,
                              "file_size_limit": settings.UPLOAD_FILE_SIZE_LIMIT,
                              "workflow_file_upload_limit": settings.WORKFLOW_FILE_UPLOAD_LIMIT},
    }
    if raw:
        out["sensitive_word_avoidance"] = moderation
        out["text_to_speech"] = tts
    return out


def _annotation_enabled(app) -> bool:
    from apps.annotations.models import AppAnnotationSetting

    return AppAnnotationSetting.objects.filter(app_id=app.id).exists()


def site_dict(site: Site) -> dict:
    return {"title": site.title, "chat_color_theme": site.chat_color_theme, "chat_color_theme_inverted": site.chat_color_theme_inverted,
            "icon_type": site.icon_type, "icon": site.icon, "icon_background": site.icon_background, "icon_url": None,
            "description": site.description, "copyright": site.copyright, "privacy_policy": site.privacy_policy,
            "input_placeholder": site.input_placeholder, "custom_disclaimer": site.custom_disclaimer,
            "default_language": site.default_language, "show_workflow_steps": site.show_workflow_steps,
            "use_icon_as_answer_icon": site.use_icon_as_answer_icon}


@app_api
def info(request, ctx: AppContext):
    from apps.accounts.models import Account

    app = ctx.app
    author = Account.objects.filter(id=app.created_by).first() if app.created_by else None
    return ok({"name": app.name, "description": app.description, "tags": [t["name"] for t in fields.app_tags(app)], "mode": app.mode,
               "author_name": author.name if author else None})


@app_api
def parameters(request, ctx: AppContext):
    return ok(parameters_dict(ctx.app))


@app_api
def meta(request, ctx: AppContext):
    return ok({"tool_icons": {}})


@app_api
def site(request, ctx: AppContext):
    row = Site.objects.filter(app_id=ctx.app.id).first()
    if row is None:
        raise ApiError(403, "forbidden", "")
    return ok(site_dict(row))


# ------------------------------------------------------------------------------------- messages


class ChatRequestPayload(BaseModel):
    inputs: dict
    query: str
    files: list[dict] | None = None
    response_mode: Literal["blocking", "streaming"] | None = None
    conversation_id: str | None = None
    retriever_from: str = "dev"
    auto_generate_name: bool = True
    workflow_id: str | None = None
    user: str | None = None


class CompletionRequestPayload(BaseModel):
    inputs: dict
    query: str = ""
    files: list[dict] | None = None
    response_mode: Literal["blocking", "streaming"] | None = None
    retriever_from: str = "dev"
    user: str | None = None


def run_config(app) -> dict:
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    if config is None:
        raise ApiError(400, "app_unavailable", "App unavailable, please check your app configurations.")
    return fields.model_config_dict(config) or {}


@app_api
def chat_messages(request, ctx: AppContext):
    app = ctx.app
    if app.mode not in CHAT_APPS:
        raise _not_chat()
    payload = validate(ChatRequestPayload, json_body(request), style="pydantic")
    user = end_user(app, payload.user)
    if app.mode == "advanced-chat":
        return _chatflow(request, app, user, payload)
    if app.mode == "agent":
        from apps.agent_apps import chat as agent_chat

        return agent_chat.service_chat(app, user, payload)
    if app.mode == "agent-chat" and payload.response_mode != "streaming":
        raise ApiError(400, "invalid_param", "Agent Chat App does not support blocking mode")
    run = gen.Run(gen.Spec(app=app, config=run_config(app), caller=gen.Caller("service-api", end_user=user), query=payload.query,
                           inputs=payload.inputs, files=payload.files or [], conversation_id=payload.conversation_id or None,
                           auto_generate_name=payload.auto_generate_name))
    return gen.respond(run, payload.response_mode)


def _chatflow(request, app, user, payload: ChatRequestPayload):
    from apps.workflows import chat as wchat
    from apps.workflows import drafts, runner
    from apps.workflows.models import Workflow

    if payload.workflow_id:
        workflow = Workflow.objects.filter(id=lookup_id(payload.workflow_id), app_id=app.id).first() if _uuid(payload.workflow_id) else None
        if workflow is None or workflow.version == "draft":
            raise ApiError(404, "not_found", f"Workflow not found with id: {payload.workflow_id}")
    else:
        workflow = drafts.get_published(app)
        if workflow is None:
            raise ApiError(400, "bad_request", "Workflow not published")
    conversation_id = payload.conversation_id or None
    if conversation_id:
        exists = Conversation.objects.filter(id=lookup_id(conversation_id), app_id=app.id, from_end_user_id=user.id,
                                             is_deleted=False).exists() \
            if _uuid(conversation_id) else False
        if not exists:
            raise ApiError(404, "not_found", "Conversation Not Exists.")
    chat = wchat.ChatContext.start(app, workflow, end_user=user, query=payload.query, inputs=payload.inputs or {},
                                   conversation_id=conversation_id, parent_message_id=gen.UUID_NIL, invoke_from="service-api")
    spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=workflow, inputs=payload.inputs or {}, files=payload.files or [],
                          end_user=user, user_ref=user.session_id, invoke_from="service-api", triggered_from="app-run", chat=chat)
    if payload.response_mode == "streaming":
        from apps.workflows.execution import stream_in_worker

        return stream_in_worker(spec)
    return ok(chatflow_blocking(runner.RunStream(spec), chat, app))


def chatflow_blocking(stream, chat, app) -> dict:
    """The blocking answer of a chatflow: the message_end metadata with the whole answer."""
    end: dict = {}
    for event in stream.events():
        if event.get("event") == "message_end":
            end = event
    metadata = dict(end.get("metadata") or {})
    metadata.setdefault("annotation_reply", None)
    return {"event": "message", "task_id": stream.task_id, "id": str(chat.message.id), "message_id": str(chat.message.id),
            "conversation_id": str(chat.conversation.id), "mode": app.mode, "answer": "".join(chat.answer), "metadata": metadata,
            "created_at": epoch(chat.message.created_at)}


@app_api
def completion_messages(request, ctx: AppContext):
    app = ctx.app
    if app.mode != "completion":
        raise ApiError(400, "app_unavailable", "App unavailable, please check your app configurations.")
    payload = validate(CompletionRequestPayload, json_body(request), style="pydantic")
    user = end_user(app, payload.user)
    run = gen.Run(gen.Spec(app=app, config=run_config(app), caller=gen.Caller("service-api", end_user=user), query=payload.query,
                           inputs=payload.inputs, files=payload.files or []))
    return gen.respond(run, payload.response_mode)


@app_api
def message_stop(request, ctx: AppContext, task_id):
    require_user((json_body(request) or {}).get("user"))
    gen.request_stop(task_id)  # an agent run's stream sees the flag and cancels its run at the agent backend (flow zd)
    return success()


@app_api
def workflow_stop(request, ctx: AppContext, task_id):
    from apps.workflows import runner

    if ctx.app.mode != "workflow":
        raise ApiError(400, "not_workflow_app", "Please check if your app mode matches the right API route.")
    require_user((json_body(request) or {}).get("user"))
    runner.request_stop(task_id)
    return success()


# ------------------------------------------------------------------------------------- conversations


class ConversationQuery(BaseModel):
    user: str | None = None
    last_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
    sort_by: Literal["created_at", "-created_at", "updated_at", "-updated_at"] = "-updated_at"
    pinned: str | None = None


def list_conversations(app, user, params: ConversationQuery, pinned_ids=None, invoke_froms=None) -> dict:
    rows = Conversation.objects.filter(app_id=app.id, from_end_user_id=user.id, is_deleted=False)
    if invoke_froms:
        rows = rows.filter(invoke_from__in=invoke_froms)
    if pinned_ids is not None:
        rows = rows.filter(id__in=pinned_ids) if params.pinned == "true" else rows.exclude(id__in=pinned_ids) \
            if params.pinned == "false" else rows
    field = params.sort_by.lstrip("-")
    descending = params.sort_by.startswith("-")
    if params.last_id:
        last = rows.filter(id=lookup_id(params.last_id)).first() if _uuid(params.last_id) else None
        if last is None:
            raise ApiError(404, "conversation_cursor_not_found",
                           "The conversation cursor is not in the current list. Refresh the list and try again.")
        value = getattr(last, field)
        rows = rows.filter(**{f"{field}__lt" if descending else f"{field}__gt": value})
    rows = rows.order_by(params.sort_by, "-id" if descending else "id")
    items = list(rows[: params.limit + 1])
    return {"limit": params.limit, "has_more": len(items) > params.limit,
            "data": [msgs.simple_conversation(c) for c in items[: params.limit]]}


@app_api
def conversations(request, ctx: AppContext):
    require_chat(ctx.app)
    params = validate(ConversationQuery, query_dict(request))
    user = end_user(ctx.app, params.user)
    return ok(list_conversations(ctx.app, user, params))


def find_conversation(app, user, conversation_id) -> Conversation:
    conversation = Conversation.objects.filter(id=lookup_id(conversation_id), app_id=app.id, from_end_user_id=user.id,
                                               is_deleted=False).first() if _uuid(conversation_id) else None
    if conversation is None:
        raise ApiError(404, "conversation_not_found", "The conversation was not found for this user and app.")
    return conversation


@app_api
def conversation_delete(request, ctx: AppContext, conversation_id):
    require_chat(ctx.app)
    user = end_user(ctx.app, (json_body(request) or {}).get("user"))
    conversation = find_conversation(ctx.app, user, conversation_id)
    from apps.applications.tasks import delete_conversation

    delete_conversation(conversation)
    return no_content()


class RenamePayload(BaseModel):
    name: str | None = None
    auto_generate: bool = False
    user: str | None = None

    @model_validator(mode="after")
    def _name_or_auto(self):
        if not self.auto_generate and not self.name:
            raise ValueError("name is required when auto_generate is false")
        return self


def rename(app, conversation: Conversation, payload: RenamePayload) -> dict:
    if payload.auto_generate:
        from apps.apps_runtime import naming

        first = Message.objects.filter(conversation_id=conversation.id).order_by("created_at").first()
        name = naming.generate_name(app.tenant_id, first.query) if first else None
        if name:
            conversation.name = name
    else:
        conversation.name = payload.name
    conversation.updated_at = utcnow_seconds()
    conversation.save(update_fields=["name", "updated_at"])
    return msgs.simple_conversation(conversation)


@app_api
def conversation_name(request, ctx: AppContext, conversation_id):
    require_chat(ctx.app)
    payload = body(request, RenamePayload)
    user = end_user(ctx.app, payload.user)
    return ok(rename(ctx.app, find_conversation(ctx.app, user, conversation_id), payload))


def variable_dict(row) -> dict:
    data = json.loads(row.data or "{}")
    value = data.get("value")
    return {"id": str(row.id), "name": data.get("name"), "value_type": data.get("value_type"),
            "value": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
            "description": data.get("description", ""), "created_at": epoch(row.created_at), "updated_at": epoch(row.updated_at)}


@app_api
def conversation_variables(request, ctx: AppContext, conversation_id):
    from apps.workflows.models import WorkflowConversationVariable

    require_chat(ctx.app)
    user = end_user(ctx.app, request.GET.get("user"))
    conversation = find_conversation(ctx.app, user, conversation_id)
    rows = list(WorkflowConversationVariable.objects.filter(conversation_id=conversation.id).order_by("created_at", "id"))
    name = request.GET.get("variable_name")
    if name:
        rows = [r for r in rows if json.loads(r.data or "{}").get("name") == name]
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    return ok({"limit": limit, "has_more": len(rows) > limit, "data": [variable_dict(r) for r in rows[:limit]]})


TYPE_CHECKS: dict[str, type | tuple[type, ...]] = {"string": str, "number": (int, float), "object": dict, "array[string]": list,
                                                   "array[number]": list, "array[object]": list, "boolean": bool}


@app_api
def conversation_variable_update(request, ctx: AppContext, conversation_id, variable_id):
    from apps.workflows.models import WorkflowConversationVariable

    require_chat(ctx.app)
    data = json_body(request) or {}
    user = end_user(ctx.app, data.get("user"))
    conversation = find_conversation(ctx.app, user, conversation_id)
    row = WorkflowConversationVariable.objects.filter(id=variable_id, conversation_id=conversation.id).first()
    if row is None:
        raise ApiError(404, "conversation_variable_not_found", "The conversation variable was not found for this conversation.")
    item = json.loads(row.data or "{}")
    value = data.get("value")
    expected = item.get("value_type")
    check = TYPE_CHECKS.get(expected)
    if check is not None and (not isinstance(value, check) or (expected == "number" and isinstance(value, bool))):
        raise ApiError(400, "conversation_variable_type_mismatch",
                       f"Type mismatch: variable '{item.get('name')}' expects {expected}, but got {_type_name(value)} type")
    item["value"] = value
    row.data = json.dumps(item, ensure_ascii=False)
    row.updated_at = utcnow_seconds()
    row.save(update_fields=["data", "updated_at"])
    return ok(variable_dict(row))


def _type_name(value) -> str:
    return {str: "string", bool: "boolean", int: "number", float: "number", dict: "object", list: "array"}.get(type(value), "unknown")


class MessageQuery(BaseModel):
    conversation_id: str
    first_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
    user: str | None = None


def end_user_messages(app, user, params: MessageQuery, *, with_metadata: bool) -> dict:
    conversation = Conversation.objects.filter(id=lookup_id(params.conversation_id), app_id=app.id, from_end_user_id=user.id,
                                               is_deleted=False).first() if _uuid(params.conversation_id) else None
    if conversation is None:
        raise ApiError(404, "not_found", "Conversation Not Exists.")
    rows = Message.objects.filter(conversation_id=conversation.id)
    if params.first_id:
        first = rows.filter(id=lookup_id(params.first_id)).first() if _uuid(params.first_id) else None
        if first is None:
            raise ApiError(404, "not_found", "First Message Not Exists.")
        rows = rows.filter(created_at__lt=first.created_at).exclude(id=first.id)
    items = list(rows.order_by("-created_at")[: params.limit + 1])
    has_more = len(items) > params.limit
    data = [message_row(m, with_metadata=with_metadata) for m in reversed(items[: params.limit])]
    return {"limit": params.limit, "has_more": has_more, "data": data}


def message_row(message: Message, *, with_metadata: bool) -> dict:
    meta = msgs.usage_metadata(message)
    out = {
        "id": str(message.id), "conversation_id": str(message.conversation_id),
        "parent_message_id": str(message.parent_message_id) if message.parent_message_id else None, "inputs": message.inputs or {},
        "query": message.query, "answer": message.answer, "message_files": [], "feedback": msgs.user_feedback(message),
        "retriever_resources": msgs.citations(message), "created_at": epoch(message.created_at),
           "agent_thoughts": msgs.agent_thoughts(message),
        "status": message.status, "error": message.error, "extra_contents": [], "message_tokens": message.message_tokens,
        "answer_tokens": message.answer_tokens, "provider_response_latency": message.provider_response_latency,
        "total_price": str(message.total_price) if message.total_price is not None else None, "currency": message.currency,
        "total_tokens": (message.message_tokens or 0) + (message.answer_tokens or 0),
    }
    if with_metadata:
        out["metadata"] = meta
    return out


@app_api
def messages(request, ctx: AppContext):
    require_chat(ctx.app)
    params = validate(MessageQuery, query_dict(request))
    user = end_user(ctx.app, params.user)
    return ok(end_user_messages(ctx.app, user, params, with_metadata=False))


def find_message(app, user, message_id) -> Message:
    message = Message.objects.filter(id=lookup_id(message_id), app_id=app.id,
                                     from_end_user_id=user.id).first() if _uuid(message_id) else None
    if message is None:
        raise ApiError(404, "not_found", "Message Not Exists.")
    return message


@app_api
def message_feedback(request, ctx: AppContext, message_id):
    from apps.applications.console import save_feedback

    data = json_body(request) or {}
    user = end_user(ctx.app, data.get("user"))
    message = find_message(ctx.app, user, message_id)
    save_feedback(ctx.app, message, data.get("rating"), data.get("content"), source="user", end_user_id=user.id)
    return success()


@app_api
def app_feedbacks(request, ctx: AppContext):
    page = max(int(request.GET.get("page") or 1), 1)
    limit = max(min(int(request.GET.get("limit") or 20), 101), 1)
    rows = MessageFeedback.objects.filter(app_id=ctx.app.id).order_by("-created_at")[(page - 1) * limit : page * limit]
    data = [{"id": str(r.id), "app_id": str(r.app_id), "conversation_id": str(r.conversation_id), "message_id": str(r.message_id),
             "rating": r.rating, "content": r.content, "from_source": r.from_source,
             "from_end_user_id": str(r.from_end_user_id) if r.from_end_user_id else None,
             "from_account_id": str(r.from_account_id) if r.from_account_id else None,
             "created_at": iso_seconds(r.created_at), "updated_at": iso_seconds(r.updated_at)} for r in rows]
    return ok({"data": data})


@app_api
def suggested(request, ctx: AppContext, message_id):
    from apps.apps_runtime import naming

    require_chat(ctx.app)
    user = end_user(ctx.app, request.GET.get("user"))
    message = find_message(ctx.app, user, message_id)
    config = app_features(ctx.app)
    if not (config.get("suggested_questions_after_answer") or {}).get("enabled"):
        raise ApiError(400, "bad_request", "Suggested Questions Is Disabled.")
    return ok({"result": "success", "data": naming.suggested_questions(ctx.app, message)})


@app_api
def end_user_detail(request, ctx: AppContext, end_user_id):
    row = EndUser.objects.filter(id=end_user_id, tenant_id=ctx.app.tenant_id).first()
    if row is None:
        raise ApiError(404, "end_user_not_found", "End user not found.")
    return ok({"id": str(row.id), "tenant_id": str(row.tenant_id), "app_id": str(row.app_id) if row.app_id else None, "type": row.type,
               "external_user_id": row.external_user_id, "name": row.name, "is_anonymous": row.is_anonymous, "session_id": row.session_id,
               "created_at": iso_seconds(row.created_at), "updated_at": iso_seconds(row.updated_at)})


# ------------------------------------------------------------------------------------- files, speech


def upload_for(app, user, request, role="end_user"):
    from types import SimpleNamespace

    from apps.files import services

    upload = request.FILES.get("file")
    if upload is None or not upload.name:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    extension = services.extension_of(upload.name)
    if services.blacklisted(extension):
        raise ApiError(415, "unsupported_file_type", "File type not allowed.")
    limit = services.size_limit_mb(extension)
    if upload.size > limit * 1024 * 1024:
        raise ApiError(413, "file_too_large", f"File size exceeded. {upload.size / 1024 / 1024:.2f} MB > {limit} MB")
    ctx = SimpleNamespace(tenant=SimpleNamespace(id=app.tenant_id), account=SimpleNamespace(id=user.id))
    file = services.save_upload(ctx, upload.name, upload.read(), upload.content_type, role=role, user_id=user.id)
    return services.upload_dict(file)


@app_api
def file_upload(request, ctx: AppContext):
    user = end_user(ctx.app, request.POST.get("user"))
    return ok(upload_for(ctx.app, user, request), status=201)


@app_api
def file_preview(request, ctx: AppContext, file_id):
    from apps.applications.models import MessageFile
    from apps.files.models import UploadFile
    from apps.files.views import _stream

    message_file = MessageFile.objects.filter(upload_file_id=file_id).first()
    message = Message.objects.filter(id=message_file.message_id, app_id=ctx.app.id).first() if message_file else None
    upload = UploadFile.objects.filter(id=file_id, tenant_id=ctx.app.tenant_id).first() if message else None
    if upload is None:
        raise ApiError(404, "file_not_found", "The requested file was not found.")
    return _stream(upload, request.GET.get("as_attachment") == "true")


@app_api
def text_to_audio(request, ctx: AppContext):
    features = app_features(ctx.app)
    if not (features.get("text_to_speech") or {}).get("enabled"):
        raise ApiError(400, "invalid_param", "TTS is not enabled")
    raise ApiError(400, "provider_not_initialize", "Default model not found for tts")


@app_api
def audio_to_text(request, ctx: AppContext):
    features = app_features(ctx.app)
    if not (features.get("speech_to_text") or {}).get("enabled"):
        raise ApiError(400, "speech_to_text_disabled", "Speech to text is disabled.")
    raise ApiError(400, "provider_not_initialize", "Default model not found for speech2text")


