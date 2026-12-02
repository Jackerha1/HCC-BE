"""Steps shared by the RAG pipeline flow drivers (za-rag-pipeline, zb-datasources).

Pipelines are written by the drivers themselves in the DSL shape the console stores [Hợp đồng: DSL
0.1.0, kind rag_pipeline, node types datasource and knowledge-index, the `rag.<node>.<var>` and
`rag.shared.<var>` variable namespaces]. Dify's built-in templates are Dify-authored content: HCC-BE
ships its own, so the flows only read the template list and one template (compared by shape) and
build every pipeline they run from their own DSL.

Chunking runs in the chunker tool plugins of dify-official-plugins (Apache-2.0), packaged and signed
with the harness key like the Phase 7 plugins (HCC/plugin-packages).
"""

import yaml

from .flowsteps import OAI_PROVIDER
from .wf import Graph

R = "/console/api/rag"
D = "/console/api/datasets"
GENERAL_PACKAGE = "langgenius-general_chunker_0.0.16.signed.difypkg"
PARENT_PACKAGE = "langgenius-parentchild_chunker_0.0.15.signed.difypkg"
GENERAL_PROVIDER = "langgenius/general_chunker/general_chunker"
PARENT_PROVIDER = "langgenius/parentchild_chunker/parentchild_chunker"
EMBEDDING = {"embedding_model": "baai/bge-m3", "embedding_model_provider": OAI_PROVIDER}
FILE_EXTENSIONS = ["txt", "markdown", "md", "html", "csv", "docx", "pdf"]


def local_file_node(g: Graph, node_id: str = "file", title: str = "File") -> str:
    return g.node(node_id, "datasource", title, datasource_label="File", datasource_name="upload-file", datasource_parameters={},
                  datasource_configurations={}, plugin_id="langgenius/file", provider_name="file", provider_type="local_file",
                  fileExtensions=FILE_EXTENSIONS)


def plugin_datasource_node(g: Graph, node_id: str, title: str, plugin_id: str, provider: str, name: str, provider_type: str,
                           parameters: dict | None = None) -> str:
    return g.node(node_id, "datasource", title, datasource_label=title, datasource_name=name, datasource_parameters=parameters or {},
                  datasource_configurations={}, plugin_id=plugin_id, provider_name=provider, provider_type=provider_type)


def mixed(text: str) -> dict:
    return {"type": "mixed", "value": text}


def variable(*selector: str) -> dict:
    return {"type": "variable", "value": list(selector)}


def constant(value) -> dict:
    return {"type": "constant", "value": value}


def tool_node(g: Graph, node_id: str, title: str, provider: str, tool: str, parameters: dict) -> str:
    return g.node(node_id, "tool", title, provider_id=provider, provider_name=provider, provider_type="builtin", tool_name=tool,
                  tool_label=title, tool_description=title, tool_configurations={}, tool_node_version="2", is_team_authorization=True,
                  tool_parameters=parameters)


def general_chunker(g: Graph, node_id: str, text_ref: str) -> str:
    return tool_node(g, node_id, "General Chunker", GENERAL_PROVIDER, "general_chunker", {
        "input_variable": mixed(text_ref),
        "delimiter": mixed("{{#rag.shared.delimiter#}}"),
        "max_chunk_length": variable("rag", "shared", "max_length"),
        "chunk_overlap_length": constant(0),
        "replace_consecutive_spaces_newlines_tabs": constant(True),
        "delete_all_urls_and_email_addresses": constant(False),
    })


def parent_chunker(g: Graph, node_id: str, text_ref: str, separator: str = "{{#rag.shared.delimiter#}}", max_length=None,
                   child_separator: str = "\\n", child_max_length: int = 120) -> str:
    return tool_node(g, node_id, "Parent-child Chunker", PARENT_PROVIDER, "parentchild_chunker", {
        "input_text": mixed(text_ref),
        "parent_mode": constant("paragraph"),
        "separator": mixed(separator),
        "max_length": max_length or variable("rag", "shared", "max_length"),
        "subchunk_separator": mixed(child_separator),
        "subchunk_max_length": constant(child_max_length),
        "remove_extra_spaces": constant(True),
        "remove_urls_emails": constant(False),
    })


def knowledge_node(g: Graph, node_id: str, source: str, structure: str = "text_model", technique: str = "high_quality") -> str:
    data = {"chunk_structure": structure, "index_chunk_variable_selector": [source, "result"], "indexing_technique": technique,
            "keyword_number": 10}
    if technique == "high_quality":
        data.update(EMBEDDING)
        data["retrieval_model"] = {"search_method": "semantic_search", "top_k": 3, "score_threshold": 0, "score_threshold_enabled": False,
                                   "reranking_enable": False, "reranking_mode": "reranking_model",
                                   "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""}, "weights": None}
    else:
        data["retrieval_model"] = {"search_method": "keyword_search", "top_k": 3, "score_threshold": 0.5, "score_threshold_enabled": False}
    return g.node(node_id, "knowledge-index", "Knowledge Base", **data)


def shared_vars(delimiter: str = "\\n\\n", max_length: int = 400) -> list[dict]:
    """Pipeline input fields shared by every data source [Hợp đồng: rag_pipeline_variables]."""
    base = {"allow_file_extension": None, "allow_file_upload_methods": None, "allowed_file_types": None, "options": [],
            "placeholder": None, "tooltips": None, "unit": None, "belong_to_node_id": "shared"}
    return [
        {**base, "variable": "delimiter", "label": "Delimiter", "type": "text-input", "max_length": 48, "required": True,
         "default_value": delimiter},
        {**base, "variable": "max_length", "label": "Max length", "type": "number", "max_length": 48, "required": True,
         "default_value": max_length, "unit": "tokens"},
    ]


def node_var(node_id: str, name: str, label: str, kind: str = "text-input", default=None, required: bool = True) -> dict:
    return {"allow_file_extension": None, "allow_file_upload_methods": None, "allowed_file_types": None, "options": [],
            "placeholder": None, "tooltips": None, "unit": None, "belong_to_node_id": node_id, "variable": name, "label": label,
            "type": kind, "max_length": 256, "required": required, "default_value": default}


def general_graph(technique: str = "high_quality") -> dict:
    g = Graph()
    local_file_node(g)
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["file", "file"])
    general_chunker(g, "chunk", "{{#extract.text#}}")
    knowledge_node(g, "kb", "chunk", "text_model", technique)
    g.chain("file", "extract", "chunk", "kb")
    return g.build()


def parent_graph() -> dict:
    g = Graph()
    local_file_node(g)
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["file", "file"])
    parent_chunker(g, "chunk", "{{#extract.text#}}")
    knowledge_node(g, "kb", "chunk", "hierarchical_model")
    g.chain("file", "extract", "chunk", "kb")
    return g.build()


def dsl(name: str, graph: dict, variables: list[dict], description: str = "") -> str:
    doc = {"version": "0.1.0", "kind": "rag_pipeline",
           "rag_pipeline": {"name": name, "description": description, "icon": "📙", "icon_type": "emoji", "icon_background": "#FFEAD5"},
           "workflow": {"graph": graph, "features": {}, "environment_variables": [], "conversation_variables": [],
                        "rag_pipeline_variables": variables},
           "dependencies": []}
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def upload(c, name: str, text: str) -> dict:
    return c.post("/console/api/files/upload", files={"file": (name, text.encode(), "text/plain")}).json()


def file_info(f: dict) -> dict:
    """A local file as the add-documents screen sends it [Hợp đồng: datasource_info_list item]."""
    return {"related_id": f["id"], "name": f["name"], "size": f["size"], "extension": f["extension"], "mime_type": f["mime_type"],
            "url": "", "transfer_method": "local_file"}


def run_body(infos: list[dict], start: str = "file", inputs: dict | None = None, datasource_type: str = "local_file", **extra) -> dict:
    return {"inputs": inputs or {}, "datasource_type": datasource_type, "datasource_info_list": infos, "start_node_id": start, **extra}


def sync_draft(c, pipeline: str, graph: dict, variables: list[dict], hash_: str | None = None) -> dict:
    body = {"graph": graph, "features": {}, "environment_variables": [], "conversation_variables": [], "rag_pipeline_variables": variables}
    if hash_:
        body["hash"] = hash_
    return c.post(f"{R}/pipelines/{pipeline}/workflows/draft", json=body).json()


__all__ = ["R", "D", "GENERAL_PACKAGE", "PARENT_PACKAGE", "local_file_node", "plugin_datasource_node", "general_chunker", "parent_chunker",
           "knowledge_node", "shared_vars", "node_var", "general_graph", "parent_graph", "dsl", "upload", "file_info", "run_body",
           "sync_draft", "tool_node", "mixed", "variable", "constant", "EMBEDDING"]
