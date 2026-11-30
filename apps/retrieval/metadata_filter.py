"""Manual metadata filtering [Hợp đồng: metadata_filtering_conditions {logical_operator, conditions:
[{name, comparison_operator, value}]}] on the values documents keep in doc_metadata (custom fields and,
when enabled, the built-in ones)."""

from datetime import datetime

from apps.datasets.models import Dataset, Document


def _as_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_time(value):
    number = _as_number(value)
    if number is not None:
        return number
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def matches(values: dict, condition: dict) -> bool:
    name, operator, expected = condition.get("name"), condition.get("comparison_operator"), condition.get("value")
    actual = values.get(name)
    if operator == "empty":
        return actual in (None, "", [])
    if operator == "not empty":
        return actual not in (None, "", [])
    if actual is None:
        return operator in ("not contains", "is not", "not in", "≠", "!=")
    text = str(actual)
    if operator == "contains":
        return str(expected) in text
    if operator == "not contains":
        return str(expected) not in text
    if operator == "start with":
        return text.startswith(str(expected))
    if operator == "end with":
        return text.endswith(str(expected))
    if operator in ("is", "="):
        number = _as_number(actual)
        return text == str(expected) or (number is not None and number == _as_number(expected))
    if operator in ("is not", "≠", "!="):
        number = _as_number(actual)
        return not (text == str(expected) or (number is not None and number == _as_number(expected)))
    if operator == "in":
        return text in [str(v) for v in (expected if isinstance(expected, list) else str(expected).split(","))]
    if operator == "not in":
        return text not in [str(v) for v in (expected if isinstance(expected, list) else str(expected).split(","))]
    if operator in (">", "<", "≥", "≤", ">=", "<="):
        a, b = _as_number(actual), _as_number(expected)
        if a is None or b is None:
            return False
        return {">": a > b, "<": a < b, "≥": a >= b, ">=": a >= b, "≤": a <= b, "<=": a <= b}[operator]
    if operator in ("before", "after"):
        a, b = _as_time(actual), _as_time(expected)
        if a is None or b is None:
            return False
        return a < b if operator == "before" else a > b
    return False


def document_ids(dataset: Dataset, conditions: dict) -> list[str]:
    items = conditions.get("conditions") or []
    if not items:
        return [str(i) for i in Document.objects.filter(dataset_id=dataset.id).values_list("id", flat=True)]
    use_or = (conditions.get("logical_operator") or "and") == "or"
    out = []
    for document in Document.objects.filter(dataset_id=dataset.id):
        values = document.doc_metadata or {}
        results = [matches(values, c) for c in items]
        if any(results) if use_or else all(results):
            out.append(str(document.id))
    return out
