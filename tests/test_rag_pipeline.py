"""RAG pipeline pieces that do not need the plugin daemon or the model: knowledge base naming, empty and
DSL-made knowledge bases, DSL import statuses and confirmation, input fields, knowledge-index previews,
customized templates, datasource credential masking. The HTTP contracts themselves are checked by the
parity flows za-rag-pipeline and zb-datasources."""

from types import SimpleNamespace

import pytest
import yaml

from apps.datasets.models import Dataset
from apps.datasources import plugin as dp
from apps.rag_pipeline import indexing, service, templates
from apps.rag_pipeline.models import Pipeline, PipelineCustomizedTemplate

GRAPH = {"nodes": [
    {"id": "file", "type": "custom", "data": {"type": "datasource", "title": "File", "provider_type": "local_file",
                                             "plugin_id": "langgenius/file", "provider_name": "file"}},
    {"id": "kb", "type": "custom", "data": {"type": "knowledge-index", "title": "KB", "chunk_structure": "hierarchical_model",
                                           "index_chunk_variable_selector": ["file", "file"], "indexing_technique": "economy",
                                           "keyword_number": 10,
                                           "retrieval_model": {"search_method": "keyword_search", "top_k": 3, "score_threshold": 0.5,
                                                               "score_threshold_enabled": False}}},
], "edges": []}


def _dsl(version="0.1.0", name="Văn bản pháp luật"):
    return yaml.safe_dump({"version": version, "kind": "rag_pipeline", "rag_pipeline": {"name": name, "icon": "📙"},
                           "workflow": {"graph": GRAPH, "features": {}, "environment_variables": [], "conversation_variables": [],
                                        "rag_pipeline_variables": [{"variable": "delimiter", "belong_to_node_id": "shared",
                                                                    "type": "text-input",
                                                                    "label": "Delimiter", "required": True, "default_value": "\\n\\n"}]}},
                          allow_unicode=True)


@pytest.fixture
def owner(make_workspace):
    account, tenant = make_workspace()
    return account, tenant


def test_empty_dataset_names_count_up(owner):
    account, tenant = owner
    first = service.create_empty(tenant.id, account.id)
    second = service.create_empty(tenant.id, account.id)
    assert (first.name, second.name) == ("Untitled 1", "Untitled 2")
    assert first.runtime_mode == "rag_pipeline" and Pipeline.objects.filter(id=first.pipeline_id).exists()
    answer = service.dataset_answer(first, with_permissions=False)
    assert answer["permission_keys"] == [] and "partial_member_list" not in answer and answer["is_published"] is False


def test_dsl_import_makes_dataset_with_index_settings(owner):
    account, tenant = owner
    status, answer = service.import_dsl(tenant.id, account.id, mode="yaml-content", yaml_content=_dsl(), create_dataset=True)
    assert status == 200 and answer["status"] == "completed" and answer["imported_dsl_version"] == "0.1.0"
    dataset = Dataset.objects.get(id=answer["dataset_id"])
    assert dataset.name == "Văn bản pháp luật 1"
    assert (dataset.chunk_structure, dataset.indexing_technique, dataset.embedding_model) == ("hierarchical_model", "economy", None)
    pipeline = Pipeline.objects.get(id=answer["pipeline_id"])
    exported = yaml.safe_load(service.export_dsl(pipeline))
    assert exported["kind"] == "rag_pipeline" and exported["rag_pipeline"]["name"] == dataset.name
    variable = exported["workflow"]["rag_pipeline_variables"][0]
    assert variable["allowed_file_extensions"] == [] and variable["allowed_file_types"] is None


def test_dsl_import_statuses_and_confirm(owner):
    account, tenant = owner
    assert service.import_dsl(tenant.id, account.id, mode="yaml-content",
                              yaml_content=_dsl("0.0.9"))[1]["status"] == "completed-with-warnings"
    status, pending = service.import_dsl(tenant.id, account.id, mode="yaml-content", yaml_content=_dsl("9.9.9"))
    assert status == 202 and pending["status"] == "pending" and pending["dataset_id"] is None
    status, confirmed = service.confirm_import(tenant.id, account.id, pending["id"])
    assert status == 200 and confirmed["status"] == "completed"
    status, failed = service.confirm_import(tenant.id, account.id, pending["id"])
    assert status == 400 and failed["error"] == "Import information expired or does not exist"
    status, bad = service.import_dsl(tenant.id, account.id, mode="yaml-content", yaml_content="version: 0.1.0\nkind: app\n")
    assert status == 400 and bad["error"] == "Missing rag_pipeline data in YAML content"


def test_dsl_import_reports_the_plugins_the_workspace_lacks(owner, monkeypatch):
    from apps.workflows import dsl

    account, tenant = owner
    need = {"type": "marketplace", "value": {"marketplace_plugin_unique_identifier": "hcc/chia-doan:0.0.1@abc"}}
    have = {"type": "marketplace", "value": {"marketplace_plugin_unique_identifier": "langgenius/file:0.0.1@dify"}}
    doc = yaml.safe_load(_dsl())
    doc["dependencies"] = [need, have]
    monkeypatch.setattr(dsl, "leaked", lambda tenant_id, deps: [d for d in deps if d is not None and d == need])
    status, answer = service.import_dsl(tenant.id, account.id, mode="yaml-content", yaml_content=yaml.safe_dump(doc), create_dataset=True)
    assert status == 200
    pipeline = Pipeline.objects.get(id=answer["pipeline_id"])
    assert service.check_dependencies(pipeline) == {"leaked_dependencies": [need]}
    empty = service.create_empty(tenant.id, account.id)
    assert service.check_dependencies(Pipeline.objects.get(id=empty.pipeline_id)) == {"leaked_dependencies": []}


@pytest.mark.django_db
def test_import_without_a_pipeline_makes_a_knowledge_base(owner, console):
    account, _tenant = owner
    console.login(account.email)
    resp = console.post("/console/api/rag/pipelines/imports", {"mode": "yaml-content", "yaml_content": _dsl()})
    assert resp.status_code == 200, resp.content
    answer = resp.json()
    dataset = Dataset.objects.get(id=answer["dataset_id"])
    assert str(dataset.pipeline_id) == answer["pipeline_id"] and dataset.runtime_mode == "rag_pipeline"
    again = console.post("/console/api/rag/pipelines/imports",
                         {"mode": "yaml-content", "yaml_content": _dsl(), "pipeline_id": answer["pipeline_id"]}).json()
    assert again["dataset_id"] == answer["dataset_id"] and Dataset.objects.filter(pipeline_id=answer["pipeline_id"]).count() == 1


def test_knowledge_index_previews():
    text = SimpleNamespace(chunk_structure="text_model")
    assert indexing.preview(text, ["a", "b"]) == {"chunk_structure": "text_model", "preview": [{"content": "a"}, {"content": "b"}],
                                                  "qa_preview": [], "total_segments": 2}
    assert indexing.preview(text, {"general_chunks": ["x"]})["total_segments"] == 1
    tree = SimpleNamespace(chunk_structure="hierarchical_model")
    shown = indexing.preview(tree, {"parent_mode": "paragraph", "parent_child_chunks": [{"parent_content": "P", "child_contents": ["c1",
                                                                                                                                   "c2"]}]})
    assert shown["preview"] == [{"content": "P", "child_chunks": ["c1", "c2"]}] and shown["parent_mode"] == "paragraph"
    qa = SimpleNamespace(chunk_structure="qa_model")
    assert indexing.preview(qa, {"qa_chunks": [{"question": "q", "answer": "a"}]})["qa_preview"] == [{"question": "q", "answer": "a"}]
    chunks = indexing.to_chunks(tree, {"parent_child_chunks": [{"parent_content": "P", "child_contents": ["c1"]}]})
    assert chunks[0].content == "P" and [c.content for c in chunks[0].children] == ["c1"]


def test_built_in_templates_are_valid_dsl():
    for item in templates.listing():
        detail = templates.detail(item["id"])
        doc = yaml.safe_load(detail["export_data"])
        assert doc["kind"] == "rag_pipeline" and doc["version"] == "0.1.0"
        types = [n["data"]["type"] for n in doc["workflow"]["graph"]["nodes"]]
        assert types[0] == "datasource" and types[-1] == "knowledge-index"
    assert templates.detail("00000000-0000-0000-0000-000000000000") is None


def test_customized_template_routes(owner, console):
    account, tenant = owner
    console.login(account.email)
    row = PipelineCustomizedTemplate.objects.create(tenant_id=tenant.id, name="Mẫu", description="", chunk_structure="text_model",
                                                    icon={"icon": "📙", "icon_type": "emoji", "icon_background": "#FFEAD5"}, position=1,
                                                    yaml_content=_dsl(), install_count=0, language="en-US", created_by=account.id)
    base = f"/console/api/rag/pipeline/customized/templates/{row.id}"
    assert console.patch(base, {"name": ""}).status_code == 422
    assert console.patch(base, {"name": "Mẫu mới", "description": "x"}).status_code == 204
    assert console.post(base).json()["data"] == row.yaml_content
    listed = console.get("/console/api/rag/pipeline/templates", type="customized").json()["pipeline_templates"]
    assert [t["name"] for t in listed] == ["Mẫu mới"] and listed[0]["icon"]["icon_url"] is None
    assert console.delete(base).status_code == 204
    assert console.delete(base).json()["message"] == "Customized pipeline template not found."


def test_datasource_masks():
    assert dp.mask_client("parity-client") == "pa*********nt"
    assert dp.mask_client("abc") == "***"
    assert dp.split_provider_id("langgenius/gitlab_datasource/gitlab") == ("langgenius/gitlab_datasource", "gitlab")
    with pytest.raises(ValueError):
        dp.split_provider_id("gitlab")


def test_plugin_tool_parameters_take_their_declared_types(settings):
    from graphon.file import File, FileTransferMethod, FileType

    from apps.tools import runtime as rt
    from apps.workflows.runtime import files as wf_files

    declared = [{"name": "n", "type": "number"}, {"name": "b", "type": "boolean"}, {"name": "s", "type": "string"},
                {"name": "f", "type": "file"}]
    settings.INTERNAL_FILES_URL = "http://host.docker.internal:8000"
    upload_id = "0193a7c0-0000-7000-8000-0000000000b1"
    file = File(file_type=FileType.CUSTOM, transfer_method=FileTransferMethod.LOCAL_FILE, reference=wf_files.reference(upload_id),
                filename="a.txt", extension=".txt", mime_type="text/plain", size=3)
    cast = rt.cast_parameters(declared, {"n": "0", "b": "True", "s": 5, "f": file, "x": "kept"})
    assert (cast["n"], cast["b"], cast["s"], cast["x"]) == (0, True, "5", "kept")
    assert cast["f"]["filename"] == "a.txt"
    assert cast["f"]["url"].startswith(f"http://host.docker.internal:8000/files/{upload_id}/file-preview?timestamp=")


def test_required_pipeline_field_is_refused_even_with_a_default():
    from apps.workflows import runner

    spec = SimpleNamespace(root_node_id="file", inputs={}, pipeline={"variables": [
        {"variable": "delimiter", "belong_to_node_id": "shared", "required": True, "default_value": "\\n\\n"}]})
    with pytest.raises(runner.InputError, match="delimiter is required in input form"):
        runner.pipeline_inputs(spec)


def test_transform_graph_uses_the_plugins_of_its_structure():
    from apps.rag_pipeline import transform

    dataset = SimpleNamespace(indexing_technique="high_quality", keyword_number=10, embedding_model="m", embedding_model_provider="p",
                              retrieval_model={"search_method": "semantic_search", "top_k": 3, "score_threshold": 0,
                                               "reranking_enable": False,
                                               "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""}})
    for structure, plugins in transform.PLUGINS.items():
        graph = transform.graph_for(dataset, structure)
        used = {n["data"]["provider_id"].rsplit("/", 1)[0] for n in graph["nodes"] if n["data"]["type"] == "tool"}
        assert used == set(plugins) and all(p in transform.BUNDLED for p in plugins)
        knowledge = graph["nodes"][-1]["data"]
        assert knowledge["chunk_structure"] == structure and knowledge["retrieval_model"]["reranking_model"] is None
        assert len(graph["edges"]) == len(graph["nodes"]) - 1
    assert all((transform.PACKAGES / name).exists() for _, name in transform.BUNDLED.values())


def test_datasource_declarations_as_dify_shows_them():
    from apps.datasets.services import normalized_retrieval
    from apps.plugins.entities import datasource_provider
    from apps.rag_pipeline.views import resolve_schema_refs

    shown = datasource_provider({"identity": {"label": {"en_US": "GitLab"}}, "credentials_schema": [{"label": {"en_US": "Token"}}],
                                 "oauth_schema": None, "provider_type": "online_document", "datasources": [{"identity": {}}]})
    assert "datasources" not in shown and shown["identity"]["label"]["ja_JP"] == "GitLab"
    assert shown["credentials_schema"][0]["label"]["pt_BR"] == "Token" and shown["oauth_schema"] is None
    resolved = resolve_schema_refs({"properties": {"file": {"$ref": "https://dify.ai/schemas/v1/file.json"}}})
    assert resolved["properties"]["file"]["title"] == "File" and "$ref" not in resolved["properties"]["file"]
    kept = normalized_retrieval({"search_method": "semantic_search", "top_k": 3, "score_threshold": 0})
    assert kept["reranking_model"] is None and kept["score_threshold"] == 0.0 and isinstance(kept["score_threshold"], float)
    sent = normalized_retrieval({"reranking_model": {"reranking_provider_name": "p"}})
    assert sent["reranking_model"] == {"reranking_provider_name": "p", "reranking_model_name": ""}
