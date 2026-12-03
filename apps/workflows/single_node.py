"""Running one node of the draft on its own (the debugger's "run this step").

Inputs come under the keys of the node's variable mapping (`<node id>.<key>`, graphon's
extract_variable_selector_to_variable_mapping). A key the client leaves out is read from the
draft variables of earlier runs; when neither has it the run is refused with 400 "Variable key
<key> not found in user inputs." The node execution is kept with triggered_from "single-step" and
no workflow run, and answered as the node execution itself (process_data null when empty,
execution_metadata {} when empty).
"""

import json
import time
import uuid
from typing import Any, cast

from graphon.engine_events import node as ne
from graphon.runtime.init_params import InitParams
from graphon.runtime.runtime_state import RuntimeState
from graphon.runtime.variable_pool import VariablePool

from core.errors import ApiError, internal_error
from core.timefmt import utcnow

from . import storage
from . import variables as wvars
from .models import WorkflowDraftVariable, WorkflowNodeExecution
from .runner import RunSpec, jsonable, system_variables
from .runtime import files as wfiles
from .runtime.factory import NodeFactory, RunServices


def node_config(graph: dict, node_id: str) -> dict:
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == node_id), None)
    if node is None:
        from .views import PIPELINE_ROUTE, SNIPPET_ROUTE

        if PIPELINE_ROUTE.get() or SNIPPET_ROUTE.get():
            raise internal_error()  # a pipeline's or snippet's single-node run of an unknown node is a server error there
        raise ApiError(400, "invalid_param", f"Node {node_id} not found in workflow")
    return node


def _draft_value(app_id, user_id, selector: list[str]):
    row = WorkflowDraftVariable.objects.filter(app_id=app_id, user_id=user_id, node_id=selector[0], name=selector[1]).first()
    if row is None:
        return None, False
    try:
        value = json.loads(row.value) if row.value else None
    except ValueError:
        return None, False
    return value, True


def _file_value(tenant_id, value):
    if (
        isinstance(value, dict)
        and value.get("dify_model_identity") == "__dify__file__"
        or (isinstance(value, dict) and "transfer_method" in value)
    ):
        return wfiles.from_mapping(tenant_id, value)
    if isinstance(value, list) and value and all(isinstance(v, dict) and "transfer_method" in v for v in value):
        return [wfiles.from_mapping(tenant_id, v) for v in value]
    return value


def referenced_selectors(data, node_ids: set[str]) -> list[list[str]]:
    """Variable selectors written in a node's configuration ([node id, name, ...] lists whose first item is
    a node of the graph or sys/env/conversation)."""
    found: list[list[str]] = []

    def walk(value):
        if isinstance(value, list):
            if (
                len(value) >= 2
                and all(isinstance(v, str) for v in value)
                and (value[0] in node_ids or value[0] in ("sys", "env", "conversation"))
            ):
                found.append(list(value[:2]))
                return
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)

    walk(data)
    return found


def _preload_draft(spec: RunSpec, pool: VariablePool, graph: dict, config: dict):
    """The draft values of the variables the node's configuration refers to (nodes without a variable
    mapping, such as list operators, read their inputs from there)."""
    node_ids = {n["id"] for n in graph.get("nodes") or []} - {config["id"]}
    for selector in referenced_selectors(config.get("data") or {}, node_ids):
        if selector[0] in ("sys", "env"):
            continue
        value, found = _draft_value(spec.app.id, spec.account_id, selector)
        if found:
            pool.add(selector, _file_value(spec.tenant_id, value))


def _add(pool: VariablePool, selector: list[str], value) -> None:
    """A pipeline input field (rag.<owner>.<field>) joins the object of its owner; other values are
    stored under their node and name."""
    if selector[0] == "rag" and len(selector) == 3:
        current = pool.get(selector[:2])
        merged = dict(current.value) if current is not None and isinstance(current.value, dict) else {}
        merged[selector[2]] = value
        pool.add(selector[:2], merged)
        return
    pool.add(selector[:2], value)


def _aggregator_mapping(config: dict) -> dict:
    """The variables a variable aggregator reads, keyed as the console sends them for a single run ("gop.#start.ten#",
    zr): its own list, or the lists of its groups."""
    data = config["data"]
    settings_ = data.get("advanced_settings") or {}
    groups = (settings_.get("groups") or []) if settings_.get("group_enabled") else []
    selectors = [v for g in groups for v in g.get("variables") or []] if groups else data.get("variables") or []
    return {f"{config['id']}.#{'.'.join(sel)}#": list(sel) for sel in selectors if isinstance(sel, list) and len(sel) >= 2}


def build_pool(spec: RunSpec, factory_probe: NodeFactory, graph: dict, config: dict, user_inputs: dict, run_id: str) -> VariablePool:
    pool = VariablePool()
    _preload_draft(spec, pool, graph, config)
    for name, value in system_variables(spec, run_id).items():
        pool.add(("sys", name), value)
    for variable in wvars.environment_variables(spec.workflow, decrypt=True):
        pool.add(("env", variable["name"]), variable["value"])
    for variable in wvars.conversation_variables(spec.workflow):
        value, found = _draft_value(spec.app.id, spec.account_id, ["conversation", variable["name"]])
        pool.add(("conversation", variable["name"]), value if found else variable.get("value"))
    node_cls = factory_probe.node_class(config["data"])
    mapping = node_cls.extract_variable_selector_to_variable_mapping(graph_config=graph, config=cast(Any, config))
    if not mapping and config["data"].get("type") == "variable-aggregator":
        mapping = _aggregator_mapping(config)
    for key, selector in mapping.items():
        selector = list(selector)
        if len(selector) < 2:
            continue
        # the key without its node id is taken too: "#extract.text#" for "chunk.#extract.text#",
        # "input_selector" for "iter.input_selector" (za draft:node-run, containers:iteration)
        short = key.split(".", 1)[1] if "." in key else key
        if key in user_inputs or short in user_inputs:
            value = user_inputs[key] if key in user_inputs else user_inputs[short]
        elif config["data"].get("type") == "start" and selector[0] == config["id"]:
            continue
        else:
            value, found = _draft_value(spec.app.id, spec.account_id, selector[:2])
            if not found:
                if selector[0] in ("sys", "env", "conversation") and pool.get(selector) is not None:
                    continue
                raise ApiError(400, "invalid_param", f"Variable key {key} not found in user inputs.")
        _add(pool, selector, _file_value(spec.tenant_id, value))
    if config["data"].get("type") == "start":
        for name, value in user_inputs.items():
            pool.add((config["id"], name), _file_value(spec.tenant_id, value))
    return pool


def run_node(spec: RunSpec, node_id: str, user_inputs: dict) -> WorkflowNodeExecution:
    from .runtime.factory import unrunnable_node_type

    graph = json.loads(spec.workflow.graph)
    config = node_config(graph, node_id)
    missing = unrunnable_node_type({"nodes": [config]})
    if missing is not None:
        raise ApiError(400, "invalid_param", f"No class mapping found for node type: {missing}")
    run_id = str(uuid.uuid4())
    init_params = InitParams(workflow_id=str(spec.workflow.id), graph_config=graph, run_context={}, call_depth=0)
    services = RunServices(tenant_id=spec.tenant_id, app_id=str(spec.app.id), user_id=spec.user_ref, invoke_from="debugger")
    services.extras["single_node"] = True
    if spec.pipeline is not None:
        services.extras["pipeline"] = spec.pipeline
    probe = NodeFactory(
        graph_config=graph,
        init_params=init_params,
        runtime_state=RuntimeState(variable_pool=VariablePool(), start_at=0, workflow_id=str(spec.workflow.id)),
        services=services,
    )
    pool = build_pool(spec, probe, graph, config, user_inputs, run_id)
    runtime_state = RuntimeState(variable_pool=pool, start_at=time.time(), workflow_id=str(spec.workflow.id))
    factory = NodeFactory(graph_config=graph, init_params=init_params, runtime_state=runtime_state, services=services)
    node = factory.create_node(config)
    execution_id = uuid.uuid4()
    node.bind_execution_id(str(execution_id))
    started = time.perf_counter()
    row = WorkflowNodeExecution(id=execution_id, tenant_id=spec.tenant_id, app_id=spec.app.id, workflow_id=spec.workflow.id,
                                triggered_from="single-step", workflow_run_id=None, index=1, node_id=node_id,
                                node_type=config["data"]["type"], title=config["data"].get("title") or "", status="running",
                                created_by_role=spec.created_by_role, created_by=spec.created_by, created_at=utcnow())
    final = None
    from graphon.file.runtime import use_workflow_file_runtime

    with use_workflow_file_runtime(wfiles.FileRuntime()):
        for event in node.run():
            if isinstance(event, (ne.NodeRunSucceededEvent, ne.NodeRunFailedEvent, ne.NodeRunExceptionEvent)):
                final = event
    result = final.node_run_result if final is not None else None
    status = (
        "succeeded"
        if isinstance(final, ne.NodeRunSucceededEvent)
        else ("exception" if isinstance(final, ne.NodeRunExceptionEvent) else "failed")
    )
    if result is not None:
        row.inputs = json.dumps(jsonable(dict(result.inputs or {})), ensure_ascii=False) if result.inputs else None
        process = jsonable(dict(result.process_data or {}))
        row.process_data = json.dumps(process, ensure_ascii=False) if process else None
        # a failed run keeps no outputs; a finished one keeps them even when empty ({} for an assigner)
        failed = status in ("failed", "exception") and not result.outputs
        row.outputs = None if failed or result.outputs is None else json.dumps(jsonable(dict(result.outputs)), ensure_ascii=False)
        metadata = {str(k): jsonable(v) for k, v in dict(result.metadata or {}).items()}
        row.execution_metadata = json.dumps(metadata, ensure_ascii=False) if metadata else None
    row.status = status
    row.error = getattr(final, "error", None) if status != "succeeded" else None
    row.elapsed_time = time.perf_counter() - started
    row.finished_at = utcnow().replace(microsecond=0)
    storage.save_node(row)  # through the Celery repository when it is on, like a run's nodes (zx: last-run process_data {})
    if status in ("succeeded", "exception") and result is not None:
        _keep_outputs(spec, row, final)
    return row


def _keep_outputs(spec, row, event):
    outputs = jsonable(dict(event.node_run_result.outputs or {}))
    # an app's single-node run keeps its variables in name order, a pipeline's in output order (za draft:node-run)
    wvars.save_node_outputs(spec, row, event, outputs, sort_names=spec.app.mode != "rag-pipeline")
