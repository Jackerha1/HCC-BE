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
import re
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


def content_hash(draft) -> str:
    """The `draft_hash` of the CLI (/openapi/v1): it covers the whole draft, not only the graph [Hợp đồng: measured on
    Dify - it changes when an environment variable or a feature changes, while the console hash of the graph does not,
    and it never equals the console hash; it does not depend on the app]."""
    content = {"graph": json.loads(draft.graph or "{}"), "features": json.loads(draft.features or "{}"),
               "environment_variables": json.loads(draft.environment_variables or "[]"),
               "conversation_variables": json.loads(draft.conversation_variables or "[]")}
    return hashlib.sha256(("draft:" + json.dumps(content, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def workflow_type(app) -> str:
    if app.mode == "rag-pipeline":
        return "rag-pipeline"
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
    # a pipeline and a snippet keep their features as sent (no app features; zr: a snippet's draft synced without
    # features reads back `{}`)
    as_sent = app.mode == "rag-pipeline" or getattr(app, "is_snippet", False)
    draft.features = json.dumps(features if as_sent else normalized_features(features), ensure_ascii=False)
    if conversation_variables is not None:
        draft.conversation_variables = json.dumps(wvars.stored_conversation_variables(conversation_variables), ensure_ascii=False)
    if environment_variables is not None:
        draft.environment_variables = json.dumps(wvars.store_environment(draft, environment_variables), ensure_ascii=False)
    draft.updated_at = now
    draft.save()
    from apps.triggers.services import sync_webhooks

    sync_webhooks(app, graph, account_id)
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
    # a pipeline's and a snippet's versions are not numbered (za publish, zr publish: version_number null)
    pipeline = app.mode == "rag-pipeline"
    snippet = getattr(app, "is_snippet", False)
    with transaction.atomic():
        number = None
        if not pipeline and not snippet:
            counter, _ = WorkflowVersionCounter.objects.select_for_update().get_or_create(app_id=app.id,
                                                                                         defaults={"last_version_number": 0})
            counter.last_version_number += 1
            counter.save()
            number = counter.last_version_number
        now = datetime.now(UTC).replace(tzinfo=None)
        version = Workflow.objects.create(
            tenant_id=app.tenant_id, app_id=app.id, type=draft.type, version=str(now), graph=draft.graph, features=draft.features,
            created_by=account_id, created_at=now.replace(microsecond=0), updated_by=None, updated_at=now.replace(microsecond=0),
            environment_variables=draft.environment_variables, conversation_variables=draft.conversation_variables,
            marked_name=marked_name or "", marked_comment=marked_comment or "", rag_pipeline_variables=draft.rag_pipeline_variables,
            kind=draft.kind, version_number=number)
        app.workflow_id = version.id
        app.updated_by, app.updated_at = account_id, utcnow_seconds()
        if snippet:  # a snippet counts its publications (zr: version 1 -> 2 -> 3)
            app.is_published, app.version = True, app.version + 1
            app.save(update_fields=["workflow_id", "is_published", "version", "updated_by", "updated_at"])
            return version
        app.save(update_fields=["workflow_id", "updated_by", "updated_at"])
        if not pipeline:
            sync_dataset_joins(app, json.loads(version.graph))
            from apps.triggers.services import on_publish

            on_publish(app, version)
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
        owner = "pipeline" if app.mode == "rag-pipeline" else "snippet" if getattr(app, "is_snippet", False) else "app"
        raise ApiError(400, "bad_request", f"Cannot delete workflow that is currently in use by {owner} '{app.id}'")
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
        "tool_published": _tool_published(workflow),
        "environment_variables": wvars.masked_environment(workflow),
        "conversation_variables": conversation if isinstance(conversation, list) else [],
        "rag_pipeline_variables": _json(workflow.rag_pipeline_variables, []) or [],
        **_snippet_fields(workflow),
    }


def _snippet_fields(workflow: Workflow) -> dict:
    """A snippet's workflow also shows the snippet's input fields as they were given (zr draft, versions)."""
    from apps.snippets.service import CURRENT

    snippet = CURRENT.get()
    if snippet is None or str(snippet.id) != str(workflow.app_id):
        return {}
    return {"input_fields": snippet.fields()}


def _tool_published(workflow: Workflow) -> bool:
    """Whether the app is offered as a workflow tool (published versions only)."""
    if workflow.version == "draft":
        return False
    from apps.tools.models import WorkflowToolProvider

    return WorkflowToolProvider.objects.filter(app_id=workflow.app_id).exists()


SELECTOR_KEYS = ("value_selector", "variable_selector")
TEMPLATE_REF = re.compile(r"\{\{#([a-zA-Z0-9_]+)\.[a-zA-Z0-9_.]+#\}\}")
MERGING_TYPES = ("variable-aggregator", "variable-assigner")


def _references(data, nodes: set) -> list[str]:
    """Node ids a node's data reads from (selectors and {{#node.var#}} templates), in order."""
    out: list[str] = []

    def walk(value, key=None):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            if key in SELECTOR_KEYS and value and isinstance(value[0], str):
                out.append(value[0])
            else:
                for item in value:
                    walk(item)
        elif isinstance(value, str):
            out.extend(TEMPLATE_REF.findall(value))

    walk(data)
    return [r for r in dict.fromkeys(out) if r in nodes]


def skipped_branch_warning(graph: dict) -> str | None:
    """Publishing warns about references to nodes a branch may skip: a node read by another node it does
    not always run before (ye: "end" reading the three outputs of a human-input node's branches)."""
    nodes = {n["id"]: n for n in graph.get("nodes") or [] if not (n.get("parentId") or (n.get("data") or {}).get("isInIteration")
                                                                   or (n.get("data") or {}).get("isInLoop"))}
    roots = [i for i, n in nodes.items() if (n.get("data") or {}).get("type") in ("start", "trigger-webhook", "trigger-schedule",
                                                                                  "trigger-plugin")]
    if not roots:
        return None
    preds: dict[str, set] = {i: set() for i in nodes}
    succs: dict[str, list] = {i: [] for i in nodes}
    for edge in graph.get("edges") or []:
        if edge.get("source") in nodes and edge.get("target") in nodes:
            preds[edge["target"]].add(edge["source"])
            succs[edge["source"]].append(edge["target"])
    reachable, todo = set(roots), list(roots)
    while todo:
        for nxt in succs[todo.pop()]:
            if nxt not in reachable:
                reachable.add(nxt)
                todo.append(nxt)
    dom = {i: ({i} if i in roots else set(reachable)) for i in reachable}
    changed = True
    while changed:
        changed = False
        for i in reachable:
            if i in roots:
                continue
            incoming = [dom[p] for p in preds[i] if p in reachable]
            new = ({i} | set.intersection(*incoming)) if incoming else {i}
            if new != dom[i]:
                dom[i], changed = new, True
    pairs = []
    for node_id, node in nodes.items():
        data = node.get("data") or {}
        if node_id not in reachable or data.get("type") in MERGING_TYPES:
            continue
        for ref in _references(data, set(nodes)):
            if ref != node_id and ref in reachable and ref not in dom[node_id]:
                pairs.append(f'"{data.get("title") or node_id}" ← "{(nodes[ref].get("data") or {}).get("title") or ref}"')
    if not pairs:
        return None
    pairs.reverse()
    return (f"{len(pairs)} variable references may read a skipped branch output. Use a Variable Aggregator or a default value — "
            + "; ".join(pairs) + ".")
