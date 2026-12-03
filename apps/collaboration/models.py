"""Comments on a workflow canvas, their replies and mentions. Tables, columns, defaults and index names follow
parity/schema/dify-1.20.0.sql."""

import uuid

from django.db import models

from core.dbfields import NaiveDateTimeField, Now, flag, index
from core.timefmt import utcnow


class WorkflowComment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    position_x = models.FloatField()
    position_y = models.FloatField()
    content = models.TextField()
    created_by = models.UUIDField()
    created_at = NaiveDateTimeField(default=utcnow, db_default=Now())
    updated_at = NaiveDateTimeField(default=utcnow, db_default=Now())
    resolved = flag(False)
    resolved_at = NaiveDateTimeField(null=True)
    resolved_by = models.UUIDField(null=True)

    class Meta:
        db_table = "workflow_comments"
        indexes = [index("workflow_comments_app_idx", "tenant_id", "app_id"), index("workflow_comments_created_at_idx", "created_at")]


class WorkflowCommentReply(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    comment = models.ForeignKey(WorkflowComment, on_delete=models.DB_CASCADE, db_column="comment_id", db_index=False,
                                related_name="replies")
    content = models.TextField()
    created_by = models.UUIDField()
    created_at = NaiveDateTimeField(default=utcnow, db_default=Now())
    updated_at = NaiveDateTimeField(default=utcnow, db_default=Now())

    class Meta:
        db_table = "workflow_comment_replies"
        indexes = [index("comment_replies_comment_idx", "comment"), index("comment_replies_created_at_idx", "created_at")]


class WorkflowCommentMention(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    comment = models.ForeignKey(WorkflowComment, on_delete=models.DB_CASCADE, db_column="comment_id", db_index=False,
                                related_name="mentions")
    reply = models.ForeignKey(WorkflowCommentReply, on_delete=models.DB_CASCADE, db_column="reply_id", null=True, db_index=False,
                              related_name="mentions")
    mentioned_user_id = models.UUIDField()

    class Meta:
        db_table = "workflow_comment_mentions"
        indexes = [index("comment_mentions_comment_idx", "comment"), index("comment_mentions_reply_idx", "reply"),
                   index("comment_mentions_user_idx", "mentioned_user_id")]
