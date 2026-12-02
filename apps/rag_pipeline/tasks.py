"""Jobs of RAG pipelines [Hợp đồng: Celery task names and arguments of Dify 1.20.0].

Both take the id of the file holding a batch's run entities and the workspace id; the Community
edition dispatches the priority one.
"""

from celery import shared_task

from . import runs


@shared_task(name="tasks.rag_pipeline.priority_rag_pipeline_run_task.priority_rag_pipeline_run_task")
def priority_rag_pipeline_run_task(rag_pipeline_invoke_entities_file_id: str, tenant_id: str):
    runs.run_entities(rag_pipeline_invoke_entities_file_id, tenant_id)


@shared_task(name="tasks.rag_pipeline.rag_pipeline_run_task.rag_pipeline_run_task")
def rag_pipeline_run_task(rag_pipeline_invoke_entities_file_id: str, tenant_id: str):
    runs.run_entities(rag_pipeline_invoke_entities_file_id, tenant_id)
