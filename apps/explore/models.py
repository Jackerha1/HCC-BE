"""Tables of the Explore page: recommended apps, banners and trial apps. Tables, columns, defaults and index names
follow parity/schema/dify-1.20.0.sql (installed apps live with the apps, apps.applications.InstalledApp)."""

import uuid

from django.db import models

from core.dbfields import PlainJSONField, flag, index, stamp, unique, uuid_pk, varchar


class RecommendedApp(models.Model):
    """An app of the recommended list in `database` template mode."""

    id = uuid_pk()
    app_id = models.UUIDField()
    description = PlainJSONField()
    copyright = varchar()
    privacy_policy = varchar()
    category = varchar()
    position = models.IntegerField()
    is_listed = models.BooleanField()
    install_count = models.IntegerField()
    created_at = stamp()
    updated_at = stamp()
    language = varchar(default="en-US")
    custom_disclaimer = models.TextField()
    categories = PlainJSONField(null=True)
    is_learn_dify = flag(False)
    is_cloud_only = flag(False)

    class Meta:
        db_table = "recommended_apps"
        indexes = [index("recommended_app_app_id_idx", "app_id"), index("recommended_app_is_listed_idx", "is_listed", "language")]


class ExploreBanner(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    content = PlainJSONField()
    link = varchar()
    sort = models.IntegerField()
    status = varchar(default="enabled")
    created_at = stamp(6)
    language = varchar(default="en-US")

    class Meta:
        db_table = "exporle_banners"


class TrialApp(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    app_id = models.UUIDField()
    tenant_id = models.UUIDField()
    created_at = stamp(6)
    trial_limit = models.IntegerField()

    class Meta:
        db_table = "trial_apps"
        indexes = [index("trial_app_app_id_idx", "app_id"), index("trial_app_tenant_id_idx", "tenant_id")]
        constraints = [unique("unique_trail_app_id", "app_id")]


class AccountTrialAppRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    account_id = models.UUIDField()
    app_id = models.UUIDField()
    count = models.IntegerField()
    created_at = stamp(6)

    class Meta:
        db_table = "account_trial_app_records"
        indexes = [index("account_trial_app_record_account_id_idx", "account_id"), index("account_trial_app_record_app_id_idx", "app_id")]
        constraints = [unique("unique_account_trial_app_record", "account_id", "app_id")]
