"""Flow (zr): customized snippets (reusable node groups with their own workflow) in workspace B, without models:

  crud       create (node and group types, validation errors), list with every filter, read, rename, use count
  draft      sync (a snippet may not hold a start node; stale hash), config, block defaults, variables of each kind
  run        draft runs (the snippet's input fields are read through the virtual start node, selector start.<field>),
             a missing input, a slow run stopped through the task, runs and node executions, single-node runs,
             last run, iteration and loop containers, draft variables (read, edit, reset, delete)
  publish    publish, versions (rename, restore, delete), the published workflow
  dsl        export (DSL 0.2.0, with and without secrets, of a version), import as new, overwrite, a newer DSL
             version that needs confirming, invalid YAML, dependency check
  composer   the agent composer of an agent_v2 node inside a snippet (read, candidates, validate, impact, save,
             save to roster, copy from roster); roster agents it creates are deleted
  sweep      every snippet route without a session; the snippet is deleted at the end
"""

import csv
import re
import time

import yaml

from paritylib import jobs, toolsteps, wf
from paritylib.config import ROOT
from paritylib.flowsteps import login_b
from paritylib.wf import FAKE_HTTP

ACTIONS = {**toolsteps.ACTIONS, **jobs.ACTIONS}
E = {"expect": None}
W = "/console/api/workspaces/current/customized-snippets"
NO_ID = "00000000-0000-0000-0000-000000000000"
FIELDS = [{"variable": "ten", "label": "Tên", "type": "text-input", "required": True, "max_length": 48},
          {"variable": "so", "label": "Số", "type": "number", "required": False}]


def node(node_id, node_type, title, x=0, parent=None, **data):
    out = {"id": node_id, "type": "custom", "data": {"type": node_type, "title": title, **data}, "position": {"x": x, "y": 0}}
    if parent:
        out["parentId"] = parent
        out["data"]["isInIteration" if node_type != "loop-start" and "loop" not in parent else "isInLoop"] = True
        out["data"]["iteration_id" if "loop" not in parent else "loop_id"] = parent
    return out


def edge(source, target, handle="source", parent=None):
    out = {"id": f"{source}-{handle}-{target}", "source": source, "target": target, "sourceHandle": handle, "targetHandle": "target",
           "data": {}}
    if parent:
        out["data"] = {"isInIteration": "loop" not in parent, "isInLoop": "loop" in parent}
    return out


def graph(slow: bool = False, containers: bool = False, agent: bool = False) -> dict:
    nodes = [node("chon", "if-else", "Chọn", cases=[{"case_id": "true", "logical_operator": "and", "conditions": [
        {"id": "c1", "varType": "string", "variable_selector": ["start", "ten"], "comparison_operator": "contains", "value": "a"}]}]),
        node("gop", "variable-aggregator", "Gộp", x=300, output_type="string",
             variables=[["start", "ten"]]),
        node("ket", "end", "Kết thúc", x=600, outputs=[{"variable": "ten", "value_selector": ["gop", "output"]},
                                                         {"variable": "so", "value_selector": ["start", "so"]},
                                                         {"variable": "nguoi", "value_selector": ["sys", "user_id"]}])]
    edges = [edge("chon", "gop", "true"), edge("chon", "gop", "false"), edge("gop", "ket")]
    if slow:
        nodes.append(node("cham", "http-request", "Chậm", x=300, method="get", url=f"{FAKE_HTTP}/slow?seconds=6",
                          authorization={"type": "no-auth", "config": None}, headers="", params="",
                          body={"type": "none", "data": []}, timeout={"max_connect_timeout": 0, "max_read_timeout": 0, "max_write_timeout": 0}))
        edges.append(edge("chon", "cham", "true"))
    if containers:
        nodes += [node("lap", "iteration", "Lặp", x=900, iterator_selector=["start", "ds"], output_selector=["lap_gop", "output"],
                       start_node_id="lap_start", is_parallel=False, parallel_nums=10, error_handle_mode="terminated",
                       flatten_output=True, iterator_input_type="array[string]", output_type="array[string]"),
                  node("lap_start", "iteration-start", "", parent="lap"),
                  node("lap_gop", "variable-aggregator", "Trong vòng", parent="lap", output_type="string", variables=[["lap", "item"]]),
                  node("vong", "loop", "Vòng", x=1200, start_node_id="vong_start", loop_count=3, logical_operator="and",
                       break_conditions=[], loop_variables=[{"id": "lv", "label": "dem", "var_type": "number", "value_type": "constant",
                                                             "value": "0"}]),
                  node("vong_start", "loop-start", "", parent="vong")]
        edges += [edge("lap_start", "lap_gop", parent="lap")]
    if agent:
        nodes.append(node("tac_tu", "agent_v2", "Trợ lý", x=900))
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}


def crud(c, ctx) -> str:
    c.step("crud")
    c.get(W)
    for body in ({}, {"name": ""}, {"name": "x" * 256}, {"name": "x", "type": "khong-co"}, {"name": "x", "description": "d" * 2001}):
        c.post(W, json=body, **E)
    snippet = c.post(W, json={"name": f"parity zr {ctx.nonce}", "description": "Đoạn mẫu", "type": "node",
                              "icon_info": {"icon": "🧩", "icon_type": "emoji", "icon_background": "#FFEAD5"}, "input_fields": FIELDS}).json()
    time.sleep(1.1)  # the list is newest first by creation second: two snippets of one second list in either order
    group = c.post(W, json={"name": f"parity zr nhóm {ctx.nonce}", "type": "group", "graph": graph()}).json()
    sid = snippet["id"]
    for params in (None, {"page": 1, "limit": 1}, {"keyword": "nhóm"}, {"keyword": ctx.nonce, "is_published": "false"},
                   {"is_published": "true"}, {"creators": snippet["created_by"]["id"] if isinstance(snippet.get("created_by"), dict) else ""},
                   {"tag_ids": NO_ID}, {"page": 2, "limit": 1}):
        c.get(W, params=params, **E)
    c.get(f"{W}/{sid}")
    c.get(f"{W}/{NO_ID}", **E)
    c.patch(f"{W}/{sid}", json={"name": f"parity zr {ctx.nonce} (sửa)", "description": "Mô tả mới"})
    c.patch(f"{W}/{sid}", json={"name": ""}, **E)
    c.patch(f"{W}/{sid}", json={"icon_info": {"icon": "⚙️", "icon_type": "emoji", "icon_background": "#E0F2FE"}})
    c.post(f"{W}/{sid}/use-count/increment")
    c.post(f"{W}/{sid}/use-count/increment")
    c.post(f"{W}/{NO_ID}/use-count/increment", **E)
    c.get(f"{W}/{sid}/check-dependencies")
    c.delete(f"{W}/{group['id']}")
    c.get(f"{W}/{group['id']}", **E)
    c.delete(f"{W}/{group['id']}", **E)
    return sid


def draft(c, sid: str):
    S = f"/console/api/snippets/{sid}/workflows"
    c.step("draft")
    c.get(f"{S}/draft", **E)
    c.get(f"{S}/draft/environment-variables", **E)
    c.get(f"{S}/draft/config")
    c.get(f"{S}/default-workflow-block-configs")
    c.get(f"{W}/{sid}/export", **E)
    start = graph()
    start["nodes"].append({"id": "s", "type": "custom", "data": {"type": "start", "title": "S", "variables": []}, "position": {"x": 0, "y": 0}})
    c.post(f"{S}/draft", json={"graph": start, "input_fields": FIELDS}, **E)
    c.post(f"{S}/draft", json={}, **E)
    saved = c.post(f"{S}/draft", json={"graph": graph(), "input_fields": FIELDS}).json()
    c.post(f"{S}/draft", json={"graph": graph(), "input_fields": FIELDS, "hash": "sai"}, **E)
    c.post(f"{S}/draft", json={"graph": graph(slow=True), "input_fields": FIELDS, "hash": saved.get("hash"),
                               "conversation_variables": [{"name": "bo_qua", "value_type": "string", "value": "x"}]})
    c.get(f"{S}/draft")
    for sub in ("environment-variables", "conversation-variables", "system-variables", "variables"):
        c.get(f"{S}/draft/{sub}")
    c.get(f"/console/api/snippets/{NO_ID}/workflows/draft", **E)


def runs(c, sid: str):
    S = f"/console/api/snippets/{sid}/workflows"
    R = f"/console/api/snippets/{sid}/workflow-runs"
    c.step("run")
    time.sleep(1.1)
    first = c.post(f"{S}/draft/run", json={"inputs": {"ten": "Lan", "so": 3}})
    run_id = wf.run_id(first)
    time.sleep(1.1)
    c.post(f"{S}/draft/run", json={"inputs": {"ten": "Bảo"}})
    c.post(f"{S}/draft/run", json={"inputs": {}}, **E)
    c.post(f"{S}/draft/run", json={}, **E)
    c.step("run:stop")
    time.sleep(1.1)
    running = c.start_async("slow-snippet", "POST", f"{S}/draft/run", json={"inputs": {"ten": "Hoa"}}).wait_first()
    started = wf.sse_events(type("R", (), {"text": "\n".join(running.lines)})())
    task = next((e.get("task_id") for e in started if e.get("task_id")), "none")
    time.sleep(1)
    c.post(f"{R}/tasks/{task}/stop", wait="slow-snippet")
    running.join()
    c.post(f"{R}/tasks/{task}/stop", **E)
    time.sleep(1)
    c.step("runs")
    listed = c.get(R, params={"limit": 20}).json()
    c.get(R, params={"limit": 1})
    data = listed.get("data") or []
    if data:
        c.get(R, params={"limit": 20, "last_id": data[0]["id"]})
    if run_id:
        c.get(f"{R}/{run_id}")
        c.get(f"{R}/{run_id}/node-executions")
    c.get(f"{R}/{NO_ID}", **E)
    c.get(f"{R}/{NO_ID}/node-executions", **E)

    c.step("node-run")
    c.post(f"{S}/draft/nodes/gop/run", json={"inputs": {"gop.#start.ten#": "Minh"}})
    c.post(f"{S}/draft/nodes/chon/run", json={"inputs": {"chon.#start.ten#": "an"}})
    c.post(f"{S}/draft/nodes/chon/run", json={"inputs": {"start.ten": "an"}}, **E)
    c.post(f"{S}/draft/nodes/khong-co/run", json={"inputs": {}}, **E)
    c.post(f"{S}/draft/nodes/gop/run", json={}, **E)
    c.get(f"{S}/draft/nodes/gop/last-run")
    c.get(f"{S}/draft/nodes/ket/last-run", **E)
    c.get(f"{S}/draft/nodes/khong-co/last-run", **E)
    c.get(f"{S}/draft/nodes/gop/variables")

    c.step("variables")
    listed = c.get(f"{S}/draft/variables", params={"page": 1, "limit": 50}).json()
    items = listed.get("items") or []
    target = next((v for v in items if v.get("name") == "output"), items[0] if items else None)
    if target:
        V = f"{S}/draft/variables/{target['id']}"
        c.get(V)
        c.patch(V, json={"value": "đã sửa"}, **E)
        c.patch(V, json={"name": "doi_ten"}, **E)
        c.get(V)
        c.put(f"{V}/reset", **E)
        c.get(V, **E)
        c.delete(V, **E)
        c.get(V, **E)
    c.get(f"{S}/draft/variables/{NO_ID}", **E)
    c.delete(f"{S}/draft/nodes/gop/variables", **E)
    c.get(f"{S}/draft/nodes/gop/variables")
    c.delete(f"{S}/draft/variables", **E)
    c.get(f"{S}/draft/variables")

    c.step("containers")
    current = c.get(f"{S}/draft").json()
    fields = FIELDS + [{"variable": "ds", "label": "Danh sách", "type": "paragraph", "required": False}]
    c.post(f"{S}/draft", json={"graph": graph(containers=True), "input_fields": fields, "hash": current.get("hash")})
    c.post(f"{S}/draft/iteration/nodes/lap/run", json={"inputs": {"lap.input_selector": ["a", "b"]}}, **E)
    c.post(f"{S}/draft/iteration/nodes/khong-co/run", json={"inputs": {}}, **E)
    c.post(f"{S}/draft/loop/nodes/vong/run", json={"inputs": {}}, **E)
    c.post(f"{S}/draft/loop/nodes/khong-co/run", json={"inputs": {}}, **E)
    c.get(f"{S}/draft/nodes/vong/last-run", **E)


def publish(c, sid: str):
    S = f"/console/api/snippets/{sid}/workflows"
    c.step("publish")
    c.get(f"{S}/publish")
    c.get(S)
    c.post(f"{S}/publish", json={"marked_name": "Bản 1", "marked_comment": "đầu tiên"})
    time.sleep(1.1)
    c.post(f"{S}/publish", json={})
    c.post(f"{S}/publish", json={"marked_name": "x" * 30}, **E)
    c.get(f"{S}/publish")
    versions = c.get(S, params={"page": 1, "limit": 10}).json()
    c.get(S, params={"page": 1, "limit": 1})
    c.get(f"{W}/{sid}")
    items = versions.get("items") or []
    if len(items) >= 2:
        older = items[-1]["id"]
        c.patch(f"{S}/{older}", json={"marked_name": "Bản cũ", "marked_comment": "đổi tên"})
        c.patch(f"{S}/{older}", json={"marked_name": "y" * 30}, **E)
        c.post(f"{S}/{older}/restore", **E)
        c.get(f"{S}/draft")
        c.delete(f"{S}/{items[0]['id']}", **E)
        c.delete(f"{S}/{older}", **E)
        c.get(S)
    c.patch(f"{S}/{NO_ID}", json={"marked_name": "x"}, **E)
    c.delete(f"{S}/{NO_ID}", **E)
    c.post(f"{S}/{NO_ID}/restore", **E)
    c.post(f"{S}/draft", json={"graph": graph(), "input_fields": FIELDS, "hash": c.get(f"{S}/draft").json().get("hash")}, **E)
    return items


def dsl(c, ctx, sid: str, versions: list) -> list:
    c.step("dsl")
    made = []
    exported = c.get(f"{W}/{sid}/export").text
    c.get(f"{W}/{sid}/export", params={"include_secret": "true"})
    if versions:
        c.get(f"{W}/{sid}/export", params={"workflow_id": versions[0]["id"]}, **E)
    c.get(f"{W}/{sid}/export", params={"workflow_id": NO_ID}, **E)
    c.get(f"{W}/{NO_ID}/export", **E)
    I = f"{W}/imports"
    for body in ({}, {"mode": "khong-co"}, {"mode": "yaml-content"}, {"mode": "yaml-content", "yaml_content": "khong: [phai"},
                 {"mode": "yaml-content", "yaml_content": "kind: app\nversion: 0.2.0\n"}, {"mode": "yaml-url"},
                 {"mode": "yaml-url", "yaml_url": f"{FAKE_HTTP}/status/404"}):
        c.post(I, json=body, **E)
    imported = c.post(I, json={"mode": "yaml-content", "yaml_content": exported, "name": f"parity zr nhập {ctx.nonce}"}, **E)
    new = (imported.json() or {}).get("snippet_id") if imported.status_code < 300 else None
    if new:
        made.append(new)
        c.get(f"{W}/{new}")
        c.get(f"/console/api/snippets/{new}/workflows/draft", **E)
    c.post(I, json={"mode": "yaml-content", "yaml_content": exported, "snippet_id": sid, "description": "ghi đè"}, **E)
    c.get(f"{W}/{sid}")
    doc = yaml.safe_load(exported)
    doc["version"] = "0.9.0"
    newer = c.post(I, json={"mode": "yaml-content", "yaml_content": yaml.safe_dump(doc, allow_unicode=True),
                            "name": f"parity zr mới {ctx.nonce}"}, **E)
    pending = newer.json() if newer.status_code < 300 else {}
    if pending.get("id") and pending.get("status") == "pending":
        confirmed = c.post(f"{I}/{pending['id']}/confirm", **E)
        if confirmed.status_code < 300 and confirmed.json().get("snippet_id"):
            made.append(confirmed.json()["snippet_id"])
        c.post(f"{I}/{pending['id']}/confirm", **E)
    c.post(f"{I}/khong-co/confirm", **E)
    doc["version"] = "0.1.0"
    older = c.post(I, json={"mode": "yaml-content", "yaml_content": yaml.safe_dump(doc, allow_unicode=True),
                            "name": f"parity zr cũ {ctx.nonce}"}, **E)
    if older.status_code < 300 and (older.json() or {}).get("snippet_id"):
        made.append(older.json()["snippet_id"])
    c.get(W, params={"keyword": "parity zr"})
    return made


def composer(c, sid: str, agents: list):
    S = f"/console/api/snippets/{sid}/workflows"
    c.step("composer")
    current = c.get(f"{S}/draft").json()
    c.post(f"{S}/draft", json={"graph": graph(agent=True), "input_fields": FIELDS, "hash": current.get("hash")})
    N = f"{S}/draft/nodes/tac_tu/agent-composer"
    c.get(f"{S}/draft/nodes/khong-co/agent-composer", **E)
    got = c.get(N, **E)
    c.get(f"{N}/candidates", **E)
    data = got.json() if got.status_code == 200 else {}
    payload = {"variant": "workflow", "save_strategy": "node_job_only", "soul_lock": {"locked": False},
               "agent_soul": data.get("agent_soul"), "node_job": data.get("node_job")}
    for path in (f"{N}/validate", f"{N}/impact"):
        c.post(path, json=payload, **E)
        c.post(path, json={}, **E)
    c.put(N, json=payload, **E)
    c.put(N, json={"variant": "khong-co"}, **E)
    saved = c.post(f"{N}/save-to-roster", json={**payload, "save_strategy": "save_as_new_agent"}, **E)
    roster = None
    if saved.status_code < 300:
        body = saved.json() or {}
        roster = body.get("agent_id") or (body.get("agent") or {}).get("id")
    c.post(f"{N}/save-to-roster", json={}, **E)
    listed = c.get("/console/api/agent", params={"page": 1, "limit": 30}, **E)
    for item in (listed.json() if listed.status_code == 200 else {}).get("data") or []:
        if item.get("id") and item["id"] not in agents:
            agents.append(item["id"])
    c.post(f"{N}/copy-from-roster", json={"source_agent_id": roster or (agents[0] if agents else NO_ID)}, **E)
    c.post(f"{N}/copy-from-roster", json={"source_agent_id": NO_ID}, **E)
    c.post(f"{N}/copy-from-roster", json={}, **E)
    c.get(N, **E)
    c.get(f"{N}?snapshot_id={NO_ID}", **E)


def sweep(c, anon, sid: str):
    c.step("sweep:anonymous")
    with open(ROOT / "matrix.csv", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["surface"] == "http" and r["module"] == "snippets"]
    for row in sorted(rows, key=lambda r: (r["path"], r["method"])):
        path = row["path"].replace("<uuid:snippet_id>", sid)
        path = re.sub(r"<(\w+):(\w+)>", lambda m: NO_ID if m.group(1) == "uuid" else "x1", path)
        anon.request(row["method"], path, json=None if row["method"] in ("GET", "DELETE") else {}, csrf=False, **E)


def run(c, ctx):
    login_b(c, ctx)
    made, agents = [], []
    sid = None
    try:
        sid = crud(c, ctx)
        made.append(sid)
        draft(c, sid)
        runs(c, sid)
        versions = publish(c, sid)
        made += dsl(c, ctx, sid, versions)
        composer(c, sid, agents)
        sweep(c, c.as_actor("anonymous"), sid)
    finally:
        c.step("cleanup")
        for agent in agents:
            c.request("DELETE", f"/console/api/agent/{agent}", json={}, expect=None)
        for snippet in made:
            c.delete(f"{W}/{snippet}", expect=None)
        if sid:
            c.get(f"{W}/{sid}", expect=None)
        c.get(W)
