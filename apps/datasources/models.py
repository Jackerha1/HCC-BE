"""Data sources of a workspace [Hợp đồng: schema of Dify 1.20.0].

- datasource_providers: credentials of datasource plugins (one row per credential, one default per
  provider), API key or OAuth.
- datasource_oauth_params / datasource_oauth_tenant_params: OAuth clients of datasource plugins, system
  wide and per workspace.
- data_source_api_key_auth_bindings: API keys of Dify's own website crawl (Firecrawl, Jina Reader,
  WaterCrawl).
- data_source_oauth_bindings: Dify's own Notion integration.
"""

from django.contrib.postgres.indexes import GinIndex
from django.db import models

from core.dbfields import UuidV7, flag, index, stamp, unique, uuid_pk, varchar
from core.ids import uuid7


def uuid7_pk() -> models.UUIDField:
    return models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())


class DatasourceProvider(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    name = varchar(255)
    provider = varchar(128)
    plugin_id = varchar(255)
    auth_type = varchar(255)
    encrypted_credentials = models.JSONField()
    avatar_url = models.TextField(null=True)
    is_default = flag(False)
    expires_at = models.IntegerField(default=-1, db_default=-1)
    created_at = stamp(6)
    updated_at = stamp(6)
    user_id = models.UUIDField(null=True)
    visibility = varchar(40, default="all_team_members")

    class Meta:
        db_table = "datasource_providers"
        constraints = [unique("datasource_provider_unique_name", "tenant_id", "plugin_id", "provider", "name")]
        indexes = [index("datasource_provider_auth_type_provider_idx", "tenant_id", "plugin_id", "provider")]


class DatasourceOauthParams(models.Model):
    id = uuid7_pk()
    plugin_id = varchar(255)
    provider = varchar(255)
    system_credentials = models.JSONField()

    class Meta:
        db_table = "datasource_oauth_params"
        constraints = [unique("datasource_oauth_config_datasource_id_provider_idx", "plugin_id", "provider")]


class DatasourceOauthTenantParams(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    provider = varchar(255)
    plugin_id = varchar(255)
    client_params = models.JSONField()
    enabled = models.BooleanField()
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "datasource_oauth_tenant_params"
        constraints = [unique("datasource_oauth_tenant_config_unique", "tenant_id", "plugin_id", "provider")]


class DataSourceApiKeyAuthBinding(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    category = varchar(255)
    provider = varchar(255)
    credentials = models.TextField(null=True)
    created_at = stamp()
    updated_at = stamp()
    disabled = models.BooleanField(null=True, default=False, db_default=False)

    class Meta:
        db_table = "data_source_api_key_auth_bindings"
        indexes = [index("data_source_api_key_auth_binding_provider_idx", "provider"),
                   index("data_source_api_key_auth_binding_tenant_id_idx", "tenant_id")]


class DataSourceOauthBinding(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    access_token = varchar(255)
    provider = varchar(255)
    source_info = models.JSONField()
    created_at = stamp()
    updated_at = stamp()
    disabled = models.BooleanField(null=True, default=False, db_default=False)

    class Meta:
        db_table = "data_source_oauth_bindings"
        indexes = [index("source_binding_tenant_id_idx", "tenant_id"), GinIndex(fields=["source_info"], name="source_info_idx")]
