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


class EndUser(models.Model):
    """A user of an app or of the workspace that is not a console account (web app visitors, Service
    API users, and the default user plugin calls run as when they bring none)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField(null=True)
    type = varchar()
    external_user_id = varchar(null=True)
    name = varchar(null=True)
    is_anonymous = flag(True)
    session_id = varchar()
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "end_users"
        indexes = [index("end_user_session_id_idx", "session_id", "type"),
                   index("end_user_tenant_session_id_idx", "tenant_id", "session_id", "type")]


class AppDatasetJoin(models.Model):
    """Which knowledge bases an app uses (written when an app's config or workflow is saved)."""

    id = uuid_pk()
    app_id = models.UUIDField()
    dataset_id = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "app_dataset_joins"
        indexes = [index("app_dataset_join_app_dataset_idx", "dataset_id", "app_id")]
