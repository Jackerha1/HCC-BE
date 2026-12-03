"""Running a workflow graph with graphon and answering like Dify 1.20.0.

One run: validate the start inputs, build the variable pool (system, environment, conversation and
start variables), build the graph with this backend's node factory, run graphon's engine, turn each
engine event into the SSE event Dify sends [Hợp đồng: event names and fields], and keep the run, its
node executions and (for debugger runs) the draft variables in the database.

Event shapes (measured on Dify 1.20.0, parity flows q, r, s):
  workflow app   {"event", "workflow_run_id", "task_id", "data": {...}}
  chat app       the same plus "conversation_id", "message_id", "created_at"; the answer streams as
                 "message" events and ends with "message_end" before "workflow_finished"
Node indexes count every node start of the run, including the hidden start nodes of iterations
and loops (their own events are not sent).
"""

import json
import queue
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connection
from graphon.engine import Engine
from graphon.engine.command.builtin.redis import RedisChannel
from graphon.engine.filter.builtin.response_stream.filter import ResponseStreamFilter
from graphon.engine.filter.protocol import EngineEventFilterContext
from graphon.engine.layer.base import Layer
from graphon.engine.layer.builtin.execution_limits import ExecutionLimitsLayer
from graphon.engine_events import agent as ae
from graphon.engine_events import graph as ge
from graphon.engine_events import iteration as ie
from graphon.engine_events import loop as le
from graphon.engine_events import node as ne
from graphon.file.models import File
from graphon.file.runtime import use_workflow_file_runtime
from graphon.graph.graph import Graph
from graphon.model_runtime.entities.llm_entities import LLMUsage
from graphon.runtime.init_params import InitParams
from graphon.runtime.runtime_state import RuntimeState
from graphon.runtime.variable_pool import VariablePool
from graphon.variables.segments import Segment
from graphon.workflow_type_encoder import WorkflowRuntimeTypeConverter

from apps.accounts.models import Account
from core import kv
from core.errors import ApiError
from core.http import Pings, sse_text
from core.timefmt import utcnow

from . import storage, truncation
from . import variables as wvars
from .models import WorkflowAppLog, WorkflowNodeExecution, WorkflowRun
from .runtime import files as wfiles
from .runtime.factory import NodeFactory, RunServices, unrunnable_node_type

HIDDEN_NODE_TYPES = ("iteration-start", "loop-start")
CONTAINER_TYPES = ("iteration", "loop")  # kept as node executions, reported by iteration_*/loop_* events
_converter = WorkflowRuntimeTypeConverter()


def jsonable(value: Any) -> Any:
    """Segments, files and other runtime values as plain JSON (files become their dict form, with signed URLs)."""
    if isinstance(value, Segment):
        value = value.value
    if isinstance(value, File):
        with use_workflow_file_runtime(wfiles.FileRuntime()):
            return dict(value.to_dict())
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    converted = _converter.value_to_json_encodable_recursive(value) if not isinstance(value, (str, int, float, bool, type(None))) else value
    return converted


def output_files(values: dict) -> list[dict]:
    """The files among output values (a file, or a list of files), each with a URL of its own."""
    out = []
    for value in values.values():
        value = value.value if isinstance(value, Segment) else value
        items = value if isinstance(value, (list, tuple)) else [value]
        out += [jsonable(item) for item in items if isinstance(item, File)]
    return out


def epoch(moment: datetime | None) -> int | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


def naive(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def account_brief(account_id) -> dict:
    account = Account.objects.filter(id=account_id).first() if account_id else None
    return {"id": str(account.id), "name": account.name, "email": account.email} if account else {}


CITATION_KEYS = ("position", "dataset_id", "dataset_name", "document_id", "document_name", "data_source_type", "segment_id",
                 "retriever_from", "score", "hit_count", "word_count", "segment_position", "index_node_hash", "content", "page",
                 "doc_metadata", "files", "summary", "title", "document_asset_id", "document_revision", "document_version",
                 "knowledge_fs_citation")


def citation(resource) -> dict:
    """A knowledge citation as a chat message's retriever_resources lists it [Hợp đồng: flow c]."""
    data = dict(resource)
    return {key: jsonable(data.get(key)) for key in CITATION_KEYS}


def web_node(data: dict) -> dict:
    """A node event as the web app gets it: no inputs, process data or outputs, no truncation flags and no
    agent strategy (flow v)."""
    out = {k: v for k, v in data.items() if not k.endswith("_truncated") and k != "agent_strategy"}
    for key in ("inputs", "process_data", "outputs"):
        if key in out:
            out[key] = None
    return out


class InputError(ApiError):
    def __init__(self, message: str):
        super().__init__(400, "invalid_param", message)


# ------------------------------------------------------------------------------------- run spec


@dataclass
class RunSpec:
    tenant_id: str
    app: Any
    workflow: Any  # the Workflow row whose graph runs (draft or published)
    inputs: dict
    files: list = field(default_factory=list)
    account_id: str | None = None  # console account (debugger)
    end_user: Any = None  # EndUser (Service API / web app)
    user_ref: str = ""  # sys.user_id: account id, or the end user's session id
    invoke_from: str = "debugger"
    triggered_from: str = "debugging"
    chat: Any = None  # ChatContext for advanced-chat runs
    graph: dict | None = None  # graph to run (defaults to the workflow's)
    root_node_id: str | None = None
    single_container: str | None = None  # node id of an iteration/loop run on its own
    preset: dict = field(default_factory=dict)  # (node id, name) -> value put in the pool before the run (container runs)
    sys_workflow_run_id: str | None = None  # container runs: sys.workflow_run_id is an id of its own, not the run's
    app_log_from: str | None = None  # runs of the published app keep a workflow app log ("service-api", "web-app")
    # RAG pipeline runs: {"datasource_type", "datasource_info", "variables" (the pipeline's input fields),
    # "document_id", "original_document_id", "batch", "dataset_id"}; the root is the chosen datasource node
    pipeline: dict | None = None

    @property
    def created_by_role(self) -> str:
        return "end_user" if self.end_user is not None else "account"

    @property
    def created_by(self) -> str:
        return str(self.end_user.id) if self.end_user is not None else str(self.account_id)


def graph_of(spec: "RunSpec") -> dict:
    return spec.graph if spec.graph is not None else json.loads(spec.workflow.graph)


def start_node(graph: dict) -> dict | None:
    return next((n for n in graph.get("nodes", []) if (n.get("data") or {}).get("type") == "start"), None)


def pipeline_inputs(spec: RunSpec) -> dict:
    """The pipeline's input fields of the run's data source (shared ones and the source's own) checked as a
    start node's: a required field without value or default is refused."""
    root = spec.root_node_id
    values = dict(spec.inputs or {})
    for variable in (spec.pipeline or {}).get("variables") or []:
        if variable.get("belong_to_node_id") not in ("shared", root):
            continue
        name = variable.get("variable")
        # a default value does not stand in for a required field the run did not send (za draft:run-invalid)
        if values.get(name) in (None, "") and variable.get("required"):
            raise InputError(f"{name} is required in input form")
    return values


def validate_inputs(spec: RunSpec, graph: dict) -> dict:
    """Start-node inputs checked and converted (files become file values), as the run form sends them."""
    if spec.pipeline is not None:
        return pipeline_inputs(spec)
    node = start_node(graph)
    if node is None:
        from .runtime.triggers import trigger_root

        # A trigger root takes what the trigger brought (webhook_body, webhook_data, ...) as it is.
        return dict(spec.inputs or {}) if trigger_root(graph) else {}
    values: dict = {}
    for variable in (node.get("data") or {}).get("variables") or []:
        name, kind = variable.get("variable"), variable.get("type")
        value = spec.inputs.get(name)
        if value in (None, "") and kind not in ("checkbox",):
            if variable.get("required"):
                raise InputError(f"{name} is required in input form")
            if variable.get("default") not in (None, ""):
                value = variable.get("default")
            else:
                # an optional input left out runs as null; one sent empty stays "" (zx: "dai": "" reads back "")
                values[name] = value
                continue
        if kind in ("text-input", "paragraph", "select") and value is not None:
            if not isinstance(value, str):
                raise InputError(f"{name} in input form must be a string")
            if kind == "select" and variable.get("options") and value not in variable["options"]:
                raise InputError(f"{name} in input form must be one of the following: {variable['options']}")
            if variable.get("max_length") and len(value) > int(variable["max_length"]):
                raise InputError(f"{name} in input form must be less than {variable['max_length']} characters")
        elif kind == "number" and value is not None:
            if isinstance(value, str):
                try:
                    value = float(value) if "." in value else int(value)
                except ValueError as exc:
                    raise InputError(f"{name} in input form must be a valid number") from exc
            elif not isinstance(value, (int, float)) or isinstance(value, bool):
                raise InputError(f"{name} in input form must be a valid number")
        elif kind == "file" and value is not None:
            value = wfiles.from_mapping(spec.tenant_id, value)
        elif kind == "file-list" and value is not None:
            value = [wfiles.from_mapping(spec.tenant_id, item) for item in value]
        values[name] = value
    return values


# ------------------------------------------------------------------------------------- engine


PIPELINE_SYS = ("document_id", "original_document_id", "batch", "dataset_id", "datasource_type", "datasource_info", "invoke_from")


def system_variables(spec: RunSpec, run_id: str) -> dict:
    if spec.pipeline is not None:
        out: dict[str, Any] = {"files": [], "user_id": spec.user_ref, "app_id": str(spec.app.id), "workflow_id": str(spec.workflow.id),
                               "workflow_run_id": spec.sys_workflow_run_id or run_id}
        for key in PIPELINE_SYS:
            if spec.pipeline.get(key) is not None:
                out[key] = spec.pipeline[key]
        return out
    # Key order as Dify keeps the run inputs (a JSON text with ASCII escapes, GET /v1/workflows/run/<id>, flow u).
    out = {"files": [wfiles.from_mapping(spec.tenant_id, f) for f in spec.files or []], "user_id": spec.user_ref,
           "app_id": str(spec.app.id), "timestamp": int(time.time()), "workflow_id": str(spec.workflow.id),
           "workflow_run_id": spec.sys_workflow_run_id or run_id}
    if spec.single_container and spec.chat is not None:
        del out["workflow_run_id"]  # a chatflow's container run has no sys.workflow_run_id
    if spec.chat is not None:
        out.update(query=spec.chat.query, conversation_id=str(spec.chat.conversation.id), dialogue_count=spec.chat.dialogue_count)
    return out


def build_pool(spec: RunSpec, run_id: str, start_inputs: dict, start_id: str | None) -> VariablePool:
    pool = VariablePool()
    for name, value in system_variables(spec, run_id).items():
        pool.add(("sys", name), value)
    for variable in wvars.environment_variables(spec.workflow, decrypt=True):
        pool.add(("env", variable["name"]), variable["value"])
    if spec.chat is not None:
        types = {v["name"]: v.get("value_type") for v in wvars.conversation_variables(spec.workflow)}
        for name, value in spec.chat.conversation_values().items():
            pool.add(("conversation", name), wvars.typed_segment(types.get(name), value))
    if start_id:
        for name, value in start_inputs.items():
            pool.add((start_id, name), value)
    if spec.pipeline is not None:
        # Input fields are read as rag.<owner>.<field>; the pool holds two-part selectors, so each owner's
        # fields are one object under ("rag", owner) and the third part is a key of it.
        groups: dict[str, dict] = {}
        for variable in spec.pipeline.get("variables") or []:
            name, owner = variable.get("variable"), variable.get("belong_to_node_id")
            value = start_inputs.get(name, variable.get("default_value"))
            if value is not None:
                groups.setdefault(owner, {})[name] = value
        for owner, values in groups.items():
            pool.add(("rag", owner), values)
    if getattr(spec.app, "is_snippet", False):
        # a snippet's nodes read its inputs as start.<name>, whatever node holds them
        for name, value in (start_inputs or {}).items():
            pool.add(("start", name), value)
    for selector, value in spec.preset.items():
        pool.add(selector, value)
    return pool


def channel_key(task_id: str) -> str:
    return f"workflow:{task_id}:commands"


STOP_POLL_SECONDS = 0.2


def _stop_key(task_id: str) -> str:
    return kv.key(f"workflow_stop:{task_id}")


def request_stop(task_id: str):
    """Stop a running task (stop route). The run ends at once, as in Dify (its event pipeline stops
    listening): the stream answers workflow_finished "stopped" and the running node is marked failed,
    while the engine gets the abort command and winds down in the background. A task id that is not a
    UUID is refused on the console, web app and Service API routes alike (Dify 1.20.0, sdk-check)."""
    from graphon.engine.command.entities import AbortCommand

    from .views import PIPELINE_ROUTE

    try:
        uuid.UUID(str(task_id))
    except ValueError as exc:
        if PIPELINE_ROUTE.get():
            return  # a pipeline's stop route takes any task id (za stop:draft, "not-a-task" answers success)
        raise ApiError(400, "invalid_param", "Invalid task ID: expected a UUID") from exc
    kv.client().set(_stop_key(task_id), "1", ex=600)
    RedisChannel(kv.client(), channel_key(task_id)).send_command(AbortCommand(reason="User requested stop"))


def stop_requested(task_id: str) -> bool:
    return bool(kv.client().exists(_stop_key(task_id)))


class ConnectionLayer(Layer):
    """Hands each worker thread's database connection back to the pool after every node.

    graphon runs nodes in worker threads that end with the run. Django opens one connection per thread,
    and a thread that ends without closing it keeps that pool slot forever."""

    @contextmanager
    def node_run_context(self, node, *, parent_execution_id=None):
        try:
            yield
        finally:
            connection.close()


class ResponseLayer(Layer):
    """Runs graphon's response stream filter on each event as the engine publishes it (in the engine's
    own order), so an answer only streams variables whose node has already reported its result."""

    def __init__(self):
        super().__init__()
        self.filter = ResponseStreamFilter()
        self.out: deque = deque()

    def start(self, engine: Engine):
        self.filter.initialize(EngineEventFilterContext.from_engine(engine))

    def on_event(self, event) -> None:
        self.out.extend(self.filter.on_event(event))

    def drain(self):
        while self.out:
            yield self.out.popleft()

    def finish(self):
        yield from self.drain()
        yield from self.filter.flush()


# ------------------------------------------------------------------------------------- SSE payloads


@dataclass
class _Exec:
    row: WorkflowNodeExecution
    index: int
    started: float
    node_type: str


class RunStream:
    """Runs one graph and yields Dify's SSE payloads while keeping the database up to date."""

    def __init__(self, spec: RunSpec):
        self.spec = spec
        self.graph = spec.graph if spec.graph is not None else json.loads(spec.workflow.graph)
        if getattr(spec.app, "is_snippet", False) and spec.root_node_id is None:
            self.graph = spec.app.with_virtual_start(self.graph)  # a snippet runs behind a start node of its input fields
        self.task_id = str(uuid.uuid4())
        self.run_id = str(uuid.uuid4())
        self.index = 0
        self.execs: dict[str, _Exec] = {}
        self.exceptions = 0
        self.outputs: dict | None = {}
        self.status = "running"
        self.error: str | None = None
        self.files: list = []
        self.answer_parts: list[str] = []
        self.started = time.perf_counter()
        self.run: WorkflowRun | None = None
        self.total_tokens = 0
        self.usage = LLMUsage.empty_usage()
        self.pool: VariablePool | None = None
        self.steps = 0  # node runs outside containers, retries included (total_steps)
        self.retriever_resources: list[dict] = []  # knowledge citations of the model nodes (chat message_end)

    # ------------------------------------------------------------ envelopes
    def envelope(self, event: str, data: dict) -> dict:
        if self.spec.invoke_from in ("web-app", "explore") and event in ("node_started", "node_finished", "node_retry"):
            data = web_node(data)
        out: dict = {"event": event, "workflow_run_id": self.run_id, "task_id": self.task_id, "data": data}
        if self.spec.chat is not None:
            out.update(conversation_id=str(self.spec.chat.conversation.id), message_id=str(self.spec.chat.message.id),
                       created_at=epoch(self.spec.chat.message.created_at))
        return out

    # ------------------------------------------------------------ run record
    def _create_run(self, inputs_for_record: dict):
        self.run = WorkflowRun(
            id=self.run_id, tenant_id=self.spec.tenant_id, app_id=self.spec.app.id, workflow_id=self.spec.workflow.id,
            type=self.spec.workflow.type, triggered_from=self.spec.triggered_from, version=self.spec.workflow.version,
            graph=json.dumps(self.graph, ensure_ascii=False), inputs=json.dumps(jsonable(inputs_for_record)),
            status="running", created_by_role=self.spec.created_by_role, created_by=self.spec.created_by, created_at=utcnow())
        storage.save_run(self.run, force_insert=True)

    def _finish_run(self, save: bool = True):
        run = self.run
        assert run is not None
        run.status = self.status
        run.outputs = json.dumps(jsonable(self.outputs), ensure_ascii=False) if self.outputs is not None else None
        run.error = self.error
        run.elapsed_time = time.perf_counter() - self.started
        run.total_tokens = self.total_tokens
        run.total_steps = self.steps
        run.exceptions_count = self.exceptions
        run.finished_at = utcnow().replace(microsecond=0)
        if not save:
            return
        storage.save_run(run)
        if self.spec.chat is None and self.spec.pipeline is None:
            from apps.tracing.tasks import enqueue_workflow_run

            enqueue_workflow_run(self.spec.app, run)
        if self.spec.app_log_from:
            WorkflowAppLog.objects.create(tenant_id=self.spec.tenant_id, app_id=self.spec.app.id, workflow_id=self.spec.workflow.id,
                                          workflow_run_id=run.id, created_from=self.spec.app_log_from,
                                          created_by_role=self.spec.created_by_role, created_by=self.spec.created_by,
                                          created_at=utcnow().replace(microsecond=0))

    @property
    def index_steps(self) -> int:
        return len([e for e in self.execs.values() if e.node_type not in HIDDEN_NODE_TYPES]) if self.execs else 0

    def started_payload(self, inputs: dict) -> dict:
        assert self.run is not None
        return self.envelope("workflow_started", {"id": self.run_id, "workflow_id": str(self.spec.workflow.id), "inputs": jsonable(inputs),
                                                  "created_at": epoch(self.run.created_at), "reason": "initial"})

    def finished_payload(self) -> dict:
        assert self.run is not None
        data = {"id": self.run_id, "workflow_id": str(self.spec.workflow.id), "status": self.status, "outputs": jsonable(self.outputs),
                "error": self.error, "elapsed_time": self.run.elapsed_time, "total_tokens": self.total_tokens,
                "total_steps": self.run.total_steps, "created_by": self.created_by_payload(), "created_at": epoch(self.run.created_at),
                "finished_at": epoch(self.run.finished_at), "exceptions_count": self.exceptions, "files": self.files}
        return self.envelope("workflow_finished", data)

    def created_by_payload(self) -> dict:
        if self.spec.end_user is not None:
            return {"id": str(self.spec.end_user.id), "user": self.spec.end_user.session_id}
        return account_brief(self.spec.account_id)

    # ------------------------------------------------------------ node executions
    def _container_ids(self, event) -> tuple[str | None, str | None]:
        meta = dict(event.node_run_result.metadata or {}) if getattr(event, "node_run_result", None) else {}
        it = meta.get("iteration_id")
        lp = meta.get("loop_id")
        if not it and not lp and str(getattr(event, "container_id", "") or ""):
            container = self.container_types.get(event.container_id)
            if container == "iteration":
                it = event.container_id
            elif container == "loop":
                lp = event.container_id
        return it, lp

    @property
    def container_types(self) -> dict:
        if not hasattr(self, "_container_types"):
            self._container_types = {n["id"]: (n.get("data") or {}).get("type") for n in self.graph.get("nodes", [])}
        return self._container_types

    def node_started(self, event: ne.NodeRunStartedEvent) -> dict | None:
        if getattr(self, "resume_snapshot", None):
            kept = WorkflowNodeExecution.objects.filter(id=event.id, workflow_run_id=self.run_id).first()
            if kept is not None:
                return self._node_restarted(event, kept)
        self.index += 1
        row = WorkflowNodeExecution(
            id=event.id, tenant_id=self.spec.tenant_id, app_id=self.spec.app.id, workflow_id=self.spec.workflow.id,
            triggered_from="workflow-run", workflow_run_id=self.run_id, index=self.index, predecessor_node_id=None, node_id=event.node_id,
            node_type=event.node_type, title=event.node_title, status="running", created_by_role=self.spec.created_by_role,
            created_by=self.spec.created_by, created_at=utcnow(), node_execution_id=event.id)
        self.execs[event.id] = _Exec(row, self.index, time.perf_counter(), event.node_type)
        if event.node_type in HIDDEN_NODE_TYPES:
            return None
        storage.save_node(row, force_insert=True)
        it, lp = self._container_ids(event)
        if not getattr(event, "container_id", ""):
            self.steps += 1
        if event.node_type in CONTAINER_TYPES:
            return None
        extras = dict(event.extras or {})
        if event.node_type == "datasource":
            from .runtime.pipeline_nodes import DatasourceNodeData, datasource_icon

            node = next((n for n in self.graph.get("nodes", []) if n["id"] == event.node_id), None)
            # the started event reads the provider's icon on its own (zb pipe:draft-run: one daemon call more than
            # the node's own run)
            extras = {"icon": datasource_icon(self.spec.tenant_id, DatasourceNodeData.model_validate(
                {**((node or {}).get("data") or {}), "type": "datasource"}))}
        if event.node_type == "tool":
            from apps.tools.runtime import node_extras

            node = next((n for n in self.graph.get("nodes", []) if n["id"] == event.node_id), None)
            cache = self.services.extras.setdefault("tool_targets", {}) if getattr(self, "services", None) else None
            extras = node_extras(self.spec.tenant_id, (node or {}).get("data") or {}, cache, (settings.CONSOLE_API_URL or "").rstrip("/"))
        strategy = None
        if event.node_type == "agent":
            from .runtime.agent import strategy_display

            node = next((n for n in self.graph.get("nodes", []) if n["id"] == event.node_id), None)
            cache = self.services.extras.setdefault("agent_targets", {}) if getattr(self, "services", None) else None
            strategy = strategy_display(self.spec.tenant_id, (node or {}).get("data") or {}, cache)
        return self.envelope("node_started", {
            "id": event.id, "node_id": event.node_id, "node_type": event.node_type, "title": event.node_title, "index": self.index,
            "predecessor_node_id": None, "inputs": None, "inputs_truncated": False, "created_at": epoch(row.created_at), "extras": extras,
            "iteration_id": it, "loop_id": lp, "agent_strategy": strategy})

    def _node_restarted(self, event, row) -> dict | None:
        """The node a run paused at, run again after the pause: its row goes on (index kept, one more step)."""
        self.execs[event.id] = _Exec(row, row.index, time.perf_counter() - (utcnow() - row.created_at).total_seconds(), event.node_type)
        if not getattr(event, "container_id", ""):
            self.steps += 1
        row.status = "running"
        storage.save_node(row, update_fields=["status"])
        return None

    def node_result(self, event, status: str, error: str | None = None, retry: bool = False) -> dict | None:
        info = self.execs.get(event.id)
        if info is None or info.node_type in HIDDEN_NODE_TYPES:
            return None
        result = event.node_run_result
        row = info.row
        outputs = jsonable(dict(result.outputs or {}))
        if info.node_type == "start" and self.spec.single_container is None:
            outputs = {k: v for k, v in outputs.items() if "." not in k}
        metadata = {str(k): jsonable(v) for k, v in dict(result.metadata or {}).items()}
        inputs = jsonable(dict(result.inputs or {}))
        process = jsonable(dict(result.process_data or {}))
        elapsed = time.perf_counter() - info.started
        it, lp = self._container_ids(event)
        if retry:
            retry_index = getattr(event, "retry_index", 0) or result.retry_index
            node_data = next((n.get("data") or {} for n in self.graph.get("nodes", []) if n.get("id") == event.node_id), {})
            retry_meta = {"error_strategy": node_data["error_strategy"]} if node_data.get("error_strategy") else None
            WorkflowNodeExecution.objects.create(
                id=uuid.uuid4(), tenant_id=row.tenant_id, app_id=row.app_id, workflow_id=row.workflow_id, triggered_from=row.triggered_from,
                workflow_run_id=row.workflow_run_id, index=info.index, node_id=row.node_id, node_type=row.node_type, title=row.title,
                inputs=json.dumps(inputs, ensure_ascii=False), process_data=json.dumps(process, ensure_ascii=False), outputs=json.dumps({}),
                status="retry", error=error, elapsed_time=elapsed, execution_metadata=json.dumps(retry_meta) if retry_meta else None,
                created_by_role=row.created_by_role, created_by=row.created_by, created_at=utcnow(), finished_at=utcnow(),
                node_execution_id=f"{event.id}:retry:{retry_index}")
            if not getattr(event, "container_id", ""):
                self.steps += 1
            info.started = time.perf_counter()
            return self.envelope("node_retry", {
                "id": event.id, "node_id": event.node_id, "node_type": event.node_type, "title": row.title, "index": info.index,
                "predecessor_node_id": None, "inputs": inputs, "inputs_truncated": False, "process_data": process,
                "process_data_truncated": False, "outputs": {},
                "outputs_truncated": False, "status": "retry", "error": error, "elapsed_time": elapsed, "execution_metadata": None,
                "created_at": epoch(row.created_at), "finished_at": epoch(utcnow()), "files": [], "iteration_id": it, "loop_id": lp,
                "retry_index": retry_index})
        draft_outputs = outputs  # draft variables keep their own cut (truncation.draft_value)
        whole = {"inputs": inputs, "process_data": process, "outputs": outputs}
        inputs, cut_inputs = truncation.node_part(inputs)
        process, cut_process = truncation.node_part(process)
        outputs, cut_outputs = truncation.node_part(outputs)
        flags = {"inputs_truncated": cut_inputs, "process_data_truncated": cut_process, "outputs_truncated": cut_outputs}
        row.inputs = json.dumps(inputs, ensure_ascii=False)
        row.process_data = json.dumps(process, ensure_ascii=False)
        row.outputs = json.dumps(outputs, ensure_ascii=False)
        row.status = status
        row.error = error
        row.elapsed_time = elapsed
        row.execution_metadata = json.dumps(metadata, ensure_ascii=False) if metadata else None
        row.finished_at = utcnow()
        storage.save_node(row)
        for part, cut in (("inputs", cut_inputs), ("process_data", cut_process), ("outputs", cut_outputs)):
            if cut:
                truncation.offload(row, part, whole[part])
        if result.llm_usage and result.llm_usage.total_tokens and not getattr(event, "container_id", ""):
            self.total_tokens += result.llm_usage.total_tokens
            self.usage = self.usage.plus(result.llm_usage)
        files = output_files(dict(result.outputs or {}))
        shown_error = (result.error or "Unknown error") if status == "exception" else error
        data = {"id": event.id, "node_id": event.node_id, "node_type": event.node_type, "title": row.title, "index": info.index,
                "predecessor_node_id": None, "inputs": inputs, "process_data": process, "outputs": outputs, **flags, "status": status,
                "error": shown_error,
                "elapsed_time": elapsed, "execution_metadata": metadata or None, "created_at": epoch(row.created_at),
                "finished_at": epoch(row.finished_at), "files": files, "iteration_id": it, "loop_id": lp}
        if self.spec.invoke_from == "debugger" and status in ("succeeded", "exception"):
            wvars.save_node_outputs(self.spec, row, event, draft_outputs)
        if info.node_type in CONTAINER_TYPES:
            return None
        return self.envelope("node_finished", data)

    # ------------------------------------------------------------ containers
    def container_event(self, event) -> dict | None:
        if isinstance(event, (ie.NodeRunIterationNextEvent, le.NodeRunLoopStartedEvent, le.NodeRunLoopNextEvent)):
            self.index += 1  # each round runs the container's start node, which takes an index without events
        kind = "iteration" if isinstance(event, (ie.NodeRunIterationStartedEvent, ie.NodeRunIterationNextEvent,
                                                  ie.NodeRunIterationSucceededEvent, ie.NodeRunIterationFailedEvent)) else "loop"
        base = {"id": event.node_id, "node_id": event.node_id, "node_type": event.node_type, "title": event.node_title, "extras": {}}
        now = epoch(utcnow())
        if isinstance(event, (ie.NodeRunIterationStartedEvent, le.NodeRunLoopStartedEvent)):
            return self.envelope(f"{kind}_started", {**base, "inputs": jsonable(dict(event.inputs or {})), "inputs_truncated": False,
                                                     "metadata": jsonable(dict(event.metadata or {})), "created_at": now})
        if isinstance(event, ie.NodeRunIterationNextEvent):
            return self.envelope("iteration_next", {**base, "index": event.index, "created_at": now})
        if isinstance(event, le.NodeRunLoopNextEvent):
            return self.envelope("loop_next", {**base, "index": event.index, "pre_loop_output": {}, "created_at": now})
        failed = isinstance(event, (ie.NodeRunIterationFailedEvent, le.NodeRunLoopFailedEvent))
        metadata = jsonable(dict(event.metadata or {}))
        return self.envelope(
            f"{kind}_completed",
            {
                **base,
                "inputs": jsonable(dict(event.inputs or {})),
                "inputs_truncated": False,
                "outputs": jsonable(dict(event.outputs or {})),
                "outputs_truncated": False,
                "status": "failed" if failed else "succeeded",
                "error": getattr(event, "error", None) if failed else None,
                "elapsed_time": (utcnow() - (naive(event.start_at) or utcnow())).total_seconds() if event.start_at else 0,
                "total_tokens": metadata.get("total_tokens", 0),
                "execution_metadata": metadata,
                "created_at": now,
                "finished_at": now,
                "steps": event.steps,
            },
        )

    # ------------------------------------------------------------ main loop
    def _engine(self, start_inputs: dict) -> Engine:
        from .runtime.triggers import trigger_root

        start = start_node(self.graph) or trigger_root(self.graph)
        root = self.spec.root_node_id or (start["id"] if start else None)
        snapshot = getattr(self, "resume_snapshot", None)
        if snapshot:  # a paused run going on: the engine state as it was kept at the pause
            runtime_state = RuntimeState.from_snapshot(snapshot)
            pool = runtime_state.variable_pool
        else:
            pool = build_pool(self.spec, self.run_id, start_inputs, start["id"] if start else None)
            runtime_state = RuntimeState(variable_pool=pool, start_at=time.time(), workflow_id=str(self.spec.workflow.id))
        self.pool = pool
        self.runtime_state = runtime_state
        init_params = InitParams(workflow_id=str(self.spec.workflow.id), graph_config=self.graph,
                                 run_context={"tenant_id": self.spec.tenant_id, "app_id": str(self.spec.app.id),
                                              "user_id": self.spec.user_ref, "invoke_from": self.spec.invoke_from},
                                 call_depth=0)
        services = RunServices(tenant_id=self.spec.tenant_id, app_id=str(self.spec.app.id), user_id=self.spec.user_ref,
                               invoke_from=self.spec.invoke_from, memory=self.spec.chat.memory() if self.spec.chat else None)
        if self.spec.pipeline is not None:
            services.extras["pipeline"] = self.spec.pipeline
        from .human_input import HitlCallback

        services.hitl = HitlCallback(self.spec, self)
        self.services = services
        factory = NodeFactory(graph_config=self.graph, init_params=init_params, runtime_state=runtime_state, services=services)
        # A container run on its own is rooted at the iteration or loop node, which is no root type.
        graph = Graph.init(
            graph_config=self.graph, node_factory=factory, root_node_id=root or "", skip_validation=bool(self.spec.single_container)
        )
        if snapshot:
            runtime_state.attach_graph(graph)
        engine = Engine(graph=graph, runtime_state=runtime_state, command_channel=RedisChannel(kv.client(), channel_key(self.task_id)),
                        workers=settings.GRAPH_ENGINE_MAX_WORKERS, file_runtime=wfiles.FileRuntime())
        engine.add_layer(
            ExecutionLimitsLayer(max_steps=settings.WORKFLOW_MAX_EXECUTION_STEPS, max_time=settings.WORKFLOW_MAX_EXECUTION_TIME)
        )
        engine.add_layer(ConnectionLayer())
        return engine

    def llm_usage(self) -> dict:
        """Usage of the run's model calls, summed (the message's usage in a chat run)."""
        return jsonable(self.usage.model_dump())

    def conversation_values(self) -> dict:
        """Conversation variables as the run left them."""
        out: dict = {}
        if self.pool is None:
            return out
        for item in wvars.conversation_variables(self.spec.workflow):
            segment = self.pool.get(("conversation", item["name"]))
            if segment is not None:
                out[item["name"]] = jsonable(segment.value)
        return out

    def rejected(self, error: str) -> Iterator[dict]:
        """Inputs refused before the run starts: Dify answers a started and a failed event under one id
        (the task id is the run id) and keeps no run."""
        self.task_id = self.run_id
        now = epoch(utcnow())
        yield self.envelope(
            "workflow_started",
            {
                "id": self.run_id,
                "workflow_id": str(self.spec.workflow.id),
                "inputs": jsonable(self.spec.inputs),
                "created_at": now,
                "reason": "initial",
            },
        )
        yield self.envelope("workflow_finished", {
            "id": self.run_id, "workflow_id": str(self.spec.workflow.id), "status": "failed", "outputs": None, "error": error,
            "elapsed_time": 0.0, "total_tokens": 0, "total_steps": 0, "created_by": {}, "created_at": now, "finished_at": now,
            "exceptions_count": 1, "files": []})

    def events(self) -> Iterator[dict]:
        graph_inputs_error = None
        missing = unrunnable_node_type(self.graph)
        if missing is not None:
            # The graph cannot be built: Dify answers an error event first, then a started and a failed run it does not keep.
            message = f"No class mapping found for node type: {missing}"
            yield {"event": "error", "workflow_run_id": None, "code": "invalid_param", "status": 400, "message": message}
            yield from self.rejected(message)
            return
        try:
            start_inputs = validate_inputs(self.spec, self.graph)
        except InputError as exc:
            yield from self.rejected(exc.message)
            return
        if self.spec.chat is not None:
            verdict = self.spec.chat.moderate_input(start_inputs)
            if verdict.preset is not None:
                yield from self.spec.chat.blocked(self, verdict.preset)
                return
            start_inputs = verdict.inputs
        sys_vars = system_variables(self.spec, self.run_id)
        shown_inputs = start_inputs
        if self.spec.pipeline is not None:  # a pipeline run records its shared fields, not the data source's own (zb pipe:draft-run)
            own = {v.get("variable") for v in self.spec.pipeline.get("variables") or [] if v.get("belong_to_node_id") != "shared"}
            shown_inputs = {k: v for k, v in start_inputs.items() if k not in own}
        # sys.conversation_id is in the pool but not among the inputs a run records
        record_inputs = {**shown_inputs, **{f"sys.{k}": v for k, v in sys_vars.items() if k != "conversation_id"}}
        self._create_run(record_inputs)
        started_inputs = {k: v for k, v in record_inputs.items() if k != "sys.timestamp"}
        if self.spec.pipeline is not None:  # the run keeps the pipeline's own system values, its started event does not
            started_inputs = {k: v for k, v in started_inputs.items() if k.removeprefix("sys.") not in PIPELINE_SYS}
        if self.spec.chat is not None:
            self.spec.chat.attach_run(self.run_id)
        yield self.started_payload(started_inputs)
        if graph_inputs_error:
            yield from self._fail(graph_inputs_error)
            return
        yield from self._drive(start_inputs)

    def resume_events(self, run: WorkflowRun, snapshot: str) -> Iterator[dict]:
        """Go on with a paused run from its kept engine state (a form was answered or timed out)."""
        self.run_id, self.run, self.resume_snapshot = str(run.id), run, snapshot
        self.steps, self.total_tokens = run.total_steps or 0, run.total_tokens or 0
        self.started = time.perf_counter() - float(run.elapsed_time or 0)
        self.index = WorkflowNodeExecution.objects.filter(workflow_run_id=run.id).count()
        run.status = "running"
        storage.save_run(run, update_fields=["status"])
        yield from self._drive({})

    def _drive(self, start_inputs: dict) -> Iterator[dict]:
        try:
            engine = self._engine(start_inputs)
        except Exception as exc:  # noqa: BLE001 - a graph that cannot be built fails the run
            yield from self._fail(str(exc))
            return
        layer = ResponseLayer()
        engine.add_layer(layer)
        layer.start(engine)

        def events():
            for _raw in engine.run():
                yield from layer.drain()
            yield from layer.finish()

        items: queue.Queue = queue.Queue()

        def pump():
            from django.db import connections

            with use_workflow_file_runtime(engine.file_runtime):
                try:
                    for event in events():
                        items.put(("event", event))
                except Exception as exc:  # noqa: BLE001 - engine errors end the run as failed
                    items.put(("error", exc))
                finally:
                    items.put(("done", None))
                    connections.close_all()

        threading.Thread(target=pump, name="graph-engine", daemon=True).start()
        pings = Pings(self.started)  # keep-alive pings, every 10 s from the start (as for app answers)
        with use_workflow_file_runtime(engine.file_runtime):
            while True:
                try:
                    kind, item = items.get(timeout=STOP_POLL_SECONDS)
                except queue.Empty:
                    yield from pings.due()
                    if stop_requested(self.task_id):
                        # a pipeline names the stop its own way (za stop:draft)
                        reason = "Stopped by user." if self.spec.pipeline is not None else "Aborted: User requested stop"
                        # the outputs an end node already gave stay (zr: the end node finished before the stop)
                        self.status, self.error, self.outputs = "stopped", reason, dict(getattr(self, "end_outputs", None) or {})
                        self._abort_running()
                        break
                    continue
                yield from pings.due()
                if kind == "done":
                    break
                if kind == "error":
                    if self.status == "running":
                        self.status, self.error = "failed", str(item)
                    break
                try:
                    payload = self.handle(item)
                except Exception as exc:  # noqa: BLE001 - engine errors end the run as failed
                    if self.status == "running":
                        self.status, self.error = "failed", str(exc)
                    break
                if payload is not None:
                    if isinstance(payload, list):
                        yield from payload
                    else:
                        yield payload
                if getattr(self, "moderation_stopped", False):
                    from graphon.engine.command.entities import AbortCommand

                    kv.client().set(_stop_key(self.task_id), "1", ex=600)
                    RedisChannel(kv.client(), channel_key(self.task_id)).send_command(AbortCommand(reason="Stopped by output moderation."))
                    self._abort_running()
                    break
        if self.status == "paused":
            from .human_input import keep_pause

            keep_pause(self)
            return
        # a stopped pipeline run stays recorded as running, without steps (za draft history); its event is complete
        self._finish_run(save=not (self.status == "stopped" and self.spec.pipeline is not None))
        if self.spec.chat is not None:
            yield from self.spec.chat.finish(self)
        yield self.finished_payload()

    def _fail(self, error: str):
        self.status, self.error, self.outputs = "failed", error, None
        self.exceptions = 0
        self._finish_run()
        if self.spec.chat is not None:
            yield from self.spec.chat.finish(self)
        yield self.finished_payload()

    def handle(self, event):
        payload = self._handle(event)
        if getattr(event, "node_id", None) == "__snippet_virtual_start__":
            return None  # a snippet's start node runs and is kept, but the stream does not show it
        return payload

    def _handle(self, event):  # noqa: C901 - one branch per engine event kind
        if isinstance(event, ne.NodeRunRetrieverResourceEvent):
            self.retriever_resources.extend(citation(r) for r in event.retriever_resources)
            return None
        if isinstance(event, ne.NodeRunRetryEvent):
            return self.node_result(event, "retry", event.error, retry=True)
        if isinstance(event, ne.NodeRunStartedEvent):
            return self.node_started(event)
        if isinstance(event, ne.NodeRunSucceededEvent):
            if event.node_type == "knowledge-index":
                self.pipeline_outputs = jsonable(dict(event.node_run_result.outputs or {}))
            if event.node_type == "end":  # what a run stopped later still answers (zr run:stop)
                self.end_outputs = jsonable(dict(event.node_run_result.outputs or {}))
            return self.node_result(event, "succeeded")
        if isinstance(event, ne.NodeRunExceptionEvent):
            self.exceptions += 1
            return self.node_result(event, "exception", event.error)
        if isinstance(event, ne.NodeRunFailedEvent):
            self.exceptions += 1
            return self.node_result(event, "failed", event.error)
        if isinstance(event, ne.NodeRunStreamChunkEvent):
            if self.spec.chat is not None:
                return self.spec.chat.chunk(self, event) if event.chunk else None  # a chat answer sends no empty chunks
            return self.envelope("text_chunk", {"text": event.chunk, "from_variable_selector": list(event.selector)})
        if isinstance(event, (ie.NodeRunIterationStartedEvent, ie.NodeRunIterationNextEvent, ie.NodeRunIterationSucceededEvent,
                              ie.NodeRunIterationFailedEvent, le.NodeRunLoopStartedEvent, le.NodeRunLoopNextEvent,
                              le.NodeRunLoopSucceededEvent, le.NodeRunLoopFailedEvent)):
            return self.container_event(event)
        if isinstance(event, ne.NodeRunPauseRequestedEvent):
            from .human_input import required

            return required(self, event)
        if isinstance(event, ae.NodeRunAgentLogEvent):
            return self.envelope("agent_log", {
                "node_execution_id": event.node_execution_id, "id": event.message_id, "label": event.label, "parent_id": event.parent_id,
                "error": event.error, "status": event.status, "data": dict(event.data), "metadata": dict(event.metadata),
                "node_id": event.node_id})
        if isinstance(event, ge.GraphRunSucceededEvent):
            self.status, self.outputs = "succeeded", dict(event.outputs or {})
            if self.spec.pipeline is not None:
                self.outputs = dict(getattr(self, "pipeline_outputs", None) or {})
            self.files = output_files(self.outputs)
        elif isinstance(event, ge.GraphRunPartialSucceededEvent):
            self.status, self.outputs = "partial-succeeded", dict(event.outputs or {})
            self.files = output_files(self.outputs)
            self.exceptions = event.exceptions_count
        elif isinstance(event, ge.GraphRunFailedEvent):
            self.status, self.error = "failed", event.error
            self.exceptions = event.exceptions_count
        elif isinstance(event, ge.GraphRunAbortedEvent):
            reason = event.reason or ""
            self.error = reason if reason.startswith("Aborted") else (f"Aborted: {reason}" if reason else "Aborted")
            self.status, self.outputs = "stopped", dict(event.outputs or {})
            self._abort_running()
        elif isinstance(event, ge.GraphRunPausedEvent):
            from .human_input import paused

            return paused(self, event)
        return None

    def stop_by_moderation(self):
        """Output moderation flagged the answer: the run stops like a user stop, its usage and outputs dropped (zw)."""
        self.status, self.error, self.outputs = "stopped", "Stopped by output moderation.", {}
        self.usage, self.total_tokens = LLMUsage.empty_usage(), 0
        self.moderation_stopped = True

    def _abort_running(self):
        for info in self.execs.values():
            row = info.row
            if row.status == "running" and info.node_type not in HIDDEN_NODE_TYPES:
                row.status, row.error = "failed", self.error
                row.inputs = row.process_data = row.outputs = None
                row.elapsed_time = time.perf_counter() - info.started
                row.finished_at = utcnow().replace(microsecond=0)
                storage.save_node(row)


# ------------------------------------------------------------------------------------- responses


def sse(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


def stream_response(stream: RunStream):
    return event_stream(stream.events())


def event_stream(payloads):
    """An SSE answer: a ping, then each event payload."""
    from django.http import StreamingHttpResponse

    from core.http import live_stream

    def body():
        yield "event: ping\n\n"
        for payload in payloads:
            yield sse_text(payload)

    resp = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def run_blocking(stream: RunStream) -> dict:
    missing = unrunnable_node_type(stream.graph)
    if missing is not None:
        raise ApiError(400, "invalid_param", f"No class mapping found for node type: {missing}")
    last = None
    for payload in stream.events():
        if payload.get("event") != "ping":
            last = payload
    return last or {}
