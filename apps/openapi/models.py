"""Tokens of the CLI API (OAuth device flow) and the OAuth provider apps of the console's "sign in with" flow. Tables,
columns, defaults and index names follow parity/schema/dify-1.20.0.sql."""

from django.db import models
from django.db.models import Q

from core.dbfields import NaiveDateTimeField, Now, Now0, PlainJSONField, UuidV7, flag, index, varchar
from core.ids import uuid7
from core.timefmt import utcnow_seconds


class OAuthAccessToken(models.Model):
    """A bearer token of the CLI (dfoa_...): only its hash is kept; revoked_at ends it."""

    id = models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    subject_email = varchar()
    subject_issuer = varchar(null=True)
    account_id = models.UUIDField(null=True)
    client_id = varchar(64)
    device_label = varchar()
    prefix = varchar(8)
    token_hash = varchar(64, null=True)
    # timestamp with time zone (Django's default type), written as UTC like the backend's other times
    created_at = models.DateTimeField(db_default=Now())
    last_used_at = models.DateTimeField(null=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "oauth_access_tokens"
        indexes = [
            # the condition's order as Dify writes it (Q(**kwargs) would sort the keys)
            models.Index(fields=["account_id"], name="idx_oauth_account",
                         condition=Q(revoked_at__isnull=True) & Q(account_id__isnull=False)),
            models.Index(fields=["subject_email", "client_id"], name="idx_oauth_client", condition=Q(revoked_at__isnull=True)),
            models.Index(fields=["subject_email"], name="idx_oauth_subject_email", condition=Q(revoked_at__isnull=True)),
            models.Index(fields=["token_hash"], name="idx_oauth_token_hash", condition=Q(revoked_at__isnull=True)),
        ]
        constraints = [models.UniqueConstraint(fields=["subject_email", "subject_issuer", "client_id", "device_label"],
                                               name="uq_oauth_active_per_device", condition=Q(revoked_at__isnull=True)),
                       # a unique constraint, not unique=True: Django would add a varchar_pattern_ops index Dify has not
                       models.UniqueConstraint(fields=["token_hash"], name="oauth_access_tokens_token_hash_key")]


class OAuthProviderApp(models.Model):
    """A client app of the console's OAuth provider; the Community edition has no route that adds one."""

    id = models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())
    app_icon = varchar()
    app_label = PlainJSONField(default=dict, db_default=models.Value("{}"))
    client_id = varchar()
    client_secret = varchar()
    redirect_uris = PlainJSONField(default=list, db_default=models.Value("[]"))
    scope = varchar(default="read:name read:email read:avatar read:interface_language read:timezone")
    created_at = NaiveDateTimeField(default=utcnow_seconds, db_default=Now0())
    auto_authorize = flag(False)

    class Meta:
        db_table = "oauth_provider_apps"
        indexes = [index("oauth_provider_app_client_id_idx", "client_id")]
