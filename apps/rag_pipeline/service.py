"""Knowledge bases built by RAG pipelines [Hợp đồng: DSL 0.1.0 of kind `rag_pipeline`, import statuses,
console answers of Dify 1.20.0].

- A pipeline knowledge base is a dataset with runtime_mode `rag_pipeline` and a pipeline row; the
  pipeline's workflows (type `rag-pipeline`) hold the draft and the published versions.
- The knowledge-index node of a pipeline decides the dataset's chunk structure, indexing technique,
  embedding model and retrieval settings (on import and on publish).
"""

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import yaml
from django.db import transaction

from apps.datasets.models import Dataset, Document, DocumentPipelineExecutionLog
from apps.workflows import drafts
from apps.workflows.models import Workflow
from core import kv
from core.errors import ApiError, not_found
from core.timefmt import utcnow_seconds

from .models import Pipeline

DSL_VERSION = "0.1.0"
DEFAULT_ICON = {"icon": "📙", "icon_background": "#FFF4ED", "icon_type": "emoji", "icon_url": None}
IMPORT_TTL = 600
VARIABLE_DEFAULTS: dict[str, Any] = {"allowed_file_extensions": [], "allowed_file_types": None, "allowed_file_upload_methods": [],
                                     "default_value": None,
                     "label": "", "max_length": None, "options": [], "placeholder": None, "required": True, "tooltips": None, "unit": None}


# ------------------------------------------------------------------ helpers


def incremental_name(tenant_id, base: str) -> str:
    """Dify names a new pipeline knowledge base "<base> <n>", n one past the highest taken."""
    pattern = re.compile(rf"^{re.escape(base)} (\d+)$")
    taken = [int(m.group(1)) for name in Dataset.objects.filter(tenant_id=tenant_id).values_list("name", flat=True)
             if (m := pattern.match(name or ""))]
    return f"{base} {max(taken, default=0) + 1}"


VARIABLE_KEYS = ("belong_to_node_id", "type", "label", "variable", "max_length", "default_value", "placeholder", "unit", "required",
                 "tooltips", "options", "allowed_file_types", "allowed_file_extensions", "allowed_file_upload_methods")


def normalized_variables(items) -> list[dict]:
    """Pipeline input fields as Dify keeps them: its fields only, file lists as [] when null."""
    out = []
    for item in items or []:
        entry = {**VARIABLE_DEFAULTS, **{k: v for k, v in item.items() if k in VARIABLE_KEYS}}
        entry["allowed_file_extensions"] = entry.get("allowed_file_extensions") or []
        entry["allowed_file_upload_methods"] = entry.get("allowed_file_upload_methods") or []
        entry["options"] = entry.get("options") or []
        out.append(entry)
    return out


def pipeline_of(tenant_id, pipeline_id) -> Pipeline:
    try:
        row = Pipeline.objects.filter(id=pipeline_id, tenant_id=tenant_id).first()
    except Exception:  # noqa: BLE001 - not a uuid
        row = None
    if row is None:
        raise ApiError(404, "pipeline_not_found", "Pipeline not found.")
    return row


def dataset_of_pipeline(pipeline: Pipeline) -> Dataset | None:
    return Dataset.objects.filter(pipeline_id=pipeline.id).first()


def knowledge_node(graph: dict) -> dict | None:
    return next(((n.get("data") or {}) for n in graph.get("nodes") or [] if (n.get("data") or {}).get("type") == "knowledge-index"), None)


def apply_knowledge_settings(dataset: Dataset, graph: dict):
    """The dataset takes the chunk structure, indexing technique and models of the knowledge-index node."""
    node = knowledge_node(graph)
    if not node:
        return
    dataset.chunk_structure = node.get("chunk_structure") or dataset.chunk_structure
    dataset.indexing_technique = node.get("indexing_technique") or dataset.indexing_technique
    if dataset.indexing_technique == "high_quality":
        dataset.embedding_model = node.get("embedding_model")
        dataset.embedding_model_provider = node.get("embedding_model_provider")
    else:
        dataset.embedding_model = dataset.embedding_model_provider = None
    if node.get("retrieval_model") is not None:
        model = dict(node["retrieval_model"])
        for key in ("reranking_enable", "reranking_mode", "reranking_model", "weights", "score_threshold", "score_threshold_enabled"):
            model.setdefault(key, None)
        if model.get("score_threshold") is not None:
            model["score_threshold"] = float(model["score_threshold"])
        dataset.retrieval_model = model
    dataset.keyword_number = node.get("keyword_number") or dataset.keyword_number


def ensure_index_binding(dataset: Dataset, record_index_struct: bool = True):
    """A high-quality dataset gets its vector collection binding and the name of its Weaviate class."""
    from apps.datasets.services import collection_binding
    from apps.vdb import weaviate

    if dataset.indexing_technique != "high_quality" or not dataset.embedding_model:
        return
    changed = {}
    if not dataset.collection_binding_id:
        changed["collection_binding_id"] = collection_binding(dataset.embedding_model_provider, dataset.embedding_model).id
    if record_index_struct and not dataset.index_struct:
        changed["index_struct"] = json.dumps({"type": "weaviate", "vector_store": {"class_prefix": weaviate.class_name(dataset)}})
    if changed:
        Dataset.objects.filter(id=dataset.id).update(**changed)
        for key, value in changed.items():
            setattr(dataset, key, value)


# ------------------------------------------------------------------ creation


def new_pipeline(tenant_id, account_id, name: str, pipeline_id=None) -> Pipeline:
    kwargs = {"id": pipeline_id} if pipeline_id else {}
    return Pipeline.objects.create(tenant_id=tenant_id, name=name, description="", created_by=account_id, updated_by=None, **kwargs)


def create_empty(tenant_id, account_id) -> Dataset:
    with transaction.atomic():
        name = incremental_name(tenant_id, "Untitled")
        pipeline = new_pipeline(tenant_id, account_id, name)
        dataset = Dataset.objects.create(tenant_id=tenant_id, name=name, description="", provider="vendor", permission="only_me",
                                         created_by=account_id, embedding_model=None, embedding_model_provider=None,
                                         icon_info=dict(DEFAULT_ICON), runtime_mode="rag_pipeline", pipeline_id=pipeline.id,
                                         maintainer=account_id, keyword_number=10)
    return dataset


def dataset_answer(dataset: Dataset, *, with_permissions: bool = True) -> dict:
    from apps.datasets.fields import dataset_dict

    out = dataset_dict(dataset)
    out.pop("partial_member_list", None)
    pipeline = Pipeline.objects.filter(id=dataset.pipeline_id).first() if dataset.pipeline_id else None
    out["is_published"] = bool(pipeline and pipeline.is_published)
    if not with_permissions:
        out["permission_keys"] = []
    return out


# ------------------------------------------------------------------ DSL


def _import_answer(import_id: str, status: str, *, pipeline_id=None, dataset_id=None, imported: str = "", error: str = "") -> dict:
    return {"id": import_id, "status": status, "pipeline_id": str(pipeline_id) if pipeline_id else None,
            "dataset_id": str(dataset_id) if dataset_id else None, "current_dsl_version": DSL_VERSION, "imported_dsl_version": imported,
            "error": error}


def _version_status(imported: str) -> str:
    def parts(v: str):
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (0,)

    current, given = parts(DSL_VERSION), parts(imported)
    if given > current:
        return "pending"
    if given < current:
        return "completed-with-warnings"
    return "completed"


def _fetch(url: str) -> str:
    from apps.workflows.runtime.http import proxy_for

    with httpx.Client(timeout=30, proxy=proxy_for(url), follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.text


def import_dsl(tenant_id, account_id, *, mode: str, yaml_content: str | None = None, yaml_url: str | None = None,
               pipeline_id: str | None = None, create_dataset: bool = False) -> tuple[int, dict]:
    import_id = str(uuid.uuid4())
    if mode == "yaml-url":
        try:
            yaml_content = _fetch(yaml_url or "")
        except httpx.HTTPError as exc:
            return 400, _import_answer(import_id, "failed", error=f"Error fetching YAML from URL: {exc}")
    try:
        doc = yaml.safe_load(yaml_content or "")
    except yaml.YAMLError as exc:
        return 400, _import_answer(import_id, "failed", error=f"Invalid YAML format: {exc}")
    if not isinstance(doc, dict) or not doc.get("rag_pipeline"):
        return 400, _import_answer(import_id, "failed", error="Missing rag_pipeline data in YAML content")
    imported = str(doc.get("version") or "")
    status = _version_status(imported)
    target = Pipeline.objects.filter(id=pipeline_id, tenant_id=tenant_id).first() if pipeline_id else None
    if status == "pending":
        kv.client().setex(f"rag_pipeline_import:{import_id}", IMPORT_TTL, json.dumps({
            "yaml_content": yaml_content, "pipeline_id": str(target.id) if target else None, "account_id": str(account_id),
            "tenant_id": str(tenant_id), "create_dataset": create_dataset}))
        return 202, _import_answer(import_id, "pending", pipeline_id=target.id if target else None, imported=imported)
    pipeline, dataset = _apply(tenant_id, account_id, doc, target, create_dataset)
    return 200, _import_answer(import_id, status, pipeline_id=pipeline.id, dataset_id=dataset.id if dataset else None, imported=imported)


def confirm_import(tenant_id, account_id, import_id: str) -> tuple[int, dict]:
    raw = kv.client().get(f"rag_pipeline_import:{import_id}")
    if not raw:
        return 400, _import_answer(import_id, "failed", error="Import information expired or does not exist")
    data = json.loads(raw)
    kv.client().delete(f"rag_pipeline_import:{import_id}")
    doc = yaml.safe_load(data["yaml_content"])
    target = Pipeline.objects.filter(id=data.get("pipeline_id"), tenant_id=tenant_id).first() if data.get("pipeline_id") else None
    pipeline, dataset = _apply(tenant_id, account_id, doc, target, data.get("create_dataset", False))
    return 200, _import_answer(import_id, "completed", pipeline_id=pipeline.id, dataset_id=dataset.id if dataset else None,
                               imported=str(doc.get("version") or ""))


def _apply(tenant_id, account_id, doc: dict, target: Pipeline | None, create_dataset: bool) -> tuple[Pipeline, Dataset | None]:
    info = doc.get("rag_pipeline") or {}
    workflow = doc.get("workflow") or {}
    # an imported graph keeps its nodes and edges, not the canvas viewport (zb pipe:create, za dsl:exports)
    graph = {k: v for k, v in (workflow.get("graph") or {"nodes": [], "edges": []}).items() if k != "viewport"}
    with transaction.atomic():
        if target is None:
            name = info.get("name") or "Untitled"
            pipeline = new_pipeline(tenant_id, account_id, name, pipeline_id=uuid.uuid4())
            dataset = None
            if create_dataset:
                dataset = Dataset.objects.create(tenant_id=tenant_id, name=incremental_name(tenant_id, name),
                                                 description=info.get("description") or "", provider="vendor", permission="only_me",
                                                 created_by=account_id, embedding_model=None, embedding_model_provider=None,
                                                 icon_info=dict(DEFAULT_ICON), runtime_mode="rag_pipeline", pipeline_id=pipeline.id,
                                                 maintainer=account_id, keyword_number=10)
        else:
            pipeline, dataset = target, dataset_of_pipeline(target)
        draft = drafts.save_draft(pipeline, account_id, graph=graph, features=workflow.get("features") or {},
                                  conversation_variables=workflow.get("conversation_variables") or [],
                                  environment_variables=workflow.get("environment_variables") or [])
        draft.rag_pipeline_variables = json.dumps(normalized_variables(workflow.get("rag_pipeline_variables")), ensure_ascii=False)
        draft.save(update_fields=["rag_pipeline_variables"])
        if dataset is not None:
            apply_knowledge_settings(dataset, graph)
            dataset.save()
            ensure_index_binding(dataset)
    # the plugins the DSL says it needs, for the editor to offer the ones the workspace lacks (check-dependencies)
    kv.client().setex(_dependencies_key(pipeline.id), IMPORT_TTL, json.dumps(doc.get("dependencies") or []))
    return pipeline, dataset


def _dependencies_key(pipeline_id) -> str:
    return f"rag_pipeline_check_dependencies:{pipeline_id}"


def check_dependencies(pipeline: Pipeline) -> dict:
    """The plugins the last DSL imported into the pipeline needs and the workspace has not installed."""
    from apps.workflows import dsl

    raw = kv.client().get(_dependencies_key(pipeline.id))
    deps = json.loads(raw) if raw else []
    return {"leaked_dependencies": dsl.leaked(str(pipeline.tenant_id), deps)}


def _plugin_ids(tenant_id, graph: dict) -> list[str]:
    ids: set[str] = set()
    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        kind = data.get("type")
        if kind == "tool" and data.get("provider_type") in ("builtin", "plugin"):
            parts = str(data.get("provider_id") or "").split("/")
            if len(parts) == 3:
                ids.add(f"{parts[0]}/{parts[1]}")
        elif kind == "datasource" and data.get("provider_type") != "local_file" and data.get("plugin_id"):
            ids.add(data["plugin_id"])
        elif kind == "knowledge-index":
            for key in ("embedding_model_provider",):
                parts = str(data.get(key) or "").split("/")
                if len(parts) == 3:
                    ids.add(f"{parts[0]}/{parts[1]}")
            reranking = ((data.get("retrieval_model") or {}).get("reranking_model") or {}).get("reranking_provider_name") or ""
            parts = reranking.split("/")
            if len(parts) == 3:
                ids.add(f"{parts[0]}/{parts[1]}")
        elif kind in ("llm", "parameter-extractor", "question-classifier"):
            parts = str((data.get("model") or {}).get("provider") or "").split("/")
            if len(parts) == 3:
                ids.add(f"{parts[0]}/{parts[1]}")
    return sorted(ids)


def dependencies(tenant_id, graph: dict) -> list[dict]:
    from apps.plugins import daemon

    ids = _plugin_ids(tenant_id, graph)
    if not ids:
        return []
    found = daemon.request("POST", str(tenant_id), "management/installation/fetch/batch", json_body={"plugin_ids": ids}) or []
    by_id = {item.get("plugin_id"): item for item in found}
    out = []
    for plugin_id in ids:
        item = by_id.get(plugin_id)
        if item:
            out.append({"current_identifier": None, "type": "package",
                        "value": {"plugin_unique_identifier": item.get("plugin_unique_identifier"), "version": None}})
    return out


def export_dsl(pipeline: Pipeline, include_secret: bool = False) -> str:
    dataset = dataset_of_pipeline(pipeline)
    draft = drafts.require_draft(pipeline)
    graph = json.loads(draft.graph or "{}")
    icon = {**DEFAULT_ICON, **((dataset.icon_info or {}) if dataset else {})}
    doc = {
        "dependencies": dependencies(pipeline.tenant_id, graph),
        "kind": "rag_pipeline",
        "rag_pipeline": {"description": (dataset.description if dataset else "") or "", "icon": icon.get("icon"),
                         "icon_background": icon.get("icon_background"), "icon_type": icon.get("icon_type"),
                         "icon_url": icon.get("icon_url"),
                         "name": dataset.name if dataset else pipeline.name},
        "version": DSL_VERSION,
        "workflow": _workflow_section(draft, include_secret),
    }
    return yaml.dump(doc, allow_unicode=True)  # keys sorted, as Dify writes its DSL files


def _workflow_section(workflow: Workflow, include_secret: bool) -> dict:
    from apps.workflows import variables as wvars

    env = wvars.environment_variables(workflow, decrypt=include_secret)
    if not include_secret:
        env = [{**e, "value": ""} if e.get("value_type") == "secret" else e for e in env]
    # each input field is exported with a description (za dsl:exports); the graph as kept
    graph = json.loads(workflow.graph or "{}") or {}
    variables = [{"description": "", **v} for v in json.loads(workflow.rag_pipeline_variables or "[]") or []]
    return {"conversation_variables": json.loads(workflow.conversation_variables or "[]") or [],
            "environment_variables": env, "features": json.loads(workflow.features or "{}") or {},
            "graph": graph, "rag_pipeline_variables": variables}


# ------------------------------------------------------------------ publishing


def publish(pipeline: Pipeline, account_id, record_index_struct: bool = True) -> Workflow:
    version = drafts.publish(pipeline, account_id, None, None)
    pipeline.is_published = True
    pipeline.save(update_fields=["is_published"])
    dataset = dataset_of_pipeline(pipeline)
    if dataset is not None:
        apply_knowledge_settings(dataset, json.loads(version.graph or "{}"))
        dataset.updated_at = utcnow_seconds()  # publishing does not name an editor (za parent-run: updated_by stays null)
        dataset.save()
        ensure_index_binding(dataset, record_index_struct)
    return version


# ------------------------------------------------------------------ documents of a published run


def new_batch() -> str:
    import random

    return datetime.now(UTC).strftime("%Y%m%d%H%M%S") + str(random.randint(100000, 999999))


def document_name(datasource_type: str | None, info: dict) -> str:
    if datasource_type == "local_file":
        return info.get("name") or ""
    if datasource_type == "website_crawl":
        return info.get("title") or info.get("source_url") or ""
    if datasource_type == "online_document":
        return (info.get("page") or {}).get("page_name") or ""
    if datasource_type == "online_drive":
        return info.get("name") or ""
    return ""


def create_documents(dataset: Dataset, pipeline: Pipeline, account_id, datasource_type: str | None, infos: list[dict],
                     start_node_id: str | None,
                     inputs: dict, batch: str, *, api_request: bool = False) -> list[Document]:
    from django.db.models import Max

    documents = []
    with transaction.atomic():
        position = (Document.objects.filter(dataset_id=dataset.id).aggregate(m=Max("position"))["m"] or 0)
        for info in infos:
            position += 1
            document = Document.objects.create(
                tenant_id=dataset.tenant_id, dataset_id=dataset.id, position=position, data_source_type=datasource_type,
                data_source_info=json.dumps(info, ensure_ascii=False), batch=batch, name=document_name(datasource_type, info),
                created_from="rag-pipeline", created_by=account_id, indexing_status="waiting", enabled=True,
                doc_form=dataset.chunk_structure, doc_language=None)
            DocumentPipelineExecutionLog.objects.create(pipeline_id=pipeline.id, document_id=document.id, datasource_type=datasource_type,
                                                        datasource_info=json.dumps(info, ensure_ascii=False),
                                                        datasource_node_id=start_node_id, input_data=inputs, created_by=account_id)
            documents.append(document)
    return documents


def document_brief(document: Document) -> dict:
    return {"id": str(document.id), "position": document.position, "data_source_type": document.data_source_type,
            "data_source_info": json.loads(document.data_source_info or "{}"), "name": document.name,
            "indexing_status": document.indexing_status, "error": document.error, "enabled": document.enabled}


def dataset_brief(dataset: Dataset) -> dict:
    return {"id": str(dataset.id), "name": dataset.name, "description": dataset.description, "chunk_structure": dataset.chunk_structure}


__all__ = ["incremental_name", "normalized_variables", "pipeline_of", "dataset_of_pipeline", "create_empty", "dataset_answer", "import_dsl",
           "confirm_import", "export_dsl", "publish", "create_documents", "document_brief", "dataset_brief", "new_batch", "not_found",
           "dependencies", "knowledge_node", "apply_knowledge_settings"]
