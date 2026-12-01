"""Background jobs of workflows (Celery). Task names are Dify's.

Workflow log cleanup (WORKFLOW_LOG_CLEANUP_ENABLED, off by default as in Dify): runs older than
WORKFLOW_LOG_RETENTION_DAYS are removed with everything kept for them (node executions and their
offloaded values, app logs, pauses), WORKFLOW_LOG_CLEANUP_BATCH_SIZE runs at a time.
"clean_workflow_runlogs_precise" keeps to WORKFLOW_LOG_CLEANUP_SPECIFIC_WORKFLOW_IDS when that list
is set; "clean_workflow_runs_task" cleans every workflow.
"""

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction

from core.timefmt import utcnow

from .models import WorkflowAppLog, WorkflowNodeExecution, WorkflowNodeExecutionOffload, WorkflowPause, WorkflowPauseReason, WorkflowRun

logger = logging.getLogger(__name__)


def specific_workflow_ids() -> list[str]:
    return [w.strip() for w in (settings.WORKFLOW_LOG_CLEANUP_SPECIFIC_WORKFLOW_IDS or "").split(",") if w.strip()]


def delete_runs(run_ids: list) -> int:
    """Remove workflow runs and what belongs to them; answers how many runs went."""
    if not run_ids:
        return 0
    with transaction.atomic():
        executions = list(WorkflowNodeExecution.objects.filter(workflow_run_id__in=run_ids).values_list("id", flat=True))
        WorkflowNodeExecutionOffload.objects.filter(node_execution_id__in=executions).delete()
        WorkflowNodeExecution.objects.filter(id__in=executions).delete()
        pauses = list(WorkflowPause.objects.filter(workflow_run_id__in=run_ids).values_list("id", flat=True))
        WorkflowPauseReason.objects.filter(pause_id__in=pauses).delete()
        WorkflowPause.objects.filter(id__in=pauses).delete()
        WorkflowAppLog.objects.filter(workflow_run_id__in=run_ids).delete()
        count, _ = WorkflowRun.objects.filter(id__in=run_ids).delete()
    return count


def clean_expired_runs(workflow_ids: list[str] | None = None) -> int:
    """Delete, batch by batch, the runs created before the retention window."""
    cutoff = utcnow() - timedelta(days=settings.WORKFLOW_LOG_RETENTION_DAYS)
    batch = max(1, settings.WORKFLOW_LOG_CLEANUP_BATCH_SIZE)
    total = 0
    while True:
        rows = WorkflowRun.objects.filter(created_at__lt=cutoff)
        if workflow_ids:
            rows = rows.filter(workflow_id__in=workflow_ids)
        ids = list(rows.order_by("created_at").values_list("id", flat=True)[:batch])
        if not ids:
            return total
        total += delete_runs(ids)


@shared_task(name="schedule.clean_workflow_runlogs_precise.clean_workflow_runlogs_precise")
def clean_workflow_runlogs_precise():
    if not settings.WORKFLOW_LOG_CLEANUP_ENABLED:
        return 0
    removed = clean_expired_runs(specific_workflow_ids() or None)
    logger.info("workflow log cleanup removed %s runs", removed)
    return removed


@shared_task(name="schedule.clean_workflow_runs_task.clean_workflow_runs_task")
def clean_workflow_runs_task():
    if not settings.WORKFLOW_LOG_CLEANUP_ENABLED:
        return 0
    return clean_expired_runs(None)


from .execution import workflow_based_app_execution_task  # noqa: E402,F401 - streaming runs (see execution.py)
