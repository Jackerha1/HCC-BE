"""Trigger routes [Hợp đồng: paths, methods, answers]: the app's triggers, enabling them, webhook info, the
public webhook and debug webhook endpoints, the draft's trigger listener, and the plugin trigger
routes. HCC-BE has no trigger plugins: those routes answer what Dify answers without one (flow
yd-triggers: provider not found, empty lists, subscription not found, endpoint not found)."""

import json

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from pydantic import BaseModel

from apps.workflows import drafts
from core.errors import ApiError, HtmlError, internal_error
from core.http import console, ok, success
from core.payload import body, query

from . import services
from .models import AppTrigger, WorkflowWebhookTrigger


def _app(ctx, app_id):
    from apps.workflows.views import workflow_app

    return workflow_app(ctx, app_id)


class NodeQuery(BaseModel):
    node_id: str


@console
def webhook_info(request, ctx, app_id):
    app = _app(ctx, app_id)
    node_id = query(request, NodeQuery).node_id
    row = WorkflowWebhookTrigger.objects.filter(app_id=app.id, node_id=node_id).first()
    if row is None:
        raise ApiError(404, "webhook_trigger_not_found", "Webhook trigger not found for this node")
    return ok(services.webhook_entity(row))


@console
def app_triggers(request, ctx, app_id):
    app = _app(ctx, app_id)
    return ok({"data": [services.trigger_entity(r) for r in AppTrigger.objects.filter(app_id=app.id).order_by("created_at")]})


class EnablePayload(BaseModel):
    trigger_id: str
    enable_trigger: bool


@console
def trigger_enable(request, ctx, app_id):
    app = _app(ctx, app_id)
    payload = body(request, EnablePayload)
    import re

    row = AppTrigger.objects.filter(app_id=app.id, id=payload.trigger_id).first() \
        if re.fullmatch(r"[0-9a-fA-F-]{36}", payload.trigger_id) else None
    if row is None:
        raise ApiError(404, "app_trigger_not_found", "Trigger not found")
    row.status = "enabled" if payload.enable_trigger else "disabled"
    row.save(update_fields=["status"])
    return ok(services.trigger_entity(row))


# ============================================================================ webhook endpoints


def _not_found():
    return HtmlError(404, "The requested URL was not found on the server. If you entered the URL manually please check your spelling and "
                          "try again.")


def _bad(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": "Bad Request", "message": message}, status=status, json_dumps_params={"ensure_ascii": False})


def _webhook_node(graph: dict, node_id: str) -> dict | None:
    node = next((n for n in graph.get("nodes") or [] if n.get("id") == node_id), None)
    return (node or {}).get("data") if node else None


def _request_inputs(request, node: dict):
    """(inputs, error response): webhook_body, webhook_data, webhook_headers, webhook_query_params."""
    method = str(node.get("method") or "POST").upper()
    if request.method != method:
        return None, _bad(f"HTTP method mismatch. Expected {method}, got {request.method}")
    expected = str(node.get("content_type") or "application/json")
    content_type = (request.headers.get("Content-Type") or "").split(";")[0].strip()
    payload: dict = {}
    if request.method not in ("GET", "HEAD", "DELETE") or request.body:
        if content_type and content_type != expected:
            return None, _bad(f"Content-type mismatch. Expected {expected}, got {content_type}")
        if expected == "application/json" and request.body:
            try:
                parsed = json.loads(request.body)
            except ValueError:
                return None, _bad(f"Invalid JSON body: {_json_error(request.body)}")
            payload = parsed if isinstance(parsed, dict) else {"value": parsed}
        elif expected in ("application/x-www-form-urlencoded", "multipart/form-data"):
            payload = {k: v for k, v in request.POST.items()}
    for field in node.get("body") or []:
        if field.get("required") and field.get("name") not in payload:
            return None, _bad(f"Required body parameter missing: {field.get('name')}")
    headers = {k: v for k, v in request.headers.items()}
    query_params = {k: v for k, v in request.GET.items()}
    data = {"body": payload, "files": {}, "headers": headers, "method": request.method, "query_params": query_params}
    return {"webhook_body": payload, "webhook_data": data, "webhook_headers": headers, "webhook_query_params": query_params}, None


def _json_error(raw: bytes) -> str:
    """The parse error text of orjson, which Dify's webhook reads JSON with (measured: "unexpected
    character: line 1 column 2 (char 1)")."""
    try:
        import orjson

        orjson.loads(raw)
    except Exception as exc:  # noqa: BLE001 - only the message is used
        import re

        return re.sub(r", expected [^:]+", "", str(exc))
    return ""


def _respond(node: dict) -> HttpResponse:
    status = int(node.get("status_code") or 200)
    text = node.get("response_body") or ""
    if not text:
        return JsonResponse({"message": "Webhook processed successfully", "status": "success"}, status=status)
    try:
        return JsonResponse(json.loads(text), status=status, safe=False, json_dumps_params={"ensure_ascii": False})
    except ValueError:
        return HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")


def webhook(request, webhook_id):
    from apps.applications.models import App

    row = WorkflowWebhookTrigger.objects.filter(webhook_id=webhook_id).first()
    app = App.objects.filter(id=row.app_id).first() if row else None
    published = drafts.get_published(app) if app else None
    trigger = AppTrigger.objects.filter(app_id=row.app_id, node_id=row.node_id).first() if row else None
    if row is None or published is None or trigger is None or trigger.status != "enabled":
        raise _not_found()
    node = _webhook_node(json.loads(published.graph or "{}"), row.node_id)
    if node is None:
        raise _not_found()
    if len(request.body or b"") > settings.WEBHOOK_REQUEST_BODY_MAX_SIZE:
        return _bad("Request body too large", 413)
    inputs, error = _request_inputs(request, node)
    if error is not None:
        return error
    from apps.service_api.auth import end_user

    user = end_user(app, "DEFAULT-USER", "trigger")
    log = services.log_run(app, published, row.node_id, "trigger-webhook", "webhook", inputs, "end_user", str(user.id))
    from .tasks import execute_workflow_team

    result = execute_workflow_team.apply_async(args=[str(log.id)], queue=services.QUEUE)
    log.celery_task_id = result.id
    log.save(update_fields=["celery_task_id"])
    return _respond(node)


def webhook_debug(request, webhook_id):
    """The debug URL of a draft webhook node (flows yd, yg): an unknown id is not found (any method); the
    node's method is checked before anything else (400 whether the draft listens or not); then, with
    nobody listening, 409."""
    from apps.applications.models import App

    row = WorkflowWebhookTrigger.objects.filter(webhook_id=webhook_id).first()
    app = App.objects.filter(id=row.app_id).first() if row else None
    draft = drafts.get_draft(app) if app else None
    node = _webhook_node(json.loads(draft.graph or "{}"), row.node_id) if draft and row else None
    if node is None:
        raise _not_found()
    method = str(node.get("method") or "POST").upper()
    if request.method != method:
        return _bad(f"HTTP method mismatch. Expected {method}, got {request.method}")
    if not services.listening(row.app_id, row.node_id):
        base = (settings.TRIGGER_URL or "").rstrip("/")
        return JsonResponse({"error": "No active debug listener", "execution_url": f"{base}/triggers/webhook/{webhook_id}",
                             "message": "The webhook debug URL only works while the Variable Inspector is listening. Use the published "
                                        "webhook URL to execute the workflow in Celery."}, status=409)
    inputs, error = _request_inputs(request, node)
    if error is not None:
        return error
    services.push_event(row.app_id, row.node_id, inputs)
    return _respond(node)


# ============================================================================ draft listener


def draft_trigger_run(ctx, app, node_ids: list):
    """Listen for the nodes' next event; once one has arrived, run the draft with it (stream)."""
    from apps.workflows import runner

    event = services.take_event(app.id, node_ids)
    if event is None:
        services.listen(app.id, node_ids)
        return ok({"retry_in": 2000, "status": "waiting"})
    node_id, inputs = event
    draft = drafts.require_draft(app)
    spec = runner.RunSpec(tenant_id=str(app.tenant_id), app=app, workflow=draft, inputs=inputs, account_id=str(ctx.account.id),
                          user_ref=str(ctx.account.id), root_node_id=node_id)
    return runner.stream_response(runner.RunStream(spec))


# ============================================================================ plugin triggers (none installed)


def _provider_missing(ctx, provider):
    """Dify asks the daemon for the trigger provider first (management/trigger); HCC-BE serves no trigger
    plugins, so whatever the daemon knows, the provider is not found here."""
    from apps.plugins import daemon

    plugin_id, _, name = provider.rpartition("/")
    try:
        daemon.request("GET", str(ctx.tenant.id), "management/trigger", params={"provider": name, "plugin_id": plugin_id})
    except daemon.DaemonError:
        pass
    raise ApiError(400, "invalid_param", f"Trigger provider {provider} not found")


@console
def plugin_triggers(request, ctx):
    """The daemon's trigger providers (management/triggers) are not offered: the list stays empty."""
    from apps.plugins import daemon

    try:
        daemon.request("GET", str(ctx.tenant.id), "management/triggers", params={"page": 1, "page_size": 256})
    except daemon.DaemonError:
        pass
    return ok([])


@console
def provider_info(request, ctx, provider):
    _provider_missing(ctx, provider)


@console
def provider_icon(request, ctx, provider):
    try:
        _provider_missing(ctx, provider)
    except ApiError:
        raise internal_error() from None


@console
def provider_oauth_client(request, ctx, provider):
    if request.method == "DELETE":
        return success()
    _provider_missing(ctx, provider)


@console
def subscriptions_list(request, ctx, provider):
    return ok([])


@console
def oauth_authorize(request, ctx, provider):
    _provider_missing(ctx, provider)


@console
def builder_create(request, ctx, provider):
    _provider_missing(ctx, provider)


@console
def builder_missing(request, ctx, provider, subscription_builder_id):
    raise ApiError(400, "invalid_param", f"Subscription builder {subscription_builder_id} not found")


def _subscription_missing(subscription_id):
    raise ApiError(404, "trigger_subscription_not_found", f"Trigger subscription {subscription_id} not found.")


@console
def subscription_verify(request, ctx, provider, subscription_id):
    _subscription_missing(subscription_id)


@console
def subscription_change(request, ctx, subscription_id):
    _subscription_missing(subscription_id)


@console
def plugin_oauth_callback(request, ctx, provider):
    raise ApiError(403, "trigger_oauth_context_invalid", "context_id not found")


def plugin_endpoint(request, endpoint_id):
    return JsonResponse({"error": "Endpoint not found"}, status=404)
