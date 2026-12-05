"""The skill assistant (Skill Builder): a chat model edits a skill's draft from a request [Hợp đồng: event names and
order measured on Dify 1.20.0, flow ze; stages and fields from the console's Skill Builder, web-skills].

Events: `skill_assistant_progress` (reading_draft, generating_plan), `skill_assistant_reasoning_chunk` (what the
model thought, when it says), `skill_assistant_name_suggestion`, `message` (the reply), `skill_assistant_suggestions`
(at most three), `skill_assistant_progress` (applying_changes, updating_editor), `skill_detail_updated` (the skill
with its files, and the operations applied), `message_end`; without a model an `error` event
`default_model_not_configured` follows the first two.

The model is the one the request names, else the workspace's default chat model. It answers one JSON object
`{reply, suggested_name, suggested_display_name, suggestions, operations[]}`. The server applies the operations
(`upsert_text`, `mkdir`, `delete`, on SKILL.md and under scripts/, references/, assets/) as far as the skill's stage
allows: a new skill is written a part at a time (scenario: the description; workflow: the instructions; resources:
the files beside them; finalize: the name), a published or hand-named skill takes any of them. The prompt is
HCC-BE's own wording.
"""

import json
import re
import uuid

from django.http import StreamingHttpResponse

from apps.agent_apps.schemas import SkillDraftFileOperationPayload
from core.errors import ApiError
from core.http import live_stream, sse_text

from . import service
from .models import Skill

SYSTEM = (
    "You are the Skill Authoring assistant of a workspace. A skill is a folder an agent reuses: SKILL.md (YAML front "
    "matter with name, description and metadata, then the instructions) and files under scripts/, references/ and "
    "assets/. Read the draft and the request, then answer with exactly one JSON object:\n"
    '{"reply": "<one or two sentences for the user>", "suggested_name": "<lowercase-hyphenated name>", '
    '"suggested_display_name": "<a short title>", "suggestions": ["<up to three next requests>"], '
    '"operations": [{"operation": "upsert_text" | "mkdir" | "delete", "path": "<path>", "mime_type": "text/markdown", '
    '"content": "<the whole new content>"}]}\n'
    "List only the files to add, change or remove. Write in the user's language. The current stage is {stage}: "
    "{stage_hint}"
)
STAGE_HINTS = {
    "scenario": "settle what the skill handles; its description matters most now.",
    "workflow": "write the steps the agent follows in the body of SKILL.md.",
    "resources": "add the reference files, scripts or assets the steps need.",
    "finalize": "settle the skill's name.",
    "existing_skill": "the skill exists already; change what the user asks.",
}
USER = "<skill_draft>\n{files}\n</skill_draft>\n<open_file>{target}</open_file>\n\n{message}"
RESOURCE_DIRS = ("scripts/", "references/", "assets/")
THINK = re.compile(r"<think>(.*?)</think>", re.S)


def stage_of(skill: Skill) -> str:
    """Where the writing of a skill stands, read from its draft."""
    if skill.latest_published_version_id or skill.name_manually_edited:
        return "existing_skill"
    if skill.description in ("", service.DEFAULT_DESCRIPTION):
        return "scenario"
    rows = service.draft_files(skill)
    skill_md = next((r for r in rows if r.path == "SKILL.md" and r.kind == "file"), None)
    _, body = service.front_matter(service.file_bytes(skill_md).decode("utf-8", "replace") if skill_md else "")
    if not any(line.strip() and not line.lstrip().startswith("#") for line in body.splitlines()):
        return "workflow"
    if not any(r.kind == "file" and r.path.startswith(RESOURCE_DIRS) for r in rows):
        return "resources"
    return "finalize"


def _allowed(path: str) -> bool:
    return path == "SKILL.md" or (path.startswith(RESOURCE_DIRS) and ".." not in path.split("/"))


def _current_skill_md(skill: Skill) -> str:
    row = next((r for r in service.draft_files(skill) if r.path == "SKILL.md" and r.kind == "file"), None)
    return service.file_bytes(row).decode("utf-8", "replace") if row else ""


def apply(skill: Skill, stage: str, plan: dict) -> list[dict]:
    """Apply what the stage allows of the model's plan to the draft; the operations applied come back."""
    applied: list[dict] = []
    for change in plan.get("operations") or []:
        if not isinstance(change, dict):
            continue
        op, path = change.get("operation"), str(change.get("path") or "").strip("/")
        if not path or not _allowed(path):
            continue
        content = change.get("content") if isinstance(change.get("content"), str) else None
        if path == "SKILL.md":
            if op != "upsert_text" or content is None:
                continue
            fields, body = service.front_matter(content)
            current = _current_skill_md(skill)
            if stage == "scenario":
                if not isinstance(fields.get("description"), str):
                    continue
                content = service.with_fields(current, description=fields["description"])
            elif stage == "workflow":
                head = service.FRONT_MATTER.match(current)
                content = (current[: head.end()] if head else "") + body
            elif stage != "existing_skill":
                continue
            service.put_text(skill, path, content)
        elif stage not in ("resources", "existing_skill"):
            continue
        elif op == "upsert_text" and content is not None:
            service.put_text(skill, path, content)
        elif op in ("mkdir", "delete"):
            try:
                service.apply_operation(skill, SkillDraftFileOperationPayload(operation=op, path=path))
            except ApiError:  # nothing there to remove
                continue
        else:
            continue
        applied.append({"operation": op, "path": path})
    if stage in ("scenario", "finalize") and not skill.name_manually_edited:
        display = plan.get("suggested_display_name")
        if isinstance(display, str) and display.strip():
            skill.display_name = display.strip()[:255]
            service.follow_display_name(skill)
    return applied


def _model(ctx, payload) -> tuple[str, str, dict] | None:
    from apps.apps_runtime.naming import default_llm

    given = (payload.model.model_settings if payload.model else None) or {}
    settings = {k: v for k, v in given.items() if isinstance(v, (int, float, str, bool))}
    if payload.model is not None:
        return payload.model.provider, payload.model.model, settings or {"temperature": 0.7}
    row = default_llm(ctx.tenant.id)
    return (row.provider_name, row.model_name, {"temperature": 0.7}) if row is not None else None


def _events(ctx, skill: Skill, payload):
    message_id = str(uuid.uuid4())
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "reading_draft"}
    files = {
        row.path: service.file_bytes(row).decode("utf-8", "replace")
        for row in service.draft_files(skill)
        if row.kind == "file" and row.storage == "text"
    }
    stage = stage_of(skill)
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "generating_plan"}
    model = _model(ctx, payload)
    if model is None:
        yield {
            "event": "error",
            "id": message_id,
            "code": "default_model_not_configured",
            "status": 400,
            "message": "the workspace has no default reasoning model configured",
        }
        return
    listing = "\n\n".join(f"--- {path} ---\n{text}" for path, text in sorted(files.items()))
    text = USER.format(files=listing, target=payload.target_path or "SKILL.md", message=payload.message)
    history = [(h.role, h.content) for h in payload.history]
    thought, plan = _ask(ctx.tenant.id, model, SYSTEM.replace("{stage}", stage).replace("{stage_hint}", STAGE_HINTS[stage]), history, text)
    if thought:
        yield {"event": "skill_assistant_reasoning_chunk", "id": message_id, "chunk": thought}
    name, display = plan.get("suggested_name"), plan.get("suggested_display_name")
    if isinstance(name, str) or isinstance(display, str):
        yield {
            "event": "skill_assistant_name_suggestion",
            "id": message_id,
            "suggested_name": name if isinstance(name, str) else None,
            "suggested_display_name": display if isinstance(display, str) else None,
        }
    yield {"event": "message", "id": message_id, "answer": str(plan.get("reply") or plan.get("answer") or "")}
    suggestions = [s for s in plan.get("suggestions") or [] if isinstance(s, str)][:3]
    yield {"event": "skill_assistant_suggestions", "id": message_id, "suggestions": suggestions}
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "applying_changes"}
    operations = apply(skill, stage, plan)
    service.touch(skill, ctx.account.id)
    yield {"event": "skill_assistant_progress", "id": message_id, "stage": "updating_editor"}
    yield {"event": "skill_detail_updated", "id": message_id, "detail": service.skill_dict(skill, file_ids=False), "operations": operations}
    yield {"event": "message_end", "id": message_id}


def _ask(tenant_id, model: tuple[str, str, dict], system: str, history: list[tuple[str, str]], text: str) -> tuple[str, dict]:
    """(what the model thought, its JSON answer), streamed from the chosen model; a failed call answers nothing."""
    from graphon.model_runtime.entities.message_entities import (
        AssistantPromptMessage,
        PromptMessage,
        SystemPromptMessage,
        UserPromptMessage,
    )

    from apps.workflows.runtime.llm import DaemonLLM

    provider, name, parameters = model
    messages: list[PromptMessage] = [SystemPromptMessage(content=system)]
    for role, content in history:
        messages.append(UserPromptMessage(content=content) if role == "user" else AssistantPromptMessage(content=content))
    messages.append(UserPromptMessage(content=text))
    parts = []
    try:
        llm = DaemonLLM(tenant_id=str(tenant_id), app_id=None, user_id=None, provider=provider, model=name, parameters=parameters)
        for chunk in llm.invoke_llm(prompt_messages=messages, model_parameters=llm.parameters, tools=None, stop=None, stream=True):
            content = chunk.delta.message.content if chunk.delta and chunk.delta.message else ""
            parts.append(content if isinstance(content, str) else "".join(getattr(p, "data", "") for p in content or []))
    except Exception:  # noqa: BLE001 - a failed model call leaves the draft as it is
        return "", {}
    answer = "".join(parts)
    thought = "\n".join(m.strip() for m in THINK.findall(answer))
    match = re.search(r"\{.*\}", THINK.sub("", answer), re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    return thought, data if isinstance(data, dict) else {}


def respond(ctx, skill, payload) -> StreamingHttpResponse:
    def body():
        for event in _events(ctx, skill, payload):
            yield sse_text(event)

    resp = StreamingHttpResponse(live_stream(body()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
