"""Streaming runs of workflow and chatflow apps execute in the Celery worker [Hợp đồng: task
tasks.app_generate.workflow_execute_task.workflow_based_app_execution_task(payload: str), queue
workflow_based_app_execution].

Measured on Dify 1.20.0 (its worker's log while the runs were made, flow yg): the debugger's draft runs
(workflow and chatflow), web app runs and Service API runs in streaming mode are executed by this task in
the worker, and the API hands the run's events to the client as they come. Blocking Service API runs,
single iteration and loop runs, single node runs and trigger debug runs stay in the API process.

The API writes what the run needs as JSON (ids, inputs, files, the chat message it created), the worker
rebuilds the run from it and adds each SSE text to a Redis stream of its own; the API reads that stream
until the end marker. The keep-alive pings come from the run, every 10 s from its start, as before.
"""

import json
import threading
import time
import uuid
from typing import Any

from celery import shared_task
from django.conf import settings
from django.http import StreamingHttpResponse

from core import kv

QUEUE = "workflow_based_app_execution"
STREAM_TTL = 600  # seconds the events of a run stay readable after the last one
READ_BLOCK_MS = 1000


def _key(channel: str) -> str:
    return f"workflow_run_events:{channel}"


def to_payload(spec, channel: str) -> str:
    chat = spec.chat
    return json.dumps({
        "channel": channel, "tenant_id": spec.tenant_id, "app_id": str(spec.app.id), "workflow_id": str(spec.workflow.id),
        "inputs": spec.inputs, "files": spec.files or [], "account_id": spec.account_id,
        "end_user_id": str(spec.end_user.id) if spec.end_user is not None else None, "user_ref": spec.user_ref,
        "invoke_from": spec.invoke_from, "triggered_from": spec.triggered_from, "graph": spec.graph, "root_node_id": spec.root_node_id,
        "app_log_from": spec.app_log_from, "pipeline": spec.pipeline, "snippet": bool(getattr(spec.app, "is_snippet", False)),
        "chat": None if chat is None else {"conversation_id": str(chat.conversation.id), "message_id": str(chat.message.id),
                                             "query": chat.query, "dialogue_count": chat.dialogue_count, "new": chat.new,
                                             "invoke_from": chat.invoke_from},
    }, ensure_ascii=False)


def from_payload(data: dict):
    from apps.applications.models import App, Conversation, EndUser, Message

    from .chat import ChatContext
    from .models import Workflow
    from .runner import RunSpec

    app: Any
    if data.get("pipeline") is not None:
        from apps.rag_pipeline.models import Pipeline

        app = Pipeline.objects.get(id=data["app_id"])
    elif data.get("snippet"):  # a snippet's draft runs with the snippet in place of an app
        from apps.snippets.models import CustomizedSnippet

        app = CustomizedSnippet.objects.get(id=data["app_id"])
    else:
        app = App.objects.get(id=data["app_id"])
    workflow = Workflow.objects.get(id=data["workflow_id"])
    end_user = EndUser.objects.get(id=data["end_user_id"]) if data.get("end_user_id") else None
    chat = None
    if data.get("chat"):
        c = data["chat"]
        chat = ChatContext(app, workflow, Conversation.objects.get(id=c["conversation_id"]), Message.objects.get(id=c["message_id"]),
                           c["query"], c["dialogue_count"], c["new"], data.get("account_id"), end_user, c["invoke_from"])
    return RunSpec(tenant_id=data["tenant_id"], app=app, workflow=workflow, inputs=data.get("inputs") or {}, files=data.get("files") or [],
                   account_id=data.get("account_id"), end_user=end_user, user_ref=data.get("user_ref") or "",
                   invoke_from=data["invoke_from"], triggered_from=data["triggered_from"], chat=chat, graph=data.get("graph"),
                   root_node_id=data.get("root_node_id"), app_log_from=data.get("app_log_from"), pipeline=data.get("pipeline"))


def _add(client, key: str, fields: dict) -> None:
    client.xadd(key, fields)
    client.expire(key, STREAM_TTL)


@shared_task(name="tasks.app_generate.workflow_execute_task.workflow_based_app_execution_task")
def workflow_based_app_execution_task(payload: str):
    """Run one streaming run of a workflow-based app; its SSE texts go to the run's Redis stream."""
    from django.db import connections

    from .runner import RunStream, sse_text

    data = json.loads(payload)
    client, key = kv.client(), _key(data["channel"])
    try:
        for item in RunStream(from_payload(data)).events():
            _add(client, key, {"text": sse_text(item)})
        _add(client, key, {"end": "1"})
    except Exception as exc:  # noqa: BLE001 - the client sees the stream break, the worker logs it
        _add(client, key, {"error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        connections.close_all()
    return None


def _enqueue(payload: str) -> None:
    if settings.CELERY_TASK_ALWAYS_EAGER:  # the test settings: the run still streams while it goes on
        threading.Thread(target=workflow_based_app_execution_task.apply, args=([payload],), name="workflow-run", daemon=True).start()
    else:
        workflow_based_app_execution_task.apply_async(args=[payload], queue=QUEUE)


def _relay(channel: str):
    """The run's SSE texts as the worker adds them, until its end marker."""
    client, key, last = kv.client(), _key(channel), "0-0"
    quiet_since = time.monotonic()
    while True:
        found = client.xread({key: last}, count=100, block=READ_BLOCK_MS)
        if not found:
            if time.monotonic() - quiet_since > settings.WORKFLOW_MAX_EXECUTION_TIME + 60:
                raise RuntimeError("the workflow run sent no events")
            continue
        quiet_since = time.monotonic()
        for _name, entries in found:
            for entry_id, fields in entries:
                last = entry_id
                if "text" in fields:
                    yield fields["text"]
                elif "end" in fields:
                    return
                elif "error" in fields:
                    raise RuntimeError(fields["error"])


def stream_in_worker(spec, edit=None) -> StreamingHttpResponse:
    """The streaming answer of a run that the worker executes (see the module notes); `edit`, when given, may change
    each event on its way to the client (the CLI adds hints to a chat's message_end)."""
    from core.http import live_stream, sse_text

    channel = uuid.uuid4().hex
    payload = to_payload(spec, channel)

    def edited(text: str) -> str:
        if edit is None or not text.startswith("data: "):
            return text
        return sse_text(edit(json.loads(text[len("data: "):])))

    def body():
        yield "event: ping\n\n"
        _enqueue(payload)
        for text in _relay(channel):
            yield edited(text)

    resp = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
