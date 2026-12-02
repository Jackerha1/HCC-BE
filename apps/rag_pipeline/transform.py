"""Turning a classic knowledge base into a pipeline one [Hợp đồng: POST /rag/pipelines/transform/datasets/<id>
answers {"dataset_id", "pipeline_id", "status": "success"}].

A dataset with documents gets a published pipeline for its chunk structure: upload a file, extract it with
the Dify Extractor plugin, chunk it with the chunker plugin of the structure, index the chunks with the
dataset's own indexing settings. The plugins the pipeline needs are installed first when the workspace
lacks them (za transform: the daemon is asked for its plugin list, a missing plugin's manifest, then the
bundled package is uploaded and installed; the install runs on without being waited for). The documents
uploaded as files become pipeline documents of the `local_file` data source. A dataset without documents
only gets an empty pipeline. Calling it again answers the pipeline it already has.

The graph and its input fields are HCC-BE's own (Dify's transform template is Dify's content).
"""

import json
import pathlib
import uuid
from typing import Any

from django.db import transaction

from apps.datasets.models import Dataset, Document
from apps.files.models import UploadFile
from apps.plugins import daemon
from apps.plugins import services as plugin_services
from apps.plugins.daemon import DaemonError
from apps.workflows import drafts
from core.errors import not_found
from core.timefmt import utcnow_seconds

from . import service, templates

PACKAGES = pathlib.Path(__file__).parent / "plugins"
# plugin id -> (unique identifier, bundled package file)
BUNDLED = {
    "langgenius/dify_extractor": ("langgenius/dify_extractor:0.1.5@cd8833191315833205733314e4e4b46d2ff22e4dd49f1d6fc52ed817f205808f",
                                  "langgenius-dify_extractor_0.1.5.difypkg"),
    "langgenius/general_chunker": ("langgenius/general_chunker:0.0.16@76da88bd7fc3932b16970c11f5823050ff76e070809715a93cd90a062423233b",
                                   "langgenius-general_chunker_0.0.16.difypkg"),
    "langgenius/parentchild_chunker": (
        "langgenius/parentchild_chunker:0.0.15@c6fd47b28a11a8ff9b26fd306eb50478a402ffe39d93c2645cf41f4342323d7b",
        "langgenius-parentchild_chunker_0.0.15.difypkg"),
    "langgenius/qa_chunk": ("langgenius/qa_chunk:0.0.15@7f50adefff949c0152bfde3c080738363c215cfd8231666b5d4ffcfe7b6fa4e9",
                            "langgenius-qa_chunk_0.0.15.difypkg"),
}
PLUGINS = {"text_model": ["langgenius/dify_extractor", "langgenius/general_chunker"],
           "hierarchical_model": ["langgenius/dify_extractor", "langgenius/parentchild_chunker"],
           "qa_model": ["langgenius/qa_chunk"]}

_BASE: dict[str, Any] = {"allowed_file_extensions": [], "allowed_file_types": None, "allowed_file_upload_methods": [],
                         "belong_to_node_id": "shared",
         "options": [], "placeholder": None, "required": True, "tooltips": None, "unit": None}
VARIABLES = {
    "text_model": [
        {**_BASE, "variable": "delimiter", "label": "Ký tự phân cách", "type": "text-input", "max_length": 48, "default_value": "\\n\\n"},
        {**_BASE, "variable": "max_length", "label": "Độ dài tối đa của đoạn", "type": "number", "max_length": 48, "default_value": 1024,
         "unit": "ký tự"},
    ],
    "hierarchical_model": [
        {**_BASE, "variable": "delimiter", "label": "Ký tự phân cách đoạn cha", "type": "text-input", "max_length": 48,
         "default_value": "\\n\\n"},
        {**_BASE, "variable": "max_length", "label": "Độ dài tối đa của đoạn cha", "type": "number", "max_length": 48,
         "default_value": 1024, "unit": "ký tự"},
    ],
    "qa_model": [],
}


def _tool(node_id: str, x: int, title: str, plugin_id: str, tool: str, parameters: dict) -> dict:
    provider = f"{plugin_id}/{plugin_id.split('/')[1]}"
    return {"id": node_id, "type": "custom", "position": {"x": x, "y": 0},
            "data": {"type": "tool", "title": title, "desc": "", "provider_id": provider, "provider_name": provider,
                     "provider_type": "builtin", "tool_name": tool, "tool_label": title, "tool_description": title,
                     "tool_configurations": {}, "tool_node_version": "2", "is_team_authorization": True, "tool_parameters": parameters}}


def _mixed(text: str) -> dict:
    return {"type": "mixed", "value": text}


def _constant(value) -> dict:
    return {"type": "constant", "value": value}


def _variable(*selector: str) -> dict:
    return {"type": "variable", "value": list(selector)}


def _chunker(structure: str) -> dict:
    if structure == "text_model":
        return _tool("chunk", 640, "Chia đoạn", "langgenius/general_chunker", "general_chunker", {
            "input_variable": _mixed("{{#extract.text#}}"), "delimiter": _mixed("{{#rag.shared.delimiter#}}"),
            "max_chunk_length": _variable("rag", "shared", "max_length"), "chunk_overlap_length": _constant(0),
            "replace_consecutive_spaces_newlines_tabs": _constant(True), "delete_all_urls_and_email_addresses": _constant(False)})
    if structure == "hierarchical_model":
        return _tool("chunk", 640, "Chia đoạn cha – con", "langgenius/parentchild_chunker", "parentchild_chunker", {
            "input_text": _mixed("{{#extract.text#}}"), "parent_mode": _constant("paragraph"),
            "separator": _mixed("{{#rag.shared.delimiter#}}"), "max_length": _variable("rag", "shared", "max_length"),
            "subchunk_separator": _mixed("\\n"), "subchunk_max_length": _constant(512), "remove_extra_spaces": _constant(False),
            "remove_urls_emails": _constant(False)})
    return _tool("chunk", 320, "Hỏi – đáp", "langgenius/qa_chunk", "qa_chunk", {
        "input_file": _variable("datasource", "file"), "question_column": _constant(0), "answer_column": _constant(1)})


def _retrieval_model(dataset: Dataset) -> dict:
    """The dataset's retrieval settings as a knowledge-index node keeps them (no reranking model unless one is used)."""
    current = dict(dataset.retrieval_model or {})
    rerank = current.get("reranking_model") or None
    if rerank and not (rerank.get("reranking_provider_name") and rerank.get("reranking_model_name")):
        rerank = None
    return {"reranking_enable": bool(current.get("reranking_enable")), "reranking_mode": current.get("reranking_mode"),
            "reranking_model": rerank, "score_threshold": float(current.get("score_threshold") or 0.0),
            "score_threshold_enabled": bool(current.get("score_threshold_enabled")),
            "search_method": current.get("search_method") or ("semantic_search" if dataset.indexing_technique == "high_quality"
                                                               else "keyword_search"),
            "top_k": current.get("top_k") or 3, "weights": current.get("weights")}


def graph_for(dataset: Dataset, structure: str) -> dict:
    knowledge = {"type": "knowledge-index", "title": "Kho tri thức", "desc": "", "chunk_structure": structure,
                 "index_chunk_variable_selector": ["chunk", "result"], "indexing_technique": dataset.indexing_technique or "economy",
                 "keyword_number": dataset.keyword_number or 10, "retrieval_model": _retrieval_model(dataset)}
    if dataset.indexing_technique == "high_quality":
        knowledge.update(embedding_model=dataset.embedding_model, embedding_model_provider=dataset.embedding_model_provider)
    nodes = [{"id": "datasource", "type": "custom", "position": {"x": 0, "y": 0}, "data": dict(templates.FILE_NODE)}]
    chain = [("datasource", "datasource")]
    if structure != "qa_model":
        nodes.append(_tool("extract", 320, "Trích văn bản", "langgenius/dify_extractor", "dify_extractor",
                           {"file": _variable("datasource", "file")}))
        chain.append(("extract", "tool"))
    nodes.append(_chunker(structure))
    chain.append(("chunk", "tool"))
    nodes.append({"id": "knowledge", "type": "custom", "position": {"x": 960, "y": 0}, "data": knowledge})
    chain.append(("knowledge", "knowledge-index"))
    edges = [{"id": f"{a}-source-{b}-target", "source": a, "sourceHandle": "source", "target": b, "targetHandle": "target",
              "type": "custom", "data": {"sourceType": sa, "targetType": sb, "isInIteration": False, "isInLoop": False}}
             for (a, sa), (b, sb) in zip(chain, chain[1:], strict=False)]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}


def ensure_plugins(tenant_id, plugin_ids: list[str]) -> None:
    """Install the plugins a transformed pipeline needs that the workspace lacks, from the bundled packages."""
    tenant = str(tenant_id)
    installed = {p.get("plugin_id") for p in plugin_services.list_installed(tenant)}
    missing = [BUNDLED[p] for p in plugin_ids if p not in installed and p in BUNDLED]
    if not missing:
        return
    for identifier, filename in missing:
        try:
            daemon.request("GET", tenant, "management/fetch/manifest", params={"plugin_unique_identifier": identifier})
        except DaemonError:  # not in the daemon's storage yet: upload the package
            plugin_services.upload_package(tenant, (PACKAGES / filename).read_bytes())
    identifiers = [identifier for identifier, _ in missing]
    plugin_services.install_identifiers(tenant, identifiers, "marketplace", [{"plugin_unique_identifier": i} for i in identifiers])


def _migrate_documents(dataset: Dataset) -> None:
    """Documents uploaded as files become `local_file` documents of the pipeline (za transform, documents state)."""
    for document in Document.objects.filter(dataset_id=dataset.id, data_source_type="upload_file"):
        info = document.data_source_info if isinstance(document.data_source_info, dict) else json.loads(document.data_source_info or "{}")
        upload = UploadFile.objects.filter(id=info.get("upload_file_id")).first()
        if upload is None:
            continue
        document.data_source_type = "local_file"
        new_info = {"real_file_id": str(upload.id), "name": upload.name, "size": upload.size, "extension": upload.extension,
                    "mime_type": upload.mime_type, "url": "", "transfer_method": "local_file"}
        document.data_source_info = new_info if isinstance(document.data_source_info, dict) else json.dumps(new_info)
        document.save(update_fields=["data_source_type", "data_source_info"])


def _structure(dataset: Dataset) -> str | None:
    if dataset.chunk_structure:
        return dataset.chunk_structure
    document = Document.objects.filter(dataset_id=dataset.id).order_by("position").first()
    return document.doc_form if document else None


def transform(ctx, dataset_id) -> dict:
    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=ctx.tenant.id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    if dataset.runtime_mode == "rag_pipeline" and dataset.pipeline_id:
        return {"pipeline_id": str(dataset.pipeline_id), "dataset_id": str(dataset.id), "status": "success"}
    structure = _structure(dataset)
    if structure:
        ensure_plugins(ctx.tenant.id, PLUGINS.get(structure, []))
    with transaction.atomic():
        if not structure:
            pipeline = service.new_pipeline(ctx.tenant.id, ctx.account.id, dataset.name)
        else:
            pipeline = service.new_pipeline(ctx.tenant.id, ctx.account.id, dataset.name, pipeline_id=uuid.uuid4())
            drafts.save_draft(pipeline, ctx.account.id, graph=graph_for(dataset, structure), features={})
            draft = drafts.require_draft(pipeline)
            draft.rag_pipeline_variables = json.dumps(VARIABLES.get(structure, []), ensure_ascii=False)
            draft.save(update_fields=["rag_pipeline_variables"])
            _migrate_documents(dataset)
        dataset.runtime_mode = "rag_pipeline"
        dataset.pipeline_id = pipeline.id
        dataset.chunk_structure = structure
        dataset.updated_by, dataset.updated_at = ctx.account.id, utcnow_seconds()
        dataset.save()
    if structure:
        # the classic dataset keeps its index settings as they were (its index_struct stays unset)
        service.publish(pipeline, ctx.account.id, record_index_struct=False)
        # the dataset keeps the full retrieval settings of the knowledge node (za transformed state)
        dataset.refresh_from_db(fields=["retrieval_model"])
        Dataset.objects.filter(id=dataset.id).update(retrieval_model={**(dataset.retrieval_model or {}),
                                                                      "metadata_filtering_conditions": None})
    return {"pipeline_id": str(pipeline.id), "dataset_id": str(dataset.id), "status": "success"}
