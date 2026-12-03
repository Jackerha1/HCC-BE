"""Forms of version-1 human-input nodes: the form, how it is delivered (web app, email), who may answer
it (one access token per recipient), and files uploaded to it [Hợp đồng: schema]. Version-2 forms
live in apps.workflows (hitlv2_* tables)."""

import uuid

from django.db import models

from core.dbfields import NaiveDateTimeField, index, integer, stamp, unique, uuid_pk, varchar


class HumanInputForm(models.Model):
    id = uuid_pk(server_default=False)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    workflow_run_id = models.UUIDField(null=True)
    form_kind = varchar(20)
    node_id = varchar(60)
    form_definition = models.TextField()
    rendered_content = models.TextField()
    status = varchar(20)
    expiration_time = NaiveDateTimeField()
    selected_action_id = varchar(200, null=True)
    submitted_data = models.TextField(null=True)
    submitted_at = NaiveDateTimeField(null=True)
    submission_user_id = models.UUIDField(null=True)
    submission_end_user_id = models.UUIDField(null=True)
    completed_by_recipient_id = models.UUIDField(null=True)
    conversation_id = models.UUIDField(null=True)

    class Meta:
        db_table = "human_input_forms"
        indexes = [
            index("human_input_forms_status_created_at_idx", "status", "created_at"),
            index("human_input_forms_status_expiration_time_idx", "status", "expiration_time"),
            index("human_input_forms_workflow_run_id_node_id_idx", "workflow_run_id", "node_id"),
        ]


class HumanInputFormDelivery(models.Model):
    id = uuid_pk(server_default=False)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    form_id = models.UUIDField()
    delivery_method_type = varchar(20)
    delivery_config_id = models.UUIDField(null=True)
    channel_payload = models.TextField()

    class Meta:
        db_table = "human_input_form_deliveries"
        indexes = [index("human_input_form_deliveries_form_id_idx", "form_id")]


class HumanInputFormRecipient(models.Model):
    id = uuid_pk(server_default=False)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    form_id = models.UUIDField()
    delivery_id = models.UUIDField()
    recipient_type = varchar(20)
    recipient_payload = models.TextField()
    access_token = varchar(32)

    class Meta:
        db_table = "human_input_form_recipients"
        indexes = [
            index("human_input_form_recipients_delivery_id_idx", "delivery_id"),
            index("human_input_form_recipients_form_id_idx", "form_id"),
        ]
        constraints = [unique("human_input_form_recipients_access_token_key", "access_token")]


class HumanInputFormUploadToken(models.Model):
    id = uuid_pk(server_default=False)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    form_id = models.UUIDField()
    recipient_id = models.UUIDField()
    token = varchar(255)

    class Meta:
        db_table = "human_input_form_upload_tokens"
        indexes = [index("human_input_form_upload_tokens_form_id_idx", "form_id")]
        constraints = [unique("human_input_form_upload_tokens_token_key", "token")]


class HumanInputFormUploadFile(models.Model):
    id = uuid_pk(server_default=False)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    form_id = models.UUIDField()
    upload_file_id = models.UUIDField()
    upload_token_id = models.UUIDField()

    class Meta:
        db_table = "human_input_form_upload_files"
        indexes = [
            index("human_input_form_upload_files_form_id_idx", "form_id"),
            index("human_input_form_upload_files_upload_token_id_idx", "upload_token_id"),
        ]
        constraints = [unique("human_input_form_upload_files_upload_file_id_key", "upload_file_id")]


# ---------------------------------------------------------------------------- human input v2


class HumanInputContactIdentity(models.Model):
    """A person forms can go to: a workspace account or an external contact (subject_type)."""

    id = models.UUIDField(primary_key=True)
    subject_type = varchar(20)
    account_id = models.UUIDField(null=True)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "human_input_contact_identities"
        constraints = [
            unique("human_input_contact_identities_account_id_uq", "account_id"),
            # separate Q objects keep the terms in Dify's order (keyword arguments would be sorted)
            models.CheckConstraint(
                condition=(models.Q(subject_type="account") & models.Q(account_id__isnull=False))
                | (models.Q(subject_type="external") & models.Q(account_id__isnull=True)),
                name="human_input_contact_identities_human_input_contact_iden_4db0",
            ),
        ]


class HumanInputExternalContactProfile(models.Model):
    contact_id = models.UUIDField(primary_key=True)
    tenant_id = models.UUIDField()
    name = varchar(255)
    normalized_name = varchar(255)
    email = varchar(320)
    normalized_email = varchar(320)
    avatar_file_id = models.UUIDField(null=True)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "human_input_external_contact_profiles"
        indexes = [index("hiecp_tenant_normalized_name_idx", "tenant_id", "normalized_name")]
        constraints = [unique("hiecp_tenant_normalized_email_uq", "tenant_id", "normalized_email")]


# ------------------------------------------------------------------ delivery records, the email sender and the IM directory
# Human input delivered by email through a workspace's own sender and by IM (Slack, Lark...) contacts: the Community
# edition leaves these tables empty (every recorded flow); they keep the schema identical to Dify's.


class ExecutionExtraContent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)
    type = varchar(30)
    workflow_run_id = models.UUIDField()
    message_id = models.UUIDField(null=True)
    form_id = models.UUIDField(null=True)

    class Meta:
        db_table = "execution_extra_contents"
        indexes = [
            index("execution_extra_contents_message_id_idx", "message_id"),
            index("execution_extra_contents_workflow_run_id_idx", "workflow_run_id"),
        ]


class Hitlv2DeliveryAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    form_id = models.UUIDField()
    delivery_id = models.UUIDField()
    status = models.TextField()
    error_message = varchar(200, null=True)
    response = models.TextField()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "hitlv2_delivery_attempts"


class HumanInputEmailProvider(models.Model):
    provider = varchar(20)
    sender_email = varchar(320)
    encrypted_credentials = models.TextField()
    tenant_id = models.UUIDField()
    sender_name = varchar(255)
    configured_by_account_id = models.UUIDField(null=True)
    config_version = integer(1)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_email_providers"
        constraints = [unique("human_input_email_providers_tenant_uq", "tenant_id")]


class HumanInputImChannel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    owner_key = varchar(50)
    provider = varchar(20)
    provider_tenant_id = varchar(255)
    encrypted_credentials = models.TextField()
    app_identifier = varchar(255)
    webhook_id = varchar(32)
    status = varchar(20)
    config_version = models.IntegerField()
    configured_by_account_id = models.UUIDField(null=True)
    status_reason = models.TextField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_channels"
        constraints = [
            unique("human_input_im_channels_owner_key_uq", "owner_key"),
            unique("human_input_im_channels_webhook_id_uq", "webhook_id"),
        ]


class HumanInputImIdentity(models.Model):
    channel_id = models.UUIDField()
    provider_user_id = varchar(255)
    raw_payload = models.TextField()
    last_seen_sync_run_id = models.UUIDField()
    last_seen_at = NaiveDateTimeField()
    display_name = varchar(255, null=True)
    normalized_name = varchar(255, null=True)
    email = varchar(320, null=True)
    normalized_email = varchar(320, null=True)
    avatar_file_id = models.UUIDField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_identities"
        indexes = [
            index("hiimi_channel_email_idx", "channel_id", "normalized_email"),
            index("hiimi_channel_id_idx", "channel_id", "id"),
            index("hiimi_channel_name_idx", "channel_id", "normalized_name"),
        ]
        constraints = [unique("human_input_im_identities_channel_provider_user_uq", "channel_id", "provider_user_id")]


class HumanInputImBinding(models.Model):
    channel_id = models.UUIDField()
    contact_id = models.UUIDField()
    im_identity_id = models.UUIDField()
    bound_by_account_id = models.UUIDField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_bindings"
        constraints = [
            unique("human_input_im_bindings_channel_contact_uq", "channel_id", "contact_id"),
            unique("human_input_im_bindings_channel_identity_uq", "channel_id", "im_identity_id"),
        ]


class HumanInputImWorkspaceBindingOverride(models.Model):
    channel_id = models.UUIDField()
    tenant_id = models.UUIDField()
    contact_id = models.UUIDField()
    im_identity_id = models.UUIDField()
    bound_by_account_id = models.UUIDField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_workspace_binding_overrides"
        indexes = [index("hiimwbo_channel_identity_idx", "channel_id", "im_identity_id")]
        constraints = [
            unique("hiimwbo_channel_tenant_contact_uq", "channel_id", "tenant_id", "contact_id"),
            unique("hiimwbo_channel_tenant_identity_uq", "channel_id", "tenant_id", "im_identity_id"),
        ]


class HumanInputImSyncRun(models.Model):
    channel_id = models.UUIDField()
    channel_config_version = models.IntegerField()
    provider = varchar(20)
    status = varchar(20)
    added_count = models.IntegerField()
    not_matched_count = models.IntegerField()
    failed_count = models.IntegerField()
    removed_count = models.IntegerField()
    skipped_count = models.IntegerField()
    started_by_account_id = models.UUIDField(null=True)
    started_at = NaiveDateTimeField(null=True)
    finished_at = NaiveDateTimeField(null=True)
    error_code = varchar(100, null=True)
    error_message = models.TextField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)
    started_by_sys_user_id = models.UUIDField(null=True)

    class Meta:
        db_table = "human_input_im_sync_runs"
        indexes = [
            index("hiimsr_channel_created_idx", "channel_id", "created_at", "id"),
            index("hiimsr_channel_status_created_idx", "channel_id", "status", "created_at"),
        ]


class HumanInputImSyncResult(models.Model):
    channel_id = models.UUIDField()
    sync_run_id = models.UUIDField()
    result_type = varchar(20)
    provider_user_id = varchar(255, null=True)
    display_name = varchar(255, null=True)
    email = varchar(320, null=True)
    normalized_email = varchar(320, null=True)
    contact_id = models.UUIDField(null=True)
    im_identity_id = models.UUIDField(null=True)
    im_binding_id = models.UUIDField(null=True)
    removal_reason = varchar(32, null=True)
    reason_code = varchar(100, null=True)
    reason_message = models.TextField(null=True)
    directory_entry_payload = models.TextField(null=True)
    contact_snapshot = models.TextField(null=True)
    identity_snapshot = models.TextField(null=True)
    operation_key = varchar(255, null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_sync_results"
        indexes = [
            index("hiimsres_channel_contact_created_idx", "channel_id", "contact_id", "created_at"),
            index("hiimsres_channel_identity_created_idx", "channel_id", "im_identity_id", "created_at"),
            index("hiimsres_run_type_created_idx", "sync_run_id", "result_type", "created_at", "id"),
        ]
        constraints = [unique("human_input_im_sync_results_run_operation_uq", "sync_run_id", "operation_key")]


class HumanInputImReconciliationChange(models.Model):
    channel_id = models.UUIDField()
    sync_run_id = models.UUIDField()
    operation_key = varchar(255)
    subject_kind = varchar(20)
    operation = varchar(20)
    reason_code = varchar(100)
    im_identity_id = models.UUIDField()
    committed_at = NaiveDateTimeField()
    im_binding_id = models.UUIDField(null=True)
    contact_id = models.UUIDField(null=True)
    before_snapshot = models.TextField(null=True)
    after_snapshot = models.TextField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_im_reconciliation_changes"
        indexes = [
            index("hiimrc_channel_committed_idx", "channel_id", "committed_at", "id"),
            index("hiimrc_run_subject_committed_idx", "sync_run_id", "subject_kind", "committed_at", "id"),
        ]
        constraints = [unique("human_input_im_reconciliation_changes_run_operation_uq", "sync_run_id", "operation_key")]


class HumanInputPlatformContactWorkspaceEntry(models.Model):
    tenant_id = models.UUIDField()
    contact_id = models.UUIDField()
    added_by_account_id = models.UUIDField()
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "human_input_platform_contact_workspace_entries"
        indexes = [index("hipcwe_contact_id_idx", "contact_id"), index("hipcwe_tenant_created_at_id_idx", "tenant_id", "created_at", "id")]
        constraints = [unique("hipcwe_tenant_contact_uq", "tenant_id", "contact_id")]


class ImMessageEvent(models.Model):
    channel_id = models.UUIDField()
    provider = varchar(20)
    tenant_id = varchar(128)
    event_id = varchar(128, null=True)
    provider_event_time = NaiveDateTimeField(null=True)
    received_at = NaiveDateTimeField()
    provider_event_type = varchar(128, null=True)
    ingress_kind = varchar(20)
    payload = models.TextField()
    request_ip_address = models.TextField(null=True)
    processed_at = NaiveDateTimeField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    created_at = stamp(6)

    class Meta:
        db_table = "im_message_event"
        constraints = [unique("im_message_event_provider_event_uq", "provider", "event_id")]
