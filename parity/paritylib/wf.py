"""Graph builders and console steps shared by the workflow flow drivers (q, r, s).

Graphs are written in the DSL shape the console stores [Hợp đồng]: nodes {id, type: custom,
position, data: {type, title, desc, ...}} and edges {id, source, sourceHandle, target, targetHandle,
type: custom, data: {sourceType, targetType}}. Node `data` fields follow graphon's node schemas.
"""

import json

# Models of workspace A served through model-proxy (registered by `parity setup`).
PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
LLM = {"provider": PROVIDER, "name": "google/gemma-4-31b-it", "mode": "chat",
       "completion_params": {"temperature": 0, "max_tokens": 256}}
# The fake HTTP server as Dify's backend reaches it: SSRF proxy -> recorder side port 5018 -> 8093.
FAKE_HTTP = "http://host.docker.internal:5018"


class Graph:
    """A small graph builder: nodes laid out left to right, edges by node id."""

    def __init__(self):
        self.nodes: list[dict] = []
        self.edges: list[dict] = []
        self._types: dict[str, str] = {}

    def node(self, node_id: str, node_type: str, title: str = "", parent: str | None = None, **data) -> str:
        position = {"x": 320 * len(self.nodes), "y": 0}
        payload = {"type": node_type, "title": title or node_id, "desc": "", **data}
        entry = {"id": node_id, "type": "custom", "position": position, "data": payload}
        if parent:
            # A node inside an iteration or loop: owned by the container (canvas fields as the console saves them).
            payload["isInIteration" if self._types[parent] == "iteration" else "isInLoop"] = True
            payload["iteration_id" if self._types[parent] == "iteration" else "loop_id"] = parent
            entry["parentId"] = parent
            entry["zIndex"] = 1002
        if node_type in ("iteration-start", "loop-start"):
            entry["type"] = "custom-iteration-start" if node_type == "iteration-start" else "custom-loop-start"
        self.nodes.append(entry)
        self._types[node_id] = node_type
        return node_id

    def edge(self, source: str, target: str, handle: str = "source", parent: str | None = None):
        data = {"sourceType": self._types[source], "targetType": self._types[target]}
        if parent:
            data["isInIteration" if self._types[parent] == "iteration" else "isInLoop"] = True
            data["iteration_id" if self._types[parent] == "iteration" else "loop_id"] = parent
        self.edges.append({"id": f"{source}-{handle}-{target}-target", "source": source, "sourceHandle": handle, "target": target,
                           "targetHandle": "target", "type": "custom", "data": data, **({"zIndex": 1002} if parent else {})})

    def chain(self, *ids: str):
        for a, b in zip(ids, ids[1:]):
            self.edge(a, b)

    def build(self) -> dict:
        return {"nodes": json.loads(json.dumps(self.nodes)), "edges": json.loads(json.dumps(self.edges)),
                "viewport": {"x": 0, "y": 0, "zoom": 1}}


def var(name: str, kind: str = "text-input", required: bool = True, **extra) -> dict:
    """A start-node input variable [Hợp đồng]: text-input, paragraph, select, number, checkbox, file, file-list, json_object."""
    out = {"variable": name, "label": name, "type": kind, "required": required, "options": []}
    if kind in ("text-input", "paragraph"):
        out["max_length"] = 256
    out.update(extra)
    return out


def sel(node: str, name: str) -> dict:
    return {"variable": name, "value_selector": [node, name]}


def end_outputs(*pairs) -> list[dict]:
    """end node outputs from (variable, node, output) triples."""
    return [{"variable": v, "value_selector": [n, o]} for v, n, o in pairs]


def condition(selector: list, operator: str, value, var_type: str = "string") -> dict:
    return {"id": f"c-{'-'.join(selector)}-{len(str(value))}", "varType": var_type, "variable_selector": selector,
            "comparison_operator": operator, "value": value}


def llm_node(g: Graph, node_id: str, system: str, user: str, **extra) -> str:
    return g.node(node_id, "llm", model=LLM, prompt_template=[
        {"id": f"{node_id}-system", "role": "system", "text": system},
        {"id": f"{node_id}-user", "role": "user", "text": user},
    ], context={"enabled": False, "variable_selector": []}, vision={"enabled": False}, variables=[], **extra)


# ------------------------------------------------------------------ console steps


def create_app(c, name: str, mode: str) -> str:
    body = {"name": name, "mode": mode, "icon_type": "emoji", "icon": "🧪", "icon_background": "#E0F2FE", "description": ""}
    return c.post("/console/api/apps", json=body, expect=(200, 201)).json()["id"]


class Draft:
    """The draft of one app: sync keeps the hash the console holds between saves."""

    def __init__(self, c, app_id: str):
        self.c, self.app_id, self.hash = c, app_id, None
        self.base = f"/console/api/apps/{app_id}/workflows/draft"

    def sync(self, graph: dict, features: dict | None = None, conversation_variables: list | None = None, **extra) -> dict:
        body = {"graph": graph, "features": features or {}, "hash": self.hash, "conversation_variables": conversation_variables or [],
                **extra}
        out = self.c.post(self.base, json=body).json()
        self.hash = out.get("hash", self.hash)
        return out

    def read(self) -> dict:
        draft = self.c.get(self.base).json()
        self.hash = draft.get("hash", self.hash)
        return draft

    def run(self, inputs: dict, files: list | None = None, path: str = "run", expect=(200,), **body):
        payload = {"inputs": inputs, **({"files": files} if files is not None else {}), **body}
        return self.c.post(f"{self.base}/{path}", json=payload, expect=expect)

    def node_run(self, node_id: str, inputs: dict, expect=(200, 400), **body):
        return self.c.post(f"{self.base}/nodes/{node_id}/run", json={"inputs": inputs, **body}, expect=expect)


def sse_events(resp) -> list[dict]:
    out = []
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            try:
                out.append(json.loads(line[5:]))
            except ValueError:
                pass
    return out


def run_id(resp) -> str | None:
    for event in sse_events(resp):
        if event.get("workflow_run_id"):
            return event["workflow_run_id"]
    return None


def inspect_run(c, app_id: str, run: str | None, children_of: list[str] = ()):
    """The run as the console shows it afterwards: detail, node executions, and the children of the
    container nodes named (iteration and loop rounds)."""
    if not run:
        return
    base = f"/console/api/apps/{app_id}/workflow-runs/{run}"
    c.get(base)
    executions = c.get(f"{base}/node-executions").json().get("data", [])
    for execution in executions:
        if execution.get("node_id") in children_of:
            c.get(f"{base}/node-executions/{execution['id']}/children")
