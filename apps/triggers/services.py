"""Triggers of workflow apps: webhook ids kept with the draft, the app's trigger rows and schedule plans
written at publish, webhook calls, the debug listener, and the runs triggers start.

Measured on Dify 1.20.0 (flow yd-triggers):
- syncing a draft with a trigger-webhook node gives the node a webhook id (24 URL-safe characters)
  that stays the same across drafts and versions; the app's trigger list stays empty until publish
- publish writes one app trigger per trigger node (status enabled, kept on republish) and, for a
  trigger-schedule node, a schedule plan with the cron expression, time zone and next run time
- a webhook call checks the method, the content type and the required body fields, answers the
  node's status code and body (default 200 {"message": "Webhook processed successfully",
  "status": "success"}), then runs the published workflow in the background (queue workflow_team)
  as the end user DEFAULT-USER and logs it in workflow_trigger_logs; an unknown webhook, a disabled
  trigger or an app not yet published answers the plain 404 page
- the debug URL only works while the draft listens (draft/trigger/run); otherwise 409
"""

import json
import secrets
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from croniter import croniter
from django.conf import settings

from core import kv
from core.timefmt import utcnow

from .models import AppTrigger, WorkflowSchedulePlan, WorkflowTriggerLog, WorkflowWebhookTrigger

TRIGGER_TYPES = ("trigger-webhook", "trigger-schedule", "trigger-plugin")
QUEUE = "workflow_team"
DEBUG_TTL = 300
WEEKDAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def trigger_nodes(graph: dict) -> list:
    return [n for n in graph.get("nodes") or [] if (n.get("data") or {}).get("type") in TRIGGER_TYPES]


def new_webhook_id() -> str:
    return secrets.token_urlsafe(18)


def sync_webhooks(app, graph: dict, account_id):
    """Each trigger-webhook node of the draft keeps one webhook row; rows of removed nodes go."""
    wanted = {n["id"] for n in trigger_nodes(graph) if n["data"].get("type") == "trigger-webhook"}
    rows = {r.node_id: r for r in WorkflowWebhookTrigger.objects.filter(app_id=app.id)}
    for node_id, row in rows.items():
        if node_id not in wanted:
            row.delete()
    for node_id in wanted - set(rows):
        WorkflowWebhookTrigger.objects.create(app_id=app.id, node_id=node_id, tenant_id=app.tenant_id, webhook_id=new_webhook_id(),
                                              created_by=account_id)


def _time_of_day(text: str) -> tuple[int, int]:
    """"3:00 AM" -> (3, 0)."""
    clock, _, half = (text or "12:00 AM").partition(" ")
    hour_text, _, minute_text = clock.partition(":")
    hour, minute = int(hour_text or 0) % 12, int(minute_text or 0)
    if half.upper() == "PM":
        hour += 12
    return hour, minute


def cron_of(data: dict) -> str:
    if data.get("mode") == "cron" or not data.get("frequency"):
        return str(data.get("cron_expression") or "")
    visual = data.get("visual_config") or {}
    frequency = data.get("frequency")
    if frequency == "hourly":
        return f"{int(visual.get('on_minute') or 0)} * * * *"
    hour, minute = _time_of_day(visual.get("time") or "12:00 AM")
    if frequency == "weekly":
        days = ",".join(str(WEEKDAYS.get(d, 0)) for d in visual.get("weekdays") or ["sun"])
        return f"{minute} {hour} * * {days}"
    if frequency == "monthly":
        days = ",".join(str(d) for d in visual.get("monthly_days") or [1])
        return f"{minute} {hour} {days} * *"
    return f"{minute} {hour} * * *"


def next_run(cron: str, timezone: str, after: datetime | None = None) -> datetime | None:
    try:
        zone = ZoneInfo(timezone or "UTC")
        base = (after or datetime.now(UTC)).astimezone(zone)
        return croniter(cron, base).get_next(datetime).astimezone(UTC).replace(tzinfo=None)
    except (ValueError, KeyError):
        return None


def on_publish(app, workflow):
    """The app's trigger rows and schedule plans follow the published graph."""
    graph = json.loads(workflow.graph or "{}")
    nodes = {n["id"]: n["data"] for n in trigger_nodes(graph)}
    existing = {t.node_id: t for t in AppTrigger.objects.filter(app_id=app.id)}
    now = utcnow()
    for node_id, row in existing.items():
        if node_id not in nodes:
            row.delete()
    for node_id, data in nodes.items():
        row = existing.get(node_id)
        if row is None:
            AppTrigger.objects.create(tenant_id=app.tenant_id, app_id=app.id, node_id=node_id, trigger_type=data["type"],
                                      title=data.get("title") or "", provider_name=data.get("provider_name") or "", status="enabled",
                                      updated_at=now)
        else:
            row.title, row.trigger_type = data.get("title") or "", data["type"]
            row.save(update_fields=["title", "trigger_type"])
    plans = {p.node_id: p for p in WorkflowSchedulePlan.objects.filter(app_id=app.id)}
    for node_id, plan in plans.items():
        if nodes.get(node_id, {}).get("type") != "trigger-schedule":
            plan.delete()
    for node_id, data in nodes.items():
        if data["type"] != "trigger-schedule":
            continue
        cron, zone = cron_of(data), data.get("timezone") or "UTC"
        plan = plans.get(node_id) or WorkflowSchedulePlan(app_id=app.id, node_id=node_id, tenant_id=app.tenant_id)
        plan.cron_expression, plan.timezone, plan.next_run_at = cron, zone, next_run(cron, zone)
        plan.updated_at = now
        plan.save()


def trigger_entity(row: AppTrigger) -> dict:
    return {"created_at": row.created_at.isoformat() if row.created_at else None, "icon": "", "id": str(row.id), "node_id": row.node_id,
            "provider_name": row.provider_name or "", "status": row.status, "title": row.title, "trigger_type": row.trigger_type,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def webhook_entity(row: WorkflowWebhookTrigger) -> dict:
    base = (settings.TRIGGER_URL or "").rstrip("/")
    return {"created_at": row.created_at.isoformat() if row.created_at else None, "id": str(row.id), "node_id": row.node_id,
            "webhook_debug_url": f"{base}/triggers/webhook-debug/{row.webhook_id}", "webhook_id": row.webhook_id,
            "webhook_url": f"{base}/triggers/webhook/{row.webhook_id}"}


# ---------------------------------------------------------------------------- runs


def log_run(app, workflow, root_node_id: str, trigger_type: str, trigger_from: str, inputs: dict, created_by_role: str, created_by: str,
            metadata: dict | None = None) -> WorkflowTriggerLog:
    data: dict = {"app_id": str(app.id), "files": [], "inputs": inputs, "root_node_id": root_node_id, "tenant_id": str(app.tenant_id),
            "trigger_from": trigger_from, "trigger_metadata": None, "trigger_type": trigger_type,
            "workflow_id": str(workflow.id) if trigger_from != "schedule" else None}
    return WorkflowTriggerLog.objects.create(
        tenant_id=app.tenant_id, app_id=app.id, workflow_id=workflow.id, root_node_id=root_node_id,
        trigger_metadata=json.dumps(metadata or {}), trigger_type=trigger_type, trigger_data=json.dumps(data, ensure_ascii=False),
        inputs=json.dumps(inputs, ensure_ascii=False), status="queued", queue_name=QUEUE, retry_count=0, created_by_role=created_by_role,
        created_by=created_by)


def execute_logged(log_id: str):
    """Run the workflow of a trigger log (in a worker) and record the outcome in the log."""
    import time

    from apps.applications.models import App
    from apps.service_api.auth import end_user
    from apps.workflows import runner
    from apps.workflows.models import Workflow

    log = WorkflowTriggerLog.objects.get(id=log_id)
    app = App.objects.get(id=log.app_id)
    workflow = Workflow.objects.get(id=log.workflow_id)
    inputs = json.loads(log.inputs or "{}")
    log.status, log.triggered_at = "running", utcnow()
    log.save(update_fields=["status", "triggered_at"])
    triggered_from = {"trigger-webhook": "webhook", "trigger-schedule": "schedule", "trigger-plugin": "plugin"}[log.trigger_type]
    if log.created_by_role == "end_user":
        user = end_user(app, "DEFAULT-USER", "trigger")
        spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=workflow, inputs=inputs, end_user=user,
                              user_ref=user.session_id, invoke_from="trigger", triggered_from=triggered_from, root_node_id=log.root_node_id,
                              app_log_from="service-api")
    else:
        spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=workflow, inputs=inputs, account_id=log.created_by,
                              user_ref=log.created_by, invoke_from="trigger", triggered_from=triggered_from, root_node_id=log.root_node_id,
                              app_log_from="service-api")
    started = time.perf_counter()
    final = runner.run_blocking(runner.RunStream(spec))
    data = final.get("data") or {}
    log.workflow_run_id = final.get("workflow_run_id") or data.get("id")
    log.status = data.get("status") or "failed"
    log.outputs = json.dumps(data.get("outputs") or {}, ensure_ascii=False)
    log.error = data.get("error")
    log.elapsed_time = round(time.perf_counter() - started, 6)
    log.total_tokens = data.get("total_tokens") or 0
    log.finished_at = utcnow()
    log.save()


# ---------------------------------------------------------------------------- debug listener


def _listen_key(app_id, node_id) -> str:
    return f"trigger_debug_listen:{app_id}:{node_id}"


def _event_key(app_id, node_id) -> str:
    return f"trigger_debug_event:{app_id}:{node_id}"


def listen(app_id, node_ids: list):
    for node_id in node_ids:
        kv.set_json(_listen_key(app_id, node_id), {"at": datetime.now(UTC).isoformat()}, DEBUG_TTL)


def listening(app_id, node_id) -> bool:
    return kv.get_json(_listen_key(app_id, node_id)) is not None


def push_event(app_id, node_id, inputs: dict):
    """One debug call ends the listening; the draft run then takes the event (yd: a second call answers 409)."""
    kv.set_json(_event_key(app_id, node_id), inputs, DEBUG_TTL)
    kv.delete(_listen_key(app_id, node_id))


def take_event(app_id, node_ids: list) -> tuple[str, dict] | None:
    for node_id in node_ids:
        event = kv.get_json(_event_key(app_id, node_id))
        if event is not None:
            kv.delete(_event_key(app_id, node_id))
            kv.delete(_listen_key(app_id, node_id))
            return node_id, event
    return None
