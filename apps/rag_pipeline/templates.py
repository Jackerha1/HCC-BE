"""Built-in pipeline templates of HCC-BE (its own set; Dify's built-in templates are Dify's content).

Served in `builtin` mode (HOSTED_FETCH_PIPELINE_TEMPLATES_MODE); `database` mode reads the
pipeline_built_in_templates table, `remote` mode a template server [Hợp đồng: list and detail shapes].
Each template is a DSL 0.1.0 document built here: upload a file, extract its text, chunk it with a code
node, index the chunks.
"""

from typing import Any

import yaml

ICON_URL = ("data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIzMiIgaGVpZ2h0PSIzMiI+PHJlY3Qgd2lkdGg9"
            "IjMyIiBoZWlnaHQ9IjMyIiByeD0iNiIgZmlsbD0iIzFENEVEOCIvPjxwYXRoIGQ9Ik05IDloMTR2MkgxMXptMCA2aDE0djJIOXptMCA2aDEwdjJIOXoiIGZpbGw9IiNmZmYiLz48L3N2Zz4=")
FILE_NODE = {"type": "datasource", "title": "Tệp tải lên", "desc": "", "datasource_label": "File", "datasource_name": "upload-file",
             "datasource_parameters": {}, "datasource_configurations": {}, "plugin_id": "langgenius/file", "provider_name": "file",
             "provider_type": "local_file", "fileExtensions": ["txt", "md", "markdown", "html", "htm", "docx", "pdf", "csv", "xlsx"]}

SPLITTERS = {
    "text_model": ('def main(text: str, delimiter: str) -> dict:\n'
                   '    sep = delimiter.replace("\\\\n", "\\n").replace("\\\\t", "\\t") or "\\n\\n"\n'
                   '    return {"result": {"general_chunks": [p.strip() for p in text.split(sep) if p.strip()]}}\n'),
    "hierarchical_model": ('def main(text: str, delimiter: str) -> dict:\n'
                           '    sep = delimiter.replace("\\\\n", "\\n").replace("\\\\t", "\\t") or "\\n\\n"\n'
                           '    parents = [p.strip() for p in text.split(sep) if p.strip()]\n'
                           '    return {"result": {"parent_mode": "paragraph", "parent_child_chunks": [\n'
                           '        {"parent_content": p, "child_contents": [c for c in p.split("\\n") if c.strip()]}\n'
                           '        for p in parents]}}\n'),
    "legal_text": ('def main(text: str, delimiter: str) -> dict:\n'
                   '    sep = delimiter.replace("\\\\n", "\\n").replace("\\\\t", "\\t") or "\\n\\n"\n'
                   '    parents = [p for p in text.split(sep) if p.strip()]\n'
                   '    return {"result": {"parent_mode": "paragraph", "parent_child_chunks": [\n'
                   '        {"parent_content": p, "child_contents": [c for c in p.split("\\n") if c.strip()]}\n'
                   '        for p in parents]}}\n'),
    "qa_model": ('def main(text: str, delimiter: str) -> dict:\n'
                 '    sep = delimiter.replace("\\\\n", "\\n").replace("\\\\t", "\\t") or "\\n\\n"\n'
                 '    rows = [p.strip() for p in text.split(sep) if p.strip()]\n'
                 '    pairs = [r.split("\\n", 1) for r in rows]\n'
                 '    return {"result": {"qa_chunks": [{"question": q[0], "answer": q[1] if len(q) > 1 else ""} for q in pairs]}}\n'),
}

TEMPLATES: list[dict[str, Any]] = [
    {"id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a01", "name": "Văn bản chia đoạn", "position": 1, "chunk_structure": "text_model",
     "description": "Chia văn bản theo ký tự phân cách thành các đoạn độc lập, lập chỉ mục từ khóa (tiết kiệm)."},
    {"id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a02", "name": "Đoạn cha – đoạn con", "position": 2, "chunk_structure": "hierarchical_model",
     "description": "Mỗi đoạn lớn là đoạn cha, mỗi dòng bên trong là đoạn con dùng để tìm kiếm."},
    {"id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a03", "name": "Hỏi – đáp", "position": 3, "chunk_structure": "qa_model",
     "description": "Mỗi khối có dòng đầu là câu hỏi, phần còn lại là câu trả lời."},
    # Legal texts prepared like the GPLX knowledge base (articles separated by a line "§§§"): each article is
    # a parent kept as written, each non-empty line a child, as the classic parent-child ingestion cuts them.
    {"id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a04", "name": "Văn bản pháp luật", "position": 4, "chunk_structure": "hierarchical_model",
     "splitter": "legal_text", "delimiter": "\\n§§§\\n",
     "description": "Văn bản pháp luật chia theo dòng §§§ giữa các điều: mỗi điều là đoạn cha, mỗi dòng là đoạn con."},
]


def _graph(structure: str, splitter: str | None = None) -> dict:
    nodes = [
        {"id": "datasource", "type": "custom", "position": {"x": 0, "y": 0}, "data": FILE_NODE},
        {"id": "extract", "type": "custom", "position": {"x": 320, "y": 0},
         "data": {"type": "document-extractor", "title": "Trích văn bản", "desc": "", "is_array_file": False,
                  "variable_selector": ["datasource", "file"]}},
        {"id": "split", "type": "custom", "position": {"x": 640, "y": 0},
         "data": {"type": "code", "title": "Chia đoạn", "desc": "", "code_language": "python3", "code": SPLITTERS[splitter or structure],
                  "variables": [{"variable": "text", "value_selector": ["extract", "text"]},
                                {"variable": "delimiter", "value_selector": ["rag", "shared", "delimiter"]}],
                  "outputs": {"result": {"type": "object", "children": None}}}},
        {"id": "knowledge", "type": "custom", "position": {"x": 960, "y": 0},
         "data": {"type": "knowledge-index", "title": "Kho tri thức", "desc": "", "chunk_structure": structure,
                  "index_chunk_variable_selector": ["split", "result"], "indexing_technique": "economy", "keyword_number": 10,
                  "retrieval_model": {"search_method": "keyword_search", "top_k": 3, "score_threshold": 0.5,
                                      "score_threshold_enabled": False}}},
    ]
    edges = [{"id": f"{a}-source-{b}-target", "source": a, "sourceHandle": "source", "target": b, "targetHandle": "target",
              "type": "custom",
              "data": {"sourceType": sa, "targetType": sb, "isInIteration": False, "isInLoop": False}}
             for a, sa, b, sb in (("datasource", "datasource", "extract", "document-extractor"), ("extract", "document-extractor", "split",
                                                                                                  "code"),
                                  ("split", "code", "knowledge", "knowledge-index"))]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}


VARIABLES: list[dict[str, Any]] = [{"allowed_file_extensions": [], "allowed_file_types": None, "allowed_file_upload_methods": [],
                                    "belong_to_node_id": "shared",
              "default_value": "\\n\\n", "label": "Ký tự phân cách", "max_length": 48, "options": [], "placeholder": None, "required": True,
              "tooltips": None, "type": "text-input", "unit": None, "variable": "delimiter"}]


def variables(item: dict) -> list[dict]:
    """The template's input fields: its delimiter as the default of the shared one."""
    return [{**v, "default_value": item.get("delimiter", v["default_value"])} if v["variable"] == "delimiter" else v for v in VARIABLES]


def _icon() -> dict:
    return {"icon": "hcc-template", "icon_background": None, "icon_type": "image", "icon_url": ICON_URL}


def _export(item: dict) -> str:
    doc = {"dependencies": [], "kind": "rag_pipeline",
           "rag_pipeline": {"name": item["name"], "description": item["description"], "icon": "hcc-template", "icon_type": "image",
                            "icon_background": None, "icon_url": ICON_URL},
           "version": "0.1.0",
           "workflow": {"conversation_variables": [], "environment_variables": [], "features": {},
                        "graph": _graph(item["chunk_structure"], item.get("splitter")), "rag_pipeline_variables": variables(item)}}
    return yaml.dump(doc, allow_unicode=True, sort_keys=False)


def listing() -> list[dict]:
    return [{"id": t["id"], "name": t["name"], "icon": _icon(), "description": t["description"], "position": t["position"],
             "chunk_structure": t["chunk_structure"], "copyright": "HCC", "privacy_policy": ""} for t in TEMPLATES]


def detail(template_id: str) -> dict | None:
    item = next((t for t in TEMPLATES if t["id"] == template_id), None)
    if item is None:
        return None
    return {"id": item["id"], "name": item["name"], "icon_info": _icon(), "description": item["description"],
            "chunk_structure": item["chunk_structure"], "export_data": _export(item),
            "graph": _graph(item["chunk_structure"], item.get("splitter")), "created_by": None}
