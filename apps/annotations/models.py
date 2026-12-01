"""Annotations of an app: curated question/answer pairs, the reply setting that answers a matching
question from them, and the history of those replies. Tables follow parity/schema/dify-1.20.0.sql."""

from django.db import models

from core.dbfields import Zero, index, stamp, uuid_pk


class MessageAnnotation(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    conversation_id = models.UUIDField(null=True)
    message_id = models.UUIDField(null=True)
    content = models.TextField()
    account_id = models.UUIDField()
    created_at = stamp()
    updated_at = stamp()
    question = models.TextField()
    hit_count = models.IntegerField(default=0, db_default=0)

    class Meta:
        db_table = "message_annotations"
        indexes = [index("message_annotation_app_idx", "app_id"), index("message_annotation_conversation_idx", "conversation_id"),
                   index("message_annotation_message_idx", "message_id")]


class AppAnnotationSetting(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    score_threshold = models.FloatField(default=0, db_default=Zero())
    collection_binding_id = models.UUIDField()
    created_user_id = models.UUIDField()
    created_at = stamp()
    updated_user_id = models.UUIDField()
    updated_at = stamp()

    class Meta:
        db_table = "app_annotation_settings"
        indexes = [index("app_annotation_settings_app_idx", "app_id")]


class AppAnnotationHitHistory(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    annotation_id = models.UUIDField()
    source = models.TextField()
    question = models.TextField()
    account_id = models.UUIDField()
    created_at = stamp()
    score = models.FloatField(default=0, db_default=Zero())
    message_id = models.UUIDField()
    annotation_question = models.TextField()
    annotation_content = models.TextField()

    class Meta:
        db_table = "app_annotation_hit_histories"
        indexes = [index("app_annotation_hit_histories_account_idx", "account_id"),
                   index("app_annotation_hit_histories_annotation_idx", "annotation_id"),
                   index("app_annotation_hit_histories_app_idx", "app_id"),
                   index("app_annotation_hit_histories_message_idx", "message_id")]
