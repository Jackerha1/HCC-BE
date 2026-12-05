"""Knowledge base routes and jobs that need no model: datasets, economy indexing, segments, metadata,
scheduled cleanups. Shapes and messages are the ones Dify 1.20.0 answers (parity flows k, m, n)."""

import uuid
from datetime import timedelta

import pytest

from apps.datasets.models import Dataset, DatasetAutoDisableLog, DatasetKeywordTable, Document, DocumentSegment, Embedding
from core.timefmt import utcnow

TEXT = (
    "Điều 1. Phạm vi điều chỉnh\n1. Thông tư này quy định về sát hạch, cấp, đổi, cấp lại giấy phép lái xe.\n\n"
    "Điều 2. Đối tượng áp dụng\nThông tư này áp dụng đối với tổ chức, cá nhân có liên quan tới sát hạch giấy phép lái xe."
)


@pytest.fixture(autouse=True)
def _run_on_commit(django_capture_on_commit_callbacks):
    """Indexing starts after the request's transaction commits; in tests that is now."""
    from django.db import transaction

    original = transaction.on_commit
    transaction.on_commit = lambda func, using=None, robust=False: func()
    yield
    transaction.on_commit = original


@pytest.fixture
def owner(make_workspace, console):
    account, tenant = make_workspace()
    console.login(account.email)
    return account, tenant


def _economy_dataset(console):
    file_id = console.upload("/console/api/files/upload", "luat.txt", TEXT.encode(), source="datasets").json()["id"]
    resp = console.post(
        "/console/api/datasets/init",
        {
            "data_source": {
                "type": "upload_file",
                "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": [file_id]}},
            },
            "indexing_technique": "economy",
            "process_rule": {"mode": "automatic"},
            "doc_form": "text_model",
            "doc_language": "Vietnamese",
            "retrieval_model": {"search_method": "keyword_search", "top_k": 3},
        },
    )
    assert resp.status_code == 200, resp.content
    return resp.json()


@pytest.mark.django_db
def test_create_and_duplicate_name(owner, console):
    created = console.post("/console/api/datasets", {"name": "Kho thử"})
    assert created.status_code == 201
    body = created.json()
    assert body["embedding_available"] is None and body["partial_member_list"] is None
    assert body["retrieval_model_dict"]["top_k"] == 2
    again = console.post("/console/api/datasets", {"name": "Kho thử"})
    assert again.status_code == 409 and again.json()["code"] == "dataset_name_duplicate"
    empty = console.post("/console/api/datasets", {"name": ""})
    assert empty.status_code == 422
    listing = console.get("/console/api/datasets", page=1, limit=30, keyword="Kho").json()
    assert listing["total"] == 1 and listing["data"][0]["knowledge_fs_upgrade"]["block_reason"] == "feature_disabled"


@pytest.mark.django_db
def test_default_process_rule_and_settings(owner, console):
    rule = console.get("/console/api/datasets/process-rule").json()
    assert rule["mode"] == "custom" and rule["rules"]["segmentation"] == {"separator": "\n", "max_tokens": 1024, "chunk_overlap": 50}
    assert rule["limits"] == {"indexing_max_segmentation_tokens_length": 4000}
    assert console.get("/console/api/datasets/retrieval-setting").json() == {
        "retrieval_method": ["semantic_search", "full_text_search", "hybrid_search"]
    }
    names = [f["name"] for f in console.get("/console/api/datasets/metadata/built-in").json()["fields"]]
    assert names == ["document_name", "uploader", "upload_date", "last_update_date", "source"]


@pytest.mark.django_db
def test_economy_document_indexes_keywords_and_searches(owner, console):
    init = _economy_dataset(console)
    dataset_id = init["dataset"]["id"]
    assert init["dataset"]["name"] == "luat.txt..."
    document = Document.objects.get(dataset_id=dataset_id)
    assert document.indexing_status == "completed"
    segments = list(DocumentSegment.objects.filter(document_id=document.id).order_by("position"))
    assert segments[0].content.startswith("Điều 1. Phạm vi điều chỉnh")
    assert all(s.keywords for s in segments)
    assert DatasetKeywordTable.objects.filter(dataset_id=dataset_id).exists()
    hits = console.post(
        f"/console/api/datasets/{dataset_id}/hit-testing",
        {"query": "đối tượng áp dụng tổ chức cá nhân", "retrieval_model": {"search_method": "keyword_search", "top_k": 3}},
    )
    assert hits.status_code == 200
    assert hits.json()["records"] and all(r["score"] == 0.0 for r in hits.json()["records"])
    queries = console.get(f"/console/api/datasets/{dataset_id}/queries", page=1, limit=10).json()
    assert queries["data"][0]["queries"] == [
        {"content": "đối tượng áp dụng tổ chức cá nhân", "content_type": "text_query", "file_info": None}
    ]


@pytest.mark.django_db
def test_document_cut_again_with_new_chunk_settings(owner, console):
    init = _economy_dataset(console)
    dataset_id = init["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    before = DocumentSegment.objects.filter(document_id=document.id).count()
    rule = {
        "mode": "custom",
        "rules": {
            "pre_processing_rules": [{"id": "remove_extra_spaces", "enabled": True}, {"id": "remove_urls_emails", "enabled": False}],
            "segmentation": {"separator": "\n", "max_tokens": 60, "chunk_overlap": 0},
        },
        "summary_index_setting": None,
    }
    resp = console.post(
        f"/console/api/datasets/{dataset_id}/documents",
        {
            "original_document_id": str(document.id),
            "doc_form": "text_model",
            "doc_language": "Vietnamese",
            "indexing_technique": "economy",
            "process_rule": rule,
            "retrieval_model": {"search_method": "keyword_search", "top_k": 3},
            "summary_index_setting": None,
        },
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert [d["id"] for d in body["documents"]] == [str(document.id)] and body["batch"] == init["batch"]
    document.refresh_from_db()
    assert document.indexing_status == "completed" and document.created_from == "web"
    assert Document.objects.filter(dataset_id=dataset_id).count() == 1
    after = DocumentSegment.objects.filter(document_id=document.id).count()
    assert after > before
    used = console.get("/console/api/datasets/process-rule", document_id=str(document.id)).json()
    assert used["rules"]["segmentation"]["max_tokens"] == 60

    assert console.patch(f"/console/api/datasets/{dataset_id}/documents/status/disable/batch?document_id={document.id}").status_code == 200
    again = {"original_document_id": str(document.id), "process_rule": rule}
    refused = console.post(f"/console/api/datasets/{dataset_id}/documents", again)
    assert refused.status_code == 400 and refused.json()["message"] == "Document is not available"


@pytest.mark.django_db
def test_segment_edit_disable_and_delete(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    base = f"/console/api/datasets/{dataset_id}/documents/{document.id}"
    added = console.post(f"{base}/segment", {"content": "Đoạn thêm tay.", "keywords": ["thêm tay"]}).json()
    assert added["doc_form"] == "text_model" and added["data"]["keywords"] == ["thêm tay"]
    segment_id = added["data"]["id"]
    assert console.patch(f"{base}/segments/{segment_id}", {"content": ""}).json()["message"] == "Content is empty"
    assert console.patch(f"{base}/segment/disable?segment_id={segment_id}").json() == {"result": "success"}
    assert DocumentSegment.objects.get(id=segment_id).enabled is False
    assert console.delete(f"{base}/segments/{segment_id}").status_code == 204
    missing = console.delete(f"{base}/segments/{segment_id}")
    assert missing.status_code == 404 and missing.json()["message"] == "Segment not found."


@pytest.mark.django_db
def test_metadata_fields_and_built_in(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    base = f"/console/api/datasets/{dataset_id}"
    field = console.post(f"{base}/metadata", {"type": "string", "name": "so_hieu"})
    assert field.status_code == 201
    assert console.post(f"{base}/metadata", {"type": "string", "name": "so_hieu"}).json()["message"] == "Metadata name already exists."
    built_in = console.post(f"{base}/metadata", {"type": "string", "name": "document_name"}).json()
    assert built_in["message"] == "Metadata name already exists in Built-in fields."
    console.post(
        f"{base}/documents/metadata",
        {
            "operation_data": [
                {
                    "document_id": str(document.id),
                    "metadata_list": [{"id": field.json()["id"], "name": "so_hieu", "value": "12/2025/TT-BCA"}],
                }
            ]
        },
    )
    assert console.post(f"{base}/metadata/built-in/enable").status_code == 204
    document.refresh_from_db()
    assert document.doc_metadata["so_hieu"] == "12/2025/TT-BCA" and document.doc_metadata["document_name"] == "luat.txt"
    listed = console.get(f"{base}/metadata").json()
    assert listed["built_in_field_enabled"] is True and listed["doc_metadata"][0]["count"] == 1
    console.post(f"{base}/metadata/built-in/disable")
    document.refresh_from_db()
    assert document.doc_metadata == {"so_hieu": "12/2025/TT-BCA"}


@pytest.mark.django_db
def test_batch_metadata_partial_update_keeps_the_fields_not_sent(owner, console):
    from apps.datasets.models import DatasetMetadataBinding

    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    base = f"/console/api/datasets/{dataset_id}"
    number, year = (console.post(f"{base}/metadata", {"type": t, "name": n}).json() for t, n in (("string", "so_hieu"), ("number", "nam")))

    def save(partial, *items):
        operation = {"document_id": str(document.id), "partial_update": partial, "metadata_list": list(items)}
        assert console.post(f"{base}/documents/metadata", {"operation_data": [operation]}).status_code == 204
        document.refresh_from_db()
        bound = DatasetMetadataBinding.objects.filter(document_id=document.id).values_list("metadata_id", flat=True)
        return document.doc_metadata, set(bound)

    item = lambda field, value: {"id": field["id"], "name": field["name"], "type": field["type"], "value": value}  # noqa: E731
    both = save(False, item(number, "GPLX-2026"), item(year, 2026))
    assert both == ({"so_hieu": "GPLX-2026", "nam": 2026}, {uuid.UUID(number["id"]), uuid.UUID(year["id"])})
    assert save(True, item(number, "GPLX-2026-01")) == ({"so_hieu": "GPLX-2026-01", "nam": 2026}, both[1])
    assert save(False, item(number, "GPLX-2026-02")) == ({"so_hieu": "GPLX-2026-02"}, {uuid.UUID(number["id"])})


@pytest.mark.django_db
def test_settings_save_keyword_number_summary_and_embedding_model(owner, console, monkeypatch):
    from apps.datasets import tasks

    account, tenant = owner
    dataset = Dataset.objects.create(
        tenant_id=tenant.id, name="KB", created_by=account.id, indexing_technique="high_quality",
        embedding_model="embed-a", embedding_model_provider="langgenius/openai/openai",
    )  # fmt: skip
    jobs = []
    monkeypatch.setattr(tasks.deal_dataset_vector_index_task, "delay", lambda *args: jobs.append(args))
    summary = {"enable": True, "model_name": "gpt-4o-mini", "model_provider_name": "langgenius/openai/openai", "summary_prompt": "Tóm tắt"}
    settings_body = {
        "name": "KB", "indexing_technique": "high_quality", "keyword_number": 25, "summary_index_setting": summary,
        "embedding_model": "embed-a", "embedding_model_provider": "langgenius/openai/openai",
    }  # fmt: skip
    saved = console.patch(f"/console/api/datasets/{dataset.id}", settings_body).json()
    assert saved["keyword_number"] == 25 and saved["summary_index_setting"] == summary and jobs == []

    other = {**settings_body, "embedding_model": "embed-b", "summary_index_setting": {**summary, "enable": False}}
    saved = console.patch(f"/console/api/datasets/{dataset.id}", other).json()
    dataset.refresh_from_db()
    assert saved["embedding_model"] == "embed-b" and saved["summary_index_setting"]["enable"] is False
    assert dataset.collection_binding_id is not None and jobs == [(str(dataset.id), "update")]


@pytest.mark.django_db
def test_status_batch_rejects_unknown_action(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    resp = console.patch(f"/console/api/datasets/{dataset_id}/documents/status/bogus/batch?document_id={document.id}")
    assert resp.status_code == 400
    assert resp.json()["message"] == "Invalid action: bogus. Must be one of ['enable', 'disable', 'archive', 'un_archive']"
    paused = console.patch(f"/console/api/datasets/{dataset_id}/documents/{document.id}/processing/pause")
    assert paused.json()["message"] == "Cannot pause completed document."


@pytest.mark.django_db
def test_clean_embedding_cache_drops_old_rows(settings):
    from apps.datasets.schedule import clean_embedding_cache_task

    old = Embedding.objects.create(hash="a" * 64, embedding=b"x", model_name="m", provider_name="p")
    Embedding.objects.filter(id=old.id).update(created_at=utcnow() - timedelta(days=settings.PLAN_SANDBOX_CLEAN_DAY_SETTING + 1))
    Embedding.objects.create(hash="b" * 64, embedding=b"x", model_name="m", provider_name="p")
    assert clean_embedding_cache_task() == 1
    assert list(Embedding.objects.values_list("hash", flat=True)) == ["b" * 64]


@pytest.mark.django_db
def test_unused_dataset_documents_are_disabled_and_logged(owner, console, settings):
    from apps.datasets.schedule import clean_unused_datasets_task, mail_clean_document_notify_task

    dataset_id = _economy_dataset(console)["dataset"]["id"]
    long_ago = utcnow() - timedelta(days=settings.PLAN_SANDBOX_CLEAN_DAY_SETTING + 1)
    Dataset.objects.filter(id=dataset_id).update(created_at=long_ago)
    Document.objects.filter(dataset_id=dataset_id).update(updated_at=long_ago)
    assert clean_unused_datasets_task() == 1
    assert Document.objects.get(dataset_id=dataset_id).enabled is False
    assert DatasetAutoDisableLog.objects.filter(dataset_id=dataset_id, notified=False).count() == 1
    assert mail_clean_document_notify_task() == 1
    assert DatasetAutoDisableLog.objects.get(dataset_id=dataset_id).notified is True


@pytest.mark.django_db
def test_document_disable_and_archive_turn_segments_off(owner, console):
    account, _ = owner
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    base = f"/console/api/datasets/{dataset_id}/documents/status"
    assert console.patch(f"{base}/disable/batch?document_id={document.id}").status_code == 200
    segments = DocumentSegment.objects.filter(document_id=document.id)
    assert all(not s.enabled and s.disabled_at and s.disabled_by == account.id for s in segments)
    console.patch(f"{base}/enable/batch?document_id={document.id}")
    assert all(s.enabled and s.disabled_at is None and s.disabled_by is None for s in segments.all())
    console.patch(f"{base}/archive/batch?document_id={document.id}")
    assert all(not s.enabled and s.disabled_at and s.disabled_by is None for s in segments.all())
    listed = console.get(f"/console/api/datasets/{dataset_id}/documents", page=1, limit=20).json()["data"]
    assert listed[0]["doc_metadata"] == []
    console.post(f"/console/api/datasets/{dataset_id}/metadata/built-in/enable")
    document.refresh_from_db()
    assert not document.doc_metadata  # an archived document keeps no built-in values ...
    listed = console.get(f"/console/api/datasets/{dataset_id}/documents", page=1, limit=20).json()["data"]
    assert [m["name"] for m in listed[0]["doc_metadata"]] == ["document_name", "uploader", "upload_date", "last_update_date", "source"]
    console.patch(f"{base}/un_archive/batch?document_id={document.id}")
    assert all(s.enabled for s in segments.all())


@pytest.mark.django_db
def test_metadata_fields_listed_in_storage_order(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    base = f"/console/api/datasets/{dataset_id}/metadata"
    ids = [console.post(base, {"type": "string", "name": name}).json()["id"] for name in ("so_hieu", "nam", "hieu_luc")]
    assert [m["name"] for m in console.get(base).json()["doc_metadata"]] == ["so_hieu", "nam", "hieu_luc"]
    console.patch(f"{base}/{ids[1]}", {"name": "nam_ban_hanh"})
    assert [m["name"] for m in console.get(base).json()["doc_metadata"]] == ["so_hieu", "hieu_luc", "nam_ban_hanh"]


@pytest.mark.django_db
def test_summary_status_counts_segments_and_keyword_edit_keeps_editor(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    base = f"/console/api/datasets/{dataset_id}/documents/{document.id}"
    status = console.get(f"{base}/summary-status").json()
    count = DocumentSegment.objects.filter(document_id=document.id).count()
    assert status["total_segments"] == count and status["summary_status"]["not_started"] == count
    segment = DocumentSegment.objects.filter(document_id=document.id).order_by("position").first()
    edited = console.patch(f"{base}/segments/{segment.id}", {"content": segment.content, "keywords": ["phạm vi"]}).json()["data"]
    assert edited["keywords"] == ["phạm vi"] and edited["updated_by"] is None


@pytest.mark.django_db
def test_dataset_lists_built_in_fields_while_enabled(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    console.post(f"/console/api/datasets/{dataset_id}/metadata", {"type": "string", "name": "so_hieu"})
    console.post(f"/console/api/datasets/{dataset_id}/metadata/built-in/enable")
    fields = console.get(f"/console/api/datasets/{dataset_id}").json()["doc_metadata"]
    assert [f["name"] for f in fields] == ["so_hieu", "document_name", "uploader", "upload_date", "last_update_date", "source"]
    assert {f["id"] for f in fields[1:]} == {"built-in"}


@pytest.mark.django_db
def test_batch_document_delete_cleans_segments_and_keywords(owner, console):
    dataset_id = _economy_dataset(console)["dataset"]["id"]
    document = Document.objects.get(dataset_id=dataset_id)
    assert DocumentSegment.objects.filter(document_id=document.id).exists()
    assert console.delete(f"/console/api/datasets/{dataset_id}/documents?document_id={document.id}").status_code == 204
    assert not Document.objects.filter(id=document.id).exists()
    assert not DocumentSegment.objects.filter(document_id=document.id).exists()
    table = DatasetKeywordTable.objects.get(dataset_id=dataset_id).keyword_table
    assert not any((table if isinstance(table, dict) else {}).get("__data__", {}).get("table", {}).values())


@pytest.mark.django_db
def test_external_test_fails_when_the_service_does_not_know_the_id(owner, console, monkeypatch):
    import httpx

    from apps.datasets import external
    from apps.datasets.models import DatasetQuery

    answers = iter([
        httpx.Response(200, json={"records": []}),
        httpx.Response(404, json={"error_code": 2001, "error_msg": "The knowledge does not exist"}),
    ])
    monkeypatch.setattr(external, "call_retrieval", lambda settings_, payload: next(answers))
    api = console.post(
        "/console/api/datasets/external-knowledge-api", {"name": "ngoai", "settings": {"endpoint": "http://kb.test", "api_key": "k"}}
    )
    assert api.status_code == 201, api.content
    retrieval = {"top_k": 4, "score_threshold": 0.5, "score_threshold_enabled": False}
    created = console.post(
        "/console/api/datasets/external",
        {
            "name": "kho ngoai",
            "external_knowledge_api_id": api.json()["id"],
            "external_knowledge_id": "khong-co",
            "external_retrieval_model": retrieval,
        },
    )
    assert created.status_code == 201, created.content
    dataset_id = created.json()["id"]
    test_body = {"query": "Hạng B1", "external_retrieval_model": retrieval}
    resp = console.post(f"/console/api/datasets/{dataset_id}/external-hit-testing", test_body)
    assert resp.status_code == 500 and resp.json()["code"] == "internal_server_error"
    assert not DatasetQuery.objects.filter(dataset_id=dataset_id).exists()
