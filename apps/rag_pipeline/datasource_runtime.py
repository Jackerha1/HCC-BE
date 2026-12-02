"""Running data sources of a pipeline [Hợp đồng: datasource node outputs, the datasource run stream
events `datasource_processing` / `datasource_completed` / `datasource_error`, and the plugin daemon's
datasource dispatch calls of Dify 1.20.0].

- node_outputs(): what the datasource node of a pipeline run outputs for the run's chosen item.
- run_stream(): /datasource/nodes/<id>/run (draft, published, Service API): lists what a source offers
  (crawled pages, online document pages, drive files) before documents are chosen.
"""

import json
import time
from typing import Any

from apps.datasources import plugin as dp
from apps.plugins.daemon import DaemonError
from apps.workflows import runner
from core.errors import ApiError


def _credentials(tenant_id, data, credential_id: str | None = None) -> dict:
    return dp.default_credential(tenant_id, data.plugin_id, data.provider_name, credential_id)


def _variable_messages(answers: list) -> dict:
    out: dict = {}
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        if answer.get("type") == "variable":
            message = answer.get("message") or {}
            out[message.get("variable_name")] = message.get("variable_value")
    return out


def _local_file(tenant_id, info: dict):
    from apps.workflows.runtime import files as wf_files

    return wf_files.datasource_file(tenant_id, info.get("related_id"))


def node_outputs(services, data, info: dict, item: dict | None = None) -> tuple[dict, list]:
    """Outputs of the datasource node for one chosen item (and the files it produced); `item` is the
    provider declaration when the caller has read it already."""
    tenant_id = services.tenant_id
    kind = data.provider_type
    if kind == "local_file":
        return {"file": _local_file(tenant_id, info), "datasource_type": kind}, []
    if item is None:
        from apps.workflows.runtime.pipeline_nodes import datasource_item

        item = datasource_item(tenant_id, data)
    if kind == "website_crawl":
        icon = dp.icon_url(tenant_id, (dp.declaration_of(item).get("identity") or {}).get("icon"))
        out = {k: info.get(k) for k in ("content", "description", "source_url", "title")}
        return {**out, "datasource_type": kind, "icon": icon}, []
    credentials = _credentials(tenant_id, data, info.get("credential_id"))
    if kind == "online_document":
        page = info.get("page") or {}
        try:
            answers = dp.dispatch(tenant_id, services.user_id, data.plugin_id, data.provider_name,
                                  "datasource/get_online_document_page_content",
                                  {"provider": data.provider_name, "datasource": data.datasource_name, "credentials": credentials,
                                   "page": {"page_id": page.get("page_id"), "type": page.get("type"),
                                            "workspace_id": info.get("workspace_id")}}, item=item)
        except DaemonError as exc:
            raise RuntimeError(f"Failed to transform datasource message: {exc.with_request_id()}") from exc
        return _variable_messages(answers), []
    if kind == "online_drive":
        if not services.extras.get("single_node"):
            # a graph run reads the provider once more before the download (zb pipe:draft-run azure: four daemon
            # calls, the node run on its own two)
            dp.provider(tenant_id, data.plugin_id, data.provider_name)
        try:
            answers = dp.dispatch(tenant_id, services.user_id, data.plugin_id, data.provider_name, "datasource/online_drive_download_file",
                                  {"provider": data.provider_name, "datasource": data.datasource_name, "credentials": credentials,
                                   "request": {"bucket": info.get("bucket"), "id": info.get("id")}}, item=item)
        except DaemonError as exc:
            raise RuntimeError(f"Failed to transform datasource message: {exc.with_request_id()}") from exc
        from apps.workflows.runtime import files as wf_files

        file = wf_files.datasource_blob_file(services, answers, info)
        return {"file": file, "datasource_type": kind}, [file]
    raise RuntimeError(f"Unsupported datasource provider: {kind}")


def browse_all(tenant_id, user_id, data, item: dict, credentials: dict, bucket, prefix: str) -> list[dict]:
    """Every file under a drive folder (folders are browsed in turn)."""
    files: list[dict] = []
    pending = [prefix]
    while pending:
        current = pending.pop(0)
        answers = dp.dispatch(tenant_id, user_id, data.plugin_id, data.provider_name, "datasource/online_drive_browse_files",
                              {"provider": data.provider_name, "datasource": data.datasource_name, "credentials": credentials,
                               "request": {"bucket": bucket, "prefix": current, "max_keys": 1000, "next_page_parameters": None}},
                              item=item)
        for answer in answers:
            for listing in (answer or {}).get("result") or []:
                for entry in listing.get("files") or []:
                    if entry.get("type") == "folder":
                        pending.append(entry.get("id") or "")
                    else:
                        files.append(entry)
    return files


# ------------------------------------------------------------------ the datasource run stream


def _event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _parameters(data, inputs: dict) -> dict:
    """The node's datasource parameters with their {{#rag.<node>.<var>#}} / variable references resolved
    from the run form inputs."""
    out: dict = {}
    for name, value in (data.datasource_parameters or {}).items():
        kind, raw = (value or {}).get("type"), (value or {}).get("value")
        if kind == "variable" and isinstance(raw, list) and raw:
            out[name] = inputs.get(raw[-1])
        elif kind == "mixed" and isinstance(raw, str):
            import re

            out[name] = re.sub(r"\{\{#rag\.[^.#]+\.([^#]+)#\}\}", lambda m: str(inputs.get(m.group(1), "")), raw)
        else:
            out[name] = raw
    for key, value in inputs.items():
        out.setdefault(key, value)
    return out


def run_stream(tenant_id, user_id, node: dict | None, datasource_type: str, inputs: dict, credential_id: str | None):
    """The events of one datasource node run (generator of SSE text)."""
    from apps.workflows.runtime.pipeline_nodes import DatasourceNodeData

    if node is None:
        yield _event({"event": "datasource_error", "error": "Datasource node data not found"})
        return
    data = DatasourceNodeData.model_validate({**(node.get("data") or {}), "type": "datasource"})
    if datasource_type == "local_file" or data.provider_type == "local_file":
        yield _event({"event": "datasource_error", "error": "Unsupported datasource provider: local_file"})
        return
    if datasource_type != "website_crawl":  # a crawl reports its own progress from the plugin's first message
        yield _event({"event": "datasource_processing", "total": 0, "completed": 0})
    started = time.perf_counter()
    try:
        credentials = _credentials(tenant_id, data, credential_id)
        base = {"provider": data.provider_name, "datasource": data.datasource_name, "credentials": credentials}
        if datasource_type == "website_crawl":
            result: Any = None
            for answer in dp.dispatch_stream(tenant_id, user_id, data.plugin_id, data.provider_name, "datasource/get_website_crawl",
                                             {**base, "datasource_parameters": _parameters(data, inputs)}):
                result = (answer or {}).get("result") or {}
                if result.get("status") != "completed":  # progress of the crawl
                    yield _event({"event": "datasource_processing", "total": result.get("total") or 0,
                                  "completed": result.get("completed") or 0})
            result = result or {}
            yield _event({"event": "datasource_completed", "data": result.get("web_info_list") or [], "total": result.get("total") or 0,
                          "completed": result.get("completed") or 0, "time_consuming": round(time.perf_counter() - started, 2)})
        elif datasource_type == "online_document":
            answers = dp.dispatch(tenant_id, user_id, data.plugin_id, data.provider_name, "datasource/get_online_document_pages",
                                  {**base, "datasource_parameters": _parameters(data, inputs)})
            pages = []
            for answer in answers:
                for workspace in (answer or {}).get("result") or []:
                    workspace = dict(workspace)
                    workspace["pages"] = [{**p, "has_children": p.get("has_children")} for p in workspace.get("pages") or []]
                    pages.append({"next_cursor": workspace.pop("next_cursor", None), **workspace})
            yield _event({"event": "datasource_completed", "data": pages, "total": 0, "completed": 0,
                          "time_consuming": round(time.perf_counter() - started, 2)})
        elif datasource_type == "online_drive":
            request = {"bucket": inputs.get("bucket"), "prefix": inputs.get("prefix") or "", "max_keys": inputs.get("max_keys") or 20,
                       "next_page_parameters": inputs.get("next_page_parameters")}
            answers = dp.dispatch(tenant_id, user_id, data.plugin_id, data.provider_name, "datasource/online_drive_browse_files",
                                  {**base, "request": request})
            listing = []
            for answer in answers:
                for item in (answer or {}).get("result") or []:
                    item = dict(item)
                    item["files"] = [{**f, "remote_metadata": f.get("remote_metadata")} for f in item.get("files") or []]
                    listing.append(item)
            yield _event({"event": "datasource_completed", "data": listing, "total": None, "completed": None,
                          "time_consuming": round(time.perf_counter() - started, 2)})
        else:
            raise RuntimeError(f"Unsupported datasource provider: {datasource_type}")
    except DaemonError as exc:
        yield _event({"event": "datasource_error", "error": exc.with_request_id()})
    except (RuntimeError, ApiError, ValueError) as exc:
        yield _event({"event": "datasource_error", "error": getattr(exc, "message", None) or str(exc)})


__all__ = ["node_outputs", "run_stream", "runner"]
