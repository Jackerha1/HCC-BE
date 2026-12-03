"""External data tools of a basic app (model config `external_data_tools`) [Hợp đồng: Dify 1.20.0 answers, flow zw].

Measured on Dify 1.20.0 (2026-12-02): a tool of a type no extension provides is refused when the config is saved and
when the app runs ("Extension <type> not found"); an app with an enabled API tool cannot run at all (every chat and
completion answers 400 "model is required", so the extension's app.external_data_tool.query point is never called);
a disabled tool is ignored. An editor's save of a config that enables a tool keeps only its features (saved_config).
"""

from core.errors import ApiError

TYPES = ("api",)


def _invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_param", message)


def check_saved(tools) -> None:
    for tool in tools or []:
        if isinstance(tool, dict) and tool.get("enabled") and tool.get("type") not in TYPES:
            raise _invalid(f"Extension {tool.get('type')} not found")


def check_run(tools) -> None:
    for tool in tools or []:
        if not isinstance(tool, dict) or not tool.get("enabled"):
            continue
        if tool.get("type") not in TYPES:
            raise _invalid(f"Extension {tool.get('type')} not found")
        raise _invalid("model is required")


# The settings an editor's save with an enabled tool keeps none of (zw: the save answers success, and the app then reads
# back model {}, pre_prompt "", no form, no tools, the default agent and knowledge settings and moderation off; the
# remaining features read back as sent, which are their defaults too).
EMPTIED = ("model", "pre_prompt", "user_input_form", "external_data_tools", "dataset_query_variable",
           "sensitive_word_avoidance", "agent_mode", "dataset_configs")


def saved_config(data: dict) -> dict:
    """The model config an editor's save stores: as sent, or emptied when it enables an external data tool."""
    if not any(isinstance(t, dict) and t.get("enabled") for t in data.get("external_data_tools") or []):
        return data
    kept = {k: v for k, v in data.items() if k not in EMPTIED}
    return {**kept, "model": {}, "pre_prompt": "", "sensitive_word_avoidance": {"enabled": False},
            "agent_mode": {"enabled": False, "strategy": "router", "tools": []},
            "dataset_configs": {"datasets": {"datasets": [], "strategy": "router"}, "retrieval_model": "single"}}
