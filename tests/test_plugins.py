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
