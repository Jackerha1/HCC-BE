"""HCC-BE's inner API, as the agent backend calls it (X-Inner-Api-Key)."""

import json
from collections.abc import AsyncIterator

import httpx

from . import config


def _client(timeout: float = 600) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=config.HCC_API_URL, timeout=timeout, headers={"X-Inner-Api-Key": config.INNER_API_KEY})


async def request(method: str, path: str, payload: dict | None = None, params: dict | None = None) -> tuple[int, dict]:
    async with _client() as client:
        resp = await client.request(method, path, json=payload, params=params)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, {"message": resp.text}


async def post(path: str, payload: dict) -> tuple[int, dict]:
    return await request("POST", path, payload)


async def llm_stream(payload: dict) -> AsyncIterator[dict]:
    """The model's chunks ({"code", "data", "message"} events) for one call."""
    async with _client() as client, client.stream("POST", "/inner/api/agent/llm/invoke", json=payload) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", "replace")
            raise RuntimeError(f"model call failed: HTTP {resp.status_code}: {body[:500]}")
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                event = json.loads(line[5:])
                if event.get("code", 0) != 0:
                    raise RuntimeError(event.get("message") or "model call failed")
                yield event.get("data") or {}
