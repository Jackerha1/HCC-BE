"""Object storage for uploaded files, chosen by STORAGE_TYPE (same variables as Dify).

opendal (OPENDAL_SCHEME=fs) / local   files under OPENDAL_FS_ROOT / STORAGE_LOCAL_PATH
s3                                    S3 or MinIO (S3_ENDPOINT, S3_BUCKET_NAME, ...)
aliyun-oss, tencent-cos, huawei-obs,
baidu-obs, volcengine-tos,
oci-storage, supabase                 their S3-compatible endpoints
azure-blob                            Azure Blob Storage
google-storage                        Google Cloud Storage
"""

import base64
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile


def _s3(bucket, access_key, secret_key, endpoint, region, address_style="auto"):
    from storages.backends.s3 import S3Storage

    options = {
        "bucket_name": bucket,
        "endpoint_url": endpoint or None,
        "region_name": region or None,
        "file_overwrite": True,
        "default_acl": None,
        "querystring_auth": False,
    }
    if access_key:
        options["access_key"] = access_key
    if secret_key:
        options["secret_key"] = secret_key
    if address_style and address_style != "auto":
        options["addressing_style"] = address_style
    return S3Storage(**options)


@lru_cache(maxsize=1)
def backend():
    kind = settings.STORAGE_TYPE
    if kind in ("opendal", "local"):
        if kind == "opendal" and settings.OPENDAL_SCHEME != "fs":
            raise ImproperlyConfigured(f"OPENDAL_SCHEME={settings.OPENDAL_SCHEME} is not supported; use fs or STORAGE_TYPE=s3")
        from django.core.files.storage import FileSystemStorage

        root = settings.OPENDAL_FS_ROOT if kind == "opendal" else settings.STORAGE_LOCAL_PATH
        path = Path(root)
        return FileSystemStorage(location=str(path if path.is_absolute() else settings.BASE_DIR / path))
    if kind == "s3":
        if settings.S3_USE_AWS_MANAGED_IAM:
            return _s3(settings.S3_BUCKET_NAME, None, None, settings.S3_ENDPOINT, settings.S3_REGION, settings.S3_ADDRESS_STYLE)
        return _s3(
            settings.S3_BUCKET_NAME,
            settings.S3_ACCESS_KEY,
            settings.S3_SECRET_KEY,
            settings.S3_ENDPOINT,
            settings.S3_REGION,
            settings.S3_ADDRESS_STYLE,
        )
    if kind in settings.S3_COMPATIBLE_STORAGES:
        return _s3(*settings.S3_COMPATIBLE_STORAGES[kind])
    if kind == "azure-blob":
        from storages.backends.azure_storage import AzureStorage

        return AzureStorage(
            account_name=settings.AZURE_BLOB_ACCOUNT_NAME,
            account_key=settings.AZURE_BLOB_ACCOUNT_KEY,
            azure_container=settings.AZURE_BLOB_CONTAINER_NAME,
            custom_domain=None,
            connection_string=None,
            endpoint_suffix="core.windows.net",
            **({"account_url": settings.AZURE_BLOB_ACCOUNT_URL} if settings.AZURE_BLOB_ACCOUNT_URL else {}),
        )
    if kind == "google-storage":
        from storages.backends.gcloud import GoogleCloudStorage

        credentials = None
        if settings.GOOGLE_STORAGE_SERVICE_ACCOUNT_JSON_BASE64:
            from google.oauth2 import service_account

            info = json.loads(base64.b64decode(settings.GOOGLE_STORAGE_SERVICE_ACCOUNT_JSON_BASE64))
            credentials = service_account.Credentials.from_service_account_info(info)
        return GoogleCloudStorage(bucket_name=settings.GOOGLE_STORAGE_BUCKET_NAME, credentials=credentials, file_overwrite=True)
    raise ImproperlyConfigured(f"STORAGE_TYPE={kind} is not supported")


def save(key: str, data: bytes):
    """Store data under exactly this key, replacing what is there (Django's local storage would
    otherwise pick another name for an existing key)."""
    store = backend()
    if store.exists(key):
        store.delete(key)
    store.save(key, ContentFile(data))


def load(key: str) -> bytes:
    with backend().open(key, "rb") as fh:
        return fh.read()


def exists(key: str) -> bool:
    return backend().exists(key)


def delete(key: str):
    backend().delete(key)
