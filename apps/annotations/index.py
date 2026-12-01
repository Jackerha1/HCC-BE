"""The vector index of annotation questions (Weaviate).

Each embedding model has one annotation collection, named by its collection binding (type
"annotation" in dataset_collection_bindings); one object per annotation: the question as `text`,
the annotation id as `doc_id` and `annotation_id`, the app as `app_id`.
"""

import uuid

from django.conf import settings

from apps.datasets.models import DatasetCollectionBinding
from apps.indexing import model_calls
from apps.vdb import weaviate


def binding_for(provider: str, model: str) -> DatasetCollectionBinding:
    row = DatasetCollectionBinding.objects.filter(provider_name=provider, model_name=model, type="annotation").first()
    if row is None:
        binding_id = uuid.uuid4()
        row = DatasetCollectionBinding.objects.create(
            id=binding_id, provider_name=provider, model_name=model, type="annotation",
            collection_name=f"{settings.VECTOR_INDEX_NAME_PREFIX}_{str(binding_id).replace('-', '_')}_Node")
    return row


def _binding(setting) -> DatasetCollectionBinding | None:
    return DatasetCollectionBinding.objects.filter(id=setting.collection_binding_id).first()


def _ref(app, binding) -> model_calls.ModelRef:
    return model_calls.ModelRef(str(app.tenant_id), binding.provider_name, binding.model_name, "text-embedding")


def add(app, setting, annotations) -> None:
    binding = _binding(setting)
    if binding is None or not annotations:
        return
    vectors = model_calls.embed_documents(_ref(app, binding), [a.question for a in annotations])
    items = [{"id": str(a.id), "vector": vector,
              "properties": {"text": a.question, "doc_id": str(a.id), "annotation_id": str(a.id), "app_id": str(app.id),
                             "doc_hash": model_calls.text_hash(a.question)}}
             for a, vector in zip(annotations, vectors, strict=True)]
    weaviate.add(binding.collection_name, items)


def remove(setting, annotation_ids) -> None:
    binding = _binding(setting)
    if binding is not None:
        weaviate.delete_ids(binding.collection_name, [str(i) for i in annotation_ids])


def remove_app(app, setting) -> None:
    from .models import MessageAnnotation

    remove(setting, list(MessageAnnotation.objects.filter(app_id=app.id).values_list("id", flat=True)))


def search(app, setting, query: str) -> tuple[str, float] | None:
    """The closest annotation of the app: (annotation id, similarity score)."""
    import json

    binding = _binding(setting)
    if binding is None or not weaviate.class_exists(binding.collection_name):
        return None
    vector = model_calls.embed_query(_ref(app, binding), query)
    where = 'where: {path: ["app_id"], operator: Equal, valueText: ' + json.dumps(str(app.id)) + "}"
    search_args = "nearVector: {vector: " + json.dumps(vector) + ', targetVectors: ["default"]}'
    rows = weaviate._graphql("{ Get { " + binding.collection_name + "(" + search_args + ", limit: 1 " + where
                             + ") { doc_id annotation_id _additional { distance id } } } }")
    if not rows:
        return None
    row = rows[0]
    score = 1 - float(row["_additional"]["distance"])
    annotation_id = row.get("annotation_id") or row.get("doc_id")
    return (str(annotation_id), round(score, 6)) if annotation_id else None
