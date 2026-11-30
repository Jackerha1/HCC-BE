"""Hit testing (retrieval test) routes, console and Service API [Hợp đồng]."""

import json
from typing import Annotated

from django.db import transaction
from pydantic import BaseModel, Field, StringConstraints

from apps.datasets.models import Dataset, DatasetQuery
from core.errors import bad_request
from core.payload import json_body, validate

from . import search


class HitTestingPayload(BaseModel):
    query: Annotated[str, StringConstraints(max_length=250)] = ""
    retrieval_model: dict | None = None
    external_retrieval_model: dict | None = None
    attachment_ids: list[str] | None = Field(default=None)


def run_hit_testing(request, dataset: Dataset, account_id, *, role: str = "account") -> dict:
    payload = validate(HitTestingPayload, json_body(request), style="pydantic")
    if not payload.query and not payload.attachment_ids:
        raise bad_request("invalid_param", "Query or attachment_ids is required")
    retrieval_model = (
        payload.retrieval_model
        or dataset.retrieval_model
        or {"search_method": "semantic_search", "reranking_enable": False, "top_k": 4, "score_threshold_enabled": False}
    )
    hits = search.retrieve(dataset, payload.query, retrieval_model)
    with transaction.atomic():
        DatasetQuery.objects.create(
            dataset_id=dataset.id,
            content=json.dumps([{"content_type": "text_query", "content": payload.query}]),
            source="hit_testing",
            created_by_role=role,
            created_by=account_id,
        )
    return {"query": {"content": payload.query}, "records": search.records(dataset, hits)}
