"""Trigger routes [Hợp đồng: paths, methods, answers]: the app's triggers, enabling them, webhook info, the
public webhook and debug webhook endpoints, the draft's trigger listener, and the trigger plugins' routes
(providers, subscriptions and their builders, the OAuth client, the endpoint a subscription is called on):
without a trigger plugin they answer what Dify answers without one (provider not found, empty lists,
subscription not found, endpoint not found)."""

import json

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pydantic import BaseModel

from apps.workflows import drafts
from core.errors import ApiError, HtmlError, internal_error
from core.http import console, console_image, ok, success
from core.payload import body, query

from . import plugin_providers as pp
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


# ============================================================================ plugin triggers


def _item(ctx, provider):
    return pp.require(ctx.tenant.id, provider)


@console
def plugin_triggers(request, ctx):
    """Every trigger provider installed in the workspace (the canvas offers their events)."""
    return ok([pp.provider_entity(ctx.tenant.id, item) for item in pp.installed(ctx.tenant.id)])


@console
def provider_info(request, ctx, provider):
    return ok(pp.provider_entity(ctx.tenant.id, _item(ctx, provider)))


@console_image
def provider_icon(request, ctx, provider):
    from apps.plugins import daemon

    item = pp.item_of(ctx.tenant.id, provider)
    icon = ((item or {}).get("declaration") or {}).get("identity", {}).get("icon")
    if not icon:
        raise internal_error()
    resp = daemon.raw("GET", str(ctx.tenant.id), "asset/" + icon)
    return HttpResponse(resp.content, status=resp.status_code, content_type=resp.headers.get("content-type", "image/svg+xml"))


class ClientPayload(BaseModel):
    client_params: dict | None = None
    enabled: bool | None = None


@console
def provider_oauth_client(request, ctx, provider):
    item = _item(ctx, provider)
    if request.method == "GET":
        return ok(pp.client_info(ctx.tenant.id, provider, item))
    if not ctx.is_admin_or_owner:
        raise ApiError(403, "forbidden", "Only workspace admins can change the OAuth client.")
    if request.method == "DELETE":
        pp.remove_client(ctx.tenant.id, item)
        return success()
    payload = body(request, ClientPayload)
    pp.save_client(ctx.tenant.id, item, payload.client_params, payload.enabled)
    return success()


@console
def subscriptions_list(request, ctx, provider):
    item = _item(ctx, provider)
    return ok([pp.subscription_entity(row, item) for row in pp.subscription_rows(ctx.tenant.id, provider)])


@console
def oauth_authorize(request, ctx, provider):
    item = _item(ctx, provider)
    builder, url, context_id = pp.authorize(ctx.tenant.id, ctx.account.id, provider, item)
    resp = ok({"authorization_url": url, "subscription_builder_id": builder["id"],
               "subscription_builder": pp.builder_entity(builder, item)})
    resp.set_cookie("context_id", context_id, max_age=pp.CONTEXT_SECONDS, httponly=True, path="/", samesite="Lax")
    return resp


class BuilderCreatePayload(BaseModel):
    credential_type: str = pp.UNAUTHORIZED


@console
def builder_create(request, ctx, provider):
    item = _item(ctx, provider)
    payload = body(request, BuilderCreatePayload)
    if payload.credential_type not in pp.CREDENTIAL_TYPES:
        raise pp.invalid(f"Invalid credential type: {payload.credential_type}")
    builder = pp.new_builder(ctx.tenant.id, ctx.account.id, provider, payload.credential_type)
    return ok({"subscription_builder": pp.builder_entity(builder, item)})


class BuilderPayload(BaseModel):
    name: str | None = None
    parameters: dict | None = None
    properties: dict | None = None
    credentials: dict | None = None


class CredentialsPayload(BaseModel):
    credentials: dict | None = None


@console
def builder_get(request, ctx, provider, subscription_builder_id):
    item = _item(ctx, provider)
    return ok(pp.builder_entity(pp.get_builder(ctx.tenant.id, subscription_builder_id), item))


@console
def builder_logs(request, ctx, provider, subscription_builder_id):
    builder = pp.get_builder(ctx.tenant.id, subscription_builder_id)
    return ok({"logs": pp.builder_logs(builder)})


@console
def builder_update(request, ctx, provider, subscription_builder_id):
    item = _item(ctx, provider)
    builder = pp.get_builder(ctx.tenant.id, subscription_builder_id)
    pp.update_builder(builder, item, body(request, BuilderPayload).model_dump())
    return ok(pp.builder_entity(builder, item))


@console
def builder_verify(request, ctx, provider, subscription_builder_id):
    item = _item(ctx, provider)
    builder = pp.get_builder(ctx.tenant.id, subscription_builder_id)
    pp.verify_builder(ctx.tenant.id, ctx.account.id, builder, item, body(request, CredentialsPayload).credentials)
    return ok({"verified": True})


@console
def builder_build(request, ctx, provider, subscription_builder_id):
    item = _item(ctx, provider)
    builder = pp.get_builder(ctx.tenant.id, subscription_builder_id)
    pp.update_builder(builder, item, body(request, BuilderPayload).model_dump())
    pp.build(ctx.tenant.id, ctx.account.id, builder, item)
    return success()


@console
def subscription_verify(request, ctx, provider, subscription_id):
    item = _item(ctx, provider)
    row = pp.subscription_of(ctx.tenant.id, subscription_id)
    pp.verify_subscription(ctx.tenant.id, ctx.account.id, row, item, body(request, CredentialsPayload).credentials)
    return ok({"verified": True})


@console
def subscription_update(request, ctx, subscription_id):
    row = pp.subscription_of(ctx.tenant.id, subscription_id)
    pp.update_subscription(row, pp.require(ctx.tenant.id, row.provider_id), body(request, BuilderPayload).model_dump())
    return success()


@console
def subscription_delete(request, ctx, subscription_id):
    row = pp.subscription_of(ctx.tenant.id, subscription_id)
    pp.delete_subscription(ctx.tenant.id, ctx.account.id, row, pp.item_of(ctx.tenant.id, row.provider_id))
    return success()


def plugin_oauth_callback(request, provider):
    """Where the provider sends the browser back: no sign-in is asked (the console's CSRF header cannot come along);
    the context cookie names the builder the authorization started, which keeps the token."""
    from apps.tools.plugin_auth import raw_request
    from core.http import redirect_page

    context = pp.take_context(request.COOKIES.get("context_id"))
    pp.finish_oauth(context, raw_request(request))
    return redirect_page(f"{(settings.CONSOLE_WEB_URL or '').rstrip('/')}/oauth-callback")


@csrf_exempt
def plugin_endpoint(request, endpoint_id):
    """The URL an external service calls: handed to the subscription's plugin, which answers it."""
    from apps.tools.plugin_auth import raw_request

    answer = pp.receive(request, endpoint_id, raw_request(request))
    if answer is None:
        return JsonResponse({"error": "Endpoint not found"}, status=404)
    status, headers, content = answer
    resp = HttpResponse(content, status=status, content_type=headers.get("Content-Type") or headers.get("content-type"))
    for k, v in headers.items():
        if k.lower() not in ("content-type", "content-length", "transfer-encoding", "connection"):
            resp[k] = v
    return resp
