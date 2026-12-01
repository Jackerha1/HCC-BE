"""Background jobs of apps (Celery; task names are Dify's 1.20.0 ones).

- remove_app_and_related_data_task: after an app is deleted, everything kept for it goes (site,
  configs, keys, conversations and messages with their feedback, files, citations and agent rounds,
  annotations, stars, tracing configs, end users, workflows and their runs)
- delete_conversation_related_data / sweep_deleted_conversations (beat "conversation_cleanup_sweeper",
  every CONVERSATION_CLEANUP_TASK_INTERVAL minutes when ENABLE_CONVERSATION_CLEANUP_TASK): conversations
  deleted through the APIs are only marked; the sweeper removes them with their messages, at most
  CONVERSATION_CLEANUP_BATCH_SIZE per run
- clean_messages (beat when ENABLE_CLEAN_MESSAGES): keeps SANDBOX_EXPIRED_RECORDS_RETENTION_DAYS of
  messages for workspaces on the sandbox plan, which only exists with billing; the community edition
  has no plan, so nothing is removed
- batch_update_api_token_last_used: API keys get last_used_at at once here, so there is nothing to flush
- the RBAC and network-access-group tasks belong to the enterprise edition: they do nothing
"""

import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)


def delete_messages(message_ids: list) -> None:
    from apps.annotations.models import AppAnnotationHitHistory, MessageAnnotation

    from .models import DatasetRetrieverResource, Message, MessageAgentThought, MessageChain, MessageFeedback, MessageFile, SavedMessage

    for model in (MessageFeedback, MessageFile, MessageChain, MessageAgentThought, DatasetRetrieverResource, SavedMessage,
                  AppAnnotationHitHistory):
        model.objects.filter(message_id__in=message_ids).delete()
    MessageAnnotation.objects.filter(message_id__in=message_ids).update(message_id=None, conversation_id=None)
    Message.objects.filter(id__in=message_ids).delete()


@shared_task(name="tasks.delete_conversation_task.delete_conversation_related_data")
def delete_conversation_related_data(conversation_id: str):
    from apps.workflows.models import WorkflowConversationVariable

    from .models import Conversation, Message, PinnedConversation

    with transaction.atomic():
        delete_messages(list(Message.objects.filter(conversation_id=conversation_id).values_list("id", flat=True)))
        PinnedConversation.objects.filter(conversation_id=conversation_id).delete()
        WorkflowConversationVariable.objects.filter(conversation_id=conversation_id).delete()
        Conversation.objects.filter(id=conversation_id).delete()


@shared_task(name="tasks.delete_conversation_task.sweep_deleted_conversations")
def sweep_deleted_conversations() -> int:
    from .models import Conversation

    ids = list(Conversation.objects.filter(is_deleted=True).order_by("updated_at")
               .values_list("id", flat=True)[: settings.CONVERSATION_CLEANUP_BATCH_SIZE])
    for conversation_id in ids:
        delete_conversation_related_data(str(conversation_id))
    return len(ids)


@shared_task(name="tasks.remove_app_and_related_data_task.remove_app_and_related_data_task")
def remove_app_and_related_data_task(tenant_id: str, app_id: str):
    from apps.annotations.models import AppAnnotationHitHistory, AppAnnotationSetting, MessageAnnotation
    from apps.workflows import models as wm
    from apps.workspaces.models import ApiToken

    from .models import AppDatasetJoin, AppModelConfig, AppStar, Conversation, EndUser, Message, PinnedConversation, Site, TraceAppConfig

    delete_messages(list(Message.objects.filter(app_id=app_id).values_list("id", flat=True)))
    for model in (Conversation, PinnedConversation, MessageAnnotation, AppAnnotationHitHistory, AppAnnotationSetting, AppStar,
                  TraceAppConfig, Site, AppModelConfig, AppDatasetJoin, EndUser, wm.Workflow, wm.WorkflowRun, wm.WorkflowNodeExecution,
                  wm.WorkflowAppLog, wm.WorkflowDraftVariable, wm.WorkflowConversationVariable, wm.WorkflowVersionCounter):
        model.objects.filter(app_id=app_id).delete()
    ApiToken.objects.filter(app_id=app_id).delete()


@shared_task(name="tasks.remove_app_and_related_data_task.cleanup_app_network_access_group_binding_task")
def cleanup_app_network_access_group_binding_task(app_id: str, *args, **kwargs):
    return None  # network access groups belong to the enterprise edition


@shared_task(name="tasks.initialize_created_app_rbac_access_task.initialize_created_app_rbac_access_task")
def initialize_created_app_rbac_access_task(*args, **kwargs):
    return None  # app RBAC belongs to the enterprise edition


@shared_task(name="tasks.initialize_created_app_rbac_access_task.sync_joined_workspace_member_rbac_access_task")
def sync_joined_workspace_member_rbac_access_task(*args, **kwargs):
    return None


@shared_task(name="schedule.clean_messages.clean_messages")
def clean_messages() -> int:
    """Removes old messages of workspaces on the sandbox plan. Plans come from the billing service of
    Dify's cloud (BILLING_ENABLED, with the SANDBOX_EXPIRED_RECORDS_* settings); without it no
    workspace is on that plan, so there is nothing to remove."""
    if settings.BILLING_ENABLED:
        raise NotImplementedError("the sandbox plan cleanup needs Dify's billing service, which HCC-BE does not have")
    return 0


@shared_task(name="schedule.update_api_token_last_used_task.batch_update_api_token_last_used")
def batch_update_api_token_last_used() -> int:
    return 0  # last_used_at is written when the key is used
