"""Flow (r): a chatflow (advanced-chat app) in the debugger: conversation variables changed by the
assigner node, LLM with memory, answer streaming, follow-up turns, the chat-specific run routes and
single-node runs. See flows/r-chatflow-runtime.md."""

from paritylib import wf
from paritylib.wf import Graph, end_outputs, var

CONVERSATION_VARIABLES = [
    {"id": "cv-topic", "name": "topic", "value_type": "string", "value": "chưa rõ", "description": "Chủ đề", "selector": ["conversation", "topic"]},
    {"id": "cv-turns", "name": "turns", "value_type": "number", "value": 0, "description": "", "selector": ["conversation", "turns"]},
    {"id": "cv-history", "name": "history", "value_type": "array[string]", "value": [], "description": "", "selector": ["conversation", "history"]},
    {"id": "cv-profile", "name": "profile", "value_type": "object", "value": {"lang": "vi"}, "description": "",
     "selector": ["conversation", "profile"]},
]


def chat_graph() -> dict:
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[var("tone", "select", required=False, options=["ngắn", "dài"])])
    g.node("count", "code", "Đếm lượt", code_language="python3",
           code="def main(turns: float, q: str) -> dict:\n    return {'turns': turns + 1, 'word': q.split()[0] if q.split() else ''}\n",
           variables=[{"variable": "turns", "value_selector": ["conversation", "turns"]}, {"variable": "q", "value_selector": ["sys", "query"]}],
           outputs={"turns": {"type": "number", "children": None}, "word": {"type": "string", "children": None}})
    g.node("assign", "assigner", "Cập nhật biến hội thoại", version="2", items=[
        {"variable_selector": ["conversation", "turns"], "input_type": "variable", "operation": "over-write", "value": ["count", "turns"]},
        {"variable_selector": ["conversation", "history"], "input_type": "variable", "operation": "append", "value": ["sys", "query"]},
        {"variable_selector": ["conversation", "topic"], "input_type": "variable", "operation": "over-write", "value": ["count", "word"]},
    ])
    wf.llm_node(g, "llm", "Bạn là trợ lý. Trả lời ngắn trong một câu.", "{{#sys.query#}}",
                memory={"window": {"enabled": True, "size": 4}, "query_prompt_template": "{{#sys.query#}}",
                        "role_prefix": {"user": "", "assistant": ""}})
    g.node("answer", "answer", "Trả lời", variables=[],
           answer="Lượt {{#conversation.turns#}} (chủ đề {{#conversation.topic#}}): {{#llm.text#}}")
    g.chain("start", "count", "assign", "llm", "answer")
    return g.build()


FEATURES = {"opening_statement": "Xin chào (parity)", "suggested_questions": ["Câu hỏi mẫu?"],
            "suggested_questions_after_answer": {"enabled": False}, "retriever_resource": {"enabled": True},
            "file_upload": {"enabled": False}, "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False}, "text_to_speech": {"enabled": False, "voice": "", "language": ""}}


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    c.step("create-app")
    app = wf.create_app(c, f"parity r {ctx.nonce}", "advanced-chat")
    draft = wf.Draft(c, app)
    base = f"/console/api/apps/{app}"
    try:
        c.step("default-draft")
        c.get(draft.base, expect=(200, 404))
        c.step("sync")
        draft.sync(chat_graph(), FEATURES, conversation_variables=CONVERSATION_VARIABLES)
        draft.read()
        c.get(f"{draft.base}/conversation-variables")
        c.get(f"{draft.base}/system-variables")

        c.step("chat-1")
        first = c.post(f"{base}/advanced-chat/workflows/draft/run",
                       json={"query": "Giấy phép lái xe hạng A1 lái được xe gì?", "inputs": {"tone": "ngắn"}, "conversation_id": None,
                             "files": []})
        events = wf.sse_events(first)
        conversation = next((e.get("conversation_id") for e in events if e.get("conversation_id")), None)
        message = next((e.get("message_id") for e in events if e.get("event") == "message_end"), None)
        wf.inspect_run(c, app, wf.run_id(first))
        c.get(f"{draft.base}/conversation-variables")
        c.get(f"{draft.base}/variables", params={"page": 1, "limit": 100})
        c.get(f"{draft.base}/system-variables")

        c.step("chat-2")  # follow-up turn: memory and conversation variables carry over
        second = c.post(f"{base}/advanced-chat/workflows/draft/run",
                        json={"query": "Còn hạng A thì sao?", "inputs": {"tone": "ngắn"}, "conversation_id": conversation,
                              "parent_message_id": message, "files": []})
        wf.inspect_run(c, app, wf.run_id(second))
        c.get(f"{draft.base}/conversation-variables")

        c.step("chat-new-conversation")
        third = c.post(f"{base}/advanced-chat/workflows/draft/run", json={"query": "Xin chào", "inputs": {}, "conversation_id": None})
        wf.inspect_run(c, app, wf.run_id(third))

        c.step("chat-runs")
        c.get(f"{base}/advanced-chat/workflow-runs", params={"limit": 20})
        c.get(f"{base}/advanced-chat/workflow-runs/count")
        c.get(f"{base}/advanced-chat/workflow-runs/count", params={"status": "succeeded"})

        c.step("conversation-variables-update")
        changed = [dict(v, value=("đổi" if v["name"] == "topic" else v["value"])) for v in CONVERSATION_VARIABLES]
        c.post(f"{draft.base}/conversation-variables", json={"conversation_variables": changed})
        draft.read()

        c.step("node-run")
        draft.node_run("count", {"conversation.turns": 5, "sys.query": "thử nghiệm node"})  # unknown keys: 400
        draft.node_run("count", {"count.turns": 5, "count.q": "thử nghiệm node"})
        draft.node_run("answer", {"answer.#conversation.turns#": 1, "answer.#conversation.topic#": "x", "answer.#llm.text#": "đáp án"})
        draft.node_run("assign", {"assign.#count.turns#": 9, "assign.#sys.query#": "q", "assign.#count.word#": "w"})
        c.get(f"{draft.base}/nodes/assign/last-run")
        c.get(f"{draft.base}/conversation-variables")

        c.step("human-input")  # the chat variants of the human-input form preview and test run
        g = Graph()
        g.node("start", "start", variables=[])
        g.node("hi", "human-input", "Xác nhận", version="2", form_content="Câu hỏi: {{#sys.query#}}\n{{#$output.reason#}}",
               inputs=[{"type": "paragraph", "output_variable_name": "reason", "default": {"type": "constant", "value": "", "selector": []}}],
               user_actions=[{"id": "ok", "title": "Đồng ý", "button_style": "primary"}], recipients_spec=[{"type": "initiator"}],
               message_template={"subject": "x", "body": "{{#url#}}"}, debug_mode={"enabled": False, "channels": []}, timeout=1,
               timeout_unit="hour")
        g.node("answer", "answer", answer="{{#hi.reason#}}", variables=[])
        g.edge("start", "hi")
        g.edge("hi", "answer", "ok")
        draft.sync(g.build(), FEATURES, conversation_variables=CONVERSATION_VARIABLES)
        c.post(f"{base}/advanced-chat/workflows/draft/human-input/nodes/hi/form/preview", json={"inputs": {"hi.#sys.query#": "Có không?"}})
        c.post(f"{base}/advanced-chat/workflows/draft/human-input/nodes/hi/form/run",
               json={"inputs": {"hi.#sys.query#": "Có không?"}, "form_inputs": {"reason": "vì vậy"}, "action": "ok"})

        c.step("containers")  # the chat variants of the iteration and loop single runs
        g = Graph()
        g.node("start", "start", variables=[])
        g.node("iter", "iteration", "Lặp", iterator_selector=["sys", "files"], output_selector=["iter_tpl", "output"],
               start_node_id="iter_start", is_parallel=False, parallel_nums=10, error_handle_mode="terminated", flatten_output=True)
        g.node("iter_start", "iteration-start", "", parent="iter")
        g.node("iter_tpl", "template-transform", "x", parent="iter", template="{{ i }}",
               variables=[{"variable": "i", "value_selector": ["iter", "index"]}])
        g.edge("iter_start", "iter_tpl", parent="iter")
        g.node("loop", "loop", "Vòng", start_node_id="loop_start", loop_count=2, logical_operator="and", break_conditions=[],
               loop_variables=[{"id": "lv-n", "label": "n", "var_type": "number", "value_type": "constant", "value": "1"}])
        g.node("loop_start", "loop-start", "", parent="loop")
        g.node("loop_tpl", "template-transform", "y", parent="loop", template="{{ n }}",
               variables=[{"variable": "n", "value_selector": ["loop", "n"]}])
        g.edge("loop_start", "loop_tpl", parent="loop")
        g.node("answer", "answer", answer="{{#loop.n#}}", variables=[])
        g.chain("start", "iter", "loop", "answer")
        draft.sync(g.build(), FEATURES, conversation_variables=CONVERSATION_VARIABLES)
        c.post(f"{base}/advanced-chat/workflows/draft/iteration/nodes/iter/run", json={"inputs": {"sys.files": []}})
        c.post(f"{base}/advanced-chat/workflows/draft/loop/nodes/loop/run", json={"inputs": {}})
        c.get(f"{base}/advanced-chat/workflow-runs", params={"limit": 20})
    finally:
        c.step("cleanup")
        c.delete(f"/console/api/apps/{app}")
