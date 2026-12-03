"""Answers of the agent routes [Hợp đồng: shapes recorded from Dify 1.20.0, flows zc, zf]."""

from apps.accounts.models import Account
from apps.applications import fields as app_fields
from apps.applications.models import App, AppModelConfig, Message
from core.timefmt import epoch

from . import service
from . import soul as souls
from .models import Agent, AgentConfigDraft, AgentConfigRevision, AgentConfigSnapshot

PERMISSION_KEYS = [
    "agent.acl.preview",
    "agent.acl.edit",
    "agent.acl.test_and_run",
    "agent.acl.release_and_version",
    "agent.acl.access_point_view",
    "agent.acl.access_point_manage",
    "agent.acl.log_manage",
    "agent.acl.monitor",
    "agent.acl.access_config",
    "agent.acl.import_export_dsl",
    "agent.acl.delete",
]
IMAGE_UPLOAD = {"image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}}


def _id(value) -> str | None:
    return str(value) if value else None


def model_config(app: App) -> dict | None:
    """The app's model config as an agent app shows it (no model, the basic image upload setting)."""
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    data = app_fields.model_config_dict(config)
    if data is None:
        return None
    if data.get("model") is None:
        data["model"] = {}
    if data.get("file_upload") is None:
        data["file_upload"] = IMAGE_UPLOAD
    return data


def _debug_fields(agent: Agent, account_id) -> dict:
    conversation = service.debug_conversation(agent, account_id) if account_id else None
    count = Message.objects.filter(conversation_id=conversation.id).count() if conversation else 0
    return {
        "debug_conversation_id": _id(conversation.id) if conversation else None,
        "debug_conversation_has_messages": count > 0,
        "debug_conversation_message_count": count,
    }


def access_ready(agent: Agent, app: App) -> bool:
    return bool(agent.active_config_is_published or service.published_snapshot_ids(agent)) and app.enable_api


def agent_detail(agent: Agent, account_id) -> dict:
    app = service.backing_app(agent)
    data = app_fields.app_detail(app)
    data.pop("bound_agent_id", None)
    data.update(
        {
            "id": str(agent.id),
            "app_id": str(app.id),
            "backing_app_id": str(app.id),
            "name": agent.name,
            "description": agent.description,
            "icon_type": app.icon_type,
            "icon": app.icon,
            "icon_background": app.icon_background,
            "role": agent.role,
            "hidden_app_backed": False,
            "model_config": model_config(app),
            "permission_keys": PERMISSION_KEYS,
            "access_ready": access_ready(agent, app),
            "workflow": None,
            "workflow_kind": None,
            "workflow_type": None,
            "tracing": app.tracing,
            **_debug_fields(agent, account_id),
        }
    )
    return data


def agent_list_item(agent: Agent, app: App, account_id, authors: dict) -> dict:
    config = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    conversation = service.debug_conversation(agent, account_id, create=False) if account_id else None
    return {
        "id": str(agent.id),
        "app_id": str(app.id),
        "backing_app_id": str(app.id),
        "name": agent.name,
        "description": agent.description,
        "mode": "agent",
        "icon_type": app.icon_type,
        "icon": app.icon,
        "icon_background": app.icon_background,
        "icon_url": None,
        "role": agent.role,
        "hidden_app_backed": False,
        "active_config_is_published": agent.active_config_is_published,
        "access_mode": None,
        "author_name": authors.get(agent.created_by),
        "create_user_name": None,
        "created_at": epoch(app.created_at),
        "created_by": _id(app.created_by),
        "updated_at": epoch(app.updated_at),
        "updated_by": _id(app.updated_by),
        "debug_conversation_id": _id(conversation.id) if conversation else None,
        "has_draft_trigger": False,
        "is_starred": False,
        "maintainer": _id(app.maintainer),
        "max_active_requests": app.max_active_requests,
        "model_config": {
            "model": {},
            "pre_prompt": None,
            "created_at": epoch(config.created_at) if config else None,
            "created_by": _id(config.created_by) if config else None,
            "updated_at": epoch(config.updated_at) if config else None,
            "updated_by": _id(config.updated_by) if config else None,
        },
        "permission_keys": PERMISSION_KEYS,
        "published_reference_count": 0,
        "published_references": [],
        "reference_count": node_references(agent),
        "tags": app_fields.app_tags(app),
        "use_icon_as_answer_icon": app.use_icon_as_answer_icon,
        "workflow": None,
        "workflow_kind": None,
        "workflow_type": None,
    }


def node_references(agent: Agent) -> int:
    """Workflow nodes of apps' draft workflows bound to the agent (a snippet's node is no reference, zr: 0)."""
    from apps.applications.models import App

    from .models import WorkflowAgentNodeBinding

    apps = App.objects.filter(tenant_id=agent.tenant_id).values("id")
    return WorkflowAgentNodeBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id, workflow_version="draft",
                                                   app_id__in=apps).count()


def authors_of(agents) -> dict:
    ids = {a.created_by for a in agents if a.created_by}
    return {a.id: a.name for a in Account.objects.filter(id__in=ids)}


def snapshot_brief(snapshot: AgentConfigSnapshot | None) -> dict | None:
    """The active configuration as the composer shows it."""
    if snapshot is None:
        return None
    return {
        "id": str(snapshot.id),
        "agent_id": None,
        "version": snapshot.version,
        "display_version": None,
        "snapshot_version": None,
        "summary": snapshot.summary,
        "version_note": snapshot.version_note,
        "created_at": epoch(snapshot.created_at),
        "created_by": _id(snapshot.created_by),
    }


def snapshot_published(snapshot: AgentConfigSnapshot) -> dict:
    """The new active configuration in a publish answer."""
    return {
        "id": str(snapshot.id),
        "version": snapshot.version,
        "version_note": snapshot.version_note,
        "created_at": epoch(snapshot.created_at),
        "created_by": _id(snapshot.created_by),
    }


def version_item(snapshot: AgentConfigSnapshot, display: int) -> dict:
    return {
        "id": str(snapshot.id),
        "agent_id": str(snapshot.agent_id),
        "version": display,
        "display_version": display,
        "snapshot_version": snapshot.version,
        "summary": snapshot.summary,
        "version_note": snapshot.version_note,
        "created_at": epoch(snapshot.created_at),
        "created_by": _id(snapshot.created_by),
    }


def revision_dict(revision: AgentConfigRevision) -> dict:
    return {
        "id": str(revision.id),
        "revision": revision.revision,
        "operation": revision.operation,
        "previous_snapshot_id": _id(revision.previous_snapshot_id),
        "current_snapshot_id": str(revision.current_snapshot_id),
        "summary": revision.summary,
        "version_note": revision.version_note,
        "created_at": epoch(revision.created_at),
        "created_by": _id(revision.created_by),
    }


def version_detail(snapshot: AgentConfigSnapshot, display: int) -> dict:
    revisions = AgentConfigRevision.objects.filter(agent_id=snapshot.agent_id, current_snapshot_id=snapshot.id).order_by("revision")
    return {
        **version_item(snapshot, display),
        "config_snapshot": souls.normalized(souls.load(snapshot.config_snapshot)),
        "revisions": [revision_dict(r) for r in revisions],
    }


def draft_dict(draft: AgentConfigDraft | None) -> dict | None:
    if draft is None:
        return None
    return {
        "id": str(draft.id),
        "agent_id": str(draft.agent_id),
        "draft_type": draft.draft_type,
        "account_id": _id(draft.account_id),
        "base_snapshot_id": _id(draft.base_snapshot_id),
        "created_at": epoch(draft.created_at),
        "created_by": _id(draft.created_by),
        "updated_at": epoch(draft.updated_at),
        "updated_by": _id(draft.updated_by),
    }


def composer_agent(agent: Agent) -> dict:
    hidden = agent.scope == "workflow_only"
    return {
        "id": str(agent.id),
        "name": agent.name,
        "description": agent.description,
        "role": agent.role,
        "icon_type": agent.icon_type,
        "icon": agent.icon,
        "icon_background": agent.icon_background,
        "scope": agent.scope,
        "source": agent.source,
        "status": agent.status,
        "app_id": _id(agent.app_id),
        "backing_app_id": _id(agent.backing_app_id),
        "hidden_app_backed": hidden,
        "active_config_snapshot_id": _id(agent.active_config_snapshot_id),
    }


def agent_composer(agent: Agent) -> dict:
    draft = service.shared_draft(agent)
    return {
        "variant": "agent_app",
        "agent": composer_agent(agent),
        "active_config_snapshot": snapshot_brief(service.active_snapshot(agent)),
        "active_config_is_published": agent.active_config_is_published,
        "agent_soul": souls.normalized(service.current_soul(agent)),
        "draft": draft_dict(draft),
        "save_options": ["save_to_current_version"],
        "validation": None,
        "app_id": _id(agent.app_id),
        "backing_app_id": _id(agent.backing_app_id),
        "hidden_app_backed": False,
        "chat_endpoint": f"/console/api/agent/{agent.id}/chat-messages",
    }


def build_draft_answer(draft: AgentConfigDraft) -> dict:
    return {"variant": "agent_app", "agent_soul": souls.normalized(souls.load(draft.config_snapshot)), "draft": draft_dict(draft)}
