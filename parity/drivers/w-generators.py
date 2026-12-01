"""Flow (w): the console's generators: prompt (rule-generate), code, structured output schema, the
instruction generator and its templates, and the workflow generator (blocking, streaming,
suggestions), with their validation errors. The prompts these generators send to the model are
Dify's own text, so HCC-BE writes its own (Dify's texts are not copied): the replay compares status,
content type and the shape of the answer (normalize-rules.yaml shape_requests), not the generated
text. See flows/w-generators.md."""

from paritylib import wf

MODEL = {"provider": wf.PROVIDER, "name": "google/gemma-4-31b-it", "mode": "chat", "completion_params": {"temperature": 0, "max_tokens": 512}}
MISSING_MODEL = {"provider": wf.PROVIDER, "name": "no-such-model", "mode": "chat", "completion_params": {}}


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    apps: list[str] = []
    try:
        c.step("rule")
        c.post("/console/api/rule-generate", json={"instruction": "Trợ lý trả lời về giấy phép lái xe", "model_config": MODEL,
                                                   "no_variable": False})
        c.post("/console/api/rule-generate", json={"instruction": "Trợ lý dịch sang tiếng Anh", "model_config": MODEL, "no_variable": True})
        c.post("/console/api/rule-generate", json={"instruction": "x", "model_config": MISSING_MODEL, "no_variable": False},
               expect=(200, 400))
        c.post("/console/api/rule-generate", json={"instruction": "x"}, expect=(422,))

        c.step("code")
        c.post("/console/api/rule-code-generate", json={"instruction": "Cộng hai số a và b", "model_config": MODEL, "no_variable": False,
                                                        "code_language": "python"})
        c.post("/console/api/rule-code-generate", json={"instruction": "Đảo ngược chuỗi s", "model_config": MODEL, "no_variable": False,
                                                        "code_language": "javascript"})
        c.post("/console/api/rule-code-generate", json={"instruction": "x", "model_config": MODEL, "code_language": "ruby"},
               expect=(200, 400, 422))

        c.step("structured-output")
        c.post("/console/api/rule-structured-output-generate", json={"instruction": "Họ tên và tuổi", "model_config": MODEL})
        c.post("/console/api/rule-structured-output-generate", json={"instruction": "x", "model_config": MISSING_MODEL}, expect=(200, 400))

        c.step("instruction-template")
        c.post("/console/api/instruction-generate/template", json={"type": "prompt"})
        c.post("/console/api/instruction-generate/template", json={"type": "code"})
        c.post("/console/api/instruction-generate/template", json={"type": "other"}, expect=(400, 422))

        c.step("instruction")
        app = wf.create_app(c, f"parity w {ctx.nonce}", "workflow")
        apps.append(app)
        g = wf.Graph()
        g.node("start", "start", variables=[wf.var("name")])
        wf.llm_node(g, "llm", "Bạn là trợ lý.", "Chào {{#start.name#}}")
        g.node("end", "end", outputs=wf.end_outputs(("text", "llm", "text")))
        g.chain("start", "llm", "end")
        wf.Draft(c, app).sync(g.build(), {})
        c.post("/console/api/instruction-generate", json={"flow_id": "x", "node_id": "", "current": "", "language": "javascript",
                                                          "instruction": "Viết lời chào", "model_config": MODEL, "ideal_output": ""},
               expect=(400,))
        c.post("/console/api/instruction-generate", json={"flow_id": app, "node_id": "llm", "current": "", "language": "",
                                                          "instruction": "Ngắn gọn hơn", "model_config": MODEL, "ideal_output": ""},
               expect=(200, 400))
        c.post("/console/api/instruction-generate", json={"flow_id": app, "node_id": "", "current": "Bạn là trợ lý.", "language": "",
                                                          "instruction": "Thêm yêu cầu lịch sự", "model_config": MODEL,
                                                          "ideal_output": "Kính chào quý khách"}, expect=(200, 400))
        c.post("/console/api/instruction-generate", json={"flow_id": app, "node_id": "", "current": "def main(): pass", "language": "python",
                                                          "instruction": "Trả về tổng a + b", "model_config": MODEL, "ideal_output": ""},
               expect=(200, 400))

        c.step("workflow-suggestions")
        c.post("/console/api/workflow-generate/suggestions", json={"mode": "workflow"})
        c.post("/console/api/workflow-generate/suggestions", json={"mode": "advanced-chat"})
        c.post("/console/api/workflow-generate/suggestions", json={"mode": "chat"}, expect=(200, 400, 422))

        c.step("workflow-generate")
        c.post("/console/api/workflow-generate", json={"mode": "workflow", "instruction": "Nhận tên, trả lời lời chào", "model_config": MODEL})
        c.post("/console/api/workflow-generate", json={"mode": "advanced-chat", "instruction": "Trả lời câu hỏi về giấy phép lái xe",
                                                       "model_config": MODEL})
        c.post("/console/api/workflow-generate", json={"mode": "chat", "instruction": "x", "model_config": MODEL}, expect=(200, 400, 422))
        c.post("/console/api/workflow-generate/stream", json={"mode": "workflow", "instruction": "Dịch một câu sang tiếng Anh",
                                                              "model_config": MODEL})
    finally:
        c.step("cleanup")
        for app in apps:
            c.delete(f"/console/api/apps/{app}", expect=(204, 404))
