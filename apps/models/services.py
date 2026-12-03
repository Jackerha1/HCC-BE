"""Model provider services shared by the console routes, the inner API and the model runtime."""

from core import kv

PROVIDERS_GENERATION = "plugin_model_providers_generation:tenant_id:{tenant_id}"


def providers_generation(tenant_id: str) -> int:
    value = kv.client().get(kv.key(PROVIDERS_GENERATION.format(tenant_id=tenant_id)))
    return int(value) if value else 0


def bump_providers_generation(tenant_id: str) -> None:
    """Invalidate the cached provider list of a workspace (a plugin was installed or removed)."""
    kv.client().incr(kv.key(PROVIDERS_GENERATION.format(tenant_id=tenant_id)))


def forget_plugin(tenant_id: str, plugin_id: str) -> None:
    """After a plugin is uninstalled [Hợp đồng: measured on Dify] its providers lose their provider-level credentials
    (the provider row stays, without a current credential); custom models and their credentials stay."""
    from django.db import transaction

    from .models import Provider, ProviderCredential

    prefix = f"{plugin_id}/"
    with transaction.atomic():
        ProviderCredential.objects.filter(tenant_id=tenant_id, provider_name__startswith=prefix).delete()
        Provider.objects.filter(tenant_id=tenant_id, provider_name__startswith=prefix).update(credential_id=None)
    bump_providers_generation(tenant_id)
