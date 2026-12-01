"""Conversations and messages as the console, the Service API and the web app show them [Hợp đồng:
field names of Dify 1.20.0, flows t, u, v, x].

Measured on Dify 1.20.0:
- a message's `message` is its prompt ([{role, text, files}]); `metadata` is the saved usage block
  (with time_to_first_token/time_to_generate) plus annotation_reply and retriever_resources
- the console's conversation lists show the conversation's model config: the debugger's request
  config (completion_params without "stop") or the app config it ran with
- the Service API and web app list conversations newest-updated first and messages oldest first
"""

import json
import uuid

from core.timefmt import epoch

from .models import App, AppModelConfig, Conversation, EndUser, Message, MessageAgentThought, MessageFeedback


def _json(text, default=None):
    if text in (None, ""):
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def citations(message: Message) -> list[dict]:
    """The stored knowledge citations of a message, as message lists show them. Dify 1.20.0 builds them
    from the message's metadata: each gets a new random id and message_id (not the message's) on every
    read, and no created_at (flow c, /v1/messages)."""
    from .models import DatasetRetrieverResource

    out = []
    for row in DatasetRetrieverResource.objects.filter(message_id=message.id).order_by("position"):
        out.append({"id": str(uuid.uuid4()), "message_id": str(uuid.uuid4()), "position": row.position, "dataset_id": str(row.dataset_id),
                    "dataset_name": row.dataset_name, "document_id": str(row.document_id) if row.document_id else None,
                    "document_name": row.document_name, "data_source_type": row.data_source_type,
                    "segment_id": str(row.segment_id) if row.segment_id else None, "score": row.score, "hit_count": row.hit_count,
                    "word_count": row.word_count, "segment_position": row.segment_position, "index_node_hash": row.index_node_hash,
                    "content": row.content, "created_at": None, "retriever_from": row.retriever_from, "page": None,
                    "doc_metadata": None, "files": None, "summary": None, "title": None, "document_asset_id": None,
                    "document_revision": None, "document_version": None, "knowledge_fs_citation": None})
    return out


def usage_metadata(message: Message) -> dict:
    """The metadata a finished message keeps; a message whose answer was never finished has none ({})."""
    if message.message_metadata is None:
        return {}
    meta = _json(message.message_metadata, {}) or {}
    return {"annotation_reply": meta.get("annotation_reply"), "retriever_resources": meta.get("retriever_resources") or [],
            "usage": meta.get("usage") or {}, "reasoning": meta.get("reasoning") or {}}


def conversation_config(conversation: Conversation) -> dict:
    """The model config a conversation ran with."""
    override = _json(conversation.override_model_configs)
    if isinstance(override, dict) and override:
        return override
    config = AppModelConfig.objects.filter(id=conversation.app_model_config_id).first() if conversation.app_model_config_id else None
    if config is None:
        return {}
    from .fields import model_config_dict

    return model_config_dict(config) or {}


def feedback_stats(conversation: Conversation, source: str) -> dict:
    rows = MessageFeedback.objects.filter(conversation_id=conversation.id, from_source=source)
    return {"like": rows.filter(rating="like").count(), "dislike": rows.filter(rating="dislike").count()}


def feedback_list(message: Message) -> list[dict]:
    from apps.accounts.models import Account

    out = []
    for row in MessageFeedback.objects.filter(message_id=message.id).order_by("created_at"):
        account = Account.objects.filter(id=row.from_account_id).first() if row.from_account_id else None
        out.append({"rating": row.rating, "content": row.content, "from_source": row.from_source,
                    "from_end_user_id": str(row.from_end_user_id) if row.from_end_user_id else None,
                    "from_account": {"id": str(account.id), "name": account.name, "email": account.email} if account else None})
    return out


def agent_thoughts(message: Message) -> list[dict]:
    rows = MessageAgentThought.objects.filter(message_id=message.id).order_by("position")
    return [{"id": str(t.id), "chain_id": str(t.message_chain_id) if t.message_chain_id else None, "message_id": str(t.message_id),
             "position": t.position, "thought": t.thought or "", "answer": t.answer or "", "tool": t.tool or "",
             "tool_labels": _json(t.tool_labels_str, {}) or {}, "tool_input": t.tool_input or "", "created_at": epoch(t.created_at),
             "observation": t.observation or "", "files": _json(t.message_files, []) or []} for t in rows]


def console_message(message: Message, *, extra_contents: bool = True) -> dict:
    from apps.annotations.views import message_annotation, message_hit

    meta = usage_metadata(message)
    out = {
        "id": str(message.id), "conversation_id": str(message.conversation_id), "inputs": message.inputs or {}, "query": message.query,
        "message": message.message if message.message is not None else [], "message_tokens": message.message_tokens,
           "answer": message.answer,
        "answer_tokens": message.answer_tokens, "provider_response_latency": message.provider_response_latency,
        "from_source": message.from_source, "from_end_user_id": str(message.from_end_user_id) if message.from_end_user_id else None,
        "from_account_id": str(message.from_account_id) if message.from_account_id else None, "feedbacks": feedback_list(message),
        "workflow_run_id": str(message.workflow_run_id) if message.workflow_run_id else None, "annotation": message_annotation(message),
        "annotation_hit_history": message_hit(message), "created_at": epoch(message.created_at), "agent_thoughts": agent_thoughts(message),
        "message_files": [], "metadata": meta, "status": message.status, "error": message.error,
        "parent_message_id": str(message.parent_message_id) if message.parent_message_id else None,
        "retriever_resources": citations(message),
    }
    if extra_contents:
        out["extra_contents"] = []
    return out


def _account_name(account_id) -> str | None:
    from apps.accounts.models import Account

    account = Account.objects.filter(id=account_id).first() if account_id else None
    return account.name if account else None


def _session(end_user_id) -> str | None:
    user = EndUser.objects.filter(id=end_user_id).first() if end_user_id else None
    return user.session_id if user else None


def list_config(conversation: Conversation) -> dict:
    config = conversation_config(conversation)
    return {"model": config.get("model"), "pre_prompt": config.get("pre_prompt")}


def detail_config(conversation: Conversation) -> dict:
    config = conversation_config(conversation)
    out = {key: config.get(key) for key in ("opening_statement", "suggested_questions", "model", "user_input_form", "pre_prompt",
                                            "agent_mode")}
    out["opening_statement"] = out["opening_statement"] or None  # an empty opening statement shows as null (flow t)
    return out


def console_chat_row(conversation: Conversation) -> dict:
    from apps.annotations.views import conversation_annotated

    first = Message.objects.filter(conversation_id=conversation.id).order_by("created_at").first()
    return {
        "id": str(conversation.id), "status": conversation.status, "from_source": conversation.from_source,
        "from_end_user_id": str(conversation.from_end_user_id) if conversation.from_end_user_id else None,
        "from_end_user_session_id": _session(conversation.from_end_user_id),
        "from_account_id": str(conversation.from_account_id) if conversation.from_account_id else None,
        "from_account_name": _account_name(conversation.from_account_id), "name": conversation.name,
        "summary": conversation.summary or (first.query if first else ""), "read_at": epoch(conversation.read_at),
        "created_at": epoch(conversation.created_at), "updated_at": epoch(conversation.updated_at),
        "annotated": conversation_annotated(conversation), "model_config": list_config(conversation),
        "message_count": Message.objects.filter(conversation_id=conversation.id).count(),
        "user_feedback_stats": feedback_stats(conversation, "user"), "admin_feedback_stats": feedback_stats(conversation, "admin"),
        "status_count": status_count(conversation),
    }


def status_count(conversation: Conversation) -> dict | None:
    """How the workflow runs of a chatflow conversation ended (null for apps without a workflow)."""
    if conversation.mode != "advanced-chat":
        return None
    from apps.workflows.models import WorkflowRun

    run_ids = Message.objects.filter(conversation_id=conversation.id).exclude(workflow_run_id=None).values_list("workflow_run_id",
                                                                                                                flat=True)
    statuses = list(WorkflowRun.objects.filter(id__in=list(run_ids)).values_list("status", flat=True))
    return {"success": statuses.count("succeeded"), "failed": statuses.count("failed") + statuses.count("stopped"),
            "partial_success": statuses.count("partial-succeeded"), "paused": statuses.count("paused")}


def console_chat_detail(conversation: Conversation) -> dict:
    from apps.annotations.views import conversation_annotated

    return {
        "id": str(conversation.id), "status": conversation.status, "from_source": conversation.from_source,
        "from_end_user_id": str(conversation.from_end_user_id) if conversation.from_end_user_id else None,
        "from_account_id": str(conversation.from_account_id) if conversation.from_account_id else None,
        "created_at": epoch(conversation.created_at), "updated_at": epoch(conversation.updated_at),
        "annotated": conversation_annotated(conversation), "introduction": conversation.introduction,
        "model_config": detail_config(conversation), "message_count": Message.objects.filter(conversation_id=conversation.id).count(),
        "user_feedback_stats": feedback_stats(conversation, "user"), "admin_feedback_stats": feedback_stats(conversation, "admin"),
    }


def console_completion_row(conversation: Conversation) -> dict:
    from apps.annotations.views import message_annotation

    first = Message.objects.filter(conversation_id=conversation.id).order_by("created_at").first()
    prompt = ""
    if first is not None and first.message:
        prompt = "".join(part.get("text", "") for part in first.message if isinstance(part, dict))
    return {
        "id": str(conversation.id), "status": conversation.status, "from_source": conversation.from_source,
        "from_end_user_id": str(conversation.from_end_user_id) if conversation.from_end_user_id else None,
        "from_end_user_session_id": _session(conversation.from_end_user_id),
        "from_account_id": str(conversation.from_account_id) if conversation.from_account_id else None,
        "from_account_name": _account_name(conversation.from_account_id), "read_at": epoch(conversation.read_at),
        "created_at": epoch(conversation.created_at), "updated_at": epoch(conversation.updated_at),
        "annotation": message_annotation(first) if first else None, "model_config": list_config(conversation),
        "user_feedback_stats": feedback_stats(conversation, "user"), "admin_feedback_stats": feedback_stats(conversation, "admin"),
        "message": {"inputs": first.inputs if first else {}, "query": first.query if first else "", "message": prompt,
                    "answer": first.answer if first else ""},
    }


def console_completion_detail(conversation: Conversation) -> dict:
    first = Message.objects.filter(conversation_id=conversation.id).order_by("created_at").first()
    return {
        "id": str(conversation.id), "status": conversation.status, "from_source": conversation.from_source,
        "from_end_user_id": str(conversation.from_end_user_id) if conversation.from_end_user_id else None,
        "from_account_id": str(conversation.from_account_id) if conversation.from_account_id else None,
        "created_at": epoch(conversation.created_at), "model_config": detail_config(conversation),
        "message": console_message(first, extra_contents=False) if first else None,
    }


# ------------------------------------------------------------------------------------- end users


def simple_conversation(conversation: Conversation) -> dict:
    return {"id": str(conversation.id), "name": conversation.name, "inputs": conversation.inputs or {}, "status": conversation.status,
            "introduction": conversation.introduction, "created_at": epoch(conversation.created_at),
            "updated_at": epoch(conversation.updated_at)}


def user_feedback(message: Message, source: str = "user") -> dict | None:
    row = MessageFeedback.objects.filter(message_id=message.id, from_source=source).first()
    return {"rating": row.rating} if row else None


def end_user_message(message: Message) -> dict:
    meta = usage_metadata(message)
    return {
        "id": str(message.id), "conversation_id": str(message.conversation_id),
        "parent_message_id": str(message.parent_message_id) if message.parent_message_id else None, "inputs": message.inputs or {},
        "query": message.query, "answer": message.answer, "message_files": [], "feedback": user_feedback(message),
        "retriever_resources": meta["retriever_resources"], "created_at": epoch(message.created_at),
            "agent_thoughts": agent_thoughts(message),
        "status": message.status, "error": message.error,
    }


def app_of(message: Message) -> App | None:
    return App.objects.filter(id=message.app_id).first()
