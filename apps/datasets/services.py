"""Knowledge base operations shared by the console routes and the Service API."""

import json
import secrets
import uuid
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.db.models import Max

from apps.files.models import UploadFile
from apps.indexing import chunking
from core import kv
from core.errors import ApiError, forbidden, not_found
from core.timefmt import utcnow, utcnow_seconds

from .models import (
    ChildChunk,
    Dataset,
    DatasetCollectionBinding,
    DatasetMetadata,
    DatasetMetadataBinding,
    DatasetPermission,
    DatasetProcessRule,
    Document,
    DocumentSegment,
)

INDEXING_LOCK_TTL = 600
DOCUMENT_ACTIONS = ["enable", "disable", "archive", "un_archive"]
RETRIEVAL_KEYS = [
    "search_method",
    "reranking_enable",
    "reranking_mode",
    "reranking_model",
    "weights",
    "top_k",
    "score_threshold_enabled",
    "score_threshold",
]


# ---------------------------------------------------------------------------------------- access


def dataset_or_404(tenant_id, dataset_id) -> Dataset:
    dataset = Dataset.objects.filter(id=dataset_id, tenant_id=tenant_id).first()
    if dataset is None:
        raise not_found("Dataset not found.")
    return dataset


def check_permission(dataset: Dataset, ctx) -> None:
    """only_me: the creator; partial_members: the listed accounts; owners and admins always."""
    if ctx.is_admin_or_owner or dataset.permission == "all_team_members":
        return
    if dataset.permission == "only_me" and str(dataset.created_by) != str(ctx.account.id):
        raise forbidden("You do not have permission to access this dataset.")
    if (
        dataset.permission == "partial_members"
        and not DatasetPermission.objects.filter(dataset_id=dataset.id, account_id=ctx.account.id).exists()
        and str(dataset.created_by) != str(ctx.account.id)
    ):
        raise forbidden("You do not have permission to access this dataset.")


def visible_datasets(ctx):
    datasets = Dataset.objects.filter(tenant_id=ctx.tenant.id)
    if ctx.is_admin_or_owner:
        return datasets
    from django.db.models import Q

    shared = DatasetPermission.objects.filter(account_id=ctx.account.id).values_list("dataset_id", flat=True)
    return datasets.filter(Q(permission="all_team_members") | Q(created_by=ctx.account.id) | Q(id__in=list(shared)))


def document_or_404(dataset: Dataset, document_id) -> Document:
    document = Document.objects.filter(id=document_id, dataset_id=dataset.id).first()
    if document is None:
        raise not_found("Document not found.")
    return document


def segment_or_404(document: Document, segment_id) -> DocumentSegment:
    segment = DocumentSegment.objects.filter(id=segment_id, document_id=document.id).first()
    if segment is None:
        raise not_found("Segment not found.")
    return segment


# ---------------------------------------------------------------------------------------- locks


def indexing_key(document_id) -> str:
    return f"document_{document_id}_indexing"


def segment_key(segment_id) -> str:
    return f"segment_{segment_id}_indexing"


def lock(name: str) -> None:
    kv.client().setex(kv.key(name), INDEXING_LOCK_TTL, 1)


def unlock(name: str) -> None:
    kv.client().delete(kv.key(name))


def locked(name: str) -> bool:
    return bool(kv.client().exists(kv.key(name)))


# ---------------------------------------------------------------------------------------- datasets


def name_taken(tenant_id, name: str, exclude=None) -> bool:
    rows = Dataset.objects.filter(tenant_id=tenant_id, name=name)
    if exclude is not None:
        rows = rows.exclude(id=exclude)
    return rows.exists()


def normalized_retrieval(model: dict | None) -> dict | None:
    if model is None:
        return None
    out = {"metadata_filtering_conditions": model.get("metadata_filtering_conditions")}
    defaults = {
        "reranking_enable": False,
        "reranking_mode": None,
        "weights": None,
        "top_k": 2,
        "score_threshold_enabled": False,
        "score_threshold": None,
        "search_method": "semantic_search",
    }
    for key in RETRIEVAL_KEYS:
        out[key] = model.get(key, defaults.get(key))
    threshold = out.get("score_threshold")
    if threshold is not None:
        out["score_threshold"] = float(threshold)  # kept as a float (zb website dataset: 0 -> 0.0)
    reranking = model.get("reranking_model")
    # a request without a reranking model keeps none (zb website dataset); one sent is kept with both names
    out["reranking_model"] = None if reranking is None else {
        "reranking_provider_name": reranking.get("reranking_provider_name") or "",
        "reranking_model_name": reranking.get("reranking_model_name") or "",
    }
    return out


def collection_binding(provider: str, model: str) -> DatasetCollectionBinding:
    binding = (
        DatasetCollectionBinding.objects.filter(provider_name=provider, model_name=model, type="dataset").order_by("created_at").first()
    )
    if binding is None:
        binding = DatasetCollectionBinding.objects.create(
            provider_name=provider,
            model_name=model,
            type="dataset",
            collection_name=f"{settings.VECTOR_INDEX_NAME_PREFIX}_{uuid.uuid4().hex}_Node",
        )
    return binding


def create_dataset(
    tenant_id,
    account_id,
    name: str,
    *,
    description: str = "",
    indexing_technique: str | None = None,
    permission: str = "only_me",
    provider: str = "vendor",
    embedding_model: str | None = None,
    embedding_provider: str | None = None,
    retrieval_model: dict | None = None,
    bind_collection: bool = True,
) -> Dataset:
    if name_taken(tenant_id, name):
        raise ApiError(409, "dataset_name_duplicate", "The dataset name already exists. Please modify your dataset name.")
    dataset = Dataset(
        tenant_id=tenant_id,
        name=name,
        description=description,
        created_by=account_id,
        updated_by=account_id,
        indexing_technique=indexing_technique,
        permission=permission or "only_me",
        provider=provider or "vendor",
        maintainer=account_id,
        embedding_model=None,
        embedding_model_provider=None,
    )
    if indexing_technique == "high_quality" and embedding_model and embedding_provider:
        dataset.embedding_model, dataset.embedding_model_provider = embedding_model, embedding_provider
        if bind_collection:
            dataset.collection_binding_id = collection_binding(embedding_provider, embedding_model).id
    if retrieval_model is not None:
        dataset.retrieval_model = normalized_retrieval(retrieval_model)
    dataset.save()
    return dataset


# ---------------------------------------------------------------------------------------- documents


def new_batch() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S") + "".join(secrets.choice("0123456789") for _ in range(6))


def save_process_rule(dataset: Dataset, account_id, process_rule: dict) -> DatasetProcessRule:
    mode = process_rule.get("mode") or "automatic"
    rules = process_rule.get("rules")
    if mode != "automatic" and rules is not None:
        rules = normalized_rules(rules, mode)
    return DatasetProcessRule.objects.create(
        dataset_id=dataset.id, mode=mode, rules=chunking.rules_text(mode, rules), created_by=account_id
    )


def _segmentation(seg: dict | None) -> dict | None:
    if seg is None:
        return None
    return {"separator": seg.get("separator", "\n"), "max_tokens": seg.get("max_tokens"), "chunk_overlap": seg.get("chunk_overlap", 0) or 0}


def parent_mode(document: Document) -> str | None:
    """parent_mode of a document's process rule ("paragraph", "full-doc"), None outside hierarchical mode."""
    if document.dataset_process_rule_id is None:
        return None
    rule = DatasetProcessRule.objects.filter(id=document.dataset_process_rule_id).first()
    if rule is None or rule.mode != "hierarchical" or not rule.rules:
        return None
    return json.loads(rule.rules).get("parent_mode")


def normalized_rules(rules: dict, mode: str) -> dict:
    out = {"pre_processing_rules": rules.get("pre_processing_rules") or [], "segmentation": _segmentation(rules.get("segmentation"))}
    if mode == "hierarchical":
        out["parent_mode"] = rules.get("parent_mode")
        out["subchunk_segmentation"] = _segmentation(rules.get("subchunk_segmentation"))
    else:
        out["parent_mode"] = None
        out["subchunk_segmentation"] = None
    return out


def upload_files(tenant_id, file_ids: list[str]) -> list[UploadFile]:
    files = []
    for file_id in file_ids:
        file = UploadFile.objects.filter(id=file_id, tenant_id=tenant_id).first()
        if file is None:
            raise not_found("File not found.")
        files.append(file)
    return files


def adopt_first_documents(
    dataset: Dataset,
    account_id,
    technique: str | None,
    embedding_model: str | None,
    embedding_provider: str | None,
    retrieval_model: dict | None,
    data_source_type: str,
) -> None:
    """The first documents fix the dataset's data source, indexing technique, embedding model and retrieval defaults."""
    changed = []
    if not dataset.data_source_type:
        dataset.data_source_type = data_source_type
        changed.append("data_source_type")
    if not dataset.indexing_technique and technique:
        dataset.indexing_technique = technique
        changed.append("indexing_technique")
    if dataset.indexing_technique == "high_quality" and not dataset.embedding_model and embedding_model and embedding_provider:
        dataset.embedding_model, dataset.embedding_model_provider = embedding_model, embedding_provider
        dataset.collection_binding_id = collection_binding(embedding_provider, embedding_model).id
        changed += ["embedding_model", "embedding_model_provider", "collection_binding_id"]
    if retrieval_model is not None and not dataset.retrieval_model:
        dataset.retrieval_model = normalized_retrieval(retrieval_model)
        changed.append("retrieval_model")
    if changed:
        dataset.updated_by = account_id
        dataset.updated_at = utcnow_seconds()
        dataset.save(update_fields=[*changed, "updated_by", "updated_at"])


def create_documents(
    dataset: Dataset,
    account_id,
    files: list[UploadFile],
    process_rule: dict,
    doc_form: str,
    doc_language: str | None,
    created_from: str = "web",
    names: list[str] | None = None,
) -> tuple[list[Document], str]:
    batch = new_batch()
    with transaction.atomic():
        rule = save_process_rule(dataset, account_id, process_rule)
        position = Document.objects.filter(dataset_id=dataset.id).aggregate(top=Max("position"))["top"] or 0
        documents = []
        for index, file in enumerate(files):
            position += 1
            documents.append(
                Document.objects.create(
                    tenant_id=dataset.tenant_id,
                    dataset_id=dataset.id,
                    position=position,
                    data_source_type="upload_file",
                    data_source_info=json.dumps({"upload_file_id": str(file.id)}),
                    dataset_process_rule_id=rule.id,
                    batch=batch,
                    name=(names[index] if names else file.name),
                    created_from=created_from,
                    created_by=account_id,
                    doc_form=doc_form or "text_model",
                    doc_language=doc_language,
                    indexing_status="waiting",
                    enabled=True,
                )
            )
            UploadFile.objects.filter(id=file.id).update(used=True, used_by=account_id, used_at=utcnow())
    return documents, batch


def create_website_documents(dataset: Dataset, account_id, website: dict, process_rule: dict, doc_form: str,
                             doc_language: str | None) -> tuple[list[Document], str]:
    """Documents of crawled pages [Hợp đồng: data_source_info {job_id, mode, only_main_content, provider, url},
    the url is the document's name]."""
    batch = new_batch()
    with transaction.atomic():
        rule = save_process_rule(dataset, account_id, process_rule)
        position = Document.objects.filter(dataset_id=dataset.id).aggregate(top=Max("position"))["top"] or 0
        documents = []
        for url in website.get("urls") or []:
            position += 1
            info = {"url": url, "provider": website.get("provider"), "job_id": website.get("job_id"),
                    "only_main_content": website.get("only_main_content", False), "mode": "crawl"}
            documents.append(Document.objects.create(
                tenant_id=dataset.tenant_id, dataset_id=dataset.id, position=position, data_source_type="website_crawl",
                data_source_info=json.dumps(info), dataset_process_rule_id=rule.id, batch=batch, name=url, created_from="web",
                created_by=account_id, doc_form=doc_form or "text_model", doc_language=doc_language, indexing_status="waiting",
                enabled=True))
    return documents, batch


def start_indexing(dataset: Dataset, documents: list[Document]) -> None:
    from .tasks import document_indexing_task

    transaction.on_commit(lambda: document_indexing_task.delay(str(dataset.id), [str(d.id) for d in documents]))


def text_upload(tenant_id, account_id, name: str, text: str) -> UploadFile:
    """Service API create-by-text: the text is stored as a .txt upload of the workspace."""
    import hashlib

    from core import storage

    key = f"upload_files/{tenant_id}/{uuid.uuid4()}.txt"
    data = text.encode()
    storage.save(key, data)
    return UploadFile.objects.create(
        tenant_id=tenant_id,
        storage_type=settings.STORAGE_TYPE,
        key=key,
        name=name,
        size=len(data),
        extension="txt",
        mime_type="text/plain",
        created_by=account_id,
        created_by_role="account",
        used=True,
        used_by=account_id,
        used_at=utcnow(),
        hash=hashlib.sha256(data).hexdigest(),
    )


def estimate(tenant_id, file_ids: list[str], process_rule: dict, doc_form: str) -> dict:
    from apps.indexing import runner

    chunks: list[chunking.Chunk] = []
    for file in upload_files(tenant_id, file_ids):
        from core import storage

        parts = runner.parts_of(storage.load(file.key), file.extension)
        chunks += chunking.chunk_parts(parts, process_rule.get("mode") or "automatic", process_rule.get("rules"), doc_form, estimate=True)
    if doc_form == "hierarchical_model":
        # A full-doc preview shows the first CHILD_CHUNKS_PREVIEW_NUMBER children of its parent (flow p: 50).
        full_doc = ((process_rule.get("rules") or {}).get("parent_mode")) == "full-doc"
        limit = settings.CHILD_CHUNKS_PREVIEW_NUMBER if full_doc else None
        preview = [{"content": c.content, "child_chunks": [k.content for k in c.children][:limit]} for c in chunks[:10]]
    else:
        preview = [{"content": c.content} for c in chunks[:10]]
    return {"total_segments": len(chunks), "tokens": 0, "total_price": 0, "currency": "USD", "preview": preview}


# ---------------------------------------------------------------------------------------- metadata in documents


def refresh_built_in(dataset: Dataset, document: Document) -> None:
    """Write (or drop) the built-in metadata values in a document's doc_metadata."""
    from .fields import BUILT_IN_FIELDS, built_in_values

    values = dict(document.doc_metadata or {})
    if dataset.built_in_field_enabled:
        values.update(built_in_values(document))
    else:
        for name, _ in BUILT_IN_FIELDS:
            values.pop(name, None)
    document.doc_metadata = values
    Document.objects.filter(id=document.id).update(doc_metadata=values)


def metadata_or_404(dataset: Dataset, metadata_id) -> DatasetMetadata:
    meta = DatasetMetadata.objects.filter(id=metadata_id, dataset_id=dataset.id).first()
    if meta is None:
        raise not_found("Metadata not found.")
    return meta


def delete_metadata(dataset: Dataset, meta: DatasetMetadata) -> None:
    with transaction.atomic():
        for binding in DatasetMetadataBinding.objects.filter(metadata_id=meta.id):
            document = Document.objects.filter(id=binding.document_id).first()
            if document and document.doc_metadata and meta.name in document.doc_metadata:
                values = dict(document.doc_metadata)
                values.pop(meta.name, None)
                Document.objects.filter(id=document.id).update(doc_metadata=values)
        DatasetMetadataBinding.objects.filter(metadata_id=meta.id).delete()
        meta.delete()


def rename_metadata(dataset: Dataset, meta: DatasetMetadata, name: str, account_id) -> None:
    old = meta.name
    with transaction.atomic():
        meta.name, meta.updated_by, meta.updated_at = name, account_id, utcnow_seconds()
        meta.save(update_fields=["name", "updated_by", "updated_at"])
        for binding in DatasetMetadataBinding.objects.filter(metadata_id=meta.id):
            document = Document.objects.filter(id=binding.document_id).first()
            if document and document.doc_metadata and old in document.doc_metadata:
                values = dict(document.doc_metadata)
                values[name] = values.pop(old)
                Document.objects.filter(id=document.id).update(doc_metadata=values)


def segment_counts(document: Document) -> None:
    """Keep a document's word_count in step with its segments."""
    words = sum(DocumentSegment.objects.filter(document_id=document.id).values_list("word_count", flat=True))
    Document.objects.filter(id=document.id).update(word_count=words)


def next_segment_position(document: Document) -> int:
    return (DocumentSegment.objects.filter(document_id=document.id).aggregate(top=Max("position"))["top"] or 0) + 1


def next_child_position(segment: DocumentSegment) -> int:
    return (ChildChunk.objects.filter(segment_id=segment.id).aggregate(top=Max("position"))["top"] or 0) + 1
