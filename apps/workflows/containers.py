"""Running one iteration or loop node of the draft on its own (the debugger's container run).

The graph is the container with the nodes inside it, rooted at the container. Inputs come under the
keys of the container's variable mapping, missing ones from the draft variables, as for one node.
"""

import json
import uuid

from graphon.runtime.init_params import InitParams
from graphon.runtime.runtime_state import RuntimeState
from graphon.runtime.variable_pool import VariablePool

from .runner import RunSpec
from .runtime.factory import NodeFactory, RunServices
from .single_node import build_pool, node_config


def subgraph(graph: dict, container_id: str) -> dict:
    inside = {n["id"] for n in graph.get("nodes") or [] if n.get("parentId") == container_id
              or (n.get("data") or {}).get("iteration_id") == container_id or (n.get("data") or {}).get("loop_id") == container_id}
    keep = inside | {container_id}
    nodes = [n for n in graph.get("nodes") or [] if n["id"] in keep]
    edges = [e for e in graph.get("edges") or [] if e.get("source") in inside and e.get("target") in inside]
    return {"nodes": nodes, "edges": edges, "viewport": graph.get("viewport")}


def container_spec(spec: RunSpec, node_id: str, user_inputs: dict) -> RunSpec:
    graph = json.loads(spec.workflow.graph)
    config = node_config(graph, node_id)
    init_params = InitParams(workflow_id=str(spec.workflow.id), graph_config=graph, run_context={}, call_depth=0)
    services = RunServices(tenant_id=spec.tenant_id, app_id=str(spec.app.id), user_id=spec.user_ref, invoke_from="debugger")
    probe = NodeFactory(
        graph_config=graph,
        init_params=init_params,
        runtime_state=RuntimeState(variable_pool=VariablePool(), start_at=0, workflow_id=str(spec.workflow.id)),
        services=services,
    )
    spec.sys_workflow_run_id = str(uuid.uuid4())
    pool = build_pool(spec, probe, graph, config, user_inputs, spec.sys_workflow_run_id)
    spec.graph = subgraph(graph, node_id)
    spec.root_node_id = node_id
    spec.single_container = node_id
    spec.preset = {(n, k): v for n, values in pool.variable_dictionary.items() if n not in ("sys", "env") for k, v in values.items()}
    return spec
