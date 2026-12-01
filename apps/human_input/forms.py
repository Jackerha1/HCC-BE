"""Forms of human-input nodes in a run: created when the run reaches the node (the run pauses), answered
by token, timed out by the timeout job; the node's next run (the resumed run) reads the outcome
[Hợp đồng: rows of human_input_forms / deliveries / recipients and hitlv2_forms, event payloads, mail].

Measured on Dify 1.20.0 (flow ye-human-input):
- version 1: the form's id is the node execution's id; it expires after the node's timeout; one
  delivery per enabled email method (its config with recipients {include_bound_group, items}), then
  two web app deliveries {"internal": true, "type": "console"} with a "console" and a "backstage"
  recipient (the account that ran the debugger); email methods give one "email_external" recipient
  per address. Each recipient has its own 22-character token; the run's event carries the console one
- the mail: the method's subject as written, the body with {{#url#}} = <APP_WEB_URL>/form/<token> as
  HTML paragraphs, no text part
- version 2: the form has its own id (the node execution's id beside it), a resolved form (title,
  actions, the content split into markdown fragments and inputs), the node's timeout and the global
  deadline (HUMAN_INPUT_GLOBAL_TIMEOUT_SECONDS); the initiator of the run gets a 43-character token
- answered: the node goes on by the chosen action with the answers, __action_id, __action_value and
  __rendered_content (the content with the answers filled in); timed out: by "__timeout" with empty
  action fields and the content as rendered
"""

import contextvars
import hashlib
import html
import json
import re
import secrets
import string
from datetime import timedelta
from typing import Any

from django.conf import settings
from graphon.variables.factory import build_segment

from apps.workflows.models import HumanInputDelivery as V2Delivery
from apps.workflows.models import HumanInputForm as V2Form
from apps.workflows.models import HumanInputRecipient as V2Recipient
from core.ids import uuid7
from core.timefmt import epoch, utcnow

from .models import HumanInputForm, HumanInputFormDelivery, HumanInputFormRecipient

EXECUTION_ID: contextvars.ContextVar[str] = contextvars.ContextVar("human_input_execution_id", default="")
VARIABLE = re.compile(r"\{\{#([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){1,10})#\}\}")
OUTPUT = re.compile(r"\{\{#\$output\.([a-zA-Z0-9_]+)#\}\}")
TIMEOUT = "__timeout"
UNITS = {"minute": 60, "hour": 3600, "day": 86400}
TOKEN_CHARS = string.ascii_letters + string.digits
PART_TYPES = {"paragraph": "paragraph_input", "text-input": "text_input", "select": "select_input", "file": "file_input",
              "file-list": "file_list_input"}


def _text(value) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def render(content: str, pool) -> str:
    """{{#node.var#}} filled from the run's variables; {{#$output.x#}} stays."""

    def fill(match):
        segment = pool.get(match.group(1).split("."))
        return segment.text if segment is not None else match.group(0)

    return VARIABLE.sub(fill, content or "")


def fill_outputs(content: str, answers: dict) -> str:
    return OUTPUT.sub(lambda m: _text(answers.get(m.group(1), "")), content or "")


def access_token() -> str:
    return "".join(secrets.choice(TOKEN_CHARS) for _ in range(22))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def expires(data: dict, now):
    return now + timedelta(seconds=int(data.get("timeout") or 36) * UNITS.get(str(data.get("timeout_unit") or "hour"), 3600))


def _defaults(data: dict, pool) -> dict:
    out = {}
    for spec in data.get("inputs") or []:
        default = spec.get("default") or {}
        value = default.get("value") if default.get("type") != "variable" else (
            (pool.get(default.get("selector") or []) or build_segment("")).value)
        out[spec.get("output_variable_name")] = value if value is not None else ""
    return out


# ---------------------------------------------------------------------------- version 1


def create_v1(*, tenant_id, app_id, run_id, execution_id: str, data: dict, pool, account_id, debugger: bool = True) -> dict:
    """Write the form, its deliveries and recipients; returns the event fields and the mail to send. A
    debugger run hands out the console recipient's token; a published run its web app recipient's."""
    now = utcnow()
    expiration = expires(data, now)
    rendered = render(data.get("form_content") or "", pool)
    definition = {"form_content": data.get("form_content") or "", "inputs": data.get("inputs") or [],
                  "user_actions": data.get("user_actions") or [], "rendered_content": rendered, "expiration_time": expiration.isoformat(),
                  "default_values": {}, "display_in_ui": True, "node_title": data.get("title") or ""}
    form = HumanInputForm.objects.create(
        id=execution_id, tenant_id=tenant_id, app_id=app_id, workflow_run_id=run_id, form_kind="runtime", node_id=data.get("_node_id"),
        form_definition=json.dumps(definition, ensure_ascii=False), rendered_content=rendered, status="waiting", expiration_time=expiration,
        created_at=now, updated_at=now)
    mails = []
    # the channels a form is answered through, in the node's order: a published run's web app delivery
    # shows as "console" (flow yg); a debugger run lists its mail only (flow ye)
    channels = [{"webapp": "console", "email": "email"}[m["type"]] for m in data.get("delivery_methods") or []
                if m.get("enabled", True) and m.get("type") in (("email",) if debugger else ("webapp", "email"))]
    for method in data.get("delivery_methods") or []:
        if not method.get("enabled", True) or method.get("type") != "email":
            continue
        config = dict(method.get("config") or {})
        recipients = dict(config.get("recipients") or {})
        config["recipients"] = {"include_bound_group": bool(recipients.get("whole_workspace")), "items": recipients.get("items") or []}
        delivery = HumanInputFormDelivery.objects.create(
            id=uuid7(), form_id=form.id, delivery_method_type="email", delivery_config_id=method.get("id"),
            channel_payload=json.dumps({**method, "config": config}, ensure_ascii=False), created_at=now, updated_at=now)
        for item in config["recipients"]["items"]:
            if item.get("type") != "external" or not item.get("email"):
                continue
            token = access_token()
            HumanInputFormRecipient.objects.create(
                id=uuid7(), form_id=form.id, delivery_id=delivery.id, recipient_type="email_external", access_token=token,
                recipient_payload=json.dumps({"TYPE": "email_external", "email": item["email"]}), created_at=now, updated_at=now)
            mails.append({"to": item["email"], "subject": config.get("subject") or "", "body": config.get("body") or "", "token": token})
    form_token = ""
    if not debugger:
        # a published run (flow yg): each web app delivery of the node gets a standalone web app recipient,
        # whose token the run hands out
        for method in data.get("delivery_methods") or []:
            if not method.get("enabled", True) or method.get("type") != "webapp":
                continue
            delivery = HumanInputFormDelivery.objects.create(
                id=uuid7(), form_id=form.id, delivery_method_type="webapp", delivery_config_id=method.get("id"),
                channel_payload=json.dumps({**method, "config": method.get("config") or {}}, ensure_ascii=False), created_at=now,
                updated_at=now)
            token = access_token()
            HumanInputFormRecipient.objects.create(
                id=uuid7(), form_id=form.id, delivery_id=delivery.id, recipient_type="standalone_web_app", access_token=token,
                recipient_payload=json.dumps({"TYPE": "standalone_web_app"}), created_at=now, updated_at=now)
            form_token = form_token or token
    # the console (debugger runs only) and the backstage recipients, each behind an internal delivery
    for kind in ("console", "backstage") if debugger else ("backstage",):
        delivery = HumanInputFormDelivery.objects.create(
            id=uuid7(), form_id=form.id, delivery_method_type="webapp", delivery_config_id=None,
            channel_payload=json.dumps({"internal": True, "type": "console"}), created_at=now, updated_at=now)
        token = access_token()
        HumanInputFormRecipient.objects.create(
            id=uuid7(), form_id=form.id, delivery_id=delivery.id, recipient_type=kind, access_token=token,
            recipient_payload=json.dumps({"TYPE": kind, "account_id": str(account_id) if account_id else None}), created_at=now,
            updated_at=now)
        if kind == "console":
            form_token = token
    event = {"form_id": str(form.id), "node_id": form.node_id, "node_title": data.get("title") or "", "form_content": rendered,
             "inputs": data.get("inputs") or [], "actions": data.get("user_actions") or [], "display_in_ui": True,
             "form_token": form_token, "resolved_default_values": {}, "expiration_time": epoch(expiration),
             "approval_channels": channels, "form_version": "1"}
    return {"event": event, "mails": mails}


def mail_html(body: str, token: str) -> str:
    """The mail body as HTML paragraphs, {{#url#}} pointing at the form (ye: "<p>Mở biểu mẫu: /form/<token>"</p>)."""
    url = f"{(settings.APP_WEB_URL or '').rstrip('/')}/form/{token}"
    text = (body or "").replace("{{#url#}}", url)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "\n".join(f"<p>{html.escape(p, quote=False).replace(chr(10), '<br />')}</p>" for p in paragraphs)


# ---------------------------------------------------------------------------- version 2


def resolved_parts(rendered: str, data: dict, defaults: dict) -> list:
    specs: dict[str, dict] = {str(spec.get("output_variable_name")): spec for spec in data.get("inputs") or []}
    parts: list[dict] = []
    last = 0
    for match in OUTPUT.finditer(rendered):
        if match.start() > last:
            parts.append({"text": rendered[last:match.start()], "type": "markdown_fragment"})
        name = match.group(1)
        spec = specs.get(name) or {}
        kind = str(spec.get("type") or "paragraph")
        parts.append({"default_config": spec.get("default"), "output_variable_name": name,
                      "resolved_default_value": defaults.get(name, ""), "type": PART_TYPES.get(kind, "paragraph_input")})
        last = match.end()
    if last < len(rendered):
        parts.append({"text": rendered[last:], "type": "markdown_fragment"})
    return parts


def create_v2(*, tenant_id, app_id, run_id, execution_id: str, data: dict, pool, initiator: dict) -> dict:
    now = utcnow()
    expiration = expires(data, now)
    rendered = render(data.get("form_content") or "", pool)
    defaults = _defaults(data, pool)
    resolved = {"title": data.get("title") or "", "actions": data.get("user_actions") or [], "legacy_form_content": rendered,
                "parts": resolved_parts(rendered, data, defaults)}
    form = V2Form.objects.create(
        id=uuid7(), tenant_id=tenant_id, app_id=app_id, workflow_run_id=run_id, node_execution_id=execution_id, form_kind="runtime",
        status="waiting", expiration_time=expiration,
        global_timeout_deadline=now + timedelta(seconds=settings.HUMAN_INPUT_GLOBAL_TIMEOUT_SECONDS),
        resolved_form=json.dumps(resolved, ensure_ascii=False), created_at=now, updated_at=now)
    token = secrets.token_urlsafe(32)
    recipient = V2Recipient.objects.create(
        id=uuid7(), tenant_id=tenant_id, form_id=form.id, subject_type=initiator["type"], subject_value=initiator["id"],
        sources=json.dumps([{"type": "initiator"}]), snapshot=json.dumps(initiator), created_at=now, updated_at=now)
    V2Delivery.objects.create(
        id=uuid7(), tenant_id=tenant_id, form_id=form.id, recipient_id=recipient.id, token_hash=token_hash(token), auth_type="initiator",
        target_type="webapp", target_snapshot=json.dumps({}), created_at=now, updated_at=now)
    event = {"form_id": str(form.id), "node_id": data.get("_node_id"), "node_title": data.get("title") or "", "form_content": rendered,
             "inputs": data.get("inputs") or [], "actions": data.get("user_actions") or [], "display_in_ui": True, "form_token": token,
             "resolved_default_values": defaults, "expiration_time": epoch(expiration), "approval_channels": [], "form_version": "2"}
    return {"event": event, "mails": []}


# ---------------------------------------------------------------------------- the node's decision


def outcome(run_id: str, node_id: str, version: str) -> tuple[str, Any] | None:
    """("submitted", (action, answers, rendered, action title)) / ("timeout", rendered) / ("waiting", form id) / None."""
    if version == "2":
        for v2 in V2Form.objects.filter(workflow_run_id=run_id).order_by("-created_at"):
            resolved = json.loads(v2.resolved_form or "{}")
            if v2.status == "submitted":
                answers = json.loads(v2.raw_submission_inputs or "{}")
                return "submitted", (v2.selected_action_id, answers, resolved.get("legacy_form_content") or "",
                                     resolved.get("actions") or [])
            if v2.status in ("timeout", "expired"):
                return "timeout", resolved.get("legacy_form_content") or ""
            return "waiting", str(v2.id)
        return None
    form = HumanInputForm.objects.filter(workflow_run_id=run_id, node_id=node_id).order_by("-created_at").first()
    if form is None:
        return None
    if form.status == "submitted":
        definition = json.loads(form.form_definition or "{}")
        return "submitted", (form.selected_action_id, json.loads(form.submitted_data or "{}"), form.rendered_content,
                             definition.get("user_actions") or [])
    if form.status in ("timeout", "expired"):
        return "timeout", form.rendered_content
    return "waiting", str(form.id)


def completed_outputs(action: str, answers: dict, rendered: str, actions: list) -> dict:
    title = next((a.get("title") for a in actions if a.get("id") == action), "")
    return {**answers, "__action_id": action, "__action_value": title, "__rendered_content": fill_outputs(rendered, answers)}


def timeout_outputs(rendered: str) -> dict:
    return {"__action_id": "", "__action_value": "", "__rendered_content": rendered}
