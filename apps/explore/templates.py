"""Recommended app templates built into HCC-BE (its own set; Dify's built-in templates are Dify's content).

Served in `builtin` mode (HOSTED_FETCH_APP_TEMPLATES_MODE) [Hợp đồng: list, learn and detail shapes, flow zq]; the
category keys are the ones the console translates. Each template is an app DSL document built here, installed
through the app import like any DSL file.
"""

from typing import Any

import yaml

from apps.workflows.dsl import CURRENT_VERSION

MODEL = {"provider": "langgenius/openai/openai", "name": "gpt-4o-mini", "mode": "chat", "completion_params": {"temperature": 0.3}}

# Every template runs on MODEL, so each declares the plugin it comes from, as a DSL 0.7.0 export does: importing a
# template into a workspace without that plugin then offers to install it (check-dependencies).
MODEL_PLUGIN = {
    "current_identifier": None,
    "type": "marketplace",
    "value": {
        "marketplace_plugin_unique_identifier": "langgenius/openai:1.2.1@402c0004bbbf6bfbafaf348263aa57722bcc02edeef8f1948df80fa9ceb1a5ea",
        "version": None,
    },
}


def _var(name: str, label: str, kind: str = "text-input", required: bool = True) -> dict:
    return {
        kind: {"variable": name, "label": label, "required": required, "max_length": 2000 if kind == "paragraph" else 256, "default": ""}
    }


def _easy(t: dict) -> dict:
    agent = t["mode"] == "agent-chat"
    return {
        "opening_statement": t.get("opening", ""),
        "suggested_questions": t.get("questions", []),
        "suggested_questions_after_answer": {"enabled": t["mode"] != "completion"},
        "speech_to_text": {"enabled": False},
        "text_to_speech": {"enabled": False},
        "retriever_resource": {"enabled": True},
        "more_like_this": {"enabled": t["mode"] == "completion"},
        "sensitive_word_avoidance": {"enabled": False},
        "user_input_form": [_var(n, lb, k) for n, lb, k in t.get("inputs", [])],
        "pre_prompt": t["prompt"],
        "prompt_type": "simple",
        "model": MODEL,
        "dataset_configs": {"retrieval_model": "multiple", "datasets": {"datasets": []}},
        "agent_mode": {"enabled": agent, "strategy": "function_call", "max_iteration": 5, "tools": []},
        "file_upload": {
            "image": {"enabled": False, "number_limits": 3, "detail": "high", "transfer_methods": ["remote_url", "local_file"]}
        },
    }


def _node(node_id: str, x: int, data: dict) -> dict:
    return {
        "id": node_id,
        "type": "custom",
        "position": {"x": x, "y": 200},
        "positionAbsolute": {"x": x, "y": 200},
        "width": 244,
        "height": 90,
        "data": {"selected": False, "desc": "", **data},
    }


def _edge(source: str, target: str) -> dict:
    return {
        "id": f"{source}-source-{target}-target",
        "source": source,
        "sourceHandle": "source",
        "target": target,
        "targetHandle": "target",
        "type": "custom",
        "data": {"isInIteration": False, "isInLoop": False},
    }


def _graph(t: dict) -> dict:
    chat = t["mode"] == "advanced-chat"
    inputs = [
        {"variable": n, "label": lb, "type": k, "required": True, "max_length": 2000 if k == "paragraph" else 256, "options": []}
        for n, lb, k in t.get("inputs", [])
    ]
    text = "{{#sys.query#}}" if chat else "{{#start." + t["inputs"][0][0] + "#}}"
    llm = {
        "type": "llm",
        "title": "Mô hình",
        "model": MODEL,
        "context": {"enabled": False, "variable_selector": []},
        "prompt_template": [{"role": "system", "text": t["prompt"]}, {"role": "user", "text": text}],
        "vision": {"enabled": False},
        "memory": {
            "window": {"enabled": False, "size": 10},
            "query_prompt_template": "{{#sys.query#}}",
            "role_prefix": {"user": "", "assistant": ""},
        }
        if chat
        else None,
    }
    if not chat:
        llm.pop("memory")
    last = (
        _node("answer", 700, {"type": "answer", "title": "Trả lời", "answer": "{{#llm.text#}}", "variables": []})
        if chat
        else _node("end", 700, {"type": "end", "title": "Kết thúc", "outputs": [{"variable": "result", "value_selector": ["llm", "text"]}]})
    )
    nodes = [_node("start", 80, {"type": "start", "title": "Bắt đầu", "variables": inputs}), _node("llm", 390, llm), last]
    return {"nodes": nodes, "edges": [_edge("start", "llm"), _edge("llm", last["id"])], "viewport": {"x": 0, "y": 0, "zoom": 1}}


TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d401",
        "name": "Trợ lý thủ tục hành chính",
        "mode": "chat",
        "icon": "🏛️",
        "icon_background": "#E0F2FE",
        "categories": ["Assistant"],
        "position": 1,
        "learn": True,
        "description": "Giải thích trình tự, hồ sơ và lệ phí của một thủ tục hành chính bằng lời dễ hiểu.",
        "opening": "Chào bạn, bạn cần tìm hiểu thủ tục nào?",
        "questions": ["Đổi giấy phép lái xe cần giấy tờ gì?"],
        "prompt": "Bạn là cán bộ một cửa. Trả lời ngắn gọn, nêu rõ hồ sơ, nơi nộp, thời hạn và lệ phí; nếu không chắc, khuyên người hỏi "
        "liên hệ cơ quan tiếp nhận.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d402",
        "name": "Soạn công văn",
        "mode": "completion",
        "icon": "📝",
        "icon_background": "#FEF3C7",
        "categories": ["Writing"],
        "position": 2,
        "description": "Soạn công văn hành chính theo thể thức từ nội dung chính và nơi nhận.",
        "inputs": [("noi_dung", "Nội dung chính", "paragraph"), ("noi_nhan", "Nơi nhận", "text-input")],
        "prompt": "Soạn một công văn đúng thể thức hành chính gửi {{noi_nhan}} với nội dung: {{noi_dung}}. Giữ giọng văn trang trọng, "
        "ngắn gọn.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d403",
        "name": "Tóm tắt văn bản",
        "mode": "workflow",
        "icon": "📄",
        "icon_background": "#DCFCE7",
        "categories": ["Workflow"],
        "position": 3,
        "learn": True,
        "description": "Quy trình một bước: nhận văn bản, trả về bản tóm tắt các ý chính.",
        "inputs": [("van_ban", "Văn bản", "paragraph")],
        "prompt": "Tóm tắt văn bản người dùng gửi thành tối đa năm gạch đầu dòng, giữ nguyên số liệu và tên riêng.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d404",
        "name": "Hỏi đáp quy chế nội bộ",
        "mode": "advanced-chat",
        "icon": "👥",
        "icon_background": "#EDE9FE",
        "categories": ["HR"],
        "position": 4,
        "description": "Trả lời câu hỏi của nhân viên về nghỉ phép, chấm công và phúc lợi theo quy chế được cung cấp.",
        "prompt": "Bạn trả lời câu hỏi về quy chế nội bộ. Chỉ dựa vào quy chế được cung cấp; nếu quy chế không nói tới, hãy nói rõ là "
        "chưa có quy định.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d405",
        "name": "Rà soát mã nguồn",
        "mode": "chat",
        "icon": "🧑‍💻",
        "icon_background": "#F3F4F6",
        "categories": ["Programming"],
        "position": 5,
        "description": "Đọc đoạn mã được dán vào, chỉ ra lỗi có thể xảy ra và đề xuất cách sửa.",
        "opening": "Dán đoạn mã cần rà soát vào đây.",
        "prompt": "Bạn là người rà soát mã. Với mỗi vấn đề, nêu dòng liên quan, vì sao nó sai và cách sửa; không bình luận về định dạng.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d406",
        "name": "Trợ lý tra cứu có công cụ",
        "mode": "agent-chat",
        "icon": "🤖",
        "icon_background": "#FFE4E6",
        "categories": ["Agent"],
        "position": 6,
        "learn": True,
        "description": "Agent tự chọn công cụ được gắn để tra cứu rồi tổng hợp câu trả lời.",
        "prompt": "Bạn là agent tra cứu. Dùng công cụ khi cần dữ liệu mới, ghi rõ nguồn đã dùng và tóm tắt kết quả cuối cùng.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d407",
        "name": "Viết bài truyền thông",
        "mode": "completion",
        "icon": "📣",
        "icon_background": "#FEF3C7",
        "categories": ["Writing"],
        "position": 7,
        "description": "Viết bài đăng giới thiệu một chính sách hoặc dịch vụ công cho người dân.",
        "inputs": [("chu_de", "Chủ đề", "text-input"), ("doi_tuong", "Đối tượng", "text-input")],
        "prompt": "Viết một bài đăng khoảng 150 chữ giới thiệu {{chu_de}} cho {{doi_tuong}}, dùng lời lẽ gần gũi và kết thúc bằng hướng "
        "dẫn liên hệ.",
    },
    {
        "id": "7c1d2e3f-4a5b-4c6d-8e7f-90a1b2c3d408",
        "name": "Phân loại phản ánh",
        "mode": "workflow",
        "icon": "🗂️",
        "icon_background": "#DCFCE7",
        "categories": ["Workflow"],
        "position": 8,
        "description": "Đọc một phản ánh của người dân và xếp vào lĩnh vực phụ trách kèm mức độ khẩn.",
        "inputs": [("phan_anh", "Phản ánh", "paragraph")],
        "prompt": "Xếp phản ánh vào một lĩnh vực (giao thông, môi trường, đất đai, y tế, khác) và một mức độ (khẩn, thường); trả lời "
        "dạng `lĩnh vực - mức độ`.",
    },
]


def _export(t: dict) -> str:
    doc: dict = {
        "app": {
            "description": t["description"],
            "icon": t["icon"],
            "icon_background": t["icon_background"],
            "icon_type": "emoji",
            "mode": t["mode"],
            "name": t["name"],
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [MODEL_PLUGIN],
        "kind": "app",
        "version": CURRENT_VERSION,
    }
    if t["mode"] in ("workflow", "advanced-chat"):
        features = {
            k: v
            for k, v in _easy({**t, "mode": "chat" if t["mode"] == "advanced-chat" else "completion"}).items()
            if k
            in (
                "opening_statement",
                "suggested_questions",
                "suggested_questions_after_answer",
                "speech_to_text",
                "text_to_speech",
                "retriever_resource",
                "sensitive_word_avoidance",
                "file_upload",
            )
        }
        doc["workflow"] = {
            "conversation_variables": [],
            "environment_variables": [],
            "features": features,
            "graph": _graph(t),
            "rag_pipeline_variables": [],
        }
    else:
        doc["model_config"] = _easy(t)
    return yaml.dump(doc, allow_unicode=True, sort_keys=False)


def _item(t: dict) -> dict:
    return {
        "app": {
            "id": t["id"],
            "name": t["name"],
            "mode": t["mode"],
            "icon": t["icon"],
            "icon_type": "emoji",
            "icon_url": None,
            "icon_background": t["icon_background"],
        },
        "app_id": t["id"],
        "description": t["description"],
        "copyright": "HCC",
        "privacy_policy": None,
        "custom_disclaimer": None,
        "categories": t["categories"],
        "position": t["position"],
        "is_listed": True,
        "can_trial": False,
    }


def listing(learn: bool = False) -> list[dict]:
    return [_item(t) for t in TEMPLATES if not learn or t.get("learn")]


# The order Dify 1.20.0 lists the categories of its built-in recommended apps in (zq rec-1 #98); a category of these
# templates that Dify does not list goes after them.
CATEGORY_ORDER = ["Agent", "Workflow", "HR", "Programming", "Writing", "Assistant"]


def categories() -> list[str]:
    out: list[str] = []
    for t in TEMPLATES:
        out += [c for c in t["categories"] if c not in out]
    return sorted(out, key=lambda c: (CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else len(CATEGORY_ORDER), out.index(c)))


def detail(app_id: str) -> dict | None:
    t = next((t for t in TEMPLATES if t["id"] == str(app_id)), None)
    if t is None:
        return None
    return {
        "id": t["id"],
        "name": t["name"],
        "icon": t["icon"],
        "icon_background": t["icon_background"],
        "mode": t["mode"],
        "export_data": _export(t),
        "can_trial": False,
        "package_url": None,
        "version_id": None,
    }
