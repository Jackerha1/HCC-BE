"""Web apps installed in the workspace, run from the console: the list (search, order) and the spoken answers and voice
input that go through the workspace's default TTS and speech-to-text models (the plugin daemon is faked here)."""

import binascii
from decimal import Decimal

import pytest

from apps.models import providers as P

BASE = "/console/api/installed-apps"
TTS_ON = {"enabled": True, "voice": "alloy", "language": "vi-VN"}


@pytest.fixture(autouse=True)
def _no_model_providers(monkeypatch):
    """No plugin daemon runs in the tests: new apps start without a model."""
    monkeypatch.setattr("apps.models.views.models_by_type", lambda tenant_id, model_type: [])


@pytest.fixture
def daemon(monkeypatch):
    """A fake model plugin: speech is the hex of the text spoken, a transcript is a fixed question."""
    calls = []
    entry = P.Entry(plugin_id="langgenius/openai_api_compatible", plugin_unique_identifier="u", short="openai_api_compatible",
                    declaration={})

    def stream(tenant_id, path, payload, **kwargs):
        calls.append((path, payload["data"]))
        data = payload["data"]
        if path.endswith("tts/invoke"):
            yield {"result": binascii.hexlify(f"{data['voice']}:{data['content_text']}".encode()).decode(), "mime_type": "audio/mpeg"}
        elif path.endswith("tts/model/voices"):
            yield {"voices": [{"name": "Nova", "value": "nova"}]}
        else:
            yield {"result": "Hạng A1 là gì?"}

    monkeypatch.setattr("apps.apps_runtime.audio.P.find", lambda tenant_id, name: entry)
    monkeypatch.setattr("apps.apps_runtime.audio.runtime.credentials_for", lambda *a: {"api_key": "k"})
    monkeypatch.setattr("apps.apps_runtime.audio.daemon.stream", stream)
    monkeypatch.setattr("apps.plugins.inner.plugin_user", lambda tenant_id, user_id: user_id or "default")
    return calls


def _defaults(tenant, *types):
    from apps.models.models import TenantDefaultModel

    for model_type in types:
        TenantDefaultModel.objects.create(tenant_id=tenant.id, provider_name="langgenius/openai_api_compatible/openai_api_compatible",
                                          model_name=f"parity/{model_type}", model_type=model_type)


def _app(console, name, mode="chat", **features):
    app_id = console.post("/console/api/apps", {"name": name, "mode": mode, "icon_type": "emoji", "icon": "🤖"}).json()["id"]
    config = {"model": {"provider": "p", "name": "m", "mode": "chat", "completion_params": {}}, "pre_prompt": "", **features}
    assert console.post(f"/console/api/apps/{app_id}/model-config", config).status_code == 200
    listed = console.get(BASE, limit=20).json()["installed_apps"]
    return app_id, next(row["id"] for row in listed if row["app"]["id"] == app_id)


def _message(app_id, account, answer):
    from apps.applications.models import Conversation, Message

    row = Conversation.objects.create(app_id=app_id, mode="chat", name="c", inputs={}, status="normal", from_source="console",
                                      from_account_id=account.id, invoke_from="explore", dialogue_count=1)
    return Message.objects.create(app_id=app_id, conversation_id=row.id, inputs={}, query="q", message=[], answer=answer,
                                  message_unit_price=Decimal(0), answer_unit_price=Decimal(0), currency="USD",
                                  from_source="console", from_account_id=account.id, invoke_from="explore")


@pytest.mark.django_db
def test_list_searches_names_and_puts_pinned_apps_first(console, make_workspace):
    account, _tenant = make_workspace()
    console.login(account.email)
    _app(console, "Hỏi đáp GPLX")
    _, notice = _app(console, "Soạn thông báo", mode="completion")
    _app(console, "Tra cứu hồ sơ")
    assert [a["app"]["name"] for a in console.get(BASE, limit=20, name="gplx").json()["installed_apps"]] == ["Hỏi đáp GPLX"]
    assert console.get(BASE, limit=20, name="zzz").json()["installed_apps"] == []
    assert console.patch(f"{BASE}/{notice}", {"is_pinned": True}).json()["result"] == "success"
    listed = console.get(BASE, limit=20).json()["installed_apps"]
    assert listed[0]["id"] == notice and listed[0]["is_pinned"] is True
    assert [a["id"] for a in listed[1:]] == sorted(a["id"] for a in listed[1:])  # never used: by id
    assert len(console.get(BASE, limit=2).json()["installed_apps"]) == 2
    assert console.get(f"{BASE}/{notice}").json()["is_pinned"] is True


@pytest.mark.django_db
def test_text_to_audio_reads_the_stored_answer_with_the_app_voice(console, make_workspace, daemon):
    account, tenant = make_workspace()
    console.login(account.email)
    app_id, installed = _app(console, "Hỏi đáp GPLX", text_to_speech=TTS_ON)
    message = _message(app_id, account, "Hồ sơ gồm đơn và ảnh.")
    assert console.post(f"{BASE}/{installed}/text-to-audio", {"message_id": str(message.id)}).json()["code"] == "provider_not_initialize"
    _defaults(tenant, "tts")
    spoken = console.post(f"{BASE}/{installed}/text-to-audio", {"message_id": str(message.id), "text": "khác", "streaming": True})
    assert spoken.status_code == 200 and spoken["Content-Type"] == "audio/mpeg"
    assert spoken.content == "alloy:Hồ sơ gồm đơn và ảnh.".encode()  # the stored answer, the app's voice
    asked = console.post(f"{BASE}/{installed}/text-to-audio", {"text": "Xin chào", "voice": "echo", "streaming": False})
    assert asked.content == "echo:Xin chào".encode()
    empty = _message(app_id, account, "")
    assert console.post(f"{BASE}/{installed}/text-to-audio", {"message_id": str(empty.id)}).json() is None
    assert daemon[0][1]["model"] == "parity/tts" and daemon[0][1]["model_type"] == "tts"

    quiet_id, quiet = _app(console, "Không đọc", text_to_speech={"enabled": False})
    refused = console.post(f"{BASE}/{quiet}/text-to-audio", {"text": "x"})
    assert refused.status_code == 400 and refused.json()["message"] == "TTS is not enabled"


@pytest.mark.django_db
def test_text_to_audio_falls_back_to_the_model_voice(console, make_workspace, daemon):
    account, tenant = make_workspace()
    console.login(account.email)
    _defaults(tenant, "tts")
    _, installed = _app(console, "Hỏi đáp", text_to_speech={"enabled": True})
    assert console.post(f"{BASE}/{installed}/text-to-audio", {"text": "Chào"}).content == "nova:Chào".encode()


@pytest.mark.django_db
def test_audio_to_text_hears_an_allowed_recording(console, make_workspace, daemon):
    account, tenant = make_workspace()
    console.login(account.email)
    _, installed = _app(console, "Hỏi đáp GPLX", speech_to_text={"enabled": True})
    path = f"{BASE}/{installed}/audio-to-text"
    assert console.upload(path, "temp.mp3", b"ID3", "audio/mp3").json()["code"] == "provider_not_initialize"
    _defaults(tenant, "speech2text")
    heard = console.upload(path, "temp.mp3", b"ID3audio", "audio/mp3")
    assert heard.status_code == 200 and heard.json() == {"text": "Hạng A1 là gì?"}
    assert daemon[-1][1]["file"] == binascii.hexlify(b"ID3audio").decode()
    refused = console.upload(path, "notes.txt", b"x", "text/plain")
    assert refused.status_code == 415 and refused.json()["code"] == "unsupported_audio_type"
    missing = console.client.post(path, {}, **console._headers())
    assert missing.status_code == 400 and missing.json()["code"] == "no_audio_uploaded"

    _, deaf = _app(console, "Không nghe", speech_to_text={"enabled": False})
    off = console.upload(f"{BASE}/{deaf}/audio-to-text", "temp.mp3", b"ID3", "audio/mp3")
    assert off.status_code == 400 and off.json()["code"] == "speech_to_text_disabled"
