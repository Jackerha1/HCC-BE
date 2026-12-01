"""Forms of version-1 human-input nodes: the form, how it is delivered (web app, email), who may answer
it (one access token per recipient), and files uploaded to it [Hợp đồng: schema]. Version-2 forms
live in apps.workflows (hitlv2_* tables)."""

from django.db import models

from core.dbfields import NaiveDateTimeField, index, stamp, unique, uuid_pk, varchar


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
        indexes = [index("human_input_forms_status_created_at_idx", "status", "created_at"),
                   index("human_input_forms_status_expiration_time_idx", "status", "expiration_time"),
                   index("human_input_forms_workflow_run_id_node_id_idx", "workflow_run_id", "node_id")]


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
        indexes = [index("human_input_form_recipients_delivery_id_idx", "delivery_id"),
                   index("human_input_form_recipients_form_id_idx", "form_id")]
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
        indexes = [index("human_input_form_upload_files_form_id_idx", "form_id"),
                   index("human_input_form_upload_files_upload_token_id_idx", "upload_token_id")]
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
            models.CheckConstraint(condition=(models.Q(subject_type="account") & models.Q(account_id__isnull=False))
                                   | (models.Q(subject_type="external") & models.Q(account_id__isnull=True)),
                                   name="human_input_contact_identities_human_input_contact_iden_4db0"),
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

