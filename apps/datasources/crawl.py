"""Dify's own website crawl [Hợp đồng: Firecrawl API calls and the console answers of Dify 1.20.0].

The API key of an `api-key-auth` binding is checked against Firecrawl (POST <base_url>/v1/crawl). The
crawl itself reads the workspace's credential of the Firecrawl datasource plugin
(langgenius/firecrawl_datasource, provider firecrawl) and calls the Firecrawl v2 API directly.
"""

import json
import time

import httpx

from core import kv
from core.errors import ApiError

from . import plugin as dp

FIRECRAWL_DEFAULT = "https://api.firecrawl.dev"
PLUGINS = {"firecrawl": ("langgenius/firecrawl_datasource", "firecrawl"), "jinareader": ("langgenius/jina_datasource", "jinareader"),
           "watercrawl": ("watercrawl/watercrawl_datasource", "watercrawl")}
CHECK_BODY = {"url": "https://example.com", "includePaths": [], "excludePaths": [], "limit": 1, "scrapeOptions": {"onlyMainContent": True}}


def _http(url: str) -> httpx.Client:
    """Firecrawl is called through the SSRF proxy, as every outbound call of Dify's API."""
    from apps.workflows.runtime.http import proxy_for

    return httpx.Client(timeout=httpx.Timeout(60, connect=10), proxy=proxy_for(url))


def _bearer(key: str) -> dict:
    return {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}


def _error_text(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return resp.text
    return data.get("error") or data.get("message") or resp.text


def validate_binding(provider: str, credentials: dict):
    if provider not in ("firecrawl", "jinareader", "watercrawl"):
        raise ApiError(400, "unsupported_data_source_api_key_auth_provider",
                       "The data-source API-key authentication provider is not supported.")
    config = credentials.get("config") or {}
    if provider != "firecrawl":
        return
    base = (config.get("base_url") or FIRECRAWL_DEFAULT).rstrip("/")
    with _http(base) as client:
        resp = client.post(f"{base}/v1/crawl", json=CHECK_BODY, headers=_bearer(config.get("api_key") or ""))
    if resp.status_code != 200:
        raise ApiError(400, "data_source_api_key_auth_credentials_rejected",
                       f"Failed to authorize. Status code: {resp.status_code}. Error: {_error_text(resp)}")


def _credentials(ctx, provider: str) -> dict:
    if provider not in PLUGINS:
        raise ApiError(400, "invalid_param", "Invalid provider")
    plugin_id, name = PLUGINS[provider]
    return dp.default_credential(ctx.tenant.id, plugin_id, name)


def _paths(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return value
    return [p.strip() for p in str(value).split(",") if p.strip()]


def start(ctx, provider: str, url: str, options: dict) -> dict:
    credentials = _credentials(ctx, provider)
    if provider != "firecrawl":
        raise ApiError(500, "crawl_failed", "Failed to crawl:")
    key = credentials.get("firecrawl_api_key")
    if not key:
        raise ApiError(500, "crawl_failed", "No API key provided")
    base = (credentials.get("base_url") or FIRECRAWL_DEFAULT).rstrip("/")
    sub_pages = options.get("crawl_sub_pages", True)
    payload = {"url": url, "includePaths": _paths(options.get("includes")) if sub_pages else [],
               "excludePaths": _paths(options.get("excludes")) if sub_pages else [], "limit": options.get("limit", 1) if sub_pages else 1,
               "scrapeOptions": {"onlyMainContent": bool(options.get("only_main_content", False))}}
    with _http(base) as client:
        resp = client.post(f"{base}/v2/crawl", json=payload, headers=_bearer(key))
    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code != 200 or not data.get("success", True):
        raise ApiError(500, "crawl_failed", f"Failed to crawl: {_error_text(resp)}")
    job_id = data["id"]
    kv.client().setex(f"website_crawl_{job_id}", 3600, str(time.time()))
    return {"job_id": job_id, "status": "active"}


def fetch_job(credentials: dict, job_id: str) -> dict:
    base = (credentials.get("base_url") or FIRECRAWL_DEFAULT).rstrip("/")
    with _http(base) as client:
        resp = client.get(f"{base}/v2/crawl/{job_id}", headers=_bearer(credentials.get("firecrawl_api_key") or ""))
    if resp.status_code != 200:
        raise ApiError(500, "crawl_failed", f"Failed to crawl: {_error_text(resp)}")
    return resp.json()


def pages_of(job: dict) -> list[dict]:
    out = []
    for item in job.get("data") or []:
        meta = item.get("metadata") or {}
        out.append({"title": meta.get("title"), "description": meta.get("description"), "source_url": meta.get("sourceURL"),
                    "markdown": item.get("markdown")})
    return out


def status(ctx, provider: str, job_id: str) -> dict:
    credentials = _credentials(ctx, provider)
    if provider != "firecrawl" or not credentials.get("firecrawl_api_key"):
        raise ApiError(500, "crawl_failed", "No API key provided")
    job = fetch_job(credentials, job_id)
    out = {"status": job.get("status"), "job_id": job_id, "total": job.get("total") or 0, "current": job.get("completed") or 0,
           "data": pages_of(job) if job.get("status") == "completed" else []}
    if job.get("status") == "completed":
        from core import storage

        storage.save(f"website_files/{job_id}.txt", json.dumps(out["data"], ensure_ascii=False).encode())
    started = kv.client().get(f"website_crawl_{job_id}")
    if started and job.get("status") == "completed":
        out["time_consuming"] = f"{time.time() - float(started):.2f}"
        kv.client().delete(f"website_crawl_{job_id}")
    return out


def scrape(credentials: dict, url: str, only_main_content: bool = True) -> dict:
    base = (credentials.get("base_url") or FIRECRAWL_DEFAULT).rstrip("/")
    with _http(base) as client:
        resp = client.post(f"{base}/v2/scrape", json={"url": url, "formats": ["markdown"], "onlyMainContent": only_main_content,
                                                       "timeout": 30000},
                            headers=_bearer(credentials.get("firecrawl_api_key") or ""))
    data = resp.json().get("data") or {}
    meta = data.get("metadata") or {}
    return {"title": meta.get("title"), "description": meta.get("description"), "source_url": meta.get("sourceURL") or url,
            "markdown": data.get("markdown")}


def page_text(tenant_id, info: dict) -> dict:
    """The page of a website document: from the crawl results kept when the crawl finished (mode
    `crawl`), or scraped again (mode `scrape`, after a website sync)."""
    from core import storage

    credentials = dp.default_credential(tenant_id, *PLUGINS.get(info.get("provider") or "firecrawl", PLUGINS["firecrawl"]))
    if info.get("mode") == "scrape":
        return scrape(credentials, info.get("url") or "", bool(info.get("only_main_content", True)))
    key = f"website_files/{info.get('job_id')}.txt"
    if storage.exists(key):
        pages = json.loads(storage.load(key))
    else:
        pages = pages_of(fetch_job(credentials, info.get("job_id") or ""))
    found = next((p for p in pages if p.get("source_url") == info.get("url")), None)
    if found is None:
        raise ValueError(f"No page found for {info.get('url')}")
    return found
