"""Checking a tracing provider's credentials before a configuration is saved [Hợp đồng: the requests Dify 1.20.0 makes
for each provider, measured against the parity fakes, flow zs].

Every HTTP check goes through the SSRF proxy. A provider that answers anything but success fails the check (400
tracing_config_verification_failed). Aliyun's check is the export of an empty trace; Dify 1.20.0 refuses the
configuration whatever its collector answers (measured: 200 with an empty body), and so does this backend.
"""

import base64

import httpx

from apps.workflows.runtime.http import proxy_for

TIMEOUT = 10


def _client(url: str) -> httpx.Client:
    return httpx.Client(proxy=proxy_for(url), timeout=TIMEOUT)


def _ok(method: str, url: str, **kwargs) -> bool:
    with _client(url) as client:
        resp = client.request(method, url, **kwargs)
    return 200 <= resp.status_code < 300


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def _join(base: str, path: str) -> str:
    return (base or "").rstrip("/") + "/" + path.lstrip("/")


def _get_json(url: str, **kwargs):
    with _client(url) as client:
        resp = client.get(url, **kwargs)
    return resp.json() if 200 <= resp.status_code < 300 else None


def langfuse(cfg: dict):
    """The project list; the first project's id makes the configuration's project URL."""
    found = _get_json(_join(cfg.get("host") or "https://api.langfuse.com", "api/public/projects"),
                      headers={"Authorization": _basic(cfg.get("public_key") or "", cfg.get("secret_key") or "")})
    if found is None:
        return False
    projects = found.get("data") or [] if isinstance(found, dict) else []
    return {"project_id": projects[0].get("id")} if projects else {}


def langsmith(cfg: dict):
    """One project to check the key, then the configured project by name (its id and organisation make the project
    URL; zs: both calls on every save)."""
    base = cfg.get("endpoint") or "https://api.smith.langchain.com"
    headers = {"x-api-key": cfg.get("api_key") or ""}
    if not _ok("GET", _join(base, "sessions"), params={"limit": 1}, headers=headers):
        return False
    found = _get_json(_join(base, "sessions"), params={"include_stats": "false", "limit": 1, "name": cfg.get("project") or ""},
                      headers=headers)
    project = found[0] if isinstance(found, list) and found else {}
    return {"project_id": project.get("id"), "tenant_id": project.get("tenant_id")}


def opik(cfg: dict) -> bool:
    return _ok(
        "POST",
        _join(cfg.get("url") or "https://www.comet.com/opik/api/", "v1/private/auth"),
        json={},
        headers={"authorization": cfg.get("api_key") or "", "Comet-Workspace": cfg.get("workspace") or ""},
    )


def weave(cfg: dict) -> bool:
    auth = {"Authorization": _basic("api", cfg.get("api_key") or "")}
    query = (
        "query DifyWeaveProject($entity: String!, $project: String!) {\n  viewer { id }\n"
        "  project(name: $project, entityName: $entity) { id name entityName readOnly }\n}"
    )
    host = cfg.get("host") or "https://api.wandb.ai"
    if not _ok(
        "POST",
        _join(host, "graphql"),
        headers=auth,
        json={"query": query, "variables": {"entity": cfg.get("entity") or "", "project": cfg.get("project") or ""}},
    ):
        return False
    endpoint = cfg.get("endpoint") or "https://trace.wandb.ai"
    return _ok(
        "POST",
        _join(endpoint, "calls/query_stats"),
        headers=auth,
        json={"project_id": f"{cfg.get('entity') or ''}/{cfg.get('project') or ''}", "limit": 1},
    )


def phoenix(cfg: dict) -> bool:
    return _ok(
        "GET",
        _join(cfg.get("endpoint") or "https://app.phoenix.arize.com", "v1/projects"),
        params={"limit": 1},  # one project is enough to check the key (zs: ?limit=1)
        headers={"Authorization": f"Bearer {cfg.get('api_key') or ''}"},
    )


def mlflow(cfg: dict) -> bool:
    headers = {"Authorization": _basic(cfg["username"], cfg.get("password") or "")} if cfg.get("username") else {}
    return _ok(
        "GET",
        _join(cfg.get("tracking_uri") or "http://localhost:5000", "api/2.0/mlflow/experiments/get"),
        params={"experiment_id": cfg.get("experiment_id") or "0"},
        headers=headers,
    )


def databricks(cfg: dict) -> bool:
    return _ok(
        "GET",
        _join(cfg.get("host") or "", "api/2.0/mlflow/experiments/get"),
        params={"experiment_id": cfg.get("experiment_id") or ""},
        headers={"Authorization": f"Bearer {cfg.get('personal_access_token') or ''}"},
    )


def otel(cfg: dict) -> bool:
    return _ok("POST", cfg.get("endpoint") or "", content=b"", headers={"Content-Type": "application/x-protobuf"})


def aliyun(cfg: dict) -> bool:
    from . import otlp

    url = _join(cfg.get("endpoint") or "", f"adapt_{cfg.get('license_key') or ''}/api/otlp/traces")
    body = otlp.empty_request({"service.name": cfg.get("app_name") or ""})
    try:
        _ok("POST", url, content=body, headers={"Content-Type": "application/x-protobuf"})
    except httpx.HTTPError:
        pass
    return False


def arize(cfg: dict) -> bool:
    from . import otlp

    resource = {"model_id": cfg.get("project") or "", "openinference.project.name": cfg.get("project") or ""}
    metadata = [
        ("api_key", cfg.get("api_key") or ""),
        ("authorization", f"Bearer {cfg.get('api_key') or ''}"),
        ("space_id", cfg.get("space_id") or ""),
    ]
    return otlp.grpc_export(cfg.get("endpoint") or "", otlp.empty_request(resource, raw=True), metadata)


def tencent(cfg: dict) -> bool:
    from . import otlp

    return otlp.grpc_export(
        cfg.get("endpoint") or "", otlp.empty_request(None, raw=True), [("authorization", f"Bearer {cfg.get('token') or ''}")]
    )


CHECKS = {
    "langfuse": langfuse,
    "langsmith": langsmith,
    "opik": opik,
    "weave": weave,
    "arize": arize,
    "phoenix": phoenix,
    "aliyun": aliyun,
    "mlflow": mlflow,
    "databricks": databricks,
    "tencent": tencent,
    "otel": otel,
}


def check(provider: str, cfg: dict) -> dict | None:
    """What the provider told about the configuration (Langfuse's project id, LangSmith's project and organisation), or
    None when it refused it or could not be reached."""
    run = CHECKS.get(provider)
    if run is None:
        return None
    try:
        result = run(cfg or {})
    except Exception:  # noqa: BLE001 - any failure to reach the provider fails the check
        return None
    if result is False or result is None:
        return None
    return result if isinstance(result, dict) else {}


def verify(provider: str, cfg: dict) -> bool:
    return check(provider, cfg) is not None
