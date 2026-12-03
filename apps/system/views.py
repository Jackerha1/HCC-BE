"""Install state, feature switches and process diagnostics."""

import json
import os
import threading
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from pydantic import BaseModel, field_validator

from core import auth, validators
from core.errors import HtmlError, TypedError
from core.http import console, ok
from core.payload import body, query
from core.timefmt import iso_seconds

from .models import Setup

DATA = Path(__file__).resolve().parent / "data"
INIT_COOKIE = "is_init_validated"


def ping(request):
    return ok({"result": "pong"})


def app_dsl_version(request):
    return ok({"app_dsl_version": settings.APP_DSL_VERSION})


class VersionQuery(BaseModel):
    current_version: str


def _version_tuple(value: str):
    parts = value.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def version(request):
    params = query(request, VersionQuery, style="typed")
    current = _version_tuple(params.current_version)
    own = _version_tuple(settings.APP_VERSION)
    older = current is not None and current < own
    return ok({"version": settings.APP_VERSION, "release_notes": "http://docs.dify.ai" if older else ""})


# ============================================================================ first run


def setup_done() -> Setup | None:
    return Setup.objects.first()


def _init_validated(request) -> bool:
    return not settings.INIT_PASSWORD or request.get_signed_cookie(INIT_COOKIE, default=None, salt="hcc.init") == "1"


def init_status(request):
    status = "finished" if setup_done() or _init_validated(request) else "not_started"
    return ok({"status": status})


class InitPayload(BaseModel):
    password: str


def init_validate(request):
    payload = body(request, InitPayload, style="typed")
    if setup_done() or not settings.INIT_PASSWORD:
        raise TypedError(403, "authorization_error", "Forbidden")
    if payload.password != settings.INIT_PASSWORD:
        raise TypedError(401, "authentication_error", "Invalid init password")
    resp = ok({"result": "success"}, status=201)
    resp.set_signed_cookie(INIT_COOKIE, "1", salt="hcc.init", max_age=3600, httponly=True, samesite="Lax")
    return resp


def setup_status(request):
    setup = setup_done()
    if setup is None:
        return ok({"step": "not_started"})
    return ok({"step": "finished", "setup_at": iso_seconds(setup.setup_at)})


class SetupPayload(BaseModel):
    email: str
    name: str
    password: str
    language: str | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, value):
        return validators.email(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value):
        return validators.password(value)


def setup(request):
    payload = body(request, SetupPayload, style="typed")
    if setup_done():
        raise TypedError(403, "authorization_error", "Forbidden")
    if not _init_validated(request):
        raise TypedError(401, "authentication_error", "Init validation has not been completed")
    from apps.accounts.services import create_account
    from apps.workspaces.services import create_workspace

    with transaction.atomic():
        account = create_account(payload.email, payload.name, password=payload.password, language=payload.language or "en-US")
        create_workspace(f"{account.name}'s Workspace", account.id)
        Setup.objects.create(version=settings.APP_VERSION)
    return ok({"result": "success"}, status=201)


# ============================================================================ feature switches


def system_features(request):
    return ok(
        {
            "deployment_edition": settings.DEPLOYMENT_EDITION,
            "agent_tracing_api_collection_enabled": False,
            "enable_app_deploy": False,
            "sso_enforced_for_signin": False,
            "sso_enforced_for_signin_protocol": None,
            "enable_marketplace": settings.MARKETPLACE_ENABLED,
            "enable_email_code_login": settings.ENABLE_EMAIL_CODE_LOGIN,
            "enable_email_password_login": settings.ENABLE_EMAIL_PASSWORD_LOGIN,
            "enable_social_oauth_login": settings.ENABLE_SOCIAL_OAUTH_LOGIN,
            "is_allow_register": settings.ALLOW_REGISTER,
            "is_email_setup": bool(settings.MAIL_TYPE),
            "license": {"status": "none"},
            "branding": {"enabled": False, "application_title": "", "login_page_logo": "", "workspace_logo": "", "favicon": ""},
            "webapp_auth": {
                "enabled": False,
                "allow_sso": False,
                "sso_config": {"protocol": None},
                "allow_email_code_login": False,
                "allow_email_password_login": False,
                "allow_public_access": settings.WEBAPP_PUBLIC_ACCESS_ENABLED,
            },
            "plugin_installation_permission": {"plugin_installation_scope": "all", "restrict_to_marketplace_only": False},
            "enable_change_email": settings.ENABLE_CHANGE_EMAIL,
            "enable_creators_platform": True,
            "enable_learn_app": settings.ENABLE_LEARN_APP,
            "enable_explore_banner": settings.ENABLE_EXPLORE_BANNER,
            "enable_step_by_step_tour": settings.ENABLE_STEP_BY_STEP_TOUR,
            "rbac_enabled": False,
        }
    )


@console
def license_info(request, ctx):
    return ok(
        {
            "status": "none",
            "expired_at": "",
            "workspaces": {"enabled": False, "size": 0, "limit": 0},
            "seats": {"enabled": False, "size": 0, "limit": 0},
            "license_expiry_notice_enabled": False,
        }
    )


@console
def features(request, ctx):
    # Self-hosted without billing: the sandbox quotas are reported but not enforced.
    return ok(
        {
            "billing": {"subscription": {"plan": "sandbox", "interval": ""}},
            "education": {"enabled": False, "activated": False},
            "members": {"size": 0, "limit": 1},
            "apps": {"size": 0, "limit": 10},
            "documents_upload_quota": {"size": 0, "limit": 50},
            "annotation_quota_limit": {"size": 0, "limit": 10},
            "api_rate_limit": {"usage": 0, "limit": 5000, "reset_date": 0},
            "trigger_event": {"usage": 0, "limit": 3000, "reset_date": 0},
            "workspace_members": {"enabled": False, "size": 0, "limit": 0},
            "knowledge_pipeline": {"publish_enabled": False},
            "can_replace_logo": settings.CAN_REPLACE_LOGO,
            "model_load_balancing_enabled": False,
            "webapp_copyright_enabled": False,
            "is_allow_transfer_workspace": True,
            "human_input_email_delivery_enabled": True,
            "workflow_collaboration_enabled": settings.ENABLE_COLLABORATION_MODE,
            "workflow_collaboration_upgrade_available": False,
            "evaluation_enabled": False,
            "evaluation_upgrade_available": False,
            "enable_knowledge_fs": False,
            "enable_skill": True,
            "enable_file_scan": False,
            "agent_preview_enabled": False,
            "im_centrally_managed": False,
        }
    )


@console
def vector_space(request, ctx):
    return ok({"size": 0, "limit": 5})


@console
def trial_models(request, ctx):
    return ok({"trial_models": []})


@lru_cache(maxsize=1)
def _schema_definitions():
    return json.loads((DATA / "schema-definitions.json").read_text())


@console
def schema_definitions(request, ctx):
    return ok(_schema_definitions())


# ============================================================================ process diagnostics


def health(request):
    return ok({"pid": os.getpid(), "status": "ok", "version": settings.APP_VERSION})


def _admin_only(request):
    if not auth.admin_api_key_valid(request):
        raise HtmlError(401, "API key is invalid.")


def threads(request):
    _admin_only(request)
    current = threading.enumerate()
    return ok(
        {
            "pid": os.getpid(),
            "thread_num": len(current),
            "threads": [{"name": t.name, "id": t.ident, "is_alive": t.is_alive()} for t in current],
        }
    )


def db_pool_stat(request):
    _admin_only(request)
    pool = getattr(connection, "pool", None)
    stats = pool.get_stats() if pool is not None else {}
    return ok(
        {
            "pid": os.getpid(),
            "pool_size": stats.get("pool_size", 0),
            "checked_in_connections": stats.get("pool_available", 0),
            "checked_out_connections": stats.get("pool_size", 0) - stats.get("pool_available", 0),
            "overflow_connections": 0,
            "connection_timeout": settings.SQLALCHEMY_POOL_TIMEOUT,
            "recycle_time": settings.SQLALCHEMY_POOL_RECYCLE,
        }
    )
