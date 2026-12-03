"""What the CLI API `/openapi/v1` does in a workspace [Hợp đồng: routes, fields and errors as Dify 1.20.0 answers them,
flow zu]: members, knowledge bases, tools and tool providers, plugins, models and model credentials, skills.

Most operations run the console's own view on the caller's behalf (an in-process request in the chosen workspace) and
answer its result in the CLI's shape; the console's 400 answers come back as `bad_request` with the same message.
"""

import io
import json
import zipfile
from typing import Any, Literal

from django.test import RequestFactory
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apps.workspaces.models import TenantAccountJoin
from core.errors import ApiError
from core.payload import json_body, query_dict
from core.timefmt import epoch

from .cli_apps import _validated
from .cli_runs import _console, bad_request
from .views import BearerContext, _json, _workspace, bearer, page_of

FACTORY = RequestFactory()
PROVIDER_HINT = "Provider ids look like langgenius/openai/openai; get.plugin shows them under provides."


class Hinted(ApiError):
    def __init__(self, status: int, code: str, message: str, hint: str, details: list | None = None):
        super().__init__(status, code, message, details=details)
        self.hint = hint

    def response(self):
        data = {"code": self.code, "message": self.message, "hint": self.hint, "status": self.status}
        if self.details is not None:
            data["details"] = self.details
        return _json(data, status=self.status)


def console_call(view, ctx: BearerContext, workspace: dict, method: str = "GET", body=None, params=None, **kwargs):
    """(status, data) of a console view run for the caller in the workspace."""
    path = "/console/api/_cli"
    request: Any
    if method == "GET":
        request = FACTORY.get(path, data=params or {})
    else:
        request = getattr(FACTORY, method.lower())(path, data=json.dumps(body if body is not None else {}),
                                                    content_type="application/json")
    request.console = console = _console(ctx, workspace["id"])
    try:
        response = view.__wrapped__(request, console, **kwargs)
    except ApiError as exc:
        raise bad_request(exc) from exc
    content = getattr(response, "content", b"") or b""
    return response.status_code, (json.loads(content) if content else None)


class Page(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


def _page(items: list, q, op: str, extra: dict) -> dict:
    out = page_of(items, q, op)
    for hint in out["hints"]:
        hint["input"] = {**hint["input"], **extra}
    return out


# ------------------------------------------------------------------------------------- members


class InvitePayload(BaseModel):
    email: str
    role: Literal["normal", "admin"]
    language: str | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, value):
        from core import validators

        return validators.email(value)


class RolePayload(BaseModel):
    role: Literal["normal", "admin"]


def _member_item(member: dict) -> dict:
    return {"id": member["id"], "name": member["name"], "email": member["email"], "avatar": member.get("avatar"), "role": member["role"],
            "status": member["status"]}


@bearer
def members(request, ctx: BearerContext, workspace_id):
    from apps.workspaces import services
    from apps.workspaces import views as workspaces

    found = _workspace(ctx, workspace_id)
    if request.method == "GET":
        q, error = _validated(Page, query_dict(request))
        if error is not None:
            return error
        items = [_member_item(m) for m in services.members(found["id"])]
        return _json(_page(items, q, "get.workspace.member", {"workspace_id": found["id"]}))
    payload, error = _validated(InvitePayload, json_body(request))
    if error is not None:
        return error
    _, data = console_call(workspaces.invite, ctx, found, "POST", {"emails": [payload.email], "role": payload.role,
                                                                   "language": payload.language})
    result = (data.get("invitation_results") or [{}])[0]
    if result.get("status") != "success":
        raise ApiError(400, "bad_request", result.get("message") or "invite failed")
    from apps.accounts.models import Account

    account = Account.objects.filter(email=payload.email).first()
    return _json({"result": "success", "email": payload.email, "role": payload.role, "tenant_id": found["id"],
                  "member_id": str(account.id) if account else None, "invite_url": result.get("url")}, status=201)


def _join(found: dict, member_id) -> TenantAccountJoin:
    try:
        join = TenantAccountJoin.objects.filter(tenant_id=found["id"], account_id=member_id).first()
    except Exception:  # noqa: BLE001 - not an id
        join = None
    if join is None:
        raise ApiError(404, "not_found", "member not found")
    return join


@bearer
def member(request, ctx: BearerContext, workspace_id, member_id):
    from apps.workspaces import views as workspaces

    found = _workspace(ctx, workspace_id)
    if request.method == "PATCH":
        payload, error = _validated(RolePayload, json_body(request))
        if error is not None:
            return error
        _join(found, member_id)
        console_call(workspaces.update_role, ctx, found, "PUT", {"role": payload.role}, member_id=member_id)
        return _json({"result": "success"})
    _join(found, member_id)
    console_call(workspaces.remove_member, ctx, found, "DELETE", member_id=member_id)
    return _json({"result": "success"})


# ------------------------------------------------------------------------------------- knowledge bases


class KnowledgeQuery(Page):
    query: str | None = None


@bearer
def knowledge_bases(request, ctx: BearerContext, workspace_id):
    from apps.datasets.models import Dataset, Document

    found = _workspace(ctx, workspace_id)
    q, error = _validated(KnowledgeQuery, query_dict(request))
    if error is not None:
        return error
    rows = Dataset.objects.filter(tenant_id=found["id"]).exclude(runtime_mode="rag_pipeline", indexing_technique__isnull=True)
    if q.query:
        rows = rows.filter(name__icontains=q.query)
    datasets = list(rows.order_by("-created_at"))
    items = [{"id": str(d.id), "name": d.name, "description": d.description, "provider": d.provider,
              "indexing_technique": d.indexing_technique, "document_count": Document.objects.filter(dataset_id=d.id).count(),
              "usable": True,
              "node_data": {"dataset_ids": [str(d.id)], "retrieval_mode": "multiple",
                            "multiple_retrieval_config": {"top_k": 4, "reranking_enable": False}}} for d in datasets]
    extra = {"workspace_id": found["id"], **({"query": q.query} if q.query else {})}
    return _json(_page(items, q, "get.knowledge_base", extra))


# ------------------------------------------------------------------------------------- tools


class ToolQuery(Page):
    provider_type: str | None = None
    query: str | None = None


def _en(value) -> str | None:
    if isinstance(value, dict):
        return value.get("en_US") or next(iter(value.values()), None)
    return value


def _param(p: dict) -> dict:
    options = [o.get("value") if isinstance(o, dict) else o for o in p.get("options") or []]
    return {"name": p.get("name"), "label": _en(p.get("label")), "type": p.get("type"), "form": p.get("form"),
            "required": bool(p.get("required")), "default": p.get("default"), "llm_description": p.get("llm_description") or None,
            "options": options, "min": p.get("min"), "max": p.get("max")}


def _tool_item(provider: dict, tool: dict) -> dict:
    params = [_param(p) for p in tool.get("parameters") or []]
    label = _en(tool.get("label"))
    return {"provider": provider.get("name"), "provider_label": _en(provider.get("label")), "provider_type": provider.get("type"),
            "name": tool.get("name"), "label": label, "description": _en(tool.get("description")),
            "configured": bool(provider.get("is_team_authorization", True)), "parameters": params,
            "node_data": {"type": "tool", "title": label, "provider_id": provider.get("name"), "provider_name": provider.get("name"),
                          "provider_type": provider.get("type"), "tool_name": tool.get("name"), "tool_label": label,
                          "tool_node_version": "2", "plugin_id": provider.get("plugin_id"),
                          "plugin_unique_identifier": provider.get("plugin_unique_identifier") or None,
                          "tool_configurations": {p["name"]: {"type": "constant", "value": p["default"]} for p in params
                                                  if p["form"] == "form"},
                          "tool_parameters": {p["name"]: {"type": "constant", "value": p["default"]} for p in params
                                              if p["form"] == "llm"}}}


def _tools(tenant_id, provider_type: str | None = None) -> list[dict]:
    from apps.tools import providers

    out = []
    for provider in providers.provider_list(tenant_id, provider_type, with_tools=True):
        for tool in provider.get("tools") or []:
            out.append(_tool_item(provider, tool))
    # by provider, then tool name (flow zu: audio asr, audio tts, code simple_code, time current_time, ...)
    return sorted(out, key=lambda t: (t["provider"] or "", t["name"] or ""))


@bearer
def tools(request, ctx: BearerContext, workspace_id):
    found = _workspace(ctx, workspace_id)
    q, error = _validated(ToolQuery, query_dict(request))
    if error is not None:
        return error
    items = _tools(found["id"], q.provider_type)
    if q.query:
        needle = q.query.lower()
        items = [t for t in items if needle in (t["name"] or "").lower() or needle in (t["label"] or "").lower()
                 or needle in (t["provider"] or "").lower()]
    extra = {"workspace_id": found["id"], **{k: v for k, v in (("provider_type", q.provider_type), ("query", q.query)) if v}}
    return _json(_page(items, q, "get.tool", extra))


def _tool_provider(found: dict, provider: str) -> dict:
    """A built-in provider (no daemon call), else the plugin provider the daemon has under this name (zu: an unknown name
    is asked as langgenius/<name> and answers 404)."""
    from apps.tools import builtin, providers

    if provider in builtin.PROVIDERS:
        return builtin.provider_entity(builtin.PROVIDERS[provider], False)
    item = providers.plugin_provider(found["id"], provider)
    if not item:
        raise Hinted(404, "provider_not_found", f"plugin provider {provider} not found", PROVIDER_HINT)
    return providers.plugin_provider_entity(found["id"], item)


@bearer
def tool_provider(request, ctx: BearerContext, workspace_id, provider):
    found = _workspace(ctx, workspace_id)
    match = _tool_provider(found, provider)
    return _json({"provider": provider, "label": _en(match.get("label")), "configured": bool(match.get("is_team_authorization", True)),
                  "credential_types": [], "credential_form": [], "credentials": [], "default_credential": None,
                  "hints": [{"op": "get.tool", "summary": "List its tools", "input": {"workspace_id": found["id"], "provider": provider},
                             "form": None}]})


class CredentialPayload(BaseModel):
    credentials: dict
    name: str | None = None


@bearer
def tool_credentials(request, ctx: BearerContext, workspace_id, provider, credential_id=None):
    found = _workspace(ctx, workspace_id)
    _tool_provider(found, provider)
    payload, error = _validated(CredentialPayload, json_body(request))
    if error is not None:
        return error
    if credential_id is not None:
        raise Hinted(404, "credential_not_found", "No credential with this id for this provider that you can see.",
                     "List them with the describe op of the provider.")
    # a builtin provider without an API key form is authorized in the console (OAuth) or needs nothing
    raise Hinted(400, "credential_oauth_only", "This provider uses OAuth.", "Ask the user to authorize it in the console.")


# ------------------------------------------------------------------------------------- plugins


class PluginQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str | None = None


def _plugin_item(p: dict) -> dict:
    from apps.plugins import entities

    declaration = p.get("declaration") or {}
    provides: dict[str, str | None] = {"model_provider": None, "tool_provider": None}
    plugin_id = p.get("plugin_id")
    if declaration.get("model"):
        provides["model_provider"] = f"{plugin_id}/{declaration['model'].get('provider')}"
    if declaration.get("tool"):
        provides["tool_provider"] = f"{plugin_id}/{(declaration['tool'].get('identity') or {}).get('name')}"
    return {"plugin_id": plugin_id, "identifier": p.get("plugin_unique_identifier"), "label": _en(declaration.get("label")),
            "category": declaration.get("category") or entities.category(declaration), "version": p.get("version"),
            "latest_version": p.get("version"),
            "source": p.get("source"), "provides": provides}


@bearer
def plugins(request, ctx: BearerContext, workspace_id):
    from apps.plugins import services

    found = _workspace(ctx, workspace_id)
    q, error = _validated(PluginQuery, query_dict(request))
    if error is not None:
        return error
    items = [_plugin_item(p) for p in services.list_installed(found["id"])]
    if q.category:
        items = [i for i in items if i["category"] == q.category]
    return _json({"data": items, "hints": []})


@bearer
def plugin_task(request, ctx: BearerContext, workspace_id, task_id):
    from apps.plugins import daemon

    found = _workspace(ctx, workspace_id)
    try:
        task = daemon.request("GET", found["id"], f"management/install/tasks/{task_id}")
    except Exception as exc:  # noqa: BLE001 - the daemon refuses unknown tasks
        raise ApiError(503, "plugin_service_unavailable", "Plugin service is unavailable.") from exc
    return _json(task)


class InstallPayload(BaseModel):
    identifiers: list[str] = Field(min_length=1)


@bearer
def plugin_install(request, ctx: BearerContext, workspace_id):
    from apps.plugins import services

    found = _workspace(ctx, workspace_id)
    payload, error = _validated(InstallPayload, json_body(request))
    if error is not None:
        return error
    # as the console installs from the marketplace (zu): each package decoded and its manifest fetched, then the daemon
    # installs them (an installed one answers all_installed); the hints name the model providers they bring
    from apps.plugins import daemon
    from apps.plugins.daemon import DaemonError

    tenant = found["id"]
    try:
        for uid in payload.identifiers:
            daemon.request("GET", tenant, "management/decode/from_identifier",
                           params={"plugin_unique_identifier": uid, "PluginUniqueIdentifier": uid})
            daemon.request("GET", tenant, "management/fetch/manifest", params={"plugin_unique_identifier": uid})
        result = services.install_identifiers(tenant, payload.identifiers, "marketplace",
                                              [{"plugin_unique_identifier": uid} for uid in payload.identifiers])
    except DaemonError as exc:
        raise exc.as_plugin_error() from exc
    if result.get("all_installed"):
        installed = {p.get("plugin_unique_identifier"): p for p in services.list_installed(tenant)}
        hints = []
        for uid in payload.identifiers:
            provider = _plugin_item(installed[uid])["provides"]["model_provider"] if uid in installed else None
            if provider:
                hints.append({"op": "describe.model_provider", "summary": "Set a credential for the new model provider",
                              "input": {"workspace_id": tenant, "provider": provider}, "form": None})
        return _json({"all_installed": True, "task_id": "", "hints": hints})
    task_id = result.get("task_id") or ""
    return _json({"all_installed": bool(result.get("all_installed")), "task_id": task_id,
                  "hints": [{"op": "describe.plugin.task", "summary": "Follow the install",
                             "input": {"workspace_id": found["id"], "task_id": task_id}, "form": None}] if task_id else []})


@bearer
def plugin_delete(request, ctx: BearerContext, workspace_id, plugin_id):
    from apps.plugins import services

    found = _workspace(ctx, workspace_id)
    match = next((p for p in services.list_installed(found["id"]) if p.get("plugin_id") == plugin_id), None)
    if match is None:
        raise Hinted(404, "plugin_not_installed", f"Plugin {plugin_id} is not installed.", "List installed plugins with get.plugin.")
    services.uninstall(_console(ctx, found["id"]), str(match.get("installation_id") or match.get("id")))
    return _json({"deleted": True, "plugin_id": plugin_id})


# ------------------------------------------------------------------------------------- models


def _provider_entry(found: dict, provider: str):
    from apps.models import providers

    entry = providers.find(found["id"], provider)
    if entry is None:
        raise Hinted(404, "provider_not_found", f"Provider {provider} does not exist.", PROVIDER_HINT)
    return entry


def _forms(schema: dict | None) -> list[dict]:
    out = []
    for form in (schema or {}).get("credential_form_schemas") or []:
        options = [o.get("value") for o in form.get("options") or []] or None
        out.append({"name": form.get("variable"), "label": _en(form.get("label")), "type": form.get("type"),
                    "required": bool(form.get("required")), "placeholder": _en(form.get("placeholder")), "options": options,
                    "show_on": form.get("show_on") or []})
    return out


@bearer
def model_provider(request, ctx: BearerContext, workspace_id, provider):
    from apps.models import providers

    found = _workspace(ctx, workspace_id)
    entry = _provider_entry(found, provider)
    answer = providers.provider_response(found["id"], entry)
    custom = answer.get("custom_configuration") or {}
    models = _custom_models(found["id"], provider)
    credentials = [{"id": c.get("credential_id"), "name": c.get("credential_name")} for c in custom.get("available_credentials") or []]
    active = {"id": custom.get("current_credential_id"), "name": custom.get("current_credential_name")} \
        if custom.get("current_credential_id") else None
    return _json({"provider": provider, "label": _en(answer.get("label")), "configured": True,
                  "model_types": answer.get("supported_model_types") or [],
                  "credential_form": _forms(answer.get("provider_credential_schema")),
                  "custom_model_form": _forms(answer.get("model_credential_schema")), "credentials": credentials,
                  "active_credential": active, "custom_models": models,
                  "hints": [{"op": "get.model", "summary": "List its models", "input": {"workspace_id": found["id"], "provider": provider},
                             "form": None}]})


SHOWN_TYPES = {"text-generation": "llm", "embeddings": "text-embedding"}


def _custom_models(tenant_id, provider: str) -> list[dict]:
    """The provider's custom models with the credential each one uses."""
    from apps.models.models import ProviderModel, ProviderModelCredential

    rows = list(ProviderModel.objects.filter(tenant_id=tenant_id, provider_name=provider).order_by("created_at"))
    used = [r.credential_id for r in rows if r.credential_id]
    names = {c.id: c.credential_name for c in ProviderModelCredential.objects.filter(id__in=used)}
    return [{"model": r.model_name, "model_type": SHOWN_TYPES.get(r.model_type, r.model_type),
             "active_credential": {"id": str(r.credential_id), "name": names.get(r.credential_id)} if r.credential_id else None}
            for r in rows]


class ModelQuery(Page):
    model_type: str | None = None
    provider: str | None = None


@bearer
def models(request, ctx: BearerContext, workspace_id):
    from apps.models import providers

    found = _workspace(ctx, workspace_id)
    q, error = _validated(ModelQuery, query_dict(request))
    if error is not None:
        return error
    items = []
    for entry in providers.catalog(found["id"]):
        if q.provider and entry.name != q.provider:
            continue
        label = _en(providers.brief(found["id"], entry).get("label"))
        for model in providers.models_of(found["id"], entry, q.model_type):
            if model.get("status") != "active":
                continue
            llm = model.get("model_type") == "llm"
            mode = (model.get("model_properties") or {}).get("mode", "chat")
            items.append({"provider": entry.name, "provider_label": label, "model": model.get("model"),
                          "label": _en(model.get("label")), "model_type": model.get("model_type"), "status": "active",
                          "features": model.get("features") or [],
                          "node_model": {"provider": entry.name, "name": model.get("model"), "mode": mode, "completion_params": {}}
                          if llm else None})
    extra = {"workspace_id": found["id"], **{k: v for k, v in (("model_type", q.model_type), ("provider", q.provider)) if v}}
    return _json(_page(items, q, "get.model", extra))


class ModelCredentialPayload(BaseModel):
    model: str
    model_type: str
    credentials: dict
    name: str | None = None


@bearer
def model_credentials(request, ctx: BearerContext, workspace_id, provider, credential_id=None):
    from apps.models import views as model_views

    found = _workspace(ctx, workspace_id)
    _provider_entry(found, provider)
    payload, error = _validated(ModelCredentialPayload, json_body(request))
    if error is not None:
        return error
    body = {"model": payload.model, "model_type": payload.model_type, "credentials": payload.credentials, "name": payload.name}
    if credential_id is not None:
        console_call(model_views.model_credentials_update, ctx, found, "PUT", {**body, "credential_id": str(credential_id)},
                     provider=provider)
        return _json({"id": str(credential_id), "name": payload.name, "active": True, "hints": []})
    before = _active_model_credential(found, provider, payload.model, payload.model_type)
    console_call(model_views.model_credentials_create, ctx, found, "POST", body, provider=provider)
    created = _newest_model_credential(found, provider, payload.model, payload.model_type)
    hints = []
    if before is not None:
        summary = "Another credential is active for the model; replace its values to use these"
        hints.append({"op": "set.model.credential", "summary": summary,
                      "input": {"workspace_id": found["id"], "provider": provider, "credential_id": str(before),
                                "model": payload.model, "model_type": payload.model_type, "credentials": None},
                      "form": None})
    return _json({"id": str(created.id) if created else None, "name": payload.name, "active": before is None, "hints": hints},
                 status=201)


def _active_model_credential(found: dict, provider: str, model: str, model_type: str):
    from apps.models.models import ProviderModel

    row = ProviderModel.objects.filter(tenant_id=found["id"], provider_name=provider, model_name=model,
                                       model_type__in=_stored_types(model_type)).first()
    return row.credential_id if row is not None and row.credential_id else None


def _newest_model_credential(found: dict, provider: str, model: str, model_type: str):
    from apps.models.models import ProviderModelCredential

    return ProviderModelCredential.objects.filter(tenant_id=found["id"], provider_name=provider, model_name=model,
                                                  model_type__in=_stored_types(model_type)).order_by("-created_at").first()


def _stored_types(model_type: str) -> list[str]:
    """A model type as rows may hold it: the API's name (as the console stores it) or Dify's older name."""
    return [model_type, {"llm": "text-generation", "text-embedding": "embeddings"}.get(model_type, model_type)]


@bearer
def provider_credentials(request, ctx: BearerContext, workspace_id, provider, credential_id=None):
    from apps.models import views as model_views

    found = _workspace(ctx, workspace_id)
    entry = _provider_entry(found, provider)
    payload, error = _validated(CredentialPayload, json_body(request))
    if error is not None:
        return error
    if not (entry.declaration or {}).get("provider_credential_schema"):
        raise ApiError(400, "bad_request", f"Provider {provider} does not have provider_credential_schema")
    body = {"credentials": payload.credentials, "name": payload.name}
    if credential_id is not None:
        console_call(model_views.provider_credentials_update, ctx, found, "PUT", {**body, "credential_id": str(credential_id)},
                     provider=provider)
        return _json({"id": str(credential_id), "name": payload.name, "hints": []})
    console_call(model_views.provider_credentials_create, ctx, found, "POST", body, provider=provider)
    return _json({"result": "success", "hints": []}, status=201)


# ------------------------------------------------------------------------------------- skills


SKILL_NOT_FOUND = ("skill_not_found", "skill not found", "List them with get.skill.")


def _skill(ctx: BearerContext, found: dict, skill_id):
    from apps.skills import service

    try:
        return service.get_skill(_console(ctx, found["id"]), skill_id)
    except ApiError as exc:
        code, message, hint = SKILL_NOT_FOUND
        raise Hinted(404, code, message, hint, details=[{"loc": [], "msg": message, "type": code}]) from exc


def _skill_item(skill) -> dict:
    from apps.skills import service

    return {"id": str(skill.id), "name": skill.name, "display_name": skill.display_name, "description": skill.description,
            "icon": skill.icon, "tags": service.tags_of(skill), "updated_at": epoch(skill.updated_at),
            "latest_published_version_id": str(skill.latest_published_version_id) if skill.latest_published_version_id else None}


class SkillQuery(Page):
    keyword: str | None = None
    tag: list[str] | None = None


@bearer
def skills(request, ctx: BearerContext, workspace_id):
    from apps.skills.models import Skill

    found = _workspace(ctx, workspace_id)
    q, error = _validated(SkillQuery, {**query_dict(request), **({"tag": request.GET.getlist("tag")} if "tag" in request.GET else {})})
    if error is not None:
        return error
    rows = Skill.objects.filter(tenant_id=found["id"])
    if q.keyword:
        rows = rows.filter(name__icontains=q.keyword) | rows.filter(display_name__icontains=q.keyword)
    items = [_skill_item(s) for s in rows.order_by("-created_at")]
    if q.tag:
        items = [i for i in items if set(q.tag) & set(i["tags"])]
    extra = {"workspace_id": found["id"], **({"keyword": q.keyword} if q.keyword else {})}
    return _json(_page(items, q, "get.skill", extra))


def _uploaded_files(request) -> dict[str, bytes] | None:
    """files[<path>] parts of a multipart body; None when the body is not multipart."""
    if not (request.content_type or "").startswith("multipart/"):
        return None
    out = {}
    for key in request.FILES:
        if not (key.startswith("files[") and key.endswith("]")):
            raise ApiError(422, "invalid_param", f"{key}: {key} does not take a file")
        for upload in request.FILES.getlist(key):
            out[key[len("files[") : -1]] = upload.read()
    return out


@bearer
def skill_import(request, ctx: BearerContext, workspace_id):
    from apps.skills import service

    found = _workspace(ctx, workspace_id)
    files = _uploaded_files(request)
    if files is None:
        data = json_body(request) or {}
        if not isinstance(data.get("files"), dict):
            return _json({"code": "invalid_param", "message": "Request validation failed", "status": 422,
                          "details": [{"loc": ["files"], "msg": "Input should be a valid dictionary", "type": "dict_type"}]}, status=422)
        files = {}
    if not files:
        raise ApiError(400, "skill_package_invalid", "The skill folder has no files")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    skill = service.import_package(_console(ctx, found["id"]), buffer.getvalue())
    return _json({"id": str(skill.id), "name": skill.name, "draft_hash": str(epoch(skill.updated_at)), "file_count": len(files),
                  "hints": [{"op": "publish.skill", "summary": "Publish so agents use it",
                             "input": {"workspace_id": found["id"], "skill_id": str(skill.id)}, "form": None}]}, status=201)


@bearer
def skill(request, ctx: BearerContext, workspace_id, skill_id):
    found = _workspace(ctx, workspace_id)
    item = _skill(ctx, found, skill_id)
    latest = None
    if item.latest_published_version_id:
        from apps.skills.models import SkillVersion

        version = SkillVersion.objects.filter(id=item.latest_published_version_id).first()
        latest = _version_item(version) if version else None
    return _json({**_skill_item(item), "draft_hash": str(epoch(item.updated_at)), "latest_version": latest, "hints": []})


def _version_item(version) -> dict:
    return {"id": str(version.id), "version_number": version.version_number, "version_name": version.version_name,
            "publish_note": version.publish_note, "created_at": epoch(version.created_at),
            "created_by": str(version.published_by) if version.published_by else None}


@bearer
def skill_versions(request, ctx: BearerContext, workspace_id, skill_id):
    from apps.skills.models import SkillVersion

    found = _workspace(ctx, workspace_id)
    q, error = _validated(Page, query_dict(request))
    if error is not None:
        return error
    item = _skill(ctx, found, skill_id)
    items = [_version_item(v) for v in SkillVersion.objects.filter(skill_id=item.id).order_by("-version_number")]
    return _json(_page(items, q, "get.skill.version", {"workspace_id": found["id"], "skill_id": str(item.id)}))


class SkillPublishPayload(BaseModel):
    publish_note: str = Field(default="", max_length=1024)
    version_name: str | None = Field(default=None, max_length=128)


@bearer
def skill_publish(request, ctx: BearerContext, workspace_id, skill_id):
    from apps.skills import service

    found = _workspace(ctx, workspace_id)
    item = _skill(ctx, found, skill_id)
    payload, error = _validated(SkillPublishPayload, json_body(request))
    if error is not None:
        return error
    version = service.publish(_console(ctx, found["id"]), item, payload.publish_note, payload.version_name)
    return _json({**_version_item(version), "hints": []})


@bearer
def skill_archive(request, ctx: BearerContext, workspace_id, skill_id):
    from django.http import HttpResponse

    from apps.skills import service

    found = _workspace(ctx, workspace_id)
    item = _skill(ctx, found, skill_id)
    version_id = request.GET.get("version_id")
    if version_id:
        files, folders = service.version_files(service.get_version(item, version_id))
    else:
        files, folders = service.package_tree(item)
    resp = HttpResponse(service.pack(files, folders), content_type="application/zip")
    resp["Content-Disposition"] = f"attachment; filename={item.name}.zip"
    return resp
