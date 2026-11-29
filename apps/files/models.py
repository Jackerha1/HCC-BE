from django.db import models

from core.dbfields import EmptyVarchar, NaiveDateTimeField, flag, index, stamp, uuid_pk, varchar


class UploadFile(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    storage_type = varchar()
    key = varchar()
    name = varchar()
    size = models.IntegerField()
    extension = varchar()
    mime_type = varchar(null=True)
    created_by = models.UUIDField()
    created_at = stamp()
    used = flag(False)
    used_by = models.UUIDField(null=True)
    used_at = NaiveDateTimeField(null=True)
    hash = varchar(null=True)
    created_by_role = varchar(default="account")
    source_url = models.TextField(default="", db_default=EmptyVarchar())

    class Meta:
        db_table = "upload_files"
        indexes = [index("upload_file_tenant_idx", "tenant_id")]


class ToolFile(models.Model):
    """A file produced by a tool or a plugin (stored under tools/<tenant>/)."""

    id = uuid_pk()
    user_id = models.UUIDField()
    tenant_id = models.UUIDField()
    conversation_id = models.UUIDField(null=True)
    file_key = varchar()
    mimetype = varchar()
    original_url = varchar(2048, null=True)
    name = models.CharField(max_length=None)
    size = models.IntegerField()

    class Meta:
        db_table = "tool_files"
        indexes = [models.Index(fields=["conversation_id"], name="tool_file_conversation_id_idx")]
