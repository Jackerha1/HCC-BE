"""Jobs of agent apps."""

from celery import shared_task


@shared_task(name="tasks.collect_agent_resources_task.collect_agent_resources")
def collect_agent_resources(tenant_id: str, agent_id: str):
    """Retire the bindings of a deleted agent (their workspaces are destroyed) and delete its home snapshots."""
    from . import backend_client

    backend_client.collect_resources(tenant_id, agent_id)
