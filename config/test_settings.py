"""Settings for the test suite: a throwaway database (test_<DB_DATABASE>), Redis database 15, files
in a temporary directory, no mail. The overrides must be in place before config.settings is read."""

import os
import tempfile

os.environ["REDIS_DB"] = os.environ.get("TEST_REDIS_DB", "15")
os.environ["STORAGE_TYPE"] = "opendal"
os.environ["OPENDAL_FS_ROOT"] = tempfile.mkdtemp(prefix="hcc-test-storage-")
os.environ["MAIL_TYPE"] = ""
os.environ.setdefault("SECRET_KEY", "test-secret-key")
for _proxy in ("SSRF_PROXY_ALL_URL", "SSRF_PROXY_HTTP_URL", "SSRF_PROXY_HTTPS_URL"):  # tests reach their local servers directly
    os.environ[_proxy] = ""

from .settings import *  # noqa: E402,F403

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
