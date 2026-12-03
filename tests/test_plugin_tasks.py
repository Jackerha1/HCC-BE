"""Background jobs of the plugin layer (default plugins and models, automatic upgrades).

The marketplace and the plugin daemon are replaced by recording stand-ins; what is checked is which
calls the jobs make and what they store.
"""

from datetime import datetime

import pytest
from django.test import override_settings

from apps.models.models import TenantDefaultModel
from apps.plugins import tasks
from apps.plugins.models import AutoUpgradeStrategy

OAI = "langgenius/openai_api_compatible"
OAI_V1 = "langgenius/openai_api_compatible:0.0.86@" + "1" * 64
OAI_V2 = "langgenius/openai_api_compatible:0.0.87@" + "2" * 64


def test_default_models_entries():
    value = "llm:langgenius/openai/openai:gpt-4o-mini, text-embedding:langgenius/x/x:embed:v2,bad,nope:a:b"
    assert tasks.parse_default_models(value) == [
        ("llm", "langgenius/openai/openai", "gpt-4o-mini"),
        ("text-embedding", "langgenius/x/x", "embed:v2"),
    ]


def test_upgrade_window_wraps_at_midnight():
    assert tasks.in_window(3600, 3000) and not tasks.in_window(3600, 3700)
    assert tasks.in_window(100, 86000) and not tasks.in_window(2000, 86000)


def test_upgrade_strategy():
    assert tasks.should_upgrade("fix_only", "0.0.86", "0.0.87")
    assert not tasks.should_upgrade("fix_only", "0.0.87", "0.1.0")
    assert tasks.should_upgrade("latest", "0.0.87", "0.1.0")
    assert not tasks.should_upgrade("latest", "0.1.0", "0.1.0")
    assert not tasks.should_upgrade("disabled", "0.0.1", "0.0.2")


def _plugin(plugin_id, uid, source="marketplace", version="0.0.86"):
    return {
        "plugin_id": plugin_id,
        "plugin_unique_identifier": uid,
        "source": source,
        "version": version,
        "declaration": {"plugins": {"models": ["p.yaml"]}},
    }


def test_upgrade_candidates_follow_mode_and_source():
    plugins = [_plugin(OAI, OAI_V1), _plugin("a/pkg", "a/pkg:1@x", source="package"), _plugin("b/m", "b/m:1@y")]
    assert [p["plugin_id"] for p in tasks.candidates(plugins, "model", "all", [], [])] == [OAI, "b/m"]
    assert [p["plugin_id"] for p in tasks.candidates(plugins, "model", "exclude", ["b/m"], [])] == [OAI]
    assert [p["plugin_id"] for p in tasks.candidates(plugins, "model", "partial", [], ["b/m"])] == ["b/m"]
    assert tasks.candidates(plugins, "tool", "all", [], []) == []


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, name, result=None):
        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return result

        return record


@pytest.mark.django_db
def test_check_dispatches_workspaces_in_the_window(make_workspace, monkeypatch):
    _, tenant = make_workspace()
    AutoUpgradeStrategy.objects.create(
        tenant_id=tenant.id,
        category="model",
        strategy_setting="fix_only",
        upgrade_time_of_day=3600,
        upgrade_mode="all",
        exclude_plugins=[],
        include_plugins=[],
    )
    AutoUpgradeStrategy.objects.create(
        tenant_id=tenant.id,
        category="tool",
        strategy_setting="disabled",
        upgrade_time_of_day=3600,
        upgrade_mode="all",
        exclude_plugins=[],
        include_plugins=[],
    )
    rec = Recorder()
    monkeypatch.setattr(tasks.process_tenant_autoupgrade, "delay", rec("delay"))
    monkeypatch.setattr(tasks, "utcnow", lambda: datetime(2026, 11, 29, 0, 55, 0))
    assert tasks.check_upgradable_plugins() == {"dispatched": 1}
    assert rec.calls[0][1] == (str(tenant.id), "fix_only", 3600, "all", [], [], "model")
    monkeypatch.setattr(tasks, "utcnow", lambda: datetime(2026, 11, 29, 2, 0, 0))
    assert tasks.check_upgradable_plugins() == {"dispatched": 0}


@pytest.mark.django_db
def test_autoupgrade_upgrades_eligible_marketplace_plugins(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(tasks.services, "list_installed", lambda tenant_id: [_plugin(OAI, OAI_V1)])
    monkeypatch.setattr(tasks.marketplace, "latest_versions", lambda ids: {OAI: {"version": "0.0.87", "unique_identifier": OAI_V2}})
    monkeypatch.setattr(tasks.marketplace, "download", lambda uid: b"pkg")
    monkeypatch.setattr(tasks.services, "upload_package", rec("upload"))
    monkeypatch.setattr(tasks.daemon, "request", rec("daemon"))
    result = tasks.process_tenant_autoupgrade("t1", "fix_only", 0, "all", [], [], "model")
    assert result == {"upgraded": [OAI_V2]}
    upgrade = next(c for c in rec.calls if c[0] == "daemon")
    assert upgrade[1][2] == "management/install/upgrade"
    assert upgrade[2]["json_body"]["original_plugin_unique_identifier"] == OAI_V1
    assert upgrade[2]["json_body"]["source"] == "marketplace"
    with override_settings(MARKETPLACE_ENABLED=False):
        assert tasks.process_tenant_autoupgrade("t1", "fix_only", 0, "all", [], [], "model") == {"upgraded": []}


@pytest.mark.django_db
def test_new_workspace_gets_default_plugins_then_models(make_workspace, monkeypatch, django_capture_on_commit_callbacks):
    rec = Recorder()
    monkeypatch.setattr(tasks.marketplace, "latest_identifiers", lambda ids: {OAI: OAI_V2})
    monkeypatch.setattr(tasks.marketplace, "download", lambda uid: b"pkg")
    monkeypatch.setattr(tasks.services, "upload_package", rec("upload"))
    monkeypatch.setattr(tasks.services, "install_identifiers", rec("install", {"all_installed": True, "task_id": ""}))
    monkeypatch.setattr("apps.models.providers.find", lambda tenant_id, name: object() if name == f"{OAI}/openai_api_compatible" else None)
    models = f"llm:{OAI}/openai_api_compatible:gemma,rerank:langgenius/nope/nope:x"
    with override_settings(NEW_USER_DEFAULT_PLUGIN_IDS=OAI, NEW_USER_DEFAULT_MODELS=models):
        with django_capture_on_commit_callbacks(execute=True):
            _, tenant = make_workspace()
    assert tenant.encrypt_public_key
    install = next(c for c in rec.calls if c[0] == "install")
    assert install[1] == (str(tenant.id), [OAI_V2], "marketplace", [{"plugin_unique_identifier": OAI_V2}])
    defaults = list(TenantDefaultModel.objects.filter(tenant_id=tenant.id).values_list("model_type", "provider_name", "model_name"))
    assert defaults == [("llm", f"{OAI}/openai_api_compatible", "gemma")]


@pytest.mark.django_db
def test_default_plugins_need_the_marketplace(make_workspace, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(tasks.marketplace, "latest_identifiers", rec("latest", {}))
    with override_settings(NEW_USER_DEFAULT_PLUGIN_IDS=OAI, MARKETPLACE_ENABLED=False):
        assert tasks.install_default_plugins("t1") == {"installed": []}
    assert rec.calls == []
