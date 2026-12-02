"""Agents, their configuration versions, runtime bindings and sandbox accounting [Hợp đồng: schema of Dify 1.20.0].

An agent of the roster (`scope = roster`) is an `agent` app: the app row (`apps`, mode `agent`) carries the console
fields and the agent row its configuration. A workflow `agent_v2` node gets an agent of its own
(`scope = workflow_only`) backed by a hidden app. The configuration ("soul") is stored as JSON text in versioned
snapshots; drafts hold edits not yet applied. A conversation runs in a workspace of the agent backend through a
binding; snapshots of the agent's home directory outlive bindings.
"""

from django.db import models
from django.db.models import Case, F, Q, When

from core.dbfields import NaiveDateTimeField, PlainJSONField, SmallIntLiteral, UuidV7, flag, index, stamp, unique, unique_index_on, varchar
from core.ids import uuid7


def uuid7_pk(server_default: bool = True) -> models.UUIDField:
    if server_default:
        return models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    return models.UUIDField(primary_key=True, default=uuid7)


class AgentScope(models.TextChoices):
    ROSTER = "roster"
    WORKFLOW_ONLY = "workflow_only"


class Agent(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    name = varchar(255)
    description = models.TextField()
    icon_type = varchar(32, null=True)
    icon = varchar(255, null=True)
    icon_background = varchar(255, null=True)
    agent_kind = varchar(32, default="dify_agent")
    scope = varchar(32)
    source = varchar(32)
    app_id = models.UUIDField(null=True)
    workflow_id = models.UUIDField(null=True)
    workflow_node_id = varchar(255, null=True)
    active_config_snapshot_id = models.UUIDField(null=True)
    status = varchar(32, default="active")
    roster_unique_name = models.GeneratedField(
        expression=Case(When(Q(scope="roster", status="active"), then=F("name")), default=None),
        output_field=models.CharField(max_length=255, null=True),
        db_persist=True,
    )
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    archived_by = models.UUIDField(null=True)
    archived_at = NaiveDateTimeField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    role = varchar(255)
    active_config_has_model = flag(False)
    backing_app_id = models.UUIDField(null=True)
    active_config_is_published = flag(False)

    class Meta:
        db_table = "agents"
        constraints = [unique("agents_tenant_id_key", "tenant_id", "roster_unique_name")]
        indexes = [
            index("agent_active_config_snapshot_id_idx", "active_config_snapshot_id"),
            index("agent_tenant_app_id_idx", "tenant_id", "app_id"),
            index("agent_tenant_backing_app_id_idx", "tenant_id", "backing_app_id"),
            index("agent_tenant_invitable_idx", "tenant_id", "scope", "status", "active_config_has_model", "updated_at"),
            index("agent_tenant_scope_idx", "tenant_id", "scope"),
            index("agent_tenant_updated_at_idx", "tenant_id", "updated_at"),
            index("agent_tenant_workflow_id_idx", "tenant_id", "workflow_id"),
        ]


class AgentConfigSnapshot(models.Model):
    """One version of an agent's configuration (`config_snapshot` is the soul as JSON text)."""

    id = uuid7_pk()
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    version = models.IntegerField()
    config_snapshot = models.TextField()
    summary = models.TextField(null=True)
    version_note = models.TextField(null=True)
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    home_snapshot_id = models.UUIDField(null=True)

    class Meta:
        db_table = "agent_config_snapshots"
        constraints = [unique("agent_config_snapshot_agent_version_unique", "agent_id", "version")]
        indexes = [
            index("agent_config_snapshot_tenant_agent_created_at_idx", "tenant_id", "agent_id", "created_at"),
            index("agent_config_snapshot_tenant_created_at_idx", "tenant_id", "created_at"),
        ]


class AgentConfigDraft(models.Model):
    """Edits of an agent not applied yet: the shared draft (`draft`) or the build draft of one account."""

    id = uuid7_pk(server_default=False)
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    draft_type = varchar(32)
    account_id = models.UUIDField(null=True)
    draft_owner_key = varchar(255)
    base_snapshot_id = models.UUIDField(null=True)
    config_snapshot = models.TextField()
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    home_snapshot_id = models.UUIDField(null=True)
    agent_workspace_binding_id = models.UUIDField(null=True)

    class Meta:
        db_table = "agent_config_drafts"
        constraints = [unique("agent_config_draft_agent_type_account_unique", "tenant_id", "agent_id", "draft_type", "draft_owner_key")]
        indexes = [
            index("agent_config_draft_base_snapshot_idx", "tenant_id", "base_snapshot_id"),
            index("agent_config_draft_tenant_agent_idx", "tenant_id", "agent_id"),
        ]


class AgentConfigRevision(models.Model):
    """The history of an agent's active configuration: one row per change of snapshot."""

    id = uuid7_pk()
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    previous_snapshot_id = models.UUIDField(null=True)
    current_snapshot_id = models.UUIDField()
    revision = models.IntegerField()
    operation = varchar(64)
    summary = models.TextField(null=True)
    version_note = models.TextField(null=True)
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)

    class Meta:
        db_table = "agent_config_revisions"
        constraints = [unique("agent_config_revision_agent_revision_unique", "agent_id", "revision")]
        indexes = [
            index("agent_config_revision_tenant_agent_created_at_idx", "tenant_id", "agent_id", "created_at"),
            index("agent_config_revision_tenant_current_snapshot_created_at_idx", "tenant_id", "current_snapshot_id", "created_at"),
        ]


class AgentDebugConversation(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    app_id = models.UUIDField()
    account_id = models.UUIDField()
    conversation_id = models.UUIDField()
    created_at = stamp(6)
    updated_at = stamp(6)
    draft_type = varchar(32, default="debug_build")

    class Meta:
        db_table = "agent_debug_conversations"
        constraints = [
            unique("agent_debug_conversation_agent_account_draft_type_unique", "tenant_id", "agent_id", "account_id", "draft_type")
        ]
        indexes = [
            index("agent_debug_conversation_account_idx", "tenant_id", "account_id"),
            index("agent_debug_conversation_conversation_idx", "conversation_id"),
        ]


class AgentHomeSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    snapshot_ref = varchar(255)
    created_at = stamp(6)
    status = varchar(32, default="active")
    retired_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "agent_home_snapshots"
        indexes = [
            index("agent_home_snapshot_status_retired_idx", "status", "retired_at"),
            index("agent_home_snapshot_tenant_agent_idx", "tenant_id", "agent_id"),
        ]


class AgentWorkspace(models.Model):
    """A workspace of the agent backend, owned by a conversation, a build draft or a workflow node run."""

    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    owner_type = varchar(32)
    owner_id = models.UUIDField()
    owner_scope_key = varchar(255)
    backend_workspace_ref = varchar(255)
    status = varchar(32, default="active")
    active_guard = models.SmallIntegerField(null=True, default=1, db_default=SmallIntLiteral(1))
    retired_at = NaiveDateTimeField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid7)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "agent_workspaces"
        constraints = [
            unique_index_on(
                "agent_workspace_owner_active_unique",
                ["tenant_id", "owner_type", "owner_id", "owner_scope_key", "active_guard"],
                ["uuid_ops", "text_ops", "uuid_ops", "text_ops", "int2_ops"],
            )
        ]
        indexes = [
            index("agent_workspace_status_retired_idx", "status", "retired_at"),
            index("agent_workspace_tenant_app_status_idx", "tenant_id", "app_id", "status"),
            index("agent_workspace_tenant_status_idx", "tenant_id", "status"),
        ]


class AgentWorkspaceBinding(models.Model):
    """The agent configuration a workspace runs with (`backend_binding_ref` = "<binding id>:<workspace id>")."""

    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workspace_id = models.UUIDField()
    agent_id = models.UUIDField()
    base_home_snapshot_id = models.UUIDField(null=True)
    agent_config_version_id = models.UUIDField()
    agent_config_version_kind = varchar(32)
    backend_binding_ref = varchar(255)
    session_snapshot = models.TextField(null=True)
    status = varchar(32, default="active")
    retired_at = NaiveDateTimeField(null=True)
    pending_form_id = models.UUIDField(null=True)
    pending_tool_call_id = varchar(255, null=True)
    id = models.UUIDField(primary_key=True, default=uuid7)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "agent_workspace_bindings"
        indexes = [
            index("agent_workspace_binding_agent_status_idx", "tenant_id", "agent_id", "status"),
            index("agent_workspace_binding_status_retired_idx", "status", "retired_at"),
            index("agent_workspace_binding_workspace_status_idx", "tenant_id", "workspace_id", "status"),
        ]


class AgentSkillBinding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    skill_id = models.UUIDField()
    priority = models.IntegerField()
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "agent_skill_bindings"
        constraints = [
            unique("agent_skill_binding_priority_unique", "tenant_id", "agent_id", "priority"),
            unique("agent_skill_binding_unique", "tenant_id", "agent_id", "skill_id"),
        ]
        indexes = [index("agent_skill_bindings_skill_idx", "tenant_id", "skill_id")]


class AgentSkillBindingSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    agent_id = models.UUIDField()
    config_snapshot_id = models.UUIDField()
    skill_id = models.UUIDField()
    priority = models.IntegerField()
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "agent_skill_binding_snapshots"
        constraints = [
            unique("agent_skill_binding_snapshot_priority_unique", "tenant_id", "agent_id", "config_snapshot_id", "priority"),
            unique("agent_skill_binding_snapshot_skill_unique", "tenant_id", "agent_id", "config_snapshot_id", "skill_id"),
        ]
        indexes = [index("agent_skill_binding_snapshots_agent_snapshot_idx", "tenant_id", "agent_id", "config_snapshot_id")]


class WorkflowAgentNodeBinding(models.Model):
    """The agent an `agent_v2` node of one workflow version runs (`node_job_config` is the node's job as JSON text)."""

    id = uuid7_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    node_id = varchar(255)
    binding_type = varchar(32)
    agent_id = models.UUIDField(null=True)
    current_snapshot_id = models.UUIDField(null=True)
    node_job_config = models.TextField()
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    workflow_version = varchar(255)

    class Meta:
        db_table = "workflow_agent_node_bindings"
        constraints = [unique("workflow_agent_node_binding_node_version_unique", "tenant_id", "workflow_id", "workflow_version", "node_id")]
        indexes = [
            index("workflow_agent_node_binding_agent_idx", "tenant_id", "agent_id"),
            index("workflow_agent_node_binding_app_idx", "tenant_id", "app_id"),
            index("workflow_agent_node_binding_current_snapshot_idx", "tenant_id", "current_snapshot_id"),
            index("workflow_agent_node_binding_workflow_version_idx", "tenant_id", "workflow_id", "workflow_version"),
        ]


class AgentSandboxExecution(models.Model):
    """Metered sandbox time per provider execution (filled by `collect_agent_sandbox_usage`)."""

    id = models.UUIDField(primary_key=True, default=uuid7)
    provider = varchar(32)
    provider_project_id = varchar(128)
    allocation_id = models.UUIDField(null=True)
    tenant_id = models.UUIDField(null=True)
    app_id = models.UUIDField(null=True)
    agent_id = models.UUIDField(null=True)
    binding_id = models.UUIDField(null=True)
    workspace_id = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    sandbox_id = varchar(128)
    provider_execution_id = varchar(128)
    attribution_status = varchar(32)
    template_id = varchar(128, null=True)
    template_build_id = varchar(128, null=True)
    vcpu_count = models.IntegerField(null=True)
    memory_mib = models.BigIntegerField(null=True)
    started_at = NaiveDateTimeField(null=True)
    started_at_source = varchar(32, null=True)
    started_at_precision_ms = models.IntegerField(null=True)
    terminal_event_at = NaiveDateTimeField(null=True)
    metered_duration_ms = models.BigIntegerField(null=True)
    measurement_source = varchar(32)
    state = varchar(16)
    quality = varchar(16)
    close_reason = varchar(64, null=True)
    terminal_event_id = models.UUIDField(null=True)
    last_reconciled_at = NaiveDateTimeField(null=True)
    revision = models.IntegerField()

    class Meta:
        db_table = "agent_sandbox_executions"
        constraints = [
            unique("sandbox_execution_unique", "provider", "provider_project_id", "provider_execution_id"),
            models.CheckConstraint(
                condition=Q(metered_duration_ms__isnull=True) | Q(metered_duration_ms__gte=0),
                name="agent_sandbox_executions_sandbox_duration_check_check",
            ),
            models.CheckConstraint(
                condition=Q(memory_mib__isnull=True) | Q(memory_mib__gt=0), name="agent_sandbox_executions_sandbox_memory_check_check"
            ),
            models.CheckConstraint(
                condition=Q(quality__ne="metered")
                | (
                    Q(state="closed")
                    & Q(measurement_source="provider_execution")
                    & Q(metered_duration_ms__isnull=False)
                    & Q(started_at__isnull=False)
                    & Q(vcpu_count__isnull=False)
                    & Q(memory_mib__isnull=False)
                ),
                name="agent_sandbox_executions_sandbox_metered_check_check",
            ),
            models.CheckConstraint(
                condition=Q(vcpu_count__isnull=True) | Q(vcpu_count__gt=0), name="agent_sandbox_executions_sandbox_vcpu_check_check"
            ),
        ]
        indexes = [
            index("sandbox_execution_allocation_idx", "allocation_id"),
            index("sandbox_execution_diagnostics_idx", "provider_project_id", "state", "attribution_status"),
            index("sandbox_execution_project_time_idx", "provider_project_id", "started_at"),
            index("sandbox_execution_reconcile_idx", "quality", "state", "last_reconciled_at"),
            index("sandbox_execution_sandbox_idx", "provider_project_id", "sandbox_id", "started_at"),
            index("sandbox_execution_tenant_time_idx", "tenant_id", "started_at"),
        ]


class AgentSandboxUsageEvent(models.Model):
    """Usage events of sandboxes, from the application or the provider, projected into executions."""

    id = models.UUIDField(primary_key=True, default=uuid7)
    provider = varchar(32)
    provider_project_id = varchar(128)
    allocation_id = models.UUIDField(null=True)
    tenant_id = models.UUIDField(null=True)
    app_id = models.UUIDField(null=True)
    agent_id = models.UUIDField(null=True)
    binding_id = models.UUIDField(null=True)
    workspace_id = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)
    source = varchar(32)
    source_event_id = varchar(255)
    event_type = varchar(96)
    sandbox_id = varchar(128, null=True)
    provider_execution_id = varchar(128, null=True)
    operation_id = models.UUIDField(null=True)
    lease_id = models.UUIDField(null=True)
    attempt = models.IntegerField(null=True)
    purpose = varchar(32, null=True)
    correlation = PlainJSONField()
    occurred_at = NaiveDateTimeField(null=True)
    received_at = NaiveDateTimeField()
    payload = PlainJSONField()
    canonical_hash = varchar(64)
    payload_versions = PlainJSONField()
    resolution = PlainJSONField()
    projection_status = varchar(32)
    projection_error_code = varchar(96, null=True)
    processed_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "agent_sandbox_usage_events"
        constraints = [
            unique("sandbox_usage_event_unique", "provider", "provider_project_id", "source", "source_event_id"),
            models.CheckConstraint(
                condition=Q(source__in=["application", "provider"]), name="agent_sandbox_usage_events_sandbox_usage_event_source_c_80e2"
            ),
        ]
        indexes = [
            index("sandbox_usage_checkpoint_idx", "provider_project_id", "event_type", "purpose", "occurred_at"),
            index("sandbox_usage_diagnostics_idx", "provider_project_id", "projection_status"),
            index("sandbox_usage_event_allocation_idx", "allocation_id", "received_at"),
            index("sandbox_usage_event_owner_idx", "provider_project_id", "binding_id", "event_type"),
            index("sandbox_usage_event_pending_idx", "projection_status", "received_at"),
            index("sandbox_usage_event_sandbox_idx", "provider_project_id", "sandbox_id", "occurred_at"),
            index("sandbox_usage_execution_idx", "provider_project_id", "provider_execution_id", "projection_error_code"),
        ]
