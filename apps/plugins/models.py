"""Workspace plugin settings kept by the backend (installations themselves live in the plugin daemon)."""

from django.db import models

from core.dbfields import PlainJSONField, index, stamp, unique, uuid_pk, varchar


class InstallPermission(models.TextChoices):
    EVERYONE = "everyone"
    ADMINS = "admins"
    NOBODY = "noone"


class PluginPermission(models.Model):
    """Who may install and who may debug plugins in a workspace (one row per workspace)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    install_permission = varchar(16, default=InstallPermission.EVERYONE.value)
    debug_permission = varchar(16, default=InstallPermission.NOBODY.value)

    class Meta:
        db_table = "account_plugin_permissions"
        constraints = [unique("unique_tenant_plugin", "tenant_id")]


class AutoUpgradeStrategy(models.Model):
    """Automatic plugin upgrades of a workspace, per plugin category."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    strategy_setting = varchar(16, default="fix_only")
    upgrade_time_of_day = models.IntegerField()
    upgrade_mode = varchar(16, default="exclude")
    exclude_plugins = PlainJSONField()
    include_plugins = PlainJSONField()
    created_at = stamp(precision=6)
    updated_at = stamp(precision=6)
    category = varchar(32, default="tool")

    class Meta:
        db_table = "tenant_plugin_auto_upgrade_strategies"
        indexes = [index("idx_tenant_plugin_auto_upgrade_strategy_time", "upgrade_time_of_day")]
        constraints = [unique("unique_tenant_plugin_auto_upgrade_strategy", "tenant_id", "category")]
