"""Agents of the roster and their configuration lifecycle [Hợp đồng: behaviour measured on Dify 1.20.0, flow zc].

- Creating an agent creates its `agent` app (site, empty model config, installed app), the first configuration
  snapshot (version 1, revision `create_version`) and the creator's debug conversation.
- The composer saves into the shared draft (`draft_type = draft`); a build draft (`debug_build`) belongs to one
  account and is applied into the shared draft.
- Publishing turns the shared draft (or the active snapshot) into the next snapshot and makes it active
  (revision `publish_draft`); only published snapshots are versions. Restoring a version copies it into the
  shared draft. Saving the draft marks the active configuration as not published.
"""

import json
import secrets

from django.db import IntegrityError, transaction

from apps.applications.models import App, AppModelConfig, Conversation, InstalledApp, Site
from core.errors import ApiError
from core.ids import uuid7
from core.timefmt import utcnow

from . import soul as souls
from .models import (
    Agent,
    AgentConfigDraft,
    AgentConfigRevision,
    AgentConfigSnapshot,
    AgentDebugConversation,
)

SHARED_DRAFT = "draft"
BUILD_DRAFT = "debug_build"
DEBUG_CONVERSATION_NAME = "Agent Debugging Conversation"


def agent_not_found() -> ApiError:
    return ApiError(404, "agent_not_found_error", "Agent not found.")


def version_not_found() -> ApiError:
    return ApiError(404, "agent_version_not_found_error", "Agent config version not found.")


def get_agent(ctx, agent_id, scope: str | None = "roster") -> Agent:
    agents = Agent.objects.filter(id=agent_id, tenant_id=ctx.tenant.id, status="active")
    if scope:
        agents = agents.filter(scope=scope)
    agent = agents.first()
    if agent is None:
        raise agent_not_found()
    return agent


def agent_of_app(app: App) -> Agent:
    """The agent an `agent` app backs."""
    agent = Agent.objects.filter(tenant_id=app.tenant_id, backing_app_id=app.id, status="active").first()
    if agent is None:
        raise agent_not_found()
    return agent


def backing_app_id(agent: Agent):
    return agent.backing_app_id or agent.app_id


def backing_app(agent: Agent) -> App:
    app_id = backing_app_id(agent)
    app = App.objects.filter(id=app_id).first() if app_id else None
    if app is None:
        raise agent_not_found()
    return app


def _site_code() -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    while True:
        code = "".join(secrets.choice(alphabet) for _ in range(16))
        if not Site.objects.filter(code=code).exists():
            return code


def create_backing_app(ctx, *, name: str, description: str, icon_type, icon, icon_background, hidden: bool = False) -> App:
    """The app an agent answers through (mode `agent`): site, empty model config and installed app like other apps."""
    from core.dbfields import Now0

    account_id = ctx.account.id
    app = App.objects.create(
        tenant_id=ctx.tenant.id,
        name=name,
        mode="agent",
        icon_type=icon_type,
        icon=icon,
        icon_background=icon_background,
        description=description or "",
        enable_site=False,
        enable_api=False,
        created_by=account_id,
        updated_by=account_id,
        maintainer=account_id,
        created_at=Now0(),
        updated_at=utcnow(),
    )
    app.refresh_from_db(fields=["created_at"])
    config = AppModelConfig.objects.create(app_id=app.id, created_by=account_id, updated_by=account_id, prompt_type="simple")
    app.app_model_config_id = config.id
    app.save(update_fields=["app_model_config_id"])
    Site.objects.create(
        app_id=app.id,
        title=name,
        icon_type=icon_type,
        icon=icon,
        icon_background=icon_background,
        description=None,
        default_language=getattr(ctx.account, "interface_language", None) or "en-US",
        customize_token_strategy="not_allow",
        code=_site_code(),
        custom_disclaimer="",
        created_by=account_id,
        updated_by=account_id,
        use_icon_as_answer_icon=False,
    )
    if not hidden:
        InstalledApp.objects.create(tenant_id=ctx.tenant.id, app_id=app.id, app_owner_tenant_id=ctx.tenant.id, position=0)
    return app


def new_snapshot(agent: Agent, soul: dict, account_id, *, version_note=None, home_snapshot_id=None) -> AgentConfigSnapshot:
    last = AgentConfigSnapshot.objects.filter(agent_id=agent.id).order_by("-version").first()
    return AgentConfigSnapshot.objects.create(
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        version=(last.version + 1) if last else 1,
        config_snapshot=souls.dump(soul),
        version_note=version_note,
        home_snapshot_id=home_snapshot_id,
        created_by=account_id,
    )


def record_revision(agent: Agent, previous_id, current_id, operation: str, account_id, *, version_note=None) -> AgentConfigRevision:
    last = AgentConfigRevision.objects.filter(agent_id=agent.id).order_by("-revision").first()
    return AgentConfigRevision.objects.create(
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        previous_snapshot_id=previous_id,
        current_snapshot_id=current_id,
        revision=(last.revision + 1) if last else 1,
        operation=operation,
        version_note=version_note,
        created_by=account_id,
    )


def debug_conversation(agent: Agent, account_id, *, create: bool = True) -> Conversation | None:
    row = AgentDebugConversation.objects.filter(
        tenant_id=agent.tenant_id, agent_id=agent.id, account_id=account_id, draft_type=BUILD_DRAFT
    ).first()
    if row is not None:
        conversation = Conversation.objects.filter(id=row.conversation_id).first()
        if conversation is not None:
            return conversation
    if not create:
        return None
    return _new_debug_conversation(agent, account_id, row)


def _new_debug_conversation(agent: Agent, account_id, row: AgentDebugConversation | None) -> Conversation:
    app = backing_app(agent)
    conversation = Conversation.objects.create(
        app_id=app.id,
        app_model_config_id=app.app_model_config_id,
        mode="agent",
        name=DEBUG_CONVERSATION_NAME,
        inputs={},
        status="normal",
        from_source="console",
        from_account_id=account_id,
        invoke_from="debugger",
    )
    if row is None:
        AgentDebugConversation.objects.create(
            tenant_id=agent.tenant_id, agent_id=agent.id, app_id=app.id, account_id=account_id, conversation_id=conversation.id
        )
    else:
        row.conversation_id = conversation.id
        row.updated_at = utcnow()
        row.save(update_fields=["conversation_id", "updated_at"])
    return conversation


def refresh_debug_conversation(agent: Agent, account_id) -> Conversation:
    row = AgentDebugConversation.objects.filter(
        tenant_id=agent.tenant_id, agent_id=agent.id, account_id=account_id, draft_type=BUILD_DRAFT
    ).first()
    return _new_debug_conversation(agent, account_id, row)


def name_taken() -> ApiError:
    return ApiError(409, "agent_name_conflict", "An agent with this name already exists.")


def create_roster_agent(
    ctx,
    *,
    name: str,
    description: str = "",
    role: str = "",
    icon_type=None,
    icon=None,
    icon_background=None,
    soul: dict | None = None,
    max_active_requests=None,
) -> Agent:
    account_id = ctx.account.id
    if Agent.objects.filter(tenant_id=ctx.tenant.id, scope="roster", status="active", name=name).exists():
        raise name_taken()
    soul = soul if soul is not None else souls.default_soul(souls.workspace_model(ctx.tenant.id))
    try:
        with transaction.atomic():
            app = create_backing_app(
                ctx, name=name, description=description, icon_type=icon_type or "emoji", icon=icon, icon_background=icon_background
            )
            if max_active_requests is not None:
                app.max_active_requests = max_active_requests
                app.save(update_fields=["max_active_requests"])
            agent = Agent.objects.create(
                id=uuid7(),
                tenant_id=ctx.tenant.id,
                name=name,
                description=description or "",
                icon_type=icon_type,
                icon=icon,
                icon_background=icon_background,
                scope="roster",
                source="agent_app",
                app_id=app.id,
                backing_app_id=app.id,
                role=role or "",
                created_by=account_id,
                updated_by=account_id,
                active_config_has_model=souls.has_model(soul),
            )
            snapshot = new_snapshot(agent, soul, account_id)
            agent.active_config_snapshot_id = snapshot.id
            agent.save(update_fields=["active_config_snapshot_id"])
            record_revision(agent, None, snapshot.id, "create_version", account_id)
            _new_debug_conversation(agent, account_id, None)
    except IntegrityError as exc:
        raise name_taken() from exc
    return agent


def active_snapshot(agent: Agent) -> AgentConfigSnapshot | None:
    if agent.active_config_snapshot_id is None:
        return None
    return AgentConfigSnapshot.objects.filter(id=agent.active_config_snapshot_id).first()


def shared_draft(agent: Agent) -> AgentConfigDraft | None:
    return AgentConfigDraft.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id, draft_type=SHARED_DRAFT).first()


def build_draft(agent: Agent, account_id) -> AgentConfigDraft | None:
    return AgentConfigDraft.objects.filter(
        tenant_id=agent.tenant_id, agent_id=agent.id, draft_type=BUILD_DRAFT, draft_owner_key=str(account_id)
    ).first()


def current_soul(agent: Agent) -> dict:
    """What the composer shows: the shared draft when there is one, else the active snapshot."""
    draft = shared_draft(agent)
    if draft is not None:
        return souls.load(draft.config_snapshot)
    snapshot = active_snapshot(agent)
    return souls.load(snapshot.config_snapshot) if snapshot else souls.default_soul()


def save_shared_draft(agent: Agent, soul: dict, account_id, *, base_snapshot_id=None) -> AgentConfigDraft:
    draft = shared_draft(agent)
    now = utcnow()
    if draft is None:
        draft = AgentConfigDraft.objects.create(
            id=uuid7(),
            tenant_id=agent.tenant_id,
            agent_id=agent.id,
            draft_type=SHARED_DRAFT,
            account_id=None,
            draft_owner_key="",
            base_snapshot_id=base_snapshot_id or agent.active_config_snapshot_id,
            config_snapshot=souls.dump(soul),
            created_by=account_id,
            updated_by=account_id,
        )
    else:
        draft.config_snapshot = souls.dump(soul)
        if base_snapshot_id is not None:
            draft.base_snapshot_id = base_snapshot_id
        draft.updated_by = account_id
        draft.updated_at = now
        draft.save(update_fields=["config_snapshot", "base_snapshot_id", "updated_by", "updated_at"])
    agent.active_config_is_published = False
    agent.updated_by, agent.updated_at = account_id, now
    agent.save(update_fields=["active_config_is_published", "updated_by", "updated_at"])
    return draft


FEATURE_DEFAULTS = {
    "suggested_questions_after_answer": {"enabled": False},
    "speech_to_text": {"enabled": False},
    "text_to_speech": {"enabled": False, "language": "", "voice": ""},
    "retriever_resource": {"enabled": False},
    "sensitive_word_avoidance": {"enabled": False},
}


def save_features(app: App, data: dict, account_id) -> AppModelConfig:
    """A new model config row of the backing app holding the app features (the other settings are kept)."""
    import json as _json

    current = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    values = (
        {f.name: getattr(current, f.name) for f in AppModelConfig._meta.concrete_fields if f.name not in ("id", "created_at", "updated_at")}
        if current
        else {"app_id": app.id, "prompt_type": "simple"}
    )
    values["opening_statement"] = data.get("opening_statement")
    values["suggested_questions"] = _json.dumps(data.get("suggested_questions") or [], ensure_ascii=False)
    for key, default in FEATURE_DEFAULTS.items():
        values[key] = _json.dumps(data.get(key) or default, ensure_ascii=False)
    values["created_by"] = values["updated_by"] = account_id
    config = AppModelConfig.objects.create(**values)
    app.app_model_config_id = config.id
    app.updated_by, app.updated_at = account_id, utcnow()
    app.save(update_fields=["app_model_config_id", "updated_by", "updated_at"])
    return config


def published_snapshot_ids(agent: Agent) -> list:
    return list(
        AgentConfigRevision.objects.filter(agent_id=agent.id, operation="publish_draft").values_list("current_snapshot_id", flat=True)
    )


def publish(agent: Agent, account_id, version_note=None) -> tuple[AgentConfigSnapshot, AgentConfigDraft | None, str]:
    first = not published_snapshot_ids(agent)
    soul = current_soul(agent)
    # the home directory a build chat applied to the draft goes with the version (its runs start from it)
    source = shared_draft(agent) or active_snapshot(agent)
    with transaction.atomic():
        previous = agent.active_config_snapshot_id
        snapshot = new_snapshot(
            agent, soul, account_id, version_note=version_note, home_snapshot_id=source.home_snapshot_id if source else None
        )
        record_revision(agent, previous, snapshot.id, "publish_draft", account_id, version_note=version_note)
        agent.active_config_snapshot_id = snapshot.id
        agent.active_config_is_published = True
        agent.active_config_has_model = souls.has_model(soul)
        agent.updated_at = utcnow()
        agent.save(update_fields=["active_config_snapshot_id", "active_config_is_published", "active_config_has_model", "updated_at"])
        draft = shared_draft(agent)
        if draft is not None:
            draft.base_snapshot_id = snapshot.id
            draft.save(update_fields=["base_snapshot_id"])
        app = backing_app(agent)
        if not (app.enable_site and app.enable_api):
            app.enable_site = app.enable_api = True
            app.save(update_fields=["enable_site", "enable_api"])
    return snapshot, draft, "first" if first else "update"


def versions(agent: Agent) -> list[AgentConfigSnapshot]:
    ids = published_snapshot_ids(agent)
    return list(AgentConfigSnapshot.objects.filter(id__in=ids).order_by("version"))


def get_version(agent: Agent, version_id) -> AgentConfigSnapshot:
    from core.ids import lookup_id

    snapshot = AgentConfigSnapshot.objects.filter(id=lookup_id(version_id), agent_id=agent.id).first()
    if snapshot is None or snapshot.id not in published_snapshot_ids(agent):
        raise version_not_found()
    return snapshot


def restore(agent: Agent, snapshot: AgentConfigSnapshot, account_id) -> AgentConfigDraft:
    return save_shared_draft(agent, souls.load(snapshot.config_snapshot), account_id, base_snapshot_id=snapshot.id)


def checkout_build_draft(agent: Agent, account_id, *, force: bool) -> AgentConfigDraft:
    draft = build_draft(agent, account_id)
    if draft is not None and not force:
        return draft
    if draft is not None:
        draft.delete()
    return AgentConfigDraft.objects.create(
        id=uuid7(),
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        draft_type=BUILD_DRAFT,
        account_id=account_id,
        draft_owner_key=str(account_id),
        base_snapshot_id=agent.active_config_snapshot_id,
        config_snapshot=souls.dump(current_soul(agent)),
        created_by=account_id,
        updated_by=account_id,
    )


def update_agent(
    agent: Agent,
    app: App,
    *,
    name: str,
    description,
    role,
    icon_type,
    icon,
    icon_background,
    max_active_requests,
    use_icon_as_answer_icon,
    account_id,
):
    if (
        name != agent.name
        and Agent.objects.filter(tenant_id=agent.tenant_id, scope="roster", status="active", name=name).exclude(id=agent.id).exists()
    ):
        raise name_taken()
    now = utcnow()
    agent.name, app.name = name, name
    agent.description = app.description = description or ""
    if role is not None:
        agent.role = role
    agent.icon_type = app.icon_type = icon_type or app.icon_type or "emoji"
    agent.icon = app.icon = icon or ""
    agent.icon_background = app.icon_background = icon_background or ""
    app.max_active_requests = max_active_requests
    if use_icon_as_answer_icon is not None:
        app.use_icon_as_answer_icon = use_icon_as_answer_icon
    agent.updated_by = app.updated_by = account_id
    agent.updated_at = now
    with transaction.atomic():
        agent.save()
        app.save()


def delete_agent(agent: Agent):
    """Remove the agent, its configuration history, its app and conversations (its workspaces, bindings and home
    snapshots go with the backend job)."""
    from apps.applications.views import delete_app

    from .models import AgentSkillBinding, AgentSkillBindingSnapshot

    app_id = backing_app_id(agent)
    app = App.objects.filter(id=app_id).first() if app_id else None
    with transaction.atomic():
        for model in (
            AgentConfigSnapshot,
            AgentConfigDraft,
            AgentConfigRevision,
            AgentDebugConversation,
            AgentSkillBinding,
            AgentSkillBindingSnapshot,
        ):
            model.objects.filter(agent_id=agent.id).delete()
        agent.delete()
    if app is not None:
        delete_app(app)


def copy_agent(ctx, agent: Agent, *, name, description, role, icon_type, icon, icon_background) -> Agent:
    app = backing_app(agent)
    copy = create_roster_agent(
        ctx,
        name=name or f"{agent.name} copy",
        description=agent.description if description is None else description,
        role=agent.role if role is None else role,
        icon_type=icon_type or agent.icon_type,
        icon=agent.icon if icon is None else icon,
        icon_background=agent.icon_background if icon_background is None else icon_background,
        soul=current_soul(agent),
        max_active_requests=app.max_active_requests,
    )
    source = AppModelConfig.objects.filter(id=app.app_model_config_id).first() if app.app_model_config_id else None
    if source is not None:
        target_app = backing_app(copy)
        values = {
            f.name: getattr(source, f.name)
            for f in AppModelConfig._meta.concrete_fields
            if f.name not in ("id", "created_at", "updated_at")
        }
        values.update(app_id=target_app.id, created_by=ctx.account.id, updated_by=ctx.account.id)
        config = AppModelConfig.objects.create(**values)
        target_app.app_model_config_id = config.id
        target_app.save(update_fields=["app_model_config_id"])
    return copy


def as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)
