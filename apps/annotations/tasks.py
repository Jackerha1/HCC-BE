"""Background jobs of annotations (Celery; task names are Dify's). Job status lives in the key-value
store for the status routes: "waiting" when queued, "completed" or "error" (with error_msg) after."""

import logging

from celery import shared_task

from core import kv

logger = logging.getLogger(__name__)
JOB_TTL = 600


def job_key(kind: str, job_id: str) -> str:
    return f"{kind}_app_annotation_job_{job_id}"


def set_status(kind: str, job_id: str, status: str, error: str = ""):
    kv.set_json(job_key(kind, job_id), {"status": status, "error": error}, JOB_TTL)


def status(kind: str, job_id: str) -> dict | None:
    return kv.get_json(job_key(kind, job_id))


@shared_task(name="tasks.annotation.enable_annotation_reply_task.enable_annotation_reply_task")
def enable_annotation_reply_task(job_id: str, app_id: str, account_id: str, score_threshold: float, provider: str, model: str):
    from apps.applications.models import App

    from . import index
    from .models import AppAnnotationSetting, MessageAnnotation

    try:
        app = App.objects.get(id=app_id)
        binding = index.binding_for(provider, model)
        setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
        if setting is not None and str(setting.collection_binding_id) != str(binding.id):
            index.remove_app(app, setting)
        if setting is None:
            setting = AppAnnotationSetting.objects.create(app_id=app_id, score_threshold=score_threshold, collection_binding_id=binding.id,
                                                          created_user_id=account_id, updated_user_id=account_id)
        else:
            setting.score_threshold, setting.collection_binding_id, setting.updated_user_id = score_threshold, binding.id, account_id
            setting.save()
        index.add(app, setting, list(MessageAnnotation.objects.filter(app_id=app_id)))
        set_status("enable", job_id, "completed")
    except Exception as exc:  # noqa: BLE001 - reported through the status route
        logger.exception("enable annotation reply failed")
        set_status("enable", job_id, "error", str(exc))


@shared_task(name="tasks.annotation.disable_annotation_reply_task.disable_annotation_reply_task")
def disable_annotation_reply_task(job_id: str, app_id: str):
    from apps.applications.models import App

    from . import index
    from .models import AppAnnotationSetting

    try:
        app = App.objects.get(id=app_id)
        setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
        if setting is not None:
            index.remove_app(app, setting)
            setting.delete()
        set_status("disable", job_id, "completed")
    except Exception as exc:  # noqa: BLE001
        logger.exception("disable annotation reply failed")
        set_status("disable", job_id, "error", str(exc))


@shared_task(name="tasks.annotation.add_annotation_to_index_task.add_annotation_to_index_task")
def add_annotation_to_index_task(annotation_id: str, app_id: str):
    _reindex([annotation_id], app_id)


@shared_task(name="tasks.annotation.update_annotation_to_index_task.update_annotation_to_index_task")
def update_annotation_to_index_task(annotation_id: str, app_id: str):
    _reindex([annotation_id], app_id)


@shared_task(name="tasks.annotation.delete_annotation_index_task.delete_annotation_index_task")
def delete_annotation_index_task(annotation_ids: list[str], app_id: str):
    from . import index
    from .models import AppAnnotationSetting

    setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
    if setting is not None:
        index.remove(setting, annotation_ids)


def _reindex(annotation_ids: list[str], app_id: str):
    from apps.applications.models import App

    from . import index
    from .models import AppAnnotationSetting, MessageAnnotation

    setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
    if setting is None:
        return
    rows = list(MessageAnnotation.objects.filter(id__in=annotation_ids))
    index.remove(setting, annotation_ids)
    index.add(App.objects.get(id=app_id), setting, rows)


@shared_task(name="tasks.annotation.batch_import_annotations_task.batch_import_annotations_task")
def batch_import_annotations_task(job_id: str, rows: list[dict], app_id: str, tenant_id: str, account_id: str):
    from apps.applications.models import App

    from . import index
    from .models import AppAnnotationSetting, MessageAnnotation

    try:
        created = [MessageAnnotation.objects.create(app_id=app_id, question=row["question"], content=row["answer"], account_id=account_id)
                   for row in rows]
        setting = AppAnnotationSetting.objects.filter(app_id=app_id).first()
        if setting is not None:
            index.add(App.objects.get(id=app_id), setting, created)
        set_status("batch_import", job_id, "completed")
    except Exception as exc:  # noqa: BLE001
        logger.exception("annotation batch import failed")
        set_status("batch_import", job_id, "error", str(exc))
