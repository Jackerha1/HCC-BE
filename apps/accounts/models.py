"""Accounts and account-level credentials (tables accounts, account_integrates,
personal_access_tokens*, invitation_codes, account_step_by_step_tour_states)."""

import uuid

from django.db import models
from django.db.models import Q

from core.dbfields import NaiveDateTimeField, SerialAutoField, index, stamp, unique, unique_index, uuid_pk, varchar


class AccountStatus(models.TextChoices):
    PENDING = "pending"
    UNINITIALIZED = "uninitialized"
    ACTIVE = "active"
    BANNED = "banned"
    CLOSED = "closed"


class Account(models.Model):
    id = uuid_pk()
    name = varchar()
    email = varchar()
    password = varchar(null=True)
    password_salt = varchar(null=True)
    avatar = varchar(null=True)
    interface_language = varchar(null=True)
    interface_theme = varchar(null=True)
    timezone = varchar(null=True)
    last_login_at = NaiveDateTimeField(null=True)
    last_login_ip = varchar(null=True)
    status = varchar(16, default=AccountStatus.ACTIVE.value)
    initialized_at = NaiveDateTimeField(null=True)
    created_at = stamp()
    updated_at = stamp()
    last_active_at = stamp()
    normalized_email = varchar(null=True)

    class Meta:
        db_table = "accounts"
        indexes = [index("account_email_idx", "email"), index("account_normalized_email_idx", "normalized_email")]

    @property
    def is_password_set(self) -> bool:
        return bool(self.password)


class AccountIntegrate(models.Model):
    """A linked social login (GitHub, Google)."""

    id = uuid_pk()
    account_id = models.UUIDField()
    provider = varchar(16)
    open_id = varchar()
    encrypted_token = varchar()
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "account_integrates"
        constraints = [
            unique("unique_account_provider", "account_id", "provider"),
            unique("unique_provider_open_id", "provider", "open_id"),
        ]


class InvitationCode(models.Model):
    id = SerialAutoField(primary_key=True)
    batch = varchar()
    code = varchar(32)
    status = varchar(16, default="unused")
    used_at = NaiveDateTimeField(null=True)
    used_by_tenant_id = models.UUIDField(null=True)
    used_by_account_id = models.UUIDField(null=True)
    deprecated_at = NaiveDateTimeField(null=True)
    created_at = stamp()

    class Meta:
        db_table = "invitation_codes"
        indexes = [index("invitation_codes_batch_idx", "batch"), index("invitation_codes_code_idx", "code", "status")]


class StepByStepTourState(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    account_id = models.UUIDField()
    first_workspace_id = models.UUIDField(null=True)
    skipped = models.BooleanField(default=False, db_default=False)
    completed_task_ids = models.JSONField(default=list)
    manually_enabled_workspace_ids = models.JSONField(default=list)
    manually_disabled_workspace_ids = models.JSONField(default=list)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "account_step_by_step_tour_states"
        constraints = [unique("account_step_by_step_tour_state_account_id_key", "account_id")]


SCOPE_MODES = ("all", "selected", "none")


class PersonalAccessToken(models.Model):
    id = models.UUIDField(primary_key=True)
    account_id = models.UUIDField()
    name = varchar()
    secret_digest = varchar(64)
    secret_last_four = varchar(4)
    expires_at = NaiveDateTimeField(null=True)
    revoked_at = NaiveDateTimeField(null=True)
    last_used_at = NaiveDateTimeField(null=True)
    resource_scope_mode = varchar(16)
    workspace_scope_mode = varchar(16)
    creation_key = varchar(128, null=True)
    creation_fingerprint = varchar(64, null=True)
    version = models.IntegerField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "personal_access_tokens"
        indexes = [index("personal_access_token_account_idx", "account_id")]
        constraints = [
            unique("personal_access_token_creation_unique", "account_id", "creation_key"),
            unique_index("personal_access_token_digest_idx", "secret_digest", "text_ops"),
            models.CheckConstraint(
                condition=Q(resource_scope_mode__in=SCOPE_MODES), name="personal_access_tokens_pat_resource_scope_mode_check"
            ),
            models.CheckConstraint(condition=Q(version__gte=1), name="personal_access_tokens_pat_version_check"),
            models.CheckConstraint(
                condition=Q(workspace_scope_mode__in=SCOPE_MODES), name="personal_access_tokens_pat_workspace_scope_mode_check"
            ),
        ]


class PersonalAccessTokenResource(models.Model):
    id = models.UUIDField(primary_key=True)
    token_id = models.UUIDField()
    resource_id = models.UUIDField()
    resource_type = varchar(16)
    workspace_id = models.UUIDField()
    display_name_snapshot = models.TextField()
    workspace_name_snapshot = varchar()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "personal_access_token_resources"
        indexes = [index("personal_access_token_resource_token_idx", "token_id")]
        constraints = [
            unique("personal_access_token_resource_unique", "token_id", "resource_type", "resource_id"),
            models.CheckConstraint(
                condition=Q(resource_type__in=("app", "dataset", "app_deployment")),
                name="personal_access_token_resources_pat_resource_type_check",
            ),
        ]


class PersonalAccessTokenWorkspace(models.Model):
    id = models.UUIDField(primary_key=True)
    token_id = models.UUIDField()
    workspace_id = models.UUIDField()
    display_name_snapshot = varchar()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "personal_access_token_workspaces"
        indexes = [index("personal_access_token_workspace_token_idx", "token_id")]
        constraints = [unique("personal_access_token_workspace_unique", "token_id", "workspace_id")]
