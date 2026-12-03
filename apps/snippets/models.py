"""Customized snippets: reusable pieces of a workflow (a node, or a group of nodes) with their own draft, published
versions and runs. Table, columns, defaults and index names follow parity/schema/dify-1.20.0.sql; the snippet's
workflows live in the workflows table under the snippet's id, as an app's do (measured on Dify 1.20.0)."""

from django.db import models

from core.dbfields import index, stamp, varchar
from core.ids import uuid7


class CustomizedSnippet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    name = varchar(255)
    description = models.TextField(null=True)
    type = varchar(50, default="node")
    workflow_id = models.UUIDField(null=True)
    is_published = models.BooleanField(default=False, db_default=False)
    version = models.IntegerField(default=1, db_default=1)
    use_count = models.IntegerField(default=0, db_default=0)
    icon_info = models.JSONField(null=True)
    input_fields = models.TextField(null=True)
    created_by = models.UUIDField(null=True)
    created_at = stamp()
    updated_by = models.UUIDField(null=True)
    updated_at = stamp()

    class Meta:
        db_table = "customized_snippets"
        indexes = [index("customized_snippet_tenant_idx", "tenant_id")]

    # The workflow code runs any app-like object: a snippet runs as a workflow app under its own id.
    mode = "workflow"
    status = "normal"
    icon = icon_type = icon_background = None
    use_icon_as_answer_icon = False
    app_model_config_id = None
    is_snippet = True
    VIRTUAL_START = "__snippet_virtual_start__"

    def fields(self) -> list[dict]:
        import json

        try:
            value = json.loads(self.input_fields or "[]")
        except ValueError:
            return []
        return value if isinstance(value, list) else []

    def with_virtual_start(self, graph: dict) -> dict:
        """The graph a run executes: a start node built from the snippet's input fields, joined to every node that
        nothing leads to (Dify 1.20.0 runs it first, as __snippet_virtual_start__, and keeps it out of the stream)."""
        nodes = list(graph.get("nodes") or [])
        edges = list(graph.get("edges") or [])
        if any(n.get("id") == self.VIRTUAL_START for n in nodes):
            return graph
        # as the run keeps it (zr run detail): the start node first with its id and data only, a field's max_length only
        # when it has one, and the bare joining edges after the snippet's own
        variables = [{"variable": f.get("variable"), "label": f.get("label") or f.get("variable"), "type": f.get("type") or "text-input",
                      "required": bool(f.get("required")), "options": f.get("options") or [],
                      **({"max_length": f["max_length"]} if f.get("max_length") is not None else {})}
                     for f in self.fields() if f.get("variable")]
        targets = {e.get("target") for e in edges}
        roots = [n["id"] for n in nodes if n.get("id") not in targets and not (n.get("data") or {}).get("isInIteration")
                 and not (n.get("data") or {}).get("isInLoop") and not n.get("parentId")]
        start = {"id": self.VIRTUAL_START, "data": {"type": "start", "title": "Start", "variables": variables}}
        joins = [{"source": self.VIRTUAL_START, "sourceHandle": "source", "target": root, "targetHandle": "target"} for root in roots]
        return {**graph, "nodes": [start, *nodes], "edges": [*edges, *joins]}

    @property
    def workflow_type(self) -> str:
        return "workflow"
