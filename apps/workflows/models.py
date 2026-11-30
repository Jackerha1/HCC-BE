"""Workflows: versions (draft and published), runs, node executions, draft variables, app logs,
conversation variables, pauses and human-input forms. Tables, columns, defaults and index names
follow parity/schema/dify-1.20.0.sql."""

from django.db import models
from django.db.models import F, Q

from core.dbfields import NaiveDateTimeField, UuidV7, Zero, flag, index, stamp, unique, unique_index_on, uuid_pk, varchar
from core.ids import uuid7


def text_default(value: str) -> models.TextField:
    return models.TextField(default=value, db_default=value)


def uuid7_pk() -> models.UUIDField:
    return models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())


class Workflow(models.Model):
    """One version of an app's graph: the draft (version "draft") or a published version (its
    creation time as version string)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    type = varchar()
    version = varchar()
    graph = models.TextField()
    features = models.TextField()
    created_by = models.UUIDField()
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = NaiveDateTimeField()
    environment_variables = text_default("{}")
    conversation_variables = text_default("{}")
    marked_name = models.CharField(max_length=None, default="", db_default="")
    marked_comment = models.CharField(max_length=None, default="", db_default="")
    rag_pipeline_variables = text_default("{}")
    kind = varchar(null=True)
    version_number = models.IntegerField(null=True)

    class Meta:
        db_table = "workflows"
        indexes = [index("workflow_version_idx", "tenant_id", "app_id", "version")]
        constraints = [models.UniqueConstraint(fields=["app_id", "version_number"], name="workflow_app_version_number_idx",
                                               condition=Q(version_number__isnull=False))]


class WorkflowVersionCounter(models.Model):
    app_id = models.UUIDField(primary_key=True)
    last_version_number = models.IntegerField()

    class Meta:
        db_table = "workflow_version_counters"


class WorkflowRun(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    type = varchar()
    triggered_from = varchar()
    version = varchar()
    graph = models.TextField(null=True)
    inputs = models.TextField(null=True)
    status = varchar()
    outputs = models.TextField(null=True)
    error = models.TextField(null=True)
    elapsed_time = models.FloatField(default=0, db_default=Zero())
    total_tokens = models.BigIntegerField(default=0, db_default=0)
    total_steps = models.IntegerField(null=True, default=0, db_default=0)
    created_by_role = varchar()
    created_by = models.UUIDField()
    created_at = stamp()
    finished_at = NaiveDateTimeField(null=True)
    exceptions_count = models.IntegerField(null=True, default=0, db_default=0)
    task_id = models.UUIDField(null=True)
    stop_requested_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "workflow_runs"
        indexes = [
            index("workflow_run_created_at_id_idx", "created_at", "id"),
            models.Index(fields=["task_id"], name="workflow_run_task_id_idx", condition=Q(task_id__isnull=False)),
            index("workflow_run_triggerd_from_idx", "tenant_id", "app_id", "triggered_from"),
        ]


class WorkflowNodeExecution(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    triggered_from = varchar()
    workflow_run_id = models.UUIDField(null=True)
    index = models.IntegerField()
    predecessor_node_id = varchar(null=True)
    node_id = varchar()
    node_type = varchar()
    title = varchar()
    inputs = models.TextField(null=True)
    process_data = models.TextField(null=True)
    outputs = models.TextField(null=True)
    status = varchar()
    error = models.TextField(null=True)
    elapsed_time = models.FloatField(default=0, db_default=Zero())
    execution_metadata = models.TextField(null=True)
    created_at = stamp()
    created_by_role = varchar()
    created_by = models.UUIDField()
    finished_at = NaiveDateTimeField(null=True)
    node_execution_id = varchar(null=True)
    agent_workspace_binding_id = models.UUIDField(null=True)
    triggered_from_workflow_id = models.UUIDField(null=True)
    triggered_from_node_execution_id = varchar(null=True)

    class Meta:
        db_table = "workflow_node_executions"
        indexes = [
            index("workflow_node_execution_id_idx", "tenant_id", "app_id", "workflow_id", "triggered_from", "node_execution_id"),
            index("workflow_node_execution_node_run_idx", "tenant_id", "app_id", "workflow_id", "triggered_from", "node_id"),
            index("workflow_node_execution_workflow_run_id_idx", "workflow_run_id"),
            models.Index(F("tenant_id"), F("workflow_id"), F("node_id"), F("created_at").desc(),
                         name="workflow_node_executions_tenant_id_idx"),
        ]


class WorkflowNodeExecutionOffload(models.Model):
    """A node execution input/output/process data too large for its row, kept as an upload file."""

    id = uuid7_pk()
    created_at = stamp(6)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    node_execution_id = models.UUIDField(null=True)
    type = varchar(20)
    file_id = models.UUIDField()

    class Meta:
        db_table = "workflow_node_execution_offload"
        indexes = [index("workflow_node_execution_offload_file_id_idx", "file_id")]
        constraints = [unique("workflow_node_execution_offload_node_execution_id_key", "node_execution_id", "type")]


class WorkflowAppLog(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    workflow_run_id = models.UUIDField()
    created_from = varchar()
    created_by_role = varchar()
    created_by = models.UUIDField()
    created_at = stamp()

    class Meta:
        db_table = "workflow_app_logs"
        indexes = [index("workflow_app_log_app_idx", "tenant_id", "app_id"),
                   index("workflow_app_log_workflow_run_id_idx", "workflow_run_id")]


class WorkflowDraftVariable(models.Model):
    """A value the debugger keeps between draft runs: node outputs, conversation and system variables."""

    id = uuid_pk()
    created_at = stamp(6)
    updated_at = stamp(6)
    app_id = models.UUIDField()
    last_edited_at = NaiveDateTimeField(null=True)
    node_id = varchar()
    name = varchar()
    description = varchar()
    selector = varchar()
    value_type = varchar(20)
    value = models.TextField()
    visible = flag()
    editable = flag()
    node_execution_id = models.UUIDField(null=True)
    file_id = models.UUIDField(null=True)
    is_default_value = flag(False)
    user_id = models.UUIDField(null=True)

    class Meta:
        db_table = "workflow_draft_variables"
        indexes = [index("workflow_draft_variable_file_id_idx", "file_id")]
        constraints = [unique_index_on("workflow_draft_variables_app_id_user_id_key", ["app_id", "user_id", "node_id", "name"],
                                       ["uuid_ops", "uuid_ops", "text_ops", "text_ops"])]


class WorkflowDraftVariableFile(models.Model):
    id = uuid7_pk()
    created_at = stamp(6)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    user_id = models.UUIDField()
    upload_file_id = models.UUIDField()
    size = models.BigIntegerField()
    length = models.IntegerField(null=True)
    value_type = varchar(20)

    class Meta:
        db_table = "workflow_draft_variable_files"
        indexes = [index("workflow_draft_variable_files_upload_file_id_idx", "upload_file_id")]


class WorkflowConversationVariable(models.Model):
    """The current value of one conversation variable in one conversation (JSON in `data`)."""

    pk = models.CompositePrimaryKey("id", "conversation_id")
    id = models.UUIDField()
    conversation_id = models.UUIDField()
    app_id = models.UUIDField()
    data = models.TextField()
    created_at = stamp()
    updated_at = stamp(6)

    class Meta:
        db_table = "workflow_conversation_variables"
        indexes = [
            index("workflow_conversation_variables_app_id_idx", "app_id"),
            index("workflow_conversation_variables_conversation_id_idx", "conversation_id"),
            index("workflow_conversation_variables_created_at_idx", "created_at"),
        ]


class WorkflowPause(models.Model):
    """A run waiting for something outside the engine (a human-input form); the engine state is in storage."""

    workflow_id = models.UUIDField()
    workflow_run_id = models.UUIDField(unique=True)
    resumed_at = NaiveDateTimeField(null=True)
    state_object_key = varchar()
    id = uuid7_pk()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "workflow_pauses"


class WorkflowPauseReason(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    created_at = stamp(6)
    updated_at = stamp(6)
    pause_id = models.UUIDField()
    reason_type = varchar(20, db_column="type_")
    form_id = varchar(36)
    node_id = varchar()
    message = varchar()

    class Meta:
        db_table = "workflow_pause_reasons"
        indexes = [index("workflow_pause_reasons_pause_id_idx", "pause_id")]


class HumanInputForm(models.Model):
    """A human-input form a paused run waits on (form_kind "runtime"), resolved at pause time."""

    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_run_id = models.UUIDField(null=True)
    node_execution_id = models.UUIDField(null=True)
    form_kind = varchar(20)
    status = varchar(20, default="waiting")
    expiration_time = NaiveDateTimeField()
    global_timeout_deadline = NaiveDateTimeField()
    resolved_form = models.TextField()
    submitted_at = NaiveDateTimeField(null=True)
    submitted_by_recipient_id = models.UUIDField(null=True)
    submitted_by_delivery_id = models.UUIDField(null=True)
    selected_action_id = varchar(200, null=True)
    raw_submission_inputs = models.TextField(null=True)
    normalized_submission_data = models.TextField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "hitlv2_forms"
        indexes = [
            index("hitlv2_forms_expiration_scan_idx", "tenant_id", "app_id", "form_kind", "status", "id"),
            index("hitlv2_forms_global_deadline_idx", "form_kind", "status", "global_timeout_deadline", "id"),
            index("hitlv2_forms_node_deadline_idx", "form_kind", "status", "expiration_time", "id"),
            index("hitlv2_forms_run_id_idx", "workflow_run_id", "id"),
        ]
        constraints = [unique("hitlv2_forms_execution_uq", "workflow_run_id", "node_execution_id")]


class HumanInputRecipient(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    form_id = models.UUIDField()
    subject_type = varchar(20)
    subject_value = varchar()
    sources = models.TextField()
    snapshot = models.TextField()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "hitlv2_recipients"
        constraints = [unique("hitlv2_recipients_subject_uq", "form_id", "subject_type", "subject_value")]


class HumanInputDelivery(models.Model):
    """Where a form was handed to a recipient (the console for the initiator); `token_hash` is the
    SHA-256 of the form token the recipient opens it with."""

    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    form_id = models.UUIDField()
    recipient_id = models.UUIDField()
    token_hash = varchar(64)
    auth_type = models.TextField()
    target_type = varchar(20)
    target_snapshot = models.TextField()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "hitlv2_deliveries"
        indexes = [index("hitlv2_deliveries_form_id_idx", "form_id", "id"),
                   index("hitlv2_deliveries_form_target_idx", "form_id", "target_type"),
                   index("hitlv2_deliveries_token_idx", "token_hash")]


class HumanInputAuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    form_id = models.UUIDField()
    payload = models.TextField()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "hitlv2_audit_events"

