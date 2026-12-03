"""API-based extensions of a workspace. Table and columns follow parity/schema/dify-1.20.0.sql."""

import uuid

from django.db import models

from core.dbfields import NaiveDateTimeField, Now0, UuidV4, varchar
from core.timefmt import utcnow_seconds


class APIBasedExtension(models.Model):
    """An HTTP endpoint the workspace's apps call for content moderation and external data; the key is stored encrypted
    with the workspace's key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, db_default=UuidV4())
    tenant_id = models.UUIDField()
    name = varchar()
    api_endpoint = varchar()
    api_key = models.TextField()
    created_at = NaiveDateTimeField(default=utcnow_seconds, db_default=Now0())

    class Meta:
        db_table = "api_based_extensions"
        indexes = [models.Index(fields=["tenant_id"], name="api_based_extension_tenant_idx")]
