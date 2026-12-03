"""Where a run's rows are written [Hợp đồng: the *_REPOSITORY settings Dify 1.20.0 accepts, flow zx].

With the default SQL repositories a run writes its WorkflowRun and WorkflowNodeExecution rows itself. With Dify's
Celery repositories (CORE_WORKFLOW_EXECUTION_REPOSITORY / CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY set to the Celery
classes) each write goes to a Celery task under Dify's task name, which upserts the row in the worker; the run's own
stream is unchanged.
"""

import datetime
import uuid
from decimal import Decimal

from celery import shared_task
from django.conf import settings

CELERY_RUNS = "core.repositories.celery_workflow_execution_repository.CeleryWorkflowExecutionRepository"
CELERY_NODES = "core.repositories.celery_workflow_node_execution_repository.CeleryWorkflowNodeExecutionRepository"


def celery_runs() -> bool:
    return settings.CORE_WORKFLOW_EXECUTION_REPOSITORY == CELERY_RUNS


def celery_nodes() -> bool:
    return settings.CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY == CELERY_NODES


def _plain(value):
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    return value


def fields(row) -> dict:
    return {f.attname: _plain(getattr(row, f.attname)) for f in row._meta.concrete_fields}


def _upsert(model, data: dict):
    values = {}
    for f in model._meta.concrete_fields:
        if f.attname not in data:
            continue
        value = data[f.attname]
        if value is not None and f.get_internal_type() == "DateTimeField" and isinstance(value, str):
            value = datetime.datetime.fromisoformat(value)
        values[f.attname] = value
    row_id = values.pop("id")
    existing = model.objects.filter(id=row_id).first()
    # a write that arrives after the row was finished must not set it back to running
    if existing is not None and getattr(existing, "status", None) not in (None, "running") and values.get("status") == "running":
        return
    model.objects.update_or_create(id=row_id, defaults=values)


def save_run(run, **kwargs):
    if celery_runs():
        save_workflow_execution_task.delay(fields(run))
    else:
        run.save(**kwargs)


def save_node(row, **kwargs):
    if celery_nodes():
        data = fields(row)
        if data.get("process_data") in (None, "null"):  # the Celery repository writes an empty object (zx: process_data {})
            data["process_data"] = "{}"
        save_workflow_node_execution_task.delay(data)
    else:
        row.save(**kwargs)


@shared_task(name="tasks.workflow_execution_tasks.save_workflow_execution_task")
def save_workflow_execution_task(execution_data: dict, *args, **kwargs):
    from .models import WorkflowRun

    _upsert(WorkflowRun, execution_data)


@shared_task(name="tasks.workflow_node_execution_tasks.save_workflow_node_execution_task")
def save_workflow_node_execution_task(execution_data: dict, *args, **kwargs):
    from .models import WorkflowNodeExecution

    _upsert(WorkflowNodeExecution, execution_data)


@shared_task(name="tasks.workflow_node_execution_tasks.save_workflow_node_executions_task")
def save_workflow_node_executions_task(executions: list, *args, **kwargs):
    from .models import WorkflowNodeExecution

    for data in executions or []:
        _upsert(WorkflowNodeExecution, data)


@shared_task(name="tasks.workflow_draft_var_tasks.save_workflow_execution_task")
def delete_draft_variable_files_task(deletions: list, *args, **kwargs):
    """Removes the stored files of offloaded draft variable values that were deleted (Dify's task name for it)."""
    from core import storage

    for item in deletions or []:
        key = (item or {}).get("storage_key") if isinstance(item, dict) else None
        if key:
            storage.delete(key)
