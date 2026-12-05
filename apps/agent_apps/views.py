"""Console routes of agent apps: `/console/api/agent/*` [Hợp đồng: routes and answers of Dify 1.20.0, flows zc, zd].

The routes that an app also has (API keys, trace, audio, messages, feedback) answer through the agent's backing
app; agent errors come first (an unknown agent is `agent_not_found_error`).
"""

from typing import Literal

from django.http import HttpResponse
from pydantic import BaseModel, Field

from apps.applications.models import App, Conversation, Message
from core.errors import ApiError, forbidden
from core.http import console, no_content, ok, success
from core.ids import lookup_id
from core.payload import body, query, validate
from core.timefmt import utcnow

from . import config_package as package
from . import fields, schemas, service
from . import soul as souls
from .models import Agent

PREVIEW_UNAVAILABLE = ("agent_preview_unavailable", "Agent preview is not available in this edition.")
NO_BINDING = ("no_active_binding", "this caller has no active Agent Workspace Binding")


def _editor(ctx):
    if not ctx.is_editor:
        raise forbidden()


# the console's sort options of the agent list (Last modified, Recently created, Earliest created)
LIST_ORDER = {"last_modified": "-updated_at", "recently_created": "-created_at", "earliest_created": "created_at"}


class ListQuery(BaseModel):
    page: int = Field(default=1, ge=1, le=99999)
    limit: int = Field(default=20, ge=1, le=100)
    name: str | None = None
    publication_status: Literal["published", "drafts", "draft"] | None = None
    is_created_by_me: bool | None = None
    sort_by: str | None = None


@console
def agent_list(request, ctx):
    q = query(request, ListQuery)
    agents = Agent.objects.filter(tenant_id=ctx.tenant.id, scope="roster", status="active")
    counts = {
        "drafts": agents.filter(active_config_is_published=False).count(),
        "published": agents.filter(active_config_is_published=True).count(),
    }
    if q.name:
        agents = agents.filter(name__icontains=q.name)
    if q.publication_status:
        agents = agents.filter(active_config_is_published=q.publication_status == "published")
    if q.is_created_by_me:
        agents = agents.filter(created_by=ctx.account.id)
    total = agents.count()
    rows = list(agents.order_by(LIST_ORDER.get(q.sort_by or "", "-updated_at"), "id")[(q.page - 1) * q.limit : q.page * q.limit])
    apps = {a.id: a for a in App.objects.filter(id__in=[r.backing_app_id for r in rows])}
    authors = fields.authors_of(rows)
    data = [fields.agent_list_item(r, apps[r.backing_app_id], ctx.account.id, authors) for r in rows if r.backing_app_id in apps]
    return ok(
        {"data": data, "page": q.page, "limit": q.limit, "total": total, "has_more": q.page * q.limit < total, "publication_counts": counts}
    )


@console
def agent_create(request, ctx):
    _editor(ctx)
    payload = body(request, schemas.AgentAppCreatePayload)
    agent = service.create_roster_agent(
        ctx,
        name=payload.name,
        description=payload.description or "",
        role=payload.role or "",
        icon_type=payload.icon_type.value if payload.icon_type else None,
        icon=payload.icon,
        icon_background=payload.icon_background,
    )
    return ok(fields.agent_detail(agent, ctx.account.id), status=201)


class InviteQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    keyword: str | None = None
    app_id: str | None = None


@console
def invite_options(request, ctx):
    """Published roster agents with a model that a workflow node could take (none of the agent apps qualifies yet)."""
    q = query(request, InviteQuery)
    agents = Agent.objects.filter(
        tenant_id=ctx.tenant.id, scope="roster", status="active", active_config_has_model=True, active_config_is_published=True
    )
    if q.keyword:
        agents = agents.filter(name__icontains=q.keyword)
    total = agents.count()
    rows = agents.order_by("-updated_at")[(q.page - 1) * q.limit : q.page * q.limit]
    data = [
        {
            "id": str(a.id),
            "name": a.name,
            "description": a.description,
            "role": a.role,
            "icon_type": a.icon_type,
            "icon": a.icon,
            "icon_background": a.icon_background,
            "app_id": str(a.app_id) if a.app_id else None,
        }
        for a in rows
    ]
    return ok({"data": data, "page": q.page, "limit": q.limit, "total": total, "has_more": q.page * q.limit < total})


@console
def agent_get(request, ctx, agent_id):
    return ok(fields.agent_detail(service.get_agent(ctx, agent_id), ctx.account.id))


@console
def agent_update(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = body(request, schemas.AgentAppUpdatePayload)
    app = service.backing_app(agent)
    service.update_agent(
        agent,
        app,
        name=payload.name,
        description=payload.description,
        role=payload.role,
        icon_type=payload.icon_type.value if payload.icon_type else None,
        icon=payload.icon,
        icon_background=payload.icon_background,
        max_active_requests=payload.max_active_requests,
        use_icon_as_answer_icon=payload.use_icon_as_answer_icon,
        account_id=ctx.account.id,
    )
    return ok(fields.agent_detail(agent, ctx.account.id))


@console
def agent_delete(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    from . import runtime

    agent_id = agent.id
    service.delete_agent(agent)
    # queued once the deletion is done: its backend calls come after this request (Dify's job is background traffic)
    runtime.collect_agent_resources_later(agent, agent_id=agent_id)
    return no_content()


@console
def agent_copy(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = body(request, schemas.AgentAppCopyPayload)
    copy = service.copy_agent(
        ctx,
        agent,
        name=payload.name,
        description=payload.description,
        role=payload.role,
        icon_type=payload.icon_type.value if payload.icon_type else None,
        icon=payload.icon,
        icon_background=payload.icon_background,
    )
    return ok(fields.agent_detail(copy, ctx.account.id), status=201)


# ------------------------------------------------------------------ composer


@console
def composer_get(request, ctx, agent_id):
    return ok(fields.agent_composer(service.get_agent(ctx, agent_id)))


def _composer_payload(request) -> schemas.ComposerSavePayload:
    return body(request, schemas.ComposerSavePayload)


@console
def composer_save(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = _composer_payload(request)
    if payload.save_strategy != schemas.ComposerSaveStrategy.SAVE_TO_CURRENT_VERSION:
        raise ApiError(
            400,
            "invalid_composer_config_error",
            "Agent composer only saves the normal draft. Use the publish endpoint to create a version.",
        )
    if payload.agent_soul is None:
        soul = service.current_soul(agent)
    else:
        soul = payload.agent_soul.model_dump(mode="json")
        # files have their own routes: a save that leaves them out keeps the draft's files
        if "config_files" not in payload.agent_soul.model_fields_set:
            soul["config_files"] = service.current_soul(agent).get("config_files") or []
    service.save_shared_draft(agent, souls.normalized(soul), ctx.account.id)
    return ok({**fields.agent_composer(agent), "validation": {"warnings": [], "knowledge_retrieval_placeholder": []}})


@console
def composer_validate(request, ctx, agent_id):
    service.get_agent(ctx, agent_id)
    _composer_payload(request)
    return ok({"result": "success", "errors": [], "warnings": [], "knowledge_retrieval_placeholder": []})


@console
def composer_candidates(request, ctx, agent_id):
    service.get_agent(ctx, agent_id)
    from . import candidates

    return ok(candidates.answer(ctx, "agent_app"))


# ------------------------------------------------------------------ versions


@console
def publish(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = body(request, schemas.AgentPublishPayload)
    snapshot, draft, kind = service.publish(agent, ctx.account.id, payload.version_note)
    return ok(
        {
            "result": "success",
            "publication_kind": kind,
            "active_config_snapshot_id": str(snapshot.id),
            "active_config_snapshot": fields.snapshot_published(snapshot),
            "draft": fields.draft_dict(draft),
        }
    )


@console
def version_list(request, ctx, agent_id):
    agent = service.get_agent(ctx, agent_id)
    items = service.versions(agent)
    return ok({"data": [fields.version_item(s, n) for n, s in reversed(list(enumerate(items, 1)))]})


def _display(agent: Agent, snapshot) -> int:
    return [s.id for s in service.versions(agent)].index(snapshot.id) + 1


@console
def version_get(request, ctx, agent_id, version_id):
    agent = service.get_agent(ctx, agent_id)
    snapshot = service.get_version(agent, version_id)
    return ok(fields.version_detail(snapshot, _display(agent, snapshot)))


@console
def version_restore(request, ctx, agent_id, version_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    snapshot = service.get_version(agent, version_id)
    draft = service.restore(agent, snapshot, ctx.account.id)
    return ok(
        {
            "result": "success",
            "restored_version_id": str(snapshot.id),
            "draft_config_id": str(draft.id),
            "active_config_snapshot_id": str(agent.active_config_snapshot_id),
        }
    )


# ------------------------------------------------------------------ build draft


@console
def build_draft_get(request, ctx, agent_id):
    agent = service.get_agent(ctx, agent_id)
    draft = service.build_draft(agent, ctx.account.id)
    if draft is None:
        raise service.version_not_found()
    return ok(fields.build_draft_answer(draft))


@console
def build_draft_save(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = _composer_payload(request)
    draft = service.build_draft(agent, ctx.account.id)
    if draft is None:
        raise service.version_not_found()
    if payload.agent_soul is not None:
        draft.config_snapshot = souls.dump(souls.normalized(payload.agent_soul.model_dump(mode="json")))
        draft.updated_by = ctx.account.id
        draft.updated_at = utcnow()
        draft.save(update_fields=["config_snapshot", "updated_by", "updated_at"])
    return ok(fields.build_draft_answer(draft))


@console
def build_draft_delete(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    draft = service.build_draft(agent, ctx.account.id)
    if draft is None:
        raise service.version_not_found()
    draft.delete()
    return success()


@console
def build_draft_checkout(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    payload = validate(schemas.AgentBuildDraftCheckoutPayload, _json_or_empty(request))
    draft = service.checkout_build_draft(agent, ctx.account.id, force=payload.force)
    return ok(fields.build_draft_answer(draft))


def _json_or_empty(request) -> dict:
    from core.http import read_json

    data = read_json(request) if request.body else {}
    return data if isinstance(data, dict) else {}


@console
def build_draft_apply(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    draft = service.build_draft(agent, ctx.account.id)
    if draft is None:
        raise service.version_not_found()
    from . import runtime

    home = runtime.snapshot_build_home(agent, draft, ctx.account.id)
    shared = service.save_shared_draft(agent, souls.load(draft.config_snapshot), ctx.account.id)
    if home is not None:
        shared.home_snapshot_id = home.id
        shared.save(update_fields=["home_snapshot_id"])
    runtime.retire_build_chat(agent, draft)
    return ok({"result": "success", "draft": fields.draft_dict(shared)})


@console
def build_chat_finalize(request, ctx, agent_id):
    _editor(ctx)
    agent = service.get_agent(ctx, agent_id)
    from . import runtime

    runtime.finalize_build_chat(agent, ctx.account.id)
    return success()


# ------------------------------------------------------------------ configuration files and skills


class VersionQuery(BaseModel):
    draft_type: str | None = None
    version_id: str | None = None


def _target(request, ctx, agent_id) -> package.Target:
    query(request, VersionQuery)
    return package.Target(service.get_agent(ctx, agent_id), ctx.account.id)


@console
def config_manifest(request, ctx, agent_id):
    return ok(package.manifest(_target(request, ctx, agent_id)))


@console
def config_files(request, ctx, agent_id):
    target = _target(request, ctx, agent_id)
    if request.method == "GET":
        return ok(
            {"agent_id": str(target.agent.id), "config_version": target.version, "items": [package.file_item(f) for f in target.files()]}
        )
    payload = body(request, schemas.AgentConfigFileUploadPayload)
    added = package.add_files(target, [payload.upload_file_id])
    return ok({"config_version": target.version, "file": added[0]}, status=201)


@console
def config_files_batch(request, ctx, agent_id):
    target = _target(request, ctx, agent_id)
    payload = body(request, schemas.AgentConfigFilesUploadPayload)
    added = package.add_files(target, [str(i) for i in payload.upload_file_ids])
    return ok({"config_version": target.version, "files": added}, status=201)


@console
def config_file_delete(request, ctx, agent_id, name):
    target = _target(request, ctx, agent_id)
    return ok({"result": "success", "removed_names": package.remove_file(target, name)})


@console
def config_file_preview(request, ctx, agent_id, name):
    return ok(package.file_preview(_target(request, ctx, agent_id), name))


@console
def config_file_download(request, ctx, agent_id, name):
    return ok({"url": package.file_download_url(_target(request, ctx, agent_id), name)})


@console
def config_skills(request, ctx, agent_id):
    target = _target(request, ctx, agent_id)
    return ok(
        {"agent_id": str(target.agent.id), "config_version": target.version, "items": [package.skill_item(s) for s in target.skills()]}
    )


@console
def config_skill_upload(request, ctx, agent_id):
    target = _target(request, ctx, agent_id)
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    skill = package.add_skill(target, upload.name, upload.read())
    return ok({"config_version": target.version, "skill": skill}, status=201)


@console
def config_skill_delete(request, ctx, agent_id, name):
    target = _target(request, ctx, agent_id)
    return ok({"result": "success", "removed_names": package.remove_skill(target, name)})


@console
def config_skill_inspect(request, ctx, agent_id, name):
    return ok(package.inspect_skill(_target(request, ctx, agent_id), name))


class PathQuery(VersionQuery):
    path: str


@console
def config_skill_file_preview(request, ctx, agent_id, name):
    q = query(request, PathQuery)
    return ok(package.skill_file_preview(package.Target(service.get_agent(ctx, agent_id), ctx.account.id), name, q.path))


@console
def config_skill_file_download(request, ctx, agent_id, name):
    q = query(request, PathQuery)
    package.skill_file(package.Target(service.get_agent(ctx, agent_id), ctx.account.id), name, q.path)
    return ok({"url": f"/console/api/agent/{agent_id}/config/skills/{name}/files/content?path={q.path}"})


@console
def config_skill_file_content(request, ctx, agent_id, name):
    q = query(request, PathQuery)
    data = package.skill_file(package.Target(service.get_agent(ctx, agent_id), ctx.account.id), name, q.path)
    return file_response(data, q.path.rsplit("/", 1)[-1])


def file_response(data: bytes, filename: str) -> HttpResponse:
    resp = HttpResponse(data, content_type="application/octet-stream")
    resp["Content-Disposition"] = f"attachment; filename={filename}"
    resp["Cache-Control"] = "no-cache"
    resp["Accept-Ranges"] = "bytes"
    return resp


@console
def config_skill_download(request, ctx, agent_id, name):
    return ok({"url": package.skill_download_url(_target(request, ctx, agent_id), name)})


# ------------------------------------------------------------------ app features, debug conversation


@console
def features(request, ctx, agent_id):
    """The app features live in the backing app's model config (a new config row), not in the soul."""
    _editor(ctx)
    agent, app = _backing(ctx, agent_id)
    payload = body(request, schemas.AgentAppFeaturesPayload)
    service.save_features(app, payload.model_dump(mode="json", exclude_unset=True), ctx.account.id)
    return success()


@console
def debug_conversation_refresh(request, ctx, agent_id):
    agent = service.get_agent(ctx, agent_id)
    conversation = service.refresh_debug_conversation(agent, ctx.account.id)
    return ok(
        {"debug_conversation_id": str(conversation.id), "debug_conversation_has_messages": False, "debug_conversation_message_count": 0}
    )


# ------------------------------------------------------------------ build chat, preview chat (closed in this edition) and sandbox


class ChatPayload(BaseModel):
    query: str
    inputs: dict | None = None
    files: list[dict] | None = None
    conversation_id: str | None = None
    parent_message_id: str | None = None
    draft_type: str | None = None
    response_mode: Literal["blocking", "streaming"] | None = None


@console
def chat_send(request, ctx, agent_id):
    """A message to the agent: the account's Build chat (`draft_type=debug_build`); the preview chat of other drafts
    is not available in this edition."""
    agent = service.get_agent(ctx, agent_id)
    payload = body(request, ChatPayload)
    if payload.draft_type != service.BUILD_DRAFT:
        raise ApiError(403, *PREVIEW_UNAVAILABLE)
    _editor(ctx)
    from . import build_chat

    return build_chat.build_chat(agent, ctx.account, payload)


class SandboxQuery(BaseModel):
    caller_type: Literal["build_draft", "conversation"]
    caller_id: str
    path: str | None = None


@console
def sandbox(request, ctx, agent_id, action: str = ""):
    agent = service.get_agent(ctx, agent_id)
    if request.method == "POST":
        payload = body(request, schemas.AgentSandboxDownloadPayload)
        path: str | None = payload.path
        caller_type, caller_id = payload.caller_type, payload.caller_id
    else:
        q = query(request, SandboxQuery)
        caller_type, caller_id, path = q.caller_type, q.caller_id, q.path
    from . import runtime

    return ok(runtime.console_sandbox(agent, ctx.account.id, caller_type, caller_id, action, path))


# ------------------------------------------------------------------ messages, logs, statistics


def _backing(ctx, agent_id) -> tuple[Agent, App]:
    agent = service.get_agent(ctx, agent_id)
    return agent, service.backing_app(agent)


class ChatMessagesQuery(BaseModel):
    conversation_id: str
    first_id: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


@console
def chat_messages(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    q = query(request, ChatMessagesQuery)
    conversation = Conversation.objects.filter(
        id=lookup_id(q.conversation_id), app_id=app.id, from_source="console", from_account_id=ctx.account.id, is_deleted=False
    ).first()
    if conversation is None:
        raise ApiError(404, "not_found", "Conversation Not Exists.")
    from . import logs

    return ok(logs.chat_history(app, conversation, q.first_id, q.limit))


@console
def chat_stop(request, ctx, agent_id, task_id):
    agent = service.get_agent(ctx, agent_id)
    from . import runtime

    runtime.stop_task(agent, task_id, ctx.account.id)
    return success()


@console
def suggested_questions(request, ctx, agent_id, message_id):
    agent, app = _backing(ctx, agent_id)
    message = Message.objects.filter(id=message_id, app_id=app.id, from_account_id=ctx.account.id).first()
    if message is None:
        raise ApiError(404, "not_found", "Message not found")
    return ok({"data": []})


@console
def message_get(request, ctx, agent_id, message_id):
    agent, app = _backing(ctx, agent_id)
    from . import logs

    return ok(logs.message_detail(app, message_id))


@console
def feedbacks(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    from apps.applications import console as app_console

    return app_console.feedbacks.__wrapped__(request, ctx, app_id=app.id)


@console
def log_sources(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    from . import logs

    return ok(logs.sources(agent, app))


@console
def log_conversations(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    from . import logs

    return ok(logs.conversations(request, agent, app))


@console
def log_messages(request, ctx, agent_id, conversation_id):
    agent, app = _backing(ctx, agent_id)
    from . import logs

    return ok(logs.conversation_messages(request, agent, app, conversation_id, ctx.account.id))


@console
def statistics_summary(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    from . import logs

    return ok(logs.statistics(request, ctx, app))


@console
def referencing_workflows(request, ctx, agent_id):
    service.get_agent(ctx, agent_id)
    return ok({"data": []})


# ------------------------------------------------------------------ Service API access


def api_access(agent: Agent, app: App) -> dict:
    from apps.applications.fields import api_base_url
    from apps.workspaces.models import ApiToken

    base = api_base_url()
    return {
        "enabled": app.enable_api,
        "access_ready": fields.access_ready(agent, app),
        "streaming_only": True,
        "service_api_base_url": base,
        "chat_endpoint": f"{base}/chat-messages",
        "stop_endpoint": f"{base}/chat-messages/{{task_id}}/stop",
        "conversations_endpoint": f"{base}/conversations",
        "messages_endpoint": f"{base}/messages",
        "files_upload_endpoint": f"{base}/files/upload",
        "parameters_endpoint": f"{base}/parameters",
        "info_endpoint": f"{base}/info",
        "meta_endpoint": f"{base}/meta",
        "api_rpm": app.api_rpm,
        "api_rph": app.api_rph,
        "api_key_count": ApiToken.objects.filter(app_id=app.id, type="app").count(),
    }


@console
def api_access_get(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    return ok(api_access(agent, app))


@console
def api_enable(request, ctx, agent_id):
    _editor(ctx)
    agent, app = _backing(ctx, agent_id)
    payload = body(request, schemas.AgentApiStatusPayload)
    app.enable_api = payload.enable_api
    app.updated_by, app.updated_at = ctx.account.id, utcnow()
    app.save(update_fields=["enable_api", "updated_by", "updated_at"])
    return ok(api_access(agent, app))


def _app_view(view, request, ctx, app: App, **kwargs):
    return getattr(view, "__wrapped__", view)(request, ctx, **kwargs)


@console
def api_keys(request, ctx, agent_id):
    from apps.workspaces import access_keys as keys

    agent, app = _backing(ctx, agent_id)
    view = keys.app_keys if request.method == "GET" else keys.app_key_create
    return _app_view(view, request, ctx, app, resource_id=app.id)


@console
def api_key_delete(request, ctx, agent_id, api_key_id):
    from apps.workspaces import access_keys as keys

    agent, app = _backing(ctx, agent_id)
    return _app_view(keys.app_key_delete, request, ctx, app, resource_id=app.id, api_key_id=api_key_id)


@console
def feedbacks_view(request, ctx, agent_id):
    from apps.applications import console as app_console

    agent, app = _backing(ctx, agent_id)
    return _app_view(app_console.feedbacks, request, ctx, app, app_id=app.id)


# ------------------------------------------------------------------ audio


@console
def text_to_audio(request, ctx, agent_id):
    from apps.applications import console as app_console

    agent, app = _backing(ctx, agent_id)
    return _app_view(app_console.text_to_audio, request, ctx, app, app_id=app.id)


@console
def text_to_audio_voices(request, ctx, agent_id):
    from apps.applications import console as app_console

    agent, app = _backing(ctx, agent_id)
    return _app_view(app_console.text_to_audio_voices, request, ctx, app, app_id=app.id)


@console
def audio_to_text(request, ctx, agent_id):
    from apps.applications import console as app_console

    agent, app = _backing(ctx, agent_id)
    return _app_view(app_console.audio_to_text, request, ctx, app, app_id=app.id)


# ------------------------------------------------------------------ trace


@console
def trace(request, ctx, agent_id):
    from . import tracing

    agent, app = _backing(ctx, agent_id)
    if request.method == "POST":
        _editor(ctx)
        tracing.set_trace(app, body(request, schemas.AppTracePayload))
    return ok(tracing.trace_state(app))


@console
def trace_capabilities(request, ctx, agent_id):
    from . import tracing

    service.get_agent(ctx, agent_id)
    return ok(tracing.capabilities(query(request, tracing.TraceProviderQuery, style="pydantic").tracing_provider))


@console
def app_trace_capabilities(request, ctx, app_id):
    from . import tracing

    return ok(tracing.capabilities(query(request, tracing.TraceProviderQuery, style="pydantic").tracing_provider))


@console
def trace_config(request, ctx, agent_id):
    agent, app = _backing(ctx, agent_id)
    return _trace_config(request, ctx, app)


@console
def app_trace_config(request, ctx, app_id):
    """The tracing configuration of an app (same contract as an agent's, flow zs)."""
    from apps.applications.views import get_app

    return _trace_config(request, ctx, get_app(ctx, app_id), app_route=True)


def _trace_config(request, ctx, app, app_route: bool = False):
    from . import tracing

    # the app route answers a missing provider with the fields-style 422 (zs); the agent route with pydantic's 400 (zc)
    style = "fields" if app_route else "pydantic"
    if request.method == "GET":
        provider = query(request, tracing.TraceProviderQuery, style=style).tracing_provider
        return ok(tracing.get_app_config(app, provider) if app_route else tracing.get_config(app, provider))
    _editor(ctx)
    if request.method == "DELETE":
        tracing.delete_config(app, query(request, tracing.TraceProviderQuery, style=style).tracing_provider)
        return no_content()
    payload = body(request, schemas.TraceConfigPayload)
    if request.method == "POST":
        return ok(tracing.create_config(app, payload, app_route=app_route), status=201)
    return ok(tracing.update_config(app, payload, app_route=app_route))


@console
def trace_run(request, ctx, agent_id, message_id):
    from . import tracing

    agent, app = _backing(ctx, agent_id)
    if request.method == "POST":
        tracing.retry(app, message_id)
    return ok(tracing.run_state(app, message_id))
