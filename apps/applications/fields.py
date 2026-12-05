"""Response shapes of apps on the console [Hợp đồng: field names of the app detail, site and model config]."""

import json

from django.conf import settings

from core.timefmt import epoch

from .models import App, AppModelConfig, Site

PERMISSION_KEYS = ["app.acl.preview", "app.acl.view_layout", "app.acl.test_and_run", "app.acl.edit", "app.acl.import_export_dsl",
                   "app.acl.delete", "app.acl.release_and_version", "app.acl.monitor", "app.acl.access_config", "app.acl.tracing_config",
                   "app.acl.log_and_annotation", "app.acl.access_point_manage", "app.acl.access_point_view"]



DEFAULT_FILE_UPLOAD = {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}}

def _request_base() -> str:
    from core.middleware import current_request

    request = current_request()
    return request.build_absolute_uri("/").rstrip("/") if request is not None else ""


def api_base_url() -> str:
    """SERVICE_API_URL, or the address the request came to (Dify's default deployment answers http://localhost/v1)."""
    return f"{(settings.SERVICE_API_URL or '').rstrip('/') or _request_base()}/v1"


def app_base_url() -> str:
    return (settings.APP_WEB_URL or "").rstrip("/") or _request_base()


def site_dict(site: Site | None) -> dict | None:
    if site is None:
        return None
    return {
        "access_token": site.code, "code": site.code, "title": site.title, "icon_type": site.icon_type, "icon": site.icon,
        "icon_background": site.icon_background, "icon_url": None, "description": site.description,
        "default_language": site.default_language, "chat_color_theme": site.chat_color_theme,
        "chat_color_theme_inverted": site.chat_color_theme_inverted, "customize_domain": site.customize_domain,
        "copyright": site.copyright, "privacy_policy": site.privacy_policy, "input_placeholder": site.input_placeholder,
        "custom_disclaimer": site.custom_disclaimer, "customize_token_strategy": site.customize_token_strategy,
        "prompt_public": site.prompt_public, "app_base_url": app_base_url(), "show_workflow_steps": site.show_workflow_steps,
        "use_icon_as_answer_icon": site.use_icon_as_answer_icon, "created_by": str(site.created_by) if site.created_by else None,
        "created_at": epoch(site.created_at), "updated_by": str(site.updated_by) if site.updated_by else None,
        "updated_at": epoch(site.updated_at),
    }


def _json(text, default=None):
    if text in (None, ""):
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def annotation_reply(app_id) -> dict:
    """The annotation reply switch as an app's model config shows it."""
    from apps.annotations.models import AppAnnotationSetting
    from apps.datasets.models import DatasetCollectionBinding

    setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
    if setting is None:
        return {"enabled": False}
    binding = DatasetCollectionBinding.objects.filter(id=setting.collection_binding_id).first()
    return {"id": str(setting.id), "enabled": True, "score_threshold": setting.score_threshold,
            "embedding_model": {"embedding_provider_name": binding.provider_name, "embedding_model_name": binding.model_name}
            if binding else {}}


def model_config_dict(config: AppModelConfig | None) -> dict | None:
    if config is None:
        return None
    return {
        "opening_statement": config.opening_statement,
        "suggested_questions": _json(config.suggested_questions, []),
        "suggested_questions_after_answer": _json(config.suggested_questions_after_answer, {"enabled": False}),
        "speech_to_text": _json(config.speech_to_text, {"enabled": False}),
        "text_to_speech": _json(config.text_to_speech, {"enabled": False}),
        "retriever_resource": _json(config.retriever_resource, {"enabled": True}),
        "annotation_reply": annotation_reply(config.app_id),
        "more_like_this": _json(config.more_like_this, {"enabled": False}),
        "sensitive_word_avoidance": _json(config.sensitive_word_avoidance, {"enabled": False, "type": "", "config": {}}),
        "external_data_tools": _json(config.external_data_tools, []),
        "model": _json(config.model),
        "user_input_form": _json(config.user_input_form, []),
        "dataset_query_variable": config.dataset_query_variable,
        "pre_prompt": config.pre_prompt,
        "agent_mode": _json(config.agent_mode, {"enabled": False, "strategy": None, "tools": [], "prompt": None}),
        "prompt_type": config.prompt_type,
        "chat_prompt_config": _json(config.chat_prompt_config, {}),
        "completion_prompt_config": _json(config.completion_prompt_config, {}),
        "dataset_configs": _json(config.dataset_configs, {"retrieval_model": "multiple"}),
        # an app saved without upload settings shows the default image settings (zz-otel-endpoints: Dify's chat app)
        "file_upload": _json(config.file_upload, None) if config.file_upload else DEFAULT_FILE_UPLOAD,
        "created_by": str(config.created_by) if config.created_by else None,
        "created_at": epoch(config.created_at),
        "updated_by": str(config.updated_by) if config.updated_by else None,
        "updated_at": epoch(config.updated_at),
    }


def app_tags(app: App) -> list[dict]:
    from apps.workspaces.models import Tag, TagBinding

    ids = TagBinding.objects.filter(target_id=app.id, tenant_id=app.tenant_id).values_list("tag_id", flat=True)
    return [{"id": str(t.id), "name": t.name, "type": t.type} for t in Tag.objects.filter(id__in=list(ids), type="app")]


def bound_agent_id(app: App) -> str | None:
    """The agent an `agent` app backs (the console opens the agent of an imported agent package through it)."""
    if app.mode != "agent":
        return None
    from apps.agent_apps.models import Agent

    agent_id = Agent.objects.filter(backing_app_id=app.id, status="active").values_list("id", flat=True).first()
    return str(agent_id) if agent_id else None


def app_detail(app: App) -> dict:
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    workflow = None
    if app.workflow_id:
        from apps.workflows.models import Workflow

        row = Workflow.objects.filter(id=app.workflow_id).first()
        if row is not None:
            workflow = {"id": str(row.id), "type": row.type, "kind": "standard", "created_by": str(row.created_by),
                        "created_at": epoch(row.created_at), "updated_by": str(row.updated_by) if row.updated_by else None,
                        "updated_at": epoch(row.updated_at)}
    return {
        "id": str(app.id), "name": app.name, "description": app.description, "mode": app.mode, "icon": app.icon,
        "icon_background": app.icon_background, "enable_site": app.enable_site, "enable_api": app.enable_api,
        "model_config": model_config_dict(config), "workflow": workflow, "workflow_type": workflow["type"] if workflow else None,
        "workflow_kind": "standard" if workflow else None,
        "tracing": _json(app.tracing), "use_icon_as_answer_icon": app.use_icon_as_answer_icon,
        "created_by": str(app.created_by) if app.created_by else None, "created_at": epoch(app.created_at),
        "updated_by": str(app.updated_by) if app.updated_by else None, "updated_at": epoch(app.updated_at), "access_mode": None,
        "tags": app_tags(app), "permission_keys": PERMISSION_KEYS,
        "maintainer": str(app.maintainer) if app.maintainer else None, "icon_type": app.icon_type, "icon_url": None,
        "api_base_url": api_base_url(), "max_active_requests": app.max_active_requests, "deleted_tools": [],
        "site": site_dict(Site.objects.filter(app_id=app.id).first()), "app_id": None, "bound_agent_id": bound_agent_id(app),
    }
