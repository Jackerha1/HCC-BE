"""MCP client: talks to an external MCP server over streamable HTTP or HTTP+SSE (public MCP
specification), with OAuth 2.1 (PKCE, dynamic client registration, protected resource metadata)
when the server asks for it. Every request goes through the SSRF proxy.

The exchange follows what Dify 1.20.0 sends (flow yb-mcp, side traffic) [Hợp đồng: messages]:
- initialize with protocolVersion 2025-11-25, empty capabilities and clientInfo {"name": "Dify",
  "version": "1.20.0"}; then a GET for the server's event stream, notifications/initialized, the
  call itself and a DELETE of the session
- a URL whose path ends in /sse uses HTTP+SSE: GET the stream, POST each message to its endpoint
- OAuth discovery sends MCP-Protocol-Version; the client registers as {"client_name": "Dify", ...}
  with the console callback as its redirect URI and asks for the server's scopes
"""

import base64
import hashlib
import json
import queue
import secrets
import threading
import urllib.parse
from collections.abc import Iterator

import httpx

from apps.workflows.runtime.http import proxy_for

PROTOCOL = "2025-11-25"
CLIENT_INFO = {"name": "Dify", "version": "1.20.0"}
CALLBACK_PATH = "/console/api/mcp/oauth/callback"


class McpError(Exception):
    pass


class McpAuthRequired(McpError):
    def __init__(self, resource_metadata: str | None):
        super().__init__("Unauthorized")
        self.resource_metadata = resource_metadata


def _client(url: str, timeout: float) -> httpx.Client:
    return httpx.Client(proxy=proxy_for(url), timeout=httpx.Timeout(timeout, connect=min(timeout, 10)), follow_redirects=True)


def _resource_metadata(resp: httpx.Response) -> str | None:
    header = resp.headers.get("www-authenticate") or ""
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key.lower().endswith("resource_metadata"):
            return value.strip().strip('"')
    return None


def _parse_reply(resp: httpx.Response) -> dict | None:
    kind = resp.headers.get("content-type") or ""
    if "text/event-stream" in kind:
        for block in resp.text.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].strip() for line in block.splitlines() if line.startswith("data:"))
            if data:
                return json.loads(data)
        return None
    if not resp.content:
        return None
    return resp.json()


class Session:
    """One MCP conversation: initialize, then requests, then close."""

    def __init__(self, url: str, headers: dict | None = None, timeout: float = 30, sse_read_timeout: float = 300):
        self.url, self.headers, self.timeout, self.sse_timeout = url, dict(headers or {}), timeout, sse_read_timeout
        self.sse = urllib.parse.urlsplit(url).path.rstrip("/").endswith("/sse")
        self.http = _client(url, timeout)
        self.session_id: str | None = None
        self.next_id = 0
        self._endpoint: str | None = None
        self._replies: queue.Queue = queue.Queue()
        self._stream_thread: threading.Thread | None = None
        self._stream_resp = None

    # ---------------------------------------------------------------- transport
    def _post(self, message: dict) -> dict | None:
        if self.sse:
            resp = self.http.post(str(self._endpoint), json=message, headers={**self.headers, "Content-Type": "application/json"})
            if resp.status_code >= 400:
                raise McpError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            if "id" not in message:
                return None
            try:
                return self._replies.get(timeout=self.sse_timeout)
            except queue.Empty as exc:
                raise McpError("Timed out waiting for the server's answer") from exc
        hdrs = {**self.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            hdrs["mcp-session-id"] = self.session_id
        resp = self.http.post(self.url, json=message, headers=hdrs)
        if resp.status_code == 401:
            raise McpAuthRequired(_resource_metadata(resp))
        if resp.status_code >= 400:
            raise McpError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        if resp.headers.get("mcp-session-id"):
            self.session_id = resp.headers["mcp-session-id"]
        return _parse_reply(resp)

    def _open_sse(self):
        ready = threading.Event()
        errors: list = []

        def read():
            try:
                with self.http.stream("GET", self.url, headers={**self.headers, "Accept": "text/event-stream"},
                                      timeout=httpx.Timeout(self.sse_timeout, connect=10)) as resp:
                    if resp.status_code == 401:
                        errors.append(McpAuthRequired(_resource_metadata(resp)))
                        ready.set()
                        return
                    event = None
                    for line in resp.iter_lines():
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            data = line[5:].strip()
                            if event == "endpoint":
                                self._endpoint = urllib.parse.urljoin(self.url, data)
                                ready.set()
                            elif event in (None, "message"):
                                self._replies.put(json.loads(data))
                        elif not line:
                            event = None
            except Exception as exc:  # noqa: BLE001 - surfaced to the caller
                errors.append(exc)
            finally:
                ready.set()

        self._stream_thread = threading.Thread(target=read, daemon=True)
        self._stream_thread.start()
        ready.wait(self.timeout)
        if errors:
            raise errors[0] if isinstance(errors[0], McpError) else McpError(str(errors[0]))
        if not self._endpoint:
            raise McpError("The server sent no message endpoint")

    def _listen_once(self):
        """The GET a client makes for server-initiated messages after initialize (servers may answer 405)."""
        hdrs = {**self.headers, "Accept": "text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            hdrs["mcp-session-id"] = self.session_id
        try:
            with self.http.stream("GET", self.url, headers=hdrs) as resp:
                if resp.status_code == 200:
                    resp.close()
        except httpx.HTTPError:
            pass

    # ---------------------------------------------------------------- protocol
    def request(self, method: str, params: dict | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.next_id += 1
        reply = self._post(message) or {}
        if "error" in reply:
            raise McpError((reply.get("error") or {}).get("message") or "MCP error")
        return reply.get("result") or {}

    def notify(self, method: str):
        self._post({"jsonrpc": "2.0", "method": method})

    def __enter__(self):
        if self.sse:
            self._open_sse()
        self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT_INFO})
        if not self.sse:
            self._listen_once()
        self.notify("notifications/initialized")
        return self

    def __exit__(self, *exc):
        try:
            if not self.sse and self.session_id:
                hdrs = {**self.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                        "mcp-session-id": self.session_id}
                self.http.delete(self.url, headers=hdrs)
        except httpx.HTTPError:
            pass
        finally:
            if self._stream_resp is not None:
                self._stream_resp.close()
            self.http.close()
        return False


def connect(url: str, headers: dict, timeout: float = 30, sse_read_timeout: float = 300) -> None:
    """Open and close a session (initialize only): whether the server lets the client in."""
    with Session(url, headers, timeout, sse_read_timeout):
        pass


def list_tools(url: str, headers: dict, timeout: float = 30, sse_read_timeout: float = 300) -> list:
    with Session(url, headers, timeout, sse_read_timeout) as session:
        return session.request("tools/list").get("tools") or []


def call_tool(url: str, headers: dict, name: str, arguments: dict, timeout: float = 30, sse_read_timeout: float = 300) -> dict:
    with Session(url, headers, timeout, sse_read_timeout) as session:
        return session.request("tools/call", {"name": name, "arguments": arguments})


def call_tool_messages(row, name: str, arguments: dict) -> Iterator[tuple[str, object]]:
    """A tool node's messages for an MCP tool call (flow yb-mcp, Dify 1.20.0): a text content that is a
    JSON object becomes json, a JSON list becomes one json message per item, other text stays text;
    structured content comes last as json. A result marked isError is still a normal answer."""
    from . import mcp_providers

    try:
        result = call_tool(mcp_providers.server_url(row), mcp_providers.request_headers(row), name, arguments, row.timeout,
                           row.sse_read_timeout)
    except McpError as exc:
        from .runtime import ToolInvokeError

        raise ToolInvokeError(str(exc)) from exc
    for content in result.get("content") or []:
        if content.get("type") != "text":
            continue
        text = content.get("text") or ""
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            yield "json", parsed
        elif isinstance(parsed, list):
            for item in parsed:
                yield "json", item if isinstance(item, dict) else {"data": item}
        else:
            yield "text", text
    if isinstance(result.get("structuredContent"), dict):
        yield "json", result["structuredContent"]


# ---------------------------------------------------------------------------- OAuth


def _get_json(url: str, timeout: float = 30) -> dict:
    with _client(url, timeout) as http:
        resp = http.get(url, headers={"MCP-Protocol-Version": PROTOCOL})
        resp.raise_for_status()
        return resp.json()


def discover(server_url: str, resource_metadata: str | None) -> tuple[dict, dict]:
    """(protected resource metadata, authorization server metadata)."""
    parts = urllib.parse.urlsplit(server_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    resource = _get_json(resource_metadata or f"{origin}/.well-known/oauth-protected-resource{parts.path}")
    issuer = ((resource.get("authorization_servers") or [origin])[0]).rstrip("/")
    issuer_parts = urllib.parse.urlsplit(issuer)
    server = _get_json(f"{issuer_parts.scheme}://{issuer_parts.netloc}/.well-known/oauth-authorization-server{issuer_parts.path}")
    return resource, server


def register(server: dict, redirect_uri: str) -> dict:
    body = {"client_name": "Dify", "client_uri": "https://github.com/langgenius/dify",
            "grant_types": ["refresh_token", "authorization_code"],
            "redirect_uris": [redirect_uri], "response_types": ["code"], "token_endpoint_auth_method": "none"}
    url = server["registration_endpoint"]
    with _client(url, 30) as http:
        resp = http.post(url, json=body)
        resp.raise_for_status()
        return resp.json()


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(40)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(server: dict, client_id: str, challenge: str, redirect_uri: str, state: str, scope: str | None) -> str:
    query = [("response_type", "code"), ("client_id", client_id), ("code_challenge", challenge), ("code_challenge_method", "S256"),
             ("redirect_uri", redirect_uri), ("state", state)]
    if scope:
        query.append(("scope", scope))
    return f"{server['authorization_endpoint']}?{urllib.parse.urlencode(query)}"


def exchange_code(server: dict, client_id: str, code: str, verifier: str, redirect_uri: str, client_secret: str | None = None) -> dict:
    url = server["token_endpoint"]
    form = [("grant_type", "authorization_code"), ("client_id", client_id), ("code", code), ("code_verifier", verifier),
            ("redirect_uri", redirect_uri)]
    if client_secret:
        form.append(("client_secret", client_secret))
    with _client(url, 30) as http:
        for attempt in range(4):
            try:
                resp = http.post(url, content=urllib.parse.urlencode(form), headers={"Content-Type": "application/x-www-form-urlencoded"})
                if resp.status_code < 500:
                    break
            except httpx.HTTPError:
                resp = None
            if attempt == 3:
                raise McpError(f"Reached maximum retries (3) for URL {url}")
        if resp is None or resp.status_code >= 400:
            raise McpError(f"Token exchange failed: {resp.status_code if resp else 'no answer'}")
        return resp.json()
