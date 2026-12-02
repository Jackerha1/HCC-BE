"""Response shapes of the knowledge routes [Hợp đồng: field names and nesting of Dify 1.20.0].

Several routes return the same object with small differences (whether `embedding_available` is
computed, whether `partial_member_list` is a list or null, whether a document carries its process
rule); the functions take those as arguments instead of guessing them.
"""

import json

from django.db.models.expressions import RawSQL

from apps.accounts.models import Account
from apps.applications.models import AppDatasetJoin
from apps.files.models import UploadFile
from apps.workspaces.models import Tag, TagBinding
from core.timefmt import epoch

from .models import (
    ChildChunk,
    Dataset,
    DatasetMetadata,
    DatasetMetadataBinding,
    DatasetPermission,
    DatasetProcessRule,
    Document,
    DocumentSegment,
    ExternalKnowledgeApi,
    ExternalKnowledgeBinding,
)

PERMISSION_KEYS = [
    "dataset.acl.preview",
    "dataset.acl.readonly",
    "dataset.acl.edit",
    "dataset.acl.import_export_dsl",
    "dataset.acl.pipeline_test",
    "dataset.acl.document_download",
    "dataset.acl.retrieval_recall",
    "dataset.acl.use",
    "dataset.acl.delete_file",
    "dataset.acl.pipeline_release",
    "dataset.acl.delete",
    "dataset.acl.access_config",
    "dataset.api_key.manage",
]
BUILT_IN_FIELDS = [
    ("document_name", "string"),
    ("uploader", "string"),
    ("upload_date", "time"),
    ("last_update_date", "time"),
    ("source", "string"),
]
DEFAULT_RETRIEVAL = {
    "search_method": "semantic_search",
    "reranking_enable": False,
    "reranking_mode": None,
    "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
    "weights": None,
    "top_k": 2,
    "score_threshold_enabled": False,
    "score_threshold": None,
}
SEGMENTATION_KEYS = ("separator", "max_tokens", "chunk_overlap")


def stamp_float(value) -> float | None:
    """Timestamps with microseconds (upload file detail inside a document)."""
    from datetime import UTC

    return None if value is None else value.replace(tzinfo=UTC).timestamp()


# ---------------------------------------------------------------------------------------- datasets


def retrieval_model_dict(dataset: Dataset) -> dict:
    stored = dataset.retrieval_model or {}
    if not stored:
        return dict(DEFAULT_RETRIEVAL)
    out = {key: stored.get(key, default) for key, default in DEFAULT_RETRIEVAL.items()}
    if out["reranking_model"] is None:
        out["reranking_model"] = {"reranking_provider_name": "", "reranking_model_name": ""}
    return out


def external_retrieval_model(dataset: Dataset) -> dict:
    binding_model = (dataset.retrieval_model or {}) if dataset.provider == "external" else None
    stored = binding_model if binding_model is not None else (dataset.retrieval_model or None)
    if not stored:
        return {"top_k": 2, "score_threshold": 0.0, "score_threshold_enabled": None}
    return {
        "top_k": stored.get("top_k", 2),
        "score_threshold": stored.get("score_threshold"),
        "score_threshold_enabled": stored.get("score_threshold_enabled"),
    }


def external_knowledge_info(dataset: Dataset) -> dict:
    info: dict[str, str | None] = {
        "external_knowledge_id": None,
        "external_knowledge_api_id": None,
        "external_knowledge_api_name": None,
        "external_knowledge_api_endpoint": None,
    }
    if dataset.provider != "external":
        return info
    binding = ExternalKnowledgeBinding.objects.filter(dataset_id=dataset.id, tenant_id=dataset.tenant_id).first()
    if binding is None:
        return info
    api = ExternalKnowledgeApi.objects.filter(id=binding.external_knowledge_api_id).first()
    if api is None:
        return info
    settings = json.loads(api.settings) if api.settings else {}
    info.update(
        external_knowledge_id=binding.external_knowledge_id,
        external_knowledge_api_id=str(binding.external_knowledge_api_id),
        external_knowledge_api_name=api.name if api else None,
        external_knowledge_api_endpoint=settings.get("endpoint"),
    )
    return info


def dataset_tags(dataset: Dataset) -> list[dict]:
    tag_ids = TagBinding.objects.filter(target_id=dataset.id).values_list("tag_id", flat=True)
    return [
        {"id": str(t.id), "name": t.name, "type": t.type}
        for t in Tag.objects.filter(id__in=list(tag_ids), type="knowledge").order_by("name")
    ]


def metadata_fields(dataset: Dataset):
    """A dataset's metadata fields in storage order: Dify 1.20.0 lists them unordered, as a sequential
    scan returns them, so a renamed field moves to the end (flow k). Sorting by the row's physical
    position (ctid) gives that order whatever plan Postgres picks for the query."""
    return DatasetMetadata.objects.filter(dataset_id=dataset.id).order_by(RawSQL("ctid", []))


def dataset_metadata_list(dataset: Dataset) -> list[dict]:
    """The dataset's fields, then the built-in ones while they are enabled (flow m)."""
    out = [{"id": str(m.id), "name": m.name, "type": m.type} for m in metadata_fields(dataset)]
    if dataset.built_in_field_enabled:
        out += [{"id": "built-in", "name": name, "type": kind} for name, kind in BUILT_IN_FIELDS]
    return out


def partial_members(dataset: Dataset) -> list[str]:
    return [str(a) for a in DatasetPermission.objects.filter(dataset_id=dataset.id).values_list("account_id", flat=True)]


def doc_form_of(dataset: Dataset) -> str | None:
    if dataset.chunk_structure:
        return dataset.chunk_structure
    document = Document.objects.filter(dataset_id=dataset.id).order_by("position").first()
    return document.doc_form if document else None


def embedding_available(dataset: Dataset) -> bool:
    if dataset.indexing_technique != "high_quality" or not dataset.embedding_model_provider:
        return True
    from apps.models import providers as P

    return P.find(dataset.tenant_id, dataset.embedding_model_provider) is not None


def _pipeline_published(dataset: Dataset) -> bool:
    if not dataset.pipeline_id:
        return False
    from apps.rag_pipeline.models import Pipeline

    return bool(Pipeline.objects.filter(id=dataset.pipeline_id, is_published=True).exists())


def dataset_dict(dataset: Dataset, *, embedding: bool | None = None, members: list | None = None, list_item: bool = False) -> dict:
    documents = Document.objects.filter(dataset_id=dataset.id)
    author = Account.objects.filter(id=dataset.created_by).values_list("name", flat=True).first()
    out = {
        "id": str(dataset.id),
        "name": dataset.name,
        "description": dataset.description,
        "provider": dataset.provider,
        "permission": dataset.permission,
        "data_source_type": dataset.data_source_type,
        "indexing_technique": dataset.indexing_technique,
        "app_count": AppDatasetJoin.objects.filter(dataset_id=dataset.id).values("app_id").distinct().count(),
        "document_count": documents.count(),
        "word_count": sum(d or 0 for d in documents.values_list("word_count", flat=True)),
        "created_by": str(dataset.created_by),
        "author_name": author,
        "created_at": epoch(dataset.created_at),
        "updated_by": str(dataset.updated_by) if dataset.updated_by else None,
        "updated_at": epoch(dataset.updated_at),
        "embedding_model": dataset.embedding_model,
        "embedding_model_provider": dataset.embedding_model_provider,
        "embedding_available": embedding,
        "retrieval_model_dict": retrieval_model_dict(dataset),
        "summary_index_setting": {
            "enable": None,
            "model_name": None,
            "model_provider_name": None,
            "summary_prompt": None,
            **(dataset.summary_index_setting or {}),
        },
        "tags": dataset_tags(dataset),
        "doc_form": doc_form_of(dataset),
        "external_knowledge_info": external_knowledge_info(dataset),
        "external_retrieval_model": external_retrieval_model(dataset),
        "doc_metadata": dataset_metadata_list(dataset),
        "built_in_field_enabled": dataset.built_in_field_enabled,
        "pipeline_id": str(dataset.pipeline_id) if dataset.pipeline_id else None,
        "runtime_mode": dataset.runtime_mode,
        "chunk_structure": dataset.chunk_structure,
        "icon_info": {"icon_type": None, "icon": None, "icon_background": None, "icon_url": None, **(dataset.icon_info or {})},
        "is_published": _pipeline_published(dataset),
        "total_documents": documents.count(),
        "total_available_documents": documents.filter(indexing_status="completed", enabled=True, archived=False).count(),
        "enable_api": dataset.enable_api,
        "is_multimodal": dataset.is_multimodal,
        "permission_keys": list(PERMISSION_KEYS),
        "maintainer": str(dataset.maintainer) if dataset.maintainer else None,
        "partial_member_list": members,
        "keyword_number": dataset.keyword_number,
    }
    if list_item:
        out["knowledge_fs_upgrade"] = {"job": None, "can_upgrade": False, "can_retry": False, "block_reason": "feature_disabled"}
    return out


def dataset_brief(dataset: Dataset) -> dict:
    return {
        "id": str(dataset.id),
        "name": dataset.name,
        "description": dataset.description,
        "permission": dataset.permission,
        "data_source_type": dataset.data_source_type,
        "indexing_technique": dataset.indexing_technique,
        "created_by": str(dataset.created_by),
        "created_at": epoch(dataset.created_at),
    }


# ---------------------------------------------------------------------------------------- process rules


def _rules(rule: DatasetProcessRule | None) -> dict | None:
    if rule is None or not rule.rules:
        return None
    try:
        return json.loads(rule.rules)
    except ValueError:
        return None


def _segmentation(seg: dict | None) -> dict | None:
    if seg is None:
        return None
    separator = seg.get("separator", seg.get("delimiter"))
    return {"separator": separator, "max_tokens": seg.get("max_tokens"), "chunk_overlap": seg.get("chunk_overlap", 0)}


def process_rule_full(rule: DatasetProcessRule | None) -> dict | None:
    """{"mode", "rules": {pre_processing_rules, segmentation, parent_mode, subchunk_segmentation}} (lists, process-rule route)."""
    if rule is None:
        return None
    rules = _rules(rule) or {}
    return {
        "mode": rule.mode,
        "rules": {
            "pre_processing_rules": rules.get("pre_processing_rules"),
            "segmentation": _segmentation(rules.get("segmentation")),
            "parent_mode": rules.get("parent_mode"),
            "subchunk_segmentation": _segmentation(rules.get("subchunk_segmentation")),
        },
    }


def process_rule_short(rule: DatasetProcessRule | None) -> dict | None:
    """{"mode", "rules": {pre_processing_rules, segmentation[, parent_mode, subchunk_segmentation]}} (document detail)."""
    if rule is None:
        return None
    rules = _rules(rule) or {}
    out: dict = {"pre_processing_rules": rules.get("pre_processing_rules"), "segmentation": _segmentation(rules.get("segmentation"))}
    # Custom and hierarchical rules are stored with these keys (null for custom); automatic ones without (flow b).
    if "parent_mode" in rules:
        out["parent_mode"] = rules.get("parent_mode")
        out["subchunk_segmentation"] = _segmentation(rules.get("subchunk_segmentation"))
    return {"mode": rule.mode, "rules": out}


# A document without its own rule (made by a pipeline) shows the dataset's latest rule, else this default
# (za published:documents).
DEFAULT_RULE_SHORT = {"mode": "custom", "rules": {
    "pre_processing_rules": [{"enabled": True, "id": "remove_extra_spaces"}, {"enabled": False, "id": "remove_urls_emails"}],
    "segmentation": {"chunk_overlap": 50, "max_tokens": 1024, "separator": "\n"}}}


def _dataset_rule_short(dataset: Dataset) -> dict | None:
    latest = DatasetProcessRule.objects.filter(dataset_id=dataset.id).order_by("-created_at").first()
    return process_rule_short(latest) if latest is not None else DEFAULT_RULE_SHORT


# ---------------------------------------------------------------------------------------- documents


def display_status(document: Document) -> str | None:
    status = document.indexing_status
    if document.is_paused and status not in ("completed", "error"):
        return "paused"
    if status == "waiting":
        return "queuing"
    if status in ("parsing", "cleaning", "splitting", "indexing"):
        return "indexing"
    if status == "error":
        return "error"
    if status == "completed":
        if document.archived:
            return "archived"
        return "available" if document.enabled else "disabled"
    return None


def data_source_info(document: Document) -> dict | None:
    if not document.data_source_info:
        return None
    try:
        return json.loads(document.data_source_info)
    except ValueError:
        return None


def data_source_detail(document: Document) -> dict:
    info = data_source_info(document) or {}
    if document.data_source_type == "upload_file" and info.get("upload_file_id"):
        file = UploadFile.objects.filter(id=info["upload_file_id"]).first()
        if file:
            return {
                "upload_file": {
                    "id": str(file.id),
                    "name": file.name,
                    "size": file.size,
                    "extension": file.extension,
                    "mime_type": file.mime_type,
                    "created_by": str(file.created_by),
                    "created_at": stamp_float(file.created_at),
                }
            }
    if document.data_source_type == "website_crawl":
        return dict(info)  # the crawl it came from: job_id, mode, only_main_content, provider, url (zb crawl:dataset)
    return {}


def built_in_values(document: Document) -> dict:
    """The built-in metadata of a document, from the document itself."""
    uploader = Account.objects.filter(id=document.created_by).values_list("name", flat=True).first()
    return {
        "document_name": document.name,
        "uploader": uploader,
        "upload_date": stamp_float(document.created_at),
        "last_update_date": stamp_float(document.updated_at),
        "source": "file_upload" if document.data_source_type == "upload_file" else document.data_source_type,
    }


def doc_metadata_details(document: Document, dataset: Dataset) -> list[dict] | None:
    """Custom values come from the stored doc_metadata; built-in ones are computed for each response
    (an archived document, whose doc_metadata holds none, still lists them; flow k)."""
    values = document.doc_metadata or {}
    out = []
    for binding in DatasetMetadataBinding.objects.filter(document_id=document.id).order_by("created_at"):
        meta = DatasetMetadata.objects.filter(id=binding.metadata_id).first()
        if meta is not None:
            out.append({"id": str(meta.id), "name": meta.name, "type": meta.type, "value": values.get(meta.name)})
    if dataset.built_in_field_enabled:
        built_in = built_in_values(document)
        for name, kind in BUILT_IN_FIELDS:
            value = built_in[name]
            out.append(
                {"id": "built-in", "name": name, "type": kind, "value": str(value) if kind == "time" and value is not None else value}
            )
    return out or None


def document_dict(document: Document, dataset: Dataset, *, with_rule: bool = False) -> dict:
    out = {
        "id": str(document.id),
        "position": document.position,
        "data_source_type": document.data_source_type,
        "data_source_info": data_source_info(document),
        "data_source_detail_dict": data_source_detail(document),
        "dataset_process_rule_id": str(document.dataset_process_rule_id) if document.dataset_process_rule_id else None,
        "name": document.name,
        "created_from": document.created_from,
        "created_by": str(document.created_by),
        "created_at": epoch(document.created_at),
        "tokens": document.tokens,
        "indexing_status": document.indexing_status,
        "error": document.error,
        "enabled": document.enabled,
        "disabled_at": epoch(document.disabled_at),
        "disabled_by": str(document.disabled_by) if document.disabled_by else None,
        "archived": document.archived,
        "display_status": display_status(document),
        "word_count": document.word_count,
        "hit_count": hit_count(document),
        "doc_form": document.doc_form,
        "doc_metadata": doc_metadata_details(document, dataset) or [],
        "summary_index_status": None,
        "need_summary": document.need_summary,
    }
    if with_rule:
        rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first() if document.dataset_process_rule_id else None
        out["process_rule_dict"] = process_rule_full(rule)
    return out


def hit_count(document: Document) -> int:
    from django.db.models import Sum

    return DocumentSegment.objects.filter(document_id=document.id).aggregate(total=Sum("hit_count"))["total"] or 0


def document_detail(document: Document, dataset: Dataset, metadata: str = "all") -> dict:
    if metadata == "only":
        return {"id": str(document.id), "doc_type": document.doc_type, "doc_metadata": doc_metadata_details(document, dataset)}
    rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first() if document.dataset_process_rule_id else None
    segments = DocumentSegment.objects.filter(document_id=document.id)
    count = segments.count()
    words = sum(segments.values_list("word_count", flat=True))
    out = {
        "id": str(document.id),
        "position": document.position,
        "data_source_type": document.data_source_type,
        "data_source_info": data_source_info(document),
        "data_source_detail_dict": data_source_detail(document),
        "dataset_process_rule_id": str(document.dataset_process_rule_id) if document.dataset_process_rule_id else None,
        "dataset_process_rule": process_rule_short(rule) if rule is not None else _dataset_rule_short(dataset),
        "document_process_rule": process_rule_short(rule),
        "name": document.name,
        "created_from": document.created_from,
        "created_by": str(document.created_by),
        "created_at": epoch(document.created_at),
        "tokens": document.tokens,
        "indexing_status": document.indexing_status,
        "completed_at": epoch(document.completed_at),
        "updated_at": epoch(document.updated_at),
        "indexing_latency": document.indexing_latency,
        "error": document.error,
        "enabled": document.enabled,
        "disabled_at": epoch(document.disabled_at),
        "disabled_by": str(document.disabled_by) if document.disabled_by else None,
        "archived": document.archived,
        "segment_count": count,
        "average_segment_length": float(words // count) if count else 0.0,  # floor: 7651 / 4 -> 1912.0 (flow l)
        "hit_count": hit_count(document),
        "display_status": display_status(document),
        "doc_form": document.doc_form,
        "doc_language": document.doc_language,
        "need_summary": document.need_summary,
    }
    if metadata != "without":
        out["doc_type"] = document.doc_type
        out["doc_metadata"] = doc_metadata_details(document, dataset)
    return out


def indexing_status_dict(document: Document) -> dict:
    segments = DocumentSegment.objects.filter(document_id=document.id).exclude(status="re_segment")
    return {
        "id": str(document.id),
        "indexing_status": document.indexing_status,
        "processing_started_at": epoch(document.processing_started_at),
        "parsing_completed_at": epoch(document.parsing_completed_at),
        "cleaning_completed_at": epoch(document.cleaning_completed_at),
        "splitting_completed_at": epoch(document.splitting_completed_at),
        "completed_at": epoch(document.completed_at),
        "paused_at": epoch(document.paused_at),
        "error": document.error,
        "error_code": None,
        "estimated_vector_space_mb": None,
        "vector_space_limit_mb": None,
        "stopped_at": epoch(document.stopped_at),
        "completed_segments": segments.filter(completed_at__isnull=False).count(),
        "total_segments": segments.count(),
    }


# ---------------------------------------------------------------------------------------- segments


def child_chunk_dict(chunk: ChildChunk) -> dict:
    return {
        "id": str(chunk.id),
        "segment_id": str(chunk.segment_id),
        "content": chunk.content,
        "position": chunk.position,
        "word_count": chunk.word_count,
        "type": chunk.type,
        "created_at": epoch(chunk.created_at),
        "updated_at": epoch(chunk.updated_at),
    }


def segment_dict(segment: DocumentSegment, *, children: bool = True) -> dict:
    kids = [child_chunk_dict(c) for c in ChildChunk.objects.filter(segment_id=segment.id).order_by("position")] if children else []
    return {
        "id": str(segment.id),
        "position": segment.position,
        "document_id": str(segment.document_id),
        "content": segment.content,
        "sign_content": segment.content,
        "answer": segment.answer,
        "word_count": segment.word_count,
        "tokens": segment.tokens,
        "keywords": segment.keywords,
        "index_node_id": segment.index_node_id,
        "index_node_hash": segment.index_node_hash,
        "hit_count": segment.hit_count,
        "enabled": segment.enabled,
        "disabled_at": epoch(segment.disabled_at),
        "disabled_by": str(segment.disabled_by) if segment.disabled_by else None,
        "status": segment.status,
        "created_by": str(segment.created_by),
        "created_at": epoch(segment.created_at),
        "updated_at": epoch(segment.updated_at),
        "updated_by": str(segment.updated_by) if segment.updated_by else None,
        "indexing_at": epoch(segment.indexing_at),
        "completed_at": epoch(segment.completed_at),
        "error": segment.error,
        "stopped_at": epoch(segment.stopped_at),
        "child_chunks": kids,
        "attachments": [],
        "summary": None,
    }
