"""Running a pipeline [Hợp đồng: run payload {inputs, datasource_type, datasource_info_list, start_node_id,
is_preview, response_mode}, run events, and the published-run answer {batch, dataset, documents}].

- A test run (draft, or a published preview) runs the graph once on the first chosen item; the
  knowledge-index node previews the chunks. Streaming answers the workflow events, blocking the result.
- A published run that is not a preview creates one document per chosen item (indexing_status
  `waiting`) and hands them to the worker (job `priority_rag_pipeline_run_task`), which runs the graph
  once per document; the knowledge-index node writes and indexes the document.
"""

import json
import uuid

from apps.datasets.models import Dataset, Document
from apps.workflows import drafts, execution, runner
from apps.workflows.models import Workflow
from core import storage
from core.errors import ApiError
from core.http import ok

from . import service
from .models import Pipeline


def variables_of(workflow: Workflow) -> list[dict]:
    try:
        return json.loads(workflow.rag_pipeline_variables or "[]") or []
    except ValueError:
        return []


def spec_for(tenant_id, account_id, pipeline: Pipeline, workflow: Workflow, *, inputs: dict, datasource_type: str | None, info: dict,
             start_node_id: str | None, invoke_from: str, triggered_from: str, document_context: dict | None = None) -> runner.RunSpec:
    context = {"datasource_type": datasource_type, "datasource_info": info, "variables": variables_of(workflow), **(document_context or {})}
    return runner.RunSpec(tenant_id=str(tenant_id), app=pipeline, workflow=workflow, inputs=dict(inputs or {}), account_id=str(account_id),
                          user_ref=str(account_id), invoke_from=invoke_from, triggered_from=triggered_from, root_node_id=start_node_id,
                          pipeline=context)


def check_start(workflow: Workflow, start_node_id: str):
    graph = json.loads(workflow.graph or "{}")
    if not any(n.get("id") == start_node_id for n in graph.get("nodes") or []):
        raise ApiError(400, "invalid_param", "Datasource node data not found")


def test_run(tenant_id, account_id, pipeline: Pipeline, workflow: Workflow, payload: dict, *, streaming: bool,
             invoke_from: str = "debugger"):
    infos = payload.get("datasource_info_list") or []
    if payload.get("datasource_type") == "online_drive":  # the chosen item keeps no `type` (zb pipe:draft-run)
        infos = [{k: v for k, v in i.items() if k != "type"} for i in infos]
    dataset = service.dataset_of_pipeline(pipeline)
    context = {"batch": service.new_batch(), "dataset_id": str(dataset.id) if dataset else None, "invoke_from": invoke_from}
    spec = spec_for(tenant_id, account_id, pipeline, workflow, inputs=payload.get("inputs") or {},
                    datasource_type=payload.get("datasource_type"), info=infos[0] if infos else {},
                    start_node_id=payload.get("start_node_id"), invoke_from=invoke_from, triggered_from="rag-pipeline-debugging",
                    document_context=context)
    runner.validate_inputs(spec, json.loads(workflow.graph or "{}"))
    if streaming:
        return execution.stream_in_worker(spec)
    final = runner.run_blocking(runner.RunStream(spec))
    # the blocking answer is the finished run without its creator, files and exception count (za published:preview)
    data = {k: v for k, v in (final.get("data") or {}).items() if k not in ("created_by", "exceptions_count", "files")}
    return ok({"task_id": final.get("task_id"), "workflow_run_id": final.get("workflow_run_id"), "data": data})


def drive_items(tenant_id, user_id, workflow: Workflow, start_node_id: str | None, infos: list[dict]) -> list[dict]:
    """The chosen online-drive items as files: a chosen folder stands for every file under it. The provider
    and its credential are read for this first (zb pipe:documents: two daemon calls before the documents);
    the items keep no `type`."""
    from apps.workflows.runtime.pipeline_nodes import DatasourceNodeData, datasource_item

    from . import datasource_runtime

    graph = json.loads(workflow.graph or "{}")
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == start_node_id), None)
    if node is None:
        return [{k: v for k, v in i.items() if k != "type"} for i in infos]
    data = DatasourceNodeData.model_validate({**(node.get("data") or {}), "type": "datasource"})
    item = datasource_item(tenant_id, data)
    credential_id = next((i.get("credential_id") for i in infos if i.get("credential_id")), None)
    credentials = datasource_runtime._credentials(tenant_id, data, credential_id)
    out: list[dict] = []
    for info in infos:
        if info.get("type") != "folder":
            out.append({k: v for k, v in info.items() if k != "type"})
            continue
        for found in datasource_runtime.browse_all(tenant_id, user_id, data, item, credentials, info.get("bucket"), info.get("id") or ""):
            out.append({"bucket": info.get("bucket"), "credential_id": info.get("credential_id"), "id": found.get("id"),
                        "name": found.get("name")})
    return out


def published_run(tenant_id, account_id, pipeline: Pipeline, payload: dict, *, invoke_from: str = "published", api_request: bool = False):
    from django.http import StreamingHttpResponse  # noqa: F401 - type of the streaming answer

    workflow = Workflow.objects.filter(id=pipeline.workflow_id).first() if pipeline.workflow_id else None
    draft = drafts.get_draft(pipeline)
    if payload.get("is_preview") and draft is not None:
        # a preview runs the draft (za published:preview: the run is of the draft workflow, version "draft")
        return test_run(tenant_id, account_id, pipeline, draft, payload, streaming=payload.get("response_mode") == "streaming",
                        invoke_from=invoke_from)
    if workflow is None:
        if draft is not None:  # the inputs are checked first (za publish:before)
            check = spec_for(tenant_id, account_id, pipeline, draft, inputs=payload.get("inputs") or {},
                             datasource_type=payload.get("datasource_type"), info={}, start_node_id=payload.get("start_node_id"),
                             invoke_from=invoke_from, triggered_from="rag-pipeline-run")
            runner.validate_inputs(check, json.loads(draft.graph or "{}"))
        raise ApiError(400, "invalid_param", "Pipeline is not published")
    dataset = service.dataset_of_pipeline(pipeline)
    if dataset is None:
        raise ApiError(404, "not_found", "Dataset not found.")
    infos = payload.get("datasource_info_list") or []
    spec = spec_for(tenant_id, account_id, pipeline, workflow, inputs=payload.get("inputs") or {},
                    datasource_type=payload.get("datasource_type"), info=infos[0] if infos else {},
                    start_node_id=payload.get("start_node_id"), invoke_from=invoke_from, triggered_from="rag-pipeline-run")
    runner.validate_inputs(spec, json.loads(workflow.graph or "{}"))
    if payload.get("datasource_type") == "online_drive":
        infos = drive_items(tenant_id, account_id, workflow, payload.get("start_node_id"), infos)
    batch = service.new_batch()
    documents = service.create_documents(dataset, pipeline, account_id, payload.get("datasource_type"), infos,
                                         payload.get("start_node_id"), payload.get("inputs") or {}, batch, api_request=api_request)
    dispatch(tenant_id, account_id, pipeline, workflow, dataset, documents, payload, batch, invoke_from)
    return ok({"batch": batch, "dataset": service.dataset_brief(dataset), "documents": [service.document_brief(d) for d in documents]})


def dispatch(tenant_id, account_id, pipeline, workflow, dataset, documents, payload, batch, invoke_from):
    """The run entities of a batch are kept in a file the job reads (the job takes the file id)."""
    from .tasks import priority_rag_pipeline_run_task

    entities = [{"pipeline_id": str(pipeline.id), "workflow_id": str(workflow.id), "dataset_id": str(dataset.id),
                 "document_id": str(d.id), "original_document_id": None, "batch": batch, "account_id": str(account_id),
                 "tenant_id": str(tenant_id), "invoke_from": invoke_from, "datasource_type": payload.get("datasource_type"),
                 "datasource_info": json.loads(d.data_source_info or "{}"), "start_node_id": payload.get("start_node_id"),
                 "inputs": payload.get("inputs") or {}} for d in documents]
    file_id = str(uuid.uuid4())
    storage.save(f"rag_pipeline/{tenant_id}/{file_id}.json", json.dumps(entities, ensure_ascii=False).encode())
    priority_rag_pipeline_run_task.delay(file_id, str(tenant_id))


def run_entities(file_id: str, tenant_id: str):
    key = f"rag_pipeline/{tenant_id}/{file_id}.json"
    entities = json.loads(storage.load(key))
    storage.delete(key)
    for entity in entities:
        run_document(entity)


def run_document(entity: dict):
    pipeline = Pipeline.objects.get(id=entity["pipeline_id"])
    workflow = Workflow.objects.get(id=entity["workflow_id"])
    document = Document.objects.filter(id=entity["document_id"]).first()
    if document is None:
        return
    context = {"document_id": entity["document_id"], "original_document_id": entity.get("original_document_id"), "batch": entity["batch"],
               "dataset_id": entity["dataset_id"]}
    spec = spec_for(entity["tenant_id"], entity["account_id"], pipeline, workflow, inputs=entity.get("inputs") or {},
                    datasource_type=entity["datasource_type"], info=entity.get("datasource_info") or {},
                    start_node_id=entity["start_node_id"], invoke_from=entity.get("invoke_from") or "published",
                    triggered_from="rag-pipeline-run", document_context=context)
    stream = runner.RunStream(spec)
    for _payload in stream.events():
        pass
    if stream.status != "succeeded":
        Document.objects.filter(id=document.id).update(indexing_status="error", error=stream.error)
    _ = Dataset


__all__ = ["test_run", "published_run", "run_entities", "check_start", "variables_of", "spec_for"]
