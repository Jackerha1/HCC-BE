from django.db import models

from core.dbfields import NaiveDateTimeField, Now0, VarcharKey
from core.timefmt import utcnow_seconds


class Setup(models.Model):
    """One row once the first owner has been set up (table dify_setups)."""

    version = VarcharKey(max_length=255, primary_key=True)
    setup_at = NaiveDateTimeField(default=utcnow_seconds, db_default=Now0())
    instance_id = models.CharField(max_length=255, null=True)
    install_reported_at = NaiveDateTimeField(null=True)
    last_heartbeat_at = NaiveDateTimeField(null=True)

    class Meta:
        db_table = "dify_setups"
