"""The composer of a workflow `agent_v2` node [Hợp đồng: routes and answers of Dify 1.20.0, flow zf].

A node of the draft workflow is bound (`workflow_agent_node_bindings`, version `draft`) either to an agent of its
own (`inline_agent`: scope `workflow_only`, hidden backing app, created by the first save) or to a roster agent
(`roster_agent`: its soul is shared and locked). The binding also holds the node's job (prompt, previous outputs,
declared outputs).
"""

import json
import re

from django.db import transaction
from pydantic import ValidationError

from apps.workflows.models import Workflow
from core import kv
from core.errors import ApiError, internal_error
from core.ids import uuid7
from core.payload import field_errors
from core.timefmt import utcnow

from . import fields, schemas, service
from . import soul as souls
from .models import Agent, AgentConfigSnapshot, WorkflowAgentNodeBinding

DRAFT = "draft"
OUTPUT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TEXT_OUTPUT = {"id": None, "name": "text", "type": "string", "description": "Free-form text answer.", "required": False}
ROSTER_OPTIONS = ["node_job_only", "save_to_current_version", "save_as_new_version", "save_as_new_agent"]
INLINE_OPTIONS = ["node_job_only", "save_to_roster"]
IDEMPOTENCY_KEY = "agent_node_copy:{}:{}:{}"


def composer_error(message: str) -> ApiError:
    return ApiError(400, "invalid_composer_config_error", message)


def draft_workflow(app) -> Workflow:
    workflow = Workflow.objects.filter(app_id=app.id, version="draft").first()
    if workflow is None:
        raise ApiError(400, "invalid_param", "Draft workflow not found")
    return workflow


def binding_of(app, workflow: Workflow, node_id: str) -> WorkflowAgentNodeBinding | None:
    return WorkflowAgentNodeBinding.objects.filter(
        tenant_id=app.tenant_id, workflow_id=workflow.id, workflow_version=DRAFT, node_id=node_id
    ).first()


def payload_of(request) -> schemas.ComposerSavePayload:
    """The composer payload, with the declared output names checked as identifiers."""
    from core.payload import json_body

    data = json_body(request) or {}
    try:
        payload = schemas.ComposerSavePayload.model_validate(data)
    except ValidationError as exc:
        raise ApiError(422, "unprocessable_entity", field_errors(exc)) from exc
    outputs = (payload.node_job.declared_outputs if payload.node_job else None) or []
    for index, output in enumerate(outputs):
        if not OUTPUT_NAME.match(output.name):
            msg = f"Value error, output name '{output.name}' must match ^[A-Za-z_][A-Za-z0-9_]*$ (JSON-schema-friendly identifier)"
            raise ApiError(
                422,
                "unprocessable_entity",
                json.dumps([{"type": "value_error", "loc": ["node_job", "declared_outputs", index], "msg": msg}]),
            )
    return payload


def normalized_job(job: dict | None) -> dict:
    return schemas.WorkflowNodeJobConfig.model_validate(job or {}).model_dump(mode="json")


def declared(output: dict) -> dict:
    return schemas.DeclaredOutputConfig.model_validate(output).model_dump(mode="json")


def effective_outputs(job: dict) -> list[dict]:
    return [declared(TEXT_OUTPUT)] + [declared(o) for o in job.get("declared_outputs") or []]


def binding_dict(binding: WorkflowAgentNodeBinding | None) -> dict | None:
    if binding is None:
        return None
    return {
        "id": str(binding.id),
        "node_id": binding.node_id,
        "workflow_id": str(binding.workflow_id),
        "binding_type": binding.binding_type,
        "agent_id": str(binding.agent_id) if binding.agent_id else None,
        "current_snapshot_id": str(binding.current_snapshot_id) if binding.current_snapshot_id else None,
    }


def impact(agent: Agent | None, snapshot_id) -> dict:
    if agent is None:
        return {"bindings": [], "current_snapshot_id": None, "workflow_node_count": 0}
    rows = WorkflowAgentNodeBinding.objects.filter(tenant_id=agent.tenant_id, agent_id=agent.id, workflow_version=DRAFT)
    bindings = [{"app_id": str(b.app_id), "workflow_id": str(b.workflow_id), "node_id": b.node_id} for b in rows]
    return {"bindings": bindings, "current_snapshot_id": str(snapshot_id) if snapshot_id else None, "workflow_node_count": len(bindings)}


def answer(ctx, app, workflow: Workflow, node_id: str, *, snapshot_id=None, validation=None) -> dict:
    binding = binding_of(app, workflow, node_id)
    agent = Agent.objects.filter(id=binding.agent_id).first() if binding and binding.agent_id else None
    roster = agent is not None and agent.scope == "roster"
    snapshot = None
    wanted = snapshot_id or (binding.current_snapshot_id if binding else None)
    if agent is not None and wanted:
        snapshot = AgentConfigSnapshot.objects.filter(id=wanted, agent_id=agent.id).first()
        if snapshot is None and snapshot_id is not None:  # a version asked for by id must exist (zr)
            raise service.version_not_found()
    soul = souls.load(snapshot.config_snapshot) if snapshot else souls.default_soul()
    draft = service.shared_draft(agent) if agent is not None and not roster and snapshot_id is None else None
    if draft is not None:
        # a node's own agent shows the configuration files of its shared draft (its skills stay as in the snapshot)
        soul["config_files"] = souls.load(draft.config_snapshot).get("config_files") or []
    job = normalized_job(json.loads(binding.node_job_config) if binding else None)
    conversation = service.debug_conversation(agent, ctx.account.id) if agent is not None and not roster else None
    if agent is None:
        lock = {"locked": False, "can_unlock": False, "reason": "workflow_only_empty"}
    elif roster:
        lock = {"locked": True, "can_unlock": True, "reason": "roster_agent_shared_version"}
    else:
        lock = {"locked": False, "can_unlock": False, "reason": "workflow_only_agent"}
    return {
        "variant": "workflow",
        "app_id": str(app.id),
        "workflow_id": str(workflow.id),
        "node_id": node_id,
        "agent": fields.composer_agent(agent) if agent else None,
        "active_config_snapshot": fields.snapshot_brief(snapshot),
        "binding": binding_dict(binding),
        "soul_lock": lock,
        "agent_soul": souls.normalized(soul),
        "node_job": job,
        "effective_declared_outputs": effective_outputs(job),
        "save_options": ROSTER_OPTIONS if roster else INLINE_OPTIONS,
        "impact_summary": impact(agent, snapshot.id if snapshot else None) if agent else None,
        "validation": validation,
        "backing_app_id": str(agent.backing_app_id) if agent and agent.backing_app_id else None,
        "hidden_app_backed": bool(agent and agent.scope == "workflow_only"),
        "chat_endpoint": f"/console/api/agent/{agent.id}/chat-messages" if agent else None,
        "debug_conversation_id": str(conversation.id) if conversation else None,
        "debug_conversation_has_messages": False,
        "debug_conversation_message_count": 0,
    }


def _new_workflow_agent(ctx, app, workflow: Workflow, node_id: str, soul: dict, *, name=None, description="", role="") -> Agent:
    agent_id = uuid7()
    hidden = service.create_backing_app(
        ctx, name=name or f"Workflow Agent {node_id}", description=description, icon_type=None, icon=None, icon_background=None, hidden=True
    )
    agent = Agent.objects.create(
        id=agent_id,
        tenant_id=ctx.tenant.id,
        name=name or f"Workflow Agent {node_id}",
        description=description or "",
        scope="workflow_only",
        source="workflow",
        app_id=app.id,
        backing_app_id=hidden.id,
        workflow_id=workflow.id,
        workflow_node_id=node_id,
        role=role or "",
        created_by=ctx.account.id,
        updated_by=ctx.account.id,
        active_config_has_model=souls.has_model(soul),
    )
    snapshot = service.new_snapshot(agent, soul, ctx.account.id)
    agent.active_config_snapshot_id = snapshot.id
    agent.save(update_fields=["active_config_snapshot_id"])
    service.record_revision(agent, None, snapshot.id, "create_version", ctx.account.id)
    return agent


def _bind(ctx, app, workflow: Workflow, node_id: str, binding_type: str, agent: Agent, snapshot_id, job: dict) -> WorkflowAgentNodeBinding:
    binding = binding_of(app, workflow, node_id)
    if binding is None:
        binding = WorkflowAgentNodeBinding(
            id=uuid7(),
            tenant_id=ctx.tenant.id,
            app_id=app.id,
            workflow_id=workflow.id,
            workflow_version=DRAFT,
            node_id=node_id,
            created_by=ctx.account.id,
        )
    binding.binding_type, binding.agent_id, binding.current_snapshot_id = binding_type, agent.id, snapshot_id
    binding.node_job_config = json.dumps(job, ensure_ascii=False)
    binding.updated_by, binding.updated_at = ctx.account.id, utcnow()
    binding.save()
    return binding


def _retire_workflow_agent(agent: Agent | None):
    """A node's own agent is dropped when the node binds another one."""
    if agent is not None and agent.scope == "workflow_only":
        service.delete_agent(agent)


def save(ctx, app, workflow: Workflow, node_id: str, payload: schemas.ComposerSavePayload) -> dict:
    strategy = payload.save_strategy.value
    binding = binding_of(app, workflow, node_id)
    agent = Agent.objects.filter(id=binding.agent_id).first() if binding and binding.agent_id else None
    job = normalized_job(
        payload.node_job.model_dump(mode="json") if payload.node_job else (json.loads(binding.node_job_config) if binding else None)
    )
    current_id = binding.current_snapshot_id if binding else None
    binding_type = binding.binding_type if binding else "inline_agent"
    soul = souls.normalized(payload.agent_soul.model_dump(mode="json")) if payload.agent_soul else None
    locked = payload.soul_lock.locked
    with transaction.atomic():
        if strategy == "node_job_only":
            if agent is None:
                agent = _new_workflow_agent(ctx, app, workflow, node_id, soul or souls.default_soul())
                _bind(ctx, app, workflow, node_id, "inline_agent", agent, agent.active_config_snapshot_id, job)
            else:
                if agent.scope == "workflow_only" and soul is not None and not locked:
                    snapshot = AgentConfigSnapshot.objects.get(id=str(current_id))
                    snapshot.config_snapshot, snapshot.updated_at = souls.dump(soul), utcnow()
                    snapshot.save(update_fields=["config_snapshot", "updated_at"])
                _bind(ctx, app, workflow, node_id, binding_type, agent, current_id, job)
        elif strategy == "save_to_roster":
            if agent is not None and agent.scope == "roster":
                raise composer_error("Workflow agent node is already bound to a roster agent.")
            roster = service.create_roster_agent(
                ctx,
                name=payload.new_agent_name or "Untitled Agent",  # zr: saved to the roster without a name
                description=payload.description or "",
                role=payload.role or "",
                soul=soul or souls.default_soul(),
            )
            snapshot, _draft, _kind = service.publish(roster, ctx.account.id)
            _bind(ctx, app, workflow, node_id, "roster_agent", roster, snapshot.id, job)
            _retire_workflow_agent(agent)
        else:
            if agent is None or agent.scope != "roster":
                raise composer_error("Workflow agent node must be bound to a roster agent.")
            if strategy == "save_to_current_version":
                if locked:
                    raise ApiError(400, "agent_soul_locked_error", "Agent Soul is locked for this workflow node.")
                snapshot = AgentConfigSnapshot.objects.get(id=str(current_id))
                snapshot.config_snapshot, snapshot.updated_at = souls.dump(soul or souls.load(snapshot.config_snapshot)), utcnow()
                snapshot.save(update_fields=["config_snapshot", "updated_at"])
                _bind(ctx, app, workflow, node_id, "roster_agent", agent, snapshot.id, job)
            elif strategy == "save_as_new_version":
                previous = agent.active_config_snapshot_id
                snapshot = service.new_snapshot(
                    agent, soul or service.current_soul(agent), ctx.account.id, version_note=payload.version_note
                )
                service.record_revision(agent, previous, snapshot.id, "publish_draft", ctx.account.id, version_note=payload.version_note)
                agent.active_config_snapshot_id, agent.active_config_is_published, agent.updated_at = snapshot.id, True, utcnow()
                agent.save(update_fields=["active_config_snapshot_id", "active_config_is_published", "updated_at"])
                _bind(ctx, app, workflow, node_id, "roster_agent", agent, snapshot.id, job)
            elif strategy == "save_as_new_agent":
                roster = service.create_roster_agent(
                    ctx,
                    name=payload.new_agent_name or f"{agent.name} copy",
                    description=payload.description or "",
                    role=payload.role or "",
                    soul=soul or service.current_soul(agent),
                )
                snapshot, _draft, _kind = service.publish(roster, ctx.account.id)
                _bind(ctx, app, workflow, node_id, "roster_agent", roster, snapshot.id, job)
    return answer(ctx, app, workflow, node_id, validation={"warnings": [], "knowledge_retrieval_placeholder": []})


def copy_from_roster(ctx, app, workflow: Workflow, node_id: str, payload) -> dict:
    binding = binding_of(app, workflow, node_id)
    agent = Agent.objects.filter(id=binding.agent_id).first() if binding and binding.agent_id else None
    key = IDEMPOTENCY_KEY.format(workflow.id, node_id, payload.idempotency_key) if payload.idempotency_key else None
    if key and binding is not None and kv.get_json(key) == str(binding.agent_id):
        return answer(ctx, app, workflow, node_id)
    if agent is None or agent.scope != "roster":
        raise composer_error("Workflow agent node must be bound to a roster agent.")
    if str(agent.id) != payload.source_agent_id:
        raise composer_error("Source agent does not match the current workflow node binding.")
    if binding is None:
        raise composer_error("Workflow agent node must be bound to a roster agent.")
    source_id = payload.source_snapshot_id or binding.current_snapshot_id
    source = AgentConfigSnapshot.objects.filter(id=source_id, agent_id=agent.id).first() if source_id else None
    soul = souls.load(source.config_snapshot) if source else service.current_soul(agent)
    with transaction.atomic():
        copy = _new_workflow_agent(ctx, app, workflow, node_id, soul, name=agent.name, description=agent.description, role=agent.role)
        _bind(ctx, app, workflow, node_id, "inline_agent", copy, copy.active_config_snapshot_id, json.loads(binding.node_job_config))
    if key:
        kv.set_json(key, str(copy.id), 86400)
    return answer(ctx, app, workflow, node_id)


def node_agent(app, node_id: str | None) -> Agent:
    """The agent of a node of the app's draft workflow (the `apps/<id>/agent/config/*` routes)."""
    if app.mode not in ("workflow", "advanced-chat"):
        raise ApiError(404, "app_not_found", "App mode is not in the supported list: {'workflow', 'advanced-chat'}")
    workflow = Workflow.objects.filter(app_id=app.id, version="draft").first()
    binding = binding_of(app, workflow, node_id) if workflow is not None and node_id else None
    agent = Agent.objects.filter(id=binding.agent_id, status="active").first() if binding and binding.agent_id else None
    if agent is None:
        raise ApiError(400, "agent_not_bound", "no agent is bound for this app/node")
    return agent


def snapshot_query(value):
    """A snapshot id given to the composer (anything but an id fails like Dify's unchecked lookup)."""
    import uuid

    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise internal_error() from exc


def delete_app_agents(app_id):
    """Drop the node bindings and node agents of an app that is deleted."""
    for agent in Agent.objects.filter(app_id=app_id, scope="workflow_only"):
        service.delete_agent(agent)
    WorkflowAgentNodeBinding.objects.filter(app_id=app_id).delete()
