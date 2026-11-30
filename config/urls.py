"""Every route answers on the same path and methods as Dify 1.20.0 ([Hợp đồng])."""

from django.urls import path, re_path

from apps.accounts import tokens as pat
from apps.accounts import views as accounts
from apps.applications import views as app_views
from apps.datasets import documents as kdocs
from apps.datasets import external as kext
from apps.datasets import service_api as ksvc
from apps.datasets import views as kviews
from apps.files import views as files
from apps.models import views as models_views
from apps.plugins import endpoints as plugin_endpoints
from apps.plugins import inner as plugin_inner
from apps.plugins import views as plugins
from apps.system import views as system
from apps.workflows import service_api as wf_service
from apps.workflows import views as wf
from apps.workspaces import access_keys as keys
from apps.workspaces import tags
from apps.workspaces import views as workspaces
from core.errors import route_not_found
from core.http import methods as m


def unknown_route(request, *args, **kwargs):
    raise route_not_found()


console = [
    # install state and switches
    ("ping", m(GET=system.ping)),
    ("version", m(GET=system.version)),
    ("app-dsl-version", m(GET=system.app_dsl_version)),
    ("init", m(GET=system.init_status, POST=system.init_validate)),
    ("setup", m(GET=system.setup_status, POST=system.setup)),
    ("system-features", m(GET=system.system_features)),
    ("system-features/license", m(GET=system.license_info)),
    ("features", m(GET=system.features)),
    ("features/vector-space", m(GET=system.vector_space)),
    ("trial-models", m(GET=system.trial_models)),
    ("spec/schema-definitions", m(GET=system.schema_definitions)),
    # sign in and recovery
    ("login", m(POST=accounts.login)),
    ("logout", m(POST=accounts.logout)),
    ("refresh-token", m(POST=accounts.refresh_token)),
    ("email-code-login", m(POST=accounts.email_code_login)),
    ("email-code-login/validity", m(POST=accounts.email_code_login_validity)),
    ("email-register", m(POST=accounts.email_register)),
    ("email-register/send-email", m(POST=accounts.email_register_send)),
    ("email-register/validity", m(POST=accounts.email_register_validity)),
    ("forgot-password", m(POST=accounts.forgot_password)),
    ("forgot-password/validity", m(POST=accounts.forgot_password_validity)),
    ("forgot-password/resets", m(POST=accounts.forgot_password_resets)),
    ("reset-password", m(POST=accounts.forgot_password)),
    ("activate", m(POST=accounts.activate)),
    ("activate/check", m(GET=accounts.activate_check)),
    ("oauth/login/<str:provider>", m(GET=accounts.oauth_login)),
    ("oauth/authorize/<str:provider>", m(GET=accounts.oauth_authorize)),
    # the signed-in account
    ("account/profile", m(GET=accounts.profile_get, PATCH=accounts.profile_patch)),
    ("account/avatar", m(GET=accounts.avatar)),
    ("account/integrates", m(GET=accounts.integrates)),
    ("account/init", m(POST=accounts.account_init)),
    ("account/education", m(GET=accounts.education, POST=accounts.education)),
    ("account/education/verify", m(GET=accounts.education)),
    ("account/education/autocomplete", m(GET=accounts.education)),
    ("account/delete", m(POST=accounts.delete_account)),
    ("account/delete/verify", m(GET=accounts.delete_verify)),
    ("account/delete/feedback", m(POST=accounts.delete_feedback)),
    ("account/change-email", m(POST=accounts.change_email_send)),
    ("account/change-email/check-email-unique", m(POST=accounts.check_email_unique)),
    ("account/change-email/validity", m(POST=accounts.change_email_validity)),
    ("account/change-email/reset", m(POST=accounts.change_email_reset)),
    ("account/password", m(POST=accounts.change_password)),
    ("account/personal-access-tokens", pat.tokens_view),
    ("account/personal-access-tokens/<uuid:token_id>", pat.token_view),
    ("account/personal-access-token-workspaces", m(GET=pat.token_workspaces)),
    ("account/personal-access-token-resources", m(GET=pat.token_resources)),
    # workspaces and members
    ("all-workspaces", m(GET=workspaces.all_workspaces)),
    ("workspaces", m(GET=workspaces.workspace_list)),
    ("workspaces/switch", m(POST=workspaces.switch)),
    ("workspaces/info", m(POST=workspaces.info)),
    ("workspaces/custom-config", m(GET=workspaces.custom_config_get, POST=workspaces.custom_config_post)),
    ("workspaces/custom-config/webapp-logo/upload", m(POST=workspaces.webapp_logo_upload)),
    ("workspaces/current/summary", m(GET=workspaces.summary)),
    ("workspaces/current/permission", m(GET=workspaces.permission)),
    ("workspaces/current/dataset-operators", m(GET=workspaces.dataset_operators)),
    ("workspaces/current/members", m(GET=workspaces.member_list)),
    ("workspaces/current/members/invite-email", m(POST=workspaces.invite)),
    ("workspaces/current/members/owner-transfer-check", m(POST=workspaces.owner_transfer_check)),
    ("workspaces/current/members/send-owner-transfer-confirm-email", m(POST=workspaces.send_owner_transfer_mail)),
    ("workspaces/current/members/<uuid:member_id>", m(DELETE=workspaces.remove_member)),
    ("workspaces/current/members/<uuid:member_id>/update-role", m(PUT=workspaces.update_role)),
    ("workspaces/current/members/<uuid:member_id>/owner-transfer", m(POST=workspaces.owner_transfer)),
    # keys and tokens
    ("apps/<uuid:resource_id>/api-keys", keys.app_keys_view),
    ("apps/<uuid:resource_id>/api-keys/<uuid:api_key_id>", m(DELETE=keys.app_key_delete)),
    ("datasets/<uuid:resource_id>/api-keys", keys.dataset_keys_view),
    ("datasets/<uuid:resource_id>/api-keys/<uuid:api_key_id>", m(DELETE=keys.dataset_key_delete)),
    ("resource-access-tokens", keys.resource_tokens_view),
    ("resource-access-tokens/<uuid:token_id>", m(PATCH=keys.resource_token_update)),
    ("resource-access-tokens/<uuid:token_id>/relations/<uuid:relation_id>", m(DELETE=keys.resource_token_relation_delete)),
    # tags
    ("tags", tags.tags_view),
    ("tags/<uuid:tag_id>", tags.tag_view),
    ("tag-bindings", m(POST=tags.bind)),
    ("tag-bindings/remove", m(POST=tags.unbind)),
    # files
    ("files/upload", files.upload_view),
    ("files/support-type", m(GET=files.support_type)),
    ("files/<uuid:file_id>/preview", m(GET=files.preview)),
    ("remote-files/upload", m(POST=files.remote_upload)),
    ("remote-files/<path:url>", m(GET=files.remote_info)),
]

PLUGIN = "workspaces/current/plugin"
console += [
    (f"{PLUGIN}/list", m(GET=plugins.plugin_list)),
    (f"{PLUGIN}/installed-ids", m(GET=plugins.installed_ids)),
    (f"{PLUGIN}/list/installations/ids", m(POST=plugins.installations_by_ids)),
    (f"{PLUGIN}/list/latest-versions", m(POST=plugins.latest_versions)),
    (f"{PLUGIN}/fetch-manifest", m(GET=plugins.fetch_manifest)),
    (f"{PLUGIN}/readme", m(GET=plugins.readme)),
    (f"{PLUGIN}/icon", m(GET=plugins.icon)),
    (f"{PLUGIN}/asset", m(GET=plugins.asset)),
    (f"{PLUGIN}/permission/fetch", m(GET=plugins.permission_fetch)),
    (f"{PLUGIN}/permission/change", m(POST=plugins.permission_change)),
    (f"{PLUGIN}/debugging-key", m(GET=plugins.debugging_key)),
    (f"{PLUGIN}/auto-upgrade/fetch", m(GET=plugins.auto_upgrade_fetch)),
    (f"{PLUGIN}/auto-upgrade/change", m(POST=plugins.auto_upgrade_change)),
    (f"{PLUGIN}/auto-upgrade/exclude", m(POST=plugins.auto_upgrade_exclude)),
    (f"{PLUGIN}/upload/pkg", m(POST=plugins.upload_pkg)),
    (f"{PLUGIN}/upload/bundle", m(POST=plugins.upload_bundle)),
    (f"{PLUGIN}/upload/github", m(POST=plugins.upload_github)),
    (f"{PLUGIN}/install/pkg", m(POST=plugins.install_pkg)),
    (f"{PLUGIN}/install/github", m(POST=plugins.install_github)),
    (f"{PLUGIN}/upgrade/github", m(POST=plugins.upgrade_github)),
    (f"{PLUGIN}/uninstall", m(POST=plugins.uninstall)),
    (f"{PLUGIN}/tasks", m(GET=plugins.task_list)),
    (f"{PLUGIN}/tasks/delete_all", m(POST=plugins.task_delete_all)),
    (f"{PLUGIN}/tasks/<str:task_id>", m(GET=plugins.task_detail)),
    (f"{PLUGIN}/tasks/<str:task_id>/delete", m(POST=plugins.task_delete)),
    (f"{PLUGIN}/tasks/<str:task_id>/delete/<path:identifier>", m(POST=plugins.task_delete_item)),
    (f"{PLUGIN}/parameters/dynamic-options", m(GET=plugin_endpoints.dynamic_options)),
    (f"{PLUGIN}/parameters/dynamic-options-with-credentials", m(POST=plugin_endpoints.dynamic_options_with_credentials)),
    (f"{PLUGIN}/<str:category>/list", m(GET=plugins.category_list)),
    ("workspaces/current/endpoints", m(POST=plugin_endpoints.endpoint_create)),
    ("workspaces/current/endpoints/create", m(POST=plugin_endpoints.endpoint_create)),
    ("workspaces/current/endpoints/list", m(GET=plugin_endpoints.endpoint_list)),
    ("workspaces/current/endpoints/list/plugin", m(GET=plugin_endpoints.endpoint_list_plugin)),
    ("workspaces/current/endpoints/update", m(POST=plugin_endpoints.endpoint_update)),
    ("workspaces/current/endpoints/delete", m(POST=plugin_endpoints.endpoint_delete)),
    ("workspaces/current/endpoints/enable", m(POST=plugin_endpoints.endpoint_enable)),
    ("workspaces/current/endpoints/disable", m(POST=plugin_endpoints.endpoint_disable)),
    ("workspaces/current/endpoints/<str:id>", m(PATCH=plugin_endpoints.endpoint_patch, DELETE=plugin_endpoints.endpoint_delete_rest)),
]

pi = plugin_inner
INNER = [
    ("invoke/encrypt", pi.invoke_encrypt),
    ("invoke/llm", pi.invoke_llm),
    ("invoke/llm/structured-output", pi.invoke_llm_structured_output),
    ("invoke/parameter-extractor", pi.invoke_parameter_extractor),
    ("invoke/question-classifier", pi.invoke_question_classifier),
    ("invoke/text-embedding", pi.invoke_text_embedding),
    ("invoke/multimodal-embedding", pi.invoke_multimodal_embedding),
    ("invoke/rerank", pi.invoke_rerank),
    ("invoke/tts", pi.invoke_tts),
    ("invoke/speech2text", pi.invoke_speech2text),
    ("invoke/moderation", pi.invoke_moderation),
    ("invoke/summary", pi.invoke_summary),
    ("invoke/tool", pi.invoke_tool),
    ("invoke/app", pi.invoke_app),
    ("fetch/app/info", pi.fetch_app_info),
    ("upload/file/request", pi.upload_file_request),
]

MP = "workspaces/current/model-providers"
PROV = f"{MP}/<path:provider>"
mv = models_views
console += [
    (MP, m(GET=mv.provider_list)),
    (f"{MP}/summary", m(GET=mv.provider_summary)),
    (f"{MP}/credits", m(GET=mv.credits)),
    # most specific suffixes first: <path:provider> would also swallow "x/models"
    (f"{PROV}/models/load-balancing-configs/<str:config_id>/credentials-validate", m(POST=mv.lb_credentials_validate)),
    (f"{PROV}/models/load-balancing-configs/credentials-validate", m(POST=mv.lb_credentials_validate)),
    (f"{PROV}/models/credentials/switch", m(POST=mv.model_credentials_switch)),
    (f"{PROV}/models/credentials/validate", m(POST=mv.model_credentials_validate)),
    (f"{PROV}/models/credentials", m(GET=mv.model_credentials_get, POST=mv.model_credentials_create, PUT=mv.model_credentials_update,
                                     DELETE=mv.model_credentials_delete)),
    (f"{PROV}/models/enable", m(PATCH=mv.model_enable)),
    (f"{PROV}/models/disable", m(PATCH=mv.model_disable)),
    (f"{PROV}/models/parameter-rules", m(GET=mv.parameter_rules)),
    (f"{PROV}/models", m(GET=mv.model_list, POST=mv.model_save, DELETE=mv.model_delete)),
    (f"{PROV}/credentials/switch", m(POST=mv.provider_credentials_switch)),
    (f"{PROV}/credentials/validate", m(POST=mv.provider_credentials_validate)),
    (f"{PROV}/credentials", m(GET=mv.provider_credentials_get, POST=mv.provider_credentials_create, PUT=mv.provider_credentials_update,
                              DELETE=mv.provider_credentials_delete)),
    (f"{PROV}/preferred-provider-type", m(POST=mv.preferred_provider_type)),
    (f"{PROV}/checkout-url", m(GET=mv.checkout_url)),
    ("workspaces/<uuid:tenant_id>/model-providers/<path:provider>/<str:icon_type>/<str:lang>", m(GET=mv.provider_icon)),
    ("workspaces/current/default-model", m(GET=mv.default_model_get, POST=mv.default_model_set)),
    ("datasets/api-keys", m(GET=keys.workspace_dataset_keys, POST=keys.workspace_dataset_key_create)),
    ("datasets/api-keys/<uuid:api_key_id>", m(DELETE=keys.workspace_dataset_key_delete)),
    ("workspaces/current/models/model-types/<str:model_type>", m(GET=mv.model_types)),
]

DS = "datasets/<uuid:dataset_id>"
EKA = "datasets/external-knowledge-api"
DOC = f"{DS}/documents/<uuid:document_id>"
SEG = f"{DOC}/segments/<uuid:segment_id>"
kv_, kd = kviews, kdocs
console += [
    ("datasets", m(GET=kv_.dataset_list, POST=kv_.dataset_create)),
    ("datasets/init", m(POST=kv_.dataset_init)),
    ("datasets/indexing-estimate", m(POST=kv_.indexing_estimate)),
    ("datasets/process-rule", m(GET=kv_.process_rule)),
    ("datasets/retrieval-setting", m(GET=kv_.retrieval_setting)),
    ("datasets/retrieval-setting/<str:vector_type>", m(GET=kv_.retrieval_setting)),
    ("datasets/api-base-info", m(GET=kv_.api_base_info)),
    ("datasets/metadata/built-in", m(GET=kv_.built_in_metadata)),
    ("datasets/batch_import_status/<uuid:job_id>", m(GET=kd.batch_import_status)),
    (DS, m(GET=kv_.dataset_get, PATCH=kv_.dataset_update, DELETE=kv_.dataset_delete)),
    (f"{DS}/api-keys/<str:status>", m(POST=kv_.dataset_api_status)),
    (f"{DS}/use-check", m(GET=kv_.dataset_use_check)),
    (f"{DS}/related-apps", m(GET=kv_.dataset_related_apps)),
    (f"{DS}/error-docs", m(GET=kv_.dataset_error_docs)),
    (f"{DS}/auto-disable-logs", m(GET=kv_.dataset_auto_disable_logs)),
    (f"{DS}/indexing-status", m(GET=kv_.dataset_indexing_status)),
    (f"{DS}/permission-part-users", m(GET=kv_.dataset_permission_users)),
    (f"{DS}/queries", m(GET=kv_.dataset_queries)),
    (f"{DS}/retry", m(POST=kv_.dataset_retry)),
    (f"{DS}/metadata", m(GET=kd.metadata_get, POST=kd.metadata_create)),
    (f"{DS}/metadata/built-in/<str:action>", m(POST=kd.metadata_built_in)),
    (f"{DS}/metadata/<uuid:metadata_id>", m(PATCH=kd.metadata_update, DELETE=kd.metadata_delete)),
    (f"{DS}/batch/<str:batch>/indexing-status", m(GET=kd.batch_indexing_status)),
    (f"{DS}/batch/<str:batch>/indexing-estimate", m(GET=kd.batch_indexing_estimate)),
    (f"{DS}/documents", m(GET=kd.document_list, POST=kv_.documents_create, DELETE=kd.documents_delete)),
    (f"{DS}/documents/download-zip", m(POST=kd.documents_download_zip)),
    (f"{DS}/documents/metadata", m(POST=kd.documents_metadata)),
    (f"{DS}/documents/status/<str:action>/batch", m(PATCH=kd.documents_status_batch)),
    (DOC, m(GET=kd.document_get, DELETE=kd.document_delete)),
    (f"{DOC}/rename", m(POST=kd.document_rename)),
    (f"{DOC}/indexing-status", m(GET=kd.document_indexing_status)),
    (f"{DOC}/indexing-estimate", m(GET=kd.document_indexing_estimate)),
    (f"{DOC}/processing/<str:action>", m(PATCH=kd.document_processing)),
    (f"{DOC}/download", m(GET=kd.document_download)),
    (f"{DOC}/summary-status", m(GET=kd.document_summary_status)),
    (f"{DOC}/pipeline-execution-log", m(GET=kd.document_pipeline_log)),
    (f"{DOC}/website-sync", m(GET=kd.document_website_sync)),
    (f"{DOC}/metadata", m(PUT=kd.document_metadata_put)),
    (f"{DOC}/segment", m(POST=kd.segment_create)),
    (f"{DOC}/segment/<str:action>", m(PATCH=kd.segment_status)),
    (f"{DOC}/segments", m(GET=kd.segment_list, DELETE=kd.segments_delete)),
    (f"{DOC}/segments/batch_import", m(POST=kd.segments_batch_import)),
    (SEG, m(PATCH=kd.segment_update, DELETE=kd.segment_delete)),
    (f"{SEG}/child_chunks", m(GET=kd.child_chunk_list, POST=kd.child_chunk_create, PATCH=kd.child_chunks_update)),
    (f"{SEG}/child_chunks/<uuid:child_chunk_id>", m(PATCH=kd.child_chunk_update, DELETE=kd.child_chunk_delete)),
    (f"{DS}/hit-testing", m(POST=kv_.hit_testing)),
    (f"{DS}/external-hit-testing", m(POST=kext.external_hit_testing)),
    (f"{DS}/documents/generate-summary", m(POST=kv_.generate_summary)),
    (f"{DS}/knowledge-fs-upgrades", m(GET=kv_.knowledge_fs_upgrade, POST=kv_.knowledge_fs_upgrade)),
    (f"{DS}/knowledge-fs-upgrades/<str:job_id>", m(GET=kv_.knowledge_fs_upgrade_job, POST=kv_.knowledge_fs_upgrade_job)),
    ("datasets/knowledge-fs-upgrade-jobs", m(GET=kv_.knowledge_fs_upgrade_jobs)),
    ("datasets/external", m(POST=kext.external_dataset_create)),
    ("datasets/external-knowledge-api", m(GET=kext.api_list, POST=kext.api_create)),
    (f"{EKA}/<uuid:external_knowledge_api_id>", m(GET=kext.api_get, PATCH=kext.api_update, DELETE=kext.api_delete)),
    (f"{EKA}/<uuid:external_knowledge_api_id>/use-check", m(GET=kext.api_use_check)),
]

APP = "apps/<uuid:app_id>"
DRAFT = f"{APP}/workflows/draft"
console += [
    ("apps", m(POST=app_views.app_create)),
    (APP, m(GET=app_views.app_get, DELETE=app_views.app_delete)),
    (f"{APP}/model-config", m(POST=app_views.model_config_save)),
    (f"{APP}/convert-to-workflow", m(POST=app_views.convert_to_workflow)),
    (f"{APP}/export", m(GET=wf.app_export)),
    ("apps/imports", m(POST=wf.app_import)),
    ("apps/imports/<str:import_id>/confirm", m(POST=wf.app_import_confirm)),
    ("apps/imports/<uuid:app_id>/check-dependencies", m(GET=wf.app_import_check_dependencies)),
    # draft
    (DRAFT, m(GET=wf.draft_get, POST=wf.draft_sync)),
    (f"{DRAFT}/features", m(POST=wf.draft_features)),
    (f"{DRAFT}/run", m(POST=wf.draft_run)),
    (f"{DRAFT}/nodes/<str:node_id>/run", m(POST=wf.draft_node_run)),
    (f"{DRAFT}/nodes/<str:node_id>/last-run", m(GET=wf.node_last_run)),
    (f"{DRAFT}/nodes/<str:node_id>/variables", m(GET=wf.node_variables, DELETE=wf.node_variables_delete)),
    (f"{DRAFT}/iteration/nodes/<str:node_id>/run", m(POST=wf.iteration_run)),
    (f"{DRAFT}/loop/nodes/<str:node_id>/run", m(POST=wf.loop_run)),
    (f"{DRAFT}/variables", m(GET=wf.draft_variables, DELETE=wf.draft_variables_delete)),
    (f"{DRAFT}/variables/<uuid:variable_id>", m(GET=wf.draft_variable_get, PATCH=wf.draft_variable_patch, DELETE=wf.draft_variable_delete)),
    (f"{DRAFT}/variables/<uuid:variable_id>/reset", m(PUT=wf.draft_variable_reset)),
    (f"{DRAFT}/system-variables", m(GET=wf.system_variables)),
    (f"{DRAFT}/conversation-variables", m(GET=wf.conversation_variables_get, POST=wf.conversation_variables_set)),
    (f"{DRAFT}/environment-variables", m(GET=wf.environment_variables_get, POST=wf.environment_variables_set)),
    (f"{DRAFT}/runs/<uuid:run_id>/node-outputs", m(GET=wf.draft_run_node_outputs)),
    (f"{DRAFT}/runs/<uuid:run_id>/node-outputs/events", m(GET=wf.draft_run_output_events)),
    (f"{DRAFT}/runs/<uuid:run_id>/node-outputs/<str:node_id>", m(GET=wf.draft_run_node_output)),
    (f"{DRAFT}/runs/<uuid:run_id>/node-outputs/<str:node_id>/<str:output_name>/preview", m(GET=wf.draft_run_output_preview)),
    (f"{APP}/workflows/published/runs/<uuid:run_id>/node-outputs", m(GET=wf.published_run_node_outputs)),
    (f"{APP}/workflows/published/runs/<uuid:run_id>/node-outputs/events", m(GET=wf.published_run_output_events)),
    (f"{APP}/workflows/published/runs/<uuid:run_id>/node-outputs/<str:node_id>", m(GET=wf.published_run_node_output)),
    (f"{APP}/workflows/published/runs/<uuid:run_id>/node-outputs/<str:node_id>/<str:output_name>/preview",
     m(GET=wf.published_run_output_preview)),
    (f"{APP}/workflows/default-workflow-block-configs", m(GET=wf.block_configs)),
    (f"{APP}/workflows/default-workflow-block-configs/<str:block_type>", m(GET=wf.block_config)),
    (f"{DRAFT}/human-input/nodes/<str:node_id>/form/preview", m(POST=wf.human_input_preview)),
    (f"{DRAFT}/human-input/nodes/<str:node_id>/form/run", m(POST=wf.human_input_run)),
    (f"{DRAFT}/human-input/nodes/<str:node_id>/delivery-test", m(POST=wf.human_input_delivery_test)),
    (f"{APP}/advanced-chat/workflows/draft/human-input/nodes/<str:node_id>/form/preview", m(POST=wf.chat_human_input_preview)),
    (f"{APP}/advanced-chat/workflows/draft/human-input/nodes/<str:node_id>/form/run", m(POST=wf.chat_human_input_run)),
    (f"{DRAFT}/trigger/run", m(POST=wf.trigger_run)),
    (f"{DRAFT}/trigger/run-all", m(POST=wf.trigger_run_all)),
    (f"{DRAFT}/nodes/<str:node_id>/trigger/run", m(POST=wf.node_trigger_run)),
    (f"{APP}/workflows/publish/evaluation", m(POST=wf.enterprise_only)),
    (f"{APP}/workflows/convert-type", m(POST=wf.enterprise_only)),
    ("apps/workflows/online-users", m(POST=wf.online_users)),
    ("workflow/<uuid:run_id>/pause-details", m(GET=wf.pause_details)),
    (f"{APP}/workflow-app-logs", m(GET=wf.workflow_app_logs)),
    (f"{APP}/workflow/statistics/daily-conversations", m(GET=wf.statistics_daily_conversations)),
    (f"{APP}/workflow/statistics/daily-terminals", m(GET=wf.statistics_daily_terminals)),
    (f"{APP}/workflow/statistics/token-costs", m(GET=wf.statistics_token_costs)),
    (f"{APP}/workflow/statistics/average-app-interactions", m(GET=wf.statistics_average_interactions)),
    # chatflow debugger
    (f"{APP}/advanced-chat/workflows/draft/run", m(POST=wf.chat_draft_run)),
    (f"{APP}/advanced-chat/workflows/draft/iteration/nodes/<str:node_id>/run", m(POST=wf.chat_iteration_run)),
    (f"{APP}/advanced-chat/workflows/draft/loop/nodes/<str:node_id>/run", m(POST=wf.chat_loop_run)),
    (f"{APP}/advanced-chat/workflow-runs", m(GET=wf.chat_workflow_runs)),
    (f"{APP}/advanced-chat/workflow-runs/count", m(GET=wf.chat_workflow_run_count)),
    # versions
    (f"{APP}/workflows/publish", m(GET=wf.publish_get, POST=wf.publish_post)),
    (f"{APP}/workflows", m(GET=wf.versions)),
    (f"{APP}/workflows/<uuid:workflow_id>", m(PATCH=wf.version_patch, DELETE=wf.version_delete)),
    (f"{APP}/workflows/<uuid:workflow_id>/restore", m(POST=wf.version_restore)),
    # runs
    (f"{APP}/workflow-runs", m(GET=wf.workflow_runs)),
    (f"{APP}/workflow-runs/count", m(GET=wf.workflow_run_count)),
    (f"{APP}/workflow-runs/<uuid:run_id>", m(GET=wf.workflow_run_detail)),
    (f"{APP}/workflow-runs/<uuid:run_id>/node-executions", m(GET=wf.workflow_run_node_executions)),
    (f"{APP}/workflow-runs/<uuid:run_id>/node-executions/<str:node_execution_id>/children", m(GET=wf.workflow_run_children)),
    (f"{APP}/workflow-runs/tasks/<str:task_id>/stop", m(POST=wf.workflow_task_stop)),
]

V1 = "v1/datasets"
VDS = f"{V1}/<uuid:dataset_id>"
VDOC = f"{VDS}/documents/<uuid:document_id>"
VSEG = f"{VDOC}/segments/<uuid:segment_id>"
ks = ksvc
service = [
    (V1, m(GET=ks.dataset_list, POST=ks.dataset_create)),
    (f"{V1}/tags", m(GET=ks.tags, POST=ks.tags, PATCH=ks.tags, DELETE=ks.tags)),
    (f"{V1}/tags/binding", m(POST=ks.tag_binding)),
    (f"{V1}/tags/unbinding", m(POST=ks.tag_unbinding)),
    (VDS, m(GET=ks.dataset_get, PATCH=ks.dataset_update, DELETE=ks.dataset_delete)),
    (f"{VDS}/tags", m(GET=ks.dataset_tags)),
    (f"{VDS}/document/create-by-text", m(POST=ks.create_by_text)),
    (f"{VDS}/document/create_by_text", m(POST=ks.create_by_text)),
    (f"{VDS}/document/create-by-file", m(POST=ks.create_by_file)),
    (f"{VDS}/document/create_by_file", m(POST=ks.create_by_file)),
    (f"{VDS}/documents", m(GET=ks.document_list)),
    (f"{VDS}/documents/download-zip", m(POST=ks.documents_download_zip)),
    (f"{VDS}/documents/metadata", m(POST=ks.documents_metadata)),
    (f"{VDS}/documents/status/<str:action>", m(PATCH=ks.documents_status)),
    (f"{VDS}/documents/<str:batch>/indexing-status", m(GET=ks.batch_status)),
    (VDOC, m(GET=ks.document_get, PATCH=ks.document_update, DELETE=ks.document_delete)),
    (f"{VDOC}/download", m(GET=ks.document_download)),
    (f"{VDOC}/update-by-text", m(POST=ks.update_by_text)),
    (f"{VDOC}/update_by_text", m(POST=ks.update_by_text)),
    (f"{VDOC}/update-by-file", m(POST=ks.update_by_file)),
    (f"{VDOC}/update_by_file", m(POST=ks.update_by_file)),
    (f"{VDOC}/segments", m(GET=ks.segment_list, POST=ks.segment_create)),
    (VSEG, m(GET=ks.segment_get, POST=ks.segment_update, DELETE=ks.segment_delete)),
    (f"{VSEG}/child_chunks", m(GET=ks.child_chunk_list, POST=ks.child_chunk_create)),
    (f"{VSEG}/child_chunks/<uuid:child_chunk_id>", m(PATCH=ks.child_chunk_update, DELETE=ks.child_chunk_delete)),
    (f"{VDS}/hit-testing", m(POST=ks.retrieve)),
    (f"{VDS}/retrieve", m(POST=ks.retrieve)),
    (f"{VDS}/metadata", m(GET=ks.metadata_get, POST=ks.metadata_create)),
    (f"{VDS}/metadata/built-in", m(GET=ks.metadata_built_in_list)),
    (f"{VDS}/metadata/built-in/<str:action>", m(POST=ks.metadata_built_in)),
    (f"{VDS}/metadata/<uuid:metadata_id>", m(PATCH=ks.metadata_update, DELETE=ks.metadata_delete)),
]

urlpatterns = [path(f"console/api/{route}", view) for route, view in console] + [path(r, v) for r, v in service] + [
    path("v1/workspaces/current/models/model-types/<str:model_type>", m(GET=models_views.service_model_types)),
    path("v1/workflows/run", m(POST=wf_service.workflow_run)),
    path("files/upload/for-plugin", m(POST=plugin_endpoints.upload_for_plugin)),
    *[path(f"inner/api/{route}", m(POST=view)) for route, view in INNER],
    path("files/<uuid:file_id>/file-preview", m(GET=files.file_preview)),
    path("files/<uuid:file_id>/image-preview", m(GET=files.image_preview)),
    path("files/workspaces/<uuid:workspace_id>/webapp-logo", m(GET=files.webapp_logo)),
    path("health", m(GET=system.health)),
    path("threads", m(GET=system.threads)),
    path("db-pool-stat", m(GET=system.db_pool_stat)),
    re_path(r"^.*$", unknown_route),
]
