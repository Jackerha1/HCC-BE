"""The tools of an agent run [Hợp đồng: tool names and parameters observed in Dify 1.20.0's agent runs; the descriptions
are HCC's own wording].

shell_run / shell_wait / shell_input / shell_interrupt drive jobs in the binding's workspace; the Dify tools of the
`core_tools` layer and `knowledge_base_search` call HCC-BE back; `read_config_skill_md` pulls a configuration skill;
`read_media` reads a file of the workspace or a file the user attached.
"""

import base64
import hashlib
import hmac
import json
import time

from pydantic_ai import Tool

from . import config, inner_client, sandbox_client


def stub_token(claims: dict) -> str:
    """A token a sandbox job shows the backend's stub: the run's caller, signed (HCC's own format)."""
    body = base64.urlsafe_b64encode(json.dumps({**claims, "iat": int(time.time())}, separators=(",", ":")).encode()).decode().rstrip("=")
    sign = base64.urlsafe_b64encode(hmac.new(config.STUB_SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return f"{body}.{sign}"


def read_stub_token(token: str) -> dict | None:
    try:
        body, sign = token.split(".", 1)
    except ValueError:
        return None
    expected = base64.urlsafe_b64encode(hmac.new(config.STUB_SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    if not hmac.compare_digest(sign, expected):
        return None
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def observation(result: dict) -> str:
    meta = {key: result.get(key) for key in ("job_id", "status", "done", "exit_code", "output_path")}
    meta_text = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
    return f"<metadata>\n{meta_text}\n</metadata>\n\n<output>\n{result.get('output') or ''}\n</output>"


class RunTools:
    """Tools bound to one run: its binding, workspace and caller."""

    def __init__(self, run):
        self.run = run

    @property
    def env(self) -> dict:
        return {
            "DIFY_AGENT_STUB_API_BASE_URL": config.STUB_URL_FOR_SANDBOX,
            "DIFY_AGENT_STUB_AUTH_JWE": stub_token(self.run.stub_claims()),
            "HOME": sandbox_client.home(self.run.binding_id),
        }

    @property
    def cwd(self) -> str:
        return sandbox_client.workspace(self.run.workspace_id)

    async def shell_run(self, script: str, timeout: float = 30.0) -> str:
        result = await sandbox_client.run(script, cwd=self.cwd, env=self.env, mode="pty", timeout=timeout)
        return observation(result)

    async def shell_wait(self, job_id: str, timeout: float = 30.0) -> str:
        result = await sandbox_client.wait(job_id, timeout)
        if result.get("done"):
            await sandbox_client.delete(job_id)
        return observation(result)

    async def shell_input(self, job_id: str, text: str, timeout: float = 30.0) -> str:
        return observation(await sandbox_client.send_input(job_id, text, timeout))

    async def shell_interrupt(self, job_id: str, grace_seconds: float = 10.0) -> str:
        result = await sandbox_client.interrupt(job_id, grace_seconds)
        await sandbox_client.delete(job_id)
        return observation(result)

    async def read_config_skill_md(self, name: str) -> str:
        result = await sandbox_client.run(f"set -eu\ndify-agent config skills pull --json {name}", cwd=self.cwd, env=self.env)
        try:
            items = json.loads(result.get("output") or "{}").get("items") or []
        except ValueError:
            return result.get("output") or ""
        return items[0].get("skill_md", "") if items else (result.get("output") or "")

    async def read_media(self, path: str | None = None, file: dict | str | None = None) -> str:
        if isinstance(file, str):  # a bare file reference
            file = {"reference": file}
        if path:
            result = await sandbox_client.run(f"cat -- {json.dumps(path)}", cwd=self.cwd, env=self.env, mode="pty")
            return result.get("output") or ""
        if file and file.get("reference"):
            result = await sandbox_client.run(
                f"dify-agent file download {file.get('transfer_method') or 'local_file'} {file['reference']} --to .",
                cwd=self.cwd,
                env=self.env,
                mode="pty",
            )
            return result.get("output") or ""
        return "Give either a workspace path or an attached file."

    def dify_tool(self, spec: dict):
        async def call(**arguments) -> str:
            caller = self.run.tool_caller()
            status, body = await inner_client.post(
                "/inner/api/agent/tools/invoke",
                {
                    "caller": caller,
                    "tool": {
                        "provider_type": spec.get("provider_type"),
                        "provider_id": spec.get("provider_id"),
                        "tool_name": spec.get("tool_name"),
                        "credential_id": spec.get("credential_id"),
                        "tool_parameters": arguments,
                        "runtime_parameters": spec.get("runtime_parameters") or {},
                    },
                },
            )
            if status != 200:
                return f"Tool failed: {body.get('message') or body}"
            return body.get("observation") or ""

        return call

    async def knowledge_base_search(self, set_name: str, query: str) -> str:
        found = next((s for s in self.run.knowledge_sets if s.get("name") == set_name), None)
        if found is None:
            return f"Unknown knowledge set: {set_name}"
        retrieval = found.get("retrieval") or {}
        status, body = await inner_client.post(
            "/inner/api/knowledge/retrieve",
            {
                "caller": self.run.knowledge_caller(),
                "dataset_ids": [d["id"] for d in found.get("datasets") or []],
                "query": query,
                "retrieval": {
                    k: retrieval.get(k)
                    for k in ("mode", "score_threshold", "reranking_mode", "reranking_enable", "top_k", "reranking_model", "weights")
                },
                "metadata_filtering": {"mode": (found.get("metadata_filtering") or {}).get("mode") or "disabled"},
                "attachment_ids": [],
            },
        )
        if status != 200:
            return f"Knowledge search failed: {body.get('message') or body}"
        lines = ["Knowledge base search results:"]
        limit = int(self.run.knowledge.get("max_result_content_chars") or 2000)
        for index, item in enumerate(body.get("results") or [], 1):
            meta = item.get("metadata") or {}
            lines.append(
                f"{index}. Title: {item.get('title')}\n   Dataset: {meta.get('dataset_name')}\n   Document: {meta.get('document_name')}\n"
                f"   Score: {meta.get('score')}\n   Content: {(item.get('content') or '')[:limit]}"
            )
        if len(lines) == 1:
            lines.append("No results.")
        return "\n".join(lines)[: int(self.run.knowledge.get("max_observation_chars") or 12000)]


SHELL_SCHEMA = {
    "shell_run": (
        {
            "additionalProperties": False,
            "properties": {"script": {"type": "string"}, "timeout": {"default": 30.0, "type": "number"}},
            "required": ["script"],
            "type": "object",
        },
        "Run a command or script as a new job in the workspace and return its output.",
    ),
    "shell_wait": (
        {
            "additionalProperties": False,
            "properties": {"job_id": {"type": "string"}, "timeout": {"default": 30.0, "type": "number"}},
            "required": ["job_id"],
            "type": "object",
        },
        "Wait for more output from a job that has not finished.",
    ),
    "shell_input": (
        {
            "additionalProperties": False,
            "properties": {"job_id": {"type": "string"}, "text": {"type": "string"}, "timeout": {"default": 30.0, "type": "number"}},
            "required": ["job_id", "text"],
            "type": "object",
        },
        "Type text into a running job's input and wait for what follows.",
    ),
    "shell_interrupt": (
        {
            "additionalProperties": False,
            "properties": {"job_id": {"type": "string"}, "grace_seconds": {"default": 10.0, "type": "number"}},
            "required": ["job_id"],
            "type": "object",
        },
        "Stop a running job and return how it ended.",
    ),
}


def _safe(function):
    """A tool whose failure is told to the model as its result (a run does not end on a tool error)."""
    import functools

    @functools.wraps(function)
    async def call(**arguments):
        try:
            return await function(**arguments)
        except Exception as exc:  # noqa: BLE001 - reported to the model
            return f"Tool failed: {type(exc).__name__}: {exc}"

    return call


def build(run) -> list[Tool]:
    tools = RunTools(run)
    out: list[Tool] = []
    for spec in run.core_tools:
        schema = spec.get("parameters_json_schema") or {"type": "object", "properties": {}, "required": []}
        out.append(
            Tool.from_schema(
                _safe(tools.dify_tool(spec)),
                name=spec.get("name") or spec.get("tool_name"),
                description=spec.get("description") or "",
                json_schema=schema,
            )
        )
    if run.knowledge_sets:
        names = [s.get("name") for s in run.knowledge_sets]
        listing = "; ".join(f"{s.get('name')}: {s.get('description') or ''}" for s in run.knowledge_sets)
        out.append(
            Tool.from_schema(
                _safe(tools.knowledge_base_search),
                name="knowledge_base_search",
                description=f"Look something up in one of the agent's knowledge sets ({listing}).",
                json_schema={
                    "additionalProperties": False,
                    "properties": {
                        "query": {"description": "What to look for.", "type": "string"},
                        "set_name": {"description": "The knowledge set to search.", "enum": names, "type": "string"},
                    },
                    "required": ["set_name", "query"],
                    "type": "object",
                },
            )
        )
    for name, (schema, description) in SHELL_SCHEMA.items():
        out.append(Tool.from_schema(_safe(getattr(tools, name)), name=name, description=description, json_schema=schema))
    if run.config_skills:
        out.append(
            Tool.from_schema(
                _safe(tools.read_config_skill_md),
                name="read_config_skill_md",
                description="Read the SKILL.md of one of the agent's configuration skills.",
                json_schema={
                    "additionalProperties": False,
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                    "type": "object",
                },
            )
        )
    out.append(
        Tool.from_schema(
            _safe(tools.read_media),
            name="read_media",
            description="Read a file of the workspace (path) or a file the user attached (file).",
            json_schema={
                "additionalProperties": False,
                "properties": {
                    "path": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
                    "file": {"anyOf": [{"type": "object"}, {"type": "string"}, {"type": "null"}], "default": None},
                },
                "type": "object",
            },
        )
    )
    return out
