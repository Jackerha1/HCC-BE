"""OTLP building blocks: export requests as protobuf, sent over HTTP or gRPC."""

from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
from opentelemetry.proto.common.v1 import common_pb2
from opentelemetry.proto.resource.v1 import resource_pb2


def value(v) -> common_pb2.AnyValue:
    if isinstance(v, dict):
        return common_pb2.AnyValue(kvlist_value=common_pb2.KeyValueList(values=attributes(v)))
    if isinstance(v, list):
        return common_pb2.AnyValue(array_value=common_pb2.ArrayValue(values=[value(x) for x in v]))
    if isinstance(v, bool):
        return common_pb2.AnyValue(bool_value=v)
    if isinstance(v, int):
        return common_pb2.AnyValue(int_value=v)
    if isinstance(v, float):
        return common_pb2.AnyValue(double_value=v)
    return common_pb2.AnyValue(string_value="" if v is None else str(v))


def attributes(items: dict) -> list:
    return [common_pb2.KeyValue(key=k, value=value(v)) for k, v in items.items()]


def empty_request(resource: dict | None, raw: bool = False):
    """An export request without spans: one resource of the given attributes, or nothing at all."""
    request = trace_service_pb2.ExportTraceServiceRequest()
    if resource is not None:
        spans = request.resource_spans.add()
        spans.resource.CopyFrom(resource_pb2.Resource(attributes=attributes(resource)))
    return request if raw else request.SerializeToString()


def _target(endpoint: str) -> tuple[str, bool]:
    secure = endpoint.startswith("https://")
    host = endpoint.split("://", 1)[-1].rstrip("/")
    return host, secure


def grpc_export(endpoint: str, request, metadata: list) -> bool:
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2_grpc

    host, secure = _target(endpoint)
    channel = grpc.secure_channel(host, grpc.ssl_channel_credentials()) if secure else grpc.insecure_channel(host)
    try:
        trace_service_pb2_grpc.TraceServiceStub(channel).Export(request, metadata=metadata, timeout=10)
        return True
    except grpc.RpcError:
        return False
    finally:
        channel.close()


def request(resource: dict | None, spans: list, scope: bool = True, flags: bool = True):
    """An export request of spans (dicts: name, trace_id, span_id, parent_span_id, start, end (ns), attributes, error).

    `resource` None sends none (MLflow); `flags` marks each span sampled (W3C trace flags 1), as an OpenTelemetry SDK
    exporter does (zs: every OTLP provider but MLflow)."""
    from opentelemetry.proto.trace.v1 import trace_pb2

    req = trace_service_pb2.ExportTraceServiceRequest()
    rs = req.resource_spans.add()
    if resource is not None:
        rs.resource.CopyFrom(resource_pb2.Resource(attributes=attributes(resource)))
    ss = rs.scope_spans.add()
    if scope:
        ss.scope.name, ss.scope.version = "dify", "1"
    for item in spans:
        span = ss.spans.add()
        span.trace_id, span.span_id = item["trace_id"], item["span_id"]
        if item.get("parent_span_id"):
            span.parent_span_id = item["parent_span_id"]
        span.name = item["name"]
        if flags:
            span.flags = 1
        if item.get("kind", True):
            span.kind = trace_pb2.Span.SPAN_KIND_INTERNAL
        span.start_time_unix_nano, span.end_time_unix_nano = item["start"], item["end"]
        span.attributes.extend(attributes(item["attributes"]))
        span.status.code = trace_pb2.Status.STATUS_CODE_ERROR if item.get("error") else trace_pb2.Status.STATUS_CODE_OK
        if item.get("error"):
            span.status.message = str(item["error"])
    return req
