from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured

# Where runs and node executions are kept: HCC-BE keeps them in the database only (Dify's defaults).
DEFAULT_STORAGE = {
    "WORKFLOW_NODE_EXECUTION_STORAGE": ("rdbms",),
    "CORE_WORKFLOW_EXECUTION_REPOSITORY": (
        "core.repositories.sqlalchemy_workflow_execution_repository.SQLAlchemyWorkflowExecutionRepository",
    ),
    "CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY": (
        "core.repositories.sqlalchemy_workflow_node_execution_repository.SQLAlchemyWorkflowNodeExecutionRepository",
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

        check_storage_settings(settings)
