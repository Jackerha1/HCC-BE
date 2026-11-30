"""Knowledge bases: datasets, documents, segments, child chunks, process rules, keyword tables,
metadata, queries, external knowledge APIs and the embedding cache. Tables, columns, defaults and
index names follow parity/schema/dify-1.20.0.sql."""

import uuid

from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q

from core.dbfields import NaiveDateTimeField, PlainJSONField, UuidV7, flag, index, integer, stamp, unique, uuid_pk, varchar
from core.ids import uuid7


def moment() -> NaiveDateTimeField:
    """A nullable `timestamp without time zone` without default (processing_started_at, ...)."""
    return NaiveDateTimeField(null=True)


def nullable_flag(default: bool) -> models.BooleanField:
    """`boolean DEFAULT <x>` without NOT NULL."""
    return models.BooleanField(null=True, default=default, db_default=default)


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


class DatasetProcessRule(models.Model):
    id = uuid_pk()
    dataset_id = models.UUIDField()
    mode = varchar(default="automatic")
    rules = models.TextField(null=True)
    created_by = models.UUIDField()
    created_at = stamp()

    class Meta:
        db_table = "dataset_process_rules"
        indexes = [index("dataset_process_rule_dataset_id_idx", "dataset_id")]


class Document(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    position = models.IntegerField()
    data_source_type = varchar()
    data_source_info = models.TextField(null=True)
    dataset_process_rule_id = models.UUIDField(null=True)
    batch = varchar()
    name = varchar()
    created_from = varchar()
    created_by = models.UUIDField()
    created_api_request_id = models.UUIDField(null=True)
    created_at = stamp()
    processing_started_at = moment()
    file_id = models.TextField(null=True)
    word_count = models.IntegerField(null=True)
    parsing_completed_at = moment()
    cleaning_completed_at = moment()
    splitting_completed_at = moment()
    tokens = models.IntegerField(null=True)
    indexing_latency = models.FloatField(null=True)
    completed_at = moment()
    is_paused = nullable_flag(False)
    paused_by = models.UUIDField(null=True)
    paused_at = moment()
    error = models.TextField(null=True)
    stopped_at = moment()
    indexing_status = varchar(default="waiting")
    enabled = flag(True)
    disabled_at = moment()
    disabled_by = models.UUIDField(null=True)
    archived = flag(False)
    archived_reason = varchar(null=True)
    archived_by = models.UUIDField(null=True)
    archived_at = moment()
    updated_at = stamp()
    doc_type = varchar(40, null=True)
    doc_metadata = models.JSONField(null=True)
    doc_form = varchar(default="text_model")
    doc_language = varchar(null=True)
    need_summary = flag(False)

    class Meta:
        db_table = "documents"
        indexes = [
            index("document_dataset_id_idx", "dataset_id"),
            index("document_is_paused_idx", "is_paused"),
            GinIndex(fields=["doc_metadata"], name="document_metadata_idx"),
            index("document_tenant_idx", "tenant_id"),
        ]


class DocumentSegment(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    document_id = models.UUIDField()
    position = models.IntegerField()
    content = models.TextField()
    word_count = models.IntegerField()
    tokens = models.IntegerField()
    keywords = PlainJSONField(null=True)
    index_node_id = varchar(null=True)
    index_node_hash = varchar(null=True)
    hit_count = models.IntegerField()
    enabled = flag(True)
    disabled_at = moment()
    disabled_by = models.UUIDField(null=True)
    status = varchar(default="waiting")
    created_by = models.UUIDField()
    created_at = stamp()
    indexing_at = moment()
    completed_at = moment()
    error = models.TextField(null=True)
    stopped_at = moment()
    answer = models.TextField(null=True)
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()

    class Meta:
        db_table = "document_segments"
        indexes = [
            index("document_segment_dataset_id_idx", "dataset_id"),
            index("document_segment_document_id_idx", "document_id"),
            index("document_segment_node_dataset_idx", "index_node_id", "dataset_id"),
            index("document_segment_tenant_dataset_idx", "dataset_id", "tenant_id"),
            index("document_segment_tenant_document_idx", "document_id", "tenant_id"),
            index("document_segment_tenant_idx", "tenant_id"),
        ]


class ChildChunk(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    document_id = models.UUIDField()
    segment_id = models.UUIDField()
    position = models.IntegerField()
    content = models.TextField()
    word_count = models.IntegerField()
    index_node_id = varchar(null=True)
    index_node_hash = varchar(null=True)
    type = varchar(default="automatic")
    created_by = models.UUIDField()
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()
    indexing_at = moment()
    completed_at = moment()
    error = models.TextField(null=True)

    class Meta:
        db_table = "child_chunks"
        indexes = [
            index("child_chunk_dataset_id_idx", "tenant_id", "dataset_id", "document_id", "segment_id", "index_node_id"),
            index("child_chunks_node_idx", "index_node_id", "dataset_id"),
            index("child_chunks_segment_idx", "segment_id"),
        ]


class DatasetKeywordTable(models.Model):
    id = uuid_pk()
    dataset_id = models.UUIDField()
    keyword_table = models.TextField()
    data_source_type = varchar(default="database")

    class Meta:
        db_table = "dataset_keyword_tables"
        indexes = [index("dataset_keyword_table_dataset_id_idx", "dataset_id")]
        constraints = [unique("dataset_keyword_tables_dataset_id_key", "dataset_id")]


class Embedding(models.Model):
    """Cache of document embeddings: one vector per (model, provider, text hash)."""

    id = uuid_pk()
    hash = varchar(64)
    embedding = models.BinaryField()
    created_at = stamp()
    model_name = varchar(default="text-embedding-ada-002")
    provider_name = varchar(default="")

    class Meta:
        db_table = "embeddings"
        indexes = [index("created_at_idx", "created_at")]
        constraints = [unique("embedding_hash_idx", "model_name", "hash", "provider_name")]


class DatasetCollectionBinding(models.Model):
    id = uuid_pk()
    provider_name = varchar()
    model_name = varchar()
    collection_name = varchar(64)
    created_at = stamp()
    type = varchar(40, default="dataset")

    class Meta:
        db_table = "dataset_collection_bindings"
        indexes = [index("provider_model_name_idx", "provider_name", "model_name")]


class DatasetMetadata(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    type = varchar()
    name = varchar()
    created_at = stamp()
    updated_at = stamp()
    created_by = models.UUIDField()
    updated_by = models.UUIDField(null=True)

    class Meta:
        db_table = "dataset_metadatas"
        indexes = [index("dataset_metadata_dataset_idx", "dataset_id"), index("dataset_metadata_tenant_idx", "tenant_id")]


class DatasetMetadataBinding(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    metadata_id = models.UUIDField()
    document_id = models.UUIDField()
    created_at = stamp(precision=6)
    created_by = models.UUIDField()

    class Meta:
        db_table = "dataset_metadata_bindings"
        indexes = [
            index("dataset_metadata_binding_dataset_idx", "dataset_id"),
            index("dataset_metadata_binding_document_idx", "document_id"),
            index("dataset_metadata_binding_metadata_idx", "metadata_id"),
            index("dataset_metadata_binding_tenant_idx", "tenant_id"),
        ]


class DocumentSegmentSummary(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    dataset_id = models.UUIDField()
    document_id = models.UUIDField()
    chunk_id = models.UUIDField()
    summary_content = models.TextField(null=True)
    summary_index_node_id = varchar(null=True)
    summary_index_node_hash = varchar(null=True)
    tokens = models.IntegerField(null=True)
    status = varchar(32, default="generating")
    error = models.TextField(null=True)
    enabled = flag(True)
    disabled_at = moment()
    disabled_by = models.UUIDField(null=True)
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "document_segment_summaries"
        indexes = [
            index("document_segment_summaries_chunk_id_idx", "chunk_id"),
            index("document_segment_summaries_dataset_id_idx", "dataset_id"),
            index("document_segment_summaries_document_id_idx", "document_id"),
            index("document_segment_summaries_status_idx", "status"),
        ]


class SegmentAttachmentBinding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    document_id = models.UUIDField()
    segment_id = models.UUIDField()
    attachment_id = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "segment_attachment_bindings"
        indexes = [
            index("segment_attachment_binding_attachment_idx", "attachment_id"),
            index("segment_attachment_binding_tenant_dataset_document_segment_idx", "tenant_id", "dataset_id", "document_id", "segment_id"),
        ]


class DatasetQuery(models.Model):
    id = uuid_pk()
    dataset_id = models.UUIDField()
    content = models.TextField()
    source = varchar()
    source_app_id = models.UUIDField(null=True)
    created_by_role = models.CharField()
    created_by = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "dataset_queries"
        indexes = [index("dataset_query_dataset_id_idx", "dataset_id")]


class DatasetAutoDisableLog(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    dataset_id = models.UUIDField()
    document_id = models.UUIDField()
    notified = flag(False)
    created_at = stamp()

    class Meta:
        db_table = "dataset_auto_disable_logs"
        indexes = [
            index("dataset_auto_disable_log_created_atx", "created_at"),
            index("dataset_auto_disable_log_dataset_idx", "dataset_id"),
            index("dataset_auto_disable_log_tenant_idx", "tenant_id"),
        ]


class DatasetPermission(models.Model):
    id = uuid_pk()
    dataset_id = models.UUIDField()
    account_id = models.UUIDField()
    has_permission = flag(True)
    created_at = stamp()
    tenant_id = models.UUIDField()

    class Meta:
        db_table = "dataset_permissions"
        indexes = [
            index("idx_dataset_permissions_account_id", "account_id"),
            index("idx_dataset_permissions_dataset_id", "dataset_id"),
            index("idx_dataset_permissions_tenant_id", "tenant_id"),
        ]


class ExternalKnowledgeApi(models.Model):
    id = uuid_pk()
    name = varchar()
    description = varchar()
    tenant_id = models.UUIDField()
    settings = models.TextField(null=True)
    created_by = models.UUIDField()
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()

    class Meta:
        db_table = "external_knowledge_apis"
        indexes = [index("external_knowledge_apis_name_idx", "name"), index("external_knowledge_apis_tenant_idx", "tenant_id")]


class ExternalKnowledgeBinding(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    external_knowledge_api_id = models.UUIDField()
    dataset_id = models.UUIDField()
    external_knowledge_id = varchar(512)
    created_by = models.UUIDField()
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()

    class Meta:
        db_table = "external_knowledge_bindings"
        indexes = [
            index("external_knowledge_bindings_dataset_idx", "dataset_id"),
            index("external_knowledge_bindings_external_knowledge_api_idx", "external_knowledge_api_id"),
            index("external_knowledge_bindings_external_knowledge_idx", "external_knowledge_id"),
            index("external_knowledge_bindings_tenant_idx", "tenant_id"),
        ]


class DocumentPipelineExecutionLog(models.Model):
    """Read by the document pipeline-execution-log route; rows come from RAG pipelines (Phase 8)."""

    id = models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    pipeline_id = models.UUIDField()
    document_id = models.UUIDField()
    datasource_type = varchar()
    datasource_info = models.TextField()
    datasource_node_id = varchar()
    input_data = PlainJSONField()
    created_by = models.UUIDField(null=True)
    created_at = stamp(precision=6)

    class Meta:
        db_table = "document_pipeline_execution_logs"
        indexes = [index("document_pipeline_execution_logs_document_id_idx", "document_id")]
