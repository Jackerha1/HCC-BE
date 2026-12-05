"""Console routes of apps beyond create/read/delete: list, edit, star, recent, site and switches,
copy, tracing switch, prompt templates, the debugger of apps configured without a workflow, their
logs (conversations, messages, feedback), statistics and the speech routes [Hợp đồng: Dify 1.20.0
paths, fields and errors, flow t].

Measured on Dify 1.20.0 (flow t):
- the list falls back to the prompt (pre_prompt) when an app has no description
- name, icon, site-enable and api-enable answer a shorter app shape with empty permission_keys
- PUT /apps/<id> sets max_active_requests to 0 when the body has none
- statistics leave out debugger conversations (so a fresh app answers {"data": []})
- the console stop answers success for any task id
"""

import json
import secrets
import uuid
from decimal import Decimal
from typing import Literal

from django.db.models import Q
from pydantic import BaseModel, Field, field_validator

from apps.apps_runtime import generate as gen
from core.errors import ApiError
from core.http import console, no_content, ok, success
from core.payload import body, json_body, query_dict, validate
from core.timefmt import epoch, utcnow, utcnow_seconds

from . import fields
from . import messages as views_msg
from .models import App, AppModelConfig, AppStar, Conversation, Message, MessageFeedback, Site, TraceAppConfig
from .views import create, get_app, new_model_config, require_editor, site_code

LANGUAGES = ("en-US", "zh-Hans", "zh-Hant", "pt-BR", "es-ES", "fr-FR", "de-DE", "ja-JP", "ko-KR", "ru-RU", "it-IT", "uk-UA", "vi-VN",
             "pl-PL", "ro-RO", "tr-TR", "fa-IR", "sl-SI", "th-TH", "id-ID", "ar-TN", "hi-IN", "nl-NL")
CHAT_MODES = {"chat", "agent-chat", "agent"}


def mode_error(modes) -> ApiError:
    return ApiError(404, "app_not_found", f"App mode is not in the supported list: {modes}")


def require_mode(app: App, allowed, shown: str):
    if app.mode not in allowed:
        raise mode_error(shown)


# ------------------------------------------------------------------------------------- shapes


def short_app(app: App) -> dict:
    """The app as name, icon and the switches answer it."""
    detail = fields.app_detail(app)
    keep = ("id", "name", "description", "mode", "icon", "icon_background", "enable_site", "enable_api", "model_config", "workflow",
            "workflow_type", "workflow_kind", "tracing", "use_icon_as_answer_icon", "created_by", "created_at", "updated_by", "updated_at",
            "access_mode", "tags", "maintainer")
    out = {k: detail[k] for k in keep}
    out["permission_keys"] = []
    return out


def list_item(app: App, account_id) -> dict:
    from apps.accounts.models import Account

    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    config_part = None
    if config is not None:
        config_part = {"model": fields._json(config.model), "pre_prompt": config.pre_prompt,
                       "created_by": str(config.created_by) if config.created_by else None,
                       "created_at": epoch(config.created_at), "updated_by": str(config.updated_by) if config.updated_by else None,
                       "updated_at": epoch(config.updated_at)}
    workflow = None
    if app.workflow_id:
        from apps.workflows.models import Workflow

        row = Workflow.objects.filter(id=app.workflow_id).first()
        if row is not None:
            workflow = {"id": str(row.id), "type": row.type, "kind": "standard", "created_by": str(row.created_by),
                        "created_at": epoch(row.created_at), "updated_by": str(row.updated_by) if row.updated_by else None,
                        "updated_at": epoch(row.updated_at)}
    author = Account.objects.filter(id=app.created_by).first() if app.created_by else None
    description = app.description or ((config.pre_prompt or "") if config is not None else "")
    return {
        "id": str(app.id), "name": app.name, "max_active_requests": app.max_active_requests, "description": description, "mode": app.mode,
        "icon_type": app.icon_type, "icon": app.icon, "icon_background": app.icon_background, "model_config": config_part,
        "workflow": workflow, "workflow_type": workflow["type"] if workflow else None, "workflow_kind": "standard" if workflow else None,
        "use_icon_as_answer_icon": app.use_icon_as_answer_icon, "created_by": str(app.created_by) if app.created_by else None,
        "created_at": epoch(app.created_at), "updated_by": str(app.updated_by) if app.updated_by else None,
            "updated_at": epoch(app.updated_at),
        "tags": fields.app_tags(app), "access_mode": None, "create_user_name": None, "author_name": author.name if author else None,
        "has_draft_trigger": False, "permission_keys": fields.PERMISSION_KEYS, "bound_agent_id": None, "app_id": None,
        "is_starred": AppStar.objects.filter(app_id=app.id, account_id=account_id).exists(),
        "maintainer": str(app.maintainer) if app.maintainer else None, "icon_url": None,
    }


def site_short(site: Site) -> dict:
    return {"app_id": str(site.app_id), "access_token": site.code, "code": site.code, "title": site.title, "icon": site.icon,
            "icon_background": site.icon_background, "description": site.description, "default_language": site.default_language,
            "customize_domain": site.customize_domain, "copyright": site.copyright, "privacy_policy": site.privacy_policy,
            "custom_disclaimer": site.custom_disclaimer, "customize_token_strategy": site.customize_token_strategy,
            "prompt_public": site.prompt_public, "show_workflow_steps": site.show_workflow_steps,
            "use_icon_as_answer_icon": site.use_icon_as_answer_icon, "input_placeholder": site.input_placeholder}


# ------------------------------------------------------------------------------------- list, edit


class AppListQuery(BaseModel):
    page: int = Field(default=1, ge=1, le=99999)
    limit: int = Field(default=20, ge=1, le=100)
    mode: Literal["completion", "chat", "advanced-chat", "workflow", "agent-chat", "agent", "channel", "all"] = "all"
    name: str | None = None
    tag_ids: str | None = None
    is_created_by_me: bool | None = None


def _page(rows, page: int, limit: int, account_id) -> dict:
    total = rows.count()
    items = list(rows[(page - 1) * limit : page * limit])
    return {"page": page, "limit": limit, "total": total, "has_more": page * limit < total,
            "data": [list_item(app, account_id) for app in items]}


@console
def app_list(request, ctx):
    params = validate(AppListQuery, query_dict(request), style="pydantic")
    rows = App.objects.filter(tenant_id=ctx.tenant.id, status="normal", is_universal=False)
    if params.mode != "all":
        rows = rows.filter(mode=params.mode)
    if params.name:
        rows = rows.filter(name__icontains=params.name[:30])
    if params.is_created_by_me:
        rows = rows.filter(created_by=ctx.account.id)
    if params.tag_ids:
        from apps.workspaces.models import TagBinding

        tag_ids = [t for t in params.tag_ids.split(",") if t]
        rows = rows.filter(id__in=TagBinding.objects.filter(tag_id__in=tag_ids).values_list("target_id", flat=True))
    return ok(_page(rows.order_by("-created_at", "-id"), params.page, params.limit, ctx.account.id))


@console
def app_starred(request, ctx):
    page = max(int(request.GET.get("page") or 1), 1)
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    starred = AppStar.objects.filter(tenant_id=ctx.tenant.id, account_id=ctx.account.id).values_list("app_id", flat=True)
    rows = App.objects.filter(tenant_id=ctx.tenant.id, status="normal", id__in=list(starred)).order_by("-created_at", "-id")
    return ok(_page(rows, page, limit, ctx.account.id))


@console
def app_recent(request, ctx):
    from apps.accounts.models import Account

    rows = App.objects.filter(tenant_id=ctx.tenant.id, status="normal").order_by("-updated_at", "-created_at")[:8]
    data = []
    for app in rows:
        author = Account.objects.filter(id=app.created_by).first() if app.created_by else None
        data.append({"id": str(app.id), "name": app.name, "icon_type": app.icon_type, "icon": app.icon,
                     "icon_background": app.icon_background,
                     "icon_url": None, "mode": app.mode, "author_name": author.name if author else None,
                     "updated_at": epoch(app.updated_at),
                     "permission_keys": fields.PERMISSION_KEYS, "maintainer": str(app.maintainer) if app.maintainer else None})
    return ok({"data": data})


class UpdatePayload(BaseModel):
    name: str = Field(min_length=1)
    description: str | None = None
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None
    use_icon_as_answer_icon: bool | None = None
    max_active_requests: int | None = None


@console
def app_update(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    payload = body(request, UpdatePayload)
    app.name, app.description = payload.name, payload.description or ""
    app.icon_type, app.icon, app.icon_background = payload.icon_type, payload.icon, payload.icon_background
    app.use_icon_as_answer_icon = bool(payload.use_icon_as_answer_icon)
    app.max_active_requests = payload.max_active_requests or 0
    app.updated_by, app.updated_at = ctx.account.id, utcnow_seconds()
    app.save()
    return ok(fields.app_detail(app))


@console
def app_name(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    app.name = (json_body(request) or {}).get("name") or app.name
    app.updated_by, app.updated_at = ctx.account.id, utcnow_seconds()
    app.save(update_fields=["name", "updated_by", "updated_at"])
    return ok(short_app(app))


@console
def app_icon(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    data = json_body(request) or {}
    app.icon, app.icon_background = data.get("icon", app.icon), data.get("icon_background", app.icon_background)
    app.updated_by, app.updated_at = ctx.account.id, utcnow_seconds()
    app.save(update_fields=["icon", "icon_background", "updated_by", "updated_at"])
    return ok(short_app(app))


@console
def app_star(request, ctx, app_id):
    app = get_app(ctx, app_id)
    if request.method == "DELETE":
        AppStar.objects.filter(app_id=app.id, account_id=ctx.account.id).delete()
    elif not AppStar.objects.filter(app_id=app.id, account_id=ctx.account.id).exists():
        AppStar.objects.create(id=uuid.uuid4(), tenant_id=ctx.tenant.id, app_id=app.id, account_id=ctx.account.id, created_at=utcnow())
    return success()


def _switch(request, ctx, app_id, field: str):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    setattr(app, field, bool((json_body(request) or {}).get(field)))
    app.updated_by, app.updated_at = ctx.account.id, utcnow_seconds()
    app.save(update_fields=[field, "updated_by", "updated_at"])
    return ok(short_app(app))


@console
def site_enable(request, ctx, app_id):
    return _switch(request, ctx, app_id, "enable_site")


@console
def api_enable(request, ctx, app_id):
    return _switch(request, ctx, app_id, "enable_api")


class SitePayload(BaseModel):
    title: str | None = None
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None
    description: str | None = None
    default_language: str | None = None
    chat_color_theme: str | None = None
    chat_color_theme_inverted: bool | None = None
    customize_domain: str | None = None
    copyright: str | None = None
    privacy_policy: str | None = None
    custom_disclaimer: str | None = None
    customize_token_strategy: str | None = None
    prompt_public: bool | None = None
    show_workflow_steps: bool | None = None
    use_icon_as_answer_icon: bool | None = None
    input_placeholder: str | None = None

    @field_validator("default_language")
    @classmethod
    def _language(cls, value):
        if value is not None and value not in LANGUAGES:
            raise ValueError(f"{value} is not a valid language.")
        return value


@console
def site_update(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    payload = body(request, SitePayload)
    site = Site.objects.filter(app_id=app.id).first()
    if site is None:
        raise ApiError(403, "forbidden", "")
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None or key in ("description", "copyright", "privacy_policy", "chat_color_theme", "input_placeholder"):
            setattr(site, key, value if value is not None or key != "custom_disclaimer" else "")
    site.updated_by, site.updated_at = ctx.account.id, utcnow_seconds()
    site.save()
    return ok(site_short(site))


@console
def site_token_reset(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    site = Site.objects.filter(app_id=app.id).first()
    site.code = site_code()
    site.updated_by, site.updated_at = ctx.account.id, utcnow_seconds()
    site.save()
    return ok(site_short(site))


class CopyPayload(BaseModel):
    name: str | None = None
    description: str | None = None
    mode: str | None = None
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None


@console
def app_copy(request, ctx, app_id):
    require_editor(ctx)
    app = get_app(ctx, app_id)
    payload = body(request, CopyPayload)
    new = create(ctx, name=payload.name or app.name, mode=app.mode, description=payload.description if payload.description is not None
                 else app.description, icon_type=payload.icon_type or app.icon_type, icon=payload.icon or app.icon,
                 icon_background=payload.icon_background or app.icon_background, use_icon_as_answer_icon=app.use_icon_as_answer_icon)
    old_site, new_site = Site.objects.filter(app_id=app.id).first(), Site.objects.filter(app_id=new.id).first()
    if old_site is not None and new_site is not None:  # the copy keeps the web app settings, not its code (flow t)
        for key in ("title", "icon_type", "icon", "icon_background", "description", "default_language", "chat_color_theme",
                    "chat_color_theme_inverted", "copyright", "privacy_policy", "custom_disclaimer", "customize_token_strategy",
                    "prompt_public", "show_workflow_steps", "use_icon_as_answer_icon", "input_placeholder"):
            setattr(new_site, key, getattr(old_site, key))
        new_site.save()
    source = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    if source is not None:
        clone = AppModelConfig.objects.get(id=source.id)
        clone.pk = uuid.uuid4()
        clone.id = clone.pk
        clone.app_id = new.id
        clone.created_by = clone.updated_by = ctx.account.id
        clone.created_at = clone.updated_at = utcnow_seconds()
        clone.save(force_insert=True)
        AppModelConfig.objects.filter(app_id=new.id).exclude(id=clone.id).delete()
        new.app_model_config_id = clone.id
        new.save(update_fields=["app_model_config_id"])
    if app.mode in ("workflow", "advanced-chat"):
        from apps.workflows import drafts

        draft = drafts.get_draft(app)
        if draft is not None:
            drafts.save_draft(new, ctx.account.id, graph=json.loads(draft.graph), features=json.loads(draft.features or "{}"),
                              conversation_variables=json.loads(draft.conversation_variables or "[]"))
    return ok(fields.app_detail(new), status=201)


# ------------------------------------------------------------------------------------- tracing, templates


@console
def trace_view(request, ctx, app_id):
    app = get_app(ctx, app_id)
    if request.method == "GET":
        tracing = fields._json(app.tracing) or {}
        return ok({"enabled": bool(tracing.get("enabled")), "tracing_provider": tracing.get("tracing_provider"),
                   "capture_content": bool(tracing.get("capture_content", False)), "capture_agent": bool(tracing.get("capture_agent",
                                                                                                                     True))})
    require_editor(ctx)
    data = json_body(request) or {}
    provider = data.get("tracing_provider")
    if data.get("enabled") and provider:
        if not TraceAppConfig.objects.filter(app_id=app.id, tracing_provider=provider).exists():
            raise ApiError(404, "trace_config_not_found", "Tracing configuration not found.")
    app.tracing = json.dumps({"enabled": bool(data.get("enabled")), "tracing_provider": provider})
    app.save(update_fields=["tracing"])
    return success()


# HCC-BE's own wording of the advanced prompt templates (Dify's texts are not
# copied); the placeholders ({{#context#}}, {{#pre_prompt#}}, {{#histories#}}, {{#query#}}) and the
# shapes are the contract.
CONTEXT_PART = ("Dùng phần ngữ cảnh trong thẻ <context></context> làm kiến thức để trả lời.\n\n<context>\n{{#context#}}\n</context>\n\n"
                "Khi trả lời: nếu không biết thì nói không biết; nếu chưa chắc thì hỏi lại; không nhắc rằng thông tin lấy từ ngữ cảnh; "
                "trả lời bằng ngôn ngữ của câu hỏi.\n")
HISTORY_PART = ("Lịch sử trò chuyện giữa người dùng và trợ lý, trong thẻ <histories></histories>:\n"
                "<histories>\n{{#histories#}}\n</histories>\n\n")


class TemplateQuery(BaseModel):
    app_mode: str
    model_mode: str
    has_context: str = "true"
    model_name: str


@console
def prompt_templates(request, ctx):
    params = validate(TemplateQuery, query_dict(request))
    context = params.has_context == "true"
    prefix = CONTEXT_PART if context else ""
    if params.model_mode == "chat":
        return ok({"chat_prompt_config": {"prompt": [{"role": "system" if params.app_mode == "chat" or context else "user",
                                                        "text": prefix + "{{#pre_prompt#}}"}]}})
    if params.app_mode == "chat":
        text = prefix + "{{#pre_prompt#}}\n" + HISTORY_PART + "Người dùng: {{#query#}}\nTrợ lý: "
        return ok({"completion_prompt_config": {"prompt": {"text": text},
                                                "conversation_histories_role": {"user_prefix": "Human", "assistant_prefix": "Assistant"}},
                   "stop": ["Human:"]})
    return ok({"completion_prompt_config": {"prompt": {"text": prefix + "{{#pre_prompt#}}"}}, "stop": ["Human:"]})


@console
def conversation_variables(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, ("advanced-chat",), "{'advanced-chat'}")
    from apps.workflows.models import WorkflowConversationVariable

    conversation_id = request.GET.get("conversation_id")
    rows = WorkflowConversationVariable.objects.filter(app_id=app.id, conversation_id=conversation_id).order_by("created_at")
    data = []
    for row in rows:
        item = fields._json(row.data, {}) or {}
        value = item.get("value")
        data.append({"id": str(row.id), "name": item.get("name"), "value_type": item.get("value_type"),
                     "value": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
                     "description": item.get("description", ""), "created_at": epoch(row.created_at), "updated_at": epoch(row.updated_at)})
    return ok({"page": 1, "limit": 100, "total": len(data), "has_more": False, "data": data})


@console
def retire_workspaces(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, ("advanced-chat",), "['advanced-chat']")
    return success()


# ------------------------------------------------------------------------------------- debugger


class DebugChatPayload(BaseModel):
    inputs: dict = {}
    query: str
    files: list | None = None
    model_config_: dict = Field(alias="model_config")
    response_mode: Literal["blocking", "streaming"] = "blocking"
    conversation_id: str | None = None
    parent_message_id: str | None = None
    retriever_from: str | None = None


def _debug_spec(ctx, app, data: dict, query: str | None) -> gen.Spec:
    caller = gen.Caller("debugger", account_id=ctx.account.id)
    return gen.Spec(app=app, config=data.get("model_config") or {}, caller=caller, query=query or "", inputs=data.get("inputs") or {},
                    files=data.get("files") or [], conversation_id=data.get("conversation_id") or None,
                    parent_message_id=data.get("parent_message_id"), override=True, auto_generate_name=False)


@console
def debug_chat(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, CHAT_MODES, "{'agent-chat', 'agent', 'chat'}")
    data = json_body(request) or {}
    payload = validate(DebugChatPayload, data, style="pydantic")
    run = gen.Run(_debug_spec(ctx, app, data, payload.query))
    return gen.respond(run, payload.response_mode)


class DebugCompletionPayload(BaseModel):
    inputs: dict
    query: str = ""
    files: list | None = None
    model_config_: dict = Field(alias="model_config")
    response_mode: Literal["blocking", "streaming"] = "blocking"
    retriever_from: str | None = None


@console
def debug_completion(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, {"completion"}, "{'completion'}")
    data = json_body(request) or {}
    payload = validate(DebugCompletionPayload, data, style="pydantic")
    run = gen.Run(_debug_spec(ctx, app, data, payload.query))
    return gen.respond(run, payload.response_mode)


@console
def debug_stop(request, ctx, app_id, task_id):
    get_app(ctx, app_id)
    gen.request_stop(task_id)
    return success()


# ------------------------------------------------------------------------------------- logs


def _conversations(app, request, account_filter: bool = False):
    rows = Conversation.objects.filter(app_id=app.id, is_deleted=False)
    keyword = request.GET.get("keyword")
    if keyword:
        matching = Message.objects.filter(app_id=app.id).filter(Q(query__icontains=keyword) | Q(answer__icontains=keyword))
        rows = rows.filter(Q(id__in=matching.values_list("conversation_id", flat=True)) | Q(name__icontains=keyword))
    for key, lookup in (("start", "created_at__gte"), ("end", "created_at__lte")):
        value = request.GET.get(key)
        if value:
            from datetime import datetime

            rows = rows.filter(**{lookup: datetime.strptime(value, "%Y-%m-%d %H:%M")})
    status = request.GET.get("annotation_status") or "all"
    if status in ("annotated", "not_annotated"):
        from apps.annotations.models import MessageAnnotation

        annotated = MessageAnnotation.objects.filter(app_id=app.id).exclude(conversation_id=None).values_list("conversation_id", flat=True)
        rows = rows.filter(id__in=annotated) if status == "annotated" else rows.exclude(id__in=annotated)
    sort = request.GET.get("sort_by") or "-updated_at"
    order = {"created_at": ["created_at"], "-created_at": ["-created_at"], "updated_at": ["updated_at"]}.get(sort, ["-updated_at"])
    return rows.order_by(*order, "-id")


def _paged(rows, request, serialize):
    page = max(int(request.GET.get("page") or 1), 1)
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    total = rows.count()
    items = list(rows[(page - 1) * limit : page * limit])
    return {"page": page, "limit": limit, "total": total, "has_more": page * limit < total, "data": [serialize(r) for r in items]}


@console
def chat_conversations(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, ("chat", "agent-chat", "advanced-chat"), "{'advanced-chat', 'agent-chat', 'chat'}")
    return ok(_paged(_conversations(app, request), request, views_msg.console_chat_row))


def _conversation(app, conversation_id) -> Conversation:
    conversation = Conversation.objects.filter(id=conversation_id, app_id=app.id, is_deleted=False).first()
    if conversation is None:
        raise ApiError(404, "conversation_not_found", "The conversation was not found for this user and app.")
    return conversation


def _delete_own(ctx, app, conversation_id):
    """The console deletes only the account's own conversations (debugger runs); one an end user started
    is "not found" (yf: a Service API conversation answers 404, t: a debugger one 204)."""
    from apps.applications.tasks import delete_conversation

    conversation = _conversation(app, conversation_id)
    if str(conversation.from_account_id or "") != str(ctx.account.id):
        raise ApiError(404, "conversation_not_found", "The conversation was not found for this user and app.")
    delete_conversation(conversation)
    return no_content()


@console
def chat_conversation(request, ctx, app_id, conversation_id):
    app = get_app(ctx, app_id)
    if request.method == "DELETE":
        require_editor(ctx)
        return _delete_own(ctx, app, conversation_id)
    conversation = _conversation(app, conversation_id)
    if conversation.read_at is None:
        Conversation.objects.filter(id=conversation.id).update(read_at=utcnow_seconds(), read_account_id=ctx.account.id)
    return ok(views_msg.console_chat_detail(conversation))


@console
def completion_conversations(request, ctx, app_id):
    app = get_app(ctx, app_id)
    require_mode(app, {"completion"}, "{'completion'}")
    return ok(_paged(_conversations(app, request), request, views_msg.console_completion_row))


@console
def completion_conversation(request, ctx, app_id, conversation_id):
    app = get_app(ctx, app_id)
    if request.method == "DELETE":
        require_editor(ctx)
        return _delete_own(ctx, app, conversation_id)
    conversation = _conversation(app, conversation_id)
    return ok(views_msg.console_completion_detail(conversation))


@console
def chat_messages(request, ctx, app_id):
    app = get_app(ctx, app_id)
    conversation_id = request.GET.get("conversation_id")
    conversation = Conversation.objects.filter(id=conversation_id, app_id=app.id).first() if conversation_id else None
    if conversation is None:
        raise ApiError(404, "not_found", "Conversation Not Exists.")
    limit = max(min(int(request.GET.get("limit") or 20), 100), 1)
    rows = Message.objects.filter(conversation_id=conversation.id)
    first_id = request.GET.get("first_id")
    if first_id:
        first = Message.objects.filter(id=first_id, conversation_id=conversation.id).first()
        if first is None:
            raise ApiError(404, "not_found", "First Message Not Exists.")
        rows = rows.filter(created_at__lt=first.created_at).exclude(id=first.id)
    items = list(rows.order_by("-created_at")[: limit + 1])
    has_more = len(items) > limit
    items = list(reversed(items[:limit]))
    return ok({"limit": limit, "has_more": has_more, "data": [views_msg.console_message(m) for m in items]})


def _message(app, message_id) -> Message:
    message = Message.objects.filter(id=message_id, app_id=app.id).first()
    if message is None:
        raise ApiError(404, "not_found", "Message Not Exists.")
    return message


@console
def message_detail(request, ctx, app_id, message_id):
    app = get_app(ctx, app_id)
    return ok(views_msg.console_message(_message(app, message_id)))


@console
def suggested_questions(request, ctx, app_id, message_id):
    from apps.apps_runtime import naming

    app = get_app(ctx, app_id)
    message = _message(app, message_id)
    return ok({"data": naming.suggested_questions(app, message)})


def save_feedback(app, message: Message, rating, content, *, source: str, account_id=None, end_user_id=None):
    rows = MessageFeedback.objects.filter(message_id=message.id, from_source=source)
    # an account's own feedback (admin, or a user feedback given from Explore) is keyed by the account
    by_account = source == "admin" or end_user_id is None
    rows = rows.filter(from_account_id=account_id) if by_account else rows.filter(from_end_user_id=end_user_id)
    row = rows.first()
    if not rating:
        if row is not None:
            row.delete()
        return
    now = utcnow_seconds()
    if row is None:
        MessageFeedback.objects.create(app_id=app.id, conversation_id=message.conversation_id, message_id=message.id, rating=rating,
                                       content=content, from_source=source, from_account_id=account_id, from_end_user_id=end_user_id,
                                       created_at=now, updated_at=now)
    else:
        row.rating, row.content, row.updated_at = rating, content, now
        row.save()


@console
def feedbacks(request, ctx, app_id):
    app = get_app(ctx, app_id)
    data = json_body(request) or {}
    message = Message.objects.filter(id=data.get("message_id"), app_id=app.id).first() if data.get("message_id") else None
    if message is None:
        raise ApiError(404, "not_found", "Message Not Exists.")
    save_feedback(app, message, data.get("rating"), data.get("content"), source="admin", account_id=ctx.account.id)
    return success()


# ------------------------------------------------------------------------------------- statistics


def _stat_rows(app, request):
    rows = Message.objects.filter(app_id=app.id).exclude(invoke_from="debugger")
    for key, lookup in (("start", "created_at__gte"), ("end", "created_at__lte")):
        value = request.GET.get(key)
        if value:
            from datetime import datetime

            rows = rows.filter(**{lookup: datetime.strptime(value, "%Y-%m-%d %H:%M")})
    return rows


def _by_day(rows, ctx):
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(getattr(ctx.account, "timezone", None) or "UTC")
    days: dict = {}
    for row in rows:
        day = row.created_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(zone).strftime("%Y-%m-%d")
        days.setdefault(day, []).append(row)
    return sorted(days.items())


@console
def statistics(request, ctx, app_id, name):
    app = get_app(ctx, app_id)
    if name == "average-response-time":
        require_mode(app, {"completion"}, "{'completion'}")
    rows = _stat_rows(app, request)
    data = []
    for day, items in _by_day(rows, ctx):
        if name == "daily-messages":
            data.append({"date": day, "message_count": len(items)})
        elif name == "daily-conversations":
            data.append({"date": day, "conversation_count": len({m.conversation_id for m in items})})
        elif name == "daily-end-users":
            data.append({"date": day, "terminal_count": len({m.from_end_user_id for m in items if m.from_end_user_id})})
        elif name == "token-costs":
            tokens = sum((m.message_tokens or 0) + (m.answer_tokens or 0) for m in items)
            price = sum((m.total_price for m in items if m.total_price is not None), Decimal(0))  # 0E-7 stays 0E-7
            data.append({"date": day, "token_count": tokens, "total_price": str(price), "currency": "USD"})
        elif name == "average-session-interactions":
            conversations = {m.conversation_id for m in items}
            data.append({"date": day, "interactions": round(len(items) / max(len(conversations), 1), 2)})
        elif name == "user-satisfaction-rate":
            likes = MessageFeedback.objects.filter(message_id__in=[m.id for m in items], rating="like").count()
            data.append({"date": day, "rate": round(likes * 1000 / max(len(items), 1), 2)})
        elif name == "average-response-time":
            data.append({"date": day, "latency": round(sum(m.provider_response_latency or 0 for m in items) / len(items) * 1000, 4)})
        elif name == "tokens-per-second":
            latency = sum(m.provider_response_latency or 0 for m in items)
            data.append({"date": day, "tps": round(sum(m.answer_tokens or 0 for m in items) / latency, 4) if latency else 0.0})
    return ok({"data": data})


# ------------------------------------------------------------------------------------- speech


@console
def text_to_audio(request, ctx, app_id):
    from apps.apps_runtime import audio

    app = get_app(ctx, app_id)
    data = json_body(request) or {}
    return audio.text_to_speech(
        app, user_id=str(ctx.account.id), text=data.get("text"), voice=data.get("voice"), message_id=data.get("message_id"),
        require_enabled=False,
    )


@console
def text_to_audio_voices(request, ctx, app_id):
    from apps.apps_runtime import audio

    get_app(ctx, app_id)
    return ok(audio.tts_voices(str(ctx.tenant.id), request.GET.get("language")))


@console
def audio_to_text(request, ctx, app_id):
    from apps.apps_runtime import audio

    app = get_app(ctx, app_id)
    config = fields.model_config_dict(AppModelConfig.objects.filter(id=app.app_model_config_id).first()) if app.app_model_config_id else {}
    if not ((config or {}).get("speech_to_text") or {}).get("enabled"):
        raise ApiError(400, "speech_to_text_disabled", "Speech to text is disabled.")
    return ok(audio.speech_to_text(app, request.FILES.get("file"), user_id=str(ctx.account.id), require_enabled=False))


__all__ = ["secrets", "new_model_config"]
