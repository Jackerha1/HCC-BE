"""Apps, their web app (site), model configuration, conversations and messages. Tables, columns,
defaults and index names follow parity/schema/dify-1.20.0.sql."""

from decimal import Decimal

from django.db import models
from django.db.models import F, Q

from core.dbfields import (
    EmptyVarchar,
    NaiveDateTimeField,
    NowFn,
    PlainJSONField,
    PlainNumeric,
    Zero,
    flag,
    index,
    integer,
    stamp,
    unique,
    uuid_pk,
    varchar,
)
from core.timefmt import utcnow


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


class MessageFeedback(models.Model):
    """A like or dislike on a message, from its user ("user") or from the console ("admin")."""

    id = uuid_pk()
    app_id = models.UUIDField()
    conversation_id = models.UUIDField()
    message_id = models.UUIDField()
    rating = varchar()
    content = models.TextField(null=True)
    from_source = varchar()
    from_end_user_id = models.UUIDField(null=True)
    from_account_id = models.UUIDField(null=True)
    created_at = stamp()
    updated_at = stamp()

    class Meta:
        db_table = "message_feedbacks"
        indexes = [index("message_feedback_app_idx", "app_id"),
                   index("message_feedback_conversation_idx", "conversation_id", "from_source", "rating"),
                   index("message_feedback_message_idx", "message_id", "from_source")]


class MessageFile(models.Model):
    id = uuid_pk()
    message_id = models.UUIDField()
    type = varchar()
    transfer_method = varchar()
    url = models.TextField(null=True)
    upload_file_id = models.UUIDField(null=True)
    created_by_role = varchar()
    created_by = models.UUIDField()
    created_at = stamp()
    belongs_to = varchar(null=True)

    class Meta:
        db_table = "message_files"
        indexes = [index("message_file_created_by_idx", "created_by"), index("message_file_message_idx", "message_id"),
                   index("message_file_upload_file_id_idx", "upload_file_id")]


class MessageChain(models.Model):
    id = uuid_pk()
    message_id = models.UUIDField()
    type = varchar()
    input = models.TextField(null=True)
    output = models.TextField(null=True)
    created_at = stamp(precision=6)

    class Meta:
        db_table = "message_chains"
        indexes = [index("message_chain_message_id_idx", "message_id")]


class MessageAgentThought(models.Model):
    """One round of an agent app's answer: the model's thought, the tool it called and what came back."""

    id = uuid_pk()
    message_id = models.UUIDField()
    message_chain_id = models.UUIDField(null=True)
    position = models.IntegerField()
    thought = models.TextField(null=True)
    tool = models.TextField(null=True)
    tool_input = models.TextField(null=True)
    observation = models.TextField(null=True)
    tool_process_data = models.TextField(null=True)
    message = models.TextField(null=True)
    message_token = models.IntegerField(null=True)
    message_unit_price = PlainNumeric(null=True)
    answer = models.TextField(null=True)
    answer_token = models.IntegerField(null=True)
    answer_unit_price = PlainNumeric(null=True)
    tokens = models.IntegerField(null=True)
    total_price = PlainNumeric(null=True)
    currency = models.CharField(max_length=None, null=True)
    latency = models.FloatField(null=True)
    created_by_role = models.CharField(max_length=None)
    created_by = models.UUIDField()
    created_at = stamp(precision=6)
    message_price_unit = models.DecimalField(max_digits=10, decimal_places=7, default=Decimal("0.001"), db_default=Decimal("0.001"))
    answer_price_unit = models.DecimalField(max_digits=10, decimal_places=7, default=Decimal("0.001"), db_default=Decimal("0.001"))
    message_files = models.TextField(null=True)
    tool_labels_str = models.TextField(default="{}", db_default="{}")
    tool_meta_str = models.TextField(default="{}", db_default="{}")

    class Meta:
        db_table = "message_agent_thoughts"
        indexes = [index("message_agent_thought_message_chain_id_idx", "message_chain_id"),
                   index("message_agent_thought_message_id_idx", "message_id")]


class DatasetRetrieverResource(models.Model):
    """A knowledge chunk an answer cites (retriever_resources of message_end)."""

    id = uuid_pk()
    message_id = models.UUIDField()
    position = models.IntegerField()
    dataset_id = models.UUIDField()
    dataset_name = models.TextField()
    document_id = models.UUIDField(null=True)
    document_name = models.TextField()
    data_source_type = models.TextField(null=True)
    segment_id = models.UUIDField(null=True)
    score = models.FloatField(null=True)
    content = models.TextField()
    hit_count = models.IntegerField(null=True)
    word_count = models.IntegerField(null=True)
    segment_position = models.IntegerField(null=True)
    index_node_hash = models.TextField(null=True)
    retriever_from = models.TextField()
    created_by = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "dataset_retriever_resources"
        indexes = [index("dataset_retriever_resource_message_id_idx", "message_id")]


class PinnedConversation(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    conversation_id = models.UUIDField()
    created_by = models.UUIDField()
    created_at = stamp()
    created_by_role = varchar(default="end_user")

    class Meta:
        db_table = "pinned_conversations"
        indexes = [index("pinned_conversation_conversation_idx", "app_id", "conversation_id", "created_by_role", "created_by")]


class SavedMessage(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    message_id = models.UUIDField()
    created_by = models.UUIDField()
    created_at = stamp()
    created_by_role = varchar(default="end_user")

    class Meta:
        db_table = "saved_messages"
        indexes = [index("saved_message_message_id_idx", "message_id"),
                   index("saved_message_message_idx", "app_id", "message_id", "created_by_role", "created_by")]


class AppStar(models.Model):
    """An app a console account starred (Dify 1.20 "starred" apps)."""

    id = models.UUIDField(primary_key=True)
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    account_id = models.UUIDField()
    created_at = stamp(precision=6)

    class Meta:
        db_table = "app_stars"
        indexes = [index("app_star_app_idx", "app_id"), index("app_star_tenant_account_idx", "tenant_id", "account_id")]
        constraints = [unique("app_star_tenant_account_app_unique", "tenant_id", "account_id", "app_id")]


class TraceAppConfig(models.Model):
    id = uuid_pk()
    app_id = models.UUIDField()
    tracing_provider = varchar(null=True)
    tracing_config = PlainJSONField(null=True)
    created_at = NaiveDateTimeField(default=utcnow, db_default=NowFn())
    updated_at = NaiveDateTimeField(default=utcnow, db_default=NowFn())
    is_active = flag(True)

    class Meta:
        db_table = "trace_app_config"
        indexes = [index("trace_app_config_app_id_idx", "app_id")]
        # Dify has a unique index, not a constraint; naming the default opclasses makes Django create an index
        constraints = [models.UniqueConstraint(fields=["app_id", "tracing_provider"], name="trace_app_config_app_provider_uq",
                                               opclasses=["uuid_ops", "text_ops"])]


class InstalledApp(models.Model):
    """An app as the workspace's Explore page lists it; every app gets one when it is created and loses it
    when it is removed (yf: one row per new app, none after the removal job)."""

    id = uuid_pk()
    tenant_id = models.UUIDField()
    app_id = models.UUIDField()
    app_owner_tenant_id = models.UUIDField()
    position = models.IntegerField()
    is_pinned = flag(False)
    last_used_at = NaiveDateTimeField(null=True)
    created_at = stamp()

    class Meta:
        db_table = "installed_apps"
        indexes = [index("installed_app_app_id_idx", "app_id"), index("installed_app_tenant_id_idx", "tenant_id")]
        constraints = [unique("unique_tenant_app", "tenant_id", "app_id")]
