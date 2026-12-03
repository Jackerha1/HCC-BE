"""Conversation names and follow-up question suggestions written by the workspace's default model.

Dify 1.20.0 words these prompts itself; HCC-BE uses prompts of its own (Dify's texts are not copied), so
only the shape of the result is the contract: a short name, a list of up to three questions.
Without a default LLM (the parity workspaces), the name stays the one given at creation and the
suggestions are an empty list, as in Dify.
"""

import json
import threading

NAME_PROMPT = (
    "Đặt một tiêu đề ngắn (tối đa 12 từ) cho cuộc trò chuyện bắt đầu bằng câu hỏi dưới đây, "
    "cùng ngôn ngữ với câu hỏi. Chỉ trả lời tiêu đề, không thêm dấu ngoặc.\n\nCâu hỏi: {query}"
)
SUGGEST_PROMPT = (
    "Dựa vào đoạn hội thoại dưới đây, gợi ý đúng ba câu hỏi tiếp theo mà người dùng có thể hỏi, "
    "mỗi câu dưới 20 từ, cùng ngôn ngữ với người dùng. Trả lời bằng một mảng JSON gồm ba chuỗi.\n\n{history}"
)


def default_llm(tenant_id):
    from apps.models.models import TenantDefaultModel

    return TenantDefaultModel.objects.filter(tenant_id=tenant_id, model_type="llm").first()


def _ask(tenant_id, text: str, max_tokens: int = 256) -> str | None:
    from graphon.model_runtime.entities.message_entities import UserPromptMessage

    from apps.workflows.runtime.llm import DaemonLLM

    row = default_llm(tenant_id)
    if row is None:
        return None
    try:
        llm = DaemonLLM(tenant_id=str(tenant_id), app_id=None, user_id=None, provider=row.provider_name, model=row.model_name,
                        parameters={"temperature": 0.0, "max_tokens": max_tokens})
        result = llm.invoke_llm(prompt_messages=[UserPromptMessage(content=text)], model_parameters=llm.parameters, tools=None,
                                stop=None, stream=False)
    except Exception:  # noqa: BLE001 - a failed suggestion or name is not an error of the run
        return None
    content = result.message.content if result.message else ""
    return content if isinstance(content, str) else "".join(getattr(p, "data", "") for p in content or [])


def generate_name(tenant_id, query: str) -> str | None:
    answer = _ask(tenant_id, NAME_PROMPT.format(query=query), max_tokens=64)
    if not answer:
        return None
    name = answer.strip().strip('"').splitlines()[0].strip()
    return name[:75] or None


def name_conversation(spec, conversation, query: str):
    """Rename a new conversation from its first query in the background, when a default LLM exists."""
    if default_llm(spec.app.tenant_id) is None:
        return

    def work():
        from django.db import connections

        try:
            name = generate_name(spec.app.tenant_id, query)
            if name:
                type(conversation).objects.filter(id=conversation.id).update(name=name)
        finally:
            connections.close_all()

    threading.Thread(target=work, name="conversation-name", daemon=True).start()


def suggested_questions(app, message) -> list[str]:
    from apps.applications.models import Message

    rows = Message.objects.filter(conversation_id=message.conversation_id, created_at__lte=message.created_at).order_by("-created_at")[:3]
    history = "\n".join(f"Người dùng: {m.query}\nTrợ lý: {m.answer}" for m in reversed(list(rows)))
    answer = _ask(app.tenant_id, SUGGEST_PROMPT.format(history=history))
    if not answer:
        return []
    start, end = answer.find("["), answer.rfind("]")
    try:
        items = json.loads(answer[start:end + 1]) if start >= 0 and end > start else []
    except ValueError:
        return []
    return [str(item) for item in items if isinstance(item, str)][:3]
