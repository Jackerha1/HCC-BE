"""Inner API routes of data sources (/inner/api/invoke/datasource, /inner/api/datasource-credentials/default).

The plugin daemon 0.6.15 calls neither (no backwards invocation of these kinds), so no traffic of
Dify could be recorded: they answer like the other inner routes ({"data", "error"}), with the
workspace's default credential of a datasource provider and a datasource call made with it.
"""

from apps.plugins.daemon import DaemonError
from apps.plugins.inner import _answer, _failed, inner

from . import plugin as dp


@inner
def datasource_default_credentials(request, body):
    tenant_id = body.get("tenant_id")
    try:
        plugin_id, name = dp.split_provider_id(body.get("provider") or body.get("provider_id") or "")
    except ValueError as exc:
        return _failed(str(exc))
    return _answer({"credentials": dp.default_credential(tenant_id, plugin_id, name, body.get("credential_id"))})


OPERATIONS = {"website_crawl": "datasource/get_website_crawl", "online_document_pages": "datasource/get_online_document_pages",
              "online_document_page_content": "datasource/get_online_document_page_content",
              "online_drive_browse_files": "datasource/online_drive_browse_files",
              "online_drive_download_file": "datasource/online_drive_download_file"}


@inner
def invoke_datasource(request, body):
    tenant_id, user_id = body.get("tenant_id"), body.get("user_id")
    try:
        plugin_id, name = dp.split_provider_id(body.get("provider") or "")
    except ValueError as exc:
        return _failed(str(exc))
    path = OPERATIONS.get(body.get("operation") or body.get("datasource_type") or "")
    if path is None:
        return _failed("Unsupported datasource operation")
    data = {k: v for k, v in body.items() if k not in ("tenant_id", "user_id", "provider", "operation", "datasource_type", "credential_id")}
    data.update(provider=name, credentials=dp.default_credential(tenant_id, plugin_id, name, body.get("credential_id")))
    try:
        return _answer(dp.dispatch(tenant_id, user_id, plugin_id, name, path, data))
    except DaemonError as exc:
        return _failed(exc.with_request_id())
