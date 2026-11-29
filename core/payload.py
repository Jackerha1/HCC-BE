"""Request payload parsing and validation with pydantic.

Dify reports a bad payload in one of three ways depending on the route, and clients see the exact
text, so each route picks its style:
  "fields"  422 {"code": "unprocessable_entity", "message": "[{\"type\", \"loc\", \"msg\"}, ...]"}
  "pydantic" 400 {"code": "invalid_param", "message": str(ValidationError)}
  "typed"   422 {"error": {"type": "validation_error", "message": "Validation error for parameter '<part>'", ...}}
"""

import json
from typing import Annotated, Any

from pydantic import BaseModel, ValidationError

from .errors import ApiError, TypedError

# A union member that only accepts None. Written as Annotated so pydantic keeps a real union
# (errors then carry the member tag, e.g. loc ["name", "none"]) instead of a nullable field.
NoneValue = Annotated[None, "none"]


def json_body(request) -> Any:
    if not request.body:
        return {}
    try:
        return json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return {}


def query_dict(request) -> dict:
    return {key: request.GET.get(key) for key in request.GET.keys()}


def field_errors(exc: ValidationError) -> str:
    return json.dumps([{"type": e["type"], "loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()])


def validate[M: BaseModel](model: type[M], data: Any, style: str = "fields", part: str = "payload") -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        if style == "fields":
            raise ApiError(422, "unprocessable_entity", field_errors(exc)) from exc
        if style == "pydantic":
            raise ApiError(400, "invalid_param", str(exc)) from exc
        if style == "typed":
            message = f"Validation error for parameter '{part}'"
            raise TypedError(422, "validation_error", message, details=message) from exc
        raise


def body[M: BaseModel](request, model: type[M], style: str = "fields") -> M:
    return validate(model, json_body(request), style=style, part="payload")


def query[M: BaseModel](request, model: type[M], style: str = "fields") -> M:
    return validate(model, query_dict(request), style=style, part="query")
