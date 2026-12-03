"""Console app routes the workflow phase needs: create, read, delete, the model configuration of basic
chat apps, and turning a basic chat app into a chatflow [Hợp đồng: paths, fields and error codes]."""

import json
import secrets
import string
from enum import StrEnum
from typing import Literal

from django.db import transaction
from pydantic import BaseModel, ConfigDict

from core.dbfields import Now0
from core.errors import ApiError, forbidden, not_found
from core.http import console, no_content, ok
from core.payload import body, json_body
from core.timefmt import utcnow, utcnow_seconds

from . import fields
from .models import App, AppModelConfig, InstalledApp, Site

MODES = ("chat", "agent-chat", "advanced-chat", "workflow", "completion")
CODE_CHARS = string.ascii_letters + string.digits


def site_code() -> str:
    while True:
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(16))
        if not Site.objects.filter(code=code).exists():
            return code


def get_app(ctx, app_id) -> App:
    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id, status="normal").first()
    if app is None:
        raise not_found("App not found")
    return app


def require_editor(ctx):
    if not ctx.is_editor:
        raise forbidden()


class CreateAppPayload(BaseModel):
    name: str
    mode: str
    description: str | None = ""
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None


def default_llm(tenant_id) -> dict:
    """The model a new basic chat app starts with: the workspace's default LLM, else the first LLM offered."""
    from apps.models.models import TenantDefaultModel
    from apps.models.views import models_by_type

    row = TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type="llm").first()
    if row is not None:
        return {"provider": row.provider_name, "name": row.model_name, "mode": "chat", "completion_params": {}}
    # Without a workspace default, Dify takes the first active predefined model (in the model list's order),
    # and a custom-added model only when no provider offers a predefined one (flow s: openrouter/auto over
    # the custom gemma models listed before it).
    providers = models_by_type(str(tenant_id), "llm")
    for predefined_only in (True, False):
        for provider in providers:
            for model in provider["models"]:
                if model.get("status") != "active" or (predefined_only and model.get("fetch_from") != "predefined-model"):
                    continue
                mode = (model.get("model_properties") or {}).get("mode") or "chat"
                return {"provider": provider["provider"], "name": model["model"], "mode": mode, "completion_params": {}}
    return {"provider": "", "name": "", "mode": "chat", "completion_params": {}}


def new_model_config(app: App, account_id, model: dict) -> AppModelConfig:
    config = AppModelConfig.objects.create(
        app_id=app.id,
        provider=model.get("provider"),
        model_id=model.get("name"),
        created_by=account_id,
        updated_by=account_id,
        opening_statement=None,
        suggested_questions=json.dumps([]),
        suggested_questions_after_answer=json.dumps({"enabled": False}),
        more_like_this=json.dumps({"enabled": False}),
        model=json.dumps(model),
        user_input_form=json.dumps([]),
        pre_prompt=None,
        agent_mode=json.dumps({"enabled": False, "strategy": None, "tools": [], "prompt": None}),
        speech_to_text=json.dumps({"enabled": False}),
        sensitive_word_avoidance=json.dumps({"enabled": False, "type": "", "config": {}}),
        retriever_resource=json.dumps({"enabled": True}),
        prompt_type="simple",
        chat_prompt_config=json.dumps({}),
        completion_prompt_config=json.dumps({}),
        dataset_configs=json.dumps({"retrieval_model": "multiple"}),
        external_data_tools=json.dumps([]),
        file_upload=json.dumps(
            {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}}
        ),
        text_to_speech=json.dumps({"enabled": False}),
    )
    return config


def create(ctx, *, name: str, mode: str, description: str = "", icon_type=None, icon=None, icon_background=None,
           use_icon_as_answer_icon: bool = False) -> App:
    account_id = ctx.account.id
    with transaction.atomic():
        # created_at comes from the database default (CURRENT_TIMESTAMP(0) rounds to the nearest second) and
        # updated_at from the clock, as in Dify: lists sort on created_at (flow t: apps made 0.6 s apart).
        app = App.objects.create(tenant_id=ctx.tenant.id, name=name, mode=mode, icon_type=icon_type, icon=icon,
                                 icon_background=icon_background, description=description or "", enable_site=True, enable_api=True,
                                 created_by=account_id, updated_by=account_id, maintainer=account_id,
                                 use_icon_as_answer_icon=use_icon_as_answer_icon, created_at=Now0(), updated_at=utcnow())
        app.refresh_from_db(fields=["created_at"])
        if mode in ("chat", "agent-chat", "completion"):
            config = new_model_config(app, account_id, default_llm(ctx.tenant.id))
            if mode == "completion":  # a completion app starts with one "query" paragraph as its prompt (flow t)
                config.pre_prompt = "{{query}}"
                config.user_input_form = json.dumps([{"paragraph": {"label": "Query", "variable": "query", "required": True,
                                                                    "default": ""}}])
                config.save(update_fields=["pre_prompt", "user_input_form"])
            app.app_model_config_id = config.id
            app.save(update_fields=["app_model_config_id"])
        Site.objects.create(app_id=app.id, title=name, icon_type=icon_type, icon=icon, icon_background=icon_background,
                            description=None, default_language=getattr(ctx.account, "interface_language", None) or "en-US",
                            customize_token_strategy="not_allow", code=site_code(), custom_disclaimer="", created_by=account_id,
                            updated_by=account_id, use_icon_as_answer_icon=use_icon_as_answer_icon)
        InstalledApp.objects.create(tenant_id=ctx.tenant.id, app_id=app.id, app_owner_tenant_id=ctx.tenant.id, position=0)
    return app


@console
def app_create(request, ctx):
    require_editor(ctx)
    payload = body(request, CreateAppPayload)
    if payload.mode not in MODES:
        raise ApiError(400, "invalid_param", "invalid mode value")
    app = create(ctx, name=payload.name, mode=payload.mode, description=payload.description or "", icon_type=payload.icon_type,
                 icon=payload.icon, icon_background=payload.icon_background)
    return ok(fields.app_detail(app), status=201)


@console
def app_get(request, ctx, app_id):
    return ok(fields.app_detail(get_app(ctx, app_id)))


def delete_app(app: App):
    """Remove the app with everything kept for it (the work of Dify's remove_app_and_related_data_task, done at once)."""
    from apps.agent_apps.node_composer import delete_app_agents

    from .tasks import remove_app_and_related_data_task

    with transaction.atomic():
        delete_app_agents(app.id)
        remove_app_and_related_data_task(str(app.tenant_id), str(app.id))
        app.delete()


@console
def app_delete(request, ctx, app_id):
    require_editor(ctx)
    delete_app(get_app(ctx, app_id))
    return no_content()


class PlanningStrategy(StrEnum):
    """Agent strategies of an app's agent_mode (the class name shows in the validation message)."""

    ROUTER = "router"
    REACT_ROUTER = "react_router"
    REACT = "react"
    FUNCTION_CALL = "function_call"


class AgentModePayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    strategy: PlanningStrategy | Literal["cot", "function-calling", ""] | None = None


class AppModelConfigPayload(BaseModel):
    """The editor's model config: only the model is required, agent_mode.strategy is one of the known
    names (yc: "unknown" answers both choices' errors); every other key is kept as sent."""

    model_config = ConfigDict(extra="allow")
    model: dict
    agent_mode: AgentModePayload | None = None


@console
def model_config_save(request, ctx, app_id):
    """POST /apps/<id>/model-config: a new model configuration version of a basic app."""
    require_editor(ctx)
    app = get_app(ctx, app_id)
    data = json_body(request) or {}
    if app.mode in ("chat", "agent-chat", "completion"):
        from core.payload import validate

        validate(AppModelConfigPayload, data, style="pydantic")
        from apps.extensions import tools as external_tools
        from apps.moderation import service as moderation

        moderation.check_saved(data.get("sensitive_word_avoidance"))
        external_tools.check_saved(data.get("external_data_tools"))
        data = external_tools.saved_config(data)
    save_model_config(app, ctx.account.id, data)
    return ok({"result": "success"})


def save_model_config(app: App, account_id, data: dict) -> AppModelConfig:
    """A new model configuration version of a basic app (the editor's save, a DSL import).

    Measured on Dify 1.20.0 (flow t): the model's completion_params gain "stop": [] and a disabled
    moderation is kept as {"enabled": false}."""
    model = json.loads(json.dumps(data.get("model") or {}))
    if model:
        model.setdefault("completion_params", {})
        model["completion_params"].setdefault("stop", [])
    moderation = data.get("sensitive_word_avoidance") or {"enabled": False, "type": "", "config": {}}
    if "sensitive_word_avoidance" in data and not moderation.get("enabled"):
        moderation = {"enabled": False}
    config = AppModelConfig.objects.create(
        app_id=app.id,
        provider=model.get("provider"),
        model_id=model.get("name"),
        created_by=account_id,
        updated_by=account_id,
        # chat and agent apps keep it as sent ("" stays "", flow t); a completion app has none (null, flow v)
        opening_statement=data.get("opening_statement") if app.mode != "completion" else None,
        suggested_questions=json.dumps(data.get("suggested_questions") or []),
        suggested_questions_after_answer=json.dumps(data.get("suggested_questions_after_answer") or {"enabled": False}),
        more_like_this=json.dumps(data.get("more_like_this") or {"enabled": False}),
        model=json.dumps(model),
        user_input_form=json.dumps(data.get("user_input_form") or []),
        pre_prompt=data.get("pre_prompt"),
        agent_mode=json.dumps(data.get("agent_mode") or {"enabled": False, "strategy": None, "tools": [], "prompt": None}),
        speech_to_text=json.dumps(data.get("speech_to_text") or {"enabled": False}),
        sensitive_word_avoidance=json.dumps(moderation),
        retriever_resource=json.dumps(data.get("retriever_resource") or {"enabled": True}),
        dataset_query_variable=data.get("dataset_query_variable"),
        prompt_type=data.get("prompt_type") or "simple",
        chat_prompt_config=json.dumps(data.get("chat_prompt_config") or {}),
        completion_prompt_config=json.dumps(data.get("completion_prompt_config") or {}),
        dataset_configs=json.dumps(data.get("dataset_configs") or {"retrieval_model": "multiple"}),
        external_data_tools=json.dumps(data.get("external_data_tools") or []),
        file_upload=json.dumps(data.get("file_upload")) if data.get("file_upload") is not None else None,
        text_to_speech=json.dumps(data.get("text_to_speech") or {"enabled": False}),
    )
    app.app_model_config_id = config.id
    app.updated_by, app.updated_at = account_id, utcnow_seconds()
    app.save(update_fields=["app_model_config_id", "updated_by", "updated_at"])
    return config


class ConvertPayload(BaseModel):
    name: str | None = None
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None


def _prompt_variables(text: str) -> str:
    import re

    return re.sub(r"\{\{([a-zA-Z_][a-zA-Z0-9_]*)\}\}", r"{{#start.\1#}}", text or "")


def converted_graph(config: AppModelConfig) -> dict:
    """The chatflow a basic chat app becomes: start (its input form) -> LLM (its prompt) -> answer."""
    variables = []
    for item in json.loads(config.user_input_form or "[]"):
        kind, spec = next(iter(item.items()))
        variables.append({"variable": spec.get("variable"), "label": spec.get("label"), "description": spec.get("description", ""),
                          "type": kind, "required": spec.get("required", False), "hide": spec.get("hide", False),
                          "default": spec.get("default") or None, "max_length": spec.get("max_length"), "options": spec.get("options", []),
                          "allowed_file_types": [], "allowed_file_extensions": [], "allowed_file_upload_methods": [], "json_schema": None})
    model = json.loads(config.model or "{}")
    params = dict(model.get("completion_params") or {})
    params.setdefault("stop", [])
    llm = {"title": "LLM", "type": "llm", "model": {"provider": model.get("provider"), "name": model.get("name"), "mode": model.get("mode"),
                                                    "completion_params": params},
           "prompt_template": [{"role": "user", "text": _prompt_variables(config.pre_prompt or "") + "\n"}],
           "memory": {"role_prefix": None, "window": {"enabled": False}}, "context": {"enabled": False, "variable_selector": None},
           "vision": {"enabled": False, "variable_selector": None, "configs": None}}
    return {"nodes": [{"id": "start", "position": None, "data": {"title": "START", "type": "start", "variables": variables}},
                      {"id": "llm", "position": None, "data": llm},
                      {"id": "answer", "position": None, "data": {"title": "ANSWER", "type": "answer", "answer": "{{#llm.text#}}"}}],
            "edges": [{"id": "start-llm", "source": "start", "target": "llm"}, {"id": "llm-answer", "source": "llm", "target": "answer"}]}


@console
def convert_to_workflow(request, ctx, app_id):
    from apps.workflows import drafts

    require_editor(ctx)
    app = get_app(ctx, app_id)
    payload = body(request, ConvertPayload)
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    if config is None or not config.pre_prompt:
        raise ApiError(400, "invalid_param", "Simple prompt template is required")
    new = create(ctx, name=payload.name or f"{app.name} (workflow)", mode="advanced-chat", description=app.description,
                 icon_type=payload.icon_type or app.icon_type, icon=payload.icon or app.icon,
                 icon_background=payload.icon_background or app.icon_background)
    # The workflow's features as Dify writes them from the app config (flow s): no opening statement is
    # "", a disabled moderation keeps only "enabled", text to speech always has language and voice.
    tts = json.loads(config.text_to_speech or '{"enabled": false}')
    moderation = json.loads(config.sensitive_word_avoidance or '{"enabled": false}')
    features = {
        "opening_statement": config.opening_statement or "",
        "suggested_questions": json.loads(config.suggested_questions or "[]"),
        "suggested_questions_after_answer": json.loads(config.suggested_questions_after_answer or '{"enabled": false}'),
        "speech_to_text": json.loads(config.speech_to_text or '{"enabled": false}'),
        "text_to_speech": {"enabled": bool(tts.get("enabled")), "language": tts.get("language") or "", "voice": tts.get("voice") or ""},
        "file_upload": json.loads(config.file_upload) if config.file_upload else None,
        "sensitive_word_avoidance": moderation if moderation.get("enabled") else {"enabled": False},
        "retriever_resource": json.loads(config.retriever_resource or '{"enabled": true}'),
    }
    drafts.save_draft(new, ctx.account.id, graph=converted_graph(config), features=features, conversation_variables=[])
    return ok({"new_app_id": str(new.id), "permission_keys": fields.PERMISSION_KEYS})

