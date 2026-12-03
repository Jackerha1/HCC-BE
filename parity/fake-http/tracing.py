"""Fake tracing providers for flow zs: each provider's endpoint in an app's trace configuration points at
/trace/<provider>/... of this server. A provider's credential check gets the answer that provider's API gives, and
every call is kept (method, path, query, the headers that carry credentials or routing, the body decoded: JSON, or
OTLP protobuf decoded to JSON) so the harness can compare what each backend sent (GET /__traces__).

  /trace/langfuse    GET api/public/projects (Basic public:secret key) -> one project; anything else is accepted
  /trace/phoenix     GET v1/projects -> one project; OTLP traces accepted
  /trace/aliyun      OTLP traces (path adapt_<license key>/api/otlp/traces)
  /trace/mlflow      GET api/2.0/mlflow/experiments/get -> the experiment; tracing calls accepted
  /trace/opik        POST api/v1/private/auth -> 200 with an empty body; batch calls accepted
  /trace/otel        OTLP traces
  GET  /__traces__          every kept call, in arrival order
  POST /__traces__/reset    forget them
  gRPC :4317                OTLP TraceService/Export (Arize, Tencent): kept as provider "grpc" with the call's metadata
                            (the docker/parity-fakes container forwards <provider>.parity.internal:4317 here)
"""

import json
import threading

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

CALLS: list[dict] = []
LOCK = threading.Lock()
KEEP_HEADERS = ("authorization", "comet-workspace", "x-api-key", "api-key", "x-langfuse-sdk-name", "content-type", "content-encoding",
                "space_id", "arize-space-id", "arize-interface", "x-trace-token", "authentication")


def _decode(body: bytes, content_type: str, rest: str = ""):
    if not body:
        return None
    if "protobuf" in content_type:
        try:
            from google.protobuf.json_format import MessageToDict
            from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
            from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

            # an OTLP metrics export (/v1/metrics) or a trace export (anything else)
            message = ExportMetricsServiceRequest() if rest.endswith("metrics") else ExportTraceServiceRequest()
            message.ParseFromString(body)
            return {"otlp": MessageToDict(message, preserving_proto_field_name=True)}
        except Exception as exc:  # noqa: BLE001 - kept as raw size when the body is not an OTLP trace request
            return {"protobuf_bytes": len(body), "error": type(exc).__name__}
    try:
        return json.loads(body)
    except ValueError:
        return {"text": body.decode("utf-8", "replace")[:4000]}


async def keep(request: Request, provider: str, rest: str) -> dict:
    body = await request.body()
    if request.headers.get("content-encoding") == "gzip":
        import gzip

        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    entry = {"provider": provider, "method": request.method, "path": "/" + rest,
             "query": sorted(request.query_params.multi_items()),
             "headers": {k: v for k, v in sorted(request.headers.items()) if k.lower() in KEEP_HEADERS},
             "body": _decode(body, request.headers.get("content-type", ""), rest)}
    with LOCK:
        CALLS.append(entry)
    return entry


SLOW_SECONDS = 3

ANSWERS = {
    ("langfuse", "GET", "api/public/projects"): (200, {"data": [{"id": "parity-project", "name": "Parity", "metadata": {}}],
                                                       "meta": {"page": 1, "limit": 50, "total_items": 1, "total_pages": 1}}),
    ("phoenix", "GET", "v1/projects"): (200, {"data": [{"id": "UHJvamVjdDox", "name": "parity", "description": None}], "next_cursor": None}),
    ("mlflow", "GET", "api/2.0/mlflow/experiments/get"): (200, {"experiment": {"experiment_id": "1", "name": "parity",
                                                                               "artifact_location": "mlflow-artifacts:/1",
                                                                               "lifecycle_stage": "active", "tags": []}}),
    ("opik", "POST", "api/v1/private/auth"): (200, None),
    # Databricks checks the experiment through its MLflow API, like MLflow
    ("databricks", "GET", "api/2.0/mlflow/experiments/get"): (200, {"experiment": {"experiment_id": "1", "name": "/Users/parity/parity",
                                                                                   "artifact_location": "dbfs:/databricks/mlflow-tracking/1",
                                                                                   "lifecycle_stage": "active", "tags": []}}),
    # Weave checks the key and the project with one GraphQL query (viewer, project)
    ("weave", "POST", "graphql"): (200, {"data": {"viewer": {"id": "VXNlcjpwYXJpdHk="},
                                                 "project": {"id": "UHJvamVjdDpwYXJpdHk=", "name": "parity", "entityName": "parity",
                                                             "readOnly": False}}}),
    # then counts the project's calls on the trace server
    ("weave", "POST", "calls/query_stats"): (200, {"count": 0}),
    # LangSmith checks a key by listing one project (GET /sessions?limit=1)
    ("langsmith", "GET", "sessions"): (200, [{"id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a99", "name": "parity",
                                             "tenant_id": "5f0e6d3a-8b51-4c47-9a2e-2f1d0c7b6a98", "start_time": "2026-12-01T00:00:00"}]),
}


async def provider(request: Request):
    name, rest = request.path_params["provider"], request.path_params.get("rest", "")
    entry = await keep(request, name, rest)
    if name == "telemetry-slow":
        # a telemetry endpoint that answers after SLOW_SECONDS (flow zz-telemetry: TELEMETRY_TIMEOUT_SECONDS)
        import asyncio

        await asyncio.sleep(SLOW_SECONDS)
    status, body = ANSWERS.get((name, request.method, rest), (200, {}))
    if (name, rest) == ("weave", "call/start") and isinstance(entry.get("body"), dict):
        # Weave answers a started call with its id and trace id (the client goes on with the call's end)
        start = entry["body"].get("start") or {}
        body = {"id": start.get("id"), "trace_id": start.get("trace_id")}
    if body is None:
        return Response(status_code=status)
    if "protobuf" in request.headers.get("content-type", ""):
        return Response(status_code=status, media_type="application/x-protobuf")
    return JSONResponse(body, status_code=status)


async def listing(request: Request):
    with LOCK:
        return JSONResponse(list(CALLS))


async def reset(request: Request):
    with LOCK:
        CALLS.clear()
    return JSONResponse({"result": "reset"})


METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
ROUTES = [
    Route("/__traces__", listing, methods=["GET"]),
    Route("/__traces__/reset", reset, methods=["POST"]),
    Route("/trace/{provider}/{rest:path}", provider, methods=METHODS),
    Route("/trace/{provider}", provider, methods=METHODS),
]


GRPC_KEEP = ("authorization", "space_id", "api_key", "arize-space-id", "arize-interface", "authentication", "x-trace-token",
             "token", "service-name")


def start_grpc(port: int = 4317):
    """OTLP over gRPC: every Export call is kept with its metadata (credentials and routing headers)."""
    from concurrent import futures

    import grpc
    from google.protobuf.json_format import MessageToDict
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc

    class Collector(trace_service_pb2_grpc.TraceServiceServicer):
        def Export(self, request, context):  # noqa: N802 - gRPC method name
            metadata = {k: v for k, v in context.invocation_metadata() if k.lower() in GRPC_KEEP}
            with LOCK:
                CALLS.append({"provider": "grpc", "method": "Export", "path": "/opentelemetry.proto.collector.trace.v1.TraceService/Export",
                              "query": [], "headers": dict(sorted(metadata.items())),
                              "body": {"otlp": MessageToDict(request, preserving_proto_field_name=True)}})
            return trace_service_pb2.ExportTraceServiceResponse()

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    trace_service_pb2_grpc.add_TraceServiceServicer_to_server(Collector(), server)
    server.add_insecure_port(f"0.0.0.0:{port}")
    server.start()
    return server
