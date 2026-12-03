"""Flow (zo): the background jobs of Phases 2-4 that no earlier flow observed, each run by name on the target (the
"run a job" step of flow yf) and checked through its effect: the knowledge tables and Weaviate, the mail the fake
SMTP server caught, the rows of the account or plugin tables. Also the beat schedule under the ENABLE_* switches and
their intervals. Knowledge jobs use a small knowledge base of workspace A (its embedding model goes through
model-proxy); every row the flow adds is deleted at the end.

  knowledge   normal / priority document indexing, the three duplicate-indexing variants, a segment disabled and
              enabled one by one, recover, the dataset index update, summary generation, removal of online
              documents, and the four scheduled jobs (embedding cache, unused knowledge bases, the weekly notice
              of disabled documents, the indexing queue alert)
  mail        the 14 mail jobs of the account flows (sign-in code, registration, password reset, change of email,
              invitation, owner transfer, account deletion, the inner mail); each mail is compared by sender,
              recipients and the values it carries, since its wording is each backend's own
  plugins     the marketplace jobs with MARKETPLACE_ENABLED=false (no marketplace in this plan)
  account     delete_account_task on an invited member who never activated
  beat        the beat schedule with the default switches, all switches on, all off, and other intervals
"""

import time

from paritylib import jobs, toolsteps

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
EMBEDDING = {"embedding_model": "baai/bge-m3", "embedding_model_provider": PROVIDER}
SEMANTIC = {"search_method": "semantic_search", "reranking_enable": False, "reranking_mode": None,
            "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""}, "weights": None, "top_k": 3,
            "score_threshold_enabled": False, "score_threshold": None}
DOC_X = "Điều 1. Giấy phép lái xe hạng A1 cấp cho người lái xe mô tô hai bánh.\n\nĐiều 2. Hạng B cấp cho người lái xe ô tô chở người đến 8 chỗ."
DOC_Y = "Điều 3. Người học lái xe phải đủ 18 tuổi.\n\nĐiều 4. Hồ sơ gồm đơn đề nghị và giấy khám sức khỏe."
MAIL_TO = "parity-zo-mail@example.com"
SWITCHES = ["ENABLE_CLEAN_EMBEDDING_CACHE_TASK", "ENABLE_CLEAN_UNUSED_DATASETS_TASK", "ENABLE_DATASETS_QUEUE_MONITOR",
            "ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK", "ENABLE_CLEAN_MESSAGES", "ENABLE_CREATE_TIDB_SERVERLESS_TASK",
            "ENABLE_UPDATE_TIDB_SERVERLESS_STATUS_TASK", "ENABLE_WORKFLOW_RUN_CLEANUP_TASK", "ENABLE_HUMAN_INPUT_TIMEOUT_TASK",
            "ENABLE_APPLICATION_TRACE_RECONCILE_TASK", "ENABLE_TRACE_PAYLOAD_SWEEP_TASK", "ENABLE_EVALUATION_RUN_RECONCILER",
            "ENABLE_LICENSE_EXPIRY_NOTICE", "ENABLE_CLEAN_OAUTH_ACCESS_TOKENS_TASK", "ENABLE_TRIGGER_PROVIDER_REFRESH_TASK",
            "ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK", "ENABLE_API_TOKEN_LAST_USED_UPDATE_TASK", "ENABLE_CONVERSATION_CLEANUP_TASK",
            "ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK", "WORKFLOW_LOG_CLEANUP_ENABLED"]
INTERVALS = {"API_TOKEN_LAST_USED_UPDATE_INTERVAL": "7", "CONVERSATION_CLEANUP_TASK_INTERVAL": "9",
             "HUMAN_INPUT_TIMEOUT_TASK_INTERVAL": "3", "TRIGGER_PROVIDER_REFRESH_INTERVAL": "4",
             "WORKFLOW_SCHEDULE_POLLER_INTERVAL": "2", "CELERY_BEAT_SCHEDULER_TIME": "3", "QUEUE_MONITOR_INTERVAL": "12",
             "TELEMETRY_HEARTBEAT_INTERVAL_MINUTES": "45"}


def upload(c, name: str, text: str) -> str:
    return c.post("/console/api/files/upload", files={"file": (name, text.encode(), "text/plain")}, data={"source": "datasets"}).json()["id"]


def knowledge(c, ctx, tenant: str):
    c.step("kb:setup")
    dataset = c.post("/console/api/datasets", json={"name": f"parity zo {ctx.nonce}"}).json()["id"]
    B = f"/console/api/datasets/{dataset}"
    try:
        files = [upload(c, "zo-x.txt", DOC_X), upload(c, "zo-y.txt", DOC_Y)]
        batch = c.post(f"{B}/documents", json={
            "data_source": {"type": "upload_file", "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": files}}},
            "indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}, "doc_form": "text_model",
            "doc_language": "Vietnamese", **EMBEDDING, "retrieval_model": SEMANTIC}).json()["batch"]
        c.poll(f"{B}/batch/{batch}/indexing-status", lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]),
               interval=3)
        docs = {d["name"]: d["id"] for d in c.get(f"{B}/documents", params={"page": 1, "limit": 10}).json()["data"]}
        x, y = docs["zo-x.txt"], docs["zo-y.txt"]
        segments = c.get(f"{B}/documents/{x}/segments", params={"page": 1, "limit": 10}).json()["data"]
        seg = segments[0]["id"]
        c.state("kb:indexed", datasets=[dataset])

        c.step("kb:indexing")
        jobs.job(c, "tasks.document_indexing_task.normal_document_indexing_task", [tenant, dataset, [x]])
        c.state("kb:normal-indexing", datasets=[dataset])
        jobs.job(c, "tasks.document_indexing_task.priority_document_indexing_task", [tenant, dataset, [x]])
        c.state("kb:priority-indexing", datasets=[dataset])

        c.step("kb:duplicate")
        jobs.job(c, "tasks.duplicate_document_indexing_task.duplicate_document_indexing_task", [dataset, [y]])
        c.state("kb:duplicate", datasets=[dataset])
        jobs.job(c, "tasks.duplicate_document_indexing_task.normal_duplicate_document_indexing_task", [tenant, dataset, [y]])
        c.state("kb:normal-duplicate", datasets=[dataset])
        jobs.job(c, "tasks.duplicate_document_indexing_task.priority_duplicate_document_indexing_task", [tenant, dataset, [y]])
        c.state("kb:priority-duplicate", datasets=[dataset])

        c.step("kb:segment")
        c.get(f"{B}/documents/{x}/segments", params={"page": 1, "limit": 20})
        jobs.job(c, "tasks.disable_segment_from_index_task.disable_segment_from_index_task", [seg])
        c.state("kb:disable-enabled-segment", datasets=[dataset])
        jobs.sql(c, f"update document_segments set enabled = false, disabled_at = now() where id = '{seg}'")
        jobs.job(c, "tasks.disable_segment_from_index_task.disable_segment_from_index_task", [seg])
        c.state("kb:segment-disabled", datasets=[dataset])
        jobs.sql(c, f"update document_segments set enabled = true, disabled_at = null where id = '{seg}'")
        jobs.job(c, "tasks.enable_segment_to_index_task.enable_segment_to_index_task", [seg])
        c.state("kb:segment-enabled", datasets=[dataset])
        jobs.job(c, "tasks.enable_segment_to_index_task.enable_segment_to_index_task", ["00000000-0000-0000-0000-000000000000"])

        c.step("kb:recover")
        jobs.job(c, "tasks.recover_document_indexing_task.recover_document_indexing_task", [dataset, x])
        c.state("kb:recover-completed", datasets=[dataset])
        jobs.sql(c, f"update documents set is_paused = true, indexing_status = 'indexing' where id = '{y}'")
        jobs.job(c, "tasks.recover_document_indexing_task.recover_document_indexing_task", [dataset, y])
        c.state("kb:recover-paused", datasets=[dataset])

        c.step("kb:index-update")
        for action in ("update", "add", "remove", "upgrade"):
            jobs.job(c, "tasks.deal_dataset_index_update_task.deal_dataset_index_update_task", [dataset, action])
            c.state(f"kb:index-update-{action}", datasets=[dataset])

        c.step("kb:summary")
        jobs.job(c, "tasks.generate_summary_index_task.generate_summary_index_task", [dataset, x])
        jobs.job(c, "tasks.generate_summary_index_task.generate_summary_index_task", [dataset, x, [seg]])
        jobs.job(c, "tasks.regenerate_summary_index_task.regenerate_summary_index_task", [dataset])
        jobs.job(c, "tasks.regenerate_summary_index_task.regenerate_summary_index_task", [dataset, "summary_model_changed", True])
        c.state("kb:summary", datasets=[dataset])

        c.step("kb:schedule")
        jobs.sql(c, f"update embeddings set created_at = created_at - interval '40 days' where hash in "
                    f"(select index_node_hash from document_segments where document_id = '{y}')")
        jobs.job(c, "schedule.clean_embedding_cache_task.clean_embedding_cache_task", env={"ENABLE_CLEAN_EMBEDDING_CACHE_TASK": "true"})
        c.state("kb:embedding-cache", datasets=[dataset])
        jobs.sql(c, f"update datasets set created_at = created_at - interval '40 days' where id = '{dataset}'")
        jobs.sql(c, f"update documents set created_at = created_at - interval '40 days', updated_at = updated_at - interval '40 days' "
                    f"where dataset_id = '{dataset}'")
        jobs.job(c, "schedule.clean_unused_datasets_task.clean_unused_datasets_task", env={"ENABLE_CLEAN_UNUSED_DATASETS_TASK": "true"})
        c.state("kb:unused", datasets=[dataset])
        jobs.mail_reset(c)
        jobs.job(c, "schedule.mail_clean_document_notify_task.mail_clean_document_notify_task",
                 env={"ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK": "true"})
        c.state("kb:notice", datasets=[dataset], mail=True, mail_values=[f"parity zo {ctx.nonce}", "zo-x.txt", "zo-y.txt"])
        jobs.job(c, "schedule.queue_monitor_task.queue_monitor_task",
                 env={"ENABLE_DATASETS_QUEUE_MONITOR": "true", "QUEUE_MONITOR_ALERT_EMAILS": "ops-zo@example.com", "QUEUE_MONITOR_THRESHOLD": "0"})
        jobs.job(c, "schedule.queue_monitor_task.queue_monitor_task",
                 env={"ENABLE_DATASETS_QUEUE_MONITOR": "true", "QUEUE_MONITOR_ALERT_EMAILS": "ops-zo@example.com"})
        c.state("kb:queue-monitor", mail=["ops-zo@example.com"], mail_values=["dataset", "0"])

        c.step("kb:online")
        jobs.job(c, "tasks.clean_notion_document_task.clean_notion_document_task", [[y], dataset])
        c.state("kb:online-removed", datasets=[dataset])
    finally:
        c.step("kb:cleanup")
        c.delete(B, expect=(200, 204, 404))


MAIL_JOBS = [
    ("tasks.mail_account_deletion_task.send_account_deletion_verification_code", [MAIL_TO, "123456", "en-US"], ["123456"]),
    ("tasks.mail_account_deletion_task.send_deletion_success_task", [MAIL_TO, "en-US"], []),
    ("tasks.mail_change_mail_task.send_change_mail_completed_notification_task", ["en-US", MAIL_TO], []),
    ("tasks.mail_change_mail_task.send_change_mail_task", ["en-US", MAIL_TO, "234567", "old_email"], ["234567"]),
    ("tasks.mail_change_mail_task.send_change_mail_task", ["en-US", MAIL_TO, "345678", "new_email"], ["345678"]),
    ("tasks.mail_email_code_login.send_email_code_login_mail_task", ["en-US", MAIL_TO, "456789"], ["456789"]),
    ("tasks.mail_invite_member_task.send_invite_member_mail_task", ["en-US", MAIL_TO, "zo-invite-token", "Zo Inviter", "Zo Workspace"],
     ["zo-invite-token", "Zo Inviter", "Zo Workspace"]),
    ("tasks.mail_owner_transfer_task.send_new_owner_transfer_notify_email_task", ["en-US", MAIL_TO, "Zo Workspace"], ["Zo Workspace"]),
    ("tasks.mail_owner_transfer_task.send_old_owner_transfer_notify_email_task", ["en-US", MAIL_TO, "Zo Workspace", "zo-new@example.com"],
     ["Zo Workspace", "zo-new@example.com"]),
    ("tasks.mail_owner_transfer_task.send_owner_transfer_confirm_task", ["en-US", MAIL_TO, "567890", "Zo Workspace"], ["567890", "Zo Workspace"]),
    ("tasks.mail_register_task.send_email_register_mail_task", ["en-US", MAIL_TO, "678901"], ["678901"]),
    ("tasks.mail_register_task.send_email_register_mail_task_when_account_exist", ["en-US", MAIL_TO, "Zo Account"], ["Zo Account"]),
    ("tasks.mail_reset_password_task.send_reset_password_mail_task", ["en-US", MAIL_TO, "789012"], ["789012"]),
    ("tasks.mail_reset_password_task.send_reset_password_mail_task_when_account_not_exist", ["en-US", MAIL_TO, False], []),
    ("tasks.mail_reset_password_task.send_reset_password_mail_task_when_account_not_exist", ["en-US", MAIL_TO, True], []),
    ("tasks.mail_account_deletion_task.send_account_deletion_verification_code", [MAIL_TO, "890123", "zh-Hans"], ["890123"]),
    ("tasks.mail_email_code_login.send_email_code_login_mail_task", ["vi-VN", MAIL_TO, "901234"], ["901234"]),
]


def mail(c):
    c.step("mail")
    for index, (name, args, values) in enumerate(MAIL_JOBS):
        jobs.mail_reset(c)
        jobs.job(c, name, args)
        c.state(f"mail:{index}:{name.rsplit('.', 1)[-1]}", mail=[MAIL_TO], mail_values=values)
    c.step("mail:inner")
    jobs.mail_reset(c)
    jobs.job(c, "tasks.mail_inner_task.send_inner_email_task",
             [[MAIL_TO, "parity-zo-copy@example.com"], "Thông báo {{ name }}", "<p>Xin chào {{ name }}, mã {{ code }}.</p>",
              {"name": "Lan", "code": "ZO-1"}])
    c.state("mail:inner", mail=True)


def plugins(c, tenant: str):
    c.step("plugins")
    off = {"MARKETPLACE_ENABLED": "false"}
    rows = [{"table": "tenant_plugin_auto_upgrade_strategies", "column": "tenant_id", "ids": [tenant],
             "columns": ["strategy_setting", "upgrade_time_of_day", "upgrade_mode", "exclude_plugins", "include_plugins"]},
            {"table": "tenant_default_models", "column": "tenant_id", "ids": [tenant], "columns": ["model_type", "provider_name", "model_name"]}]
    c.state("plugins:before", rows=rows)
    jobs.job(c, "schedule.check_upgradable_plugin_task.check_upgradable_plugin_task", env=off)
    jobs.job(c, "tasks.process_tenant_plugin_autoupgrade_check_task.process_tenant_plugin_autoupgrade_check_task",
             [tenant, "latest", 0, "all", [], []], env=off)
    jobs.job(c, "tasks.install_default_plugins_task.install_default_plugins_task", [tenant, []], env=off)
    # configure_default_models_task gives the workspace default models of its own (on Dify: openrouter/auto as the
    # chat model); keep the defaults as they were, or every later flow of the workspace would call that real model
    jobs.sql(c, "drop table if exists parity_zo_default_models; create table parity_zo_default_models as "
                f"select id from tenant_default_models where tenant_id = '{tenant}'")
    jobs.job(c, "tasks.install_default_plugins_task.configure_default_models_task", [tenant, None], env=off)
    c.state("plugins:after", rows=rows)
    jobs.sql(c, f"delete from tenant_default_models where tenant_id = '{tenant}' and id not in "
                "(select id from parity_zo_default_models); drop table parity_zo_default_models")
    c.state("plugins:restored", rows=rows)


def account(c, tenant: str):
    c.step("account:invite")
    email = "parity-zo-member@example.com"
    c.post("/console/api/workspaces/current/members/invite-email", json={"emails": [email], "role": "normal", "language": "en-US"})
    member = next(m for m in c.get("/console/api/workspaces/current/members").json()["accounts"] if m["email"] == email)
    rows = [{"table": "accounts", "column": "id", "ids": [member["id"]], "columns": ["email", "name", "status", "interface_language"]},
            {"table": "tenant_account_joins", "column": "account_id", "ids": [member["id"]], "columns": ["tenant_id", "role", "current"]}]
    c.state("account:invited", rows=rows)
    c.step("account:delete")
    jobs.mail_reset(c)
    jobs.job(c, "tasks.delete_account_task.delete_account_task", [member["id"]])
    c.state("account:deleted", rows=rows, mail=[email], mail_values=[email])
    c.step("account:cleanup")
    c.get("/console/api/workspaces/current/members")
    if any(m["email"] == email for m in c.get("/console/api/workspaces/current/members").json()["accounts"]):
        c.delete(f"/console/api/workspaces/current/members/{member['id']}", expect=None)


def beat(c):
    c.step("beat")
    market = {"MARKETPLACE_ENABLED": "true"}
    jobs.beat(c, market)
    jobs.beat(c, {**market, **{k: "true" for k in SWITCHES}})
    jobs.beat(c, {**market, **{k: "false" for k in SWITCHES}})
    jobs.beat(c, {**market, **{k: "true" for k in SWITCHES}, **INTERVALS})
    jobs.beat(c, {"MARKETPLACE_ENABLED": "false"})


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    tenant = next(w["id"] for w in c.get("/console/api/workspaces").json()["workspaces"] if w["current"])
    beat(c)
    mail(c)
    plugins(c, tenant)
    knowledge(c, ctx, tenant)
    time.sleep(1)
    account(c, tenant)
