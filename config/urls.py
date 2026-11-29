"""Every route answers on the same path and methods as Dify 1.20.0 ([Hợp đồng])."""

from django.urls import path, re_path

from apps.accounts import tokens as pat
from apps.accounts import views as accounts
from apps.files import views as files
from apps.system import views as system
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

urlpatterns = [path(f"console/api/{route}", view) for route, view in console] + [
    path("files/<uuid:file_id>/file-preview", m(GET=files.file_preview)),
    path("files/<uuid:file_id>/image-preview", m(GET=files.image_preview)),
    path("files/workspaces/<uuid:workspace_id>/webapp-logo", m(GET=files.webapp_logo)),
    path("health", m(GET=system.health)),
    path("threads", m(GET=system.threads)),
    path("db-pool-stat", m(GET=system.db_pool_stat)),
    re_path(r"^.*$", unknown_route),
]
