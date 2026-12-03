"""Jobs of the cloud and enterprise services that the Community edition runs as no-ops [Hợp đồng: task names of Dify
1.20.0, flow zy]."""

from celery import shared_task
from pydantic import BaseModel


@shared_task(name="tasks.refresh_billing_vector_space_task.refresh_billing_vector_space_task")
def refresh_billing_vector_space_task(tenant_id):
    """The billing service's count of a workspace's vector space: billing is off in the Community edition, so nothing
    is counted or sent."""
    return None


@shared_task(name="tasks.enterprise_telemetry_task.process_enterprise_telemetry")
def process_enterprise_telemetry(envelope_json):
    """Enterprise telemetry: only the enterprise edition sends it (measured on Dify: any envelope, even one that is no
    JSON, is accepted and dropped; no envelope at all fails the task)."""
    return None


class EvaluationRunData(BaseModel):
    """The payload of run_evaluation [Hợp đồng: measured on Dify - these seven fields are required, input_list must be a
    list, other keys are allowed]."""

    evaluation_run_id: str
    tenant_id: str
    target_type: str
    target_id: str
    evaluation_model_provider: str
    evaluation_model: str
    input_list: list


@shared_task(name="tasks.evaluation_task.run_evaluation")
def run_evaluation(run_data_dict):
    """Run an evaluation. The Community edition has no route that creates an evaluation run (the evaluation console
    answers 404), so a payload names a run only when one was put in the table by hand. Measured on Dify: a payload that
    fails validation fails the task; a run that does not exist is ignored. Running the target and judging its answers is
    the enterprise evaluation engine, which this edition does not build."""
    import uuid

    from .models import EvaluationRun

    data = EvaluationRunData.model_validate(run_data_dict)
    try:
        run_id, tenant_id = uuid.UUID(data.evaluation_run_id), uuid.UUID(data.tenant_id)
    except ValueError:
        return None
    if not EvaluationRun.objects.filter(id=run_id, tenant_id=tenant_id).exists():
        return None
    raise NotImplementedError("the evaluation engine is an enterprise feature that this edition does not build")


def _archive_storage() -> bool:
    from django.conf import settings

    if not settings.ARCHIVE_STORAGE_ENABLED:
        return False  # measured on Dify with the default configuration: bundles and downloads stay as they are
    raise NotImplementedError("workflow run archive storage is an enterprise feature that this edition does not build")


@shared_task(name="tasks.workflow_run_archive_deletion_tasks.delete_workflow_run_archive_task")
def delete_workflow_run_archive_task(tenant_id, year, month):
    """Delete a month of archived workflow runs from the archive storage (the archive console answers 404 here)."""
    _archive_storage()
    return None


@shared_task(name="tasks.workflow_run_archive_download_tasks.prepare_workflow_run_archive_download_task")
def prepare_workflow_run_archive_download_task(tenant_id, download_id):
    """Prepare the download of archived workflow runs (the archive console answers 404 here)."""
    _archive_storage()
    return None


EVALUATION_TARGET_TYPES = ("apps", "snippets", "knowledge_base")


@shared_task(name="tasks.evaluation_task.reconcile_stale_evaluation_runs")
def reconcile_stale_evaluation_runs():
    """A running evaluation whose heartbeat is older than EVALUATION_RUN_LEASE_TIMEOUT seconds has lost its worker: it
    is marked failed [Hợp đồng: measured on Dify with seeded runs - only "running" runs past the lease change (a run
    without a heartbeat stays); the run turns failed with the lease message and a completion time, its heartbeat and
    execution token are cleared, its counters and Celery task id stay; a stale run whose target type is not one of
    apps, snippets, knowledge_base fails the whole job and nothing changes]."""
    from datetime import timedelta

    from django.conf import settings

    from core.timefmt import utcnow

    from .models import EvaluationRun

    now = utcnow()
    cutoff = now - timedelta(seconds=settings.EVALUATION_RUN_LEASE_TIMEOUT)
    stale = list(EvaluationRun.objects.filter(status="running", heartbeat_at__lt=cutoff).order_by("created_at", "id"))
    for run in stale:
        if run.target_type not in EVALUATION_TARGET_TYPES:
            raise ValueError(f"'{run.target_type}' is not a valid EvaluationTargetType")
    return EvaluationRun.objects.filter(id__in=[run.id for run in stale]).update(
        status="failed", error="Evaluation run heartbeat lease expired.", completed_at=now, updated_at=now, heartbeat_at=None,
        execution_token=None)
