"""Draft, publishing and versions of an app's workflow [Hợp đồng: fields of the workflow detail; error
codes draft_workflow_not_exist, draft_workflow_not_sync].

Measured on Dify 1.20.0 (flows c, q, r, s):
- the draft hash is a function of the graph only (a features-only save keeps it; restoring a version
  gives the draft that version's hash), so a stale hash fails the save with 409 ("Workflow graph
  might have been modified, please refresh and resubmit.", flow c)
- publishing copies the draft into a new version named by its creation time (str of the UTC time with
  microseconds), numbered per app (workflow_version_counters), and makes it the app's workflow
- the versions list starts with the draft, then the versions newest first; the version in use and
  the draft cannot be deleted
- features saved without file_upload, text_to_speech or sensitive_word_avoidance come back with
  their empty defaults
"""

import hashlib
import json
from datetime import UTC, datetime

from django.db import transaction

from core.errors import ApiError
from core.timefmt import epoch, utcnow_seconds

from . import variables as wvars
from .models import Workflow, WorkflowVersionCounter
from .runner import account_brief

FEATURE_DEFAULTS = {"file_upload": {}, "text_to_speech": {"enabled": False, "voice": "", "language": ""},
                    "sensitive_word_avoidance": {"enabled": False}}


def graph_hash(graph: dict) -> str:
    return hashlib.sha256(json.dumps(graph, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def workflow_type(app) -> str:
    return "chat" if app.mode == "advanced-chat" else "workflow"


def get_draft(app) -> Workflow | None:
    return Workflow.objects.filter(app_id=app.id, version="draft").first()


def require_draft(app) -> Workflow:
    draft = get_draft(app)
    if draft is None:
        raise ApiError(404, "draft_workflow_not_exist", "Draft workflow need to be initialized.")
    return draft


def get_published(app) -> Workflow | None:
    return Workflow.objects.filter(id=app.workflow_id).first() if app.workflow_id else None


def normalized_features(features: dict) -> dict:
    out = dict(features or {})
    for key, value in FEATURE_DEFAULTS.items():
        out.setdefault(key, value)
    return out


def save_draft(app, account_id, *, graph: dict, features: dict, conversation_variables: list | None = None, hash_: str | None = None,
               environment_variables: list | None = None) -> Workflow:
    draft = get_draft(app)
    if draft is not None and hash_ is not None and hash_ != graph_hash(json.loads(draft.graph)):
        raise ApiError(409, "draft_workflow_not_sync", "Workflow graph might have been modified, please refresh and resubmit.")
    now = utcnow_seconds()
    if draft is None:
        draft = Workflow(tenant_id=app.tenant_id, app_id=app.id, type=workflow_type(app), version="draft", created_by=account_id,
                         created_at=now, environment_variables="[]", conversation_variables="[]")
    else:
        draft.updated_by = account_id
    draft.graph = json.dumps(graph, ensure_ascii=False)
    draft.features = json.dumps(normalized_features(features), ensure_ascii=False)
    if conversation_variables is not None:
        draft.conversation_variables = json.dumps(wvars.stored_conversation_variables(conversation_variables), ensure_ascii=False)
    if environment_variables is not None:
        draft.environment_variables = json.dumps(wvars.store_environment(draft, environment_variables), ensure_ascii=False)
    draft.updated_at = now
    draft.save()
    return draft


def sync_dataset_joins(app, graph: dict):
    """app_dataset_joins: the knowledge bases the app's knowledge-retrieval nodes use."""
    from apps.applications.models import AppDatasetJoin

    wanted: set[str] = set()
    for node in graph.get("nodes") or []:
        data = node.get("data") or {}
        if data.get("type") == "knowledge-retrieval":
            wanted.update(str(d) for d in data.get("dataset_ids") or [])
    have = {str(j.dataset_id): j for j in AppDatasetJoin.objects.filter(app_id=app.id)}
    for dataset_id, join in have.items():
        if dataset_id not in wanted:
            join.delete()
    for dataset_id in wanted - set(have):
        try:
            AppDatasetJoin.objects.create(app_id=app.id, dataset_id=dataset_id)
        except Exception:  # noqa: BLE001 - a malformed id in a draft graph is not a join
            continue


def publish(app, account_id, marked_name: str | None, marked_comment: str | None) -> Workflow:
    draft = require_draft(app)
    with transaction.atomic():
        counter, _ = WorkflowVersionCounter.objects.select_for_update().get_or_create(app_id=app.id, defaults={"last_version_number": 0})
        counter.last_version_number += 1
        counter.save()
        now = datetime.now(UTC).replace(tzinfo=None)
        version = Workflow.objects.create(
            tenant_id=app.tenant_id, app_id=app.id, type=draft.type, version=str(now), graph=draft.graph, features=draft.features,
            created_by=account_id, created_at=now.replace(microsecond=0), updated_by=None, updated_at=now.replace(microsecond=0),
            environment_variables=draft.environment_variables, conversation_variables=draft.conversation_variables,
            marked_name=marked_name or "", marked_comment=marked_comment or "", rag_pipeline_variables=draft.rag_pipeline_variables,
            kind=draft.kind, version_number=counter.last_version_number)
        app.workflow_id = version.id
        app.updated_by, app.updated_at = account_id, utcnow_seconds()
        app.save(update_fields=["workflow_id", "updated_by", "updated_at"])
        sync_dataset_joins(app, json.loads(version.graph))
    return version


def restore(app, account_id, version: Workflow) -> Workflow:
    draft = get_draft(app)
    graph = json.loads(version.graph)
    if draft is None:
        draft = Workflow(tenant_id=app.tenant_id, app_id=app.id, type=version.type, version="draft", created_by=account_id,
                         created_at=utcnow_seconds())
    draft.graph, draft.features = version.graph, version.features
    draft.environment_variables, draft.conversation_variables = version.environment_variables, version.conversation_variables
    draft.rag_pipeline_variables = version.rag_pipeline_variables
    draft.updated_by, draft.updated_at = account_id, utcnow_seconds()
    draft.save()
    _ = graph
    return draft


def delete_version(app, version: Workflow):
    if version.version == "draft":
        raise ApiError(400, "bad_request", "Cannot delete draft workflow versions")
    if app.workflow_id and str(app.workflow_id) == str(version.id):
        raise ApiError(400, "bad_request", f"Cannot delete workflow that is currently in use by app '{app.id}'")
    version.delete()


def _json(text, default):
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def detail(workflow: Workflow) -> dict:
    graph = _json(workflow.graph, {})
    conversation = _json(workflow.conversation_variables, [])
    return {
        "id": str(workflow.id),
        "graph": graph,
        "features": _json(workflow.features, {}),
        "hash": graph_hash(graph),
        "version": workflow.version,
        "version_number": workflow.version_number,
        "marked_name": workflow.marked_name,
        "marked_comment": workflow.marked_comment,
        "created_by": account_brief(workflow.created_by),
        "created_at": epoch(workflow.created_at),
        "updated_by": account_brief(workflow.updated_by) if workflow.updated_by else None,
        "updated_at": epoch(workflow.updated_at),
        "tool_published": False,
        "environment_variables": wvars.masked_environment(workflow),
        "conversation_variables": conversation if isinstance(conversation, list) else [],
        "rag_pipeline_variables": _json(workflow.rag_pipeline_variables, []) or [],
    }
