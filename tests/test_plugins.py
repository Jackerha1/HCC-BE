"""Plugin daemon integration: shaping of daemon data, workspace encryption, inner API framing.

The routes themselves are checked against Dify by the parity replays (flows h, i, j); these tests
cover the pieces whose behaviour must not drift: the formats other systems parse.
"""

import json

import pytest

from apps.models import providers as P
from apps.plugins import entities
from apps.plugins.daemon import DaemonError, _unwrap
from apps.plugins.endpoints import mask
from apps.plugins.inner import _lp, flask_error, llm_chunk, llm_result_chunk
from core import encryption
from core.errors import ApiError


def test_timestamps_keep_microseconds_and_z():
    assert entities.ts("2024-07-12T08:03:44.658609186Z") == "2024-07-12T08:03:44.658609Z"
    assert entities.ts("2026-11-29T12:15:11Z") == "2026-11-29T12:15:11Z"
    assert entities.ts(None) is None


def test_plugin_texts_have_four_languages_model_texts_two():
    assert entities.i18n4({"en_US": "A"}) == {"en_US": "A", "zh_Hans": "A", "pt_BR": "A", "ja_JP": "A"}
    assert entities.i18n2({"en_US": "A", "ja_JP": "B"}) == {"en_US": "A", "zh_Hans": "A"}


def test_declaration_fills_defaults_and_drops_daemon_fields():
    src = {
        "version": "0.0.1",
        "author": "a",
        "name": "n",
        "type": "plugin",
        "label": {"en_US": "L"},
        "created_at": "2024-01-01T00:00:00.1Z",
        "resource": {"memory": 1, "permission": {"tool": {"enabled": True}, "app": {"enabled": True}}},
        "plugins": {"tools": ["t.yaml"], "agent_strategies": []},
        "meta": {"version": "0.0.1", "arch": ["arm64"]},
    }
    out = entities.declaration(src)
    assert out["category"] == "tool"
    assert "type" not in out and "arch" not in out["meta"]
    assert out["resource"]["permission"]["node"] is None and "app" not in out["resource"]["permission"]
    assert "agent_strategies" not in out["plugins"]
    assert out["tool"] is None and out["repo"] is None


def test_daemon_error_envelope_is_unwrapped():
    message = json.dumps({"message": "plugin not found", "error_type": "PluginDaemonBadRequestError", "args": None})
    with pytest.raises(DaemonError) as caught:
        _unwrap({"code": -400, "message": message, "data": None})
    assert caught.value.as_plugin_error().message == "plugin not found"
    assert caught.value.with_request_id().endswith("PluginDaemonBadRequestError: plugin not found")


def test_plugin_error_text_unwraps_nested_messages():
    inner = json.dumps({"args": {}, "error_type": "CredentialsValidateFailedError", "message": "bad key"})
    exc = DaemonError("PluginInvokeError", json.dumps({"message": inner, "error_type": "PluginInvokeError"}))
    assert P.plugin_error_text(exc) == "bad key"


def test_model_credentials_get_visible_non_empty_defaults_only():
    schema = {
        "credential_form_schemas": [
            {"variable": "mode", "default": "chat", "show_on": [{"variable": "__model_type", "value": "llm"}]},
            {"variable": "prefix", "default": "", "show_on": []},
            {"variable": "dims", "default": "1024", "show_on": [{"variable": "__model_type", "value": "text-embedding"}]},
        ]
    }
    assert P.with_defaults(schema, {"api_key": "k"}, "llm") == {"api_key": "k", "mode": "chat"}


def test_secrets_are_shown_obfuscated_and_restored_when_sent_back():
    assert encryption.obfuscate("sk-or-v1-abcdefghijklmnop90") == "sk-or-************90"
    assert encryption.obfuscate("short") == "*" * 20
    restored = P.restore_hidden({"api_key": P.HIDDEN}, {"api_key": "real"}, {"api_key"})
    assert restored == {"api_key": "real"}
    assert mask("s3cret-value") == "s3********ue"


@pytest.mark.django_db
def test_workspace_encryption_round_trip(make_workspace):
    _, tenant = make_workspace()
    tenant.encrypt_public_key = encryption.generate_key_pair(tenant.id)
    tenant.save(update_fields=["encrypt_public_key"])
    token = encryption.encrypt(tenant.id, "sk-secret")
    assert token.startswith(encryption.PREFIX) and "sk-secret" not in token
    assert encryption.decrypt(tenant.id, token) == "sk-secret"


@pytest.mark.django_db
def test_encryption_needs_a_workspace_key(make_workspace):
    _, tenant = make_workspace()
    tenant.encrypt_public_key = None
    tenant.save(update_fields=["encrypt_public_key"])
    with pytest.raises(ApiError) as caught:
        encryption.encrypt(tenant.id, "x")
    assert caught.value.message == f"Tenant with id {tenant.id} has no encrypt_public_key"


def test_length_prefixed_frames():
    frames = _lp([{"data": 1, "error": ""}])
    payload = json.dumps({"data": 1, "error": ""}).encode()
    assert frames[:4] == bytes([0x0F, 0, 0x0A, 0]) and int.from_bytes(frames[4:8], "little") == len(payload)
    assert frames[14:] == payload


def test_inner_errors_are_written_like_flask():
    resp = flask_error(ApiError(400, "invalid_param", "Model a/b is disabled."))
    assert resp.content == b'{"code":"invalid_param","message":"Model a\\/b is disabled.","status":400}\n'


def test_llm_chunks_drop_daemon_only_fields():
    chunk = {
        "delta": {
            "index": 0,
            "finish_reason": None,
            "usage": {"total_tokens": 3},
            "message": {"content": "x", "name": "", "opaque_body": None, "role": "assistant", "tool_call_id": "", "tool_calls": []},
        },
        "model": "m",
        "prompt_messages": [],
        "system_fingerprint": "",
    }
    streamed = llm_chunk(chunk)
    assert "opaque_body" not in streamed["delta"]["message"] and "tool_call_id" not in streamed["delta"]["message"]
    blocking = llm_result_chunk(chunk)
    assert blocking["delta"]["finish_reason"] == "" and blocking["delta"]["message"]["name"] is None
    assert blocking["system_fingerprint"] is None and blocking["delta"]["usage"]["time_to_first_token"] is None


@pytest.mark.django_db
def test_custom_models_list_their_credentials_and_the_one_in_use(make_workspace):
    from apps.models.models import ProviderModel, ProviderModelCredential

    _, tenant = make_workspace()
    name = "langgenius/openai_api_compatible/openai_api_compatible"
    common = {"tenant_id": tenant.id, "provider_name": name, "model_name": "parity/kiem-tra-web", "model_type": "llm"}
    first = ProviderModelCredential.objects.create(**common, credential_name="Proxy thử", encrypted_config="{}")
    second = ProviderModelCredential.objects.create(**common, credential_name="Proxy dự phòng", encrypted_config="{}")
    ProviderModel.objects.create(**common, credential_id=second.id, is_valid=True)
    ProviderModelCredential.objects.create(**{**common, "model_name": "other"}, credential_name="x", encrypted_config="{}")
    assert P.custom_models(tenant.id, name) == [
        {
            "model": "parity/kiem-tra-web",
            "model_type": "llm",
            "current_credential_id": str(second.id),
            "current_credential_name": "Proxy dự phòng",
            "available_model_credentials": [
                {"credential_id": str(second.id), "credential_name": "Proxy dự phòng"},
                {"credential_id": str(first.id), "credential_name": "Proxy thử"},
            ],
        }
    ]


def test_model_deletes_take_their_target_from_the_body_or_the_query():
    from django.test import RequestFactory

    from apps.models.views import ModelRef, _body_or_query

    rf = RequestFactory()
    by_query = rf.delete("/x?model=parity/kiem-tra-web&model_type=llm")
    by_body = rf.delete("/x", data=json.dumps({"model": "m", "model_type": "rerank"}), content_type="application/json")
    assert _body_or_query(by_query, ModelRef).model == "parity/kiem-tra-web"
    assert _body_or_query(by_body, ModelRef).model_type.value == "rerank"
    with pytest.raises(ApiError):
        _body_or_query(rf.delete("/x"), ModelRef)


@pytest.mark.django_db
def test_a_custom_model_uses_the_credential_its_settings_name(make_workspace):
    from types import SimpleNamespace

    from apps.models.models import ProviderModel, ProviderModelCredential
    from apps.models.views import _use_model_credential

    _, tenant = make_workspace()
    entry = SimpleNamespace(name="langgenius/openai_api_compatible/openai_api_compatible")
    common = {"tenant_id": tenant.id, "provider_name": entry.name, "model_name": "parity/kiem-tra-web", "model_type": "llm"}
    first = ProviderModelCredential.objects.create(**common, credential_name="Proxy thử", encrypted_config="{}")
    second = ProviderModelCredential.objects.create(**common, credential_name="Proxy dự phòng", encrypted_config="{}")
    ProviderModel.objects.create(**common, credential_id=first.id, is_valid=True)
    _use_model_credential(tenant.id, entry, "parity/kiem-tra-web", "llm", str(second.id))
    assert ProviderModel.objects.get(**common).credential_id == second.id
    with pytest.raises(ApiError):
        _use_model_credential(tenant.id, entry, "parity/kiem-tra-web", "rerank", str(second.id))


def test_a_model_credential_keeps_only_the_shown_fields_that_have_a_value():
    schema = {
        "credential_form_schemas": [
            {"variable": "api_key", "type": "secret-input"},
            {"variable": "endpoint_model_name", "type": "text-input"},
            {"variable": "context_size", "type": "text-input", "show_on": [{"variable": "__model_type", "value": "llm"}]},
            {"variable": "context_size", "type": "text-input", "show_on": [{"variable": "__model_type", "value": "rerank"}]},
            {"variable": "voices", "type": "text-input", "show_on": [{"variable": "__model_type", "value": "tts"}]},
            {"variable": "vision_support", "type": "select", "show_on": [{"variable": "__model_type", "value": "text-embedding"}]},
            {"variable": "format", "type": "select", "show_on": [{"variable": "vision_support", "value": "support"}]},
        ]
    }
    sent = {
        "api_key": "k",
        "endpoint_model_name": "",
        "context_size": "4096",
        "voices": "alloy",
        "vision_support": "support",
        "format": "chat",
        "__model_name": "parity/kiem-tra-web",
        "__model_type": "llm",
        "extra": {"x": 1},
    }
    assert P.shown_values(schema, sent, "llm") == {"api_key": "k", "context_size": "4096", "extra": {"x": 1}}


def test_built_in_tools_are_listed_by_tag_and_search_text():
    from apps.plugins.views import _builtin_matches, builtin_tool_providers

    listed = builtin_tool_providers(None)
    names = lambda tags, text: sorted(b["name"] for b in listed if _builtin_matches(b, tags, text))  # noqa: E731
    assert names(["utilities"], "") == ["audio", "time"]
    assert names(["utilities"], "time") == ["time"]
    assert names([], "") == ["audio", "code", "time", "webscraper"]
