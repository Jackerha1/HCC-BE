"""Model provider configuration of a workspace: credentials, custom models, defaults, load balancing.

Provider and model schemas come from the plugins (through the plugin daemon); these tables only
hold what a workspace configured. Credentials are stored encrypted with the workspace key
(core/encryption.py).
"""

from django.db import models

from core.dbfields import NaiveDateTimeField, UuidV7, flag, index, stamp, unique, uuid_pk, varchar
from core.ids import uuid7


def uuid7_pk() -> models.UUIDField:
    return models.UUIDField(primary_key=True, default=uuid7, db_default=UuidV7())


class Provider(models.Model):
    """A provider the workspace configured (custom credentials) or a hosted quota record."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    provider_type = varchar(40, default="custom")
    is_valid = flag(False)
    last_used = NaiveDateTimeField(null=True)
    quota_type = varchar(40, null=True, default="")
    quota_limit = models.BigIntegerField(null=True)
    quota_used = models.BigIntegerField(null=True)
    created_at = stamp()
    updated_at = stamp()
    credential_id = models.UUIDField(null=True)

    class Meta:
        db_table = "providers"
        indexes = [index("provider_tenant_id_provider_idx", "tenant_id", "provider_name")]
        constraints = [unique("unique_provider_name_type_quota", "tenant_id", "provider_name", "provider_type", "quota_type")]


class ProviderModel(models.Model):
    """A custom model added to a provider, pointing at its active model credential."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    model_name = varchar()
    model_type = varchar(40)
    is_valid = flag(False)
    created_at = stamp()
    updated_at = stamp()
    credential_id = models.UUIDField(null=True)

    class Meta:
        db_table = "provider_models"
        indexes = [index("provider_model_tenant_id_provider_idx", "tenant_id", "provider_name")]
        constraints = [unique("unique_provider_model_name", "tenant_id", "provider_name", "model_name", "model_type")]


class ProviderCredential(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    credential_name = varchar()
    encrypted_config = models.TextField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    user_id = models.UUIDField(null=True)
    visibility = varchar(40, default="all_team_members")

    class Meta:
        db_table = "provider_credentials"
        indexes = [index("provider_credential_tenant_provider_idx", "tenant_id", "provider_name")]


class ProviderModelCredential(models.Model):
    id = uuid7_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    model_name = varchar()
    model_type = varchar(40)
    credential_name = varchar()
    encrypted_config = models.TextField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "provider_model_credentials"
        indexes = [index("provider_model_credential_tenant_provider_model_idx", "tenant_id", "provider_name", "model_name", "model_type")]


class ProviderModelSetting(models.Model):
    """Enabled flag and load balancing switch of one model."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    model_name = varchar()
    model_type = varchar(40)
    enabled = flag(True)
    load_balancing_enabled = flag(False)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "provider_model_settings"
        indexes = [index("provider_model_setting_tenant_provider_model_idx", "tenant_id", "provider_name", "model_type")]


class LoadBalancingModelConfig(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    model_name = varchar()
    model_type = varchar(40)
    name = varchar()
    encrypted_config = models.TextField(null=True)
    enabled = flag(True)
    created_at = stamp()
    updated_at = stamp()
    credential_id = models.UUIDField(null=True)
    credential_source_type = varchar(40, null=True)

    class Meta:
        db_table = "load_balancing_model_configs"
        indexes = [index("load_balancing_model_config_tenant_provider_model_idx", "tenant_id", "provider_name", "model_type")]


class TenantDefaultModel(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    model_name = varchar()
    model_type = varchar(40)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "tenant_default_models"
        indexes = [index("tenant_default_model_tenant_id_provider_type_idx", "tenant_id", "provider_name", "model_type")]
        constraints = [unique("unique_tenant_default_model_type", "tenant_id", "model_type")]


class TenantPreferredModelProvider(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    preferred_provider_type = varchar(40)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "tenant_preferred_model_providers"
        indexes = [index("tenant_preferred_model_provider_tenant_provider_idx", "tenant_id", "provider_name")]


class ProviderOrder(models.Model):
    """Paid quota orders of hosted providers (cloud billing; kept for schema parity)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    provider_name = varchar()
    account_id = models.UUIDField()
    payment_product_id = varchar(191)
    payment_id = varchar(191, null=True)
    transaction_id = varchar(191, null=True)
    quantity = models.IntegerField(default=1, db_default=1)
    currency = varchar(40, null=True)
    total_amount = models.IntegerField(null=True)
    payment_status = varchar(40, default="wait_pay")
    paid_at = NaiveDateTimeField(null=True)
    pay_failed_at = NaiveDateTimeField(null=True)
    refunded_at = NaiveDateTimeField(null=True)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "provider_orders"
        indexes = [index("provider_order_tenant_provider_idx", "tenant_id", "provider_name")]


class TenantCreditPool(models.Model):
    """Hosted model credits of a workspace (cloud billing; kept for schema parity)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    pool_type = varchar(40, default="trial")
    quota_limit = models.BigIntegerField()
    quota_used = models.BigIntegerField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)

    class Meta:
        db_table = "tenant_credit_pools"
        indexes = [index("tenant_credit_pool_pool_type_idx", "pool_type"), index("tenant_credit_pool_tenant_id_idx", "tenant_id")]
