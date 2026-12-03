"""Tables of services the Community edition keeps empty: evaluation, file scanning, the workflow run archive, credential
permissions (RBAC), the billing rate-limit log and the service API request log. They exist so the schema matches Dify's
and a Dify database copies table to table [Hợp đồng: parity/schema/dify-1.20.0.sql; every recorded flow leaves them
empty]."""

import uuid

from django.db import models

from core.dbfields import NaiveDateTimeField, PlainJSONField, UuidV7, Zero, flag, index, integer, stamp, unique, uuid_pk, varchar
from core.ids import uuid7


class EvaluationConfiguration(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    target_type = varchar(32)
    target_id = models.UUIDField()
    evaluation_model_provider = varchar(255, null=True)
    evaluation_model = varchar(255, null=True)
    metrics_config = models.TextField(null=True)
    judgment_conditions = models.TextField(null=True)
    evaluator_app_id = models.UUIDField(null=True)
    created_by = models.UUIDField()
    updated_by = models.UUIDField()
    created_at = stamp(0)
    updated_at = stamp(0)
    evaluation_framework = varchar(20, default="ragas")

    class Meta:
        db_table = "evaluation_configurations"
        indexes = [index("evaluation_configuration_evaluator_app_idx", "tenant_id", "evaluator_app_id")]
        constraints = [unique("evaluation_configuration_target_unique", "tenant_id", "target_type", "target_id")]


class EvaluationRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    target_type = varchar(32)
    target_id = models.UUIDField()
    target_workflow_version_id = models.UUIDField(null=True)
    target_agent_config_snapshot_id = models.UUIDField(null=True)
    evaluation_config_id = models.UUIDField()
    config_snapshot = models.TextField()
    status = varchar(20)
    dataset_file_id = models.UUIDField(null=True)
    result_file_id = models.UUIDField(null=True)
    total_items = integer(0)
    completed_items = integer(0)
    failed_items = integer(0)
    progress_rate = models.FloatField(default=0, db_default=Zero())
    metrics_summary = models.TextField(null=True)
    error = models.TextField(null=True)
    celery_task_id = varchar(255, null=True)
    execution_token = models.UUIDField(null=True)
    created_by = models.UUIDField()
    started_at = NaiveDateTimeField(null=True)
    heartbeat_at = NaiveDateTimeField(null=True)
    completed_at = NaiveDateTimeField(null=True)
    created_at = stamp(0)
    updated_at = stamp(0)

    class Meta:
        db_table = "evaluation_runs"
        indexes = [
            index("evaluation_run_status_heartbeat_idx", "status", "heartbeat_at"),
            index("evaluation_run_target_created_idx", "tenant_id", "target_type", "target_id", "created_at"),
            index("evaluation_run_tenant_status_idx", "tenant_id", "status"),
        ]


class EvaluationRunItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    evaluation_run_id = models.UUIDField()
    workflow_run_id = models.UUIDField(null=True)
    agent_backend_run_id = varchar(255, null=True)
    agent_workspace_binding_id = models.UUIDField(null=True)
    item_index = models.IntegerField()
    status = varchar(20)
    inputs = models.TextField(null=True)
    expected_output = models.TextField(null=True)
    actual_output = models.TextField(null=True)
    metrics = models.TextField(null=True)
    judgment = models.TextField(null=True)
    metadata_json = models.TextField(null=True)
    target_result_json = models.TextField(null=True)
    error = models.TextField(null=True)
    overall_score = models.FloatField(null=True)
    created_at = stamp(0)

    class Meta:
        db_table = "evaluation_run_items"
        indexes = [
            index("evaluation_run_item_agent_backend_run_idx", "agent_backend_run_id"),
            index("evaluation_run_item_workflow_run_idx", "workflow_run_id"),
        ]
        constraints = [unique("evaluation_run_item_run_index_unique", "evaluation_run_id", "item_index")]


class FileScanProvider(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    name = varchar(255)
    provider_type = varchar(32)
    config = PlainJSONField()
    encrypted_credentials = models.TextField(null=True)
    status = varchar(16, default="active")
    last_error = varchar(255, null=True)
    last_tested_at = NaiveDateTimeField(null=True)
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "file_scan_providers"
        indexes = [index("file_scan_provider_tenant_idx", "tenant_id")]
        constraints = [unique("file_scan_provider_tenant_name_uq", "tenant_id", "name")]


class FileScanPolicy(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    scope_type = varchar(64)
    scope_id = varchar(255)
    enabled = flag(False)
    provider_id = models.UUIDField(null=True)
    on_unavailable = varchar(16, default="block")
    on_unscannable = varchar(16, default="block")
    updated_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "file_scan_policies"
        indexes = [index("file_scan_policy_provider_idx", "tenant_id", "provider_id")]
        constraints = [unique("file_scan_policy_scope_uq", "tenant_id", "scope_type", "scope_id")]


class FileScanRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    provider_id = models.UUIDField()
    provider_type = varchar(32)
    provider_name = varchar(255)
    file_hash = varchar(255)
    file_name = varchar(255)
    file_size = models.BigIntegerField()
    status = varchar(16)
    allowed = models.BooleanField()
    upload_file_id = models.UUIDField(null=True)
    scope_type = varchar(64, null=True)
    scope_id = varchar(255, null=True)
    problem = varchar(32, null=True)
    threats = PlainJSONField()
    engine = varchar(255, null=True)
    message = models.TextField(null=True)
    external_id = varchar(255, null=True)
    size_limit = models.BigIntegerField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "file_scan_records"
        indexes = [
            index("file_scan_record_hash_idx", "tenant_id", "provider_id", "file_hash", "created_at"),
            index("file_scan_record_scope_idx", "tenant_id", "scope_type", "scope_id", "created_at"),
            index("file_scan_record_upload_file_idx", "tenant_id", "upload_file_id", "created_at"),
        ]


class WorkflowArchiveLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    log_id = models.UUIDField(null=True)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    workflow_run_id = models.UUIDField()
    created_by_role = varchar(255)
    created_by = models.UUIDField()
    log_created_at = NaiveDateTimeField(null=True)
    log_created_from = varchar(255, null=True)
    run_version = varchar(255)
    run_status = varchar(255)
    run_triggered_from = varchar(255)
    run_error = models.TextField(null=True)
    run_elapsed_time = models.FloatField(default=0, db_default=Zero())
    run_total_tokens = models.BigIntegerField(default=0, db_default=0)
    run_total_steps = integer(0, null=True)
    run_created_at = NaiveDateTimeField()
    run_finished_at = NaiveDateTimeField(null=True)
    run_exceptions_count = integer(0, null=True)
    trigger_metadata = models.TextField(null=True)
    archived_at = stamp(6)

    class Meta:
        db_table = "workflow_archive_logs"
        indexes = [
            index("workflow_archive_log_app_idx", "tenant_id", "app_id"),
            index("workflow_archive_log_run_created_at_idx", "run_created_at"),
            index("workflow_archive_log_workflow_run_id_idx", "workflow_run_id"),
        ]


class WorkflowRunArchiveBundle(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    tenant_id = models.UUIDField()
    year = models.IntegerField()
    month = models.IntegerField()
    shard = varchar(32)
    bundle_id = varchar(64)
    workflow_run_count = models.IntegerField()
    row_count = models.BigIntegerField()
    archive_bytes = models.BigIntegerField()
    archived_at = NaiveDateTimeField()
    created_at = stamp(6)
    updated_at = stamp(6)
    deletion_status = varchar(16, null=True)

    class Meta:
        db_table = "workflow_run_archive_bundles"
        indexes = [
            index("workflow_run_archive_bundle_month_id_idx", "year", "month", "id"),
            index("workflow_run_archive_bundle_month_shard_id_idx", "year", "month", "shard", "id"),
            index("workflow_run_archive_bundle_tenant_month_idx", "tenant_id", "year", "month"),
        ]
        constraints = [unique("workflow_run_archive_bundle_identity_uq", "tenant_id", "year", "month", "shard", "bundle_id")]


class CredentialPermission(models.Model):
    id = uuid_pk()
    credential_id = models.UUIDField()
    credential_type = varchar(40)
    account_id = models.UUIDField()
    tenant_id = models.UUIDField()
    has_permission = flag(True)
    created_at = stamp(6)

    class Meta:
        db_table = "credential_permissions"
        indexes = [
            index("idx_credential_permissions_account_id", "account_id"),
            index("idx_credential_permissions_credential", "credential_id", "credential_type"),
            index("idx_credential_permissions_tenant_id", "tenant_id"),
        ]


class RateLimitLog(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    subscription_plan = varchar(255)
    operation = varchar(255)
    created_at = stamp(0)

    class Meta:
        db_table = "rate_limit_logs"
        indexes = [index("rate_limit_log_operation_idx", "operation"), index("rate_limit_log_tenant_idx", "tenant_id")]


class ApiRequest(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    api_token_id = models.UUIDField()
    path = varchar(255)
    request = models.TextField(null=True)
    response = models.TextField(null=True)
    ip = varchar(255)
    created_at = stamp(0)

    class Meta:
        db_table = "api_requests"
        indexes = [index("api_request_token_idx", "tenant_id", "api_token_id")]
