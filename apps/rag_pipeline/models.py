"""RAG pipelines [Hợp đồng: schema of Dify 1.20.0].

A pipeline belongs to one knowledge base (datasets.pipeline_id) and owns a workflow of type
`rag-pipeline` (workflows.app_id = pipeline id), so drafts, versions, runs and node executions use the
workflow tables. Templates: built in (HCC-BE's own set, see templates.py; the table is read in
`database` mode), customized per workspace, and the recommended plugin list.
"""

from django.db import models

from core.dbfields import EmptyVarchar, PlainJSONField, UuidV7, flag, index, stamp, uuid_pk, varchar
from core.ids import uuid7


def uuid7_pk() -> models.UUIDField:
    return models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())


class Pipeline(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    name = varchar(255)
    description = models.TextField(default="", db_default=EmptyVarchar())
    workflow_id = models.UUIDField(null=True)
    is_public = flag(False)
    is_published = flag(False)
    created_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_by = models.UUIDField(null=True)
    updated_at = stamp(6)

    class Meta:
        db_table = "pipelines"

    # The workflow code runs any app-like object: a pipeline answers to the same attributes.
    mode = "rag-pipeline"

    @property
    def workflow_type(self) -> str:
        return "rag-pipeline"


class PipelineBuiltInTemplate(models.Model):
    id = uuid7_pk()
    name = varchar(255)
    description = models.TextField()
    chunk_structure = varchar(255)
    icon = PlainJSONField()
    yaml_content = models.TextField()
    copyright = varchar(255)
    privacy_policy = varchar(255)
    position = models.IntegerField()
    install_count = models.IntegerField()
    language = varchar(255)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "pipeline_built_in_templates"


class PipelineCustomizedTemplate(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    name = varchar(255)
    description = models.TextField()
    chunk_structure = varchar(255)
    icon = PlainJSONField()
    position = models.IntegerField()
    yaml_content = models.TextField()
    install_count = models.IntegerField()
    language = varchar(255)
    created_by = models.UUIDField()
    updated_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "pipeline_customized_templates"
        indexes = [index("pipeline_customized_template_tenant_idx", "tenant_id")]


class PipelineRecommendedPlugin(models.Model):
    id = uuid7_pk()
    plugin_id = models.TextField()
    provider_name = models.TextField()
    position = models.IntegerField()
    active = models.BooleanField()
    created_at = stamp(6)
    updated_at = stamp(6)
    type = varchar(50, default="tool")

    class Meta:
        db_table = "pipeline_recommended_plugins"


__all__ = ["Pipeline", "PipelineBuiltInTemplate", "PipelineCustomizedTemplate", "PipelineRecommendedPlugin", "uuid_pk"]
