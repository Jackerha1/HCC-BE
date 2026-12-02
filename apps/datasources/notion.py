"""Reading Notion pages for Dify's own Notion integration (api.notion.com, version 2022-06-28).

Used by Notion documents (indexing and document_indexing_sync_task). The harness cannot reach
Notion, so these calls are not compared with Dify (rows marked untestable).
"""

import httpx

from .models import DataSourceOauthBinding, DatasourceProvider

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
TEXT_BLOCKS = ("paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item", "numbered_list_item", "to_do", "toggle", "quote",
               "callout", "code")


def _token(tenant_id, info: dict) -> str:
    credential_id = info.get("credential_id")
    if credential_id:
        from . import plugin as dp

        row = DatasourceProvider.objects.filter(id=credential_id, tenant_id=tenant_id).first()
        if row is not None:
            credentials = dp.default_credential(tenant_id, row.plugin_id, row.provider, str(row.id))
            return credentials.get("integration_secret") or credentials.get("access_token") or ""
    binding = DataSourceOauthBinding.objects.filter(tenant_id=tenant_id, provider="notion", disabled=False,
                                                    source_info__workspace_id=info.get("notion_workspace_id")).first()
    if binding is None:
        raise ValueError("Notion binding not found")
    return binding.access_token


def _client(token: str) -> httpx.Client:
    from apps.workflows.runtime.http import proxy_for

    return httpx.Client(timeout=30, proxy=proxy_for(API), headers={"Authorization": f"Bearer {token}", "Notion-Version": VERSION})


def last_edited_time(tenant_id, info: dict) -> str | None:
    with _client(_token(tenant_id, info)) as client:
        kind = "databases" if info.get("type") == "database" else "pages"
        resp = client.get(f"{API}/{kind}/{info.get('notion_page_id')}")
        resp.raise_for_status()
        return resp.json().get("last_edited_time")


def _rich(block: dict) -> str:
    body = block.get(block.get("type"), {}) or {}
    return "".join(t.get("plain_text", "") for t in body.get("rich_text") or [])


def page_text(tenant_id, info: dict) -> str:
    lines: list[str] = []
    with _client(_token(tenant_id, info)) as client:
        def walk(block_id: str, depth: int):
            cursor = None
            while True:
                params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
                resp = client.get(f"{API}/blocks/{block_id}/children", params=params)
                resp.raise_for_status()
                data = resp.json()
                for block in data.get("results") or []:
                    if block.get("type") in TEXT_BLOCKS:
                        text = _rich(block)
                        if block["type"].startswith("heading_"):
                            text = "#" * int(block["type"][-1]) + " " + text
                        lines.append("  " * depth + text)
                    if block.get("has_children") and depth < 5:
                        walk(block["id"], depth + 1)
                if not data.get("has_more"):
                    break
                cursor = data.get("next_cursor")

        walk(str(info.get("notion_page_id")), 0)
    return "\n".join(lines)
