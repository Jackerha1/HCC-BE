"""Error body formats and the mail templates."""

import json

import pytest
from pydantic import BaseModel, ConfigDict

from core.errors import ApiError, TypedError
from core.payload import validate


class Sample(BaseModel):
    model_config = ConfigDict(title="SwitchWorkspacePayload", extra="forbid")
    tenant_id: str


def test_three_error_styles():
    with pytest.raises(ApiError) as fields:
        validate(Sample, {"bogus": 1}, style="fields")
    assert fields.value.status == 422 and json.loads(fields.value.message) == [
        {"type": "missing", "loc": ["tenant_id"], "msg": "Field required"},
        {"type": "extra_forbidden", "loc": ["bogus"], "msg": "Extra inputs are not permitted"},
    ]
    with pytest.raises(ApiError) as text:
        validate(Sample, {}, style="pydantic")
    assert text.value.code == "invalid_param" and text.value.message.startswith("1 validation error for SwitchWorkspacePayload\ntenant_id")
    assert "https://errors.pydantic.dev/2.12/v/missing" in text.value.message
    with pytest.raises(TypedError) as typed:
        validate(Sample, {}, style="typed", part="query")
    assert typed.value.message == "Validation error for parameter 'query'"


def test_mail_templates_render_plain_text():
    from core.mail import render

    subject, body = render("invitation", "vi-VN", {"inviter": "An", "workspace": "Sở's Workspace", "url": "/activate?x", "hours": 72})
    assert subject == "Lời mời tham gia Sở's Workspace" and "/activate?x" in body
    subject, _ = render("invitation", "fr-FR", {"inviter": "An", "workspace": "W", "url": "u", "hours": 72})
    assert subject == "You are invited to W"
