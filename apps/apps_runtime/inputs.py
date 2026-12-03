"""Inputs of an app configured without a workflow: checked against its user_input_form [Hợp đồng:
form item types text-input, paragraph, select, number, checkbox, file, file-list; messages
"<variable> is required in input form", "... must be a string" ...] and converted for the prompt."""

from core.errors import ApiError


class InputError(ApiError):
    def __init__(self, message: str):
        super().__init__(400, "invalid_param", message)


def form_items(user_input_form: list | None) -> list[tuple[str, dict]]:
    out = []
    for item in user_input_form or []:
        if isinstance(item, dict) and item:
            kind, spec = next(iter(item.items()))
            if isinstance(spec, dict):
                out.append((kind, spec))
    return out


def validate(user_input_form: list | None, inputs: dict | None) -> dict:
    """The inputs a run uses: every form variable, checked; values not in the form are dropped."""
    inputs = inputs or {}
    values: dict = {}
    for kind, spec in form_items(user_input_form):
        name = spec.get("variable")
        # an external data tool's variable is the tool's to fill, not the user's (zw: with the tool off it stays
        # unfilled, and the prompt shows it as `{ngoai}`)
        if not name or kind == "external_data_tool":
            continue
        value = inputs.get(name)
        if value in (None, "") and kind != "checkbox":
            if spec.get("required"):
                raise InputError(f"{name} is required in input form")
            values[name] = spec.get("default") if spec.get("default") not in (None, "") else ""
            continue
        if kind in ("text-input", "paragraph", "select"):
            if not isinstance(value, str):
                raise InputError(f"{name} in input form must be a string")
            if kind == "select" and spec.get("options") and value not in spec["options"]:
                raise InputError(f"{name} in input form must be one of the following: {spec['options']}")
            if spec.get("max_length") and len(value) > int(spec["max_length"]):
                raise InputError(f"{name} in input form must be less than {spec['max_length']} characters")
        elif kind == "number":
            if isinstance(value, str):
                try:
                    value = float(value) if "." in value else int(value)
                except ValueError as exc:
                    raise InputError(f"{name} in input form must be a valid number") from exc
            elif not isinstance(value, (int, float)) or isinstance(value, bool):
                raise InputError(f"{name} in input form must be a valid number")
        elif kind == "checkbox":
            value = bool(value)
        values[name] = value
    return values


def render(template: str | None, inputs: dict, prompt: bool = False) -> str:
    """{{variable}} placeholders of a simple prompt or opening statement filled from the inputs.

    A placeholder of a simple prompt that no input fills is sent as `{variable}` (one pair of braces), as Dify 1.20.0
    sends it to the model (flow zw: a prompt naming `{{ngoai}}`, a variable the app does not declare, reached the model
    as `{ngoai}`); elsewhere it stays as written."""
    import re

    def fill(match):
        name = match.group(1)
        if name in inputs and inputs[name] is not None:
            return str(inputs[name])
        return "{" + name + "}" if prompt else match.group(0)

    return re.sub(r"\{\{([a-zA-Z_][a-zA-Z0-9_]{0,29})\}\}", fill, template or "")
