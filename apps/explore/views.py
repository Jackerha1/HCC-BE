"""Explore page of the console [Hợp đồng: routes, fields and errors as Dify 1.20.0 Community answers them, flow zq].

- Recommended apps: the built-in templates (apps.explore.templates), the recommended_apps table (`database` mode) or a
  template server (`remote` mode, falling back to the built-in set when it does not answer).
- Installed apps: every app of the workspace is installed in it when created. The routes under an installed app run
  the app as the signed-in account (invoke_from "explore", from_source "console"): like the web app, without usage in
  the stream and with node data hidden, but keyed by the account. A missing installed app, conversation or message
  answers a 404 carrying a request id.
- Trial apps: with ENABLE_TRIAL_APP off (the Community default) the app routes answer 404 app_not_found for an app
  that is no trial app, the run routes 403 trial_app_feature_disabled; with it on, an app of the trial_apps table runs
  like an installed app up to its trial limit per account.
"""

import httpx
from django.conf import settings
from django.db.models import F
from pydantic import BaseModel, Field

from apps.applications import messages as msgs
from apps.applications.models import App, Conversation, InstalledApp, Message, PinnedConversation, SavedMessage, Site
from apps.apps_runtime import audio
from apps.apps_runtime import generate as gen
from apps.service_api import views as service
from core.errors import ApiError, not_found, traced
from core.http import console, no_content, ok, success
from core.ids import lookup_id
from core.payload import body, json_body, query_dict, validate

from . import templates
from .models import AccountTrialAppRecord, ExploreBanner, RecommendedApp, TrialApp

DEFAULT_LANGUAGE = "en-US"


# ------------------------------------------------------------------------------------- recommended apps


def _language(request, ctx) -> str:
    return request.GET.get("language") or getattr(ctx.account, "interface_language", None) or DEFAULT_LANGUAGE


def _remote(path: str):
    domain = (settings.HOSTED_FETCH_APP_TEMPLATES_REMOTE_DOMAIN or "").rstrip("/")
    try:
        resp = httpx.get(f"{domain}{path}", timeout=10)
    except httpx.HTTPError:
        return None
    return resp.json() if resp.status_code == 200 else None


def _database_rows(language: str, learn: bool = False) -> list[dict]:
    rows = RecommendedApp.objects.filter(is_listed=True, language=language)
    if not rows.exists():
        rows = RecommendedApp.objects.filter(is_listed=True, language=DEFAULT_LANGUAGE)
    if learn:
        rows = rows.filter(is_learn_dify=True)
    apps = {a.id: a for a in App.objects.filter(id__in=[r.app_id for r in rows], status="normal")}
    sites = {s.app_id: s for s in Site.objects.filter(app_id__in=list(apps))}
    out = []
    for row in rows.order_by("position"):
        app = apps.get(row.app_id)
        if app is None:
            continue
        site = sites.get(app.id)
        description = row.description.get(language) or row.description.get(DEFAULT_LANGUAGE) if isinstance(row.description, dict) else None
        out.append(
            {
                "app": {
                    "id": str(app.id),
                    "name": app.name,
                    "mode": app.mode,
                    "icon": app.icon,
                    "icon_type": app.icon_type,
                    "icon_url": None,
                    "icon_background": app.icon_background,
                },
                "app_id": str(app.id),
                "description": description or (site.description if site else None),
                "copyright": row.copyright or None,
                "privacy_policy": row.privacy_policy or None,
                "custom_disclaimer": row.custom_disclaimer or None,
                "categories": row.categories or [row.category],
                "position": row.position,
                "is_listed": row.is_listed,
                "can_trial": False,
            }
        )
    return out


def _catalogue(language: str, learn: bool = False) -> dict:
    mode = settings.HOSTED_FETCH_APP_TEMPLATES_MODE
    if mode == "remote":
        found = _remote(f"/apps?language={language}")
        if isinstance(found, dict) and "recommended_apps" in found:
            if learn:
                found = {"recommended_apps": [a for a in found["recommended_apps"] if a.get("is_learn_dify")]}
            return found
    if mode == "database":
        rows = _database_rows(language, learn)
        cats: list[str] = []
        for row in rows:
            cats += [c for c in row["categories"] if c not in cats]
        return {"recommended_apps": rows} if learn else {"recommended_apps": rows, "categories": cats}
    if learn:
        return {"recommended_apps": templates.listing(learn=True)}
    return {"recommended_apps": templates.listing(), "categories": templates.categories()}


@console
def recommended_apps(request, ctx):
    return ok(_catalogue(_language(request, ctx)))


@console
def learn_apps(request, ctx):
    return ok(_catalogue(_language(request, ctx), learn=True))


@console
def recommended_app(request, ctx, app_id):
    mode = settings.HOSTED_FETCH_APP_TEMPLATES_MODE
    found = None
    if mode == "remote":
        found = _remote(f"/apps/{app_id}")
    if found is None and mode == "database":
        row = RecommendedApp.objects.filter(app_id=app_id, is_listed=True).first()
        app = App.objects.filter(id=row.app_id, status="normal").first() if row else None
        if app is not None:
            from apps.workflows import dsl

            found = {
                "id": str(app.id),
                "name": app.name,
                "icon": app.icon,
                "icon_background": app.icon_background,
                "mode": app.mode,
                "export_data": dsl.export_yaml(app),
                "can_trial": False,
                "package_url": None,
                "version_id": None,
            }
    if found is None and mode != "database":
        found = templates.detail(str(app_id))
    if found is None:
        raise ApiError(404, "recommended_app_not_found", "Recommended app not found.")
    return ok(found)


def banners(request):
    """Banners of the Explore page (no session needed): the enabled ones of the language, when banners are on."""
    if not settings.ENABLE_EXPLORE_BANNER:
        return ok([])
    rows = ExploreBanner.objects.filter(status="enabled", language=request.GET.get("language") or DEFAULT_LANGUAGE).order_by("sort")
    return ok([{"id": str(r.id), "content": r.content, "link": r.link, "sort": r.sort, "status": r.status} for r in rows])


# ------------------------------------------------------------------------------------- installed apps


class Explore:
    """An app run from Explore by the signed-in account."""

    def __init__(self, ctx, app: App, installed: InstalledApp | None = None):
        self.ctx, self.app, self.installed = ctx, app, installed
        self.account = ctx.account

    def caller(self) -> gen.Caller:
        return gen.Caller("explore", account_id=self.account.id)


def _installed_row(ctx, installed_app_id) -> InstalledApp:
    row = InstalledApp.objects.filter(id=lookup_id(installed_app_id), tenant_id=ctx.tenant.id).first()
    if row is None or not App.objects.filter(id=row.app_id, status="normal").exists():
        raise traced(404, "installed_app_not_found", "The app was not found in this workspace.")
    return row


def installed_app(handler):
    @console
    def view(request, ctx, installed_app_id, **kwargs):
        row = _installed_row(ctx, installed_app_id)
        return handler(request, Explore(ctx, App.objects.get(id=row.app_id), row), **kwargs)

    view.__name__ = handler.__name__
    return view


def _app_dict(app: App) -> dict:
    return {
        "id": str(app.id),
        "name": app.name,
        "mode": app.mode,
        "icon": app.icon,
        "icon_type": app.icon_type,
        "icon_url": None,
        "icon_background": app.icon_background,
        "description": app.description,
        "use_icon_as_answer_icon": app.use_icon_as_answer_icon,
    }


def _installed_dict(row: InstalledApp, app: App, ctx) -> dict:
    return {
        "id": str(row.id),
        "app": _app_dict(app),
        "app_owner_tenant_id": str(row.app_owner_tenant_id),
        "is_pinned": row.is_pinned,
        "last_used_at": int(row.last_used_at.timestamp()) if row.last_used_at else None,
        "editable": ctx.is_editor,
    }


class InstalledListQuery(BaseModel):
    app_id: str | None = None
    name: str | None = None
    limit: int = Field(default=100, ge=1, le=100)


@console
def installed_apps(request, ctx):
    """The workspace's web apps: pinned first, then the most recently used (never used last), then by id. `name` keeps
    the apps whose name contains it, case ignored."""
    q = validate(InstalledListQuery, query_dict(request))
    rows = InstalledApp.objects.filter(tenant_id=ctx.tenant.id)
    if q.app_id:
        rows = rows.filter(app_id=lookup_id(q.app_id))
    apps_q = App.objects.filter(status="normal")
    if q.name and q.name.strip():
        apps_q = apps_q.filter(name__icontains=q.name.strip())
    apps = {a.id: a for a in apps_q.filter(id__in=rows.values_list("app_id", flat=True))}
    ordered = rows.filter(app_id__in=list(apps)).order_by("-is_pinned", F("last_used_at").desc(nulls_last=True), "id")
    items = [_installed_dict(r, apps[r.app_id], ctx) for r in ordered[: q.limit]]
    return ok({"installed_apps": items, "has_more": False, "next_cursor": None})


class PinPayload(BaseModel):
    is_pinned: bool | None = None


@console
def installed_app_detail(request, ctx, installed_app_id):
    row = _installed_row(ctx, installed_app_id)
    if request.method == "PATCH":
        payload = body(request, PinPayload)
        if payload.is_pinned is not None:
            row.is_pinned = payload.is_pinned
            row.save(update_fields=["is_pinned"])
        return ok({"result": "success", "message": "App info updated successfully"})
    return ok(_installed_dict(row, App.objects.get(id=row.app_id), ctx))


# ---- the app behind an installed app

NOT_CHAT = ("not_chat_app", "App mode is invalid.")
NOT_COMPLETION = ("not_completion_app", "Not Completion App")
NOT_WORKFLOW = ("not_workflow_app", "Only support workflow app.")


def _require(x: Explore, modes, error):
    if x.app.mode not in modes:
        raise ApiError(400, *error)


def _conversation(x: Explore, c_id) -> Conversation:
    row = Conversation.objects.filter(
        id=lookup_id(c_id), app_id=x.app.id, from_account_id=x.account.id, invoke_from="explore", is_deleted=False
    ).first()
    if row is None:
        raise traced(404, "conversation_not_found", "The conversation was not found for this account and app.")
    return row


def _message(x: Explore, message_id) -> Message:
    row = Message.objects.filter(id=lookup_id(message_id), app_id=x.app.id, from_account_id=x.account.id).first()
    if row is None:
        raise traced(404, "message_not_found", "The message was not found for this account and app.")
    return row


def meta(request, x: Explore):
    return ok({"tool_icons": {}})


def parameters(request, x: Explore):
    return ok(service.parameters_dict(x.app))


def chat_messages(request, x: Explore):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    payload = validate(service.ChatRequestPayload, json_body(request), style="pydantic")
    data = json_body(request) or {}
    if x.app.mode == "advanced-chat":
        return _chatflow(x, payload)
    run = gen.Run(
        gen.Spec(
            app=x.app,
            config=service.run_config(x.app),
            caller=x.caller(),
            query=payload.query,
            inputs=payload.inputs,
            files=payload.files or [],
            conversation_id=payload.conversation_id or None,
            parent_message_id=data.get("parent_message_id"),
            auto_generate_name=payload.auto_generate_name,
        )
    )
    # Explore always streams a chat answer, whatever response_mode says (zq rec-1 #31: blocking asked, an event stream
    # answered); completions keep the mode asked for
    return gen.respond(run, "streaming")


def _chatflow(x: Explore, payload):
    from apps.workflows import chat as wchat
    from apps.workflows import drafts, runner

    workflow = drafts.get_published(x.app)
    if workflow is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    conversation_id = payload.conversation_id or None
    if (
        conversation_id
        and not Conversation.objects.filter(
            id=lookup_id(conversation_id), app_id=x.app.id, from_account_id=x.account.id, is_deleted=False
        ).exists()
    ):
        raise not_found("Conversation Not Exists.")
    chat = wchat.ChatContext.start(
        x.app,
        workflow,
        account_id=x.account.id,
        query=payload.query,
        inputs=payload.inputs or {},
        conversation_id=conversation_id,
        invoke_from="explore",
    )
    spec = runner.RunSpec(
        tenant_id=str(x.app.tenant_id),
        app=x.app,
        workflow=workflow,
        inputs=payload.inputs or {},
        files=payload.files or [],
        account_id=str(x.account.id),
        user_ref=str(x.account.id),
        invoke_from="explore",
        triggered_from="app-run",
        chat=chat,
    )
    from apps.workflows.execution import stream_in_worker

    return stream_in_worker(spec)  # always streamed, as a basic chat answer is


def completion_messages(request, x: Explore):
    _require(x, ("completion",), NOT_COMPLETION)
    payload = validate(service.CompletionRequestPayload, json_body(request), style="pydantic")
    run = gen.Run(
        gen.Spec(
            app=x.app,
            config=service.run_config(x.app),
            caller=x.caller(),
            query=payload.query,
            inputs=payload.inputs,
            files=payload.files or [],
        )
    )
    return gen.respond(run, payload.response_mode)


def chat_stop(request, x: Explore, task_id):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    gen.request_stop(task_id)
    return success()


def completion_stop(request, x: Explore, task_id):
    _require(x, ("completion",), NOT_COMPLETION)
    gen.request_stop(task_id)
    return success()


def _pinned_ids(x: Explore):
    return list(
        PinnedConversation.objects.filter(app_id=x.app.id, created_by=x.account.id, created_by_role="account").values_list(
            "conversation_id", flat=True
        )
    )


def conversations(request, x: Explore):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    params = validate(service.ConversationQuery, query_dict(request))
    rows = Conversation.objects.filter(app_id=x.app.id, from_account_id=x.account.id, invoke_from="explore", is_deleted=False)
    pinned = _pinned_ids(x)
    if params.pinned == "true":
        rows = rows.filter(id__in=pinned)
    elif params.pinned == "false":
        rows = rows.exclude(id__in=pinned)
    field = params.sort_by.lstrip("-")
    descending = params.sort_by.startswith("-")
    if params.last_id:
        last = rows.filter(id=lookup_id(params.last_id)).first()
        if last is None:
            raise ApiError(
                404, "conversation_cursor_not_found", "The conversation cursor is not in the current list. Refresh the list and try again."
            )
        rows = rows.filter(**{f"{field}__lt" if descending else f"{field}__gt": getattr(last, field)})
    items = list(rows.order_by(params.sort_by, "-id" if descending else "id")[: params.limit + 1])
    return ok(
        {"limit": params.limit, "has_more": len(items) > params.limit, "data": [msgs.simple_conversation(c) for c in items[: params.limit]]}
    )


def conversation_delete(request, x: Explore, c_id):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    from apps.applications.tasks import delete_conversation

    conversation = _conversation(x, c_id)
    delete_conversation(conversation)
    PinnedConversation.objects.filter(conversation_id=conversation.id).delete()
    return no_content()


def conversation_name(request, x: Explore, c_id):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    payload = body(request, service.RenamePayload)
    return ok(service.rename(x.app, _conversation(x, c_id), payload))


def conversation_pin(request, x: Explore, c_id):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    conversation = _conversation(x, c_id)
    if not PinnedConversation.objects.filter(app_id=x.app.id, conversation_id=conversation.id, created_by=x.account.id).exists():
        PinnedConversation.objects.create(
            app_id=x.app.id, conversation_id=conversation.id, created_by=x.account.id, created_by_role="account"
        )
    return success()


def conversation_unpin(request, x: Explore, c_id):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    conversation = _conversation(x, c_id)
    PinnedConversation.objects.filter(app_id=x.app.id, conversation_id=conversation.id, created_by=x.account.id).delete()
    return success()


def messages(request, x: Explore):
    _require(x, service.CHAT_APPS, NOT_CHAT)
    params = validate(service.MessageQuery, query_dict(request))
    conversation = _conversation(x, params.conversation_id)
    rows = Message.objects.filter(conversation_id=conversation.id)
    if params.first_id:
        first = rows.filter(id=lookup_id(params.first_id)).first()
        if first is None:
            raise ApiError(404, "not_found", "First Message Not Exists.")
        rows = rows.filter(created_at__lt=first.created_at).exclude(id=first.id)
    items = list(rows.order_by("-created_at")[: params.limit + 1])
    data = [service.message_row(m, with_metadata=True) for m in reversed(items[: params.limit])]
    return ok({"limit": params.limit, "has_more": len(items) > params.limit, "data": data})


def message_feedback(request, x: Explore, message_id):
    from apps.applications.console import save_feedback

    data = json_body(request) or {}
    message = _message(x, message_id)
    save_feedback(x.app, message, data.get("rating"), data.get("content"), source="user", account_id=x.account.id)
    return success()


def more_like_this(request, x: Explore, message_id):
    from typing import Literal

    class Query(BaseModel):
        response_mode: Literal["blocking", "streaming"]

    _require(x, ("completion",), NOT_COMPLETION)
    params = validate(Query, query_dict(request))
    message = _message(x, message_id)
    if not (service.app_features(x.app).get("more_like_this") or {}).get("enabled"):
        raise ApiError(403, "app_more_like_this_disabled", "The 'More like this' feature is disabled. Please refresh your page.")
    run = gen.Run(
        gen.Spec(
            app=x.app,
            config=service.run_config(x.app),
            caller=x.caller(),
            query=message.query,
            inputs=message.inputs or {},
            message_id=str(message.id),
            stream_model=params.response_mode == "streaming",
        )
    )
    return gen.respond(run, params.response_mode)


def suggested_questions(request, x: Explore, message_id):
    from apps.apps_runtime import naming

    _require(x, service.CHAT_APPS, NOT_CHAT)
    return ok({"data": naming.suggested_questions(x.app, _message(x, message_id))})


def _saved_row(message: Message) -> dict:
    return {
        "id": str(message.id),
        "inputs": message.inputs or {},
        "query": message.query,
        "answer": message.answer,
        "message_files": [],
        "feedback": msgs.user_feedback(message),
        "created_at": int(message.created_at.timestamp()),
    }


def saved_messages(request, x: Explore):
    _require(x, ("completion",), NOT_COMPLETION)
    if request.method == "POST":
        message_id = (json_body(request) or {}).get("message_id")
        message = Message.objects.filter(id=lookup_id(message_id), app_id=x.app.id, from_account_id=x.account.id).first()
        if message is None:
            raise not_found("Message Not Exists.")
        if not SavedMessage.objects.filter(app_id=x.app.id, message_id=message.id, created_by=x.account.id).exists():
            SavedMessage.objects.create(app_id=x.app.id, message_id=message.id, created_by=x.account.id, created_by_role="account")
        return success()
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    rows = SavedMessage.objects.filter(app_id=x.app.id, created_by=x.account.id, created_by_role="account").order_by("-created_at")
    last_id = request.GET.get("last_id")
    if last_id:
        last = rows.filter(message_id=lookup_id(last_id)).first()
        if last is None:
            return ok({"limit": limit, "has_more": False, "data": []})
        rows = rows.filter(created_at__lt=last.created_at)
    items = list(rows[: limit + 1])
    found = {m.id: m for m in Message.objects.filter(id__in=[s.message_id for s in items[:limit]])}
    return ok(
        {
            "limit": limit,
            "has_more": len(items) > limit,
            "data": [_saved_row(found[s.message_id]) for s in items[:limit] if s.message_id in found],
        }
    )


def saved_message_delete(request, x: Explore, message_id):
    _require(x, ("completion",), NOT_COMPLETION)
    SavedMessage.objects.filter(app_id=x.app.id, message_id=lookup_id(message_id), created_by=x.account.id).delete()
    return no_content()


def workflow_run(request, x: Explore):
    from apps.workflows import drafts, runner
    from apps.workflows.execution import stream_in_worker

    _require(x, ("workflow",), NOT_WORKFLOW)
    data = json_body(request) or {}
    workflow = drafts.get_published(x.app)
    if workflow is None:
        raise ApiError(400, "bad_request", "Workflow not published")
    spec = runner.RunSpec(
        tenant_id=str(x.app.tenant_id),
        app=x.app,
        workflow=workflow,
        inputs=data.get("inputs") or {},
        files=data.get("files") or [],
        account_id=str(x.account.id),
        user_ref=str(x.account.id),
        invoke_from="explore",
        triggered_from="app-run",
        app_log_from="installed-app",
    )
    return stream_in_worker(spec)


def workflow_stop(request, x: Explore, task_id):
    from apps.workflows import runner

    _require(x, ("workflow",), NOT_WORKFLOW)
    runner.request_stop(task_id)
    return success()


def text_to_audio(request, x: Explore):
    data = json_body(request) or {}
    return audio.text_to_speech(
        x.app, user_id=str(x.account.id), text=data.get("text"), voice=data.get("voice"), message_id=data.get("message_id")
    )


def audio_to_text(request, x: Explore):
    return ok(audio.speech_to_text(x.app, request.FILES.get("file"), user_id=str(x.account.id)))


def file_upload(request, x: Explore):
    return ok(service.upload_for(x.app, x.account, request, role="account"), status=201)


def remote_upload(request, x: Explore):
    from apps.files import views as files

    return files.remote_upload_for(request, x.ctx, role="account")


# ------------------------------------------------------------------------------------- trial apps


def _trial_feature_off():
    return ApiError(403, "trial_app_feature_disabled", "Trial app feature is not enabled.")


def _trial_app(app_id) -> App:
    row = TrialApp.objects.filter(app_id=lookup_id(app_id)).first()
    app = App.objects.filter(id=row.app_id, status="normal").first() if row else None
    if app is None:
        raise ApiError(404, "app_not_found", "App not found.")
    return app


def trial_info(handler):
    """A trial app's description (no session needed): the app of the trial_apps table, else 404."""

    def view(request, app_id, **kwargs):
        return handler(request, _trial_app(app_id), **kwargs)

    view.__name__ = handler.__name__
    return view


def trial_run(handler):
    """A trial app's run route: needs a session and ENABLE_TRIAL_APP; each run counts against the app's trial limit."""

    @console
    def view(request, ctx, app_id, **kwargs):
        if not settings.ENABLE_TRIAL_APP:
            raise _trial_feature_off()
        app = _trial_app(app_id)
        limit = TrialApp.objects.get(app_id=app.id).trial_limit
        record, _ = AccountTrialAppRecord.objects.get_or_create(account_id=ctx.account.id, app_id=app.id, defaults={"count": 0})
        if request.method == "POST" and handler.__name__ in ("chat_messages", "completion_messages", "workflow_run"):
            if record.count >= limit:
                raise ApiError(403, "trial_app_limit_exceeded", "The trial limit of this app is used up.")
            AccountTrialAppRecord.objects.filter(id=record.id).update(count=F("count") + 1)
        return handler(request, Explore(ctx, app), **kwargs)

    view.__name__ = handler.__name__
    return view


@console
def trial_app(request, ctx, app_id):
    app = _trial_app(app_id)
    return ok(
        {
            "id": str(app.id),
            "name": app.name,
            "mode": app.mode,
            "icon": app.icon,
            "icon_type": app.icon_type,
            "icon_background": app.icon_background,
            "description": app.description,
        }
    )


class TrialExportQuery(BaseModel):
    version_id: str


def trial_export(request, app_id):
    from apps.workflows import dsl

    validate(TrialExportQuery, query_dict(request))
    return ok({"data": dsl.export_yaml(_trial_app(app_id))})


@trial_info
def trial_parameters(request, app):
    return ok(service.parameters_dict(app))


@trial_info
def trial_site(request, app):
    site = Site.objects.filter(app_id=app.id).first()
    return ok(service.site_dict(site) if site else {})


@trial_info
def trial_datasets(request, app):
    from apps.datasets.models import AppDatasetJoin, Dataset

    ids = AppDatasetJoin.objects.filter(app_id=app.id).values_list("dataset_id", flat=True)
    return ok({"data": [{"id": str(d.id), "name": d.name, "description": d.description} for d in Dataset.objects.filter(id__in=ids)]})


@trial_info
def trial_workflows(request, app):
    import json

    from apps.workflows import drafts

    workflow = drafts.get_published(app)
    return ok(
        {
            "id": str(workflow.id) if workflow else None,
            "graph": json.loads(workflow.graph) if workflow else {},
            "features": json.loads(workflow.features or "{}") if workflow else {},
        }
    )


@trial_info
def trial_agent_composer(request, app):
    raise ApiError(404, "app_not_found", "App not found.")
