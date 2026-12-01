"""Flow (q): one sample graph per node type in a workflow app, run as a whole (draft run, SSE) and
node by node (single-node run, last run), then read back as the console shows a run. See
flows/q-workflow-nodes.md."""

import runpy
from pathlib import Path

from paritylib import wf
from paritylib.wf import FAKE_HTTP, Graph, condition, end_outputs, sel, var

K = runpy.run_path(str(Path(__file__).with_name("k-knowledge-crud.py")))
DOCS = Path(__file__).resolve().parents[1] / "fixtures" / "docs"

PY_TYPES = '''
def main(x: float, words: str) -> dict:
    items = [w for w in words.split() if w]
    return {
        "text": " | ".join(items),
        "number": x * 2.5,
        "flag": x > 3,
        "obj": {"count": len(items), "first": items[0] if items else "", "nested": {"x": x}},
        "strings": items,
        "numbers": [len(w) for w in items],
        "objects": [{"word": w, "len": len(w)} for w in items],
    }
'''
JS_CODE = '''
function main({x, words}) {
    const items = words.split(" ").filter(Boolean);
    return {upper: items.map(w => w.toUpperCase()).join("-"), total: items.length + x};
}
'''
PY_FAIL = '''
def main(x: float) -> dict:
    if x > 0:
        raise ValueError("x must not be positive")
    return {"result": "ok"}
'''
PY_LIST = '''
def main() -> dict:
    return {
        "numbers": [5, 3, 9, 1, 7],
        "words": ["chuối", "táo", "xoài", "cam", "ổi"],
        "files_like": [{"name": "b", "size": 2}, {"name": "a", "size": 1}],
    }
'''
TEMPLATE = """Xin chào {{ name }}{% if age >= 18 %} (người lớn){% endif %}.
Thành phố: {{ city | upper }}
{% for word in bio.split() %}- {{ loop.index }}. {{ word }}
{% endfor %}Đồng ý: {{ agree }}; meta: {{ meta.key if meta else '' }}"""


def basic(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", "Bắt đầu", variables=[
        var("name"), var("bio", "paragraph"), var("city", "select", options=["Hà Nội", "Huế", "Cần Thơ"]),
        var("age", "number"), var("agree", "checkbox", required=False), var("meta", "json_object", required=False),
    ])
    g.node("tpl", "template-transform", "Ghép chuỗi", template=TEMPLATE,
           variables=[sel("start", "name"), sel("start", "bio"), sel("start", "city"), sel("start", "age"), sel("start", "agree"),
                      sel("start", "meta")])
    g.node("end", "end", "Kết thúc", outputs=end_outputs(("out", "tpl", "output"), ("age", "start", "age")))
    g.chain("start", "tpl", "end")
    c.step("basic:sync")
    draft.sync(g.build())
    draft.read()
    c.step("basic:run")
    inputs = {"name": "An", "bio": "học lái xe hạng B", "city": "Huế", "age": 20, "agree": True, "meta": {"key": "v1"}}
    wf.inspect_run(c, app, wf.run_id(draft.run(inputs)))
    c.step("basic:run-missing-input")  # a required input left out
    draft.run({"name": "An"}, expect=(200, 400))
    c.step("basic:node-run")
    draft.node_run("tpl", {"tpl.name": "Bình", "tpl.bio": "một hai", "tpl.city": "Hà Nội", "tpl.age": 15, "tpl.agree": False,
                           "tpl.meta": {"key": "k"}})
    c.get(f"{draft.base}/nodes/tpl/last-run")
    draft.node_run("start", {"name": "Chi", "bio": "x", "city": "Huế", "age": 3})
    c.get(f"{draft.base}/nodes/start/last-run")


def code(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[var("x", "number"), var("words")])
    g.node("py", "code", "Python", code_language="python3", code=PY_TYPES, variables=[sel("start", "x"), sel("start", "words")],
           outputs={"text": {"type": "string", "children": None}, "number": {"type": "number", "children": None},
                    "flag": {"type": "boolean", "children": None}, "obj": {"type": "object", "children": None},
                    "strings": {"type": "array[string]", "children": None}, "numbers": {"type": "array[number]", "children": None},
                    "objects": {"type": "array[object]", "children": None}})
    g.node("js", "code", "JavaScript", code_language="javascript", code=JS_CODE, variables=[sel("start", "x"), sel("start", "words")],
           outputs={"upper": {"type": "string", "children": None}, "total": {"type": "number", "children": None}})
    g.node("end", "end", outputs=end_outputs(("text", "py", "text"), ("obj", "py", "obj"), ("objects", "py", "objects"),
                                             ("upper", "js", "upper"), ("total", "js", "total"), ("flag", "py", "flag")))
    g.chain("start", "py", "js", "end")
    c.step("code:sync")
    draft.sync(g.build())
    c.step("code:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"x": 4, "words": "giấy phép lái xe"})))
    c.step("code:node-run")
    draft.node_run("py", {"py.x": 1.5, "py.words": "một"})
    draft.node_run("js", {"js.x": 2, "js.words": "a b c"})
    c.get(f"{draft.base}/nodes/js/last-run")
    c.step("code:node-run-empty")
    draft.node_run("py", {"py.x": 1, "py.words": ""})
    c.step("code:bad-output")  # an output of another type than declared fails the node
    g = Graph()
    g.node("start", "start", variables=[var("x", "number")])
    g.node("bad", "code", "Sai kiểu", code_language="python3", code="def main(x: float) -> dict:\n    return {'n': 'không phải số'}\n",
           variables=[sel("start", "x")], outputs={"n": {"type": "number", "children": None}})
    g.node("end", "end", outputs=end_outputs(("n", "bad", "n")))
    g.chain("start", "bad", "end")
    draft.sync(g.build())
    wf.inspect_run(c, app, wf.run_id(draft.run({"x": 1})))


def errors(c, ctx, app, draft):
    """Error strategies of a failing node: stop the run, default value, fail branch; and retries."""
    g = Graph()
    g.node("start", "start", variables=[var("x", "number")])
    out = {"result": {"type": "string", "children": None}}
    g.node("stop", "code", "Dừng", code_language="python3", code=PY_FAIL, variables=[sel("start", "x")], outputs=out)
    g.node("end", "end", outputs=end_outputs(("result", "stop", "result")))
    g.chain("start", "stop", "end")
    c.step("errors:sync-stop")
    draft.sync(g.build())
    c.step("errors:run-stop")
    wf.inspect_run(c, app, wf.run_id(draft.run({"x": 1})))

    g = Graph()
    g.node("start", "start", variables=[var("x", "number")])
    g.node("dflt", "code", "Giá trị mặc định", code_language="python3", code=PY_FAIL, variables=[sel("start", "x")], outputs=out,
           error_strategy="default-value", default_value=[{"key": "result", "type": "string", "value": "mặc định"}],
           retry_config={"retry_enabled": True, "max_retries": 2, "retry_interval": 100})
    g.node("branch", "code", "Nhánh lỗi", code_language="python3", code=PY_FAIL, variables=[sel("start", "x")], outputs=out,
           error_strategy="fail-branch")
    g.node("ok", "template-transform", "Thành công", template="ok {{ r }}", variables=[{"variable": "r", "value_selector": ["branch", "result"]}])
    # The error message holds a traceback with the sandbox's random temp file name, so it goes to the end
    # node (compared after normalisation) rather than into a template (sent base64-encoded to the sandbox).
    g.node("bad", "template-transform", "Lỗi", template="lỗi: {{ t }}",
           variables=[{"variable": "t", "value_selector": ["branch", "error_type"]}])
    g.node("end", "end", outputs=end_outputs(("dflt", "dflt", "result"), ("ok", "ok", "output"), ("bad", "bad", "output"),
                                             ("message", "branch", "error_message")))
    g.chain("start", "dflt", "branch")
    g.edge("branch", "ok")
    g.edge("branch", "bad", "fail-branch")
    g.edge("ok", "end")
    g.edge("bad", "end")
    c.step("errors:sync-strategies")
    draft.sync(g.build())
    c.step("errors:run-failing")
    wf.inspect_run(c, app, wf.run_id(draft.run({"x": 2})))
    c.step("errors:run-passing")
    wf.inspect_run(c, app, wf.run_id(draft.run({"x": -1})))


def llm(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[var("question")])
    wf.llm_node(g, "llm", "Bạn là trợ lý ngắn gọn. Trả lời trong một câu.", "{{#start.question#}}")
    g.node("end", "end", outputs=end_outputs(("answer", "llm", "text"), ("finish", "llm", "finish_reason")))
    g.chain("start", "llm", "end")
    c.step("llm:sync")
    draft.sync(g.build())
    c.step("llm:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"question": "Thủ đô của Việt Nam là gì?"})))
    c.step("llm:node-run")
    draft.node_run("llm", {"llm.#start.question#": "Một năm có bao nhiêu tháng?"})
    c.step("llm:node-run-draft-values")  # inputs under unknown keys: the node reads the draft variables of the last run
    draft.node_run("llm", {"start.question": "Câu này không được dùng"})
    c.get(f"{draft.base}/nodes/llm/last-run")


def branches(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[var("score", "number"), var("name")])
    g.node("ifelse", "if-else", "Rẽ nhánh", cases=[
        {"case_id": "high", "logical_operator": "and", "conditions": [condition(["start", "score"], "≥", "8", "number")]},
        {"case_id": "mid", "logical_operator": "and", "conditions": [condition(["start", "name"], "contains", "a"),
                                                                    condition(["start", "score"], ">", "3", "number")]},
    ])
    for node_id, text in (("t_high", "giỏi"), ("t_mid", "khá"), ("t_low", "cần cố gắng")):
        g.node(node_id, "template-transform", text, template=f"{{{{ name }}}}: {text}", variables=[sel("start", "name")])
    g.node("agg", "variable-aggregator", "Gom biến", output_type="string",
           variables=[["t_high", "output"], ["t_mid", "output"], ["t_low", "output"]])
    g.node("end", "end", outputs=end_outputs(("result", "agg", "output")))
    g.edge("start", "ifelse")
    g.edge("ifelse", "t_high", "high")
    g.edge("ifelse", "t_mid", "mid")
    g.edge("ifelse", "t_low", "false")
    for node_id in ("t_high", "t_mid", "t_low"):
        g.edge(node_id, "agg")
    g.edge("agg", "end")
    c.step("branches:sync")
    draft.sync(g.build())
    for label, inputs in (("high", {"score": 9, "name": "Lan"}), ("mid", {"score": 5, "name": "Nam"}), ("low", {"score": 1, "name": "Tú"})):
        c.step(f"branches:run-{label}")
        wf.inspect_run(c, app, wf.run_id(draft.run(inputs)))
    c.step("branches:node-run")
    draft.node_run("ifelse", {"ifelse.#start.score#": 8, "ifelse.#start.name#": "Hà"})

    # the legacy aggregator type ("variable-assigner") and grouped aggregation
    g = Graph()
    g.node("start", "start", variables=[var("flag", "checkbox", required=False)])
    g.node("ifelse", "if-else", cases=[{"case_id": "true", "logical_operator": "and",
                                        "conditions": [condition(["start", "flag"], "is", True, "boolean")]}])
    g.node("a", "template-transform", template="nhánh có", variables=[])
    g.node("b", "template-transform", template="nhánh không", variables=[])
    g.node("legacy", "variable-assigner", "Gom (cũ)", output_type="string", variables=[["a", "output"], ["b", "output"]])
    g.node("grouped", "variable-aggregator", "Gom theo nhóm", output_type="string", variables=[],
           advanced_settings={"group_enabled": True, "groups": [
               {"groupId": "g1", "group_name": "Group1", "output_type": "string", "variables": [["a", "output"], ["b", "output"]]}]})
    g.node("end", "end", outputs=end_outputs(("legacy", "legacy", "output")) + [
        {"variable": "grouped", "value_selector": ["grouped", "Group1", "output"]}])
    g.edge("start", "ifelse")
    g.edge("ifelse", "a", "true")
    g.edge("ifelse", "b", "false")
    for node_id in ("a", "b"):
        g.edge(node_id, "legacy")
    g.edge("legacy", "grouped")
    g.edge("grouped", "end")
    c.step("branches:sync-legacy")
    draft.sync(g.build())
    c.step("branches:run-legacy")
    wf.inspect_run(c, app, wf.run_id(draft.run({"flag": True})))


def http(c, ctx, app, draft):
    no_auth = {"type": "no-auth", "config": None}
    bearer = {"type": "api-key", "config": {"type": "bearer", "api_key": "parity-http-key", "header": ""}}
    custom = {"type": "api-key", "config": {"type": "custom", "api_key": "k-123", "header": "X-Test-Key"}}
    timeout = {"connect": 10, "read": 60, "write": 20}
    g = Graph()
    g.node("start", "start", variables=[var("q"), var("n", "number")])
    g.node("get", "http-request", "GET", method="get", url=f"{FAKE_HTTP}/echo/search", authorization=bearer,
           headers="X-Test-Trace:trace-{{#start.n#}}\nAccept:application/json", params="q:{{#start.q#}}\npage:2",
           body={"type": "none", "data": []}, timeout=timeout, ssl_verify=True)
    g.node("post", "http-request", "POST JSON", method="post", url=f"{FAKE_HTTP}/echo/items", authorization=custom, headers="",
           params="", body={"type": "json", "data": [{"type": "text", "key": "", "value": '{"q": "{{#start.q#}}", "n": {{#start.n#}}}'}]},
           timeout=timeout)
    g.node("form", "http-request", "POST form", method="post", url=f"{FAKE_HTTP}/echo/form", authorization=no_auth, headers="", params="",
           body={"type": "x-www-form-urlencoded", "data": [{"type": "text", "key": "q", "value": "{{#start.q#}}"},
                                                          {"type": "text", "key": "lang", "value": "vi"}]}, timeout=timeout)
    g.node("multi", "http-request", "POST multipart", method="post", url=f"{FAKE_HTTP}/echo/upload", authorization=no_auth, headers="",
           params="", body={"type": "form-data", "data": [{"type": "text", "key": "note", "value": "{{#start.q#}}"}]}, timeout=timeout)
    g.node("raw", "http-request", "PUT raw", method="put", url=f"{FAKE_HTTP}/echo/raw", authorization=no_auth, headers="", params="",
           body={"type": "raw-text", "data": [{"type": "text", "key": "", "value": "dòng một\n{{#start.q#}}"}]}, timeout=timeout)
    g.node("json", "http-request", "GET JSON", method="get", url=f"{FAKE_HTTP}/json", authorization=no_auth, headers="", params="",
           body={"type": "none", "data": []}, timeout=timeout)
    g.node("file", "http-request", "GET file", method="get", url=f"{FAKE_HTTP}/files/report.txt", authorization=no_auth, headers="",
           params="", body={"type": "none", "data": []}, timeout=timeout)
    g.node("fail", "http-request", "GET 500", method="get", url=f"{FAKE_HTTP}/status/500", authorization=no_auth, headers="", params="",
           body={"type": "none", "data": []}, timeout=timeout, error_strategy="fail-branch",
           retry_config={"retry_enabled": False, "max_retries": 0, "retry_interval": 0})
    g.node("end", "end", outputs=end_outputs(("get", "get", "body"), ("post", "post", "body"), ("form", "form", "body"),
                                             ("multi", "multi", "status_code"), ("raw", "raw", "body"), ("json", "json", "body"),
                                             ("files", "file", "files"), ("fail", "fail", "status_code")))
    g.chain("start", "get", "post", "form", "multi", "raw", "json", "file", "fail", "end")
    g.edge("fail", "end", "fail-branch")
    c.step("http:sync")
    draft.sync(g.build())
    c.step("http:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"q": "giấy phép", "n": 3})))
    c.step("http:node-run")
    draft.node_run("get", {"get.#start.q#": "đổi bằng", "get.#start.n#": 7})
    c.step("http:node-run-unicode-header")  # a header value outside ASCII fails the node
    g.nodes[1]["data"]["headers"] = "X-Test-Trace:{{#start.q#}}"
    draft.sync(g.build())
    draft.node_run("get", {"get.#start.q#": "đổi bằng", "get.#start.n#": 7})
    draft.node_run("post", {"post.#start.q#": "x", "post.#start.n#": 1})
    c.get(f"{draft.base}/nodes/post/last-run")


def classifier(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[var("q")])
    g.node("qc", "question-classifier", "Phân loại", query_variable_selector=["start", "q"], model=wf.LLM, instruction="",
           classes=[{"id": "c-gplx", "name": "Giấy phép lái xe"}, {"id": "c-other", "name": "Chủ đề khác"}],
           vision={"enabled": False})
    g.node("t1", "template-transform", template="gplx", variables=[])
    g.node("t2", "template-transform", template="khác", variables=[])
    g.node("agg", "variable-aggregator", output_type="string", variables=[["t1", "output"], ["t2", "output"]])
    g.node("end", "end", outputs=end_outputs(("topic", "agg", "output"), ("class", "qc", "class_name")))
    g.edge("start", "qc")
    g.edge("qc", "t1", "c-gplx")
    g.edge("qc", "t2", "c-other")
    g.edge("t1", "agg")
    g.edge("t2", "agg")
    g.edge("agg", "end")
    c.step("classifier:sync")
    draft.sync(g.build())
    for label, q in (("gplx", "Đổi giấy phép lái xe hạng B cần hồ sơ gì?"), ("other", "Hôm nay trời có mưa không?")):
        c.step(f"classifier:run-{label}")
        wf.inspect_run(c, app, wf.run_id(draft.run({"q": q})))
    c.step("classifier:node-run")
    draft.node_run("qc", {"qc.query": "Học lái xe máy ở đâu?"})


def extractor(c, ctx, app, draft):
    params = [{"name": "city", "type": "string", "description": "Tên thành phố", "required": True},
              {"name": "count", "type": "number", "description": "Số lượng", "required": True},
              {"name": "items", "type": "array[string]", "description": "Các món được nhắc tới", "required": False}]
    g = Graph()
    g.node("start", "start", variables=[var("text")])
    g.node("pe_prompt", "parameter-extractor", "Trích (prompt)", query=["start", "text"], model=wf.LLM, parameters=params,
           instruction="Trích thông tin từ câu.", reasoning_mode="prompt", vision={"enabled": False})
    g.node("pe_fc", "parameter-extractor", "Trích (function call)", query=["start", "text"], model=wf.LLM, parameters=params,
           instruction="", reasoning_mode="function_call", vision={"enabled": False})
    g.node("end", "end", outputs=end_outputs(("city", "pe_prompt", "city"), ("count", "pe_prompt", "count"),
                                             ("ok", "pe_prompt", "__is_success"), ("fc_city", "pe_fc", "city")))
    g.chain("start", "pe_prompt", "pe_fc", "end")
    c.step("extractor:sync")
    draft.sync(g.build())
    c.step("extractor:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"text": "Tôi muốn mua 3 quả xoài và 2 quả cam ở Huế."})))
    c.step("extractor:node-run")
    draft.node_run("pe_prompt", {"pe_prompt.query": "Ở Hà Nội có 5 bến xe."})


def lists(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[])
    g.node("src", "code", "Nguồn", code_language="python3", code=PY_LIST, variables=[],
           outputs={"numbers": {"type": "array[number]", "children": None}, "words": {"type": "array[string]", "children": None},
                    "files_like": {"type": "array[object]", "children": None}})
    g.node("nums", "list-operator", "Lọc số", variable=["src", "numbers"],
           filter_by={"enabled": True, "conditions": [{"key": "", "comparison_operator": ">", "value": "2"}]},
           order_by={"enabled": True, "key": "", "value": "desc"}, limit={"enabled": True, "size": 3},
           extract_by={"enabled": False, "serial": "1"})
    g.node("words", "list-operator", "Lọc chữ", variable=["src", "words"],
           filter_by={"enabled": True, "conditions": [{"key": "", "comparison_operator": "not contains", "value": "a"}]},
           order_by={"enabled": True, "key": "", "value": "asc"}, limit={"enabled": False, "size": -1},
           extract_by={"enabled": True, "serial": "2"})
    g.node("end", "end", outputs=end_outputs(("nums", "nums", "result"), ("first", "nums", "first_record"), ("last", "nums", "last_record"),
                                             ("words", "words", "result")))
    g.chain("start", "src", "nums", "words", "end")
    c.step("lists:sync")
    draft.sync(g.build())
    c.step("lists:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({})))
    c.step("lists:node-run")
    draft.node_run("nums", {"src.numbers": [4, 8, 1, 15]})


def containers(c, ctx, app, draft):
    """Iteration (sequential and parallel) and loop, with single-container runs."""
    g = Graph()
    g.node("start", "start", variables=[var("words")])
    g.node("split", "code", "Tách", code_language="python3", code="def main(words: str) -> dict:\n    return {'items': words.split()}\n",
           variables=[sel("start", "words")], outputs={"items": {"type": "array[string]", "children": None}})
    g.node("iter", "iteration", "Lặp", iterator_selector=["split", "items"], output_selector=["iter_tpl", "output"],
           start_node_id="iter_start", is_parallel=False, parallel_nums=10, error_handle_mode="terminated", flatten_output=True,
           iterator_input_type="array[string]", output_type="array[string]")
    g.node("iter_start", "iteration-start", "", parent="iter")
    g.node("iter_tpl", "template-transform", "Trong vòng lặp", parent="iter", template="{{ i }}:{{ item | upper }}",
           variables=[{"variable": "item", "value_selector": ["iter", "item"]}, {"variable": "i", "value_selector": ["iter", "index"]}])
    g.edge("iter_start", "iter_tpl", parent="iter")
    g.node("loop", "loop", "Vòng loop", start_node_id="loop_start", loop_count=5, logical_operator="and",
           break_conditions=[condition(["loop", "count"], "≥", "3", "number")],
           loop_variables=[{"id": "lv-count", "label": "count", "var_type": "number", "value_type": "constant", "value": "0"},
                           {"id": "lv-acc", "label": "acc", "var_type": "string", "value_type": "constant", "value": "x"}])
    g.node("loop_start", "loop-start", "", parent="loop")
    g.node("loop_code", "code", "Tăng", parent="loop", code_language="python3",
           code="def main(count: float, acc: str) -> dict:\n    return {'count': count + 1, 'acc': acc + str(int(count))}\n",
           variables=[{"variable": "count", "value_selector": ["loop", "count"]}, {"variable": "acc", "value_selector": ["loop", "acc"]}],
           outputs={"count": {"type": "number", "children": None}, "acc": {"type": "string", "children": None}})
    g.node("loop_assign", "assigner", "Gán", parent="loop", version="2", items=[
        {"variable_selector": ["loop", "count"], "input_type": "variable", "operation": "over-write", "value": ["loop_code", "count"]},
        {"variable_selector": ["loop", "acc"], "input_type": "variable", "operation": "over-write", "value": ["loop_code", "acc"]},
    ])
    g.edge("loop_start", "loop_code", parent="loop")
    g.edge("loop_code", "loop_assign", parent="loop")
    g.node("end", "end", outputs=end_outputs(("iter", "iter", "output"), ("count", "loop", "count"), ("acc", "loop", "acc")))
    g.chain("start", "split", "iter", "loop", "end")
    c.step("containers:sync")
    draft.sync(g.build())
    c.step("containers:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"words": "một hai ba"})), children_of=["iter", "loop"])
    c.step("containers:iteration-run")
    c.post(f"{draft.base}/iteration/nodes/iter/run", json={"inputs": {"iter.input_selector": ["a", "b"]}})
    c.step("containers:loop-run")
    c.post(f"{draft.base}/loop/nodes/loop/run", json={"inputs": {}})
    c.get(f"{draft.base}/nodes/loop/last-run")


def knowledge(c, ctx, app, draft):
    """knowledge-retrieval on a small dataset indexed for the flow (single and multiple retrieval)."""
    c.step("knowledge:dataset")
    file_id = K["upload"](c, DOCS / "tt12-dieu-1-3-19-20.txt")
    body = {"data_source": {"type": "upload_file", "info_list": K["info_list"]([file_id])}, "indexing_technique": "high_quality",
            "process_rule": {"mode": "automatic"}, "doc_form": "text_model", "doc_language": "Vietnamese",
            "retrieval_model": {"search_method": "semantic_search", "reranking_enable": False, "reranking_model":
                                {"reranking_provider_name": "", "reranking_model_name": ""}, "top_k": 3,
                                "score_threshold_enabled": False, "score_threshold": None}, **K["EMBEDDING"]}
    result = c.post("/console/api/datasets/init", json=body).json()
    dataset = result["dataset"]["id"]
    K["wait_batch"](c, dataset, result["batch"])
    try:
        g = Graph()
        g.node("start", "start", variables=[var("q")])
        g.node("kr", "knowledge-retrieval", "Truy xuất", query_variable_selector=["start", "q"], dataset_ids=[dataset],
               retrieval_mode="multiple", multiple_retrieval_config={"top_k": 2, "score_threshold": None, "reranking_enable": False},
               metadata_filtering_mode="disabled")
        g.node("end", "end", outputs=end_outputs(("result", "kr", "result")))
        g.chain("start", "kr", "end")
        c.step("knowledge:sync")
        draft.sync(g.build())
        c.step("knowledge:run")
        wf.inspect_run(c, app, wf.run_id(draft.run({"q": "Hạng B1 cấp cho người lái xe gì?"})))
        c.step("knowledge:node-run")
        draft.node_run("kr", {"kr.query": "giấy phép lái xe quốc tế"})
        c.get(f"{draft.base}/nodes/kr/last-run")
    finally:
        c.step("knowledge:cleanup")
        c.delete(f"/console/api/datasets/{dataset}")


def documents(c, ctx, app, draft):
    """document-extractor on an uploaded file and a file list."""
    c.step("documents:upload")
    with open(DOCS / "luat36-dieu-57.md", "rb") as fh:  # an upload from the run form (no dataset source)
        file_id = c.post("/console/api/files/upload", files={"file": ("luat36-dieu-57.md", fh, "text/markdown")}).json()["id"]
    g = Graph()
    g.node("start", "start", variables=[var("doc", "file", allowed_file_types=["document"], allowed_file_upload_methods=["local_file"],
                                            allowed_file_extensions=[]),
                                        var("docs", "file-list", required=False, allowed_file_types=["document"],
                                            allowed_file_upload_methods=["local_file"], allowed_file_extensions=[], max_length=3)])
    g.node("one", "document-extractor", "Trích 1 file", variable_selector=["start", "doc"], is_array_file=False)
    g.node("many", "document-extractor", "Trích nhiều file", variable_selector=["start", "docs"], is_array_file=True)
    g.node("end", "end", outputs=end_outputs(("text", "one", "text"), ("texts", "many", "text")))
    g.chain("start", "one", "many", "end")
    c.step("documents:sync")
    draft.sync(g.build())
    ref = {"type": "document", "transfer_method": "local_file", "upload_file_id": file_id, "url": ""}
    c.step("documents:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"doc": ref, "docs": [ref]})))


def parallel(c, ctx, app, draft):
    """Three branches after the start node; the end node waits for all of them."""
    g = Graph()
    g.node("start", "start", variables=[var("q")])
    g.node("pa", "template-transform", "Nhánh A", template="A:{{ q }}", variables=[sel("start", "q")])
    g.node("pb", "code", "Nhánh B", code_language="python3", code="def main(q: str) -> dict:\n    return {'r': q[::-1]}\n",
           variables=[sel("start", "q")], outputs={"r": {"type": "string", "children": None}})
    g.node("pc", "template-transform", "Nhánh C", template="C:{{ q | length }}", variables=[sel("start", "q")])
    g.node("end", "end", outputs=end_outputs(("a", "pa", "output"), ("b", "pb", "r"), ("c", "pc", "output")))
    for node_id in ("pa", "pb", "pc"):
        g.edge("start", node_id)
        g.edge(node_id, "end")
    c.step("parallel:sync")
    draft.sync(g.build())
    c.step("parallel:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"q": "song song"})))


def tool(c, ctx, app, draft):
    g = Graph()
    g.node("start", "start", variables=[var("year", "number")])
    g.node("weekday", "tool", "Thứ trong tuần", provider_id="time", provider_type="builtin", provider_name="time", tool_name="weekday",
           tool_label="Weekday Calculator", tool_configurations={}, tool_node_version="2",
           tool_parameters={"year": {"type": "variable", "value": ["start", "year"]}, "month": {"type": "constant", "value": 9},
                            "day": {"type": "constant", "value": 2}})
    g.node("tz", "tool", "Đổi múi giờ", provider_id="time", provider_type="builtin", provider_name="time", tool_name="timezone_conversion",
           tool_label="Timezone Conversion", tool_configurations={}, tool_node_version="2",
           tool_parameters={"current_time": {"type": "mixed", "value": "{{#start.year#}}-01-01 08:00:00"},
                            "current_timezone": {"type": "constant", "value": "Asia/Ho_Chi_Minh"},
                            "target_timezone": {"type": "constant", "value": "UTC"}})
    g.node("end", "end", outputs=end_outputs(("weekday", "weekday", "text"), ("tz", "tz", "text"), ("json", "weekday", "json")))
    g.chain("start", "weekday", "tz", "end")
    c.step("tool:sync")
    draft.sync(g.build())
    c.step("tool:run")
    wf.inspect_run(c, app, wf.run_id(draft.run({"year": 2026})))
    c.step("tool:node-run")
    draft.node_run("weekday", {"weekday.#start.year#": 1945})


BIG_CODE = """def main(n: float) -> dict:
    count = int(n)
    return {
        'long_text': 'Đ' * 120000,
        'short_text': 'ngắn',
        'numbers': list(range(count)),
        'obj': {'rows': [{'i': i, 'v': 'x' * 50} for i in range(1500)], 'name': 'lớn'},
    }
"""


def truncation(c, ctx, app, draft):
    """Values over the truncation limits (WORKFLOW_VARIABLE_TRUNCATION_*: strings over 100,000
    characters, arrays over 1,000 items, values over 1,024,000 bytes): how runs, node executions and
    draft variables show them."""
    g = Graph()
    g.node("start", "start", variables=[var("n", "number")])
    g.node("big", "code", "Giá trị lớn", code_language="python3", code=BIG_CODE, variables=[sel("start", "n")],
           outputs={"long_text": {"type": "string", "children": None}, "short_text": {"type": "string", "children": None},
                    "numbers": {"type": "array[number]", "children": None}, "obj": {"type": "object", "children": None}})
    g.node("tpl", "template-transform", "Ghép", template="{{ t }}|{{ t }}", variables=[sel("big", "long_text") | {"variable": "t"}])
    g.node("end", "end", outputs=end_outputs(("long_text", "big", "long_text"), ("numbers", "big", "numbers"), ("obj", "big", "obj"),
                                             ("joined", "tpl", "output")))
    g.chain("start", "big", "tpl", "end")
    c.step("truncation:sync")
    draft.sync(g.build())
    c.step("truncation:run")
    run = wf.run_id(draft.run({"n": 1000}))
    wf.inspect_run(c, app, run)
    if run:
        c.get(f"{draft.base}/runs/{run}/node-outputs", expect=(200, 404))
        c.get(f"{draft.base}/runs/{run}/node-outputs/big", expect=(200, 404))
        c.get(f"{draft.base}/runs/{run}/node-outputs/big/long_text/preview", expect=(200, 404))
        c.get(f"{draft.base}/runs/{run}/node-outputs/big/obj/preview", expect=(200, 404))
    c.step("truncation:variables")
    for item in c.get(f"{draft.base}/nodes/big/variables").json().get("items", []):
        c.get(f"{draft.base}/variables/{item['id']}")
    c.get(f"{draft.base}/nodes/tpl/variables")
    c.step("truncation:node-run")
    draft.node_run("big", {"big.n": 5})
    c.get(f"{draft.base}/nodes/big/last-run")
    c.step("truncation:too-many")  # 1,001 numbers: over the code node's own array limit
    wf.inspect_run(c, app, wf.run_id(draft.run({"n": 1001})))


def draft_variables(c, ctx, app, draft):
    """The draft variables every sample left so far (before the parallel sample, whose branches write
    theirs in any order)."""
    c.step("draft-variables")
    c.get(f"{draft.base}/variables", params={"page": 1, "limit": 100})
    c.get(f"{draft.base}/variables", params={"page": 2, "limit": 100})  # the older ones, so the whole list is compared


SAMPLES = [basic, code, errors, llm, branches, http, classifier, extractor, lists, containers, knowledge, documents, tool,
           truncation, draft_variables, parallel]


def run(c, ctx):
    c.step("login")
    c.console_login(ctx.secret("console_email"), ctx.secret("console_password"))
    c.step("create-app")
    app = wf.create_app(c, f"parity q {ctx.nonce}", "workflow")
    draft = wf.Draft(c, app)
    try:
        c.step("empty-draft")
        c.get(draft.base, expect=(404,))
        for sample in SAMPLES:
            sample(c, ctx, app, draft)
        c.step("runs")
        c.get(f"/console/api/apps/{app}/workflow-runs", params={"limit": 100})
        c.get(f"/console/api/apps/{app}/workflow-runs/count")
    finally:
        c.step("cleanup")
        c.delete(f"/console/api/apps/{app}")
