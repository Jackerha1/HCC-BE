"""Keyword moderation of an app's input and output (sensitive_word_avoidance type "keywords").

Config [Hợp đồng]: {"enabled", "type": "keywords", "config": {"keywords": "one\\nper\\nline",
"inputs_config": {"enabled", "preset_response"}, "outputs_config": {"enabled", "preset_response"}}}.
Measured on Dify 1.20.0 (flow t): a keyword in the query or an input answers the input preset at once
(no model call, usage all zero); with output moderation on, the answer is held back and sent whole.
"""


def _keywords(config: dict) -> list[str]:
    return [k for k in (config.get("keywords") or "").splitlines() if k.strip()]


def _hit(text: str, keywords: list[str]) -> bool:
    lowered = (text or "").lower()
    return any(k.lower() in lowered for k in keywords)


def settings(feature: dict | None) -> dict | None:
    """The keyword config when keyword moderation is on, else None."""
    if not feature or not feature.get("enabled") or feature.get("type") != "keywords":
        return None
    return feature.get("config") or {}


def check_input(feature: dict | None, inputs: dict, query: str) -> str | None:
    """The preset answer when the query or an input holds a keyword."""
    config = settings(feature)
    if config is None or not (config.get("inputs_config") or {}).get("enabled"):
        return None
    words = _keywords(config)
    texts = [query or ""] + [str(v) for v in (inputs or {}).values() if isinstance(v, (str, int, float))]
    if any(_hit(text, words) for text in texts):
        return (config.get("inputs_config") or {}).get("preset_response") or ""
    return None


def holds_output(feature: dict | None) -> bool:
    config = settings(feature)
    return config is not None and bool((config.get("outputs_config") or {}).get("enabled"))


def check_output(feature: dict | None, answer: str) -> str | None:
    """The preset answer when the output holds a keyword."""
    config = settings(feature)
    if config is None or not (config.get("outputs_config") or {}).get("enabled"):
        return None
    if _hit(answer, _keywords(config)):
        return (config.get("outputs_config") or {}).get("preset_response") or ""
    return None
