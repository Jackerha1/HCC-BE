"""Jobs of agent apps [Hợp đồng: task names of Dify 1.20.0, effects measured in flow zg]."""

from celery import shared_task
from django.conf import settings


@shared_task(name="tasks.collect_agent_resources_task.collect_agent_resources")
def collect_agent_resources(tenant_id: str, agent_id: str, bindings: list | None = None):
    """Destroy the agent backend resources an agent no longer uses (see backend_client.collect_resources)."""
    from . import backend_client

    backend_client.collect_resources(tenant_id, agent_id, bindings)


@shared_task(name="schedule.collect_agent_sandbox_usage.collect_agent_sandbox_usage")
def collect_agent_sandbox_usage():
    """Sandbox metering of a hosted sandbox provider (AGENT_SANDBOX_METERING_*). Off by default, as in Dify: then it
    does nothing. HCC-BE runs agents in its local sandbox only, which has no provider usage to collect."""
    if not settings.AGENT_SANDBOX_METERING_ENABLED:
        return
