"""Flow (zz-jobs): the jobs that no route of the Community edition starts, each run by name on the target (the
"run a job" step) against rows seeded in workspace B, and checked through the task state and the rows it changes.

  evaluation  reconcile_stale_evaluation_runs on running and pending runs with old, recent and missing heartbeats,
              with the default lease and EVALUATION_RUN_LEASE_TIMEOUT=60; run_evaluation with payloads that fail
              validation and with a run that does not exist (the evaluation console answers 404 in this edition)
  archive     the deletion and download jobs of the workflow run archive with the default configuration
  im          reconcile_im_contacts_task on a missing run, a scope other than the workspace, every run status and a
              workspace without an IM channel
  trace       the enterprise telemetry envelope, the former trace entry point, a retry key that names no job, and the
              agent trace export of a run that does not exist
Every row the flow adds is deleted at the end (and before it starts, after an aborted run).
"""

from paritylib import jobs

ACTIONS = dict(jobs.ACTIONS)
CFG = "aaaaaaaa-0000-4000-8000-0000000000c1"
APP = "aaaaaaaa-0000-4000-8000-0000000000a1"
RUNS = {"stale": "aaaaaaaa-0000-4000-8000-0000000000e1", "recent": "aaaaaaaa-0000-4000-8000-0000000000e2",
        "pending": "aaaaaaaa-0000-4000-8000-0000000000e3", "no-heartbeat": "aaaaaaaa-0000-4000-8000-0000000000e4",
        "completed": "aaaaaaaa-0000-4000-8000-0000000000e5", "odd-type": "aaaaaaaa-0000-4000-8000-0000000000e6"}
MISSING = "aaaaaaaa-0000-4000-8000-0000000000ff"
BUNDLES = ["aaaaaaaa-0000-4000-8000-0000000000b1", "aaaaaaaa-0000-4000-8000-0000000000b2"]
CHANNEL, SYNC = "aaaaaaaa-0000-4000-8000-0000000000d1", "aaaaaaaa-0000-4000-8000-0000000000d2"
UTC_NOW = "timezone('utc', now())"


def _in(ids) -> str:
    return ", ".join(f"'{i}'" for i in ids)


def cleanup(c):
    jobs.sql(c, f"delete from evaluation_run_items where evaluation_run_id in ({_in(RUNS.values())}); "
                f"delete from evaluation_runs where id in ({_in(RUNS.values())}); delete from evaluation_configurations where id = '{CFG}'")
    jobs.sql(c, f"delete from workflow_run_archive_bundles where id in ({_in(BUNDLES)})")
    jobs.sql(c, f"delete from human_input_im_sync_results where sync_run_id = '{SYNC}'; "
                f"delete from human_input_im_sync_runs where id = '{SYNC}'; delete from human_input_im_channels where id = '{CHANNEL}'")


def evaluation(c, tenant: str, account: str):
    c.step("evaluation:seed")
    jobs.sql(c, f"insert into evaluation_configurations (id, tenant_id, target_type, target_id, created_by, updated_by) "
                f"values ('{CFG}', '{tenant}', 'app', '{APP}', '{account}', '{account}')")
    # the target types the job accepts are apps, snippets and knowledge_base (any other one fails the whole job)
    seeds = {"stale": ("apps", "running", f"{UTC_NOW} - interval '2 hours'"),
             "recent": ("snippets", "running", f"{UTC_NOW} - interval '90 seconds'"),
             "pending": ("knowledge_base", "pending", f"{UTC_NOW} - interval '2 hours'"),
             "no-heartbeat": ("apps", "running", "null"), "completed": ("apps", "completed", f"{UTC_NOW} - interval '2 hours'")}
    for name, (kind, status, heartbeat) in seeds.items():
        jobs.sql(c, "insert into evaluation_runs (id, tenant_id, target_type, target_id, evaluation_config_id, config_snapshot, status, "
                    "created_by, started_at, heartbeat_at, total_items, completed_items, progress_rate, execution_token, celery_task_id) "
                    f"values ('{RUNS[name]}', '{tenant}', '{kind}', '{APP}', '{CFG}', '{{}}', '{status}', '{account}', "
                    f"{UTC_NOW} - interval '3 hours', {heartbeat}, 3, 1, 0.33, '{RUNS[name]}', 'parity-{name}')")
    rows = [{"table": "evaluation_runs", "column": "id", "ids": list(RUNS.values()),
             "columns": ["id", "target_type", "status", "error", "total_items", "completed_items", "failed_items", "progress_rate",
                         "metrics_summary", "execution_token", "celery_task_id"]}]
    c.state("evaluation:seeded", rows=rows)
    c.step("evaluation:reconcile")
    jobs.job(c, "tasks.evaluation_task.reconcile_stale_evaluation_runs")
    c.state("evaluation:reconciled", rows=rows)
    jobs.job(c, "tasks.evaluation_task.reconcile_stale_evaluation_runs", env={"EVALUATION_RUN_LEASE_TIMEOUT": "60"})
    c.state("evaluation:reconciled-short-lease", rows=rows)
    c.step("evaluation:odd-type")
    jobs.sql(c, "insert into evaluation_runs (id, tenant_id, target_type, target_id, evaluation_config_id, config_snapshot, status, "
                f"created_by, started_at, heartbeat_at) values ('{RUNS['odd-type']}', '{tenant}', 'app', '{APP}', '{CFG}', '{{}}', "
                f"'running', '{account}', {UTC_NOW} - interval '3 hours', {UTC_NOW} - interval '2 hours')")
    jobs.job(c, "tasks.evaluation_task.reconcile_stale_evaluation_runs")
    c.state("evaluation:odd-type", rows=rows)
    jobs.sql(c, f"delete from evaluation_runs where id = '{RUNS['odd-type']}'")
    c.step("evaluation:run")
    payload = {"evaluation_run_id": MISSING, "tenant_id": tenant, "target_type": "app", "target_id": APP,
               "evaluation_model_provider": "langgenius/openai_api_compatible/openai_api_compatible", "evaluation_model": "gemma",
               "input_list": [{"index": 0, "inputs": {"q": "Xin chào"}, "expected_output": "Chào bạn"}]}
    jobs.job(c, "tasks.evaluation_task.run_evaluation", [{}])
    jobs.job(c, "tasks.evaluation_task.run_evaluation", [{**payload, "input_list": "x"}])
    jobs.job(c, "tasks.evaluation_task.run_evaluation", [payload])
    jobs.job(c, "tasks.evaluation_task.run_evaluation", [{**payload, "target_type": "workflow", "input_list": []}])
    c.state("evaluation:after-run", rows=rows)


def archive(c, tenant: str):
    c.step("archive")
    jobs.sql(c, "insert into workflow_run_archive_bundles (id, tenant_id, year, month, shard, bundle_id, workflow_run_count, row_count, "
                f"archive_bytes, archived_at) values ('{BUNDLES[0]}', '{tenant}', 2026, 11, '0', 'parity-b1', 2, 10, 100, {UTC_NOW}), "
                f"('{BUNDLES[1]}', '{tenant}', 2026, 10, '0', 'parity-b2', 1, 5, 50, {UTC_NOW})")
    rows = [{"table": "workflow_run_archive_bundles", "column": "id", "ids": BUNDLES,
             "columns": ["id", "year", "month", "bundle_id", "workflow_run_count", "deletion_status"]}]
    c.state("archive:seeded", rows=rows)
    jobs.job(c, "tasks.workflow_run_archive_deletion_tasks.delete_workflow_run_archive_task", [tenant, 2026, 11])
    jobs.job(c, "tasks.workflow_run_archive_deletion_tasks.delete_workflow_run_archive_task", [tenant, 2026, 9])
    jobs.job(c, "tasks.workflow_run_archive_download_tasks.prepare_workflow_run_archive_download_task", [tenant, MISSING])
    c.state("archive:after", rows=rows)


def im(c, tenant: str, account: str):
    c.step("im")
    task = "tasks.im_contact_sync_tasks.reconcile_im_contacts_task"
    jobs.job(c, task, [SYNC, "workspace", tenant])  # no such run
    jobs.job(c, task, [SYNC, "organization", tenant])
    # a channel of another owner: the workspace itself has none
    jobs.sql(c, "insert into human_input_im_channels (id, owner_key, provider, provider_tenant_id, encrypted_credentials, "
                "app_identifier, webhook_id, status, config_version, created_at, updated_at) values "
                f"('{CHANNEL}', 'parity-zz-jobs', 'slack', 'T1', '{{}}', 'A1', 'w1', 'active', 1, {UTC_NOW}, {UTC_NOW})")
    jobs.sql(c, "insert into human_input_im_sync_runs (id, channel_id, channel_config_version, provider, status, added_count, "
                "not_matched_count, failed_count, removed_count, skipped_count, started_by_account_id) values "
                f"('{SYNC}', '{CHANNEL}', 1, 'slack', 'queued', 0, 0, 0, 0, 0, '{account}')")
    rows = [{"table": "human_input_im_sync_runs", "column": "id", "ids": [SYNC],
             "columns": ["status", "added_count", "not_matched_count", "failed_count", "removed_count", "skipped_count", "error_code",
                         "error_message"]},
            {"table": "human_input_im_sync_results", "column": "sync_run_id", "ids": [SYNC], "count": True}]
    for status in ("queued", "running", "succeeded", "failed", "pending"):
        jobs.sql(c, f"update human_input_im_sync_runs set status = '{status}' where id = '{SYNC}'")
        jobs.job(c, task, [SYNC, "workspace", tenant])
        jobs.job(c, task, [SYNC, "organization", tenant])
        c.state(f"im:{status}", rows=rows)


def trace(c):
    c.step("trace")
    jobs.job(c, "tasks.enterprise_telemetry_task.process_enterprise_telemetry", ["not json"])
    jobs.job(c, "tasks.enterprise_telemetry_task.process_enterprise_telemetry", ['{"event": "app.run", "tenant_id": "parity"}'])
    jobs.job(c, "tasks.ops_trace_task.process_trace_tasks", [{}])
    jobs.job(c, "tasks.ops_trace_task.process_trace_tasks", [{"file_id": "parity", "app_id": MISSING}])
    jobs.job(c, "tasks.ops_trace_task.process_trace_tasks", ["not a mapping"])
    jobs.job(c, "tasks.trace_delivery_task.retry_trace_export", [""])
    jobs.job(c, "tasks.trace_delivery_task.retry_trace_export", ["parity-no-such-job"])
    jobs.job(c, "tasks.application_trace_task.export_application_trace", [MISSING])
    jobs.job(c, "tasks.application_trace_task.export_application_trace", ["not-a-uuid"])


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("tenant_b_email"), ctx.secret("tenant_b_password"))
    tenant = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    account = c.get("/console/api/account/profile").json()["id"]
    c.step("cleanup:before")
    cleanup(c)
    try:
        evaluation(c, tenant, account)
        archive(c, tenant)
        im(c, tenant, account)
        trace(c)
    finally:
        c.step("cleanup")
        cleanup(c)
