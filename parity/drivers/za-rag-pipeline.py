"""Flow (za): RAG pipelines in workspace B. Pipeline templates (built-in list and detail compared by
shape, customized templates end to end), knowledge bases made empty or from the flow's own DSL 0.1.0,
the pipeline draft (sync, variables, block defaults, input fields), single-node and full test runs,
run history and stop, versions, publishing, published runs that write documents (state snapshots),
import, export, turning a classic knowledge base into a pipeline one, and the Service API routes of
pipelines. Chunking runs in the general and parent-child chunker plugins; embeddings in the
model-proxy models of flow i. See flows/za-rag-pipeline.md."""

import time

from paritylib import pipeline as pl
from paritylib import jobs, toolsteps, wf
from paritylib.flowsteps import OAI_PROVIDER
from paritylib.pipeline import D, R
from paritylib.wf import FAKE_HTTP, Graph

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
TEMPLATE_ID = "0193a7c0-0000-7000-8000-0000000000a1"  # fixed: written by SQL on both targets
E = {"expect": None}
APART = 1.1  # runs and versions sort on whole seconds

DOC_A = ("Điều 1. Phạm vi điều chỉnh\n\nThông tư này quy định về sát hạch, cấp giấy phép lái xe.\n\n"
         "Điều 2. Đối tượng áp dụng\n\nThông tư này áp dụng đối với cơ quan, tổ chức, cá nhân có liên quan.\n\n"
         "Điều 3. Hạng giấy phép lái xe\n\nHạng A1 cấp cho người lái xe mô tô hai bánh.\nHạng B cấp cho người lái xe ô tô chở người đến 8 chỗ.\n")
DOC_B = ("Điều 10. Hồ sơ đề nghị\n\nNgười học lái xe lập một bộ hồ sơ.\n\nĐiều 11. Thời hạn\n\n"
         "Giấy phép lái xe hạng A1 không thời hạn.\nGiấy phép lái xe hạng B có thời hạn 10 năm.\n")
DOC_C = "Điều 20. Lệ phí\n\nLệ phí cấp giấy phép lái xe là 135.000 đồng.\n\nĐiều 21. Hiệu lực\n\nThông tư có hiệu lực từ ngày ký.\n"


def P(pipeline: str) -> str:
    return f"{R}/pipelines/{pipeline}"


def templates(c):
    c.step("templates:list")
    built_in = c.get(f"{R}/pipeline/templates", params={"type": "built-in", "language": "en-US"}).json()["pipeline_templates"]
    c.get(f"{R}/pipeline/templates", params={"type": "customized", "language": "en-US"})
    c.get(f"{R}/pipeline/templates")
    c.step("templates:detail")
    c.get(f"{R}/pipeline/templates/{built_in[0]['id']}", params={"type": "built-in"})
    c.get(f"{R}/pipeline/templates/00000000-0000-0000-0000-000000000000", params={"type": "built-in"}, **E)
    c.get(f"{R}/pipeline/templates/00000000-0000-0000-0000-000000000000", params={"type": "customized"}, **E)
    c.step("plugins")
    c.get(f"{R}/pipelines/datasource-plugins")
    c.get(f"{R}/pipelines/datasource-plugins", params={"is_published": "false"}, **E)
    c.get(f"{R}/pipelines/recommended-plugins")
    c.get(f"{R}/pipelines/recommended-plugins", params={"type": "all"}, **E)


def empty_dataset(c, ctx, datasets: list) -> tuple[str, str]:
    """An empty pipeline knowledge base: draft built step by step as the canvas saves it."""
    c.step("empty:create")
    ds = c.post(f"{R}/pipeline/empty-dataset", json={}).json()
    datasets.append(ds["id"])
    pipeline = ds["pipeline_id"]
    c.get(f"{D}/{ds['id']}")
    c.patch(f"{D}/{ds['id']}", json={"name": f"parity za empty {ctx.nonce}", "description": "Kho pipeline của luồng za"}, **E)
    c.step("empty:draft")
    c.get(f"{P(pipeline)}/workflows/draft", **E)
    c.get(f"{P(pipeline)}/workflows/default-workflow-block-configs")
    for block in ("knowledge-index", "datasource", "code", "tool", "unknown-block"):
        c.get(f"{P(pipeline)}/workflows/default-workflow-block-configs/{block}", **E)
    synced = pl.sync_draft(c, pipeline, pl.general_graph(), pl.shared_vars())
    time.sleep(APART)
    draft = c.get(f"{P(pipeline)}/workflows/draft").json()
    c.step("empty:draft-conflict")
    c.post(f"{P(pipeline)}/workflows/draft", json={"graph": pl.general_graph(), "features": {}, "environment_variables": [],
                                                  "conversation_variables": [], "rag_pipeline_variables": pl.shared_vars(),
                                                  "hash": "0" * 64}, **E)
    c.post(f"{P(pipeline)}/workflows/draft", json={"graph": pl.general_graph(), "features": {}, "environment_variables": [],
                                                  "conversation_variables": [], "rag_pipeline_variables": pl.shared_vars(400),
                                                  "hash": draft.get("hash") or synced.get("hash")}, **E)
    c.step("empty:variables")
    c.get(f"{P(pipeline)}/workflows/draft/environment-variables")
    c.get(f"{P(pipeline)}/workflows/draft/system-variables")
    for node in ("file", "shared", "unknown"):
        c.get(f"{P(pipeline)}/workflows/draft/pre-processing/parameters", params={"node_id": node}, **E)
        c.get(f"{P(pipeline)}/workflows/draft/processing/parameters", params={"node_id": node}, **E)
    c.get(f"{P(pipeline)}/workflows/draft/pre-processing/parameters", **E)
    return ds["id"], pipeline


def draft_runs(c, ctx, dataset: str, pipeline: str) -> dict:
    """Single-node runs, the datasource variables, a full test run and its history."""
    c.step("draft:upload")
    fa = pl.upload(c, "dieu-1-3.txt", DOC_A)
    info = pl.file_info(fa)
    c.step("draft:datasource")
    c.post(f"{P(pipeline)}/workflows/draft/datasource/variables-inspect",
           json={"datasource_type": "local_file", "datasource_info": info, "start_node_id": "file", "start_node_title": "File"}, **E)
    c.post(f"{P(pipeline)}/workflows/draft/datasource/nodes/file/run", json={"inputs": {}, "datasource_type": "local_file"}, **E)
    c.post(f"{P(pipeline)}/workflows/draft/datasource/nodes/missing/run", json={"inputs": {}, "datasource_type": "local_file"}, **E)
    c.step("draft:node-run")
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/draft/nodes/chunk/run",
           json={"inputs": {"#extract.text#": DOC_A, "#rag.shared.delimiter#": "\\n\\n", "#rag.shared.max_length#": 400}}, **E)
    c.post(f"{P(pipeline)}/workflows/draft/nodes/chunk/run", json={"inputs": {"extract.text": DOC_A}}, **E)
    c.get(f"{P(pipeline)}/workflows/draft/nodes/chunk/last-run", **E)
    c.get(f"{P(pipeline)}/workflows/draft/nodes/kb/last-run", **E)
    c.get(f"{P(pipeline)}/workflows/draft/nodes/chunk/variables", **E)
    c.post(f"{P(pipeline)}/workflows/draft/nodes/missing/run", json={"inputs": {}}, **E)
    c.step("draft:run")
    time.sleep(APART)
    resp = c.post(f"{P(pipeline)}/workflows/draft/run", json=pl.run_body([info], inputs={"delimiter": "\\n\\n", "max_length": 400}))
    run = wf.run_id(resp)
    c.step("draft:run-invalid")
    c.post(f"{P(pipeline)}/workflows/draft/run", json=pl.run_body([info], start="missing", inputs={}), **E)
    c.post(f"{P(pipeline)}/workflows/draft/run", json=pl.run_body([], inputs={}), **E)
    c.step("draft:history")
    c.get(f"{P(pipeline)}/workflow-runs", params={"limit": 20})
    if run:
        c.get(f"{P(pipeline)}/workflow-runs/{run}")
        c.get(f"{P(pipeline)}/workflow-runs/{run}/node-executions")
    c.get(f"{P(pipeline)}/workflow-runs/00000000-0000-0000-0000-000000000000", **E)
    c.step("draft:inspect")
    variables = c.get(f"{P(pipeline)}/workflows/draft/variables", params={"page": 1, "limit": 100}).json()
    c.get(f"{P(pipeline)}/workflows/draft/nodes/chunk/variables")
    items = variables.get("items") or []
    text_var = next((v for v in items if v.get("selector") == ["extract", "text"]), None)
    chunk_var = next((v for v in items if (v.get("selector") or [""])[0] == "chunk"), None)
    if text_var:
        vid = text_var["id"]
        c.get(f"{P(pipeline)}/workflows/draft/variables/{vid}")
        c.patch(f"{P(pipeline)}/workflows/draft/variables/{vid}", json={"value": "Văn bản đã sửa tay"}, **E)
        c.get(f"{P(pipeline)}/workflows/draft/variables/{vid}")
        c.patch(f"{P(pipeline)}/workflows/draft/variables/{vid}", json={"name": "ten_moi"}, **E)
        c.put(f"{P(pipeline)}/workflows/draft/variables/{vid}/reset", **E)
        c.delete(f"{P(pipeline)}/workflows/draft/variables/{vid}", **E)
    if chunk_var:
        c.get(f"{P(pipeline)}/workflows/draft/variables/{chunk_var['id']}")
        c.patch(f"{P(pipeline)}/workflows/draft/variables/{chunk_var['id']}", json={"value": {"general_chunks": ["sửa tay"]}}, **E)
    c.get(f"{P(pipeline)}/workflows/draft/variables/00000000-0000-0000-0000-000000000000", **E)
    c.delete(f"{P(pipeline)}/workflows/draft/nodes/chunk/variables", **E)
    c.delete(f"{P(pipeline)}/workflows/draft/variables", **E)
    c.get(f"{P(pipeline)}/workflows/draft/variables", params={"page": 1, "limit": 100})
    return fa


def stop_run(c, ctx, pipeline: str, fa: dict):
    """A run held by a slow HTTP node (fake server), stopped by its task id."""
    c.step("stop:draft")
    g = Graph()
    pl.local_file_node(g)
    g.node("slow", "http-request", "Slow", method="get", url=f"{FAKE_HTTP}/slow?seconds=8", headers="", params="",
           body={"type": "none", "data": []}, authorization={"type": "no-auth", "config": None},
           timeout={"connect": 10, "read": 60, "write": 20})
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["file", "file"])
    pl.general_chunker(g, "chunk", "{{#extract.text#}}")
    pl.knowledge_node(g, "kb", "chunk")
    g.chain("file", "slow", "extract", "chunk", "kb")
    current = c.get(f"{P(pipeline)}/workflows/draft").json()
    pl.sync_draft(c, pipeline, g.build(), pl.shared_vars(), current.get("hash"))
    time.sleep(APART)
    running = c.start_async("stop:run", "POST", f"{P(pipeline)}/workflows/draft/run",
                            json=pl.run_body([pl.file_info(fa)], inputs={"delimiter": "\\n\\n", "max_length": 400})).wait_first()
    first = wf.sse_events(type("R", (), {"text": "\n".join(running.lines)})())
    task = next((e.get("task_id") for e in first if e.get("task_id")), None)
    time.sleep(1)
    c.post(f"{P(pipeline)}/workflow-runs/tasks/{task}/stop", wait="stop:run")
    running.join()
    c.post(f"{P(pipeline)}/workflow-runs/tasks/{task}/stop", **E)
    c.post(f"{P(pipeline)}/workflow-runs/tasks/not-a-task/stop", **E)
    c.step("stop:restore-graph")
    current = c.get(f"{P(pipeline)}/workflows/draft").json()
    pl.sync_draft(c, pipeline, pl.general_graph(), pl.shared_vars(), current.get("hash"))


def containers(c, pipeline: str):
    """Iteration and loop nodes of a pipeline draft, run on their own."""
    c.step("containers:sync")
    g = Graph()
    pl.local_file_node(g)
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["file", "file"])
    g.node("split", "code", "Split", code_language="python3",
           code='def main(text: str) -> dict:\n    return {"parts": [p for p in text.split("\\n\\n") if p]}\n',
           variables=[{"variable": "text", "value_selector": ["extract", "text"]}], outputs={"parts": {"type": "array[string]", "children": None}})
    g.node("iter", "iteration", "Iteration", iterator_selector=["split", "parts"], output_selector=["upper", "output"],
           is_parallel=False, parallel_nums=10, error_handle_mode="terminated", start_node_id="iter-start")
    g.node("iter-start", "iteration-start", "", parent="iter")
    g.node("upper", "template-transform", "Upper", parent="iter", template="{{ item | upper }}",
           variables=[{"variable": "item", "value_selector": ["iter", "item"]}])
    g.edge("iter-start", "upper", parent="iter")
    g.node("loop", "loop", "Loop", loop_count=2, break_conditions=[], logical_operator="and", start_node_id="loop-start",
           loop_variables=[], outputs={})
    g.node("loop-start", "loop-start", "", parent="loop")
    g.node("tick", "template-transform", "Tick", parent="loop", template="vòng", variables=[])
    g.edge("loop-start", "tick", parent="loop")
    g.node("join", "code", "Join", code_language="python3",
           code='def main(items: list) -> dict:\n    return {"result": {"general_chunks": items}}\n',
           variables=[{"variable": "items", "value_selector": ["iter", "output"]}], outputs={"result": {"type": "object", "children": None}})
    pl.knowledge_node(g, "kb", "join")
    g.chain("file", "extract", "split", "iter", "loop", "join", "kb")
    current = c.get(f"{P(pipeline)}/workflows/draft").json()
    pl.sync_draft(c, pipeline, g.build(), pl.shared_vars(), current.get("hash"))
    c.step("containers:iteration")
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/draft/iteration/nodes/iter/run", json={"inputs": {"input_selector": ["một", "hai"]}}, **E)
    c.post(f"{P(pipeline)}/workflows/draft/iteration/nodes/iter/run", json={"inputs": {"iter.input_selector": ["một", "hai"]}}, **E)
    c.step("containers:loop")
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/draft/loop/nodes/loop/run", json={"inputs": {}}, **E)
    c.post(f"{P(pipeline)}/workflows/draft/iteration/nodes/missing/run", json={"inputs": {}}, **E)
    c.step("containers:restore-graph")
    current = c.get(f"{P(pipeline)}/workflows/draft").json()
    pl.sync_draft(c, pipeline, pl.general_graph(), pl.shared_vars(), current.get("hash"))


def publish_and_versions(c, pipeline: str) -> str:
    c.step("publish:before")
    c.get(f"{P(pipeline)}/workflows/publish", **E)
    c.post(f"{P(pipeline)}/workflows/published/run", json=pl.run_body([], inputs={}), **E)
    c.step("publish")
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/publish", json={})
    c.get(f"{P(pipeline)}/workflows/publish")
    c.step("versions")
    time.sleep(APART)
    versions = c.get(f"{P(pipeline)}/workflows", params={"page": 1, "limit": 10}).json()
    c.get(f"{P(pipeline)}/workflows", params={"page": 1, "limit": 10, "named_only": "true"}, **E)
    published = next((v["id"] for v in versions.get("items", []) if v.get("version") != "draft"), None)
    if published:
        c.patch(f"{P(pipeline)}/workflows/{published}", json={"marked_name": "Bản 1", "marked_comment": "Bản đầu"}, **E)
        c.patch(f"{P(pipeline)}/workflows/{published}", json={"marked_name": "x" * 30}, **E)
        c.post(f"{P(pipeline)}/workflows/{published}/restore", **E)
    c.patch(f"{P(pipeline)}/workflows/00000000-0000-0000-0000-000000000000", json={"marked_name": "x"}, **E)
    c.step("publish:second")
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/publish", json={})
    time.sleep(APART)
    versions = c.get(f"{P(pipeline)}/workflows", params={"page": 1, "limit": 10}).json()
    olds = [v["id"] for v in versions.get("items", []) if v.get("version") != "draft"]
    c.step("versions:delete")
    if len(olds) > 1:
        c.delete(f"{P(pipeline)}/workflows/{olds[-1]}", **E)
        c.delete(f"{P(pipeline)}/workflows/{olds[0]}", **E)
    c.get(f"{P(pipeline)}/workflows", params={"page": 1, "limit": 10})
    return published or ""


def published_runs(c, ctx, dataset: str, pipeline: str):
    c.step("published:parameters")
    for node in ("file", "shared"):
        c.get(f"{P(pipeline)}/workflows/published/pre-processing/parameters", params={"node_id": node}, **E)
        c.get(f"{P(pipeline)}/workflows/published/processing/parameters", params={"node_id": node}, **E)
    c.step("published:datasource")
    c.post(f"{P(pipeline)}/workflows/published/datasource/nodes/file/run", json={"inputs": {}, "datasource_type": "local_file"}, **E)
    c.post(f"{P(pipeline)}/workflows/published/datasource/nodes/file/preview",
           json={"inputs": {}, "datasource_type": "local_file", "datasource_info": {}}, **E)
    c.step("published:preview")
    fb = pl.upload(c, "dieu-10-11.txt", DOC_B)
    time.sleep(APART)
    c.post(f"{P(pipeline)}/workflows/published/run",
           json=pl.run_body([pl.file_info(fb)], inputs={"delimiter": "\\n\\n", "max_length": 400}, is_preview=True, response_mode="blocking"),
           **E)
    c.step("published:run")
    fc = pl.upload(c, "dieu-20-21.txt", DOC_C)
    time.sleep(APART)
    resp = c.post(f"{P(pipeline)}/workflows/published/run",
                  json=pl.run_body([pl.file_info(fb), pl.file_info(fc)], inputs={"delimiter": "\\n\\n", "max_length": 400},
                                   is_preview=False, response_mode="blocking"), **E)
    c.step("published:documents")
    batch = (resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}).get("batch")
    if batch:
        c.poll(f"{D}/{dataset}/batch/{batch}/indexing-status",
               lambda d: d.get("data") and all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=3)
    c.poll(f"{D}/{dataset}/documents", lambda d: d.get("data") and all(x.get("indexing_status") in ("completed", "error")
                                                                      for x in d["data"]),
           params={"page": 1, "limit": 20}, interval=3)
    c.state("published-run", datasets=[dataset])
    docs = c.get(f"{D}/{dataset}/documents", params={"page": 1, "limit": 20}).json()["data"]
    c.get(f"{D}/{dataset}")
    for doc in docs[:1]:
        c.get(f"{D}/{dataset}/documents/{doc['id']}")
        c.get(f"{D}/{dataset}/documents/{doc['id']}/segments", params={"page": 1, "limit": 20})
        c.get(f"{D}/{dataset}/documents/{doc['id']}/pipeline-execution-log", **E)
    c.step("published:history")
    c.get(f"{P(pipeline)}/workflow-runs", params={"limit": 20})
    c.post(f"{D}/{dataset}/hit-testing", json={"query": "Lệ phí cấp giấy phép lái xe", "retrieval_model": None}, **E)
    return docs


def customized_templates(c, ctx, pipeline: str):
    """Publishing a pipeline as a customized template is refused on the Community edition (403: the
    `knowledge_pipeline.publish_enabled` feature is off), so the template is written to
    pipeline_customized_templates by the harness on both targets, then read, renamed, exported and
    deleted through the console."""
    c.step("customized:publish")
    c.post(f"{R}/pipelines/{pipeline}/customized/publish",
           json={"name": f"Văn bản pháp luật {ctx.nonce}", "description": "Mẫu của luồng za",
                 "icon_info": {"icon": "📙", "icon_background": "#FFEAD5", "icon_type": "emoji"}}, **E)
    c.post(f"{R}/pipelines/{pipeline}/customized/publish", json={"name": "", "description": ""}, **E)
    c.step("customized:seed")
    workspace = ctx.state["tenant_b_workspace_id"]
    account = c.get("/console/api/account/profile").json()["id"]
    template = TEMPLATE_ID
    jobs.sql(c, f"DELETE FROM pipeline_customized_templates WHERE id = '{template}'")
    content = pl.dsl(f"Văn bản pháp luật {ctx.nonce}", pl.parent_graph(), pl.shared_vars("\\n\\n", 300)).replace("'", "''")
    jobs.sql(c, "INSERT INTO pipeline_customized_templates (id, tenant_id, name, description, chunk_structure, icon, position, "
                "yaml_content, install_count, language, created_by) VALUES "
                f"('{template}', '{workspace}', 'Văn bản pháp luật {ctx.nonce}', 'Mẫu của luồng za', 'hierarchical_model', "
                f"'{{\"icon\": \"📙\", \"icon_background\": \"#FFEAD5\", \"icon_type\": \"emoji\", \"icon_url\": null}}', 1, "
                f"'{content}', 0, 'en-US', '{account}')")
    c.step("customized:list")
    c.get(f"{R}/pipeline/templates", params={"type": "customized", "language": "en-US"})
    c.get(f"{R}/pipeline/templates", params={"type": "customized", "language": "vi-VN"})
    c.get(f"{R}/pipeline/templates/{template}", params={"type": "customized"})
    c.step("customized:update")
    c.patch(f"{R}/pipeline/customized/templates/{template}",
            json={"name": f"Văn bản pháp luật sửa {ctx.nonce}", "description": "Đã sửa",
                  "icon_info": {"icon": "📘", "icon_background": "#E0F2FE", "icon_type": "emoji"}}, **E)
    c.patch(f"{R}/pipeline/customized/templates/{template}", json={"name": ""}, **E)
    c.patch(f"{R}/pipeline/customized/templates/00000000-0000-0000-0000-000000000000", json={"name": "x", "description": ""}, **E)
    c.get(f"{R}/pipeline/templates/{template}", params={"type": "customized"})
    c.step("customized:export")
    exported = c.post(f"{R}/pipeline/customized/templates/{template}", json={}, **E)
    c.post(f"{R}/pipeline/customized/templates/00000000-0000-0000-0000-000000000000", json={}, **E)
    return template, exported


def from_dsl(c, ctx, datasets: list, template_export) -> str:
    c.step("dsl:export")
    yaml_content = None
    c.step("dsl:dataset")
    body = pl.dsl(f"parity za dsl {ctx.nonce}", pl.parent_graph(), pl.shared_vars("\\n\\n", 300))
    made = c.post(f"{R}/pipeline/dataset", json={"yaml_content": body}).json()
    datasets.append(made["dataset_id"])
    c.post(f"{R}/pipeline/dataset", json={"yaml_content": "version: 0.1.0\nkind: app\n"}, **E)
    c.post(f"{R}/pipeline/dataset", json={}, **E)
    if template_export is not None and template_export.status_code == 200:
        yaml_content = template_export.json().get("data")
    if yaml_content:
        c.step("dsl:dataset-from-template")
        other = c.post(f"{R}/pipeline/dataset", json={"yaml_content": yaml_content}, **E)
        if other.status_code in (200, 201):
            datasets.append(other.json()["dataset_id"])
    c.step("dsl:exports")
    c.get(f"{P(made['pipeline_id'])}/exports", params={"include_secret": "false"})
    c.get(f"{P(made['pipeline_id'])}/exports", params={"include_secret": "true"}, **E)
    c.get(f"{P('00000000-0000-0000-0000-000000000000')}/exports", **E)
    c.step("dsl:imports")
    imported = c.post(f"{R}/pipelines/imports", json={"mode": "yaml-content", "yaml_content": body, "pipeline_id": made["pipeline_id"]},
                      **E)
    c.get(f"{R}/pipelines/imports/{made['pipeline_id']}/check-dependencies", **E)
    c.step("dsl:imports-pending")
    old = body.replace("version: 0.1.0", "version: 0.0.9")
    pending = c.post(f"{R}/pipelines/imports", json={"mode": "yaml-content", "yaml_content": old, "pipeline_id": made["pipeline_id"]}, **E)
    newer = body.replace("version: 0.1.0", "version: 9.9.9")
    newer_resp = c.post(f"{R}/pipelines/imports", json={"mode": "yaml-content", "yaml_content": newer, "pipeline_id": made["pipeline_id"]},
                        **E)
    for resp in (pending, newer_resp, imported):
        try:
            data = resp.json()
        except ValueError:
            continue
        if data.get("status") == "pending":
            c.post(f"{R}/pipelines/imports/{data['id']}/confirm", **E)
            break
    c.post(f"{R}/pipelines/imports/00000000-0000-0000-0000-000000000000/confirm", **E)
    c.post(f"{R}/pipelines/imports", json={"mode": "yaml-url", "yaml_url": f"{FAKE_HTTP}/missing.yaml"}, **E)
    c.post(f"{R}/pipelines/imports", json={"mode": "yaml-content", "yaml_content": "::: not yaml"}, **E)
    c.get(f"{D}/{made['dataset_id']}")
    return made["pipeline_id"], made["dataset_id"]


QA_CODE = ('def main(text: str) -> dict:\n'
           '    rows = [r for r in text.split("\\n\\n") if r.strip()]\n'
           '    pairs = [r.split("\\n", 1) for r in rows]\n'
           '    return {"result": {"qa_chunks": [{"question": p[0], "answer": p[1] if len(p) > 1 else ""} for p in pairs]}}\n')


def structures(c, ctx, datasets: list, parent_pipeline: str, parent_dataset: str):
    """Parent-child chunks (the DSL knowledge base) and question-answer chunks (a code node), each run as a
    test and published to write a document."""
    P_ = f"{R}/pipelines/{parent_pipeline}"
    c.step("parent:draft-run")
    f = pl.upload(c, "cha-con.txt", DOC_A)
    time.sleep(APART)
    c.post(f"{P_}/workflows/draft/run", json=pl.run_body([pl.file_info(f)], inputs={"delimiter": "\\n\\n", "max_length": 300}))
    c.step("parent:publish")
    time.sleep(APART)
    c.post(f"{P_}/workflows/publish", json={})
    c.step("parent:run")
    time.sleep(APART)
    c.post(f"{P_}/workflows/published/run", json=pl.run_body([pl.file_info(f)], inputs={"delimiter": "\\n\\n", "max_length": 300},
                                                           is_preview=False, response_mode="blocking"), **E)
    c.poll(f"{D}/{parent_dataset}/documents", lambda d: d.get("data") and all(x.get("indexing_status") in ("completed", "error")
                                                                             for x in d["data"]), params={"page": 1, "limit": 20}, interval=3)
    c.state("parent-run", datasets=[parent_dataset])
    docs = c.get(f"{D}/{parent_dataset}/documents", params={"page": 1, "limit": 20}).json()["data"]
    if docs:
        c.get(f"{D}/{parent_dataset}/documents/{docs[0]['id']}/segments", params={"page": 1, "limit": 20})
    c.step("qa:create")
    g = Graph()
    pl.local_file_node(g)
    g.node("extract", "document-extractor", "Doc Extractor", is_array_file=False, variable_selector=["file", "file"])
    g.node("qa", "code", "Q&A", code_language="python3", code=QA_CODE, variables=[{"variable": "text", "value_selector": ["extract", "text"]}],
           outputs={"result": {"type": "object", "children": None}})
    pl.knowledge_node(g, "kb", "qa", "qa_model")
    g.chain("file", "extract", "qa", "kb")
    made = c.post(f"{R}/pipeline/dataset", json={"yaml_content": pl.dsl(f"parity za qa {ctx.nonce}", g.build(), [])}).json()
    datasets.append(made["dataset_id"])
    Q = f"{R}/pipelines/{made['pipeline_id']}"
    c.step("qa:draft-run")
    fq = pl.upload(c, "hoi-dap.txt", "Lệ phí cấp giấy phép là bao nhiêu?\n135.000 đồng.\n\nThời hạn giải quyết?\nKhông quá 10 ngày.\n")
    time.sleep(APART)
    c.post(f"{Q}/workflows/draft/run", json=pl.run_body([pl.file_info(fq)], inputs={}))
    c.step("qa:publish")
    time.sleep(APART)
    c.post(f"{Q}/workflows/publish", json={})
    c.step("qa:run")
    time.sleep(APART)
    c.post(f"{Q}/workflows/published/run", json=pl.run_body([pl.file_info(fq)], inputs={}, is_preview=False, response_mode="blocking"), **E)
    c.poll(f"{D}/{made['dataset_id']}/documents", lambda d: d.get("data") and all(x.get("indexing_status") in ("completed", "error")
                                                                                 for x in d["data"]), params={"page": 1, "limit": 20},
           interval=3)
    c.state("qa-run", datasets=[made["dataset_id"]])
    docs = c.get(f"{D}/{made['dataset_id']}/documents", params={"page": 1, "limit": 20}).json()["data"]
    if docs:
        c.get(f"{D}/{made['dataset_id']}/documents/{docs[0]['id']}/segments", params={"page": 1, "limit": 20})


def transform(c, ctx, datasets: list):
    """A classic knowledge base (documents added the old way) turned into a pipeline one."""
    c.step("transform:classic")
    classic = c.post(f"{D}", json={"name": f"parity za classic {ctx.nonce}"}).json()
    datasets.append(classic["id"])
    f = pl.upload(c, "co-dien.txt", DOC_C)
    batch = c.post(f"{D}/{classic['id']}/documents", json={
        "data_source": {"type": "upload_file", "info_list": {"data_source_type": "upload_file", "file_info_list": {"file_ids": [f["id"]]}}},
        "indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}, "doc_form": "text_model", "doc_language": "Vietnamese",
        **pl.EMBEDDING, "retrieval_model": {"search_method": "semantic_search", "reranking_enable": False, "top_k": 3,
                                            "score_threshold_enabled": False, "score_threshold": 0}}).json()["batch"]
    c.poll(f"{D}/{classic['id']}/batch/{batch}/indexing-status",
           lambda d: all(x["indexing_status"] in ("completed", "error") for x in d["data"]), interval=3)
    c.step("transform")
    c.post(f"{R}/pipelines/transform/datasets/{classic['id']}", json={}, **E)
    c.post(f"{R}/pipelines/transform/datasets/{classic['id']}", json={}, **E)
    c.post(f"{R}/pipelines/transform/datasets/00000000-0000-0000-0000-000000000000", json={}, **E)
    after = c.get(f"{D}/{classic['id']}").json()
    if after.get("pipeline_id"):
        c.get(f"{P(after['pipeline_id'])}/workflows/draft", **E)
        c.get(f"{P(after['pipeline_id'])}/workflows/publish", **E)
    c.state("transformed", datasets=[classic["id"]])
    c.step("transform:empty")
    bare = c.post(f"{D}", json={"name": f"parity za bare {ctx.nonce}"}).json()
    datasets.append(bare["id"])
    c.post(f"{R}/pipelines/transform/datasets/{bare['id']}", json={}, **E)


def service_api(c, ctx, dataset: str, pipeline: str):
    c.step("service:key")
    key = c.post(f"{D}/api-keys").json()
    auth = {"Authorization": f"Bearer {key['token']}"}
    V = f"/v1/datasets/{dataset}/pipeline"
    try:
        c.step("service:plugins")
        c.get(f"{V}/datasource-plugins", headers=auth, csrf=False, **E)
        c.get(f"{V}/datasource-plugins", params={"is_published": "false"}, headers=auth, csrf=False, **E)
        c.get(f"{V}/datasource-plugins", headers={"Authorization": "Bearer dataset-wrongwrongwrongwrongwron"}, csrf=False, **E)
        c.step("service:upload")
        up = c.post("/v1/datasets/pipeline/file-upload", files={"file": ("dich-vu.txt", DOC_A.encode(), "text/plain")}, headers=auth,
                    csrf=False, **E)
        c.post("/v1/datasets/pipeline/file-upload", headers=auth, csrf=False, **E)
        c.step("service:datasource")
        c.post(f"{V}/datasource/nodes/file/run", json={"inputs": {}, "datasource_type": "local_file", "is_published": True},
               headers=auth, csrf=False, **E)
        c.post(f"{V}/datasource/nodes/file/run", json={"inputs": {}}, headers=auth, csrf=False, **E)
        c.step("service:run")
        info = None
        if up.status_code in (200, 201):
            u = up.json()
            info = {"related_id": u.get("id"), "name": u.get("name"), "size": u.get("size"), "extension": u.get("extension"),
                    "mime_type": u.get("mime_type"), "url": "", "transfer_method": "local_file"}
        time.sleep(APART)
        c.post(f"{V}/run", json={**pl.run_body([info] if info else [], inputs={"delimiter": "\\n\\n", "max_length": 400}),
                                 "is_published": True, "response_mode": "blocking"}, headers=auth, csrf=False, **E)
        time.sleep(APART)
        c.post(f"{V}/run", json={**pl.run_body([info] if info else [], inputs={"delimiter": "\\n\\n", "max_length": 400}),
                                 "is_published": False, "response_mode": "streaming"}, headers=auth, csrf=False, **E)
        c.post(f"{V}/run", json={"inputs": {}}, headers=auth, csrf=False, **E)
        c.post("/v1/datasets/00000000-0000-0000-0000-000000000000/pipeline/run", json=pl.run_body([], inputs={}), headers=auth, csrf=False, **E)
        c.step("service:documents")
        c.poll(f"{D}/{dataset}/documents", lambda d: d.get("data") and all(x.get("indexing_status") in ("completed", "error")
                                                                          for x in d["data"]),
               params={"page": 1, "limit": 20}, interval=3)
        c.state("service-run", datasets=[dataset])
    finally:
        c.step("service:key-delete")
        c.delete(f"{D}/api-keys/{key['id']}")


def run(c, ctx):
    toolsteps.prepare_b(c, ctx, packages=(pl.GENERAL_PACKAGE, pl.PARENT_PACKAGE))
    datasets: list[str] = []
    try:
        templates(c)
        dataset, pipeline = empty_dataset(c, ctx, datasets)
        fa = draft_runs(c, ctx, dataset, pipeline)
        stop_run(c, ctx, pipeline, fa)
        containers(c, pipeline)
        publish_and_versions(c, pipeline)
        published_runs(c, ctx, dataset, pipeline)
        made = customized_templates(c, ctx, pipeline)
        template, exported = made if made else (None, None)
        parent_pipeline, parent_dataset = from_dsl(c, ctx, datasets, exported)
        structures(c, ctx, datasets, parent_pipeline, parent_dataset)
        transform(c, ctx, datasets)
        service_api(c, ctx, dataset, pipeline)
        if template:
            c.step("customized:delete")
            c.delete(f"{R}/pipeline/customized/templates/{template}", **E)
            c.delete(f"{R}/pipeline/customized/templates/{template}", **E)
    finally:
        c.step("delete:datasets")
        for ds in datasets:
            c.delete(f"{D}/{ds}", expect=(200, 204, 404))
        toolsteps.cleanup_b(c)
        _ = OAI_PROVIDER
