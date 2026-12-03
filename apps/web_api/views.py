"""Web app API (/api): what a public chat, completion or workflow page calls [Hợp đồng: Dify 1.20.0
paths, headers X-App-Code and X-App-Passport, fields and errors, flow v].

Measured on Dify 1.20.0 (flow v):
- GET /api/passport (X-App-Code) makes an anonymous end user of type "browser" and answers a JWT; an
  unknown code, or an app whose site is off, answers 404 app_not_found "App not found."
- every other route needs both headers, else 401 "App token is missing."
- the stream's message_end metadata carries no usage block; the saved messages do
- workflow node events hide inputs, process data and outputs
- the sign-in routes of web apps belong to enterprise web app auth: 404 on the community edition
- conversations of a browser are only its own; another passport sees none of them
"""

import time
import uuid

from django.conf import settings
from pydantic import BaseModel

from apps.applications import messages as msgs
from apps.applications.models import App, Conversation, EndUser, Message, PinnedConversation, SavedMessage, Site
from apps.apps_runtime import generate as gen
from apps.service_api import views as service
from core import hs256
from core.errors import ApiError, route_not_found
from core.http import no_content, ok, success
from core.ids import lookup_id
from core.payload import body, json_body, query_dict, validate
from core.timefmt import epoch, utcnow_seconds

PASSPORT_TTL = 60 * 60 * 24 * 365


class WebContext:
    def __init__(self, app: App, site: Site, end_user: EndUser):
        self.app, self.site, self.end_user = app, site, end_user


def _site_app(code: str | None):
    site = Site.objects.filter(code=code, status="normal").first() if code else None
    app = App.objects.filter(id=site.app_id, status="normal").first() if site else None
    if app is None or not app.enable_site:
        raise ApiError(404, "app_not_found", "App not found.")
    return site, app


def passport(request):
    site, app = _site_app(request.headers.get("X-App-Code"))
    now = utcnow_seconds()
    session = str(uuid.uuid4())
    user = EndUser.objects.create(tenant_id=app.tenant_id, app_id=app.id, type="browser", is_anonymous=False, session_id=session,
                                  created_at=now, updated_at=now)
    payload = {"iss": str(app.id), "sub": "Web API Passport", "app_id": str(app.id), "app_code": site.code, "end_user_id": str(user.id),
               "exp": int(time.time()) + PASSPORT_TTL}
    return ok({"access_token": hs256.encode(payload, settings.SECRET_KEY)})


def web_app(handler):
    """X-App-Code and X-App-Passport: the view receives (request, WebContext, **kwargs)."""

    def wrapped(request, **kwargs):
        token = request.headers.get("X-App-Passport")
        code = request.headers.get("X-App-Code")
        if not token or not code:
            raise ApiError(401, "unauthorized", "App token is missing.")
        claims = hs256.decode(token, settings.SECRET_KEY)
        if claims is None or claims.get("app_code") != code:
            raise ApiError(401, "unauthorized", "Invalid token.")
        site, app = _site_app(code)
        user = EndUser.objects.filter(id=claims.get("end_user_id"), app_id=app.id).first()
        if user is None:
            raise ApiError(401, "unauthorized", "Invalid token.")
        return handler(request, WebContext(app, site, user), **kwargs)

    wrapped.__name__ = getattr(handler, "__name__", "web_view")
    return wrapped


# ------------------------------------------------------------------------------------- app


def logo_fields(tenant_id) -> dict:
    """The site's logo settings [Hợp đồng: measured on Dify, flow zz-otel-endpoints]: with CAN_REPLACE_LOGO the web app
    may carry the workspace's brand settings (custom_config as the console answers it), otherwise none."""
    if not settings.CAN_REPLACE_LOGO:
        return {"can_replace_logo": False, "custom_config": None}
    from apps.workspaces.models import Tenant
    from apps.workspaces.views import custom_config_view

    return {"can_replace_logo": True, "custom_config": custom_config_view(Tenant.objects.get(id=tenant_id))}


@web_app
def site_view(request, ctx: WebContext):
    site = service.site_dict(ctx.site)
    site["prompt_public"] = ctx.site.prompt_public
    return ok({"app_id": str(ctx.app.id), "end_user_id": str(ctx.end_user.id), "enable_site": ctx.app.enable_site, "site": site,
               "model_config": None, "plan": "basic", **logo_fields(ctx.app.tenant_id), "mode": ctx.app.mode})


@web_app
def parameters(request, ctx: WebContext):
    return ok(service.parameters_dict(ctx.app))


@web_app
def meta(request, ctx: WebContext):
    return ok({"tool_icons": {}})


def system_features(request):
    from apps.system.views import system_features as console_features

    return console_features(request)


def access_mode(request):
    return ok({"accessMode": "public"})


@web_app
def permission(request, ctx: WebContext):
    raise ApiError(503, "web_app_access_unavailable", "Web app access service is unavailable.")


def login_status(request):
    token = request.headers.get("X-App-Passport")
    claims = hs256.decode(token, settings.SECRET_KEY) if token else None
    return ok({"logged_in": True, "app_logged_in": bool(claims and claims.get("app_code") == request.GET.get("app_code"))})


def enterprise_only(request, **kwargs):
    raise route_not_found_json()


def route_not_found_json():
    from core.errors import NOT_FOUND_MESSAGE

    return ApiError(404, "not_found", NOT_FOUND_MESSAGE)


def logout(request):
    resp = success()
    resp.delete_cookie("webapp_access_token")
    return resp


# ------------------------------------------------------------------------------------- messages


def _caller(ctx: WebContext) -> gen.Caller:
    return gen.Caller("web-app", end_user=ctx.end_user)


@web_app
def chat_messages(request, ctx: WebContext):
    app = ctx.app
    if app.mode not in service.CHAT_APPS:
        raise service._not_chat()
    payload = validate(service.ChatRequestPayload, json_body(request), style="pydantic")
    if app.mode == "advanced-chat":
        return _chatflow(ctx, payload)
    data = json_body(request) or {}
    run = gen.Run(gen.Spec(app=app, config=service.run_config(app), caller=_caller(ctx), query=payload.query, inputs=payload.inputs,
                           files=payload.files or [], conversation_id=payload.conversation_id or None,
                           parent_message_id=data.get("parent_message_id"), auto_generate_name=False))
    return gen.respond(run, payload.response_mode)


def _chatflow(ctx: WebContext, payload):
    from apps.workflows import chat as wchat
    from apps.workflows import drafts, runner

    workflow = drafts.get_published(ctx.app)
    if workflow is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    conversation_id = payload.conversation_id or None
    if conversation_id and not Conversation.objects.filter(id=lookup_id(conversation_id), app_id=ctx.app.id,
                                                           from_end_user_id=ctx.end_user.id, is_deleted=False).exists():
        raise ApiError(404, "not_found", "Conversation Not Exists.")
    chat = wchat.ChatContext.start(ctx.app, workflow, end_user=ctx.end_user, query=payload.query, inputs=payload.inputs or {},
                                   conversation_id=conversation_id, invoke_from="web-app")
    spec = runner.RunSpec(tenant_id=str(ctx.app.tenant_id), app=ctx.app, workflow=workflow, inputs=payload.inputs or {},
                          files=payload.files or [], end_user=ctx.end_user, user_ref=ctx.end_user.session_id, invoke_from="web-app",
                          triggered_from="app-run", chat=chat)
    if payload.response_mode == "streaming":
        from apps.workflows.execution import stream_in_worker

        return stream_in_worker(spec)
    return ok(service.chatflow_blocking(runner.RunStream(spec), chat, ctx.app))


@web_app
def completion_messages(request, ctx: WebContext):
    if ctx.app.mode != "completion":
        raise ApiError(400, "not_completion_app", "Please check if your Completion app mode matches the right API route.")
    payload = validate(service.CompletionRequestPayload, json_body(request), style="pydantic")
    run = gen.Run(gen.Spec(app=ctx.app, config=service.run_config(ctx.app), caller=_caller(ctx), query=payload.query, inputs=payload.inputs,
                           files=payload.files or []))
    return gen.respond(run, payload.response_mode)


@web_app
def message_stop(request, ctx: WebContext, task_id):
    gen.request_stop(task_id)
    return success()


@web_app
def workflow_stop(request, ctx: WebContext, task_id):
    from apps.workflows import runner

    if ctx.app.mode != "workflow":
        raise ApiError(400, "not_workflow_app", "Please check if your app mode matches the right API route.")
    runner.request_stop(task_id)
    return success()


# ------------------------------------------------------------------------------------- conversations


def _pinned_ids(ctx: WebContext):
    return list(PinnedConversation.objects.filter(app_id=ctx.app.id, created_by=ctx.end_user.id, created_by_role="end_user")
                .values_list("conversation_id", flat=True))


@web_app
def conversations(request, ctx: WebContext):
    service.require_chat(ctx.app)
    params = validate(service.ConversationQuery, query_dict(request))
    return ok(service.list_conversations(ctx.app, ctx.end_user, params, pinned_ids=_pinned_ids(ctx)))


@web_app
def conversation_delete(request, ctx: WebContext, c_id):
    service.require_chat(ctx.app)
    conversation = service.find_conversation(ctx.app, ctx.end_user, c_id)
    from apps.applications.tasks import delete_conversation

    delete_conversation(conversation)
    PinnedConversation.objects.filter(conversation_id=conversation.id).delete()
    return no_content()


@web_app
def conversation_name(request, ctx: WebContext, c_id):
    service.require_chat(ctx.app)
    payload = body(request, service.RenamePayload)
    return ok(service.rename(ctx.app, service.find_conversation(ctx.app, ctx.end_user, c_id), payload))


@web_app
def conversation_pin(request, ctx: WebContext, c_id):
    service.require_chat(ctx.app)
    conversation = service.find_conversation(ctx.app, ctx.end_user, c_id)
    if not PinnedConversation.objects.filter(app_id=ctx.app.id, conversation_id=conversation.id, created_by=ctx.end_user.id).exists():
        PinnedConversation.objects.create(app_id=ctx.app.id, conversation_id=conversation.id, created_by=ctx.end_user.id,
                                          created_by_role="end_user")
    return success()


@web_app
def conversation_unpin(request, ctx: WebContext, c_id):
    service.require_chat(ctx.app)
    PinnedConversation.objects.filter(app_id=ctx.app.id, conversation_id=lookup_id(c_id), created_by=ctx.end_user.id).delete()
    return success()


@web_app
def messages(request, ctx: WebContext):
    service.require_chat(ctx.app)
    params = validate(service.MessageQuery, query_dict(request))
    return ok(service.end_user_messages(ctx.app, ctx.end_user, params, with_metadata=True))


@web_app
def message_feedback(request, ctx: WebContext, message_id):
    from apps.applications.console import save_feedback

    data = json_body(request) or {}
    message = service.find_message(ctx.app, ctx.end_user, message_id)
    save_feedback(ctx.app, message, data.get("rating"), data.get("content"), source="user", end_user_id=ctx.end_user.id)
    return success()


@web_app
def suggested_questions(request, ctx: WebContext, message_id):
    from apps.apps_runtime import naming

    service.require_chat(ctx.app)
    message = Message.objects.filter(id=lookup_id(message_id), app_id=ctx.app.id,
                                     from_end_user_id=ctx.end_user.id).first() if service._uuid(message_id) else None
    if message is None:
        raise ApiError(404, "not_found", "Message not found")
    return ok({"data": naming.suggested_questions(ctx.app, message)})


@web_app
def more_like_this(request, ctx: WebContext, message_id):
    from typing import Literal

    class Query(BaseModel):
        response_mode: Literal["blocking", "streaming"]

    if ctx.app.mode != "completion":
        raise ApiError(400, "not_completion_app", "Please check if your Completion app mode matches the right API route.")
    params = validate(Query, query_dict(request))
    message = service.find_message(ctx.app, ctx.end_user, message_id)
    features = service.app_features(ctx.app)
    if not (features.get("more_like_this") or {}).get("enabled"):
        raise ApiError(403, "app_more_like_this_disabled", "The 'More like this' feature is disabled. Please refresh your page.")
    run = gen.Run(gen.Spec(app=ctx.app, config=service.run_config(ctx.app), caller=_caller(ctx), query=message.query,
                           inputs=message.inputs or {}, message_id=str(message.id), stream_model=params.response_mode == "streaming"))
    return gen.respond(run, params.response_mode)


def _saved_row(message: Message) -> dict:
    return {"id": str(message.id), "inputs": message.inputs or {}, "query": message.query, "answer": message.answer, "message_files": [],
            "feedback": msgs.user_feedback(message), "created_at": epoch(message.created_at)}


@web_app
def saved_messages(request, ctx: WebContext):
    if ctx.app.mode != "completion":
        raise ApiError(400, "not_completion_app", "Please check if your Completion app mode matches the right API route.")
    if request.method == "POST":
        message = service.find_message(ctx.app, ctx.end_user, (json_body(request) or {}).get("message_id"))
        if not SavedMessage.objects.filter(app_id=ctx.app.id, message_id=message.id, created_by=ctx.end_user.id).exists():
            SavedMessage.objects.create(app_id=ctx.app.id, message_id=message.id, created_by=ctx.end_user.id, created_by_role="end_user")
        return success()
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    rows = SavedMessage.objects.filter(app_id=ctx.app.id, created_by=ctx.end_user.id, created_by_role="end_user").order_by("-created_at")
    last_id = request.GET.get("last_id")
    if last_id:
        last = rows.filter(message_id=lookup_id(last_id)).first() if service._uuid(last_id) else None
        if last is None:
            return ok({"limit": limit, "has_more": False, "data": []})
        rows = rows.filter(created_at__lt=last.created_at)
    items = list(rows[: limit + 1])
    found = {m.id: m for m in Message.objects.filter(id__in=[s.message_id for s in items[:limit]])}
    data = [_saved_row(found[s.message_id]) for s in items[:limit] if s.message_id in found]
    return ok({"limit": limit, "has_more": len(items) > limit, "data": data})


@web_app
def saved_message_delete(request, ctx: WebContext, message_id):
    if ctx.app.mode != "completion":
        raise ApiError(400, "not_completion_app", "Please check if your Completion app mode matches the right API route.")
    SavedMessage.objects.filter(app_id=ctx.app.id, message_id=lookup_id(message_id), created_by=ctx.end_user.id).delete()
    return no_content()


# ------------------------------------------------------------------------------------- workflow


@web_app
def workflow_run(request, ctx: WebContext):
    from apps.workflows import drafts, runner

    if ctx.app.mode != "workflow":
        raise ApiError(400, "not_workflow_app", "Please check if your app mode matches the right API route.")
    data = json_body(request) or {}
    workflow = drafts.get_published(ctx.app)
    if workflow is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    spec = runner.RunSpec(tenant_id=str(ctx.app.tenant_id), app=ctx.app, workflow=workflow, inputs=data.get("inputs") or {},
                          files=data.get("files") or [], end_user=ctx.end_user, user_ref=ctx.end_user.session_id, invoke_from="web-app",
                          triggered_from="app-run", app_log_from="web-app")
    from apps.workflows.execution import stream_in_worker

    return stream_in_worker(spec)


@web_app
def workflow_events(request, ctx: WebContext, task_id):
    from apps.workflows import service_api as wservice

    return wservice.run_events(ctx.app, task_id, ctx.end_user)


# ------------------------------------------------------------------------------------- files, speech


@web_app
def file_upload(request, ctx: WebContext):
    return ok(service.upload_for(ctx.app, ctx.end_user, request), status=201)


@web_app
def remote_upload(request, ctx: WebContext):
    from types import SimpleNamespace

    from apps.files import views as files

    request.console = SimpleNamespace(tenant=SimpleNamespace(id=ctx.app.tenant_id), account=SimpleNamespace(id=ctx.end_user.id))
    return files.remote_upload_for(request, request.console, role="end_user")


@web_app
def remote_info(request, ctx: WebContext, url):
    from apps.files import views as files

    return files.remote_info_for(url)


@web_app
def text_to_audio(request, ctx: WebContext):
    features = service.app_features(ctx.app)
    if not (features.get("text_to_speech") or {}).get("enabled"):
        raise ApiError(400, "invalid_param", "TTS is not enabled")
    raise ApiError(400, "provider_not_initialize", "Default model not found for tts")


@web_app
def audio_to_text(request, ctx: WebContext):
    features = service.app_features(ctx.app)
    if not (features.get("speech_to_text") or {}).get("enabled"):
        raise ApiError(400, "speech_to_text_disabled", "Speech to text is disabled.")
    raise ApiError(400, "provider_not_initialize", "Default model not found for speech2text")


__all__ = ["route_not_found"]
