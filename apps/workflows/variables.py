"""Workflow variables: environment and conversation variables kept on a workflow version, and the
draft variables the debugger keeps between draft runs [Hợp đồng: item fields id, type, name,
description, selector, value_type, value, edited, visible, is_truncated, full_content].

Measured on Dify 1.20.0 (flows q, r, s):
- a draft run keeps every output of every node as a "node" variable (one per app, account, node and
  name), newest first in the list; the start node run on its own also keeps its sys.* values as
  "sys" variables (flow q), a graph run does not; the assigner keeps a hidden "__dummy__" and the conversation
  variables it changed ("conversation" variables)
- editing marks a variable edited; reset takes the value back from the node execution that wrote it,
  or removes the variable (204) when that execution has no output of that name
- secret environment variables are stored encrypted; the draft shows them masked, the variable
  inspector shows the plain value; "[__HIDDEN__]" sent back keeps the stored secret
"""

import json
from typing import Any

from graphon.variables.factory import build_segment
from graphon.variables.segments import Segment

from core import encryption
from core.errors import ApiError
from core.timefmt import utcnow

from .models import WorkflowDraftVariable, WorkflowNodeExecution

HIDDEN = "[__HIDDEN__]"
MASK = "*" * 20
ENV_TYPES = ("string", "number", "secret")


def _load(text: str | None, default):
    if not text:
        return default
    try:
        value = json.loads(text)
    except ValueError:
        return default
    return value if value != {} or default != [] else default


# ------------------------------------------------------------------------------------- environment


def environment_variables(workflow, decrypt: bool = False) -> list[dict]:
    items = _load(workflow.environment_variables, [])
    out = []
    for item in items:
        item = dict(item)
        if item.get("value_type") == "secret" and decrypt and item.get("value"):
            try:
                item["value"] = encryption.decrypt(workflow.tenant_id, item["value"])
            except Exception:  # noqa: BLE001 - an unreadable secret runs as empty
                item["value"] = ""
        out.append(item)
    return out


def masked_environment(workflow) -> list[dict]:
    return [dict(item, value=MASK) if item.get("value_type") == "secret" else item for item in environment_variables(workflow)]


def store_environment(workflow, items: list[dict]) -> list[dict]:
    """Encrypt secrets; a secret sent back as [__HIDDEN__] keeps its stored value."""
    old = {i.get("id"): i for i in environment_variables(workflow)}
    stored = []
    for raw in items:
        value_type = raw.get("value_type")
        if value_type not in ENV_TYPES:
            raise ApiError(400, "invalid_param", f"not supported value type {value_type}")
        item = {"value": raw.get("value"), "id": raw.get("id"), "name": raw.get("name"), "description": raw.get("description", ""),
                "value_type": value_type}
        if raw.get("selector") is not None:  # kept when given (zu: a variable the CLI sets carries ["env", <name>])
            item["selector"] = raw["selector"]
        if value_type == "secret":
            kept = old.get(item["id"], {}).get("value")
            if item["id"] in old and item["value"] in (HIDDEN, MASK, kept):  # unchanged secret: keep the stored ciphertext
                item["value"] = kept
            elif item["value"]:
                item["value"] = encryption.encrypt(workflow.tenant_id, str(item["value"]))
        stored.append(item)
    return stored


def inspector_environment(workflow) -> list[dict]:
    return [{"id": v["id"], "type": "env", "name": v["name"], "description": v.get("description", ""), "selector": ["env", v["name"]],
             "value_type": v["value_type"], "value": v.get("value"), "edited": False, "visible": True, "editable": True}
            for v in environment_variables(workflow, decrypt=True)]


# ------------------------------------------------------------------------------------- draft variables


def segment_type(value) -> str:
    """The value type a draft variable shows: graphon's segment type, with integers and floats as "number"."""
    try:
        kind = str(value.value_type) if isinstance(value, Segment) else str(build_segment(value).value_type)
    except Exception:  # noqa: BLE001
        kind = "object"
    return "number" if kind in ("integer", "float") else kind


def typed_segment(value_type: str | None, value) -> Segment:
    """A value as a segment of its declared type (an empty list declared array[string] stays array[string])."""
    from graphon.variables.factory import build_segment_with_type
    from graphon.variables.types import SegmentType

    try:
        return build_segment_with_type(SegmentType(value_type), value) if value_type else build_segment(value)
    except Exception:  # noqa: BLE001 - a value that does not fit its declared type keeps its own type
        return build_segment(value)


def fits_type(value_type: str | None, value) -> bool:
    """Whether a value can be kept as a variable of this declared type."""
    from graphon.variables.factory import build_segment_with_type
    from graphon.variables.types import SegmentType

    if not value_type:
        return True
    try:
        build_segment_with_type(SegmentType(value_type), value)
    except Exception:  # noqa: BLE001 - any refusal means the value does not fit
        return False
    return True


def _value_json(value) -> str:
    from .runner import jsonable

    return json.dumps(jsonable(value), ensure_ascii=False)


def upsert(app_id, user_id, node_id: str, name: str, value, value_type: str, *, node_execution_id=None, visible=True,
           editable=True, description: str = "") -> WorkflowDraftVariable:
    row = WorkflowDraftVariable.objects.filter(app_id=app_id, user_id=user_id, node_id=node_id, name=name).first()
    now = utcnow()
    if row is None:
        row = WorkflowDraftVariable(app_id=app_id, user_id=user_id, node_id=node_id, name=name, description=description, created_at=now)
    else:
        row.description = description
    row.selector = json.dumps([node_id, name])
    row.value_type = value_type
    from . import truncation
    from .runner import jsonable

    # sized as JSON (runtime values are segments and files); an uncut value is stored as before
    kept, whole = truncation.draft_value(jsonable(value)) if node_id not in ("conversation", "sys") else (value, None)
    row.value = _value_json(kept if whole is not None else value)
    if whole is not None:
        from apps.applications.models import App

        app = App.objects.filter(id=app_id).first()
        row.file_id = truncation.save_full(app.tenant_id, app_id, user_id, whole, value_type).id if app else None
    else:
        row.file_id = None
    row.visible, row.editable = visible, editable
    row.node_execution_id = node_execution_id
    row.last_edited_at = None
    row.updated_at = now
    row.save()
    return row


def save_node_outputs(spec, row: WorkflowNodeExecution, event, outputs: dict, sort_names: bool = False):
    """After a debugger run of a node: each output becomes a node variable (older variables of the node
    stay, as in Dify); a node without outputs keeps a hidden "__dummy__". A single-node run keeps them
    in name order with types read from the stored values, a graph run in output order with the types of
    the run's values. The assigner also writes the conversation variables it changed."""
    from .runner import jsonable

    user_id = spec.account_id
    if user_id is None:
        return
    result = event.node_run_result
    raw_outputs = dict(result.outputs or {})
    if row.node_type == "start" and not sort_names:
        raw_outputs = {k: v for k, v in raw_outputs.items() if "." not in k}  # a graph run keeps no system variables
    if row.node_type == "loop":
        raw_outputs.pop("loop_round", None)  # the loop keeps its loop variables, not its round count
    if row.node_type == "llm":
        raw_outputs.pop("finish_reason", None)  # kept on the node execution, not as a draft variable
    inside = bool(getattr(event, "container_id", ""))
    if inside and row.node_type not in ("assigner", "variable-assigner"):
        return  # nodes inside an iteration or loop keep no draft variables (only the assigner records its changes)
    if row.node_type in ("assigner", "variable-assigner"):  # the conversation variables it changed come first
        for change in jsonable((result.process_data or {}).get("__updated_variables") or []):
            change = change if isinstance(change, dict) else {}
            selector = change.get("selector") or []
            if len(selector) == 2 and selector[0] == "conversation":
                upsert(spec.app.id, user_id, "conversation", selector[1], change.get("new_value"), _conversation_type(spec, selector[1]),
                       node_execution_id=None)
    if not raw_outputs:
        upsert(spec.app.id, user_id, row.node_id, "__dummy__", None, "none", node_execution_id=row.id, visible=False, editable=False)
    for name in (sorted(raw_outputs) if sort_names else list(raw_outputs)) if not inside else []:
        value = raw_outputs[name]
        kind = segment_type(jsonable(value)) if sort_names else segment_type(value)
        if "." in name:  # the start node run on its own also keeps sys.* (as system variables, in the same name order)
            prefix, _, short = name.partition(".")
            if prefix == "sys":  # sys.files is a file list even when empty
                upsert(spec.app.id, user_id, "sys", short, value, "array[file]" if short == "files" else kind, node_execution_id=row.id)
            continue
        upsert(spec.app.id, user_id, row.node_id, name, value, kind, node_execution_id=row.id)


def _conversation_type(spec, name: str) -> str:
    for item in conversation_variables(spec.workflow):
        if item.get("name") == name:
            return item.get("value_type") or "string"
    return "string"


def conversation_variables(workflow) -> list[dict]:
    return _load(workflow.conversation_variables, [])


CONVERSATION_KEYS = ("id", "name", "value_type", "value", "description")


def stored_conversation_variables(items: list[dict]) -> list[dict]:
    """Conversation variables as a workflow keeps them (a selector the client sends is not kept)."""
    return [{"id": i.get("id"), "name": i.get("name"), "value_type": i.get("value_type"), "value": i.get("value"),
             "description": i.get("description") or ""} for i in items]


def conversation_rows(app_id, user_id, workflow) -> list[WorkflowDraftVariable]:
    """The debugger's conversation variables, created from the workflow's declarations the first time
    they are needed (in declaration order, so the newest-first list shows them reversed)."""
    have = {r.name: r for r in WorkflowDraftVariable.objects.filter(app_id=app_id, user_id=user_id, node_id="conversation")}
    for variable in conversation_variables(workflow):
        name = variable.get("name")
        if name and name not in have:
            have[name] = upsert(app_id, user_id, "conversation", name, variable.get("value"), variable.get("value_type") or "string",
                                description=variable.get("description") or "")
    return list(WorkflowDraftVariable.objects.filter(app_id=app_id, user_id=user_id, node_id="conversation")
                .order_by("-updated_at", "-created_at"))


def item(row: WorkflowDraftVariable, with_value: bool = False) -> dict:
    kind = {"conversation": "conversation", "sys": "sys"}.get(row.node_id, "node")
    out = {"id": str(row.id), "type": kind, "name": row.name, "description": row.description, "selector": json.loads(row.selector),
           "value_type": row.value_type, "edited": row.last_edited_at is not None, "visible": row.visible,
           "is_truncated": row.file_id is not None}
    if with_value:
        out["value"] = _load(row.value, None) if row.value not in ("", None) else None
        out["full_content"] = None
        if row.file_id is not None:
            from . import truncation
            from .models import WorkflowDraftVariableFile

            file_row = WorkflowDraftVariableFile.objects.filter(id=row.file_id).first()
            out["full_content"] = truncation.full_content(file_row) if file_row else None
    return out


def visible_rows(app_id, user_id):
    return WorkflowDraftVariable.objects.filter(app_id=app_id, user_id=user_id).order_by("-updated_at", "-created_at")


def edit(row: WorkflowDraftVariable, name: str | None, value: Any) -> WorkflowDraftVariable:
    if name is not None and name != row.name:
        row.name = name
        selector = json.loads(row.selector)
        row.selector = json.dumps([selector[0], name])
    if value is not None:
        row.value = _value_json(value)
    row.last_edited_at = utcnow()
    row.save()
    return row


def reset(row: WorkflowDraftVariable, workflow) -> WorkflowDraftVariable | None:
    """The value the variable had before editing, or None when the variable was removed."""
    if row.node_id == "conversation":
        default = next((v for v in conversation_variables(workflow) if v.get("name") == row.name), None)
        if default is None:
            row.delete()
            return None
        row.value = _value_json(default.get("value"))
        row.last_edited_at = None
        row.save()
        return row
    execution = WorkflowNodeExecution.objects.filter(id=row.node_execution_id).first() if row.node_execution_id else None
    outputs = _load(execution.outputs, {}) if execution else {}
    if row.name not in outputs:
        row.delete()
        return None
    row.value = _value_json(outputs[row.name])
    row.last_edited_at = None
    row.save()
    return row
