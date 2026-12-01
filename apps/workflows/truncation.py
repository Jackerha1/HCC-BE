"""Large values in workflow runs (WORKFLOW_VARIABLE_TRUNCATION_*, MAX_VARIABLE_SIZE) [Hợp đồng:
inputs_truncated / outputs_truncated / process_data_truncated of node events and executions,
is_truncated and full_content of draft variables].

Measured on Dify 1.20.0 (flow q, group "truncation"):
- node events and stored node executions of a graph run cut every array longer than
  WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH to that length (at any depth) and flag the part; strings
  are only cut when the whole part is over WORKFLOW_VARIABLE_TRUNCATION_MAX_SIZE bytes; a single-node
  run and workflow_finished keep the whole values
- a draft variable keeps a string cut to WORKFLOW_VARIABLE_TRUNCATION_STRING_LENGTH - 2 characters and
  a value with an over-long array cut like above; the whole value goes to a file named in
  full_content {size_bytes (UTF-8 bytes of the string, or of the compact JSON), length (characters'
  count is not given for a string: null; keys of an object; items of an array), value_type,
  download_url (signed, as_attachment=true)}
- the output inspector previews a string as its first 500 characters and "…"
"""

import json

from django.conf import settings

PREVIEW_CHARS = 500


def cut_arrays(value, limit: int):
    """(value with every list longer than limit cut to limit, whether anything was cut)."""
    if isinstance(value, list):
        cut = len(value) > limit
        items = []
        for item in value[:limit]:
            item, inner = cut_arrays(item, limit)
            cut = cut or inner
            items.append(item)
        return items, cut
    if isinstance(value, dict):
        out, cut = {}, False
        for key, item in value.items():
            out[key], inner = cut_arrays(item, limit)
            cut = cut or inner
        return out, cut
    return value, False


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def cut_strings(value, limit: int):
    if isinstance(value, str):
        return (value[:limit], True) if len(value) > limit else (value, False)
    if isinstance(value, list):
        pairs = [cut_strings(v, limit) for v in value]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    if isinstance(value, dict):
        out, cut = {}, False
        for key, item in value.items():
            out[key], inner = cut_strings(item, limit)
            cut = cut or inner
        return out, cut
    return value, False


def node_part(values):
    """A node event / execution part (inputs, process_data or outputs): (shown value, truncated)."""
    if not isinstance(values, (dict, list)):
        return values, False
    shown, cut = cut_arrays(values, settings.WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH)
    if _size(shown) > settings.WORKFLOW_VARIABLE_TRUNCATION_MAX_SIZE:
        shown, more = cut_strings(shown, settings.WORKFLOW_VARIABLE_TRUNCATION_STRING_LENGTH)
        cut = cut or more
    return shown, cut


def draft_value(value):
    """(kept value, full value or None when nothing was cut) of a draft variable."""
    if isinstance(value, str):
        limit = settings.WORKFLOW_VARIABLE_TRUNCATION_STRING_LENGTH - 2
        if len(value) > limit:  # 99,995 characters and "..." (q, truncation)
            return value[:limit - 3] + "...", value
        return value, None
    if isinstance(value, (dict, list)):
        shown, cut = cut_arrays(value, settings.WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH)
        if cut or _size(value) > settings.MAX_VARIABLE_SIZE:
            return shown, value
    return value, None


def full_content_meta(value, value_type: str) -> dict:
    if isinstance(value, str):
        return {"size_bytes": len(value.encode()), "length": None, "value_type": value_type}
    return {"size_bytes": _size(value), "length": len(value) if isinstance(value, (dict, list)) else None, "value_type": value_type}


def save_full(tenant_id, app_id, user_id, value, value_type: str):
    """Keep a draft variable's whole value as an upload file; the WorkflowDraftVariableFile row."""
    import uuid

    from apps.files.models import UploadFile
    from core import storage

    from .models import WorkflowDraftVariableFile

    data = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    extension = "txt" if isinstance(value, str) else "json"
    key = f"upload_files/{tenant_id}/{uuid.uuid4()}.{extension}"
    storage.save(key, data)
    upload = UploadFile.objects.create(tenant_id=tenant_id, storage_type=settings.STORAGE_TYPE, key=key, name=f"{value_type}.{extension}",
                                       size=len(data), extension=extension,
                                       mime_type="text/plain" if extension == "txt" else "application/json", created_by=user_id,
                                       created_by_role="account")
    meta = full_content_meta(value, value_type)
    return WorkflowDraftVariableFile.objects.create(tenant_id=tenant_id, app_id=app_id, user_id=user_id, upload_file_id=upload.id,
                                                    size=meta["size_bytes"], length=meta["length"], value_type=value_type)


def full_content(file_row) -> dict:
    from core import filesign

    return {"size_bytes": file_row.size, "length": file_row.length, "value_type": file_row.value_type,
            "download_url": filesign.signed_url(file_row.upload_file_id) + "&as_attachment=true"}


def preview(value):
    if isinstance(value, str) and len(value) > PREVIEW_CHARS:
        return value[:PREVIEW_CHARS] + "…"
    if isinstance(value, (dict, list)):
        return cut_arrays(value, settings.WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH)[0]
    return value


def offload(row, part: str, value) -> None:
    """Keep the whole value of a cut node execution part as a file (workflow_node_execution_offload)."""
    import uuid

    from apps.files.models import UploadFile
    from core import storage

    from .models import WorkflowNodeExecutionOffload

    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    key = f"upload_files/{row.tenant_id}/{uuid.uuid4()}.json"
    storage.save(key, data)
    upload = UploadFile.objects.create(tenant_id=row.tenant_id, storage_type=settings.STORAGE_TYPE, key=key, name=f"{part}.json",
                                       size=len(data), extension="json", mime_type="application/json", created_by=row.created_by,
                                       created_by_role=row.created_by_role)
    WorkflowNodeExecutionOffload.objects.update_or_create(node_execution_id=row.id, type=part,
                                                          defaults={"tenant_id": row.tenant_id, "app_id": row.app_id, "file_id": upload.id})


def flags(row) -> dict:
    from .models import WorkflowNodeExecutionOffload

    parts = set(WorkflowNodeExecutionOffload.objects.filter(node_execution_id=row.id).values_list("type", flat=True))
    return {"inputs_truncated": "inputs" in parts, "outputs_truncated": "outputs" in parts,
            "process_data_truncated": "process_data" in parts}
