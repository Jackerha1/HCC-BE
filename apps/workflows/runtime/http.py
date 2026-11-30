"""HTTP client of workflow nodes: every request goes through the SSRF proxy (SSRF_PROXY_*), as in Dify."""

from typing import Any

import httpx
from django.conf import settings
from graphon.http.client import HttpxHttpClient
from graphon.http.response import HttpResponse


def proxy_for(url: str) -> str | None:
    if settings.SSRF_PROXY_ALL_URL:
        return settings.SSRF_PROXY_ALL_URL
    if url.startswith("https://"):
        return settings.SSRF_PROXY_HTTPS_URL or None
    return settings.SSRF_PROXY_HTTP_URL or None


class SsrfHttpClient(HttpxHttpClient):
    def _request(self, method: str, url: str, *, max_retries: int = 0, **kwargs: Any) -> HttpResponse:
        request_kwargs = self._normalize_request_kwargs(kwargs)
        verify = request_kwargs.pop("verify", True)
        follow = request_kwargs.pop("follow_redirects", False)
        last_error: httpx.RequestError | None = None
        for attempt in range(max_retries + 1):
            try:
                with httpx.Client(proxy=proxy_for(url), verify=verify, follow_redirects=follow) as client:
                    return HttpResponse.from_httpx(client.request(method, url, **request_kwargs))
            except httpx.RequestError as exc:
                last_error = exc
                if attempt >= max_retries:
                    break
        assert last_error is not None
        if max_retries == 0:
            raise last_error
        raise self.max_retries_exceeded_error(f"Reached maximum retries ({max_retries}) for URL {url}") from last_error
