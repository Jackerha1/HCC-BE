"""An app's MCP server (one per app) [Hợp đồng: schema of app_mcp_servers]."""

from django.db import models

from core.dbfields import stamp, unique, uuid_pk, varchar


class AppMcpServer(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    name = varchar(255)
    description = varchar(255)
    server_code = varchar(255)
    status = varchar(255, default="normal")
    parameters = models.TextField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "app_mcp_servers"
        constraints = [unique("unique_app_mcp_server_server_code", "server_code"),
                       unique("unique_app_mcp_server_tenant_app_id", "tenant_id", "app_id")]
