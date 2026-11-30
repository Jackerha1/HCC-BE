"""Apps, their web app (site), model configuration, conversations and messages. Tables, columns,
defaults and index names follow parity/schema/dify-1.20.0.sql."""

from decimal import Decimal

from django.db import models
from django.db.models import F, Q

from core.dbfields import EmptyVarchar, NaiveDateTimeField, PlainJSONField, Zero, flag, index, integer, stamp, uuid_pk, varchar


class App(models.Model):
    id = uuid_pk()
    tenant_id = models.UUIDField()
    name = varchar()
    mode = varchar()
    icon = varchar(null=True)
    icon_background = varchar(null=True)
    app_model_config_id = models.UUIDField(null=True)
    status = varchar(default="normal")
    enable_site = flag()
    enable_api = flag()
    api_rpm = integer(0)
    api_rph = integer(0)
    is_demo = flag(False)
    is_public = flag(False)
    created_at = stamp()
    updated_at = stamp()
    is_universal = flag(False)
    workflow_id = models.UUIDField(null=True)
    description = models.TextField(default="", db_default=EmptyVarchar())
    tracing = models.TextField(null=True)
    max_active_requests = models.IntegerField(null=True)
    icon_type = varchar(null=True)
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    use_icon_as_answer_icon = flag(False)
    maintainer = models.UUIDField(null=True)

    class Meta:
        db_table = "apps"
        indexes = [index("app_tenant_id_idx", "tenant_id"), index("app_tenant_maintainer_idx", "tenant_id", "maintainer")]


class EndUser(models.Model):
    """A user of an app or of the workspace that is not a console account (web app visitors, Service
    API users, and the default user plugin calls run as when they bring none)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField(null=True)
    type = varchar()
    external_user_id = varchar(null=True)
    name = varchar(null=True)
    is_anonymous = flag(True)
    session_id = varchar()
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "end_users"
        indexes = [index("end_user_session_id_idx", "session_id", "type"),
                   index("end_user_tenant_session_id_idx", "tenant_id", "session_id", "type")]


class AppDatasetJoin(models.Model):
    """Which knowledge bases an app uses (written when an app's config or workflow is saved)."""

    id = uuid_pk()
    app_id = models.UUIDField()
    dataset_id = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "app_dataset_joins"
        indexes = [index("app_dataset_join_app_dataset_idx", "dataset_id", "app_id")]


class Site(models.Model):
    """The web app of an app (title, icon, access code)."""

    id = uuid_pk()
    app_id = models.UUIDField()
    title = varchar()
    icon = varchar(null=True)
    icon_background = varchar(null=True)
    description = models.TextField(null=True)
    default_language = varchar()
    copyright = varchar(null=True)
    privacy_policy = varchar(null=True)
    customize_domain = varchar(null=True)
    customize_token_strategy = varchar()
    prompt_public = flag(False)
    status = varchar(default="normal")
    created_at = stamp()
    updated_at = stamp()
    code = varchar(null=True)
    custom_disclaimer = models.TextField()
    show_workflow_steps = flag(True)
    chat_color_theme = varchar(null=True)
    chat_color_theme_inverted = flag(False)
    icon_type = varchar(null=True)
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    use_icon_as_answer_icon = flag(False)
    input_placeholder = varchar(null=True)

    class Meta:
        db_table = "sites"
        indexes = [index("site_app_id_idx", "app_id"), index("site_code_idx", "code", "status")]


class AppModelConfig(models.Model):
    """The model and prompt configuration of a chat/completion app (one row per saved version)."""

    id = uuid_pk()
    app_id = models.UUIDField()
    provider = varchar(null=True)
    model_id = varchar(null=True)
    configs = PlainJSONField(null=True)
    created_at = stamp()
    updated_at = stamp()
    opening_statement = models.TextField(null=True)
    suggested_questions = models.TextField(null=True)
    suggested_questions_after_answer = models.TextField(null=True)
    more_like_this = models.TextField(null=True)
    model = models.TextField(null=True)
    user_input_form = models.TextField(null=True)
    pre_prompt = models.TextField(null=True)
    agent_mode = models.TextField(null=True)
    speech_to_text = models.TextField(null=True)
    sensitive_word_avoidance = models.TextField(null=True)
    retriever_resource = models.TextField(null=True)
    dataset_query_variable = varchar(null=True)
    prompt_type = varchar(default="simple")
    chat_prompt_config = models.TextField(null=True)
    completion_prompt_config = models.TextField(null=True)
    dataset_configs = models.TextField(null=True)
    external_data_tools = models.TextField(null=True)
    file_upload = models.TextField(null=True)
    text_to_speech = models.TextField(null=True)
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)

    class Meta:
        db_table = "app_model_configs"
        indexes = [index("app_app_id_idx", "app_id")]


class Conversation(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    app_model_config_id = models.UUIDField(null=True)
    model_provider = varchar(null=True)
    override_model_configs = models.TextField(null=True)
    model_id = varchar(null=True)
    mode = varchar()
    name = varchar()
    summary = models.TextField(null=True)
    inputs = PlainJSONField()
    introduction = models.TextField(null=True)
    system_instruction = models.TextField(null=True)
    system_instruction_tokens = integer(0)
    status = varchar()
    from_source = varchar()
    from_end_user_id = models.UUIDField(null=True)
    from_account_id = models.UUIDField(null=True)
    read_at = NaiveDateTimeField(null=True)
    read_account_id = models.UUIDField(null=True)
    created_at = stamp()
    updated_at = stamp()
    is_deleted = flag(False)
    invoke_from = varchar(null=True)
    dialogue_count = integer(0)
    agent_workspace_binding_id = models.UUIDField(null=True)

    class Meta:
        db_table = "conversations"
        indexes = [
            models.Index(F("app_id"), F("created_at").desc(), name="conversation_app_created_at_idx", condition=Q(is_deleted__is=False)),
            index("conversation_app_from_user_idx", "app_id", "from_source", "from_end_user_id"),
            models.Index(F("app_id"), F("updated_at").desc(), name="conversation_app_updated_at_idx", condition=Q(is_deleted__is=False)),
            models.Index(
                fields=["is_deleted", "updated_at"], name="conversation_is_deleted_updated_at_idx", condition=Q(is_deleted__is=True)
            ),
        ]


class Message(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    model_provider = varchar(null=True)
    model_id = varchar(null=True)
    override_model_configs = models.TextField(null=True)
    conversation_id = models.UUIDField()
    inputs = PlainJSONField()
    query = models.TextField()
    message = PlainJSONField()
    message_tokens = integer(0)
    message_unit_price = models.DecimalField(max_digits=10, decimal_places=4)
    answer = models.TextField()
    answer_tokens = integer(0)
    answer_unit_price = models.DecimalField(max_digits=10, decimal_places=4)
    provider_response_latency = models.FloatField(default=0, db_default=Zero())
    total_price = models.DecimalField(max_digits=10, decimal_places=7, null=True)
    currency = varchar()
    from_source = varchar()
    from_end_user_id = models.UUIDField(null=True)
    from_account_id = models.UUIDField(null=True)
    created_at = stamp()
    updated_at = stamp()
    agent_based = flag(False)
    message_price_unit = models.DecimalField(max_digits=10, decimal_places=7, default=Decimal("0.001"), db_default=Decimal("0.001"))
    answer_price_unit = models.DecimalField(max_digits=10, decimal_places=7, default=Decimal("0.001"), db_default=Decimal("0.001"))
    workflow_run_id = models.UUIDField(null=True)
    status = varchar(default="normal")
    error = models.TextField(null=True)
    message_metadata = models.TextField(null=True)
    invoke_from = varchar(null=True)
    parent_message_id = models.UUIDField(null=True)
    app_mode = varchar(null=True)

    class Meta:
        db_table = "messages"
        indexes = [
            index("message_account_idx", "app_id", "from_source", "from_account_id"),
            index("message_app_id_idx", "app_id", "created_at"),
            index("message_app_mode_idx", "app_mode"),
            index("message_conversation_id_idx", "conversation_id"),
            index("message_created_at_id_idx", "created_at", "id"),
            index("message_end_user_idx", "app_id", "from_source", "from_end_user_id"),
            index("message_workflow_run_id_idx", "conversation_id", "workflow_run_id"),
        ]
