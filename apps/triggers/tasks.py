"""Celery tasks of triggers, under Dify's task names [Hợp đồng: task names]:
  schedule.workflow_schedule_task.poll_workflow_schedules   beat: start the schedule plans that are due
  tasks.workflow_schedule_tasks.run_schedule_trigger        run one schedule plan's workflow
  tasks.async_workflow_tasks.execute_workflow_{team,professional,sandbox}
                                                            run a logged trigger (queue by plan; the
                                                            Community edition uses team)
  tasks.trigger_processing_tasks.dispatch_triggered_workflows_async, trigger refresh tasks
                                                            plugin triggers: nothing to do without
                                                            trigger plugins

Measured on Dify 1.20.0 (flow yd-triggers): a due plan of an enabled trigger of a published app runs
the workflow as the app's creator (triggered_from schedule), logs it like a webhook run and moves
next_run_at to the next time of the cron expression; a disabled trigger's plan only moves on.
"""

from celery import shared_task
from django.conf import settings

from core.timefmt import utcnow

from . import services
from .models import AppTrigger, WorkflowSchedulePlan


@shared_task(name="tasks.async_workflow_tasks.execute_workflow_team")
def execute_workflow_team(log_id: str):
    services.execute_logged(log_id)


@shared_task(name="tasks.async_workflow_tasks.execute_workflow_professional")
def execute_workflow_professional(log_id: str):
    services.execute_logged(log_id)


@shared_task(name="tasks.async_workflow_tasks.execute_workflow_sandbox")
def execute_workflow_sandbox(log_id: str):
    services.execute_logged(log_id)


@shared_task(name="tasks.workflow_schedule_tasks.run_schedule_trigger")
def run_schedule_trigger(schedule_id: str):
    from apps.applications.models import App
    from apps.workflows import drafts

    plan = WorkflowSchedulePlan.objects.filter(id=schedule_id).first()
    app = App.objects.filter(id=plan.app_id).first() if plan else None
    published = drafts.get_published(app) if app else None
    if plan is None or app is None or published is None:
        return
    log = services.log_run(app, published, plan.node_id, "trigger-schedule", "schedule", {}, "account", str(app.created_by))
    result = execute_workflow_team.apply_async(args=[str(log.id)], queue=services.QUEUE)
    log.celery_task_id = result.id
    log.save(update_fields=["celery_task_id"])


@shared_task(name="schedule.workflow_schedule_task.poll_workflow_schedules")
def poll_workflow_schedules():
    now = utcnow().replace(tzinfo=None)
    due = WorkflowSchedulePlan.objects.filter(next_run_at__lte=now).order_by("next_run_at")[: settings.WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE]
    dispatched = 0
    for plan in due:
        trigger = AppTrigger.objects.filter(app_id=plan.app_id, node_id=plan.node_id).first()
        plan.next_run_at = services.next_run(plan.cron_expression, plan.timezone)
        plan.save(update_fields=["next_run_at"])
        if trigger is None or trigger.status != "enabled":
            continue
        limit = settings.WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK
        if limit and dispatched >= limit:
            continue
        run_schedule_trigger.delay(str(plan.id))
        dispatched += 1


@shared_task(name="tasks.trigger_processing_tasks.dispatch_triggered_workflows_async")
def dispatch_triggered_workflows_async(*args, **kwargs):
    """Plugin trigger events: HCC-BE has no trigger plugins, so there is nothing to dispatch."""
    return None


@shared_task(name="schedule.trigger_provider_refresh_task.trigger_provider_refresh")
def trigger_provider_refresh():
    return None


@shared_task(name="tasks.trigger_subscription_refresh_tasks.trigger_subscription_refresh")
def trigger_subscription_refresh(*args, **kwargs):
    return None
