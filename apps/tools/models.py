"""Tool providers of a workspace: credentials of built-in and plugin providers, `api` providers made from
OpenAPI documents, workflows published as tools, MCP servers, label bindings and OAuth clients. Tables
and columns follow Dify 1.20.0 ([Hợp đồng: schema])."""

from decimal import Decimal

from django.db import models

from core.dbfields import WholeNumber, Zero, flag, index, stamp, unique, uuid_pk, varchar


class BuiltinToolProvider(models.Model):
    """One credential of a built-in or plugin tool provider (a provider may hold several, one default)."""

    id = uuid_pk()
    tenant_id = models.UUIDField(null=True)
    user_id = models.UUIDField()
    provider = varchar(256)
    encrypted_credentials = models.TextField(null=True)
    created_at = stamp()
    updated_at = stamp()
    name = varchar(256, default="API KEY 1")
    is_default = flag(False)
    credential_type = varchar(32, default="api-key")
    expires_at = models.BigIntegerField(default=-1, db_default=-1)
    visibility = varchar(40, default="all_team_members")

    class Meta:
        db_table = "tool_builtin_providers"
        constraints = [unique("unique_builtin_tool_provider", "tenant_id", "provider", "name")]


class ApiToolProvider(models.Model):
    """A tool provider made from an OpenAPI or Swagger document: one tool per operation."""

    id = uuid_pk()
    name = varchar(255)
    schema = models.TextField()
    schema_type_str = varchar(40)
    user_id = models.UUIDField()
    tenant_id = models.UUIDField()
    tools_str = models.TextField()
    icon = varchar(255)
    credentials_str = models.TextField()
    description = models.TextField()
    created_at = stamp()
    updated_at = stamp()
    privacy_policy = varchar(255, null=True)
    custom_disclaimer = models.TextField()

    class Meta:
        db_table = "tool_api_providers"
        constraints = [unique("unique_api_tool_provider", "name", "tenant_id")]


class WorkflowToolProvider(models.Model):
    """A published workflow offered as a tool."""

    id = uuid_pk()
    name = varchar(255)
    icon = varchar(255)
    app_id = models.UUIDField()
    user_id = models.UUIDField()
    tenant_id = models.UUIDField()
    description = models.TextField()
    parameter_configuration = models.TextField(default="[]", db_default="[]")
    created_at = stamp()
    updated_at = stamp()
    privacy_policy = varchar(255, null=True, default="")
    version = varchar(255, default="")
    label = varchar(255, default="")

    class Meta:
        db_table = "tool_workflow_providers"
        constraints = [unique("unique_workflow_tool_provider", "name", "tenant_id"),
                       unique("unique_workflow_tool_provider_app_id", "tenant_id", "app_id")]


class McpToolProvider(models.Model):
    """An external MCP server whose tools the workspace uses."""

    id = uuid_pk()
    name = varchar(40)
    server_identifier = varchar(64)
    server_url = models.TextField()
    server_url_hash = varchar(64)
    icon = varchar(255, null=True)
    tenant_id = models.UUIDField()
    user_id = models.UUIDField()
    encrypted_credentials = models.TextField(null=True)
    authed = models.BooleanField()
    tools = models.TextField()
    created_at = stamp()
    updated_at = stamp()
    timeout = models.FloatField(default=30, db_default=WholeNumber(30))
    sse_read_timeout = models.FloatField(default=300, db_default=WholeNumber(300))
    encrypted_headers = models.TextField(null=True)
    identity_mode = varchar(32, default="off")

    class Meta:
        db_table = "tool_mcp_providers"
        constraints = [unique("unique_mcp_provider_name", "tenant_id", "name"),
                       unique("unique_mcp_provider_server_identifier", "tenant_id", "server_identifier"),
                       unique("unique_mcp_provider_server_url", "tenant_id", "server_url_hash")]


class ToolLabelBinding(models.Model):
    id = uuid_pk()
    tool_id = varchar(64)
    tool_type = varchar(40)
    label_name = varchar(40)

    class Meta:
        db_table = "tool_label_bindings"
        constraints = [unique("unique_tool_label_bind", "tool_id", "label_name")]


class ToolOAuthTenantClient(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    plugin_id = varchar(255)
    provider = varchar(255)
    enabled = flag(True)
    encrypted_oauth_params = models.TextField()

    class Meta:
        db_table = "tool_oauth_tenant_clients"
        constraints = [unique("unique_tool_oauth_tenant_client", "tenant_id", "plugin_id", "provider")]


class ToolOAuthSystemClient(models.Model):
    id = uuid_pk()
    plugin_id = varchar(512)
    provider = varchar(255)
    encrypted_oauth_params = models.TextField()

    class Meta:
        db_table = "tool_oauth_system_clients"
        constraints = [unique("tool_oauth_system_client_plugin_id_provider_idx", "plugin_id", "provider")]


class ToolConversationVariables(models.Model):
    id = uuid_pk()
    user_id = models.UUIDField()
    tenant_id = models.UUIDField()
    conversation_id = models.UUIDField()
    variables_str = models.TextField()
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "tool_conversation_variables"
        indexes = [index("conversation_id_idx", "conversation_id"), index("user_id_idx", "user_id")]


class ToolModelInvoke(models.Model):
    id = uuid_pk()
    user_id = models.UUIDField()
    tenant_id = models.UUIDField()
    provider = varchar(255)
    tool_type = varchar(40)
    tool_name = varchar(128)
    model_parameters = models.TextField()
    prompt_messages = models.TextField()
    model_response = models.TextField()
    prompt_tokens = models.IntegerField(default=0, db_default=0)
    answer_tokens = models.IntegerField(default=0, db_default=0)
    answer_unit_price = models.DecimalField(max_digits=10, decimal_places=4)
    answer_price_unit = models.DecimalField(max_digits=10, decimal_places=7, default=Decimal("0.001"), db_default=Decimal("0.001"))
    provider_response_latency = models.FloatField(default=0, db_default=Zero())
    total_price = models.DecimalField(max_digits=10, decimal_places=7, null=True)
    currency = varchar(255)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "tool_model_invokes"


class PublishedAppTool(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    user_id = models.UUIDField()
    description = models.TextField()
    llm_description = models.TextField()
    query_description = models.TextField()
    query_name = varchar(40)
    tool_name = varchar(40)
    author = varchar(40)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "tool_published_apps"
        constraints = [unique("unique_published_app_tool", "app_id", "user_id")]
