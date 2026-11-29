"""Knowledge bases. Phase 2 needs the table for API keys, tags and token scopes; indexing comes later."""

import uuid

from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q

from core.dbfields import flag, index, integer, stamp, unique, uuid_pk, varchar


class Dataset(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    name = varchar()
    description = models.TextField(null=True)
    provider = varchar(default="vendor")
    permission = varchar(default="only_me")
    data_source_type = varchar(null=True)
    indexing_technique = varchar(null=True)
    index_struct = models.TextField(null=True)
    created_by = models.UUIDField()
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()
    embedding_model = varchar(null=True, default="text-embedding-ada-002")
    embedding_model_provider = varchar(null=True, default="openai")
    collection_binding_id = models.UUIDField(null=True)
    retrieval_model = models.JSONField(null=True)
    built_in_field_enabled = flag(False)
    keyword_number = integer(10, null=True)
    icon_info = models.JSONField(null=True)
    runtime_mode = varchar(null=True, default="general")
    pipeline_id = models.UUIDField(null=True)
    chunk_structure = varchar(null=True)
    enable_api = flag(True)
    is_multimodal = flag(False)
    summary_index_setting = models.JSONField(null=True)
    maintainer = models.UUIDField(null=True)

    class Meta:
        db_table = "datasets"
        indexes = [
            index("dataset_tenant_idx", "tenant_id"),
            index("dataset_tenant_maintainer_idx", "tenant_id", "maintainer"),
            GinIndex(fields=["retrieval_model"], name="retrieval_model_idx"),
        ]


class DatasetApiTokenBinding(models.Model):
    """Which knowledge base a dataset API key opens (rows go with the key or the dataset: ON DELETE CASCADE)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    api_token = models.ForeignKey("workspaces.ApiToken", on_delete=models.DB_CASCADE, db_index=False, related_name="dataset_bindings")
    dataset = models.ForeignKey(Dataset, on_delete=models.DB_CASCADE, null=True, db_index=False, related_name="api_token_bindings")
    created_at = stamp(precision=6)
    resource_type = varchar(32, default="dataset")
    control_space_id = models.UUIDField(null=True)

    class Meta:
        db_table = "dataset_api_token_bindings"
        indexes = [
            index("dataset_api_token_binding_dataset_idx", "dataset"),
            index("dataset_api_token_binding_space_idx", "control_space_id"),
            index("dataset_api_token_binding_token_idx", "api_token"),
        ]
        constraints = [
            unique("dataset_api_token_binding_space_unique", "api_token", "control_space_id"),
            unique("dataset_api_token_binding_unique", "api_token", "dataset"),
            models.CheckConstraint(
                condition=(
                    (Q(resource_type="dataset") & Q(dataset__isnull=False) & Q(control_space_id__isnull=True))
                    | (Q(resource_type="knowledge_fs_space") & Q(control_space_id__isnull=False) & Q(dataset__isnull=True))
                ),
                name="dataset_api_token_bindings_dataset_api_token_binding_re_89f4",
            ),
        ]
