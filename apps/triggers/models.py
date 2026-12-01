"""Triggers of workflow apps: the trigger nodes of a published workflow, webhook ids, schedule plans,
plugin trigger subscriptions and the log of each triggered run [Hợp đồng: schema]."""

from django.db import models

from apps.workflows.models import uuid7_pk
from core.dbfields import NaiveDateTimeField, PlainJSONField, flag, index, stamp, unique, unique_index, uuid_pk, varchar


class AppTrigger(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    node_id = varchar(64)
    trigger_type = varchar(50)
    title = varchar(255)
    provider_name = varchar(255, null=True, default="")
    status = varchar(50)
    created_at = stamp(precision=6)
    updated_at = NaiveDateTimeField()

    class Meta:
        db_table = "app_triggers"
        indexes = [index("app_trigger_tenant_app_idx", "tenant_id", "app_id")]


class WorkflowWebhookTrigger(models.Model):
    id = uuid7_pk()
    app_id = models.UUIDField()
    node_id = varchar(64)
    tenant_id = models.UUIDField()
    webhook_id = varchar(24)
    created_by = models.UUIDField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "workflow_webhook_triggers"
        indexes = [index("workflow_webhook_trigger_tenant_idx", "tenant_id")]
        constraints = [unique("uniq_webhook_id", "webhook_id"), unique("uniq_node", "app_id", "node_id")]


class WorkflowSchedulePlan(models.Model):
    id = uuid7_pk()
    app_id = models.UUIDField()
    node_id = varchar(64)
    tenant_id = models.UUIDField()
    cron_expression = varchar(255)
    timezone = varchar(64)
    next_run_at = NaiveDateTimeField(null=True)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "workflow_schedule_plans"
        indexes = [index("workflow_schedule_plan_next_idx", "next_run_at")]
        constraints = [unique("uniq_app_node", "app_id", "node_id")]


class WorkflowPluginTrigger(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    node_id = varchar(64)
    tenant_id = models.UUIDField()
    provider_id = varchar(512)
    event_name = varchar(255)
    subscription_id = varchar(255)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "workflow_plugin_triggers"
        indexes = [index("workflow_plugin_trigger_tenant_subscription_idx", "tenant_id", "subscription_id", "event_name")]
        constraints = [unique("uniq_app_node_subscription", "app_id", "node_id")]


class WorkflowTriggerLog(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_id = models.UUIDField()
    workflow_run_id = models.UUIDField(null=True)
    root_node_id = varchar(255, null=True)
    trigger_metadata = models.TextField()
    trigger_type = varchar(50)
    trigger_data = models.TextField()
    inputs = models.TextField()
    outputs = models.TextField(null=True)
    status = varchar(50)
    error = models.TextField(null=True)
    queue_name = varchar(100)
    celery_task_id = varchar(255, null=True)
    retry_count = models.IntegerField()
    elapsed_time = models.FloatField(null=True)
    total_tokens = models.IntegerField(null=True)
    created_at = stamp(precision=6)
    created_by_role = varchar(255)
    created_by = varchar(255)
    triggered_at = NaiveDateTimeField(null=True)
    finished_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "workflow_trigger_logs"
        indexes = [index("workflow_trigger_log_created_at_idx", "created_at"), index("workflow_trigger_log_status_idx", "status"),
                   index("workflow_trigger_log_tenant_app_idx", "tenant_id", "app_id"),
                   index("workflow_trigger_log_workflow_id_idx", "workflow_id"),
                   index("workflow_trigger_log_workflow_run_idx", "workflow_run_id")]


class TriggerSubscription(models.Model):
    id = uuid_pk()
    name = varchar(255)
    tenant_id = models.UUIDField()
    user_id = models.UUIDField()
    provider_id = varchar(255)
    endpoint_id = varchar(255)
    parameters = PlainJSONField()
    properties = PlainJSONField()
    credentials = PlainJSONField()
    credential_type = varchar(50)
    credential_expires_at = models.IntegerField()
    expires_at = models.IntegerField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    visibility = varchar(40, default="all_team_members")

    class Meta:
        db_table = "trigger_subscriptions"
        indexes = [index("idx_trigger_providers_tenant_endpoint", "tenant_id", "endpoint_id"),
                   index("idx_trigger_providers_tenant_provider", "tenant_id", "provider_id")]
        constraints = [unique("unique_trigger_provider", "tenant_id", "provider_id", "name"),
                       unique_index("idx_trigger_providers_endpoint", "endpoint_id", "text_ops")]


class TriggerOAuthSystemClient(models.Model):
    id = uuid_pk()
    plugin_id = varchar(255)
    provider = varchar(255)
    encrypted_oauth_params = models.TextField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "trigger_oauth_system_clients"
        constraints = [unique("trigger_oauth_system_client_plugin_id_provider_idx", "plugin_id", "provider")]


class TriggerOAuthTenantClient(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    plugin_id = varchar(255)
    provider = varchar(255)
    enabled = flag(True)
    encrypted_oauth_params = models.TextField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "trigger_oauth_tenant_clients"
        constraints = [unique("unique_trigger_oauth_tenant_client", "tenant_id", "plugin_id", "provider")]
