"""Jobs that index a document again from its data source [Hợp đồng: Celery task names and arguments of
Dify 1.20.0]: a crawled web page (sync_website_document_indexing_task) and a Notion page
(document_indexing_sync_task)."""

import json
import logging

from celery import shared_task

from apps.datasets.models import Document

logger = logging.getLogger(__name__)


@shared_task(name="tasks.sync_website_document_indexing_task.sync_website_document_indexing_task")
def sync_website_document_indexing_task(dataset_id: str, document_id: str):
    from apps.datasets.models import Dataset
    from apps.datasets.tasks import _record_index_struct
    from apps.indexing import runner

    document = Document.objects.filter(id=document_id, dataset_id=dataset_id).first()
    if document is None or document.data_source_type != "website_crawl":
        return
    dataset = Dataset.objects.filter(id=dataset_id).first()
    if dataset is not None:
        _record_index_struct(dataset)  # an updated document names the vector class, as in flows n and p (zb website-synced)
    Document.objects.filter(id=document.id).update(indexing_status="parsing")
    runner.run(document.id)


@shared_task(name="tasks.document_indexing_sync_task.document_indexing_sync_task")
def document_indexing_sync_task(dataset_id: str, document_id: str):
    """A Notion document whose page changed since it was indexed is read again (api.notion.com)."""
    from apps.indexing import runner

    from . import notion

    document = Document.objects.filter(id=document_id, dataset_id=dataset_id).first()
    if document is None or document.data_source_type != "notion_import":
        return
    info = json.loads(document.data_source_info or "{}")
    try:
        edited = notion.last_edited_time(document.tenant_id, info)
    except Exception:  # noqa: BLE001 - the page cannot be read: the document keeps its content
        logger.exception("notion page of document %s cannot be read", document_id)
        return
    if edited and edited == info.get("last_edited_time"):
        return
    info["last_edited_time"] = edited
    Document.objects.filter(id=document.id).update(data_source_info=json.dumps(info), indexing_status="parsing")
    runner.run(document.id)
