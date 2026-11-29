"""Apps. Phase 2 needs the table for API keys, tags and token scopes; the app runtime comes later."""

from django.db import models

from core.dbfields import EmptyVarchar, flag, index, integer, stamp, uuid_pk, varchar


class App(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    name = varchar()
    mode = varchar()
    icon = varchar(null=True)
    icon_background = varchar(null=True)
    app_model_config_id = models.UUIDField(null=True)
    status = varchar(default="normal")
    enable_site = flag()
    enable_api = flag()
    api_rpm = integer(0)
    api_rph = integer(0)
    is_demo = flag(False)
    is_public = flag(False)
    created_at = stamp()
    updated_at = stamp()
    is_universal = flag(False)
    workflow_id = models.UUIDField(null=True)
    description = models.TextField(default="", db_default=EmptyVarchar())
    tracing = models.TextField(null=True)
    max_active_requests = models.IntegerField(null=True)
    icon_type = varchar(null=True)
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    use_icon_as_answer_icon = flag(False)
    maintainer = models.UUIDField(null=True)

    class Meta:
        db_table = "apps"
        indexes = [index("app_tenant_id_idx", "tenant_id"), index("app_tenant_maintainer_idx", "tenant_id", "maintainer")]
