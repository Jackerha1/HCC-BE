"""Human input in the debugger: preview a human-input node's form and run it with given answers, without
pausing a run [Hợp đồng: preview fields actions, display_in_ui, expiration_time, form_content,
form_id, form_token, inputs, node_id, node_title, resolved_default_values; run answer __action_id,
__action_value, __rendered_content plus the answers].

Measured on Dify 1.20.0 (flows r and s):
- inputs come under "<node id>.#<selector>#" for each {{#node.var#}} the form content uses
- the preview keeps {{#$output.<name>#}} placeholders, form_id is the node id, form_token,
  expiration_time and display_in_ui are null, resolved_default_values is {}
- running answers the chosen action (id and title), the content with the answers filled in, and the
  answers themselves
- delivery-test answers 400 "Delivery method not found." for an id the node does not have, 500 for a known one
Pausing a run at the node, the forms behind their tokens and resuming: apps.human_input (flow ye).
"""

import json
import re
import time

from core.errors import ApiError

VARIABLE = re.compile(r"\{\{#([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){1,10})#\}\}")
OUTPUT = re.compile(r"\{\{#\$output\.([a-zA-Z0-9_]+)#\}\}")


def node_data(graph: dict, node_id: str) -> dict:
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == node_id), None)
    if node is None or (node.get("data") or {}).get("type") != "human-input":
        raise ApiError(404, "not_found", "Node not found")
    return node["data"]


def _value_text(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def resolve(content: str, node_id: str, inputs: dict) -> str:
    """Fill {{#node.var#}} references from the given inputs; {{#$output.x#}} stays."""

    def fill(match):
        key = f"{node_id}.#{match.group(1)}#"
        return _value_text(inputs[key]) if key in inputs else match.group(0)

    return VARIABLE.sub(fill, content or "")


def preview(graph: dict, node_id: str, inputs: dict) -> dict:
    data = node_data(graph, node_id)
    return {"form_id": node_id, "form_token": None, "node_id": node_id, "node_title": data.get("title") or "",
            "form_content": resolve(data.get("form_content") or "", node_id, inputs), "inputs": data.get("inputs") or [],
            "actions": data.get("user_actions") or [], "display_in_ui": None, "expiration_time": None, "resolved_default_values": {}}


def run(graph: dict, node_id: str, inputs: dict, action: str, answers: dict) -> dict:
    data = node_data(graph, node_id)
    chosen = next((a for a in data.get("user_actions") or [] if a.get("id") == action), None)
    if chosen is None:
        raise ApiError(400, "invalid_param", f"Invalid action: {action}")
    content = resolve(data.get("form_content") or "", node_id, inputs)
    rendered = OUTPUT.sub(lambda m: _value_text(answers.get(m.group(1), "")), content)
    return {"__action_id": action, "__action_value": chosen.get("title"), "__rendered_content": rendered, **answers}


def delivery_test(graph: dict, node_id: str, delivery_method_id: str) -> None:
    data = node_data(graph, node_id)
    methods = data.get("delivery_methods") or []
    if not any(str(m.get("id")) == str(delivery_method_id) for m in methods):
        raise ApiError(400, "invalid_param", "Delivery method not found.")
    # Dify 1.20.0 answers a known method with an unhandled error (ye: 500, no mail sent)
    from core.errors import internal_error

    raise internal_error()


class HitlCallback:
    """graphon's human-input callback for a run: the first time a run reaches a human-input node it writes
    the node's form and pauses (the mail goes out through the mail task); when the run goes on, the
    form's outcome (answered or timed out) decides the node's branch and outputs."""

    def __init__(self, spec, stream):
        self.spec, self.stream = spec, stream
        self.pending: dict[str, dict] = {}  # node id -> {"event": human_input_required fields, "mails": [...]}

    def _initiator(self) -> dict:
        if self.spec.end_user is not None:
            return {"type": "end_user", "id": str(self.spec.end_user.id)}
        return {"type": "account", "id": str(self.spec.account_id)}

    def __call__(self, context):
        from graphon.nodes.human_input.entities import Completed, Expired, PauseRequested
        from graphon.variables.factory import build_segment

        from apps.human_input import forms
        from apps.human_input.tasks import dispatch_human_input_email_task, dispatch_human_input_form_delivery_task

        node = next((n for n in self.stream.graph.get("nodes") or [] if n.get("id") == context.node_id), None) or {}
        data = {**(node.get("data") or {}), "_node_id": context.node_id}
        version = str(data.get("version") or "1")
        found = forms.outcome(self.stream.run_id, context.node_id, version)
        if found is not None and found[0] == "submitted":
            action, answers, rendered, actions = found[1]
            outputs = forms.completed_outputs(action, answers, rendered, actions)
            return Completed(selected_handle=action, inputs={k: build_segment(v) for k, v in answers.items()},
                             outputs={k: build_segment(v) for k, v in outputs.items()})
        if found is not None and found[0] == "timeout":
            late = forms.timeout_outputs(found[1])
            return Expired(selected_handle=forms.TIMEOUT, outputs={k: build_segment(v) for k, v in late.items()})
        if found is not None:
            return PauseRequested(session_id=found[1])
        common = {"tenant_id": self.spec.tenant_id, "app_id": self.spec.app.id, "run_id": self.stream.run_id,
                  "execution_id": forms.EXECUTION_ID.get(), "data": data, "pool": context.variable_pool}
        debugger = self.spec.invoke_from == "debugger"
        if version == "2":
            created = forms.create_v2(**common, initiator=self._initiator())
        else:
            created = forms.create_v1(**common, account_id=self.spec.account_id, debugger=debugger)
        self.pending[context.node_id] = created
        # a debugger run mails its form itself; a published run hands every version-1 form to the delivery
        # job, which mails the email recipients (flows ye, yg)
        if version != "2" and not debugger:
            dispatch_human_input_form_delivery_task.delay(created["event"]["form_id"], data.get("title") or None)
        elif created["mails"]:
            dispatch_human_input_email_task.delay(created["event"]["form_id"])
        return PauseRequested(session_id=created["event"]["form_id"])


def required(stream, event):
    """human_input_required, when the node asks to pause (before the run's workflow_paused)."""
    hitl = getattr(getattr(stream, "services", None), "hitl", None)
    created = hitl.pending.get(event.node_id) if hitl is not None else None
    if created is None:
        return None
    return stream.envelope("human_input_required", created["event"])


def paused(stream, event):
    """workflow_paused: the nodes waiting and, per form, what human_input_required said (a version-1
    reason leaves out display_in_ui)."""
    from core.timefmt import epoch

    stream.status = "paused"
    hitl = getattr(getattr(stream, "services", None), "hitl", None)
    reasons, nodes = [], []
    for reason in getattr(event, "reasons", None) or []:
        node_id = getattr(reason, "node_id", None)
        nodes.append(node_id)
        created = hitl.pending.get(node_id) if hitl is not None else None
        if created is not None:
            fields = dict(created["event"])
            if fields.get("form_version") == "1":
                fields.pop("display_in_ui", None)
            reasons.append({"TYPE": "human_input_required", **fields})
    stream.paused_nodes = nodes
    elapsed = time.perf_counter() - stream.started
    stream.paused_elapsed = elapsed
    record_pause(stream)  # before the event goes out: a client may ask for the pause details right away
    return stream.envelope("workflow_paused", {
        "workflow_run_id": stream.run_id, "paused_nodes": nodes, "outputs": {}, "reasons": reasons, "status": "paused",
        "created_at": epoch(stream.run.created_at), "elapsed_time": elapsed, "total_tokens": stream.total_tokens,
        "total_steps": stream.steps})


def pause_key(run_id) -> str:
    return f"workflow_pauses/{run_id}.json"


def record_pause(stream):
    """The run and its waiting nodes marked paused, the pause (workflow_pauses) and one reason per form."""
    from apps.human_input import forms
    from core.timefmt import utcnow

    from .models import WorkflowNodeExecution, WorkflowPause, WorkflowPauseReason

    run = stream.run
    run.status = "paused"
    run.elapsed_time = getattr(stream, "paused_elapsed", time.perf_counter() - stream.started)
    run.total_steps, run.total_tokens = stream.steps, stream.total_tokens
    run.save(update_fields=["status", "elapsed_time", "total_steps", "total_tokens"])
    nodes = getattr(stream, "paused_nodes", [])
    WorkflowNodeExecution.objects.filter(workflow_run_id=run.id, node_id__in=nodes, status="running").update(status="paused")
    pause, _ = WorkflowPause.objects.update_or_create(workflow_run_id=run.id, defaults={
        "workflow_id": run.workflow_id, "state_object_key": pause_key(run.id), "resumed_at": None, "updated_at": utcnow()})
    WorkflowPauseReason.objects.filter(pause_id=pause.id).delete()
    hitl = getattr(getattr(stream, "services", None), "hitl", None)
    for node_id in nodes:
        created = hitl.pending.get(node_id) if hitl is not None else None
        if created is not None:
            form_id = created["event"]["form_id"]
        else:  # paused again at a form made before
            found = forms.outcome(str(run.id), node_id, "1") or forms.outcome(str(run.id), node_id, "2")
            form_id = found[1] if found and found[0] == "waiting" else ""
        WorkflowPauseReason.objects.create(pause_id=pause.id, reason_type="human_input_required", form_id=str(form_id), node_id=node_id,
                                           message="")


def keep_pause(stream):
    """After the engine stopped at the pause: its state kept in storage, read when the run goes on."""
    from core import storage

    storage.save(pause_key(stream.run.id), stream.runtime_state.dumps().encode())


def run_spec(run):
    """The spec a paused run goes on with: its app, workflow version and who ran it."""
    from apps.applications.models import App, EndUser

    from . import runner
    from .models import Workflow

    app = App.objects.get(id=run.app_id)
    workflow = Workflow.objects.get(id=run.workflow_id)
    if run.created_by_role == "end_user":
        user = EndUser.objects.get(id=run.created_by)
        invoke_from = "web-app" if user.type == "browser" else "service-api"
        return runner.RunSpec(tenant_id=str(run.tenant_id), app=app, workflow=workflow, inputs={}, end_user=user, user_ref=user.session_id,
                              invoke_from=invoke_from, triggered_from=run.triggered_from,
                              app_log_from="web-app" if invoke_from == "web-app" else "service-api")
    invoke_from = "debugger" if run.triggered_from == "debugging" else "explore"
    return runner.RunSpec(tenant_id=str(run.tenant_id), app=app, workflow=workflow, inputs={}, account_id=str(run.created_by),
                          user_ref=str(run.created_by), invoke_from=invoke_from, triggered_from=run.triggered_from)


def resume(run_id: str) -> bool:
    """Go on with a paused run (resume_app_execution). False when the run is not paused."""
    from core import storage
    from core.timefmt import utcnow

    from . import runner
    from .models import WorkflowPause, WorkflowRun

    run = WorkflowRun.objects.filter(id=run_id, status="paused").first()
    pause = WorkflowPause.objects.filter(workflow_run_id=run_id, resumed_at__isnull=True).first() if run else None
    if run is None or pause is None:
        return False
    for _ in range(50):  # the state is written once the engine stopped, just after the pause was recorded
        if storage.exists(pause.state_object_key):
            break
        time.sleep(0.1)
    snapshot = storage.load(pause.state_object_key).decode()
    pause.resumed_at = utcnow()
    pause.save(update_fields=["resumed_at"])
    stream = runner.RunStream(run_spec(run))
    for _ in stream.resume_events(run, snapshot):
        pass
    return True
