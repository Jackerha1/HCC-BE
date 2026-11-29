"""Workspaces (tenants), members, workspace-scoped credentials and tags."""

import json
import uuid

from django.db import models
from django.db.models import Q

from core.dbfields import NaiveDateTimeField, PlainJSONField, flag, index, stamp, unique, unique_index, uuid_pk, varchar


class TenantStatus(models.TextChoices):
    NORMAL = "normal"
    ARCHIVE = "archive"


class Tenant(models.Model):
    id = uuid_pk()
    name = varchar()
    encrypt_public_key = models.TextField(null=True)
    plan = varchar(default="basic")
    status = varchar(default=TenantStatus.NORMAL.value)
    created_at = stamp()
    updated_at = stamp()
    custom_config = models.TextField(null=True)

    class Meta:
        db_table = "tenants"

    @property
    def custom_config_dict(self) -> dict:
        return json.loads(self.custom_config) if self.custom_config else {}

    @custom_config_dict.setter
    def custom_config_dict(self, value: dict):
        self.custom_config = json.dumps(value)


class Role(models.TextChoices):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    NORMAL = "normal"
    DATASET_OPERATOR = "dataset_operator"


class TenantAccountJoin(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    account_id = models.UUIDField()
    role = varchar(16, default=Role.NORMAL.value)
    invited_by = models.UUIDField(null=True)
    created_at = stamp()
    updated_at = stamp()
    current = flag(False)
    last_opened_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "tenant_account_joins"
        indexes = [index("tenant_account_join_account_id_idx", "account_id"), index("tenant_account_join_tenant_id_idx", "tenant_id")]
        constraints = [unique("unique_tenant_account_join", "tenant_id", "account_id")]


class ApiToken(models.Model):
    """Service API keys of an app (type "app") or of knowledge bases (type "dataset")."""

    id = uuid_pk()
    app_id = models.UUIDField(null=True)
    type = varchar(16)
    token = varchar()
    last_used_at = NaiveDateTimeField(null=True)
    created_at = stamp()
    tenant_id = models.UUIDField(null=True)

    class Meta:
        db_table = "api_tokens"
        indexes = [
            index("api_token_app_id_type_idx", "app_id", "type"),
            index("api_token_tenant_idx", "tenant_id", "type"),
            index("api_token_token_idx", "token", "type"),
        ]


class ResourceAccessToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    name = varchar()
    track_id = varchar(32)
    token = varchar()
    created_by = models.UUIDField()
    last_used_at = NaiveDateTimeField(null=True)
    created_at = stamp()

    class Meta:
        db_table = "resource_access_tokens"
        indexes = [index("resource_access_token_tenant_idx", "tenant_id")]
        constraints = [
            unique_index("resource_access_token_token_idx", "token", "text_ops"),
            unique_index("resource_access_token_track_id_idx", "track_id", "text_ops"),
        ]


class ResourceAccessTokenRelation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    token_id = models.UUIDField()
    resource_type = varchar(16)
    app_id = models.UUIDField(null=True)
    dataset_id = models.UUIDField(null=True)
    created_at = stamp()

    class Meta:
        db_table = "resource_access_tokens_relation"
        indexes = [
            index("resource_access_token_relation_app_idx", "app_id"),
            index("resource_access_token_relation_dataset_idx", "dataset_id"),
            index("resource_access_token_relation_token_idx", "token_id"),
        ]
        constraints = [
            unique("resource_access_token_relation_app_unique", "token_id", "resource_type", "app_id"),
            unique("resource_access_token_relation_dataset_unique", "token_id", "resource_type", "dataset_id"),
            models.CheckConstraint(
                condition=(
                    (Q(resource_type="app") & Q(app_id__isnull=False) & Q(dataset_id__isnull=True))
                    | (Q(resource_type="knowledge") & Q(dataset_id__isnull=False) & Q(app_id__isnull=True))
                ),
                name="resource_access_tokens_relation_resource_access_token_r_b8dd",
            ),
        ]


class TagType(models.TextChoices):
    KNOWLEDGE = "knowledge"
    APP = "app"
    SNIPPET = "snippet"
    SKILL = "skill"


class Tag(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField(null=True)
    type = varchar(16)
    name = varchar()
    created_by = models.UUIDField()
    created_at = stamp()

    class Meta:
        db_table = "tags"
        indexes = [index("tag_name_idx", "name"), index("tag_type_idx", "type")]


class TagBinding(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField(null=True)
    tag_id = models.UUIDField(null=True)
    target_id = models.UUIDField(null=True)
    created_by = models.UUIDField()
    created_at = stamp()

    class Meta:
        db_table = "tag_bindings"
        indexes = [index("tag_bind_tag_id_idx", "tag_id"), index("tag_bind_target_id_idx", "target_id")]


class Whitelist(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField(null=True)
    category = varchar()
    created_at = stamp()

    class Meta:
        db_table = "whitelists"
        indexes = [index("whitelists_tenant_idx", "tenant_id")]


class OperationLog(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    account_id = models.UUIDField()
    action = varchar()
    content = PlainJSONField(null=True)
    created_at = stamp()
    created_ip = varchar()
    updated_at = stamp()

    class Meta:
        db_table = "operation_logs"
        indexes = [index("operation_log_account_action_idx", "tenant_id", "account_id", "action")]
