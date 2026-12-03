from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured

# Where runs and node executions are kept: in the database, written by the run (Dify's defaults) or by Celery tasks
# (Dify's Celery repositories, apps.workflows.storage).
DEFAULT_STORAGE = {
    "WORKFLOW_NODE_EXECUTION_STORAGE": ("rdbms",),
    "CORE_WORKFLOW_EXECUTION_REPOSITORY": (
        "core.repositories.sqlalchemy_workflow_execution_repository.SQLAlchemyWorkflowExecutionRepository",
        "core.repositories.celery_workflow_execution_repository.CeleryWorkflowExecutionRepository",
    ),
    "CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY": (
        "core.repositories.sqlalchemy_workflow_node_execution_repository.SQLAlchemyWorkflowNodeExecutionRepository",
        "core.repositories.celery_workflow_node_execution_repository.CeleryWorkflowNodeExecutionRepository",
    ),
    "API_WORKFLOW_NODE_EXECUTION_REPOSITORY": (
        "repositories.sqlalchemy_api_workflow_node_execution_repository.DifyAPISQLAlchemyWorkflowNodeExecutionRepository",
    ),
    "API_WORKFLOW_RUN_REPOSITORY": ("repositories.sqlalchemy_api_workflow_run_repository.DifyAPISQLAlchemyWorkflowRunRepository",),
}


def check_storage_settings(values) -> None:
    for name, allowed in DEFAULT_STORAGE.items():
        value = getattr(values, name, None)
        if value not in allowed:
            raise ImproperlyConfigured(f"{name}={value!r} is not supported: workflow runs are kept in the database ({allowed[0]}).")


class WorkflowsConfig(AppConfig):
    name = "apps.workflows"
    label = "workflows"

    def ready(self):
        from django.conf import settings

        from . import storage  # noqa: F401 - registers the storage tasks

        check_storage_settings(settings)
