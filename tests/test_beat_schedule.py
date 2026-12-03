"""The beat schedule: entry names, tasks and periods as Dify 1.20.0 schedules them (flow zo compares them per switch set)."""

import importlib

DEFAULT = {
    "batch_update_api_token_last_used": ("0:30:00", "schedule.update_api_token_last_used_task.batch_update_api_token_last_used"),
    "check_upgradable_plugin_task": (
        "<crontab: */15 * * * * (m/h/dM/MY/d)>",
        "schedule.check_upgradable_plugin_task.check_upgradable_plugin_task",
    ),
    "clean_oauth_access_tokens_task": (
        "<crontab: 0 5 */1 * * (m/h/dM/MY/d)>",
        "schedule.clean_oauth_access_tokens_task.clean_oauth_access_tokens_task",
    ),
    "community_telemetry_heartbeat": ("0:30:00", "community_telemetry.send_heartbeat"),
    "conversation_cleanup_sweeper": ("0:05:00", "tasks.delete_conversation_task.sweep_deleted_conversations"),
    "evaluation-run-reconciler": ("0:01:00", "tasks.evaluation_task.reconcile_stale_evaluation_runs"),
    "human_input_form_timeout": ("0:01:00", "human_input_form_timeout.check_and_resume"),
    "sweep_trace_payloads": ("<crontab: 30 3 * * * (m/h/dM/MY/d)>", "tasks.trace_delivery_task.sweep_trace_payloads"),
    "trigger_provider_refresh": ("0:01:00", "schedule.trigger_provider_refresh_task.trigger_provider_refresh"),
    "workflow_schedule_task": ("0:01:00", "schedule.workflow_schedule_task.poll_workflow_schedules"),
}
SWITCHED_ON = {
    "clean_embedding_cache_task": (
        "<crontab: 0 2 */1 * * (m/h/dM/MY/d)>",
        "schedule.clean_embedding_cache_task.clean_embedding_cache_task",
    ),
    "clean_messages": ("<crontab: 0 4 */1 * * (m/h/dM/MY/d)>", "schedule.clean_messages.clean_messages"),
    "clean_unused_datasets_task": (
        "<crontab: 0 3 */1 * * (m/h/dM/MY/d)>",
        "schedule.clean_unused_datasets_task.clean_unused_datasets_task",
    ),
    "clean_workflow_runlogs_precise": (
        "<crontab: 0 2 * * * (m/h/dM/MY/d)>",
        "schedule.clean_workflow_runlogs_precise.clean_workflow_runlogs_precise",
    ),
    "clean_workflow_runs_task": ("<crontab: 0 0 * * * (m/h/dM/MY/d)>", "schedule.clean_workflow_runs_task.clean_workflow_runs_task"),
    "create_tidb_serverless_task": (
        "<crontab: 0 * * * * (m/h/dM/MY/d)>",
        "schedule.create_tidb_serverless_task.create_tidb_serverless_task",
    ),
    "datasets-queue-monitor": ("0:30:00", "schedule.queue_monitor_task.queue_monitor_task"),
    "mail_clean_document_notify_task": (
        "<crontab: 0 10 * * 1 (m/h/dM/MY/d)>",
        "schedule.mail_clean_document_notify_task.mail_clean_document_notify_task",
    ),
    "update_tidb_serverless_status_task": ("0:10:00", "schedule.update_tidb_serverless_status_task.update_tidb_serverless_status_task"),
}
SWITCHES = [
    "ENABLE_CLEAN_EMBEDDING_CACHE_TASK",
    "ENABLE_CLEAN_UNUSED_DATASETS_TASK",
    "ENABLE_DATASETS_QUEUE_MONITOR",
    "ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK",
    "ENABLE_CLEAN_MESSAGES",
    "ENABLE_CREATE_TIDB_SERVERLESS_TASK",
    "ENABLE_UPDATE_TIDB_SERVERLESS_STATUS_TASK",
    "ENABLE_WORKFLOW_RUN_CLEANUP_TASK",
    "ENABLE_HUMAN_INPUT_TIMEOUT_TASK",
    "ENABLE_TRACE_PAYLOAD_SWEEP_TASK",
    "ENABLE_EVALUATION_RUN_RECONCILER",
    "ENABLE_CLEAN_OAUTH_ACCESS_TOKENS_TASK",
    "ENABLE_TRIGGER_PROVIDER_REFRESH_TASK",
    "ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK",
    "ENABLE_API_TOKEN_LAST_USED_UPDATE_TASK",
    "ENABLE_CONVERSATION_CLEANUP_TASK",
    "ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK",
    "WORKFLOW_LOG_CLEANUP_ENABLED",
]


def _schedule(monkeypatch, **values):
    settings_module = importlib.import_module("config.settings")
    for name, value in values.items():
        monkeypatch.setattr(settings_module, name, value)
    return {name: (str(entry["schedule"]), entry["task"]) for name, entry in settings_module._beat_schedule().items()}


def test_default_switches(monkeypatch):
    defaults = {
        "ENABLE_CLEAN_EMBEDDING_CACHE_TASK": False,
        "ENABLE_CLEAN_UNUSED_DATASETS_TASK": False,
        "ENABLE_DATASETS_QUEUE_MONITOR": False,
        "ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK": False,
        "ENABLE_CLEAN_MESSAGES": False,
        "ENABLE_CREATE_TIDB_SERVERLESS_TASK": False,
        "ENABLE_UPDATE_TIDB_SERVERLESS_STATUS_TASK": False,
        "ENABLE_WORKFLOW_RUN_CLEANUP_TASK": False,
        "WORKFLOW_LOG_CLEANUP_ENABLED": False,
        "MARKETPLACE_ENABLED": True,
        "CELERY_BEAT_SCHEDULER_TIME": 1,
    }
    assert _schedule(monkeypatch, **defaults) == DEFAULT


def test_all_switches_on(monkeypatch):
    on = {name: True for name in SWITCHES}
    assert _schedule(monkeypatch, MARKETPLACE_ENABLED=True, CELERY_BEAT_SCHEDULER_TIME=1, QUEUE_MONITOR_INTERVAL=30, **on) == {
        **DEFAULT,
        **SWITCHED_ON,
    }


def test_all_switches_off_keeps_the_heartbeat(monkeypatch):
    off = {name: False for name in SWITCHES}
    assert _schedule(monkeypatch, MARKETPLACE_ENABLED=True, **off) == {
        "community_telemetry_heartbeat": DEFAULT["community_telemetry_heartbeat"]
    }


def test_periods_follow_their_settings(monkeypatch):
    on = {name: True for name in SWITCHES}
    got = _schedule(
        monkeypatch,
        MARKETPLACE_ENABLED=True,
        CELERY_BEAT_SCHEDULER_TIME=3,
        QUEUE_MONITOR_INTERVAL=12,
        API_TOKEN_LAST_USED_UPDATE_INTERVAL=7,
        CONVERSATION_CLEANUP_TASK_INTERVAL=9,
        HUMAN_INPUT_TIMEOUT_TASK_INTERVAL=3,
        TRIGGER_PROVIDER_REFRESH_INTERVAL=4,
        WORKFLOW_SCHEDULE_POLLER_INTERVAL=2,
        TELEMETRY_HEARTBEAT_INTERVAL_MINUTES=45,
        **on,
    )
    assert got["batch_update_api_token_last_used"][0] == "0:07:00"
    assert got["clean_embedding_cache_task"][0] == "<crontab: 0 2 */3 * * (m/h/dM/MY/d)>"
    assert got["clean_oauth_access_tokens_task"][0] == "<crontab: 0 5 */3 * * (m/h/dM/MY/d)>"
    assert got["datasets-queue-monitor"][0] == "0:12:00"
    assert got["human_input_form_timeout"][0] == "0:03:00"
    assert got["community_telemetry_heartbeat"][0] == "0:45:00"
    assert got["workflow_schedule_task"][0] == "0:02:00"


def test_no_marketplace_no_upgrade_check(monkeypatch):
    assert "check_upgradable_plugin_task" not in _schedule(monkeypatch, MARKETPLACE_ENABLED=False)
