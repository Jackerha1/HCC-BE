"""Flow (yf): background jobs of Phase 6 checked through their effect on the data, in workspace B. A
chatflow (start -> answer, no model) and a workflow app get runs, conversations and API token use
through the Service API; then each job runs by name on the target (or is triggered by the request
that enqueues it) and a state snapshot compares the rows it should have changed:
  batch_update_api_token_last_used   API token use cached in Redis -> api_tokens.last_used_at
  delete_conversation_related_data   enqueued when a conversation is deleted
  sweep_deleted_conversations        the conversation cleanup sweeper (beat)
  clean_workflow_runlogs_precise     workflow logs past WORKFLOW_LOG_RETENTION_DAYS (runs moved back in time)
  clean_workflow_runs_task           the workflow run cleanup (ENABLE_WORKFLOW_RUN_CLEANUP_TASK)
  remove_app_and_related_data_task   enqueued when an app is deleted
See flows/yf-jobs.md."""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import login_b, require_clean
from paritylib.wf import Graph, end_outputs, var

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
APART = 1.1
APP_TABLES = ("apps", "app_model_configs", "sites", "api_tokens", "conversations", "messages", "message_feedbacks", "end_users",
              "workflows", "workflow_runs", "workflow_node_executions", "workflow_app_logs", "workflow_draft_variables",
              "workflow_conversation_variables", "app_annotation_settings", "installed_apps", "tag_bindings")


def counts(app: str) -> list:
    return [{"table": t, "column": "id" if t == "apps" else ("target_id" if t == "tag_bindings" else "app_id"), "ids": [app], "count": True}
            for t in APP_TABLES]


def chatflow(c, ctx) -> str:
    app = wf.create_app(c, f"parity yf chat {ctx.nonce}", "advanced-chat")
    draft = wf.Draft(c, app)
    g = Graph()
    g.node("start", "start", variables=[])
    g.node("answer", "answer", "Trả lời", answer="Bạn hỏi: {{#sys.query#}}")
    g.chain("start", "answer")
    draft.sync(g.build())
    toolsteps.publish(c, app)
    return app


def workflow_app(c, ctx) -> str:
    app = wf.create_app(c, f"parity yf wf {ctx.nonce}", "workflow")
    draft = wf.Draft(c, app)
    g = Graph()
    g.node("start", "start", variables=[var("name")])
    g.node("tpl", "template-transform", "Câu", template="Chào {{ name }}", variables=[{"variable": "name", "value_selector": ["start", "name"]}])
    g.node("end", "end", outputs=end_outputs(("text", "tpl", "output")))
    g.chain("start", "tpl", "end")
    draft.sync(g.build())
    toolsteps.publish(c, app)
    return app


def chat_rows(app: str) -> list:
    return [{"table": "conversations", "column": "app_id", "ids": [app],
             "columns": ["id", "name", "status", "is_deleted", "from_source", "dialogue_count", "mode"]},
            {"table": "messages", "column": "app_id", "ids": [app], "columns": ["id", "conversation_id", "query", "answer", "status"]},
            {"table": "api_tokens", "column": "app_id", "ids": [app], "columns": ["id", "type", "last_used_at"]}]


def workflow_rows(app: str) -> list:
    return [{"table": "workflow_runs", "column": "app_id", "ids": [app], "columns": ["id", "status", "triggered_from", "outputs"]},
            {"table": "workflow_app_logs", "column": "app_id", "ids": [app], "columns": ["id", "workflow_run_id", "created_from"]},
            {"table": "workflow_node_executions", "column": "app_id", "ids": [app], "count": True}]


def run(c, ctx):
    login_b(c, ctx)
    require_clean(c)
    toolsteps.require_no_tools(c)
    apps: list[str] = []
    try:
        c.step("chat:setup")
        chat = chatflow(c, ctx)
        apps.append(chat)
        key = c.post(f"/console/api/apps/{chat}/api-keys").json()["token"]
        auth = {"Authorization": f"Bearer {key}"}
        user = f"parity-{ctx.nonce}"
        conversations = []
        for query in ("Câu một", "Câu hai", "Câu ba"):
            time.sleep(APART)
            answer = c.post("/v1/chat-messages", json={"inputs": {}, "query": query, "response_mode": "blocking", "user": user}, headers=auth)
            conversations.append(answer.json()["conversation_id"])
        c.state("chat:used", rows=chat_rows(chat))

        c.step("job:api-token-last-used")
        jobs.job(c, "schedule.update_api_token_last_used_task.batch_update_api_token_last_used")
        c.state("job:api-token-last-used", rows=chat_rows(chat))

        c.step("job:delete-conversation")
        c.delete(f"/v1/conversations/{conversations[0]}", json={"user": user}, headers=auth, expect=None)
        c.delete(f"/console/api/apps/{chat}/chat-conversations/{conversations[1]}", expect=None)
        c.state("job:conversation-deleted", rows=chat_rows(chat))
        c.step("job:sweep-conversations")
        jobs.job(c, "tasks.delete_conversation_task.sweep_deleted_conversations")
        c.state("job:swept", rows=chat_rows(chat))

        c.step("wf:setup")
        flow = workflow_app(c, ctx)
        apps.append(flow)
        wf_key = c.post(f"/console/api/apps/{flow}/api-keys").json()["token"]
        for name in ("An", "Bình", "Chi"):
            time.sleep(APART)
            c.post("/v1/workflows/run", json={"inputs": {"name": name}, "response_mode": "blocking", "user": user},
                   headers={"Authorization": f"Bearer {wf_key}"})
        c.state("wf:runs", rows=workflow_rows(flow))
        c.step("job:workflow-logs")
        old = (f"update workflow_runs set created_at = created_at - interval '40 days' where app_id = '{flow}' and id in "
               f"(select id from workflow_runs where app_id = '{flow}' order by created_at limit 2)")
        jobs.sql(c, old)
        jobs.sql(c, f"update workflow_app_logs l set created_at = r.created_at from workflow_runs r where l.workflow_run_id = r.id "
                    f"and l.app_id = '{flow}'")
        jobs.job(c, "schedule.clean_workflow_runlogs_precise.clean_workflow_runlogs_precise",
                 env={"WORKFLOW_LOG_CLEANUP_ENABLED": "true", "WORKFLOW_LOG_RETENTION_DAYS": "30"})
        c.state("job:workflow-logs", rows=workflow_rows(flow))
        c.step("job:workflow-runs")
        jobs.job(c, "schedule.clean_workflow_runs_task.clean_workflow_runs_task", env={"ENABLE_WORKFLOW_RUN_CLEANUP_TASK": "true"})
        c.state("job:workflow-runs", rows=workflow_rows(flow))

        c.step("job:remove-app")
        c.state("app:before-delete", rows=counts(chat) + counts(flow))
        for app in list(apps):
            c.delete(f"/console/api/apps/{app}", expect=(200, 204))
            apps.remove(app)
        c.state("app:deleted", rows=counts(chat) + counts(flow))
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(200, 204, 404))
