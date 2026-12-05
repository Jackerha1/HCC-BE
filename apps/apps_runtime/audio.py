"""Text to speech and speech to text for the people using an app, through the workspace's default TTS and speech-to-text
models (their model plugin, by the plugin daemon).

Text to speech reads a stored answer when given its message (the text sent along is then ignored) and speaks with the
voice asked for, else the voice of the app's Text to Speech feature, else the model's first voice. An empty answer has no
audio. Speech to text takes one audio upload of an allowed type, at most AUDIO_SIZE_LIMIT_MB, and answers its text.
"""

import binascii

from django.http import HttpResponse

from apps.models import providers as P
from apps.models import runtime
from apps.plugins import daemon
from apps.plugins.daemon import DaemonError
from core.errors import ApiError
from core.http import ok
from core.ids import lookup_id

AUDIO_TYPES = frozenset(f"audio/{ext}" for ext in ("mp3", "mp4", "mpeg", "mpga", "m4a", "wav", "webm", "amr"))
AUDIO_SIZE_LIMIT_MB = 30


def _features(app) -> dict:
    from apps.service_api.views import app_features

    return app_features(app)


def _default_model(tenant_id: str, model_type: str):
    """The workspace's default model of `model_type` with its credentials; 400 provider_not_initialize when there is none."""
    from apps.models.models import TenantDefaultModel

    row = TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type=model_type).first()
    entry = P.find(tenant_id, row.provider_name) if row else None
    credentials = runtime.credentials_for(tenant_id, entry, row.model_name, model_type) if row and entry else None
    if row is None or entry is None or credentials is None:
        raise ApiError(400, "provider_not_initialize", f"Default model not found for {model_type}")
    return entry, row.model_name, credentials


def _call(tenant_id: str, entry: P.Entry, path: str, user_id: str | None, data: dict) -> list:
    from apps.plugins.inner import plugin_user

    try:
        return list(
            daemon.stream(
                tenant_id,
                f"dispatch/{path}",
                {"user_id": plugin_user(tenant_id, user_id), "data": data},
                plugin_id=entry.plugin_id,
                plugin_unique_identifier=entry.plugin_unique_identifier,
            )
        )
    except DaemonError as exc:
        raise ApiError(400, "completion_request_error", P.plugin_error_text(exc)) from exc


def tts_voices(tenant_id: str, language: str | None = None) -> list[dict]:
    """The voices of the workspace's default TTS model (`name` and `value` each)."""
    entry, model, credentials = _default_model(tenant_id, "tts")
    data = {"provider": entry.short, "model_type": "tts", "model": model, "credentials": credentials, "language": language}
    chunks = _call(tenant_id, entry, "tts/model/voices", None, data)
    last = chunks[-1] if chunks else None
    return list((last or {}).get("voices") or []) if isinstance(last, dict) else []


def text_to_speech(app, *, user_id: str | None, text=None, voice=None, message_id=None, require_enabled: bool = True):
    """The spoken answer as one audio response, or JSON null when there is nothing to read."""
    tenant_id = str(app.tenant_id)
    feature = _features(app).get("text_to_speech") or {}
    if require_enabled and not feature.get("enabled"):
        raise ApiError(400, "invalid_param", "TTS is not enabled")
    entry, model, credentials = _default_model(tenant_id, "tts")
    voice = voice or feature.get("voice")
    if not voice:
        voices = tts_voices(tenant_id, feature.get("language"))
        if not voices:
            raise ApiError(400, "invalid_param", "Sorry, no voice available.")
        voice = voices[0].get("value")
    if message_id:
        from apps.applications.models import Message

        message = Message.objects.filter(id=lookup_id(message_id), app_id=app.id).first()
        text = message.answer if message else ""
    if not text:
        return ok(None)
    data = {
        "provider": entry.short,
        "model_type": "tts",
        "model": model,
        "credentials": credentials,
        "tenant_id": tenant_id,
        "content_text": text,
        "voice": voice,
    }
    chunks = [c for c in _call(tenant_id, entry, "tts/invoke", user_id, data) if isinstance(c, dict)]
    audio = b"".join(binascii.unhexlify(c.get("result") or "") for c in chunks)
    mime = next((c["mime_type"] for c in chunks if c.get("mime_type")), "audio/mpeg")
    return HttpResponse(audio, content_type=mime)


def speech_to_text(app, upload, *, user_id: str | None, require_enabled: bool = True) -> dict:
    """`{"text": ...}` heard in one uploaded recording."""
    if require_enabled and not (_features(app).get("speech_to_text") or {}).get("enabled"):
        raise ApiError(400, "speech_to_text_disabled", "Speech to text is disabled.")
    if upload is None:
        raise ApiError(400, "no_audio_uploaded", "Please upload your audio.")
    if (upload.content_type or "") not in AUDIO_TYPES:
        raise ApiError(415, "unsupported_audio_type", "Audio type not allowed.")
    if upload.size > AUDIO_SIZE_LIMIT_MB * 1024 * 1024:
        raise ApiError(413, "audio_too_large", f"Audio size larger than {AUDIO_SIZE_LIMIT_MB} mb")
    tenant_id = str(app.tenant_id)
    entry, model, credentials = _default_model(tenant_id, "speech2text")
    data = {
        "provider": entry.short,
        "model_type": "speech2text",
        "model": model,
        "credentials": credentials,
        "file": binascii.hexlify(upload.read()).decode(),
    }
    chunks = _call(tenant_id, entry, "speech2text/invoke", user_id, data)
    last = chunks[-1] if chunks else None
    return {"text": str((last or {}).get("result") or "") if isinstance(last, dict) else ""}
