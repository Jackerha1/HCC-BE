"""What an agent's composer may pick from [Hợp đồng: answer of `composer/candidates`, Dify 1.20.0, flows zc, zd, zf].

Tools are listed per provider (`<provider>/*`) followed by each of its tools (`<provider>/<tool>`); a workflow node
also gets the outputs of the nodes before it and the types an output may be declared with.
"""

from apps.tools import builtin

DECLARE_OUTPUT_TYPES = ["string", "number", "object", "array", "boolean", "file"]


def dify_tools(ctx) -> list[dict]:
    from apps.tools.providers import plugin_providers

    out = []
    for name in sorted(builtin.PROVIDERS):
        provider = builtin.PROVIDERS[name]
        out.append(
            {
                "id": f"{name}/*",
                "granularity": "provider",
                "name": provider.label,
                "description": provider.description,
                "provider": name,
                "provider_id": None,
                "plugin_id": None,
                "tools_count": len(provider.tools),
            }
        )
        for tool in provider.tools:
            out.append(
                {
                    "id": f"{name}/{tool.name}",
                    "granularity": "tool",
                    "name": tool.name,
                    "description": tool.label,
                    "provider": name,
                    "provider_id": None,
                    "plugin_id": None,
                    "tools_count": None,
                }
            )
    for item in plugin_providers(ctx.tenant.id):
        declaration = item.get("declaration") or {}
        identity = declaration.get("identity") or {}
        plugin_id = item.get("plugin_id")
        provider_key = f"{plugin_id}/{identity.get('name')}"
        tools = declaration.get("tools") or []
        out.append(
            {
                "id": f"{provider_key}/*",
                "granularity": "provider",
                "name": (identity.get("label") or {}).get("en_US") or identity.get("name"),
                "description": (identity.get("description") or {}).get("en_US") or "",
                "provider": provider_key,
                "provider_id": provider_key,
                "plugin_id": plugin_id,
                "tools_count": len(tools),
            }
        )
        for tool in tools:
            tool_identity = tool.get("identity") or {}
            out.append(
                {
                    "id": f"{provider_key}/{tool_identity.get('name')}",
                    "granularity": "tool",
                    "name": tool_identity.get("name"),
                    "description": (tool_identity.get("label") or {}).get("en_US") or "",
                    "provider": provider_key,
                    "provider_id": provider_key,
                    "plugin_id": plugin_id,
                    "tools_count": None,
                }
            )
    return out


def answer(ctx, variant: str, previous_node_outputs: list | None = None) -> dict:
    node = variant == "workflow"
    return {
        "variant": variant,
        "allowed_node_job_candidates": {
            "previous_node_outputs": previous_node_outputs or [],
            "declare_output_types": DECLARE_OUTPUT_TYPES if node else [],
            "human_contacts": [],
        },
        "allowed_soul_candidates": {"dify_tools": dify_tools(ctx), "cli_tools": [], "knowledge_sets": [], "human_contacts": []},
        "capabilities": {"human_roster_available": False},
        "truncated": False,
    }
