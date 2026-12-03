"""Console apps through the CLI API `/openapi/v1` [Hợp đồng: routes, fields and errors as Dify 1.20.0 answers them,
flow zu].

An app is reached through the workspaces the token's account belongs to. Ops named for a mode
(`app-info/workflow`, `webapp/advanced-chat`, `service-api/agent`...) serve apps of that mode only (else 422
app_mode_mismatch); the plain `webapp:reset` and `service-api` serve every mode but the agent, which has its own.
Web-app access control is an Enterprise feature (403).
"""

import json
from types import SimpleNamespace
from typing import Any, Literal

from django.http import JsonResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from apps.applications import fields as app_fields
from apps.applications.console import LANGUAGES
from apps.applications.models import App, Site
from apps.workspaces.models import Tenant, TenantAccountJoin
from core.errors import ApiError
from core.payload import json_body, query_dict
from core.timefmt import utcnow_seconds

from .views import BearerContext, _json, _uuid, _workspace, bearer, invalid, page_of

MODES = ("workflow", "advanced-chat", "chat", "agent-chat", "completion", "agent")
CHAT_MODES = ("advanced-chat", "chat", "agent-chat", "agent")


class Hinted(ApiError):
    """An error answered with a hint of the op that helps."""

    def __init__(self, status: int, code: str, message: str, hint: str):
        super().__init__(status, code, message)
        self.hint = hint

    def response(self) -> JsonResponse:
        return _json({"code": self.code, "message": self.message, "hint": self.hint, "status": self.status}, status=self.status)


def mode_mismatch() -> Hinted:
    return Hinted(422, "app_mode_mismatch", "This op does not serve apps of this mode.", "describe.console_app shows the app's mode.")


def op_suffix(mode: str) -> str:
    return mode.replace("-", "_")


def _validated(model, data):
    try:
        return model.model_validate(data if isinstance(data, dict) else {}), None
    except ValidationError as exc:
        return None, invalid(exc)


def app_of(ctx: BearerContext, app_id) -> App:
    """An app of a workspace the account belongs to."""
    tenants = TenantAccountJoin.objects.filter(account_id=ctx.account.id).values_list("tenant_id", flat=True)
    try:
        app = App.objects.filter(id=_uuid(app_id), tenant_id__in=list(tenants), status="normal").first()
    except Exception:  # noqa: BLE001 - not an id
        app = None
    if app is None or getattr(app, "is_snippet", False):
        raise ApiError(404, "not_found", "app not found")
    return app


def _console_ctx(ctx: BearerContext, tenant_id):
    tenant = Tenant.objects.get(id=tenant_id)
    join = TenantAccountJoin.objects.filter(account_id=ctx.account.id, tenant_id=tenant_id).first()
    return SimpleNamespace(account=ctx.account, tenant=tenant, role=join.role if join else None)


def _check_mode(app: App, mode: str | None):
    """A mode-named op serves that mode only; a plain op serves every mode but the agent."""
    if (mode is None and app.mode == "agent") or (mode is not None and app.mode != mode):
        raise mode_mismatch()


def _mode(slug: str | None) -> str | None:
    if slug is None:
        return None
    if slug not in MODES:
        raise ApiError(404, "not_found", "The requested URL was not found on the server. If you entered the URL manually please check your "
                                         "spelling and try again.")
    return slug


# ------------------------------------------------------------------------------------- create


class CreateAppPayload(BaseModel):
    name: str = Field(min_length=1)
    description: str | None = Field(default=None, max_length=400)
    icon_type: Literal["emoji", "image", "link"] | None = None
    icon: str | None = None
    icon_background: str | None = None


# The draft an app made through the CLI starts with [Hợp đồng: flow zu, the console reads it back].
WORKFLOW_FEATURES = {"file_upload": {}, "retriever_resource": {"enabled": True}, "sensitive_word_avoidance": {"enabled": False},
                     "text_to_speech": {"enabled": False, "language": "", "voice": ""}}
CHAT_FEATURES = {**WORKFLOW_FEATURES, "opening_statement": "", "speech_to_text": {"enabled": False}, "suggested_questions": [],
                 "suggested_questions_after_answer": {"enabled": False}}


def _node(node_id: str, x: int, data: dict) -> dict:
    return {"data": data, "id": node_id, "position": {"x": x, "y": 282}, "sourcePosition": "right", "targetPosition": "left",
            "type": "custom"}


def _edge(source: str, target: str) -> dict:
    return {"id": f"{source}-{target}", "source": source, "sourceHandle": "source", "target": target, "targetHandle": "target"}


def chat_graph() -> dict:
    llm = {"context": {"enabled": False, "variable_selector": []},
           "memory": {"query_prompt_template": "{{#sys.query#}}\n\n{{#sys.files#}}", "window": {"enabled": False, "size": 10}},
           "model": {"completion_params": {"temperature": 0.7}, "mode": "chat", "name": "", "provider": ""},
           "prompt_template": [{"role": "system", "text": ""}], "title": "LLM", "type": "llm", "vision": {"enabled": False}}
    return {"edges": [_edge("start", "llm"), _edge("llm", "answer")],
            "nodes": [_node("start", 80, {"title": "Start", "type": "start", "variables": []}), _node("llm", 380, llm),
                      _node("answer", 680, {"answer": "{{#llm.text#}}", "title": "Answer", "type": "answer", "variables": []})]}


def _create(request, ctx: BearerContext, workspace_id, mode: str):
    from apps.applications.views import create
    from apps.workflows import drafts

    found = _workspace(ctx, workspace_id)
    payload, error = _validated(CreateAppPayload, json_body(request))
    if error is not None:
        return error
    console_ctx = _console_ctx(ctx, found["id"])
    app = create(console_ctx, name=payload.name, mode=mode, description=payload.description or "", icon_type=payload.icon_type or "emoji",
                 icon=payload.icon, icon_background=payload.icon_background)
    graph, features = (chat_graph(), CHAT_FEATURES) if mode == "advanced-chat" else ({"edges": [], "nodes": []}, WORKFLOW_FEATURES)
    drafts.save_draft(app, ctx.account.id, graph=graph, features=json.loads(json.dumps(features)))
    return _json({"app_id": str(app.id), "mode": app.mode, "name": app.name}, status=201)


@bearer
def create_workflow(request, ctx: BearerContext, workspace_id):
    return _create(request, ctx, workspace_id, "workflow")


@bearer
def create_advanced_chat(request, ctx: BearerContext, workspace_id):
    return _create(request, ctx, workspace_id, "advanced-chat")


# ------------------------------------------------------------------------------------- list, describe


class AppListQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    workspace_id: str | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)
    mode: Literal["completion", "chat", "advanced-chat", "workflow", "agent-chat"] | None = None
    name: str | None = Field(default=None, max_length=200)


def _iso(value) -> str | None:
    return value.replace(microsecond=0, tzinfo=None).isoformat() if value else None


@bearer
def app_list(request, ctx: BearerContext):
    raw = query_dict(request)
    found = _workspace(ctx, raw.get("workspace_id"))
    q, error = _validated(AppListQuery, raw)
    if error is not None:
        return error
    rows = App.objects.filter(tenant_id=found["id"], status="normal").exclude(mode="rag-pipeline")
    if q.mode:
        rows = rows.filter(mode=q.mode)
    if q.name:
        rows = rows.filter(name__icontains=q.name)
    rows = rows.order_by("-updated_at", "-created_at")
    total = rows.count()
    items = [{"id": str(a.id), "name": a.name, "description": a.description, "mode": a.mode, "updated_at": _iso(a.updated_at),
              "workspace_id": found["id"], "workspace_name": found["name"]} for a in rows[(q.page - 1) * q.limit : q.page * q.limit]]
    out = page_of(items, q, "get.console_app", total=total)
    extra = {k: v for k, v in (("workspace_id", found["id"]), ("mode", q.mode), ("name", q.name)) if v is not None}
    for hint in out["hints"]:
        hint["input"] = {**hint["input"], **extra}
    return _json(out)


DESCRIBE_FIELDS = ("info", "parameters", "input_schema")


class DescribeQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fields: str | None = None

    @field_validator("fields")
    @classmethod
    def _known(cls, value):
        if value is None:
            return value
        asked = {f.strip() for f in value.split(",") if f.strip()}
        unknown = sorted(asked - set(DESCRIBE_FIELDS))
        if unknown:
            raise ValueError(f"unknown field(s): {unknown}")
        return value


def _published_features(app: App) -> tuple[dict, list]:
    """(features, input form) of what the app serves: the published workflow, or the app's model config."""
    from apps.service_api.views import app_features

    features = app_features(app)
    return features, features.get("user_input_form") or []


SCHEMA_TYPES = {"text-input": "string", "paragraph": "string", "select": "string", "number": "number", "checkbox": "boolean",
                "file": "object", "file-list": "array", "json_object": "object"}


SCHEMA = "https://json-schema.org/draft/2020-12/schema"


def input_schema(form: list, mode: str, served: bool) -> dict:
    """The JSON schema of a run's body (zu): an object of the input form's fields under `inputs`, with the `query` of a
    chat app; empty while the app serves nothing (a workflow app before its first publish)."""
    if not served:
        return {"$schema": SCHEMA, "properties": {}, "required": [], "type": "object"}
    properties: dict[str, Any] = {}
    required: list[str] = []
    for item in form:
        for kind, spec in item.items():
            name = spec.get("variable")
            if not name:
                continue
            prop: dict[str, Any] = {"type": SCHEMA_TYPES.get(kind, "string")}
            if spec.get("label"):
                prop["title"] = spec["label"]
            if kind == "select" and spec.get("options"):
                prop["enum"] = list(spec["options"])
            if spec.get("max_length") and prop["type"] == "string":
                prop["maxLength"] = spec["max_length"]
            properties[name] = prop
            if spec.get("required"):
                required.append(name)
    body = {"inputs": {"additionalProperties": False, "properties": properties, "required": required, "type": "object"}}
    if mode in CHAT_MODES:
        body["query"] = {"minLength": 1, "type": "string"}
    return {"$schema": SCHEMA, "properties": body, "required": ["query", "inputs"] if mode in CHAT_MODES else ["inputs"],
            "type": "object"}


def _served(app: App) -> bool:
    """Whether the app serves runs: a workflow app once published, any other app with its model config."""
    from apps.workflows import drafts

    return drafts.get_published(app) is not None if app.mode in ("workflow", "advanced-chat") else True


def describe_parameters(app: App, served: bool) -> dict:
    """The app's parameters as its Service API gives them, the opening statement as stored (a chat app without one has
    "", a workflow app null: zu, both drafts synced with no features); the short form while it serves nothing (zu:
    before the first publish)."""
    from apps.service_api.views import parameters_dict

    features, form = _published_features(app)
    if served:
        opening = features.get("opening_statement", "" if app.mode in CHAT_MODES else None)
        return {**parameters_dict(app), "opening_statement": opening}
    return {"opening_statement": features.get("opening_statement") or None,
            "suggested_questions": features.get("suggested_questions") or [], "user_input_form": form,
            "file_upload": features.get("file_upload") or None, "system_parameters": {}}


@bearer
def app_describe(request, ctx: BearerContext, app_id):
    q, error = _validated(DescribeQuery, query_dict(request))
    if error is not None:
        return error
    app = app_of(ctx, app_id)
    suffix = op_suffix(app.mode)
    service = "describe.service_api.agent" if app.mode == "agent" else "describe.service_api"
    hints = [{"op": op, "summary": "Read this setting", "input": {"app_id": str(app.id)}, "form": None}
             for op in (f"describe.app_info.{suffix}", f"describe.webapp.{suffix}", service)]
    served = _served(app)
    parameters = describe_parameters(app, served)
    # is_agent: "True for agent-chat and advanced-chat apps" (Dify's description of the field)
    out: dict[str, Any] = {"info": {"id": str(app.id), "name": app.name, "description": app.description, "mode": app.mode,
                    "is_agent": app.mode in ("agent-chat", "advanced-chat"),
                    "service_api_enabled": app.enable_api, "updated_at": _iso(app.updated_at)},
           "parameters": parameters, "input_schema": input_schema(parameters["user_input_form"], app.mode, served),
           "hints": hints}
    if q.fields:  # info and hints always come; a block not asked for is null
        asked = {f.strip() for f in q.fields.split(",") if f.strip()}
        for key in ("parameters", "input_schema"):
            if key not in asked:
                out[key] = None
    return _json(out)


# ------------------------------------------------------------------------------------- app info


class AppInfoPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    description: str | None = Field(default=None, max_length=400)
    icon_type: Literal["emoji", "image", "link"] | None = None
    icon: str | None = None
    icon_background: str | None = None
    max_active_requests: int | None = Field(default=None, ge=0)
    use_icon_as_answer_icon: bool | None = None
    role: str | None = Field(default=None, max_length=255)


def _app_info(app: App) -> dict:
    out = {"name": app.name, "description": app.description, "icon_type": app.icon_type, "icon": app.icon,
           "icon_background": app.icon_background, "max_active_requests": app.max_active_requests or None}
    if app.mode in CHAT_MODES:
        out["use_icon_as_answer_icon"] = app.use_icon_as_answer_icon
    if app.mode == "agent":
        out["role"] = getattr(app, "role", None)
    return out


@bearer
def app_info(request, ctx: BearerContext, app_id, mode):
    app = app_of(ctx, app_id)
    _check_mode(app, _mode(mode))
    if request.method == "PATCH":
        payload, error = _validated(AppInfoPatch, json_body(request))
        if error is not None:
            return error
        changes = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
        if app.mode not in CHAT_MODES:
            changes.pop("use_icon_as_answer_icon", None)
        if app.mode != "agent":
            changes.pop("role", None)
        for key, value in changes.items():
            setattr(app, key, value)
        app.updated_by, app.updated_at = ctx.account.id, utcnow_seconds()
        app.save()
    return _json(_app_info(app))


# ------------------------------------------------------------------------------------- web app


class WebappPatch(BaseModel):
    enabled: bool | None = None
    title: str | None = None
    description: str | None = None
    icon_type: Literal["emoji", "image", "link"] | None = None
    icon: str | None = None
    icon_background: str | None = None
    default_language: str | None = None
    copyright: str | None = None
    privacy_policy: str | None = None
    custom_disclaimer: str | None = None
    show_workflow_steps: bool | None = None
    chat_color_theme: str | None = None
    chat_color_theme_inverted: bool | None = None
    input_placeholder: str | None = None
    use_icon_as_answer_icon: bool | None = None

    @field_validator("default_language")
    @classmethod
    def _language(cls, value):
        if value is not None and value not in LANGUAGES:
            raise ValueError(f"{value} is not a valid language.")
        return value


CHAT_SITE_FIELDS = ("chat_color_theme", "chat_color_theme_inverted", "input_placeholder", "use_icon_as_answer_icon")


def _web_path(app: App) -> str:
    return {"workflow": "workflow", "completion": "completion"}.get(app.mode, "chat")


def _webapp_link(app: App, site: Site) -> dict:
    base = app_fields.app_base_url()
    return {"access_token": site.code, "app_base_url": base, "url": f"{base}/{_web_path(app)}/{site.code}"}


def _webapp(app: App, site: Site) -> dict:
    out = {"enabled": app.enable_site, "title": site.title, "description": site.description, "icon_type": site.icon_type, "icon": site.icon,
           "icon_background": site.icon_background, "default_language": site.default_language, "copyright": site.copyright,
           "privacy_policy": site.privacy_policy, "custom_disclaimer": site.custom_disclaimer,
           "show_workflow_steps": site.show_workflow_steps, **_webapp_link(app, site)}
    if app.mode in CHAT_MODES:
        out.update({k: getattr(site, k) for k in CHAT_SITE_FIELDS})
    return out


def _site(app: App) -> Site:
    site = Site.objects.filter(app_id=app.id).first()
    if site is None:
        raise ApiError(404, "not_found", "site not found")
    return site


@bearer
def webapp(request, ctx: BearerContext, app_id, mode):
    app = app_of(ctx, app_id)
    _check_mode(app, _mode(mode))
    site = _site(app)
    if request.method == "PATCH":
        payload, error = _validated(WebappPatch, json_body(request))
        if error is not None:
            return error
        changes = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
        enabled = changes.pop("enabled", None)
        if app.mode not in CHAT_MODES:
            for key in CHAT_SITE_FIELDS:
                changes.pop(key, None)
        for key, value in changes.items():
            setattr(site, key, value)
        now = utcnow_seconds()
        site.updated_by, site.updated_at = ctx.account.id, now
        site.save()
        if enabled is not None and enabled != app.enable_site:
            app.enable_site, app.updated_by, app.updated_at = enabled, ctx.account.id, now
            app.save(update_fields=["enable_site", "updated_by", "updated_at"])
    return _json(_webapp(app, site))


@bearer
def webapp_reset(request, ctx: BearerContext, app_id, mode=None):
    from apps.applications.views import site_code

    app = app_of(ctx, app_id)
    _check_mode(app, _mode(mode))
    site = _site(app)
    site.code = site_code()
    site.updated_by, site.updated_at = ctx.account.id, utcnow_seconds()
    site.save()
    return _json(_webapp_link(app, site))


@bearer
def webapp_access(request, ctx: BearerContext, app_id, mode=None):
    app = app_of(ctx, app_id)
    _check_mode(app, _mode(mode))
    raise ApiError(403, "webapp_access_requires_ee", "Web-app access control needs Dify Enterprise with web-app sign-in turned on.")


# ------------------------------------------------------------------------------------- service API


class ServiceApiPatch(BaseModel):
    enabled: bool


@bearer
def service_api(request, ctx: BearerContext, app_id, mode=None):
    app = app_of(ctx, app_id)
    _check_mode(app, _mode(mode))
    if request.method == "PATCH":
        payload, error = _validated(ServiceApiPatch, json_body(request))
        if error is not None:
            return error
        if payload.enabled != app.enable_api:
            app.enable_api, app.updated_by, app.updated_at = payload.enabled, ctx.account.id, utcnow_seconds()
            app.save(update_fields=["enable_api", "updated_by", "updated_at"])
    return _json({"base_url": app_fields.api_base_url(), "enabled": app.enable_api})
