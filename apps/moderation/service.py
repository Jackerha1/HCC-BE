"""Moderation of an app's input and output (feature sensitive_word_avoidance) [Hợp đồng: Dify 1.20.0 answers, flows t, zw].

Three kinds, one shape: {"enabled", "type", "config": {..., "inputs_config": {"enabled", "preset_response"},
"outputs_config": {"enabled", "preset_response"}}}.

- keywords: a keyword in the query or an input (or in the answer) answers the configured preset.
- api: an API-based extension of the workspace decides, through points app.moderation.input ({app_id, inputs, query})
  and app.moderation.output ({app_id, text}): flagged with action direct_output answers the extension's preset,
  overridden replaces the inputs and query (or the text) and goes on.
- openai_moderation: the moderation model omni-moderation-latest of the workspace's OpenAI plugin judges the input
  (the input values, then the query, one per line) or the answer; flagged answers the configured preset.

An answer is judged in pieces: each MODERATION_BUFFER_SIZE characters of a stream, the rest at its end. A piece an
extension overrides is sent as its new text (an ordinary message event); a flagged piece replaces the whole answer
(message_replace). An extension that cannot be reached or fails ends the answer with moderation_unavailable (503).
"""

from dataclasses import dataclass, field

from core.errors import ApiError

from . import keywords

OPENAI_PROVIDER = "langgenius/openai/openai"
OPENAI_MODEL = "omni-moderation-latest"


class Unavailable(ApiError):
    """An API-based extension that failed to answer a moderation call (zw: its endpoint answering 500)."""

    def __init__(self):
        super().__init__(503, "moderation_unavailable", "This message can\u2019t be processed right now. Please try again later.")


@dataclass
class Hit:
    """A judged piece of an answer: its new text when an extension overrode it, else the preset replacing the answer."""

    text: str
    overridden: bool = False


@dataclass
class Verdict:
    """What the input check decided: `preset` set means answer it at once; otherwise go on with inputs and query."""

    preset: str | None = None
    inputs: dict = field(default_factory=dict)
    query: str = ""


def _feature(feature: dict | None) -> tuple[str, dict] | None:
    if not feature or not feature.get("enabled"):
        return None
    return feature.get("type") or "", feature.get("config") or {}


def _side(config: dict, side: str) -> dict:
    return config.get(f"{side}s_config") or {}


def _ask_extension(tenant_id, config: dict, point: str, params: dict) -> dict:
    from apps.extensions import client

    try:
        return client.call(_extension(tenant_id, config), point, params)
    except client.ExtensionError as exc:
        raise Unavailable() from exc


def _extension(tenant_id, config: dict):
    from apps.extensions.models import APIBasedExtension

    ext_id = config.get("api_based_extension_id")
    row = APIBasedExtension.objects.filter(id=ext_id, tenant_id=tenant_id).first() if ext_id else None
    if row is None:
        raise ValueError("API-based Extension not found. Please check it again.")
    return row


def _openai_flagged(tenant_id, text: str) -> bool:
    from apps.models import providers as P
    from apps.models import runtime
    from apps.plugins import daemon

    entry = P.find(tenant_id, OPENAI_PROVIDER)
    if entry is None:
        raise ValueError("OpenAI provider is not configured.")
    credentials = runtime.credentials_for(tenant_id, entry, OPENAI_MODEL, "moderation") or {}
    data = {"provider": entry.short, "model_type": "moderation", "model": OPENAI_MODEL, "credentials": credentials, "text": text}
    chunks = list(daemon.stream(tenant_id, "dispatch/moderation/invoke", {"data": data}, plugin_id=entry.plugin_id,
                                plugin_unique_identifier=entry.plugin_unique_identifier))
    last = chunks[-1] if chunks else {}
    return bool((last or {}).get("result"))


def holds_output(feature: dict | None) -> bool:
    found = _feature(feature)
    return found is not None and bool(_side(found[1], "output").get("enabled"))


def checks_input(feature: dict | None) -> bool:
    found = _feature(feature)
    return found is not None and bool(_side(found[1], "input").get("enabled"))


def check_input(tenant_id, app_id, feature: dict | None, inputs: dict, query: str) -> Verdict:
    verdict = Verdict(inputs=dict(inputs or {}), query=query or "")
    found = _feature(feature)
    if found is None or not _side(found[1], "input").get("enabled"):
        return verdict
    kind, config = found
    if kind == "keywords":
        verdict.preset = keywords.check_input(feature, inputs, query)
    elif kind == "api":
        answer = _ask_extension(tenant_id, config, "app.moderation.input",
                                {"app_id": str(app_id), "inputs": verdict.inputs, "query": verdict.query})
        if answer.get("flagged"):
            if answer.get("action") == "overridden":
                verdict.inputs = answer.get("inputs") or verdict.inputs
                replaced_query = answer.get("query")
                if replaced_query is not None:
                    verdict.query = replaced_query
            else:
                verdict.preset = answer.get("preset_response") or ""
    elif kind == "openai_moderation":
        text = "\n".join([str(v) for v in verdict.inputs.values() if v is not None] + [verdict.query])
        if _openai_flagged(tenant_id, text):
            verdict.preset = _side(config, "input").get("preset_response") or ""
    return verdict


def check_output(tenant_id, app_id, feature: dict | None, text: str) -> Hit | None:
    """What becomes of this piece of an answer: None when it passes, else a Hit (its overridden text, or the preset
    that replaces the whole answer)."""
    found = _feature(feature)
    if found is None or not _side(found[1], "output").get("enabled"):
        return None
    kind, config = found
    if kind == "keywords":
        preset = keywords.check_output(feature, text)
        return None if preset is None else Hit(preset)
    if kind == "api":
        answer = _ask_extension(tenant_id, config, "app.moderation.output", {"app_id": str(app_id), "text": text})
        if not answer.get("flagged"):
            return None
        if answer.get("action") == "overridden":
            replaced = answer.get("text")
            return Hit(replaced if replaced is not None else text, overridden=True)
        return Hit(answer.get("preset_response") or "")
    if kind == "openai_moderation" and _openai_flagged(tenant_id, text):
        return Hit(_side(config, "output").get("preset_response") or "")
    return None


def check_saved(feature: dict | None) -> None:
    """The checks a saved moderation config passes (zw: a missing side config answers "<side>s_config must be a dict";
    an extension id that is no UUID fails the save)."""
    import uuid

    from core.errors import ApiError, internal_error

    found = _feature(feature)
    if found is None:
        return
    kind, config = found
    if kind not in ("keywords", "api", "openai_moderation"):
        raise ApiError(400, "invalid_param", f"Extension {kind} not found")
    for side in ("inputs_config", "outputs_config"):
        if not isinstance(config.get(side), dict):
            raise ApiError(400, "invalid_param", f"{side} must be a dict")
    if kind == "api":
        try:
            uuid.UUID(str(config.get("api_based_extension_id")))
        except ValueError as exc:
            raise internal_error() from exc
