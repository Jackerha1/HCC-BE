"""web-canvas-run-debug: running a workflow from the canvas (spec-05f §4).

Environment variables (string, secret, LLM; edit, delete) and the system variables; a test run (input form, result,
detail, tracing); a run stopped while the model streams; one node run on its own and its last run; the run history
and a past run in view-only mode; the variable inspector (a node's cached values, edit one, reset all).

Prepared after signing in (not recorded): the model-proxy's scripted canvas model as the default LLM and a workflow
app imported from DSL: User Input (cau_hoi) -> LLM -> Code (upper case) -> Output. The model answers at once; a question
with the model-proxy's slow marker streams its answer in 4 s chunks, so the stop lands while it streams.
"""

import re
import textwrap

from paritylib import webcanvas as cv
from paritylib import webseed

APP = "Chạy thử canvas"
SLOW = "[[parity:slow-stream]]"  # model-proxy SLOW_MARKER: first chunk at once, the next ones 4 s apart

DSL = textwrap.dedent("""\
    app:
      description: ''
      icon: 🧪
      icon_background: '#E0F2FE'
      mode: workflow
      name: {name}
      use_icon_as_answer_icon: false
    kind: app
    version: 0.7.0
    workflow:
      conversation_variables: []
      environment_variables: []
      features: {{}}
      graph:
        edges:
        - {{data: {{sourceType: start, targetType: llm}}, id: start-llm, source: start, sourceHandle: source, target: llm, targetHandle: target, type: custom}}
        - {{data: {{sourceType: llm, targetType: code}}, id: llm-code, source: llm, sourceHandle: source, target: code, targetHandle: target, type: custom}}
        - {{data: {{sourceType: code, targetType: end}}, id: code-end, source: code, sourceHandle: source, target: end, targetHandle: target, type: custom}}
        nodes:
        - data:
            type: start
            title: User Input
            variables:
            - {{variable: cau_hoi, label: Câu hỏi, type: text-input, required: true, max_length: 256, options: []}}
          id: start
          position: {{x: 80, y: 280}}
          type: custom
        - data:
            type: llm
            title: LLM
            model:
              provider: langgenius/openai_api_compatible/openai_api_compatible
              name: parity/canvas-web
              mode: chat
              completion_params: {{temperature: 0.7}}
            prompt_template:
            - {{role: system, text: 'Bạn là trợ lý giấy phép lái xe.'}}
            - {{role: user, text: '{{{{#start.cau_hoi#}}}}'}}
            context: {{enabled: false, variable_selector: []}}
            vision: {{enabled: false}}
          id: llm
          position: {{x: 380, y: 280}}
          type: custom
        - data:
            type: code
            title: Code
            code_language: python3
            code: "def main(arg1: str) -> dict:\\n    return {{\\"result\\": arg1.upper()}}\\n"
            variables:
            - {{variable: arg1, value_selector: [llm, text]}}
            outputs:
              result: {{type: string, children: null}}
          id: code
          position: {{x: 680, y: 280}}
          type: custom
        - data:
            type: end
            title: Output
            outputs:
            - {{variable: tra_loi, value_selector: [llm, text]}}
            - {{variable: ket_qua, value_selector: [code, result]}}
          id: end
          position: {{x: 980, y: 280}}
          type: custom
    """)


def _env_dialog(w):
    return w.page.get_by_role("dialog").filter(has_text=re.compile("(Add|Edit) Environment Variable"))


def _env_add(w, kind: str, name: str, value: str | None = None):
    page = w.page
    page.get_by_role("button", name="Add Variable").click()
    dialog = _env_dialog(w)
    dialog.get_by_role("button", name=kind, exact=True).first.click()
    dialog.get_by_role("textbox", name="Name").fill(name)
    if kind == "LLM":
        dialog.get_by_role("button", name="Configure model").click()
        models = page.get_by_role("dialog", name="Configure model")
        models.get_by_role("searchbox", name="Search model").fill("canvas")
        models.get_by_role("button", name="Canvas thử (proxy)").click()
    else:
        dialog.get_by_role("textbox", name="Value").fill(value)
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="hidden")


def _tab(w, name: str):
    """A tab of the run panel (INPUT, RESULT, DETAIL, TRACING: plain texts)."""
    w.page.get_by_text(name, exact=True).first.click()


def run(w, ctx):
    page = w.page
    w.login()
    webseed.canvas_model(w)
    app_id = w.seed("POST", "/console/api/apps/imports",
                    json={"mode": "yaml-content", "yaml_content": DSL.format(name=APP)})["app_id"]
    env_saved = "*/workflows/draft/environment-variables"

    with w.step("open"):
        w.goto(f"/app/{app_id}/workflow")
        cv.node(w, "Output").wait_for()

    # ---- environment and system variables
    with w.step("env:open"):
        page.get_by_role("button", name="Environment Variables").click()
        page.get_by_role("button", name="Add Variable").wait_for()
    with w.step("env:add-string"):
        page.get_by_role("button", name="Add Variable").click()
        w.shot("env-add", locator=_env_dialog(w))
        page.keyboard.press("Escape")
        _env_add(w, "String", "TINH", "Hà Nội")
        w.wait_request("POST", env_saved)
    with w.step("env:add-secret"):
        _env_add(w, "Secret", "KHOA_API", "khoa-bi-mat")
        w.wait_request("POST", env_saved)
    with w.step("env:add-llm"):
        _env_add(w, "LLM", "MO_HINH")
        w.wait_request("POST", env_saved)
    w.shot("env")
    with w.step("env:edit"):
        page.get_by_role("button", name="Edit TINH").click()
        dialog = _env_dialog(w)
        dialog.get_by_role("textbox", name="Value").fill("Hồ Chí Minh")
        dialog.get_by_role("button", name="Save").click()
        dialog.wait_for(state="hidden")
        w.wait_request("POST", env_saved)
    with w.step("env:delete"):
        page.get_by_role("button", name="Delete KHOA_API").click()
        page.get_by_role("button", name="Delete KHOA_API").wait_for(state="detached")
        w.wait_request("POST", env_saved)
    with w.step("sys:open"):
        page.get_by_role("button", name="System Variables").click()
        page.get_by_text("sys.workflow_run_id", exact=True).wait_for()
    w.shot("system-variables")
    with w.step("sys:close"):
        # the panel's close icon has no name: the first icon after its title
        page.get_by_text("System Variables", exact=True).locator("svg").click()
        page.get_by_text("sys.workflow_run_id", exact=True).wait_for(state="detached")

    # ---- one node on its own (no cached input yet: its form opens), its last run
    with w.step("node:run-open"):
        cv.node(w, "LLM").click()
        cv.panel(w, "LLM").get_by_role("button", name="Run this step").first.click()
        cv.panel(w, "LLM").get_by_role("button", name="Start Run", exact=True).wait_for()
    w.shot("node-run")
    with w.step("node:run"):
        cv.panel(w, "LLM").get_by_role("textbox").first.fill("Lệ phí bao nhiêu?")
        cv.panel(w, "LLM").get_by_role("button", name="Start Run", exact=True).click()
        cv.panel(w, "LLM").get_by_text("METADATA").first.wait_for(timeout=60_000)
    w.shot("node-last-run")
    with w.step("node:settings"):
        cv.panel(w, "LLM").get_by_role("tab", name="SETTINGS").click()
    with w.step("node:last-run"):
        cv.panel(w, "LLM").get_by_role("tab", name="LAST RUN").click()
        cv.panel(w, "LLM").get_by_text("METADATA").first.wait_for()
    with w.step("node:close"):
        cv.close_panel(w)

    # ---- a test run: input form, result, detail, tracing
    with w.step("run:open"):
        page.get_by_role("button", name=re.compile("^Test Run")).click()
        page.get_by_role("textbox", name="Câu hỏi").wait_for()
    w.shot("run-input")
    with w.step("run:start"):
        page.get_by_role("textbox", name="Câu hỏi").fill("Hồ sơ đổi giấy phép lái xe gồm gì?")
        page.get_by_role("button", name="Start Run", exact=True).click()
        page.get_by_text(re.compile(r"^Test Run \(\d")).wait_for(timeout=60_000)  # the run's time replaces "(Running)"
    w.shot("run-result")
    with w.step("run:detail"):
        _tab(w, "DETAIL")
        page.get_by_text("METADATA").first.wait_for()
    w.shot("run-detail")
    with w.step("run:tracing"):
        _tab(w, "TRACING")
        page.get_by_role("button", name=re.compile(r"^LLM .* Success$")).wait_for()
    w.shot("run-tracing")

    # ---- a run stopped while the model streams (the slow marker: first chunk, then 4 s pauses)
    with w.step("run:stop", quiet=1.5):
        _tab(w, "INPUT")
        page.get_by_role("textbox", name="Câu hỏi").fill(f"Hỏi chậm {SLOW}")
        page.get_by_role("button", name="Start Run", exact=True).click()
        page.get_by_text("Phần một.").first.wait_for(timeout=30_000)
        page.get_by_role("button", name="Stop run").last.click()  # the one next to "Running" at the top of the canvas
        page.get_by_text("Test Run (Stopped)").wait_for()
    w.shot("run-stopped")
    with w.step("run:close"):
        page.wait_for_timeout(9000)  # the stopped run goes on in the backend; let it end before the next steps
        page.get_by_role("separator", name="Test Run").locator("xpath=following::button[@aria-label='Close'][1]").click()

    with w.step("node:rerun"):
        # the node's input now has a cached value (variable inspector): Run this step runs at once, without the form
        cv.node(w, "LLM").click()
        cv.panel(w, "LLM").get_by_role("button", name="Run this step").first.click()
        w.wait_request("POST", "*/workflows/draft/nodes/llm/run", timeout=60)
    with w.step("node:rerun-close"):
        cv.close_panel(w)

    # ---- run history, a past run in view-only mode
    with w.step("history:open"):
        page.get_by_role("button", name="View run history").click()
        page.get_by_text("Run History", exact=True).wait_for()
    w.shot("run-history")
    with w.step("history:view"):
        page.get_by_role("dialog").filter(has_text="Run History").get_by_text(re.compile(r"^Test Run \(")).last.click()
        page.get_by_role("button", name="Go back to editor").wait_for()
    w.shot("history-run")
    with w.step("history:back"):
        page.get_by_role("button", name="Go back to editor").click()
        page.get_by_role("button", name=re.compile("^Test Run")).wait_for()

    # ---- variable inspector: cached values of the last runs
    # the variable inspector opened by itself with the single-node run (variables grouped by node, environment first)
    with w.step("inspect:var"):
        page.get_by_role("button", name="cau_hoi string", exact=True).click()
        page.get_by_role("textbox", name=re.compile("content$")).last.wait_for()
    w.shot("variable-inspect")
    with w.step("inspect:edit"):
        page.get_by_role("textbox", name=re.compile("content$")).last.fill("Câu hỏi sửa trong bảng biến")
        w.wait_request("PATCH", "*/workflows/draft/variables/*")
    with w.step("inspect:reset-all"):
        page.get_by_text("Reset all", exact=True).click()
        w.wait_request("DELETE", "*/workflows/draft/variables")
