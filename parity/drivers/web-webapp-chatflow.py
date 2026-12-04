"""web-webapp-chatflow: the public web app of a chatflow, /chat/<code> (spec-05g §8).

Voice input, a document attached to a question, an answer with the workflow's progress, citations and follow-up
questions, rating with feedback, reading aloud, a follow-up question, a streaming answer stopped, a new conversation
and back to the first one (its history with the attached file), reset.

Prepared after signing in to the console (not recorded): the model-proxy's scripted canvas model and its speech models,
and a published chatflow (chatflow_dsl below) on the knowledge base "GPLX (parity, model-proxy)". The browser's fake
microphone records a test tone.
"""

import re
import tempfile
from pathlib import Path

import yaml

from paritylib import webseed

APP = "Hỏi đáp GPLX theo tài liệu"
OPENER = "Xin chào! Tôi trả lời về giấy phép lái xe."
FIRST_Q = "Hồ sơ đổi giấy phép lái xe gồm gì?"
TITLE = "Hồ sơ đổi giấy phép lái xe"  # the scripted model's conversation name (model-proxy/server.py CANVAS_TITLE)
TRANSCRIPT = "Hạng A1 là gì?"  # the scripted speech-to-text answer
SLOW = "[[parity:slow-stream]]"  # model-proxy streams this answer slowly (model-proxy/server.py SLOW_MARKER)


def chatflow_dsl(name: str, dataset_id: str, embedding_provider: str, embedding_model: str, provider: str,
                 model: str) -> str:
    """Start -> Knowledge Retrieval (the knowledge base) -> LLM (its result as context) -> Answer, with an opener, an
    opening question, follow-up questions, citations, speech to text, text to speech and document upload."""
    edge = lambda s, t, st, tt: {"id": f"{s}-{t}", "source": s, "sourceHandle": "source", "target": t,
                                  "targetHandle": "target", "type": "custom", "data": {"sourceType": st, "targetType": tt}}
    nodes = [
        {"id": "start", "type": "custom", "position": {"x": 80, "y": 280},
         "data": {"type": "start", "title": "Start", "variables": []}},
        {"id": "kr", "type": "custom", "position": {"x": 380, "y": 280},
         "data": {"type": "knowledge-retrieval", "title": "Knowledge Retrieval", "query_variable_selector": ["sys", "query"],
                  "dataset_ids": [dataset_id], "retrieval_mode": "multiple",
                  "multiple_retrieval_config": {"top_k": 3, "score_threshold": None, "reranking_enable": False,
                                                "reranking_mode": "weighted_score",
                                                "weights": {"weight_type": "customized",
                                                            "vector_setting": {"vector_weight": 0.7,
                                                                               "embedding_provider_name": embedding_provider,
                                                                               "embedding_model_name": embedding_model},
                                                            "keyword_setting": {"keyword_weight": 0.3}}}}},
        {"id": "llm", "type": "custom", "position": {"x": 680, "y": 280},
         "data": {"type": "llm", "title": "LLM",
                  "model": {"provider": provider, "name": model, "mode": "chat", "completion_params": {}},
                  "prompt_template": [{"role": "system", "text": "Trả lời theo tài liệu:\n{{#context#}}"}],
                  "context": {"enabled": True, "variable_selector": ["kr", "result"]},
                  "memory": {"window": {"enabled": False, "size": 10}, "query_prompt_template": "{{#sys.query#}}",
                             "role_prefix": {"user": "", "assistant": ""}},
                  "vision": {"enabled": False}}},
        {"id": "answer", "type": "custom", "position": {"x": 980, "y": 280},
         "data": {"type": "answer", "title": "Answer", "answer": "{{#llm.text#}}", "variables": []}},
    ]
    edges = [edge("start", "kr", "start", "knowledge-retrieval"), edge("kr", "llm", "knowledge-retrieval", "llm"),
             edge("llm", "answer", "llm", "answer")]
    features = {
        "opening_statement": "Xin chào! Tôi trả lời về giấy phép lái xe.",
        "suggested_questions": ["Hồ sơ đổi giấy phép lái xe gồm gì?"],
        "suggested_questions_after_answer": {"enabled": True},
        "retriever_resource": {"enabled": True},
        "speech_to_text": {"enabled": True},
        "text_to_speech": {"enabled": True, "voice": "alloy", "language": "vi-VN", "autoPlay": "disabled"},
        "file_upload": {"enabled": True, "allowed_file_types": ["document"], "allowed_file_extensions": [],
                        "allowed_file_upload_methods": ["local_file", "remote_url"], "number_limits": 3,
                        "image": {"enabled": False, "number_limits": 3, "transfer_methods": ["local_file", "remote_url"]}},
        "sensitive_word_avoidance": {"enabled": False},
    }
    dsl = {"app": {"name": name, "mode": "advanced-chat", "icon": "🚦", "icon_background": "#E0F2FE",
                   "description": "Hỏi đáp giấy phép lái xe theo tài liệu", "use_icon_as_answer_icon": False},
           "kind": "app", "version": "0.7.0",
           "workflow": {"conversation_variables": [], "environment_variables": [], "features": features,
                        "graph": {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}}}
    return yaml.safe_dump(dsl, allow_unicode=True, sort_keys=False)


def _box(page):
    return page.get_by_role("textbox", name=f"Talk to {APP}")


def _rate(page, name: str, pressed: bool | None = None):
    if pressed is None:
        return page.get_by_role("button", name=f"User Rate: {name}")
    return page.get_by_role("button", name=f"User Rate: {name}", pressed=pressed)


def _answer(page, nth: int = 0):
    return page.get_by_text("Hồ sơ cấp đổi giấy phép lái xe gồm").nth(nth)


def run(w, ctx):
    page = w.page
    w.login()
    w.context.grant_permissions(["microphone"])
    webseed.canvas_model(w)
    webseed.speech_models(w)
    dataset = next(d for d in w.seed("GET", "/console/api/datasets?page=1&limit=100")["data"]
                   if d["name"] == webseed.GPLX_KNOWLEDGE)
    dsl = chatflow_dsl(APP, dataset["id"], dataset["embedding_model_provider"], dataset["embedding_model"],
                       webseed.AGENT_PROVIDER, webseed.CANVAS_MODEL)
    app_id = w.seed("POST", "/console/api/apps/imports", json={"mode": "yaml-content", "yaml_content": dsl})["app_id"]
    w.seed("POST", f"/console/api/apps/{app_id}/workflows/publish", json={})
    code = webseed.site_code(w, app_id)
    document = Path(tempfile.mkdtemp()) / "ho-so-doi.txt"
    document.write_text("Đơn đề nghị đổi giấy phép lái xe.\n", encoding="utf-8")

    with w.step("open"):
        w.goto(f"/chat/{code}")
        page.get_by_text(OPENER).wait_for()
    w.shot("opener")

    # ---- voice input, a document attached
    with w.step("voice:start"):
        page.get_by_role("button", name="Voice input").click()
        page.get_by_role("button", name="Stop recording").wait_for()
        page.wait_for_timeout(1500)  # a second and a half of the fake microphone's tone
    with w.step("voice:stop"):
        page.get_by_role("button", name="Stop recording").click()
        page.wait_for_function("text => [...document.querySelectorAll('textarea')].some(t => t.value === text)",
                               arg=TRANSCRIPT)
    upload = page.get_by_role("dialog").filter(has=page.get_by_role("textbox", name="Enter URL..."))
    with w.step("file:open"):
        page.get_by_role("button", name="Local upload").click()
        upload.wait_for()
    w.shot("file-upload", locator=upload)
    with w.step("file"):
        upload.locator("input[type=file]").set_input_files(str(document))
        page.get_by_text("ho-so-doi.txt").first.wait_for()
        page.get_by_role("button", name="Send").and_(page.locator(":enabled")).wait_for()
    w.shot("file-attached")

    # ---- an answer: the workflow's progress, citations, follow-up questions
    with w.step("send", quiet=1.5, timeout=90):
        _box(page).fill(FIRST_Q)
        page.get_by_role("button", name="Send").click()
        page.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)
        page.get_by_role("button", name=TITLE, exact=True).wait_for()
    w.shot("answer")
    with w.step("process"):
        page.get_by_role("button", name=re.compile("^Workflow Process succeeded")).first.click()
        page.get_by_text("Knowledge Retrieval").first.wait_for()
    w.shot("process")
    with w.step("citation"):
        page.get_by_role("button", name=re.compile(r"\.txt$")).filter(has_not_text="ho-so-doi").first.click()
        page.get_by_role("dialog").filter(has_text="Thông tư").first.wait_for()
    with w.step("citation:close"):
        page.keyboard.press("Escape")
    dialog = page.get_by_role("dialog", name="Provide Feedback")
    with w.step("dislike:open"):
        _rate(page, "dislike").click()
        dialog.wait_for()
    with w.step("dislike"):
        dialog.get_by_role("textbox", name="Feedback Content").fill("Chưa nêu lệ phí")
        dialog.get_by_role("button", name="Submit").click()
        dialog.wait_for(state="hidden")
        _rate(page, "dislike", pressed=True).wait_for()
    with w.step("play"):
        _answer(page).hover()
        page.get_by_role("button", name="Play").first.click()
        page.get_by_role("button", name="Pause").or_(page.get_by_role("button", name="Play")).first.wait_for()

    # ---- a follow-up question, then a streaming answer stopped
    with w.step("follow-up", quiet=1.5, timeout=90):
        page.get_by_role("button", name="Lệ phí bao nhiêu?").first.click()
        page.get_by_text("Lệ phí bao nhiêu?", exact=True).last.wait_for()
        page.get_by_text("CITATIONS").nth(1).wait_for(timeout=60_000)
    with w.step("stop", quiet=1.5, timeout=90):
        _box(page).fill(f"Kể chi tiết {SLOW}")
        page.get_by_role("button", name="Send").click()
        page.get_by_text("Phần một.").last.wait_for(timeout=60_000)  # the first part: the task is known
        page.get_by_role("button", name="Stop responding").click()
        page.get_by_role("button", name="Stop responding").wait_for(state="detached")
    w.shot("stopped")

    # ---- another conversation, then back to the first one
    with w.step("conv:new"):
        page.get_by_role("button", name="Start New chat").click()
        page.get_by_role("button", name="New conversation").wait_for()
    with w.step("conv:send", quiet=1.5, timeout=90):
        page.get_by_role("button", name=FIRST_Q, exact=True).click()  # the opening question sends itself
        page.get_by_role("button", name="Lệ phí bao nhiêu?").wait_for(timeout=60_000)
        page.get_by_role("button", name=TITLE, exact=True).nth(1).wait_for()  # two conversations of that name
    with w.step("conv:switch"):
        page.get_by_role("button", name=TITLE, exact=True).nth(1).click()  # the older one
        page.get_by_text("Phần một.").first.wait_for()  # its history, down to the stopped answer
        page.get_by_text("ho-so-doi.txt").first.wait_for()
    w.shot("history")
    with w.step("reset"):
        page.get_by_role("button", name="Reset conversation").click()
        page.get_by_role("button", name="New conversation").wait_for()
