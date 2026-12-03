"""Trace delivery [Hợp đồng: task names of Dify 1.20.0; what reaches a provider is measured, flow zs].

A finished message (or run) of an app whose tracing is on queues `tasks.trace_delivery_task.deliver_trace_event` with a
reference to it; the task builds the trace and hands it to the provider's exporter. An export that fails is tried again
(`retry_trace_export` with a job key that names the event kept in Redis, with a growing delay) up to
OPS_TRACE_EXPORT_MAX_ATTEMPTS times, then logged.

Agent application traces (OPS_AGENT_TRACE_ENABLED, off by default) keep their runs in application_trace_runs:
`reconcile_application_traces` deletes the runs older than OPS_AGENT_TRACE_RETENTION_DAYS with their invocations and span
batches (measured on Dify with seeded rows: 8 days old goes, 6 days 23 hours stays, whatever the state).
"""

import json
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


def _active_config(app):
    from apps.applications.models import TraceAppConfig

    tracing = json.loads(app.tracing) if app.tracing else {}
    provider = tracing.get("tracing_provider")
    if not tracing.get("enabled") or not provider:
        return None, None
    row = TraceAppConfig.objects.filter(app_id=app.id, tracing_provider=provider).first()
    if row is None or row.is_active is False:
        return None, None
    return provider, row.tracing_config or {}


def enqueue_message(app, message):
    """Queue the trace of a finished message when the app's tracing is on."""
    from django.db import transaction

    provider, _ = _active_config(app)
    if provider is None:
        return
    info = {"kind": "message", "app_id": str(app.id), "message_id": str(message.id)}
    transaction.on_commit(lambda: deliver_trace_event.delay(info))


def enqueue_workflow_run(app, run):
    """Queue the trace of a finished run of an app (a snippet or a pipeline is no app: it has no tracing)."""
    from django.db import transaction

    if getattr(app, "is_snippet", False) or getattr(app, "mode", "") == "rag-pipeline" or not hasattr(app, "tracing"):
        return
    provider, _ = _active_config(app)
    if provider is None:
        return
    info = {"kind": "workflow", "app_id": str(app.id), "workflow_run_id": str(run.id)}
    transaction.on_commit(lambda: deliver_trace_event.delay(info))


def _trace(file_info: dict):
    """(provider, config, trace) of a queued event, or None when there is nothing to send."""
    from apps.applications.models import App, Message

    from .trace import message_trace, workflow_trace

    app_id, message_id, run_id = file_info.get("app_id"), file_info.get("message_id"), file_info.get("workflow_run_id")
    app = App.objects.filter(id=app_id).first() if app_id else None
    if app is None:
        return None
    provider, cfg = _active_config(app)
    if provider is None:
        return None
    if file_info.get("kind") == "message":
        message = Message.objects.filter(id=message_id).first() if message_id else None
        return (provider, cfg, message_trace(app, message)) if message is not None else None
    if file_info.get("kind") == "workflow":
        from apps.workflows.models import WorkflowRun

        run = WorkflowRun.objects.filter(id=run_id).first() if run_id else None
        return (provider, cfg, workflow_trace(app, run)) if run is not None else None
    return None


def _export(file_info: dict, attempt: int):
    from django.conf import settings

    from .exporters import EXPORTERS

    found = _trace(file_info)
    if found is None:
        return
    provider, cfg, trace = found
    exporter = EXPORTERS.get(provider)
    if exporter is None:
        return
    try:
        exporter(cfg, trace)
    except Exception:  # noqa: BLE001 - a provider that refuses the export does not fail the task
        if attempt < settings.OPS_TRACE_EXPORT_MAX_ATTEMPTS:
            _retry_later(file_info, attempt + 1)
            return
        logger.exception("trace export to %s failed for app %s after %s attempts", provider, file_info.get("app_id"), attempt)


RETRY_KEY = "trace_export_retry:{}"
RETRY_KEEP = 24 * 3600


def _retry_later(file_info: dict, attempt: int):
    """Keep the event under a job key and queue the retry with that key [Hợp đồng: retry_trace_export takes one job key;
    measured on Dify: a key that names no job is ignored]."""
    import uuid

    from core import kv

    job_key = uuid.uuid4().hex
    kv.client().set(kv.key(RETRY_KEY.format(job_key)), json.dumps({"file_info": file_info, "attempt": attempt}), ex=RETRY_KEEP)
    retry_trace_export.apply_async((job_key,), countdown=min(2 ** (attempt - 1), 300))


@shared_task(name="tasks.trace_delivery_task.deliver_trace_event")
def deliver_trace_event(file_info: dict):
    _export(file_info, 1)


@shared_task(name="tasks.trace_delivery_task.retry_trace_export")
def retry_trace_export(job_key: str):
    from core import kv

    raw = kv.client().getdel(kv.key(RETRY_KEY.format(job_key))) if job_key else None
    if not raw:
        return None
    job = json.loads(raw)
    _export(job["file_info"], job["attempt"])
    return None


@shared_task(name="tasks.ops_trace_task.process_trace_tasks")
def process_trace_tasks(file_info: dict):
    """The former entry point of trace delivery: an event queued under this name is delivered the same way."""
    _export(file_info, 1)


@shared_task(name="tasks.trace_delivery_task.sweep_trace_payloads")
def sweep_trace_payloads():
    """Remove trace payloads kept for delivery. An event here carries references (app, message or run), never the
    payload itself, so nothing is ever kept and there is nothing to sweep (on Dify the job changes nothing a flow sees,
    flow zs)."""
    return None


@shared_task(name="tasks.application_trace_task.export_application_trace")
def export_application_trace(run_id: str):
    """Export an agent application trace run. Agent tracing (OPS_AGENT_TRACE_ENABLED) is off unless configured, and no
    route of the Community edition starts such a run (the collector route is an enterprise inner route, 404), so a run
    id that names no run is ignored."""
    from django.conf import settings

    from .models import ApplicationTraceRun

    # the run is looked up first: an id that is no UUID fails the task (on Dify: TracingStoreUnavailableError)
    found = ApplicationTraceRun.objects.filter(id=run_id).exists()
    if not settings.OPS_AGENT_TRACE_ENABLED or not found:
        return None
    logger.warning("agent application trace %s has no collector in this edition; left for the retention sweep", run_id)
    return None


@shared_task(name="tasks.application_trace_task.reconcile_application_traces")
def reconcile_application_traces():
    from datetime import timedelta

    from django.conf import settings
    from django.db import transaction

    from core.timefmt import utcnow

    from .models import ApplicationTraceBatch, ApplicationTraceInvocation, ApplicationTraceRun

    cutoff = utcnow() - timedelta(days=settings.OPS_AGENT_TRACE_RETENTION_DAYS)
    old = list(ApplicationTraceRun.objects.filter(created_at__lt=cutoff).values_list("id", flat=True))
    if not old:
        return 0
    with transaction.atomic():
        ApplicationTraceBatch.objects.filter(run_id__in=old).delete()
        ApplicationTraceInvocation.objects.filter(run_id__in=old).delete()
        ApplicationTraceRun.objects.filter(id__in=old).delete()
    return len(old)


def _telemetry_post(payload: dict) -> bool:
    """POST an event to TELEMETRY_ENDPOINT, or to TELEMETRY_FALLBACK_ENDPOINT when the first cannot be reached (any error
    answer is a failure, measured on Dify: a 404 from the primary sends nothing more). The endpoints are the operator's
    configuration, not user input: they are called directly, not through the SSRF proxy."""
    import httpx
    from django.conf import settings

    for url in (settings.TELEMETRY_ENDPOINT, settings.TELEMETRY_FALLBACK_ENDPOINT):
        if not url:
            continue
        try:
            resp = httpx.post(url, json=payload, timeout=settings.TELEMETRY_TIMEOUT_SECONDS)
        except httpx.HTTPError:
            continue
        return resp.status_code < 400
    return False


def _arch() -> str:
    import platform

    machine = platform.machine().lower()
    return {"aarch64": "arm64", "x86_64": "amd64"}.get(machine, machine)


def telemetry_event(event: str, setup, now) -> dict:
    import platform

    from django.conf import settings

    payload = {"event": event, "instance_id": setup.instance_id, "version": settings.APP_VERSION, "edition": "COMMUNITY",
               "deployment_type": "unknown", "schema_version": 1, "os": platform.system().lower(), "arch": _arch(),
               "sent_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    if event == "install":
        payload["installed_at"] = setup.setup_at.strftime("%Y-%m-%dT%H:%M:%SZ") if setup.setup_at else None
    return payload


@shared_task(name="community_telemetry.send_heartbeat")
def send_heartbeat():
    """The community telemetry of this instance [Hợp đồng: measured on Dify 1.20.0 with dify_setups seeded, flow zs and
    probes]: an "install" event once (install_reported_at), then a "heartbeat" when the last one is from an earlier UTC
    day (the beat runs every TELEMETRY_HEARTBEAT_INTERVAL_MINUTES). DISABLE_TELEMETRY, DO_NOT_TRACK or CI send nothing.
    A stamp is only written after its event was accepted."""
    import uuid

    from django.conf import settings

    from apps.system.models import Setup
    from core.timefmt import utcnow

    if settings.DISABLE_TELEMETRY or settings.DO_NOT_TRACK or settings.CI:
        return None
    setup = Setup.objects.first()
    if setup is None:
        return None
    if not setup.instance_id:
        setup.instance_id = str(uuid.uuid4())
        setup.save(update_fields=["instance_id"])
    now = utcnow()
    if setup.install_reported_at is None and _telemetry_post(telemetry_event("install", setup, now)):
        Setup.objects.filter(pk=setup.pk).update(install_reported_at=utcnow())
    if (setup.last_heartbeat_at is None or setup.last_heartbeat_at.date() < now.date()) and \
            _telemetry_post(telemetry_event("heartbeat", setup, now)):
        Setup.objects.filter(pk=setup.pk).update(last_heartbeat_at=utcnow())
    return None
