"""Application traces of agent runs (Dify's agent tracing, OPS_AGENT_TRACE_ENABLED, off by default): a run per traced
message or workflow run, the agent invocations inside it, and the span batches collected for export. Tables, columns and
index names follow parity/schema/dify-1.20.0.sql."""

import uuid

from django.db import models

from core.dbfields import NaiveDateTimeField, PlainJSONField, index, unique, varchar


class ApplicationTraceRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    source_kind = varchar(16)
    source_id = models.UUIDField()
    provider = varchar(32)
    config_revision = varchar(64)
    provider_config = PlainJSONField()
    trace_id = varchar(32)
    root_span_id = varchar(16)
    session_id = varchar(255)
    capture_content = models.BooleanField()
    capture_agent = models.BooleanField()
    state = varchar(24)
    outer_trace = PlainJSONField(null=True)
    span_count = models.IntegerField()
    payload_bytes = models.BigIntegerField()
    attempts = models.IntegerField()
    error_code = varchar(96, null=True)
    trace_url = models.TextField(null=True)
    provider_trace_id = varchar(255, null=True)
    span_urls = PlainJSONField()
    export_token = models.UUIDField(null=True)
    export_started_at = NaiveDateTimeField(null=True)
    export_heartbeat_at = NaiveDateTimeField(null=True)
    next_attempt_at = NaiveDateTimeField(null=True)
    accepted_at = NaiveDateTimeField(null=True)
    terminal_at = NaiveDateTimeField(null=True)
    created_at = NaiveDateTimeField()
    updated_at = NaiveDateTimeField()

    class Meta:
        db_table = "application_trace_runs"
        indexes = [
            index("application_trace_delivery_idx", "state", "next_attempt_at"),
            index("application_trace_retention_idx", "created_at"),
        ]
        constraints = [unique("application_trace_source_unique", "tenant_id", "app_id", "source_kind", "source_id")]


class ApplicationTraceInvocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    run_id = models.UUIDField()
    agent_id = models.UUIDField()
    parent_span_id = varchar(16)
    span_id = varchar(16)
    node_execution_id = models.UUIDField(null=True)
    attempt = models.IntegerField()
    finalized = models.BooleanField()
    created_at = NaiveDateTimeField()
    finalized_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "application_trace_invocations"
        indexes = [index("application_trace_invocation_run_idx", "run_id")]


class ApplicationTraceBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    run_id = models.UUIDField()
    invocation_id = models.UUIDField()
    payload_hash = varchar(64)
    spans = PlainJSONField()
    final = models.BooleanField()
    created_at = NaiveDateTimeField()

    class Meta:
        db_table = "application_trace_batches"
        indexes = [index("application_trace_batch_run_idx", "run_id", "created_at")]
