"""The console's generators: prompt (rule-generate), code, structured output schema, the instruction
generator and its templates, and the workflow generator [Hợp đồng: Dify 1.20.0 paths, request and
answer fields, errors, flow w].

Dify words the prompts it sends to the model itself; HCC-BE writes its own (Dify's texts are not copied),
so the generated text differs and only the shape of each answer is the contract:
- rule-generate {prompt, variables, opening_statement, error}; rule-code-generate {code, language,
  error}; rule-structured-output-generate {output, error}
- instruction-generate: with node_id and no current prompt it answers like rule-generate; with a
  current prompt {modified, message}; neither: 400 {"error": "incompatible parameters"}
- workflow-generate {graph, message, app_name, icon, error, errors, mode}: nodes "node1".."nodeN" laid
  out left to right (x = 80 + 320 i, y = 280, 244 x 100), edges "<a>-source-<b>-target"; the stream
  sends "plan" then "result". After the plan, each model node gets its own prompt from the model, at
  most WORKFLOW_GENERATOR_NODE_BUILDER_MAX_WORKERS at a time (Dify also calls the model once per node
  it builds, flow w)
- a model without credentials: 400 provider_not_initialize "Model <name> credentials is not initialized."
"""

import json
import re
from typing import Literal

from django.conf import settings
from pydantic import BaseModel

from core.errors import ApiError, RawJsonError
from core.http import console, ok
from core.payload import body

TEMPLATES = {
    "prompt": "Kết quả của prompt này chưa như mong đợi: {{#last_run#}}.\nHãy sửa prompt theo KẾT QUẢ MONG MUỐN.",
    "code": "Hãy sửa các lỗi trong {{#error_message#}}.",
}


def _payload(request, *, extra: tuple = ()) -> dict:
    """The request body checked like Dify's: instruction and model_config are required (422 fields)."""
    from core.payload import json_body

    data = json_body(request) or {}
    missing = [{"type": "missing", "loc": [name], "msg": "Field required"} for name in ("instruction", "model_config", *extra)
               if name not in data]
    if missing:
        raise ApiError(422, "unprocessable_entity", json.dumps(missing))
    return data


def _llm(request_model: dict, tenant_id, temperature: float | None = None, max_tokens: int | None = None):
    from apps.indexing.model_calls import ModelUnavailable
    from apps.workflows.runtime.llm import DaemonLLM

    params = dict(request_model.get("completion_params") or {})
    params.pop("stop", None)
    if temperature is not None:
        params["temperature"] = temperature
    if max_tokens is not None:
        params["max_tokens"] = max(int(params.get("max_tokens") or 0), max_tokens)
    try:
        return DaemonLLM(tenant_id=str(tenant_id), app_id=None, user_id=None, provider=request_model.get("provider") or "",
                         model=request_model.get("name") or "", parameters=params)
    except ModelUnavailable as exc:
        raise ApiError(400, "provider_not_initialize", exc.message) from exc


def _ask(llm, system: str, user: str) -> str:
    from graphon.model_runtime.entities.message_entities import SystemPromptMessage, UserPromptMessage

    result = llm.invoke_llm(prompt_messages=[SystemPromptMessage(content=system), UserPromptMessage(content=user)],
                            model_parameters=llm.parameters, tools=None, stop=None, stream=False)
    content = result.message.content if result.message else ""
    return content if isinstance(content, str) else "".join(getattr(p, "data", "") for p in content or [])


def _json_block(text: str):
    """The first JSON object or array in a model answer (fenced or not)."""
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                continue
    return None


# ------------------------------------------------------------------------------------- prompt


PROMPT_SYSTEM = (
    "Bạn viết prompt hệ thống cho một ứng dụng AI theo mô tả của người dùng. Trả lời DUY NHẤT một đối tượng JSON gồm: "
    "\"prompt\" (prompt hoàn chỉnh, rõ ràng, có các bước; biến đầu vào viết dạng {{ten_bien}}), \"variables\" (danh sách tên biến "
    "dùng trong prompt) và \"opening_statement\" (một câu chào ngắn cho người dùng). Viết cùng ngôn ngữ với mô tả."
)
PROMPT_SYSTEM_NO_VARIABLE = (
    "Bạn viết prompt hệ thống cho một ứng dụng AI theo mô tả của người dùng. Trả lời DUY NHẤT một đối tượng JSON gồm "
    "\"prompt\" (prompt hoàn chỉnh, không dùng biến) và \"opening_statement\" (một câu chào ngắn). Viết cùng ngôn ngữ với mô tả."
)


def _rule(tenant_id, model: dict, instruction: str, no_variable: bool) -> dict:
    answer = _ask(_llm(model, tenant_id, max_tokens=1024), PROMPT_SYSTEM_NO_VARIABLE if no_variable else PROMPT_SYSTEM, instruction)
    parsed = _json_block(answer)
    if not isinstance(parsed, dict):
        return {"prompt": answer, "variables": [], "opening_statement": "", "error": ""}
    prompt = str(parsed.get("prompt") or "")
    variables = [] if no_variable else [str(v) for v in (parsed.get("variables") or re.findall(r"\{\{([a-zA-Z_][a-zA-Z0-9_]*)\}\}",
                                                                                               prompt))]
    return {"prompt": prompt, "variables": variables, "opening_statement": str(parsed.get("opening_statement") or ""), "error": ""}


@console
def rule_generate(request, ctx):
    data = _payload(request)
    return ok(_rule(ctx.tenant.id, data["model_config"], data["instruction"], bool(data.get("no_variable"))))


CODE_SYSTEM = (
    "Bạn viết hàm main cho node mã của một workflow theo mô tả. Hàm nhận các tham số đầu vào và trả về một dict/đối tượng "
    "chứa kết quả. Chỉ trả lời mã nguồn ngôn ngữ {language}, không giải thích, không bọc trong ```."
)


@console
def rule_code_generate(request, ctx):
    data = _payload(request)
    language = data.get("code_language") or "javascript"
    code = _ask(_llm(data["model_config"], ctx.tenant.id, max_tokens=1024), CODE_SYSTEM.format(language=language), data["instruction"])
    code = re.sub(r"^```[a-zA-Z0-9]*\s*|\s*```$", "", code.strip())
    return ok({"code": code, "language": language, "error": ""})


SCHEMA_SYSTEM = (
    "Bạn viết JSON Schema (draft-07, type object, có properties và required) mô tả dữ liệu theo yêu cầu. "
    "Chỉ trả lời JSON Schema, không giải thích."
)


@console
def rule_structured_output_generate(request, ctx):
    data = _payload(request)
    answer = _ask(_llm(data["model_config"], ctx.tenant.id, max_tokens=1024), SCHEMA_SYSTEM, data["instruction"])
    parsed = _json_block(answer)
    output = json.dumps(parsed, ensure_ascii=False, indent=2) if isinstance(parsed, dict) else answer
    return ok({"output": output, "error": ""})


class TemplatePayload(BaseModel):
    type: str


@console
def instruction_template(request, ctx):
    payload = body(request, TemplatePayload)
    if payload.type not in TEMPLATES:
        raise ApiError(400, "invalid_param", f"Invalid type: {payload.type}")
    return ok({"data": TEMPLATES[payload.type]})


MODIFY_SYSTEM = (
    "Bạn sửa một prompt (hoặc đoạn mã) theo yêu cầu của người dùng. Trả lời DUY NHẤT một đối tượng JSON gồm \"modified\" (bản đã "
    "sửa) và \"message\" (một câu ngắn giải thích đã sửa gì, cùng ngôn ngữ với yêu cầu)."
)


@console
def instruction_generate(request, ctx):
    data = _payload(request, extra=("flow_id",))
    node_id, current = data.get("node_id") or "", data.get("current") or ""
    if not node_id and not current:
        raise RawJsonError(400, {"error": "incompatible parameters"})
    if node_id and not current:  # a model node's prompt: no variables (flow w)
        return ok(_rule(ctx.tenant.id, data["model_config"], data["instruction"], True))
    user = f"Bản hiện tại:\n{current}\n\nYêu cầu sửa:\n{data['instruction']}"
    if data.get("ideal_output"):
        user += f"\n\nKết quả mong muốn:\n{data['ideal_output']}"
    parsed = _json_block(_ask(_llm(data["model_config"], ctx.tenant.id, max_tokens=1024), MODIFY_SYSTEM, user))
    if not isinstance(parsed, dict):
        return ok({"modified": current, "message": ""})
    return ok({"modified": str(parsed.get("modified") or ""), "message": str(parsed.get("message") or "")})


# ------------------------------------------------------------------------------------- workflow


class WorkflowGeneratePayload(BaseModel):
    mode: Literal["workflow", "advanced-chat", "auto"]
    instruction: str
    model_config_: dict | None = None

    model_config = {"protected_namespaces": ()}


class SuggestionsPayload(BaseModel):
    mode: Literal["workflow", "advanced-chat"]


@console
def workflow_suggestions(request, ctx):
    body(request, SuggestionsPayload)
    return ok({"suggestions": []})


PLAN_SYSTEM = (
    "Bạn thiết kế một workflow đơn giản theo mô tả. Trả lời DUY NHẤT một đối tượng JSON gồm: \"title\", \"description\", "
    "\"app_name\" (ngắn), \"icon\" (một emoji), \"nodes\" (danh sách các bước theo thứ tự, mỗi bước có \"label\", \"node_type\" là "
    "\"start\", \"llm\", \"end\" hoặc \"answer\", và \"purpose\"), \"start_inputs\" (danh sách đầu vào, mỗi mục có \"variable\" "
    "dạng snake_case, \"label\", \"type\" là \"text-input\" hoặc \"paragraph\"). Bước đầu là start; workflow kết thúc bằng end, "
    "chatflow (mode advanced-chat) kết thúc bằng answer và start không có đầu vào."
)


def _available_tools(tenant_id) -> list:
    """The workspace's plugin tools, offered to the planner (Dify asks the daemon the same, flow w)."""
    from apps.plugins import daemon

    try:
        return daemon.request("GET", str(tenant_id), "management/tools", params={"page": 1, "page_size": 256}) or []
    except Exception:  # noqa: BLE001 - the planner works without tools
        return []


def _plan(tenant_id, model: dict, mode: str, instruction: str) -> dict:
    parsed = _json_block(_ask(_llm(model, tenant_id, max_tokens=1536), PLAN_SYSTEM, f"mode: {mode}\n\n{instruction}"))
    plan = parsed if isinstance(parsed, dict) else {}
    nodes = [n for n in plan.get("nodes") or [] if isinstance(n, dict)]
    last = "answer" if mode == "advanced-chat" else "end"
    if not nodes or nodes[0].get("node_type") != "start":
        nodes.insert(0, {"label": "Start", "node_type": "start", "purpose": ""})
    if nodes[-1].get("node_type") not in ("end", "answer"):
        nodes.append({"label": last.title(), "node_type": last, "purpose": ""})
    if not any(n.get("node_type") == "llm" for n in nodes):
        nodes.insert(1, {"label": "LLM", "node_type": "llm", "purpose": instruction})
    inputs = [] if mode == "advanced-chat" else [i for i in plan.get("start_inputs") or [] if isinstance(i, dict) and i.get("variable")]
    return {"title": str(plan.get("title") or ""), "description": str(plan.get("description") or ""),
            "app_name": str(plan.get("app_name") or ""), "icon": str(plan.get("icon") or "🤖"), "mode": mode,
            "nodes": [{"label": str(n.get("label") or n.get("node_type")), "node_type": n.get("node_type"),
                       "purpose": str(n.get("purpose") or "")}
                      for n in nodes],
            "start_inputs": [{"variable": str(i["variable"]), "label": str(i.get("label") or i["variable"]),
                              "type": i.get("type") if i.get("type") in ("text-input", "paragraph") else "text-input"} for i in inputs]}


NODE_SYSTEM = (
    "Bạn viết prompt hệ thống cho một bước LLM trong workflow. Trả lời DUY NHẤT nội dung prompt: rõ ràng, ngắn gọn, nói đúng việc "
    "bước này phải làm với đầu vào nhận được. Viết cùng ngôn ngữ với mô tả."
)


def _build_nodes(tenant_id, model: dict, plan: dict, instruction: str) -> dict:
    """Ask the model for the prompt of each model node, several nodes at a time."""
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connection

    steps = [step for step in plan["nodes"] if step["node_type"] == "llm"]

    def build(step: dict) -> str:
        try:
            user = f"Workflow: {plan['description'] or instruction}\nBước: {step['label']}\nViệc cần làm: {step['purpose'] or instruction}"
            return _ask(_llm(model, tenant_id, max_tokens=1024), NODE_SYSTEM, user).strip()
        finally:
            connection.close()  # the worker thread's own database connection

    if steps:
        with ThreadPoolExecutor(max_workers=max(1, settings.WORKFLOW_GENERATOR_NODE_BUILDER_MAX_WORKERS)) as pool:
            for step, prompt in zip(steps, pool.map(build, steps), strict=True):
                step["prompt"] = prompt or step["purpose"]
    return plan


def _graph(plan: dict, model: dict) -> dict:
    nodes, edges = [], []
    ids = [f"node{i + 1}" for i in range(len(plan["nodes"]))]
    first_input = plan["start_inputs"][0]["variable"] if plan["start_inputs"] else None
    last_llm = None
    for index, (node_id, step) in enumerate(zip(ids, plan["nodes"], strict=True)):
        kind = step["node_type"]
        data: dict = {"type": kind, "title": step["label"], "desc": step["purpose"], "selected": False}
        if kind == "start":
            data["variables"] = [{"variable": i["variable"], "label": i["label"], "type": i["type"], "required": True,
                                  **({"max_length": 256} if i["type"] == "text-input" else {}),
                                  "options": []} for i in plan["start_inputs"]]
        elif kind == "llm":
            source = f"{{{{#{ids[0]}.{first_input}#}}}}" if first_input else "{{#sys.query#}}"
            data.update(model={**{k: v for k, v in model.items() if k != "completion_params"}, "completion_params": {"temperature": 0.7}},
                        prompt_template=[{"role": "system", "text": step.get("prompt") or step["purpose"]},
                                         {"role": "user", "text": source}],
                        context={"enabled": False, "variable_selector": []}, vision={"enabled": False})
            last_llm = node_id
        elif kind == "end":
            data["outputs"] = [{"variable": "result", "value_selector": [last_llm, "text"]}] if last_llm else []
        elif kind == "answer":
            data["answer"] = f"{{{{#{last_llm}.text#}}}}" if last_llm else ""
            data["variables"] = []
        position = {"x": 80.0 + 320.0 * index, "y": 280.0}
        nodes.append({"id": node_id, "type": "custom", "position": position, "data": data, "positionAbsolute": dict(position), "width": 244,
                      "height": 100, "sourcePosition": "right", "targetPosition": "left"})
    for (a, step_a), (b, step_b) in zip(zip(ids, plan["nodes"], strict=True), list(zip(ids, plan["nodes"], strict=True))[1:], strict=False):
        edges.append({"id": f"{a}-source-{b}-target", "source": a, "target": b, "type": "custom", "sourceHandle": "source",
                      "targetHandle": "target", "data": {"sourceType": step_a["node_type"], "targetType": step_b["node_type"],
                                                         "isInIteration": False, "isInLoop": False}})
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0.0, "y": 0.0, "zoom": 0.7}}


def _result(plan: dict, model: dict) -> dict:
    return {"graph": _graph(plan, model), "message": plan["description"], "app_name": plan["app_name"], "icon": plan["icon"], "error": "",
            "errors": [], "mode": plan["mode"]}


def _workflow_payload(request) -> WorkflowGeneratePayload:
    from core.payload import json_body

    data = json_body(request) or {}
    missing = [{"type": "missing", "loc": [k], "msg": "Field required"} for k in ("mode", "instruction", "model_config") if k not in data]
    if missing:
        raise ApiError(422, "unprocessable_entity", json.dumps(missing))
    payload = body(request, WorkflowGeneratePayload)
    payload.model_config_ = data["model_config"]
    return payload


@console
def workflow_generate(request, ctx):
    payload = _workflow_payload(request)
    mode = "workflow" if payload.mode == "auto" else payload.mode
    _available_tools(ctx.tenant.id)
    plan = _plan(ctx.tenant.id, payload.model_config_ or {}, mode, payload.instruction)
    _build_nodes(ctx.tenant.id, payload.model_config_ or {}, plan, payload.instruction)
    return ok(_result(plan, payload.model_config_ or {}))


@console
def workflow_generate_stream(request, ctx):
    from django.http import StreamingHttpResponse

    from core.http import live_stream

    payload = _workflow_payload(request)
    mode = "workflow" if payload.mode == "auto" else payload.mode
    tenant_id = ctx.tenant.id
    _available_tools(tenant_id)

    def events():
        plan = _plan(tenant_id, payload.model_config_ or {}, mode, payload.instruction)
        yield "data: " + json.dumps({"event": "plan", **{k: plan[k] for k in ("title", "description", "app_name", "icon", "mode", "nodes",
                                                                                  "start_inputs")}}, ensure_ascii=False) + "\n\n"
        _build_nodes(tenant_id, payload.model_config_ or {}, plan, payload.instruction)
        yield "data: " + json.dumps({"event": "result", **_result(plan, payload.model_config_ or {})}, ensure_ascii=False) + "\n\n"

    resp = StreamingHttpResponse(live_stream(events()), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    return resp
