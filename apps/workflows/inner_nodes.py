"""Workflow-node calls the plugin daemon makes for a plugin [Hợp đồng: POST /inner/api/invoke/
llm/structured-output, /invoke/parameter-extractor, /invoke/question-classifier].

Measured on Dify 1.20.0 (flow j #46, #67, #68):
- structured output asks the model once (stream false) with a system message that explains the
  JSON format and gives the schema, then the plugin's messages; it answers one length-prefixed chunk
  (the blocking result) that also carries "structured_output", the JSON read from the answer text
- parameter-extractor and question-classifier run the workflow node itself on the plugin's query
  (no memory, the workspace's default end user, app_id "") and answer {"data": {"inputs",
  "outputs", "process_data"}, "error": ""}; the parameter extractor used its prompt mode
Not measured: a model with native structured output (here "json_schema" is passed as a model
parameter instead of the prompt), failures of the nodes (answered as {"data": null, "error"}).
"""

import json
import re
import time
import uuid

from graphon.engine_events import node as ne
from graphon.file.runtime import use_workflow_file_runtime
from graphon.runtime.init_params import InitParams
from graphon.runtime.runtime_state import RuntimeState
from graphon.runtime.variable_pool import VariablePool

from .runner import jsonable
from .runtime import files as wfiles
from .runtime.factory import NodeFactory, RunServices

STRUCTURED_OUTPUT_PROMPT = (
    "You’re a helpful AI assistant. You could answer questions and output in JSON format.\n"
    "constraints:\n"
    "    - You must output in JSON format.\n"
    "    - Strictly follow the provided JSON schema, including all field types.\n"
    "    - Use JSON true or false for boolean values, never strings.\n"
    "    - Use JSON numbers for numeric fields and JSON null where allowed by the schema.\n"
    "eg:\n"
    "    Here is the JSON schema:\n"
    '    {"additionalProperties": false, "properties": {"age": {"type": "number"}, "name": {"type": "string"}, '
    '"is_active": {"type": "boolean"}}, "required": ["name", "age", "is_active"], "type": "object"}\n'
    "\n"
    "    Here is the user's question:\n"
    "    My name is John Doe, I am 30 years old, and my account is active.\n"
    "\n"
    "    output:\n"
    '    {"name": "John Doe", "age": 30, "is_active": true}\n'
)
QUERY_SELECTOR = ["inner", "query"]


def structured_output_messages(schema: dict, messages: list[dict]) -> list[dict]:
    system = {"role": "system", "content": f"{STRUCTURED_OUTPUT_PROMPT}Here is the JSON schema:\n{json.dumps(schema)}\n",
              "name": None}
    return [system, *messages]


def parse_structured_output(text: str) -> dict:
    """The JSON object in a model answer (inside a ```json fence or bare)."""
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start, end = candidate.find("{"), candidate.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Failed to parse structured output: no JSON object in the answer")
    try:
        value = json.loads(candidate[start:end + 1])
    except ValueError as exc:
        raise ValueError(f"Failed to parse structured output: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("Failed to parse structured output: the answer is not a JSON object")
    return value


def native_structured_output(credentials: dict) -> bool:
    return str((credentials or {}).get("structured_output_support") or "").lower() == "supported"


def run_node(tenant_id: str, user_id: str, node_data: dict, query: str) -> dict:
    """Run one model node of graphon on its own and answer its result's inputs, outputs, process_data."""
    node_id = str(uuid.uuid4())
    config = {"id": node_id, "data": {"title": node_data.get("type", ""), "desc": "", **node_data}}
    graph = {"nodes": [config], "edges": []}
    pool = VariablePool()
    pool.add(QUERY_SELECTOR, query or "")
    workflow_id = str(uuid.uuid4())
    init_params = InitParams(workflow_id=workflow_id, graph_config=graph, run_context={}, call_depth=0)
    runtime_state = RuntimeState(variable_pool=pool, start_at=time.time(), workflow_id=workflow_id)
    services = RunServices(tenant_id=tenant_id, app_id="", user_id=user_id, invoke_from="service-api")
    node = NodeFactory(graph_config=graph, init_params=init_params, runtime_state=runtime_state, services=services).create_node(config)
    node.bind_execution_id(str(uuid.uuid4()))
    final = None
    with use_workflow_file_runtime(wfiles.FileRuntime()):
        for event in node.run():
            if isinstance(event, (ne.NodeRunSucceededEvent, ne.NodeRunFailedEvent, ne.NodeRunExceptionEvent)):
                final = event
    if final is None or not isinstance(final, ne.NodeRunSucceededEvent):
        raise RuntimeError(getattr(final, "error", None) or "node run failed")
    result = final.node_run_result
    with use_workflow_file_runtime(wfiles.FileRuntime()):
        return {"inputs": jsonable(dict(result.inputs or {})), "outputs": jsonable(dict(result.outputs or {})),
                "process_data": jsonable(dict(result.process_data or {}))}


def parameter_extractor_data(body: dict) -> dict:
    parameters = [{"options": [], **p} for p in body.get("parameters") or []]
    return {"type": "parameter-extractor", "model": body.get("model") or {}, "query": QUERY_SELECTOR, "parameters": parameters,
            "instruction": body.get("instruction") or "", "reasoning_mode": body.get("reasoning_mode") or "prompt"}


def question_classifier_data(body: dict) -> dict:
    return {"type": "question-classifier", "model": body.get("model") or {}, "query_variable_selector": QUERY_SELECTOR,
            "classes": body.get("classes") or [], "instruction": body.get("instruction") or ""}
