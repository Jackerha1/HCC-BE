"""Django settings. Every value comes from an environment variable with the name and default the
self-hosted Dify 1.20.0 deployment uses, so an existing Dify `.env` drives this backend unchanged.

Reading order: process environment, then the file named by HCC_ENV_FILE (default: `.env` next to
manage.py). Development uses `local-dev.vars` (git-ignored), made from `.env.example`.
"""

import json
import os
from pathlib import Path
from typing import overload

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(os.environ.get("HCC_ENV_FILE") or BASE_DIR / ".env", override=False)


@overload
def env_str(name: str, default: str = "") -> str: ...
@overload
def env_str(name: str, default: None) -> str | None: ...
def env_str(name: str, default: str | None = "") -> str | None:
    value = os.environ.get(name)
    return default if value is None else value


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@overload
def env_int(name: str, default: int) -> int: ...
@overload
def env_int(name: str, default: None) -> int | None: ...
def env_int(name: str, default: int | None) -> int | None:
    value = os.environ.get(name)
    return default if value in (None, "") else int(value)


@overload
def env_float(name: str, default: float) -> float: ...
@overload
def env_float(name: str, default: None) -> float | None: ...
def env_float(name: str, default: float | None) -> float | None:
    value = os.environ.get(name)
    return default if value in (None, "") else float(value)


# --------------------------------------------------------------------------- deployment
APP_VERSION = "1.20.0"  # the Dify release whose API contract this backend answers with
APP_DSL_VERSION = "0.7.0"
APPLICATION_NAME = env_str("APPLICATION_NAME", "langgenius/dify")
COMMIT_SHA = env_str("COMMIT_SHA", "")
DEBUG = env_bool("DEBUG", False)
DEPLOY_ENV = env_str("DEPLOY_ENV", "PRODUCTION")
DEPLOYMENT_EDITION = env_str("DEPLOYMENT_EDITION", "COMMUNITY")
EDITION = env_str("EDITION", "SELF_HOSTED")
INIT_PASSWORD = env_str("INIT_PASSWORD", "")
CHECK_UPDATE_URL = env_str("CHECK_UPDATE_URL", "https://updates.dify.ai")
ENABLE_REQUEST_LOGGING = env_bool("ENABLE_REQUEST_LOGGING", False)
HUMAN_INPUT_IM_EVENT_TRANSPORT_MODE = env_str("HUMAN_INPUT_IM_EVENT_TRANSPORT_MODE", "WEBHOOK")
REMOTE_SETTINGS_SOURCE_NAME = env_str("REMOTE_SETTINGS_SOURCE_NAME", "")
APOLLO_APP_ID = env_str("APOLLO_APP_ID", None)
APOLLO_CLUSTER = env_str("APOLLO_CLUSTER", None)
APOLLO_CONFIG_URL = env_str("APOLLO_CONFIG_URL", None)
APOLLO_NAMESPACE = env_str("APOLLO_NAMESPACE", None)

# Public URLs (empty = relative links, as the default docker deployment answers).
CONSOLE_API_URL = env_str("CONSOLE_API_URL", "")
CONSOLE_WEB_URL = env_str("CONSOLE_WEB_URL", "")
SERVICE_API_URL = env_str("SERVICE_API_URL", "")
APP_WEB_URL = env_str("APP_WEB_URL", "")
FILES_URL = env_str("FILES_URL", "")
INTERNAL_FILES_URL = env_str("INTERNAL_FILES_URL", "")
FILES_ACCESS_TIMEOUT = env_int("FILES_ACCESS_TIMEOUT", 300)

# --------------------------------------------------------------------------- security
SECRET_KEY = env_str("SECRET_KEY", "")
if not SECRET_KEY:
    # Tokens, CSRF values and file links are signed with it; there is no safe built-in default.
    raise RuntimeError("SECRET_KEY is not set (see .env.example)")
PASSWORD_PEPPER = env_str("PASSWORD_PEPPER", "")
ADMIN_API_KEY_ENABLE = env_bool("ADMIN_API_KEY_ENABLE", False)
ADMIN_API_KEY = env_str("ADMIN_API_KEY", None)
LOGIN_DISABLED = env_bool("LOGIN_DISABLED", False)
RESET_PASSWORD_TOKEN_EXPIRY_MINUTES = env_int("RESET_PASSWORD_TOKEN_EXPIRY_MINUTES", 5)
CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES = env_int("CHANGE_EMAIL_TOKEN_EXPIRY_MINUTES", 5)
OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES = env_int("OWNER_TRANSFER_TOKEN_EXPIRY_MINUTES", 5)
EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES = env_int("EMAIL_REGISTER_TOKEN_EXPIRY_MINUTES", 5)
WEB_FORM_SUBMIT_RATE_LIMIT_MAX_ATTEMPTS = env_int("WEB_FORM_SUBMIT_RATE_LIMIT_MAX_ATTEMPTS", 30)
WEB_FORM_SUBMIT_RATE_LIMIT_WINDOW_SECONDS = env_int("WEB_FORM_SUBMIT_RATE_LIMIT_WINDOW_SECONDS", 60)
KEY_PROVIDER_TYPE = env_str("KEY_PROVIDER_TYPE", "local")
AZURE_KEYVAULT_VAULT_URL = env_str("AZURE_KEYVAULT_VAULT_URL", None)
AZURE_KEYVAULT_KEY_SIZE = env_int("AZURE_KEYVAULT_KEY_SIZE", 2048)
AZURE_KEYVAULT_ROTATION_INTERVAL_DAYS = env_int("AZURE_KEYVAULT_ROTATION_INTERVAL_DAYS", None)
TURNSTILE_SECRET_KEY = env_str("TURNSTILE_SECRET_KEY", None)
TURNSTILE_ALLOWED_HOSTNAMES = env_str("TURNSTILE_ALLOWED_HOSTNAMES", "")
TURNSTILE_EMAIL_CODE_VERIFY_REQUIRED = env_bool("TURNSTILE_EMAIL_CODE_VERIFY_REQUIRED", False)

# --------------------------------------------------------------------------- console auth
ACCESS_TOKEN_EXPIRE_MINUTES = env_int("ACCESS_TOKEN_EXPIRE_MINUTES", 60)
REFRESH_TOKEN_EXPIRE_DAYS = env_float("REFRESH_TOKEN_EXPIRE_DAYS", 30)
LOGIN_LOCKOUT_DURATION = env_int("LOGIN_LOCKOUT_DURATION", 86400)
FORGOT_PASSWORD_LOCKOUT_DURATION = env_int("FORGOT_PASSWORD_LOCKOUT_DURATION", 86400)
CHANGE_EMAIL_LOCKOUT_DURATION = env_int("CHANGE_EMAIL_LOCKOUT_DURATION", 86400)
OWNER_TRANSFER_LOCKOUT_DURATION = env_int("OWNER_TRANSFER_LOCKOUT_DURATION", 86400)
EMAIL_REGISTER_LOCKOUT_DURATION = env_int("EMAIL_REGISTER_LOCKOUT_DURATION", 86400)
DEVICE_FLOW_APPROVE_RATE_LIMIT_PER_HOUR = env_int("DEVICE_FLOW_APPROVE_RATE_LIMIT_PER_HOUR", 10)
OPENAPI_RATE_LIMIT_PER_TOKEN = env_int("OPENAPI_RATE_LIMIT_PER_TOKEN", 60)
ENABLE_OAUTH_BEARER = env_bool("ENABLE_OAUTH_BEARER", True)
OAUTH_REDIRECT_PATH = env_str("OAUTH_REDIRECT_PATH", "/console/api/oauth/authorize")
OAUTH_TTL_DAYS = env_int("OAUTH_TTL_DAYS", 14)
GITHUB_CLIENT_ID = env_str("GITHUB_CLIENT_ID", None)
GITHUB_CLIENT_SECRET = env_str("GITHUB_CLIENT_SECRET", None)
GOOGLE_CLIENT_ID = env_str("GOOGLE_CLIENT_ID", None)
GOOGLE_CLIENT_SECRET = env_str("GOOGLE_CLIENT_SECRET", None)

# Login and registration switches.
ENABLE_EMAIL_CODE_LOGIN = env_bool("ENABLE_EMAIL_CODE_LOGIN", False)
ENABLE_EMAIL_PASSWORD_LOGIN = env_bool("ENABLE_EMAIL_PASSWORD_LOGIN", True)
ENABLE_SOCIAL_OAUTH_LOGIN = env_bool("ENABLE_SOCIAL_OAUTH_LOGIN", False)
ALLOW_REGISTER = env_bool("ALLOW_REGISTER", False)
ALLOW_CREATE_WORKSPACE = env_bool("ALLOW_CREATE_WORKSPACE", False)
EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES = env_int("EMAIL_CODE_LOGIN_TOKEN_EXPIRY_MINUTES", 5)
EMAIL_CODE_LOGIN_MAX_ATTEMPTS = env_int("EMAIL_CODE_LOGIN_MAX_ATTEMPTS", 5)

# Account and workspace.
ACCOUNT_DELETION_TOKEN_EXPIRY_MINUTES = env_int("ACCOUNT_DELETION_TOKEN_EXPIRY_MINUTES", 5)
EDUCATION_ENABLED = env_bool("EDUCATION_ENABLED", False)
ENABLE_CHANGE_EMAIL = env_bool("ENABLE_CHANGE_EMAIL", True)
INVITE_EXPIRY_HOURS = env_int("INVITE_EXPIRY_HOURS", 72)

# Home page switches reported by system-features.
ENABLE_EXPLORE_BANNER = env_bool("ENABLE_EXPLORE_BANNER", False)
ENABLE_LEARN_APP = env_bool("ENABLE_LEARN_APP", True)
ENABLE_STEP_BY_STEP_TOUR = env_bool("ENABLE_STEP_BY_STEP_TOUR", False)
ENABLE_TRIAL_APP = env_bool("ENABLE_TRIAL_APP", False)
STEP_BY_STEP_TOUR_ROLLOUT_STARTED_AT = env_str("STEP_BY_STEP_TOUR_ROLLOUT_STARTED_AT", None)
MARKETPLACE_ENABLED = env_bool("MARKETPLACE_ENABLED", True)

# --------------------------------------------------------------------------- mail
MAIL_TYPE = env_str("MAIL_TYPE", None) or None
MAIL_DEFAULT_SEND_FROM = env_str("MAIL_DEFAULT_SEND_FROM", None)
MAIL_TEMPLATING_MODE = env_str("MAIL_TEMPLATING_MODE", "sandbox")
MAIL_TEMPLATING_TIMEOUT = env_int("MAIL_TEMPLATING_TIMEOUT", 3)
EMAIL_SEND_IP_LIMIT_PER_MINUTE = env_int("EMAIL_SEND_IP_LIMIT_PER_MINUTE", 50)
RESEND_API_KEY = env_str("RESEND_API_KEY", None)
RESEND_API_URL = env_str("RESEND_API_URL", None)
SENDGRID_API_KEY = env_str("SENDGRID_API_KEY", None)
SMTP_SERVER = env_str("SMTP_SERVER", None)
SMTP_PORT = env_int("SMTP_PORT", 465)
SMTP_USERNAME = env_str("SMTP_USERNAME", None)
SMTP_PASSWORD = env_str("SMTP_PASSWORD", None)
SMTP_USE_TLS = env_bool("SMTP_USE_TLS", False)
SMTP_OPPORTUNISTIC_TLS = env_bool("SMTP_OPPORTUNISTIC_TLS", False)
SMTP_LOCAL_HOSTNAME = env_str("SMTP_LOCAL_HOSTNAME", None)

# --------------------------------------------------------------------------- files
UPLOAD_FILE_SIZE_LIMIT = env_int("UPLOAD_FILE_SIZE_LIMIT", 15)
UPLOAD_FILE_BATCH_LIMIT = env_int("UPLOAD_FILE_BATCH_LIMIT", 5)
UPLOAD_IMAGE_FILE_SIZE_LIMIT = env_int("UPLOAD_IMAGE_FILE_SIZE_LIMIT", 10)
UPLOAD_VIDEO_FILE_SIZE_LIMIT = env_int("UPLOAD_VIDEO_FILE_SIZE_LIMIT", 100)
UPLOAD_AUDIO_FILE_SIZE_LIMIT = env_int("UPLOAD_AUDIO_FILE_SIZE_LIMIT", 50)
UPLOAD_SKILL_FILE_SIZE_LIMIT = env_int("UPLOAD_SKILL_FILE_SIZE_LIMIT", 50)
BATCH_UPLOAD_LIMIT = env_int("BATCH_UPLOAD_LIMIT", 20)
WORKFLOW_FILE_UPLOAD_LIMIT = env_int("WORKFLOW_FILE_UPLOAD_LIMIT", 10)
IMAGE_FILE_BATCH_LIMIT = env_int("IMAGE_FILE_BATCH_LIMIT", 10)
SINGLE_CHUNK_ATTACHMENT_LIMIT = env_int("SINGLE_CHUNK_ATTACHMENT_LIMIT", 10)
ATTACHMENT_IMAGE_FILE_SIZE_LIMIT = env_int("ATTACHMENT_IMAGE_FILE_SIZE_LIMIT", 2)
ATTACHMENT_IMAGE_DOWNLOAD_TIMEOUT = env_int("ATTACHMENT_IMAGE_DOWNLOAD_TIMEOUT", 60)
KNOWLEDGE_UPLOAD_FILE_SIZE_LIMIT_FOR_PAID_PLAN = env_int("KNOWLEDGE_UPLOAD_FILE_SIZE_LIMIT_FOR_PAID_PLAN", 15)
ANNOTATION_IMPORT_FILE_SIZE_LIMIT = env_int("ANNOTATION_IMPORT_FILE_SIZE_LIMIT", 2)
ANNOTATION_IMPORT_MAX_RECORDS = env_int("ANNOTATION_IMPORT_MAX_RECORDS", 10000)
ANNOTATION_IMPORT_MIN_RECORDS = env_int("ANNOTATION_IMPORT_MIN_RECORDS", 1)
ANNOTATION_IMPORT_RATE_LIMIT_PER_MINUTE = env_int("ANNOTATION_IMPORT_RATE_LIMIT_PER_MINUTE", 5)
ANNOTATION_IMPORT_RATE_LIMIT_PER_HOUR = env_int("ANNOTATION_IMPORT_RATE_LIMIT_PER_HOUR", 20)
ANNOTATION_IMPORT_MAX_CONCURRENT = env_int("ANNOTATION_IMPORT_MAX_CONCURRENT", 2)
APP_PACKAGE_MAX_WORKFLOW_TOOLS = env_int("APP_PACKAGE_MAX_WORKFLOW_TOOLS", 20)
AGENT_PACKAGE_MAX_BYTES = env_int("AGENT_PACKAGE_MAX_BYTES", 536870912)
AGENT_PACKAGE_MAX_ENTRIES = env_int("AGENT_PACKAGE_MAX_ENTRIES", 5000)
AGENT_PACKAGE_MAX_MANIFEST_BYTES = env_int("AGENT_PACKAGE_MAX_MANIFEST_BYTES", 5242880)
SKILL_PACKAGE_MAX_ENTRIES = env_int("SKILL_PACKAGE_MAX_ENTRIES", 5000)
SKILL_PACKAGE_MAX_SKILL_MD_BYTES = env_int("SKILL_PACKAGE_MAX_SKILL_MD_BYTES", 1048576)
SKILL_PACKAGE_MAX_UNCOMPRESSED_BYTES = env_int("SKILL_PACKAGE_MAX_UNCOMPRESSED_BYTES", 209715200)
# Extra extensions refused for uploads, comma separated (empty = none).
UPLOAD_FILE_EXTENSION_BLACKLIST = env_str("UPLOAD_FILE_EXTENSION_BLACKLIST", "")
ETL_TYPE = env_str("ETL_TYPE", "dify")

# Storage. STORAGE_TYPE picks the backend; each backend reads its own variables.
STORAGE_TYPE = env_str("STORAGE_TYPE", "opendal")
OPENDAL_SCHEME = env_str("OPENDAL_SCHEME", "fs")
OPENDAL_FS_ROOT = env_str("OPENDAL_FS_ROOT", "storage")
STORAGE_LOCAL_PATH = env_str("STORAGE_LOCAL_PATH", "storage")
S3_ENDPOINT = env_str("S3_ENDPOINT", None)
S3_REGION = env_str("S3_REGION", None)
S3_BUCKET_NAME = env_str("S3_BUCKET_NAME", None)
S3_ACCESS_KEY = env_str("S3_ACCESS_KEY", None)
S3_SECRET_KEY = env_str("S3_SECRET_KEY", None)
S3_ADDRESS_STYLE = env_str("S3_ADDRESS_STYLE", "auto")
S3_USE_AWS_MANAGED_IAM = env_bool("S3_USE_AWS_MANAGED_IAM", False)
AZURE_BLOB_ACCOUNT_NAME = env_str("AZURE_BLOB_ACCOUNT_NAME", None)
AZURE_BLOB_ACCOUNT_KEY = env_str("AZURE_BLOB_ACCOUNT_KEY", None)
AZURE_BLOB_CONTAINER_NAME = env_str("AZURE_BLOB_CONTAINER_NAME", None)
AZURE_BLOB_ACCOUNT_URL = env_str("AZURE_BLOB_ACCOUNT_URL", None)
GOOGLE_STORAGE_BUCKET_NAME = env_str("GOOGLE_STORAGE_BUCKET_NAME", None)
GOOGLE_STORAGE_SERVICE_ACCOUNT_JSON_BASE64 = env_str("GOOGLE_STORAGE_SERVICE_ACCOUNT_JSON_BASE64", None)
# S3-compatible object stores: (bucket, access key, secret key, endpoint, region) per provider.
ALIYUN_OSS_BUCKET_NAME = env_str("ALIYUN_OSS_BUCKET_NAME", None)
ALIYUN_OSS_ACCESS_KEY = env_str("ALIYUN_OSS_ACCESS_KEY", None)
ALIYUN_OSS_SECRET_KEY = env_str("ALIYUN_OSS_SECRET_KEY", None)
ALIYUN_OSS_ENDPOINT = env_str("ALIYUN_OSS_ENDPOINT", None)
ALIYUN_OSS_REGION = env_str("ALIYUN_OSS_REGION", None)
TENCENT_COS_BUCKET_NAME = env_str("TENCENT_COS_BUCKET_NAME", None)
TENCENT_COS_SECRET_ID = env_str("TENCENT_COS_SECRET_ID", None)
TENCENT_COS_SECRET_KEY = env_str("TENCENT_COS_SECRET_KEY", None)
TENCENT_COS_CUSTOM_DOMAIN = env_str("TENCENT_COS_CUSTOM_DOMAIN", None)
TENCENT_COS_REGION = env_str("TENCENT_COS_REGION", None)
HUAWEI_OBS_BUCKET_NAME = env_str("HUAWEI_OBS_BUCKET_NAME", None)
HUAWEI_OBS_ACCESS_KEY = env_str("HUAWEI_OBS_ACCESS_KEY", None)
HUAWEI_OBS_SECRET_KEY = env_str("HUAWEI_OBS_SECRET_KEY", None)
HUAWEI_OBS_SERVER = env_str("HUAWEI_OBS_SERVER", None)
BAIDU_OBS_BUCKET_NAME = env_str("BAIDU_OBS_BUCKET_NAME", None)
BAIDU_OBS_ACCESS_KEY = env_str("BAIDU_OBS_ACCESS_KEY", None)
BAIDU_OBS_SECRET_KEY = env_str("BAIDU_OBS_SECRET_KEY", None)
BAIDU_OBS_ENDPOINT = env_str("BAIDU_OBS_ENDPOINT", None)
VOLCENGINE_TOS_BUCKET_NAME = env_str("VOLCENGINE_TOS_BUCKET_NAME", None)
VOLCENGINE_TOS_ACCESS_KEY = env_str("VOLCENGINE_TOS_ACCESS_KEY", None)
VOLCENGINE_TOS_SECRET_KEY = env_str("VOLCENGINE_TOS_SECRET_KEY", None)
VOLCENGINE_TOS_ENDPOINT = env_str("VOLCENGINE_TOS_ENDPOINT", None)
VOLCENGINE_TOS_REGION = env_str("VOLCENGINE_TOS_REGION", None)
OCI_BUCKET_NAME = env_str("OCI_BUCKET_NAME", None)
OCI_ACCESS_KEY = env_str("OCI_ACCESS_KEY", None)
OCI_SECRET_KEY = env_str("OCI_SECRET_KEY", None)
OCI_ENDPOINT = env_str("OCI_ENDPOINT", None)
OCI_REGION = env_str("OCI_REGION", None)
SUPABASE_BUCKET_NAME = env_str("SUPABASE_BUCKET_NAME", None)
SUPABASE_API_KEY = env_str("SUPABASE_API_KEY", None)
SUPABASE_URL = env_str("SUPABASE_URL", None)
S3_COMPATIBLE_STORAGES = {
    "aliyun-oss": (ALIYUN_OSS_BUCKET_NAME, ALIYUN_OSS_ACCESS_KEY, ALIYUN_OSS_SECRET_KEY, ALIYUN_OSS_ENDPOINT, ALIYUN_OSS_REGION),
    "tencent-cos": (TENCENT_COS_BUCKET_NAME, TENCENT_COS_SECRET_ID, TENCENT_COS_SECRET_KEY, TENCENT_COS_CUSTOM_DOMAIN, TENCENT_COS_REGION),
    "huawei-obs": (HUAWEI_OBS_BUCKET_NAME, HUAWEI_OBS_ACCESS_KEY, HUAWEI_OBS_SECRET_KEY, HUAWEI_OBS_SERVER, None),
    "baidu-obs": (BAIDU_OBS_BUCKET_NAME, BAIDU_OBS_ACCESS_KEY, BAIDU_OBS_SECRET_KEY, BAIDU_OBS_ENDPOINT, None),
    "volcengine-tos": (
        VOLCENGINE_TOS_BUCKET_NAME, VOLCENGINE_TOS_ACCESS_KEY, VOLCENGINE_TOS_SECRET_KEY, VOLCENGINE_TOS_ENDPOINT, VOLCENGINE_TOS_REGION,
    ),
    "oci-storage": (OCI_BUCKET_NAME, OCI_ACCESS_KEY, OCI_SECRET_KEY, OCI_ENDPOINT, OCI_REGION),
    "supabase": (SUPABASE_BUCKET_NAME, None, SUPABASE_API_KEY, SUPABASE_URL, None),
}
# ClickZetta Volume: the variables are read, but this storage type is not available (no client).
CLICKZETTA_VOLUME_TYPE = env_str("CLICKZETTA_VOLUME_TYPE", "user")
CLICKZETTA_VOLUME_NAME = env_str("CLICKZETTA_VOLUME_NAME", None)
CLICKZETTA_VOLUME_TABLE_PREFIX = env_str("CLICKZETTA_VOLUME_TABLE_PREFIX", "dataset_")
CLICKZETTA_VOLUME_DIFY_PREFIX = env_str("CLICKZETTA_VOLUME_DIFY_PREFIX", "dify_km")
CLICKZETTA_VOLUME_USERNAME = env_str("CLICKZETTA_VOLUME_USERNAME", None)
CLICKZETTA_VOLUME_PASSWORD = env_str("CLICKZETTA_VOLUME_PASSWORD", None)
CLICKZETTA_VOLUME_INSTANCE = env_str("CLICKZETTA_VOLUME_INSTANCE", None)
CLICKZETTA_VOLUME_SERVICE = env_str("CLICKZETTA_VOLUME_SERVICE", "api.clickzetta.com")
CLICKZETTA_VOLUME_WORKSPACE = env_str("CLICKZETTA_VOLUME_WORKSPACE", "quick_start")
CLICKZETTA_VOLUME_VCLUSTER = env_str("CLICKZETTA_VOLUME_VCLUSTER", "default_ap")
CLICKZETTA_VOLUME_SCHEMA = env_str("CLICKZETTA_VOLUME_SCHEMA", "dify")
ALIYUN_OSS_PATH = env_str("ALIYUN_OSS_PATH", None)
ALIYUN_OSS_AUTH_VERSION = env_str("ALIYUN_OSS_AUTH_VERSION", None)
ALIYUN_CLOUDBOX_ID = env_str("ALIYUN_CLOUDBOX_ID", None)
TENCENT_COS_SCHEME = env_str("TENCENT_COS_SCHEME", None)
HUAWEI_OBS_PATH_STYLE = env_bool("HUAWEI_OBS_PATH_STYLE", False)

# --------------------------------------------------------------------------- knowledge base
# Same names and defaults as Dify 1.20.0 (DataSetConfig, IndexingConfig, RagEtlConfig,
# KeywordStoreConfig, VectorStoreConfig, WeaviateConfig, DatasetQueueMonitorConfig).
CHILD_CHUNKS_PREVIEW_NUMBER = env_int("CHILD_CHUNKS_PREVIEW_NUMBER", 50)
CREATE_TIDB_SERVICE_JOB_ENABLED = env_bool("CREATE_TIDB_SERVICE_JOB_ENABLED", False)
DATASET_DESCRIPTION_MAX_LENGTH = env_int("DATASET_DESCRIPTION_MAX_LENGTH", 400)
DATASET_MAX_SEGMENTS_PER_REQUEST = env_int("DATASET_MAX_SEGMENTS_PER_REQUEST", 0)
DATASET_OPERATOR_ENABLED = env_bool("DATASET_OPERATOR_ENABLED", False)
DSL_EXPORT_ENCRYPT_DATASET_ID = env_bool("DSL_EXPORT_ENCRYPT_DATASET_ID", True)
INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH = env_int("INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH", 4000)
KEYWORD_DATA_SOURCE_TYPE = env_str("KEYWORD_DATA_SOURCE_TYPE", "database")
KEYWORD_STORE = env_str("KEYWORD_STORE", "jieba")
PLAN_PRO_CLEAN_DAY_SETTING = env_int("PLAN_PRO_CLEAN_DAY_SETTING", 7)
PLAN_SANDBOX_CLEAN_DAY_SETTING = env_int("PLAN_SANDBOX_CLEAN_DAY_SETTING", 30)
PLAN_SANDBOX_CLEAN_MESSAGE_DAY_SETTING = env_int("PLAN_SANDBOX_CLEAN_MESSAGE_DAY_SETTING", 30)
QUEUE_MONITOR_ALERT_EMAILS = env_str("QUEUE_MONITOR_ALERT_EMAILS", None)
QUEUE_MONITOR_INTERVAL = env_float("QUEUE_MONITOR_INTERVAL", 30)
QUEUE_MONITOR_THRESHOLD = env_int("QUEUE_MONITOR_THRESHOLD", 200)
SCARF_NO_ANALYTICS = env_str("SCARF_NO_ANALYTICS", "false")
TIDB_SERVERLESS_NUMBER = env_int("TIDB_SERVERLESS_NUMBER", 500)
UNSTRUCTURED_API_KEY = env_str("UNSTRUCTURED_API_KEY", "")
UNSTRUCTURED_API_URL = env_str("UNSTRUCTURED_API_URL", None)
VECTOR_INDEX_NAME_PREFIX = env_str("VECTOR_INDEX_NAME_PREFIX", "Vector_index")
VECTOR_STORE = env_str("VECTOR_STORE", None)
VECTOR_STORE_WHITELIST_ENABLE = env_bool("VECTOR_STORE_WHITELIST_ENABLE", False)
WEAVIATE_API_KEY = env_str("WEAVIATE_API_KEY", None)
WEAVIATE_BATCH_SIZE = env_int("WEAVIATE_BATCH_SIZE", 100)
WEAVIATE_ENDPOINT = env_str("WEAVIATE_ENDPOINT", None)
WEAVIATE_GRPC_ENDPOINT = env_str("WEAVIATE_GRPC_ENDPOINT", None)
WEAVIATE_TOKENIZATION = env_str("WEAVIATE_TOKENIZATION", "word")

# --------------------------------------------------------------------------- HTTP and SSRF
API_COMPRESSION_ENABLED = env_bool("API_COMPRESSION_ENABLED", False)
COOKIE_DOMAIN = env_str("COOKIE_DOMAIN", "")
RESPECT_XFORWARD_HEADERS_ENABLED = env_bool("RESPECT_XFORWARD_HEADERS_ENABLED", False)
OPENAPI_ENABLED = env_bool("OPENAPI_ENABLED", True)
SWAGGER_UI_ENABLED = env_bool("SWAGGER_UI_ENABLED", True)
SWAGGER_UI_PATH = env_str("SWAGGER_UI_PATH", "/swagger-ui.html")
WEBSOCKET_MAX_HTTP_BUFFER_SIZE = env_int("WEBSOCKET_MAX_HTTP_BUFFER_SIZE", 10485760)
HTTP_REQUEST_MAX_CONNECT_TIMEOUT = env_int("HTTP_REQUEST_MAX_CONNECT_TIMEOUT", 10)
HTTP_REQUEST_MAX_READ_TIMEOUT = env_int("HTTP_REQUEST_MAX_READ_TIMEOUT", 600)
HTTP_REQUEST_MAX_WRITE_TIMEOUT = env_int("HTTP_REQUEST_MAX_WRITE_TIMEOUT", 600)
HTTP_REQUEST_NODE_MAX_BINARY_SIZE = env_int("HTTP_REQUEST_NODE_MAX_BINARY_SIZE", 10485760)
HTTP_REQUEST_NODE_MAX_TEXT_SIZE = env_int("HTTP_REQUEST_NODE_MAX_TEXT_SIZE", 1048576)
HTTP_REQUEST_NODE_SSL_VERIFY = env_bool("HTTP_REQUEST_NODE_SSL_VERIFY", True)
SSRF_PROXY_ALL_URL = env_str("SSRF_PROXY_ALL_URL", None)
SSRF_PROXY_HTTP_URL = env_str("SSRF_PROXY_HTTP_URL", None)
SSRF_PROXY_HTTPS_URL = env_str("SSRF_PROXY_HTTPS_URL", None)
SSRF_DEFAULT_MAX_RETRIES = env_int("SSRF_DEFAULT_MAX_RETRIES", 3)
SSRF_DEFAULT_TIME_OUT = env_float("SSRF_DEFAULT_TIME_OUT", 5)
SSRF_DEFAULT_CONNECT_TIME_OUT = env_float("SSRF_DEFAULT_CONNECT_TIME_OUT", 5)
SSRF_DEFAULT_READ_TIME_OUT = env_float("SSRF_DEFAULT_READ_TIME_OUT", 5)
SSRF_DEFAULT_WRITE_TIME_OUT = env_float("SSRF_DEFAULT_WRITE_TIME_OUT", 5)
SSRF_POOL_MAX_CONNECTIONS = env_int("SSRF_POOL_MAX_CONNECTIONS", 100)
SSRF_POOL_MAX_KEEPALIVE_CONNECTIONS = env_int("SSRF_POOL_MAX_KEEPALIVE_CONNECTIONS", 20)
SSRF_POOL_KEEPALIVE_EXPIRY = env_float("SSRF_POOL_KEEPALIVE_EXPIRY", 5.0)
CONSOLE_CORS_ALLOW_ORIGINS = [o for o in (env_str("CONSOLE_CORS_ALLOW_ORIGINS", "") or "").split(",") if o]
WEB_API_CORS_ALLOW_ORIGINS = [o for o in (env_str("WEB_API_CORS_ALLOW_ORIGINS", "*") or "").split(",") if o]
OPENAPI_CORS_ALLOW_ORIGINS = [o for o in (env_str("OPENAPI_CORS_ALLOW_ORIGINS", "") or "").split(",") if o]
OPENAPI_KNOWN_CLIENT_IDS = [o for o in (env_str("OPENAPI_KNOWN_CLIENT_IDS", "difyctl") or "").split(",") if o]

# --------------------------------------------------------------------------- inner API
INNER_API = env_bool("INNER_API", False)
INNER_API_KEY = env_str("INNER_API_KEY", None)

# --------------------------------------------------------------------------- plugins (plugin daemon)
PLUGIN_DAEMON_URL = env_str("PLUGIN_DAEMON_URL", "http://localhost:5002/")
PLUGIN_DAEMON_KEY = env_str("PLUGIN_DAEMON_KEY", "plugin-api-key")
PLUGIN_DAEMON_TIMEOUT = env_float("PLUGIN_DAEMON_TIMEOUT", 600.0)
INNER_API_KEY_FOR_PLUGIN = env_str("INNER_API_KEY_FOR_PLUGIN", "inner-api-key")
PLUGIN_REMOTE_INSTALL_HOST = env_str("PLUGIN_REMOTE_INSTALL_HOST", "localhost")
PLUGIN_REMOTE_INSTALL_PORT = env_int("PLUGIN_REMOTE_INSTALL_PORT", 5003)
PLUGIN_MAX_PACKAGE_SIZE = env_int("PLUGIN_MAX_PACKAGE_SIZE", 15728640)
PLUGIN_MAX_BUNDLE_SIZE = env_int("PLUGIN_MAX_BUNDLE_SIZE", 188743680)
PLUGIN_MAX_FILE_SIZE = env_int("PLUGIN_MAX_FILE_SIZE", 52428800)
PLUGIN_MODEL_PROVIDERS_CACHE_ENABLED = env_bool("PLUGIN_MODEL_PROVIDERS_CACHE_ENABLED", True)
PLUGIN_MODEL_PROVIDERS_CACHE_TTL = env_int("PLUGIN_MODEL_PROVIDERS_CACHE_TTL", 86400)
PLUGIN_MODEL_SCHEMA_CACHE_TTL = env_int("PLUGIN_MODEL_SCHEMA_CACHE_TTL", 3600)
PLUGIN_BASED_TOKEN_COUNTING_ENABLED = env_bool("PLUGIN_BASED_TOKEN_COUNTING_ENABLED", False)
NEW_USER_DEFAULT_PLUGIN_IDS = env_str("NEW_USER_DEFAULT_PLUGIN_IDS", "")
NEW_USER_DEFAULT_MODELS = env_str("NEW_USER_DEFAULT_MODELS", "")
ENDPOINT_URL_TEMPLATE = env_str("ENDPOINT_URL_TEMPLATE", "http://localhost:5002/e/{hook_id}")
TRIGGER_URL = env_str("TRIGGER_URL", "http://localhost:5001")
NETWORK_ACCESS_API_URL = env_str("NETWORK_ACCESS_API_URL", "")
NETWORK_ACCESS_TRUSTED_PROXY_CIDRS = env_str("NETWORK_ACCESS_TRUSTED_PROXY_CIDRS", "")
MARKETPLACE_API_URL = env_str("MARKETPLACE_API_URL", "https://marketplace.dify.ai/")
MODEL_LB_ENABLED = env_bool("MODEL_LB_ENABLED", False)
BILLING_API_URL = env_str("BILLING_API_URL", "")
BILLING_API_SECRET_KEY = env_str("BILLING_API_SECRET_KEY", "")
BILLING_QUOTA_API_URL = env_str("BILLING_QUOTA_API_URL", "")
# Order of providers and tools in lists: comma-separated names pinned first, included, excluded.
POSITION_PROVIDER_PINS = env_str("POSITION_PROVIDER_PINS", "")
POSITION_PROVIDER_INCLUDES = env_str("POSITION_PROVIDER_INCLUDES", "")
POSITION_PROVIDER_EXCLUDES = env_str("POSITION_PROVIDER_EXCLUDES", "")
POSITION_TOOL_PINS = env_str("POSITION_TOOL_PINS", "")
POSITION_TOOL_INCLUDES = env_str("POSITION_TOOL_INCLUDES", "")
POSITION_TOOL_EXCLUDES = env_str("POSITION_TOOL_EXCLUDES", "")

# --------------------------------------------------------------------------- hosted model providers
# Quotas that a cloud deployment gives every workspace. Off by default; same names as Dify.
HOSTED_OPENAI_MODELS = (
    "gpt-4.1,gpt-4.1-2025-04-14,gpt-4.1-mini,gpt-4.1-mini-2025-04-14,gpt-3.5-turbo-16k,gpt-4o,gpt-4o-2024-08-06,gpt-4o-2024-1"
    "1-20,gpt-4o-audio-preview-2025-06-03,gpt-4o-mini,gpt-4o-mini-2024-07-18,gpt-5-mini-2025-08-07,gpt-5-mini,gpt-5,gpt-5-2025-08-07,gpt-5-nano,gpt-5-nano-2025-08-07"
)
HOSTED_OPENAI_API_KEY = env_str("HOSTED_OPENAI_API_KEY", None)
HOSTED_OPENAI_API_BASE = env_str("HOSTED_OPENAI_API_BASE", None)
HOSTED_OPENAI_API_ORGANIZATION = env_str("HOSTED_OPENAI_API_ORGANIZATION", None)
HOSTED_OPENAI_TRIAL_ENABLED = env_bool("HOSTED_OPENAI_TRIAL_ENABLED", False)
HOSTED_OPENAI_TRIAL_MODELS = env_str("HOSTED_OPENAI_TRIAL_MODELS", HOSTED_OPENAI_MODELS)
HOSTED_OPENAI_PAID_ENABLED = env_bool("HOSTED_OPENAI_PAID_ENABLED", False)
HOSTED_OPENAI_PAID_MODELS = env_str("HOSTED_OPENAI_PAID_MODELS", HOSTED_OPENAI_MODELS)
HOSTED_AZURE_OPENAI_ENABLED = env_bool("HOSTED_AZURE_OPENAI_ENABLED", False)
HOSTED_AZURE_OPENAI_API_KEY = env_str("HOSTED_AZURE_OPENAI_API_KEY", None)
HOSTED_AZURE_OPENAI_API_BASE = env_str("HOSTED_AZURE_OPENAI_API_BASE", None)
HOSTED_AZURE_OPENAI_QUOTA_LIMIT = env_int("HOSTED_AZURE_OPENAI_QUOTA_LIMIT", 200)
HOSTED_ANTHROPIC_API_BASE = env_str("HOSTED_ANTHROPIC_API_BASE", None)
HOSTED_ANTHROPIC_API_KEY = env_str("HOSTED_ANTHROPIC_API_KEY", None)
HOSTED_ANTHROPIC_TRIAL_ENABLED = env_bool("HOSTED_ANTHROPIC_TRIAL_ENABLED", False)
HOSTED_ANTHROPIC_TRIAL_MODELS = env_str(
    "HOSTED_ANTHROPIC_TRIAL_MODELS", "claude-opus-4-8,claude-sonnet-5-5,claude-haiku-4-5-20251001"
)
HOSTED_ANTHROPIC_PAID_ENABLED = env_bool("HOSTED_ANTHROPIC_PAID_ENABLED", False)
HOSTED_ANTHROPIC_PAID_MODELS = env_str(
    "HOSTED_ANTHROPIC_PAID_MODELS", "claude-opus-4-8,claude-sonnet-5-5,claude-haiku-4-5-20251001"
)
HOSTED_GEMINI_API_KEY = env_str("HOSTED_GEMINI_API_KEY", None)
HOSTED_GEMINI_API_BASE = env_str("HOSTED_GEMINI_API_BASE", None)
HOSTED_GEMINI_API_ORGANIZATION = env_str("HOSTED_GEMINI_API_ORGANIZATION", None)
HOSTED_GEMINI_TRIAL_ENABLED = env_bool("HOSTED_GEMINI_TRIAL_ENABLED", False)
HOSTED_GEMINI_TRIAL_MODELS = env_str("HOSTED_GEMINI_TRIAL_MODELS", "gemini-2.5-flash,gemini-2.0-flash,gemini-2.0-flash-lite,")
HOSTED_GEMINI_PAID_ENABLED = env_bool("HOSTED_GEMINI_PAID_ENABLED", False)
HOSTED_GEMINI_PAID_MODELS = env_str("HOSTED_GEMINI_PAID_MODELS", "gemini-2.5-flash,gemini-2.0-flash,gemini-2.0-flash-lite,")
HOSTED_XAI_API_KEY = env_str("HOSTED_XAI_API_KEY", None)
HOSTED_XAI_API_BASE = env_str("HOSTED_XAI_API_BASE", None)
HOSTED_XAI_API_ORGANIZATION = env_str("HOSTED_XAI_API_ORGANIZATION", None)
HOSTED_XAI_TRIAL_ENABLED = env_bool("HOSTED_XAI_TRIAL_ENABLED", False)
HOSTED_XAI_TRIAL_MODELS = env_str("HOSTED_XAI_TRIAL_MODELS", "grok-3,grok-3-mini,grok-3-mini-fast")
HOSTED_XAI_PAID_ENABLED = env_bool("HOSTED_XAI_PAID_ENABLED", False)
HOSTED_XAI_PAID_MODELS = env_str("HOSTED_XAI_PAID_MODELS", "grok-3,grok-3-mini,grok-3-mini-fast")
HOSTED_DEEPSEEK_API_KEY = env_str("HOSTED_DEEPSEEK_API_KEY", None)
HOSTED_DEEPSEEK_API_BASE = env_str("HOSTED_DEEPSEEK_API_BASE", None)
HOSTED_DEEPSEEK_API_ORGANIZATION = env_str("HOSTED_DEEPSEEK_API_ORGANIZATION", None)
HOSTED_DEEPSEEK_TRIAL_ENABLED = env_bool("HOSTED_DEEPSEEK_TRIAL_ENABLED", False)
HOSTED_DEEPSEEK_TRIAL_MODELS = env_str("HOSTED_DEEPSEEK_TRIAL_MODELS", "deepseek-chat,deepseek-reasoner")
HOSTED_DEEPSEEK_PAID_ENABLED = env_bool("HOSTED_DEEPSEEK_PAID_ENABLED", False)
HOSTED_DEEPSEEK_PAID_MODELS = env_str("HOSTED_DEEPSEEK_PAID_MODELS", "deepseek-chat,deepseek-reasoner")
HOSTED_TONGYI_API_KEY = env_str("HOSTED_TONGYI_API_KEY", None)
HOSTED_TONGYI_USE_INTERNATIONAL_ENDPOINT = env_bool("HOSTED_TONGYI_USE_INTERNATIONAL_ENDPOINT", False)
HOSTED_TONGYI_TRIAL_ENABLED = env_bool("HOSTED_TONGYI_TRIAL_ENABLED", False)
HOSTED_TONGYI_TRIAL_MODELS = env_str("HOSTED_TONGYI_TRIAL_MODELS", "")
HOSTED_TONGYI_PAID_ENABLED = env_bool("HOSTED_TONGYI_PAID_ENABLED", False)
HOSTED_TONGYI_PAID_MODELS = env_str("HOSTED_TONGYI_PAID_MODELS", "")
HOSTED_MINIMAX_ENABLED = env_bool("HOSTED_MINIMAX_ENABLED", False)
HOSTED_SPARK_ENABLED = env_bool("HOSTED_SPARK_ENABLED", False)
HOSTED_ZHIPUAI_ENABLED = env_bool("HOSTED_ZHIPUAI_ENABLED", False)
HOSTED_MODERATION_ENABLED = env_bool("HOSTED_MODERATION_ENABLED", False)
HOSTED_MODERATION_PLUGIN_UNIQUE_IDENTIFIER = env_str("HOSTED_MODERATION_PLUGIN_UNIQUE_IDENTIFIER", "")
HOSTED_FETCH_APP_TEMPLATES_MODE = env_str("HOSTED_FETCH_APP_TEMPLATES_MODE", "remote")
HOSTED_FETCH_APP_TEMPLATES_REMOTE_DOMAIN = env_str("HOSTED_FETCH_APP_TEMPLATES_REMOTE_DOMAIN", "https://tmpl.dify.ai")
HOSTED_FETCH_APP_TEMPLATES_CACHE_TTL = env_int("HOSTED_FETCH_APP_TEMPLATES_CACHE_TTL", 600)
HOSTED_FETCH_PIPELINE_TEMPLATES_MODE = env_str("HOSTED_FETCH_PIPELINE_TEMPLATES_MODE", "remote")
HOSTED_FETCH_PIPELINE_TEMPLATES_REMOTE_DOMAIN = env_str("HOSTED_FETCH_PIPELINE_TEMPLATES_REMOTE_DOMAIN", "https://tmpl.dify.ai")
HOSTED_MODEL_CREDIT_CONFIG = env_str("HOSTED_MODEL_CREDIT_CONFIG", "")
HOSTED_POOL_CREDITS = env_int("HOSTED_POOL_CREDITS", 200)

# --------------------------------------------------------------------------- database
DB_TYPE = env_str("DB_TYPE", "postgresql")
DB_HOST = env_str("DB_HOST", "localhost")
DB_PORT = env_int("DB_PORT", 5432)
DB_USERNAME = env_str("DB_USERNAME", "postgres")
DB_PASSWORD = env_str("DB_PASSWORD", "")
DB_DATABASE = env_str("DB_DATABASE", "dify")
DB_CHARSET = env_str("DB_CHARSET", "")
DB_EXTRAS = env_str("DB_EXTRAS", "")
DB_SESSION_TIMEZONE_OVERRIDE = env_str("DB_SESSION_TIMEZONE_OVERRIDE", "UTC")
SQLALCHEMY_POOL_SIZE = env_int("SQLALCHEMY_POOL_SIZE", 30)
SQLALCHEMY_MAX_OVERFLOW = env_int("SQLALCHEMY_MAX_OVERFLOW", 10)
SQLALCHEMY_POOL_RECYCLE = env_int("SQLALCHEMY_POOL_RECYCLE", 3600)
SQLALCHEMY_POOL_TIMEOUT = env_int("SQLALCHEMY_POOL_TIMEOUT", 30)
SQLALCHEMY_POOL_PRE_PING = env_bool("SQLALCHEMY_POOL_PRE_PING", False)
SQLALCHEMY_POOL_USE_LIFO = env_bool("SQLALCHEMY_POOL_USE_LIFO", False)
SQLALCHEMY_POOL_RESET_ON_RETURN = env_str("SQLALCHEMY_POOL_RESET_ON_RETURN", "rollback")
SQLALCHEMY_ECHO = env_bool("SQLALCHEMY_ECHO", False)
RETRIEVAL_SERVICE_EXECUTORS = env_int("RETRIEVAL_SERVICE_EXECUTORS", 4)

if DB_TYPE != "postgresql":
    raise RuntimeError(f"DB_TYPE={DB_TYPE} is not supported; this backend runs on PostgreSQL")

_db_options: dict = {"options": f"-c timezone={DB_SESSION_TIMEZONE_OVERRIDE}"} if DB_SESSION_TIMEZONE_OVERRIDE else {}
if DB_EXTRAS:
    _db_options["options"] = (_db_options.get("options", "") + " " + DB_EXTRAS.replace("options=", "")).strip()
if SQLALCHEMY_POOL_SIZE:
    # psycopg 3 connection pool, sized like the SQLAlchemy pool of the Dify deployment.
    _db_options["pool"] = {
        "min_size": 1,
        "max_size": SQLALCHEMY_POOL_SIZE + (SQLALCHEMY_MAX_OVERFLOW or 0),
        "timeout": SQLALCHEMY_POOL_TIMEOUT,
        "max_lifetime": SQLALCHEMY_POOL_RECYCLE,
    }

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": DB_HOST,
        "PORT": DB_PORT,
        "USER": DB_USERNAME,
        "PASSWORD": DB_PASSWORD,
        "NAME": DB_DATABASE,
        "OPTIONS": _db_options,
        "CONN_MAX_AGE": 0,
        "TEST": {"NAME": f"test_{DB_DATABASE}"},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# Dify stores naive UTC timestamps ("timestamp without time zone"); so does this backend.
USE_TZ = False
TIME_ZONE = "UTC"

# --------------------------------------------------------------------------- redis and celery
REDIS_HOST = env_str("REDIS_HOST", "localhost")
REDIS_PORT = env_int("REDIS_PORT", 6379)
REDIS_USERNAME = env_str("REDIS_USERNAME", None)
REDIS_PASSWORD = env_str("REDIS_PASSWORD", None)
REDIS_DB = env_int("REDIS_DB", 0)
REDIS_USE_SSL = env_bool("REDIS_USE_SSL", False)
REDIS_SSL_CERT_REQS = env_str("REDIS_SSL_CERT_REQS", "CERT_NONE")
REDIS_SSL_CA_CERTS = env_str("REDIS_SSL_CA_CERTS", None)
REDIS_SSL_CERTFILE = env_str("REDIS_SSL_CERTFILE", None)
REDIS_SSL_KEYFILE = env_str("REDIS_SSL_KEYFILE", None)
REDIS_KEY_PREFIX = env_str("REDIS_KEY_PREFIX", "")
REDIS_MAX_CONNECTIONS = env_int("REDIS_MAX_CONNECTIONS", None)
REDIS_SOCKET_TIMEOUT = env_float("REDIS_SOCKET_TIMEOUT", 5.0)
REDIS_SOCKET_CONNECT_TIMEOUT = env_float("REDIS_SOCKET_CONNECT_TIMEOUT", 5.0)
REDIS_HEALTH_CHECK_INTERVAL = env_int("REDIS_HEALTH_CHECK_INTERVAL", 30)
REDIS_RETRY_RETRIES = env_int("REDIS_RETRY_RETRIES", 3)
REDIS_RETRY_BACKOFF_BASE = env_float("REDIS_RETRY_BACKOFF_BASE", 1.0)
REDIS_RETRY_BACKOFF_CAP = env_float("REDIS_RETRY_BACKOFF_CAP", 10.0)
REDIS_KEEPALIVE = env_bool("REDIS_KEEPALIVE", False)
REDIS_KEEPALIVE_IDLE = env_int("REDIS_KEEPALIVE_IDLE", 30)
REDIS_KEEPALIVE_INTERVAL = env_int("REDIS_KEEPALIVE_INTERVAL", 10)
REDIS_KEEPALIVE_COUNT = env_int("REDIS_KEEPALIVE_COUNT", 10)
REDIS_SERIALIZATION_PROTOCOL = env_int("REDIS_SERIALIZATION_PROTOCOL", 3)
REDIS_ENABLE_CLIENT_SIDE_CACHE = env_bool("REDIS_ENABLE_CLIENT_SIDE_CACHE", False)
REDIS_USE_SENTINEL = env_bool("REDIS_USE_SENTINEL", False)
REDIS_SENTINELS = env_str("REDIS_SENTINELS", None)
REDIS_SENTINEL_SERVICE_NAME = env_str("REDIS_SENTINEL_SERVICE_NAME", None)
REDIS_SENTINEL_USERNAME = env_str("REDIS_SENTINEL_USERNAME", None)
REDIS_SENTINEL_PASSWORD = env_str("REDIS_SENTINEL_PASSWORD", None)
REDIS_SENTINEL_SOCKET_TIMEOUT = env_float("REDIS_SENTINEL_SOCKET_TIMEOUT", 0.1)
REDIS_USE_CLUSTERS = env_bool("REDIS_USE_CLUSTERS", False)
REDIS_CLUSTERS = env_str("REDIS_CLUSTERS", None)
REDIS_CLUSTERS_PASSWORD = env_str("REDIS_CLUSTERS_PASSWORD", None)
PUBSUB_REDIS_URL = env_str("PUBSUB_REDIS_URL", None)
PUBSUB_REDIS_USE_CLUSTERS = env_bool("PUBSUB_REDIS_USE_CLUSTERS", False)
PUBSUB_REDIS_CHANNEL_TYPE = env_str("PUBSUB_REDIS_CHANNEL_TYPE", "pubsub")
PUBSUB_STREAMS_RETENTION_SECONDS = env_int("PUBSUB_STREAMS_RETENTION_SECONDS", 600)

_redis_scheme = "rediss" if REDIS_USE_SSL else "redis"
_redis_auth = ""
if REDIS_PASSWORD:
    _redis_auth = f"{REDIS_USERNAME or ''}:{REDIS_PASSWORD}@"
REDIS_URL = f"{_redis_scheme}://{_redis_auth}{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}"

CELERY_BACKEND = env_str("CELERY_BACKEND", "redis")
CELERY_BROKER_URL = env_str("CELERY_BROKER_URL", None) or REDIS_URL
CELERY_RESULT_BACKEND = (
    CELERY_BROKER_URL if CELERY_BACKEND == "redis" else f"db+postgresql://{DB_USERNAME}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_DATABASE}"
)
CELERY_USE_SENTINEL = env_bool("CELERY_USE_SENTINEL", False)
CELERY_SENTINEL_MASTER_NAME = env_str("CELERY_SENTINEL_MASTER_NAME", None)
CELERY_SENTINEL_PASSWORD = env_str("CELERY_SENTINEL_PASSWORD", None)
CELERY_SENTINEL_SOCKET_TIMEOUT = env_float("CELERY_SENTINEL_SOCKET_TIMEOUT", 0.1)
CELERY_BROKER_VISIBILITY_TIMEOUT = env_int("CELERY_BROKER_VISIBILITY_TIMEOUT", None)
CELERY_BEAT_SCHEDULER_TIME = env_int("CELERY_BEAT_SCHEDULER_TIME", 1)
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_ANNOTATIONS = json.loads(os.environ["CELERY_TASK_ANNOTATIONS"]) if os.environ.get("CELERY_TASK_ANNOTATIONS") else None
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK = env_bool("ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK", True)
# Periodic jobs, each with the switch Dify uses for it.
CELERY_BEAT_SCHEDULE: dict = {}
ENABLE_CLEAN_EMBEDDING_CACHE_TASK = env_bool("ENABLE_CLEAN_EMBEDDING_CACHE_TASK", False)
ENABLE_CLEAN_UNUSED_DATASETS_TASK = env_bool("ENABLE_CLEAN_UNUSED_DATASETS_TASK", False)
ENABLE_DATASETS_QUEUE_MONITOR = env_bool("ENABLE_DATASETS_QUEUE_MONITOR", False)
ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK = env_bool("ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK", False)


def _knowledge_beat() -> dict:
    from datetime import timedelta

    from celery.schedules import crontab

    day = f"*/{CELERY_BEAT_SCHEDULER_TIME}"
    entries = {}
    if ENABLE_CLEAN_EMBEDDING_CACHE_TASK:
        entries["clean_embedding_cache_task"] = {"task": "schedule.clean_embedding_cache_task.clean_embedding_cache_task",
                                                 "schedule": crontab(minute="0", hour="2", day_of_month=day)}
    if ENABLE_CLEAN_UNUSED_DATASETS_TASK:
        entries["clean_unused_datasets_task"] = {"task": "schedule.clean_unused_datasets_task.clean_unused_datasets_task",
                                                 "schedule": crontab(minute="0", hour="3", day_of_month=day)}
    if ENABLE_DATASETS_QUEUE_MONITOR:
        entries["datasets-queue-monitor"] = {"task": "schedule.queue_monitor_task.queue_monitor_task",
                                             "schedule": timedelta(minutes=QUEUE_MONITOR_INTERVAL or 30)}
    if ENABLE_MAIL_CLEAN_DOCUMENT_NOTIFY_TASK:
        entries["mail_clean_document_notify_task"] = {"task": "schedule.mail_clean_document_notify_task.mail_clean_document_notify_task",
                                                      "schedule": crontab(minute="0", hour="10", day_of_week="1")}
    return entries


CELERY_BEAT_SCHEDULE.update(_knowledge_beat())
if ENABLE_CHECK_UPGRADABLE_PLUGIN_TASK and MARKETPLACE_ENABLED:
    from celery.schedules import crontab

    CELERY_BEAT_SCHEDULE["check_upgradable_plugin_task"] = {"task": "plugins.check_upgradable_plugins", "schedule": crontab(minute="*/15")}

# --------------------------------------------------------------------------- logging and sentry
LOG_LEVEL = env_str("LOG_LEVEL", "INFO")
LOG_FILE = env_str("LOG_FILE", None)
LOG_FILE_MAX_SIZE = env_int("LOG_FILE_MAX_SIZE", 20)
LOG_FILE_BACKUP_COUNT = env_int("LOG_FILE_BACKUP_COUNT", 5)
LOG_FORMAT = env_str(
    "LOG_FORMAT", "%(asctime)s.%(msecs)03d %(levelname)s [%(threadName)s] [%(filename)s:%(lineno)d] %(trace_id)s - %(message)s"
)
LOG_DATEFORMAT = env_str("LOG_DATEFORMAT", None)
LOG_TZ = env_str("LOG_TZ", "UTC")
LOG_OUTPUT_FORMAT = env_str("LOG_OUTPUT_FORMAT", "text")
SENTRY_DSN = env_str("SENTRY_DSN", None)
SENTRY_TRACES_SAMPLE_RATE = env_float("SENTRY_TRACES_SAMPLE_RATE", 1.0)
SENTRY_PROFILES_SAMPLE_RATE = env_float("SENTRY_PROFILES_SAMPLE_RATE", 1.0)

_handlers: dict = {"console": {"class": "logging.StreamHandler", "formatter": "default", "filters": ["trace_id"]}}
if LOG_FILE:
    _handlers["file"] = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": LOG_FILE,
        "formatter": "default",
        "maxBytes": (LOG_FILE_MAX_SIZE or 20) * 1024 * 1024,
        "backupCount": LOG_FILE_BACKUP_COUNT,
    }
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"default": {"format": LOG_FORMAT, "datefmt": LOG_DATEFORMAT}},
    "filters": {"trace_id": {"()": "core.logfilters.TraceIdFilter"}},
    "handlers": _handlers,
    "root": {"handlers": list(_handlers), "level": LOG_LEVEL},
}

# --------------------------------------------------------------------------- django
ALLOWED_HOSTS = ["*"]
# Phases 1-12 of the migration answer exactly what Dify 1.20.0 answers, nothing more. DRF, Knox and
# django-allauth (MFA) stay pinned in pyproject.toml but are not installed as apps: they would add
# routes or tables Dify does not have. They are switched on by the HCC customization plan.
INSTALLED_APPS = [
    "django.contrib.postgres",
    "django_celery_beat",
    "core",
    "apps.system",
    "apps.accounts",
    "apps.workspaces",
    "apps.files",
    "apps.applications",
    "apps.datasets",
    "apps.plugins",
    "apps.models",
    "apps.indexing",
    "apps.vdb",
]
MIDDLEWARE = [
    "core.middleware.ApiResponseMiddleware",
]
ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]
# Upload size is checked per file type in the upload views; Django must not stop earlier.
DATA_UPLOAD_MAX_MEMORY_SIZE = None
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
APPEND_SLASH = False

PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]

# Index names are copied from the Dify schema; several are longer than the 30 characters Django
# allows for portability to Oracle. PostgreSQL accepts up to 63, so the portability check is off.
SILENCED_SYSTEM_CHECKS = ["models.E034"]
