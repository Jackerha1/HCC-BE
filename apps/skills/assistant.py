"""The skill assistant: the workspace's default chat model edits a skill's draft from a request [Hợp đồng: event
names and order measured on Dify 1.20.0, flow ze].

Events: `skill_assistant_progress` (reading_draft, generating_plan), `message` (the answer),
`skill_assistant_suggestions`, `skill_assistant_progress` (applying_changes, updating_editor), `skill_detail_updated`
(the skill with its files), `message_end`; without a default chat model an `error` event
`default_model_not_configured` follows the first two. The prompt is HCC-BE's own wording (Dify's is not copied); the
answer, suggestions and edits are compared by shape.
"""

import json
import re
import uuid

from django.http import StreamingHttpResponse

from core.http import live_stream, sse_text

from . import service

SYSTEM = (
    "Bạn giúp người dùng viết và sửa các tệp bản nháp của một skill dùng lại được: một thư mục có SKILL.md (phần đầu YAML gồm "
    "name, description) và các tệp tham khảo. Đọc bản nháp và yêu cầu, rồi trả lời bằng đúng một đối tượng JSON:\n"
    '{"answer": "<một câu cho người dùng biết sẽ sửa gì>", "suggestions": ["<ba việc có thể làm tiếp>"], '
    '"operations": [{"operation": "upsert_text", "path": "<đường dẫn>", "mime_type": "text/markdown", '
    '"content": "<toàn bộ nội dung mới>"}]}\n'
    "Chỉ đưa vào operations những tệp cần thêm hoặc sửa; không cần sửa thì để mảng rỗng. Giữ nguyên phần đầu YAML của SKILL.md. "
    "Viết cùng ngôn ngữ với người dùng."
)
USER = "<skill_draft>\n{files}\n</skill_draft>\n\nYêu cầu của người dùng:\n{message}"


def _events(ctx, skill, payload):
    from apps.apps_runtime.naming import default_llm

    message_id = str(uuid.uuid4())
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "reading_draft"}
    files = {
        row.path: service.file_bytes(row).decode("utf-8", "replace")
        for row in service.draft_files(skill)
        if row.kind == "file" and row.storage == "text"
    }
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "generating_plan"}
    if default_llm(ctx.tenant.id) is None:
        yield {
            "event": "error",
            "id": message_id,
            "code": "default_model_not_configured",
            "status": 400,
            "message": "the workspace has no default reasoning model configured",
        }
        return
    listing = "\n\n".join(f"--- {path} ---\n{text}" for path, text in sorted(files.items()))
    plan = _ask(ctx.tenant.id, USER.replace("{files}", listing).replace("{message}", payload.message))
    yield {"event": "message", "id": message_id, "answer": plan.get("answer") or ""}
    yield {"event": "skill_assistant_suggestions", "id": message_id, "suggestions": list(plan.get("suggestions") or [])[:3]}
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "applying_changes"}
    operations = []
    for change in plan.get("operations") or []:
        path = str(change.get("path") or "").strip("/")
        if change.get("operation") == "upsert_text" and path and isinstance(change.get("content"), str):
            service.put_text(skill, path, change["content"])
            operations.append({"operation": "upsert_text", "path": path})
    service.touch(skill, ctx.account.id)
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "updating_editor"}
    yield {"event": "skill_detail_updated", "id": message_id, "detail": service.skill_dict(skill, file_ids=False), "operations": operations}
    yield {"event": "message_end", "id": message_id}


def _ask(tenant_id, text: str) -> dict:
    """The default chat model's JSON answer (streamed like Dify's call: a system and a user message, temperature 0.7)."""
    from graphon.model_runtime.entities.message_entities import SystemPromptMessage, UserPromptMessage

    from apps.apps_runtime.naming import default_llm
    from apps.workflows.runtime.llm import DaemonLLM

    row = default_llm(tenant_id)
    parts = []
    try:
        llm = DaemonLLM(
            tenant_id=str(tenant_id),
            app_id=None,
            user_id=None,
            provider=row.provider_name,
            model=row.model_name,
            parameters={"temperature": 0.7},
        )
        for chunk in llm.invoke_llm(
            prompt_messages=[SystemPromptMessage(content=SYSTEM), UserPromptMessage(content=text)],
            model_parameters=llm.parameters,
            tools=None,
            stop=None,
            stream=True,
        ):
            content = chunk.delta.message.content if chunk.delta and chunk.delta.message else ""
            parts.append(content if isinstance(content, str) else "".join(getattr(p, "data", "") for p in content or []))
    except Exception:  # noqa: BLE001 - a failed model call leaves the draft as it is
        return {}
    match = re.search(r"\{.*\}", "".join(parts), re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def respond(ctx, skill, payload) -> StreamingHttpResponse:
    def body():
        for event in _events(ctx, skill, payload):
            yield sse_text(event)

    resp = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
