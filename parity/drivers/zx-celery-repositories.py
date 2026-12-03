"""Flow (zx): workflow runs stored through Celery, in workspace B, without models. Recorded with the two switches
CORE_WORKFLOW_EXECUTION_REPOSITORY and CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY set to Dify's Celery repositories
(the runs and node runs are written by save_workflow_execution_task, save_workflow_node_execution_task and
save_workflow_node_executions_task in the worker instead of by the request):

  PARITY_CORE_WORKFLOW_EXECUTION_REPOSITORY=core.repositories.celery_workflow_execution_repository.CeleryWorkflowExecutionRepository \\
  PARITY_CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY=core.repositories.celery_workflow_node_execution_repository.CeleryWorkflowNodeExecutionRepository \\
  bin/parity sides up
  bin/parity record zx-celery-repositories --recording rec-1

then `bin/parity sides up` again for the defaults. HCC-BE replays it started with the same two variables.

  workflow   draft run, single-node run, last run, publish, Service API runs (blocking, streaming), run detail, node
             executions, logs; the rows the worker wrote
  chatflow   draft run and a Service API chat message, the same reads
  draft vars draft variables written by the runs, deleted (tasks.workflow_draft_var_tasks.save_workflow_execution_task
             removes the files of offloaded values)
"""

import time

from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import login_b

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
THINK = 1.1
BIG = 60000  # characters: a draft variable this long is stored as a file (offloaded)


def flow_graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[wf.var("ten"), wf.var("dai", "paragraph", required=False, max_length=200000)])
    g.node("gop", "variable-aggregator", "Gộp", output_type="string", variables=[["start", "ten"]])
    g.node("dai_gop", "variable-aggregator", "Dài", output_type="string", variables=[["start", "dai"]])
    g.node("end", "end", "Kết thúc", outputs=wf.end_outputs(("ten", "gop", "output"), ("dai", "dai_gop", "output")))
    g.chain("start", "gop", "dai_gop", "end")
    return g.build()


def chat_graph() -> dict:
    g = wf.Graph()
    g.node("start", "start", "Bắt đầu", variables=[])
    g.node("answer", "answer", "Trả lời", answer="Bạn hỏi: {{#sys.query#}}")
    g.chain("start", "answer")
    return g.build()


def rows(app: str) -> list:
    """The rows the worker wrote, by the columns every save carries. Dify's Celery repositories save a run and a node
    run several times through tasks that may finish in any order, so the status, inputs, outputs and counters a row
    ends with depend on that order (zx rec-1 kept a node run "running" that its self-replay left "succeeded")."""
    return [{"table": "workflow_runs", "column": "app_id", "ids": [app], "columns": ["id", "triggered_from", "created_by_role"]},
            {"table": "workflow_node_executions", "column": "app_id", "ids": [app],
             "columns": ["workflow_run_id", "node_id", "node_type", "title", "index", "triggered_from"]},
            {"table": "workflow_app_logs", "column": "app_id", "ids": [app], "columns": ["workflow_run_id", "created_from"]},
            {"table": "workflow_draft_variables", "column": "app_id", "ids": [app], "columns": ["node_id", "name", "value_type", "visible"]}]


def workflow_part(c, ctx, apps: list):
    c.step("workflow:draft")
    app = wf.create_app(c, f"parity zx {ctx.nonce}", "workflow")
    apps.append(app)
    draft = wf.Draft(c, app)
    draft.sync(flow_graph())
    time.sleep(THINK)
    first = draft.run({"ten": "Lan", "dai": ""})
    run_id = wf.run_id(first)
    time.sleep(THINK)
    draft.run({"ten": "Bảo", "dai": "x" * BIG})
    draft.node_run("gop", {"start.ten": "Minh"})
    c.get(f"/console/api/apps/{app}/workflows/draft/nodes/gop/last-run", **E)
    c.state("workflow:draft", rows=rows(app))
    if run_id:
        wf.inspect_run(c, app, run_id)
    c.get(f"/console/api/apps/{app}/workflow-runs", params={"limit": 20})

    c.step("workflow:published")
    toolsteps.publish(c, app)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    auth = {"Authorization": f"Bearer {key}"}
    user = f"zx-{ctx.nonce}"
    time.sleep(THINK)
    blocking = c.post("/v1/workflows/run", json={"inputs": {"ten": "Chi"}, "response_mode": "blocking", "user": user}, headers=auth)
    time.sleep(THINK)
    c.post("/v1/workflows/run", json={"inputs": {"ten": "Dũng"}, "response_mode": "streaming", "user": user}, headers=auth)
    run = (blocking.json() or {}).get("workflow_run_id")
    if run:
        c.get(f"/v1/workflows/run/{run}", headers=auth)
    c.get("/v1/workflows/logs", params={"limit": 10}, headers=auth)
    c.get(f"/console/api/apps/{app}/workflow-app-logs", params={"page": 1, "limit": 10})
    c.state("workflow:published", rows=rows(app))

    c.step("draft-vars")
    listed = c.get(f"/console/api/apps/{app}/workflows/draft/variables", params={"page": 1, "limit": 50}).json()
    big = next((v for v in listed.get("items") or [] if v.get("node_id") == "dai_gop"), None)
    if big:
        c.get(f"/console/api/apps/{app}/workflows/draft/variables/{big['id']}")
        c.delete(f"/console/api/apps/{app}/workflows/draft/variables/{big['id']}", **E)
    c.delete(f"/console/api/apps/{app}/workflows/draft/nodes/start/variables", **E)
    c.delete(f"/console/api/apps/{app}/workflows/draft/variables", **E)
    jobs.job(c, "tasks.workflow_draft_var_tasks.save_workflow_execution_task", [[]])
    c.state("draft-vars", rows=rows(app))


def chat_part(c, ctx, apps: list):
    c.step("chatflow")
    app = wf.create_app(c, f"parity zx chat {ctx.nonce}", "advanced-chat")
    apps.append(app)
    draft = wf.Draft(c, app)
    draft.sync(chat_graph())
    time.sleep(THINK)
    c.post(f"/console/api/apps/{app}/advanced-chat/workflows/draft/run", json={"query": "Xin chào", "inputs": {}, "conversation_id": "",
                                                                                "files": []})
    toolsteps.publish(c, app)
    key = c.post(f"/console/api/apps/{app}/api-keys").json()["token"]
    time.sleep(THINK)
    answer = c.post("/v1/chat-messages", json={"inputs": {}, "query": "Chào", "response_mode": "blocking", "user": f"zx-{ctx.nonce}"},
                    headers={"Authorization": f"Bearer {key}"}).json()
    c.get(f"/console/api/apps/{app}/advanced-chat/workflow-runs", params={"limit": 20})
    if answer.get("conversation_id"):
        c.get(f"/console/api/apps/{app}/chat-messages", params={"conversation_id": answer["conversation_id"], "limit": 20})
    c.state("chatflow", rows=rows(app))


def run(c, ctx):
    login_b(c, ctx)
    apps: list[str] = []
    try:
        workflow_part(c, ctx, apps)
        chat_part(c, ctx, apps)
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
