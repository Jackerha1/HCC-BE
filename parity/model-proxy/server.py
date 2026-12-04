"""OpenAI-compatible record/replay proxy for LLM, embedding and rerank calls.

Dify's "OpenAI-API-compatible" model provider points at this server
(http://host.docker.internal:8091/v1). Every POST/GET under /v1/ is keyed by its normalised
request (see paritylib/modelcache.py):

  record      cache first; on a miss, forward to the upstream (OpenRouter) and store the answer
  replay      cache only; a miss returns HTTP 599 and never opens a network connection
  passthrough forward without caching

Streaming answers are stored as their list of SSE events and replayed in the same order.
The Authorization header Dify sends is forwarded upstream as is; the proxy holds no key.

A chat request whose last message contains one of the SYNTHETIC markers gets a synthetic answer
instead (no cache, no upstream): the first chunk at once, then each further chunk after the marker's
pause. Flows use SLOW_MARKER to stop an answer while it streams (the stop lands in the 4 s pause, so
the partial answer is the first chunk on every run; replayed answers otherwise stream in a few
milliseconds), and the long markers for an answer longer than Dify's output moderation buffer
(MODERATION_BUFFER_SIZE, 300 characters), clean or with a blocked keyword ("cấm") in its 6th chunk.
TICK_MARKER and SILENT_MARKER answers last over 20 s (keep-alive pings): five chunks 6 s apart, never
10 s without a chunk, and two chunks 22 s apart.

AGENT_MODEL (web-agents) is a scripted agent: asked to change the prompt, it calls the sandbox's shell tool once to
replace the prompt through the dify-agent CLI, then reports it; other messages get a fixed reply. It never reaches the
upstream. As the console's Skill Authoring assistant (web-skills) it answers one fixed SKILL.md draft.

CANVAS_MODEL (Phase 11: canvas, app editors, web apps) is a scripted chat model that never reaches the upstream either:
a fixed answer to any question, the first category to a question classifier, a tool call with sample values when
given tools (a parameter extractor's function calling, an agent's tools) and the fixed answer once the tool's result
came back, three fixed questions to the suggested-questions prompt and a fixed title to
the conversation-title prompt. The SYNTHETIC markers keep working with it (a slow stream to stop, a long answer).

The credential checks of CHECK_MODELS (the OpenAI plugin's gpt-4o-mini, the OpenRouter plugin's openrouter/auto, a model
the browser flows add) get a one-word synthetic answer, never reaching the upstream, and
POST /v1/moderations answers synthetically too (OpenRouter has no moderation endpoint): each input is
flagged, in category "harassment", when it contains the blocked keyword "cấm". The OpenAI plugin's
moderation model (Phase 9, content moderation of an app) reaches it through `openai_api_base`.

Speech never reaches the upstream either (OpenRouter has no audio endpoints): POST /v1/audio/speech (text to speech,
the OpenAI-API-compatible plugin's TTS models) answers SPEECH_FILE, a 0.4 s tone in MP3, and POST
/v1/audio/transcriptions (its speech-to-text models) answers TRANSCRIPT, whatever the audio (web-explore-installed).

Run:   uv run python model-proxy/server.py --mode record --port 8091
Admin: GET /__proxy__/stats, POST /__proxy__/mode {"mode": "replay"}
"""

import argparse
import json
import re
import sys
from pathlib import Path

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paritylib import modelcache  # noqa: E402

MODES = ("record", "replay", "passthrough")
SLOW_MARKER = "[[parity:slow-stream]]"
SLOW_PAUSE = 4.0
SLOW_CHUNKS = ["Phần một.", " Phần hai.", " Phần ba."]
LONG_CHUNKS = [f"Đoạn {i}: giấy phép lái xe được cấp theo hạng, mỗi hạng ứng với loại xe và độ tuổi tối thiểu riêng. "
               for i in range(1, 11)]
FLAGGED_CHUNKS = [part.replace("được cấp", "bị cấm cấp") if index == 5 else part for index, part in enumerate(LONG_CHUNKS)]
TAIL_FLAGGED_CHUNKS = [part.replace("được cấp", "bị cấm cấp") if index == 9 else part for index, part in enumerate(LONG_CHUNKS)]
TICK_MARKER = "[[parity:tick-stream]]"
SILENT_MARKER = "[[parity:silent-stream]]"
SYNTHETIC = {  # checked in this order: the flagged markers contain the clean one's prefix
    TICK_MARKER: (["Một.", " Hai.", " Ba.", " Bốn.", " Năm."], 6.0),
    SILENT_MARKER: (["Mở đầu.", " Kết thúc."], 22.0),
    "[[parity:long-stream-flagged-tail]]": (TAIL_FLAGGED_CHUNKS, 0.5),
    "[[parity:long-stream-flagged]]": (FLAGGED_CHUNKS, 0.5),
    "[[parity:long-stream]]": (LONG_CHUNKS, 0.5),
    SLOW_MARKER: (SLOW_CHUNKS, SLOW_PAUSE),
}
SPEECH_FILE = Path(__file__).with_name("speech-answer.mp3")
TRANSCRIPT = "Hạng A1 là gì?"
FORWARD_HEADERS = ("authorization", "content-type", "accept", "http-referer", "x-title")


class ProxyState:
    def __init__(self, mode: str, upstream: str):
        self.mode = mode
        self.upstream = upstream.rstrip("/")
        self.rules = modelcache.load_rules()
        self.stats = {"hits": 0, "misses": 0, "upstream_calls": 0, "errors": 0, "stored": 0}


STATE: ProxyState


def _sse_events(text: str):
    return [chunk for chunk in text.replace("\r\n", "\n").split("\n\n") if chunk.strip()]


def _replay_response(entry: dict):
    headers = {"content-type": entry.get("content_type", "application/json")}
    if entry.get("stream") is not None:
        events = entry["stream"]

        async def gen():
            for event in events:
                yield (event + "\n\n").encode()

        return StreamingResponse(gen(), status_code=entry["status"], headers=headers)
    return Response(entry["body"].encode(), status_code=entry["status"], headers=headers)


async def _forward(request: Request, path: str, body: bytes, normalized: dict, key: str | None, order=None):
    STATE.stats["upstream_calls"] += 1
    url = f"{STATE.upstream}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARD_HEADERS}
    wants_stream = isinstance(normalized.get("body"), dict) and normalized["body"].get("stream") is True
    client = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20))
    upstream_req = client.build_request(request.method, url, content=body, headers=headers, params=request.query_params)
    resp = await client.send(upstream_req, stream=True)
    content_type = resp.headers.get("content-type", "application/json")

    if wants_stream and resp.status_code == 200 and content_type.startswith("text/event-stream"):
        collected = []

        async def gen():
            try:
                async for chunk in resp.aiter_text():
                    collected.append(chunk)
                    yield chunk.encode()
            finally:
                await resp.aclose()
                await client.aclose()
            if key:
                entry = {"request": normalized, "status": 200, "content_type": content_type, "stream": _sse_events("".join(collected))}
                raw = body.decode("utf-8", "replace")
                if modelcache.rebinds(STATE.rules, raw):
                    entry["raw"] = raw  # kept to rebind run-specific values when the answer is served again
                modelcache.store(key, entry)
                STATE.stats["stored"] += 1

        return StreamingResponse(gen(), status_code=200, headers={"content-type": content_type})

    data = await resp.aread()
    await resp.aclose()
    await client.aclose()
    text = data.decode("utf-8", "replace")
    # Client errors of the upstream (an unknown model id) are as repeatable as answers, so they are
    # cached too; server errors (5xx) are not.
    if key and resp.status_code < 500:
        stored = text
        if order is not None:  # store rerank indexes in sorted-document space
            stored = modelcache.remap_rerank_indexes(text, {req_pos: sorted_pos for sorted_pos, req_pos in enumerate(order)})
        entry = {"request": normalized, "status": resp.status_code, "content_type": content_type, "body": stored}
        raw = body.decode("utf-8", "replace")
        if modelcache.rebinds(STATE.rules, raw):
            entry["raw"] = raw
        modelcache.store(key, entry)
        STATE.stats["stored"] += 1
    elif resp.status_code != 200:
        STATE.stats["errors"] += 1
    return Response(data, status_code=resp.status_code, headers={"content-type": content_type})


# Chat models of the OpenAI plugin's credential check (its validate_model): OpenRouter names them differently
# ("openai/gpt-4o-mini"), so the check gets a synthetic one-word answer instead of a cache entry or an upstream call.
CHECK_MODELS = {
    "gpt-4o-mini": ["pong"],
    "openrouter/auto": ["pong"],  # the OpenRouter plugin's credential check, when its API base URL is this proxy (web-model-providers)
    "parity/kiem-tra-web": ["pong"],  # a model added in the browser to the OpenAI-API-compatible provider (web-model-providers)
}


AGENT_MODEL = "parity/agent-web"  # the model of the agent the browser flow builds (web-agents): scripted, never upstream
AGENT_PROMPT = ("Bạn là trợ lý tra cứu thủ tục hành chính. Trả lời ngắn gọn bằng tiếng Việt.\n"
                "Luôn hỏi người dùng đang ở tỉnh nào trước khi trả lời.")
AGENT_DONE = "Đã cập nhật prompt: trợ lý sẽ hỏi tỉnh của người dùng trước khi trả lời."
AGENT_REPLY = "Bạn đang ở tỉnh nào? Tôi sẽ hướng dẫn hồ sơ cấp đổi GPLX theo nơi bạn ở."
SKILL_DRAFT = ("---\nname: tra-cuu-gplx\ndescription: Tra cứu hồ sơ và lệ phí cấp đổi giấy phép lái xe.\n"
               "metadata:\n  display-name: Tra cứu GPLX\n---\n\n# Tra cứu GPLX\n\n"
               "1. Hỏi người dùng đang ở tỉnh nào.\n2. Liệt kê hồ sơ: đơn đề nghị, giấy khám sức khỏe, bản sao GPLX cũ.\n")
SKILL_ANSWER = json.dumps({  # the Skill Authoring assistant's JSON answer (web-skills)
    "reply": "Đã soạn SKILL.md cho kỹ năng tra cứu GPLX.",
    "suggested_name": "tra-cuu-gplx", "suggested_display_name": "Tra cứu GPLX",
    "suggestions": ["Thêm tài liệu tham khảo", "Hoàn tất kỹ năng"],
    "operations": [{"operation": "upsert_text", "path": "SKILL.md", "mime_type": "text/markdown", "content": SKILL_DRAFT}],
}, ensure_ascii=False)


def _agent_turn(request: dict) -> dict:
    """The scripted agent of AGENT_MODEL, as one assistant message. Asked to change the prompt ("prompt" in the last
    user message, the Build chat), it calls the sandbox's shell tool once to replace the prompt through the
    dify-agent CLI, and says so once the tool has answered. Any other user message (the published agent's chat) gets
    AGENT_REPLY. As the Skill Authoring assistant (its system prompt), it answers SKILL_ANSWER: one SKILL.md draft.
    A request without tools (a title, a credential check) gets a short text."""
    messages = request.get("messages") or []
    system = next((m.get("content") for m in messages if m.get("role") == "system"), "")
    if "Skill Authoring assistant" in json.dumps(system):
        return {"role": "assistant", "content": SKILL_ANSWER}
    tools = [tool.get("function", {}) for tool in request.get("tools") or []]
    shell = next((tool for tool in tools if "shell" in tool.get("name", "")), None)
    if shell is None:
        return {"role": "assistant", "content": "Trợ lý thử"}
    if messages and messages[-1].get("role") == "tool":
        return {"role": "assistant", "content": AGENT_DONE}
    asked = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    if "prompt" not in json.dumps(asked, ensure_ascii=False):
        return {"role": "assistant", "content": AGENT_REPLY}
    params = shell.get("parameters") or {}
    argument = (params.get("required") or list(params.get("properties") or {}) or ["script"])[0]
    script = f"printf '%s' '{AGENT_PROMPT}' | dify-agent config prompt push -"
    call = {"id": "call_parity_agent", "type": "function",
            "function": {"name": shell["name"], "arguments": json.dumps({argument: script}, ensure_ascii=False)}}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


CANVAS_MODEL = "parity/canvas-web"  # the model of the canvas, app editor and web app flows (Phase 11): scripted
CANVAS_ANSWER = "Hồ sơ cấp đổi giấy phép lái xe gồm đơn đề nghị, giấy khám sức khỏe và bản sao giấy phép lái xe cũ."
CANVAS_SUGGESTIONS = ["Lệ phí bao nhiêu?", "Nộp hồ sơ ở đâu?", "Bao lâu thì có kết quả?"]
CANVAS_TITLE = "Hồ sơ đổi giấy phép lái xe"
_CATEGORY = re.compile(r'"category_id":\s*"([^"]+)",\s*"category_name":\s*"([^"]*)"')


def _sample(schema: dict):
    """A sample value of a JSON schema (the parameter extractor's tool parameters)."""
    kind = schema.get("type")
    if kind == "object":
        return {name: _sample(sub) for name, sub in (schema.get("properties") or {}).items()}
    if kind == "array":
        return [_sample(schema.get("items") or {"type": "string"})]
    if kind in ("number", "integer"):
        return 2
    if kind == "boolean":
        return True
    if schema.get("enum"):
        return schema["enum"][0]
    return "Hà Nội"


def _content_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content or ""


def _canvas_turn(request: dict) -> dict:
    """The scripted answer of CANVAS_MODEL, as one assistant message (see the module docstring)."""
    messages = request.get("messages") or []
    every = " ".join(_content_text(m) for m in messages)
    last_user = next((_content_text(m) for m in reversed(messages) if m.get("role") == "user"), "")
    tools = [tool.get("function", {}) for tool in request.get("tools") or []]
    if tools and not (messages and messages[-1].get("role") == "tool"):  # a tool's result came back: answer
        tool = tools[0]
        call = {"id": "call_parity_canvas", "type": "function",
                "function": {"name": tool.get("name", ""),
                             "arguments": json.dumps(_sample(tool.get("parameters") or {}), ensure_ascii=False)}}
        return {"role": "assistant", "content": None, "tool_calls": [call]}
    category = _CATEGORY.search(last_user) if '"input_text"' in last_user else None
    if category:
        answer = {"keywords": ["giấy phép lái xe"], "category_id": category.group(1), "category_name": category.group(2)}
        return {"role": "assistant", "content": "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"}
    if "three most likely questions" in every:
        return {"role": "assistant", "content": json.dumps(CANVAS_SUGGESTIONS, ensure_ascii=False)}
    if '"Your Output"' in every:
        title = {"Language Type": "Vietnamese", "Your Reasoning": "Hỏi về hồ sơ", "Your Output": CANVAS_TITLE}
        return {"role": "assistant", "content": json.dumps(title, ensure_ascii=False)}
    return {"role": "assistant", "content": CANVAS_ANSWER}


def _model_of(body: bytes) -> str:
    try:
        return json.loads(body).get("model") or ""
    except (ValueError, AttributeError):
        return ""


def _agent_answer(body: bytes):
    return _scripted_answer(body, _agent_turn(json.loads(body)))


def _scripted_answer(body: bytes, message: dict):
    """One scripted assistant message, as a chat completion or its stream."""
    request = json.loads(body)
    model = request.get("model", "")
    finish = "tool_calls" if message.get("tool_calls") else "stop"
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    head = {"id": "gen-parity-scripted", "created": 0, "model": model}
    if not request.get("stream"):
        return JSONResponse({**head, "object": "chat.completion", "usage": usage,
                             "choices": [{"index": 0, "message": message, "finish_reason": finish}]})
    delta = {"role": "assistant"}
    if message.get("tool_calls"):
        delta["tool_calls"] = [{"index": 0, **message["tool_calls"][0]}]
    else:
        delta["content"] = message["content"]

    def event(choice_delta: dict, finish_reason=None, with_usage=False) -> bytes:
        choice = {"index": 0, "delta": choice_delta, "finish_reason": finish_reason}
        out = {**head, "object": "chat.completion.chunk", "choices": [choice]}
        if with_usage:
            out["usage"] = usage
        return ("data: " + json.dumps(out, ensure_ascii=False) + "\n\n").encode()

    async def gen():
        yield event(delta)
        yield event({}, finish, with_usage=True)
        yield b"data: [DONE]\n\n"

    return StreamingResponse(gen(), status_code=200, headers={"content-type": "text/event-stream"})


def _synthetic(path: str, body: bytes) -> tuple[list[str], float] | None:
    if not path.rstrip("/").endswith("chat/completions"):
        return None
    try:
        request = json.loads(body)
        messages = request.get("messages") or []
    except (ValueError, AttributeError):
        return None
    if request.get("model") in CHECK_MODELS:
        return CHECK_MODELS[request["model"]], 0.0
    last = json.dumps(messages[-1].get("content") if messages and isinstance(messages[-1], dict) else "", ensure_ascii=False)
    return next((answer for marker, answer in SYNTHETIC.items() if marker in last), None)


def _slow_answer(body: bytes, chunks: list[str] = SLOW_CHUNKS, pause: float = SLOW_PAUSE):
    """The synthetic answer of a marked request (see the module docstring)."""
    import asyncio

    request = json.loads(body)
    model = request.get("model", "")

    def chunk(content: str, finish=None, usage=None) -> str:
        out = {"id": "gen-parity-slow", "object": "chat.completion.chunk", "created": 0, "model": model,
               "choices": [{"index": 0, "delta": {"content": content, "role": "assistant"}, "finish_reason": finish}]}
        if usage:
            out["usage"] = usage
        return "data: " + json.dumps(out, ensure_ascii=False) + "\n\n"

    usage = {"prompt_tokens": 10, "completion_tokens": len(chunks), "total_tokens": 10 + len(chunks)}
    if not request.get("stream"):
        message = {"role": "assistant", "content": "".join(chunks)}
        return JSONResponse({"id": "gen-parity-slow", "object": "chat.completion", "created": 0, "model": model,
                             "choices": [{"index": 0, "message": message, "finish_reason": "stop"}], "usage": usage})

    async def gen():
        for index, part in enumerate(chunks):
            if index:
                await asyncio.sleep(pause)
            yield chunk(part).encode()
        yield chunk("", "stop", usage).encode()
        yield b"data: [DONE]\n\n"

    return StreamingResponse(gen(), status_code=200, headers={"content-type": "text/event-stream"})


MODERATION_CATEGORIES = ("harassment", "harassment/threatening", "hate", "hate/threatening", "illicit", "illicit/violent",
                         "self-harm", "self-harm/instructions", "self-harm/intent", "sexual", "sexual/minors", "violence",
                         "violence/graphic")


def _moderation(body: bytes) -> JSONResponse:
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        payload = {}
    items = payload.get("input")
    items = items if isinstance(items, list) else [items]
    results = []
    for item in items:
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        flagged = "cấm" in (text or "")
        categories = {name: flagged and name == "harassment" for name in MODERATION_CATEGORIES}
        scores = {name: (0.97 if categories[name] else 0.0001) for name in MODERATION_CATEGORIES}
        results.append({"flagged": flagged, "categories": categories, "category_scores": scores,
                        "category_applied_input_types": {name: ["text"] for name in MODERATION_CATEGORIES}})
    STATE.stats["moderations"] = STATE.stats.get("moderations", 0) + 1
    return JSONResponse({"id": "modr-parity", "model": payload.get("model") or "omni-moderation-latest", "results": results})


async def proxy(request: Request):
    path = request.path_params["path"]
    body = await request.body()
    if request.method == "POST" and path.rstrip("/") == "moderations":
        return _moderation(body)
    if request.method == "POST" and path.rstrip("/") == "audio/speech":
        STATE.stats["speech"] = STATE.stats.get("speech", 0) + 1
        return Response(SPEECH_FILE.read_bytes(), media_type="audio/mpeg")
    if request.method == "POST" and path.rstrip("/") == "audio/transcriptions":
        STATE.stats["transcriptions"] = STATE.stats.get("transcriptions", 0) + 1
        return JSONResponse({"text": TRANSCRIPT})
    if path.rstrip("/").endswith("chat/completions") and _model_of(body) == AGENT_MODEL:
        STATE.stats["agent"] = STATE.stats.get("agent", 0) + 1
        return _agent_answer(body)
    synthetic = _synthetic(path, body)
    if synthetic is None and path.rstrip("/").endswith("chat/completions") and _model_of(body) == CANVAS_MODEL:
        STATE.stats["canvas"] = STATE.stats.get("canvas", 0) + 1
        return _scripted_answer(body, _canvas_turn(json.loads(body)))
    if synthetic is not None:
        STATE.stats["slow"] = STATE.stats.get("slow", 0) + 1
        return _slow_answer(body, *synthetic)
    normalized = modelcache.normalize_request(request.method, path, body, STATE.rules)
    if STATE.mode == "passthrough":
        return await _forward(request, path, body, normalized, None)
    order = modelcache.rerank_order(normalized["body"]) if path.rstrip("/").endswith("rerank") else None
    if order is not None:
        normalized = {**normalized, "body": modelcache.canonical_rerank_body(normalized["body"], order)}
    key = modelcache.cache_key(normalized)
    entry = modelcache.load(key)
    if entry is not None:
        STATE.stats["hits"] += 1
        if entry.get("raw"):
            mapping = modelcache.rebind_map(STATE.rules, entry["raw"], body.decode("utf-8", "replace"))
            if mapping:
                entry = {**entry, "stream": [modelcache.apply_map(e, mapping) for e in entry["stream"]] if entry.get("stream") else None,
                         "body": modelcache.apply_map(entry["body"], mapping) if entry.get("body") else entry.get("body")}
        return _replay_response(_serve_rerank(entry, order))
    STATE.stats["misses"] += 1
    if STATE.mode == "replay":
        STATE.stats["errors"] += 1
        modelcache.store_miss(key, normalized)
        return JSONResponse({"error": {"message": f"model-proxy replay miss for key {key}", "type": "replay_miss"}}, status_code=599)
    response = await _forward(request, path, body, normalized, key, order)
    if order is not None and (stored := modelcache.load(key)) is not None:
        return _replay_response(_serve_rerank(stored, order))  # same tie-break and order as a cache hit
    return response


def _serve_rerank(entry: dict, order):
    """Rerank entries are stored in sorted-document space: break ties there, then map back."""
    if order is None or "body" not in entry:
        return entry
    body = modelcache.break_rerank_ties(entry["body"])
    return {**entry, "body": modelcache.remap_rerank_indexes(body, dict(enumerate(order)))}


async def stats(_: Request):
    return JSONResponse({"mode": STATE.mode, "upstream": STATE.upstream, **STATE.stats})


async def set_mode(request: Request):
    mode = (await request.json()).get("mode")
    if mode not in MODES:
        return JSONResponse({"error": f"mode must be one of {MODES}"}, status_code=400)
    STATE.mode = mode
    if (await request.json()).get("reset_stats"):
        STATE.stats = dict.fromkeys(STATE.stats, 0)
    return JSONResponse({"mode": STATE.mode})


app = Starlette(routes=[
    Route("/__proxy__/stats", stats, methods=["GET"]),
    Route("/__proxy__/mode", set_mode, methods=["POST"]),
    Route("/v1/{path:path}", proxy, methods=["GET", "POST"]),
])


def main():
    global STATE
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=MODES, default="record")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--upstream", default="https://openrouter.ai/api/v1")
    args = ap.parse_args()
    STATE = ProxyState(args.mode, args.upstream)
    print(json.dumps({"model_proxy": "starting", "mode": args.mode, "port": args.port, "upstream": args.upstream}), flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
