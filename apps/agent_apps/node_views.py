"""Console routes of workflow agent nodes and of the agent configuration of an app's node [Hợp đồng: Dify 1.20.0, flow zf]."""

from typing import TYPE_CHECKING

from pydantic import BaseModel

from apps.applications.models import App
from core.errors import ApiError, forbidden, not_found
from core.http import console, ok
from core.payload import body, query

from . import candidates, schemas
from . import config_package as package
from . import node_composer as nodes

if TYPE_CHECKING:
    from apps.snippets.models import CustomizedSnippet

NO_NODE_BINDING = ("no_active_binding", "this Workflow Agent node execution has no active Workspace Binding")


def _app(ctx, app_id) -> "App | CustomizedSnippet":
    from apps.workflows.views import SNIPPET_ROUTE

    if SNIPPET_ROUTE.get():  # a snippet's composer routes (zr): the snippet stands in for the app
        from apps.snippets.service import snippet_of

        return snippet_of(ctx, app_id)
    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id, status="normal").first()
    if app is None:
        raise not_found("App not found")
    return app


def _editor(ctx):
    if not ctx.is_editor:
        raise forbidden()


class SnapshotQuery(BaseModel):
    snapshot_id: str | None = None


@console
def composer(request, ctx, app_id, node_id):
    app = _app(ctx, app_id)
    workflow = nodes.draft_workflow(app)
    if request.method == "GET":
        snapshot_id = nodes.snapshot_query(query(request, SnapshotQuery).snapshot_id)
        return ok(nodes.answer(ctx, app, workflow, node_id, snapshot_id=snapshot_id))
    _editor(ctx)
    return ok(nodes.save(ctx, app, workflow, node_id, nodes.payload_of(request)))


@console
def composer_candidates(request, ctx, app_id, node_id):
    app = _app(ctx, app_id)
    workflow = nodes.draft_workflow(app)
    return ok(candidates.answer(ctx, "workflow", previous_outputs(workflow, node_id)))


def previous_outputs(workflow, node_id: str) -> list[dict]:
    """The variables of the nodes before this one (start node inputs here), as the node's job can refer to them."""
    import json

    graph = json.loads(workflow.graph) if isinstance(workflow.graph, str) else (workflow.graph or {})
    nodes_by_id = {n.get("id"): n for n in graph.get("nodes") or []}
    parents: dict[str, list[str]] = {}
    for edge in graph.get("edges") or []:
        parents.setdefault(edge.get("target"), []).append(edge.get("source"))
    seen, order, stack = set(), [], list(parents.get(node_id, []))
    while stack:
        current = stack.pop(0)
        if current in seen or current not in nodes_by_id:
            continue
        seen.add(current)
        order.append(current)
        stack.extend(parents.get(current, []))
    out = []
    for upstream in reversed(order):
        data = nodes_by_id[upstream].get("data") or {}
        if data.get("type") == "start":
            for var in data.get("variables") or []:
                out.append(
                    {
                        "selector": [upstream, var.get("variable")],
                        "variable_selector": None,
                        "value_selector": None,
                        "node_id": upstream,
                        "output": var.get("variable"),
                        "name": f"{data.get('title')}/{var.get('variable')}",
                        "variable": None,
                        "key": None,
                        "node_title": data.get("title"),
                        "node_kind": "start",
                        "value_type": var.get("type"),
                        "inferred": False,
                    }
                )
    return out


@console
def composer_validate(request, ctx, app_id, node_id):
    app = _app(ctx, app_id)
    nodes.draft_workflow(app)
    nodes.payload_of(request)
    return ok({"result": "success", "errors": [], "warnings": [], "knowledge_retrieval_placeholder": []})


@console
def composer_impact(request, ctx, app_id, node_id):
    from .models import Agent

    app = _app(ctx, app_id)
    workflow = nodes.draft_workflow(app)
    nodes.payload_of(request)
    binding = nodes.binding_of(app, workflow, node_id)
    agent = Agent.objects.filter(id=binding.agent_id).first() if binding and binding.agent_id else None
    return ok(nodes.impact(agent, binding.current_snapshot_id if binding else None))


@console
def composer_save_to_roster(request, ctx, app_id, node_id):
    _editor(ctx)
    app = _app(ctx, app_id)
    workflow = nodes.draft_workflow(app)
    payload = nodes.payload_of(request)
    payload.save_strategy = schemas.ComposerSaveStrategy.SAVE_TO_ROSTER
    return ok(nodes.save(ctx, app, workflow, node_id, payload))


@console
def composer_copy_from_roster(request, ctx, app_id, node_id):
    _editor(ctx)
    app = _app(ctx, app_id)
    workflow = nodes.draft_workflow(app)
    payload = body(request, schemas.WorkflowComposerCopyFromRosterPayload)
    return ok(nodes.copy_from_roster(ctx, app, workflow, node_id, payload))


# ------------------------------------------------------------------ agent configuration of an app's node


class NodeQuery(BaseModel):
    node_id: str | None = None
    draft_type: str | None = None
    version_id: str | None = None


def _node_target(request, ctx, app_id) -> package.Target:
    app = _app(ctx, app_id)
    q = query(request, NodeQuery)
    return package.Target(nodes.node_agent(app, q.node_id), ctx.account.id)


@console
def config_manifest(request, ctx, app_id):
    return ok(package.manifest(_node_target(request, ctx, app_id)))


@console
def config_files(request, ctx, app_id):
    target = _node_target(request, ctx, app_id)
    if request.method == "GET":
        return ok(
            {"agent_id": str(target.agent.id), "config_version": target.version, "items": [package.file_item(f) for f in target.files()]}
        )
    payload = body(request, schemas.AgentConfigFileUploadPayload)
    added = package.add_files(target, [payload.upload_file_id])
    return ok({"config_version": target.version, "file": added[0]}, status=201)


@console
def config_files_batch(request, ctx, app_id):
    target = _node_target(request, ctx, app_id)
    payload = body(request, schemas.AgentConfigFilesUploadPayload)
    return ok({"config_version": target.version, "files": package.add_files(target, [str(i) for i in payload.upload_file_ids])}, status=201)


@console
def config_file_delete(request, ctx, app_id, name):
    target = _node_target(request, ctx, app_id)
    return ok({"result": "success", "removed_names": package.remove_file(target, name)})


@console
def config_file_preview(request, ctx, app_id, name):
    return ok(package.file_preview(_node_target(request, ctx, app_id), name))


@console
def config_file_download(request, ctx, app_id, name):
    return ok({"url": package.file_download_url(_node_target(request, ctx, app_id), name)})


@console
def config_skills(request, ctx, app_id):
    target = _node_target(request, ctx, app_id)
    return ok(
        {"agent_id": str(target.agent.id), "config_version": target.version, "items": [package.skill_item(s) for s in target.skills()]}
    )


@console
def config_skill_upload(request, ctx, app_id):
    target = _node_target(request, ctx, app_id)
    upload = request.FILES.get("file")
    if upload is None:
        raise ApiError(400, "no_file_uploaded", "Please upload your file.")
    return ok({"config_version": target.version, "skill": package.add_skill(target, upload.name, upload.read())}, status=201)


@console
def config_skill_delete(request, ctx, app_id, name):
    target = _node_target(request, ctx, app_id)
    return ok({"result": "success", "removed_names": package.remove_skill(target, name)})


@console
def config_skill_inspect(request, ctx, app_id, name):
    return ok(package.inspect_skill(_node_target(request, ctx, app_id), name))


class NodePathQuery(NodeQuery):
    path: str


@console
def config_skill_file_preview(request, ctx, app_id, name):
    target = _node_target(request, ctx, app_id)
    return ok(package.skill_file_preview(target, name, query(request, NodePathQuery).path))


@console
def config_skill_file_download(request, ctx, app_id, name):
    target = _node_target(request, ctx, app_id)
    q = query(request, NodePathQuery)
    package.skill_file(target, name, q.path)
    return ok({"url": f"/console/api/apps/{app_id}/agent/config/skills/{name}/files/content?path={q.path}&node_id={q.node_id}"})


@console
def config_skill_file_content(request, ctx, app_id, name):
    from .views import file_response

    target = _node_target(request, ctx, app_id)
    q = query(request, NodePathQuery)
    return file_response(package.skill_file(target, name, q.path), q.path.rsplit("/", 1)[-1])


@console
def config_skill_download(request, ctx, app_id, name):
    return ok({"url": package.skill_download_url(_node_target(request, ctx, app_id), name)})


# ------------------------------------------------------------------ sandbox of a run's agent node, trial apps


@console
def run_node_sandbox(request, ctx, app_id, workflow_run_id, node_id, action: str = "list"):
    """The workspace of an agent node's execution (`agent_v2` has no runner in this edition, so no execution has one)."""
    _app(ctx, app_id)
    if request.method == "POST":
        body(request, schemas.WorkflowAgentSandboxDownloadPayload)
    raise ApiError(404, *NO_NODE_BINDING)


@console
def trial_app(request, ctx, app_id, **kwargs):
    raise ApiError(404, "app_not_found", "App not found.")


@console
def app_trace_run(request, ctx, app_id, source_kind, source_id):
    """The trace of an app's message (tracing is not collected in this edition); retry has nothing to resend."""
    from apps.applications.models import Message

    from . import tracing

    app = App.objects.filter(id=app_id, tenant_id=ctx.tenant.id).first()
    if app is None:
        raise ApiError(404, "app_not_found", "App not found.")
    from apps.workflows.models import WorkflowRun

    # a chat's message or a workflow run (zs: trace-runs/workflow/<run id> of the workflow app)
    sources = {"message": Message.objects.filter(id=source_id, app_id=app.id),
               "workflow": WorkflowRun.objects.filter(id=source_id, app_id=app.id)}
    if source_kind not in sources or not sources[source_kind].exists():
        raise ApiError(404, "tracing_source_not_found", "The tracing source does not exist in this application.")
    if request.method == "POST":
        tracing.retry(app, source_id)
    return ok(tracing.run_state(app, source_id, source_kind))
