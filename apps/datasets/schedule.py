"""Scheduled jobs of the knowledge base (beat entries are added in config/settings.py when their
ENABLE_* switch is on, as in Dify 1.20.0, where all four are off by default)."""

import logging
from collections import defaultdict
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction

from core import kv, mail
from core.timefmt import utcnow

from .models import Dataset, DatasetAutoDisableLog, DatasetQuery, Document, Embedding

logger = logging.getLogger(__name__)
BATCH = 1000
INDEXING_QUEUE = "dataset"


@shared_task(name="schedule.clean_embedding_cache_task.clean_embedding_cache_task")
def clean_embedding_cache_task():
    """Drop cached document embeddings older than PLAN_SANDBOX_CLEAN_DAY_SETTING days."""
    cutoff = utcnow() - timedelta(days=settings.PLAN_SANDBOX_CLEAN_DAY_SETTING)
    total = 0
    while True:
        ids = list(Embedding.objects.filter(created_at__lt=cutoff).values_list("id", flat=True)[:BATCH])
        if not ids:
            break
        total += Embedding.objects.filter(id__in=ids).delete()[0]
    logger.info("clean embedding cache: %d rows removed", total)
    return total


def _unused(cutoff) -> list[Dataset]:
    """Knowledge bases older than the cutoff, not queried since, whose enabled documents were all last changed before it."""
    recent = set(DatasetQuery.objects.filter(created_at__gte=cutoff).values_list("dataset_id", flat=True))
    out = []
    for dataset in Dataset.objects.filter(created_at__lt=cutoff).exclude(id__in=recent):
        enabled = Document.objects.filter(dataset_id=dataset.id, enabled=True, archived=False)
        if enabled.exists() and not enabled.filter(updated_at__gte=cutoff).exists():
            out.append(dataset)
    return out


@shared_task(name="schedule.clean_unused_datasets_task.clean_unused_datasets_task")
def clean_unused_datasets_task():
    """Disable the documents of knowledge bases nobody queried for PLAN_SANDBOX_CLEAN_DAY_SETTING days: every enabled
    document (whatever its indexing state) is turned off and logged for the weekly notice, and the dataset's vector
    index is dropped (flow zo)."""
    from apps.vdb import weaviate

    cutoff = utcnow() - timedelta(days=settings.PLAN_SANDBOX_CLEAN_DAY_SETTING)
    disabled = 0
    for dataset in _unused(cutoff):
        documents = list(Document.objects.filter(dataset_id=dataset.id, enabled=True, archived=False))
        with transaction.atomic():
            for document in documents:
                Document.objects.filter(id=document.id).update(enabled=False)
                DatasetAutoDisableLog.objects.create(tenant_id=dataset.tenant_id, dataset_id=dataset.id, document_id=document.id)
        if dataset.indexing_technique == "high_quality":
            weaviate.drop_class(weaviate.class_name(dataset))
        disabled += len(documents)
    logger.info("clean unused datasets: %d documents disabled", disabled)
    return disabled


@shared_task(name="schedule.mail_clean_document_notify_task.mail_clean_document_notify_task")
def mail_clean_document_notify_task():
    """Mark the documents disabled since the last notice as notified. The notice mail goes to workspaces on a
    billing plan only: the Community edition (billing off) sends none (flow zo)."""
    if not settings.BILLING_ENABLED:
        updated = DatasetAutoDisableLog.objects.filter(notified=False).update(notified=True)
        return updated
    from apps.accounts.models import Account
    from apps.workspaces.models import TenantAccountJoin

    logs = list(DatasetAutoDisableLog.objects.filter(notified=False))
    by_tenant: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for log in logs:
        by_tenant[str(log.tenant_id)][str(log.dataset_id)] += 1
    for tenant_id, counts in by_tenant.items():
        join = TenantAccountJoin.objects.filter(tenant_id=tenant_id, role="owner").first()
        owner = Account.objects.filter(id=join.account_id).first() if join else None
        if owner is None:
            continue
        names = dict(Dataset.objects.filter(id__in=list(counts)).values_list("id", "name"))
        items = [{"name": names.get(dataset_id, dataset_id), "count": count} for dataset_id, count in counts.items()]
        subject, body = mail.render("document-disabled", owner.interface_language, {"datasets": items,
                                                                                  "days": settings.PLAN_SANDBOX_CLEAN_DAY_SETTING})
        mail.send(owner.email, subject, body)
    DatasetAutoDisableLog.objects.filter(id__in=[log.id for log in logs]).update(notified=True)
    return len(logs)


@shared_task(name="schedule.queue_monitor_task.queue_monitor_task")
def queue_monitor_task():
    """Alert QUEUE_MONITOR_ALERT_EMAILS when the indexing queue holds QUEUE_MONITOR_THRESHOLD tasks or more (zo: a
    threshold of 0 alerts on an empty queue)."""
    size = int(kv.client().llen(INDEXING_QUEUE) or 0)
    threshold = settings.QUEUE_MONITOR_THRESHOLD
    if size < threshold:
        return size
    for address in [a.strip() for a in (settings.QUEUE_MONITOR_ALERT_EMAILS or "").split(",") if a.strip()]:
        subject, body = mail.render("queue-monitor", None, {"queue": INDEXING_QUEUE, "size": size, "threshold": threshold})
        mail.send(address, subject, body)
    return size
