"""The backend's own OpenTelemetry export (ENABLE_OTEL) [Hợp đồng: what Dify 1.20.0 sends to an OTLP collector, probed
with its export pointed at the fake HTTP server, flow zz].

- Resource: service.name (APPLICATION_NAME), service.version ("dify-<version>-<commit>"), deployment.environment.name
  ("<DEPLOY_ENV>-COMMUNITY"), custom.deployment.git_commit, process.pid, host.name, host.id, host.arch, os.type,
  os.description, os.version.
- Traces: a SERVER span per request named "<METHOD> /<route>" (http.route, and dify.tenant_id with gen_ai.user.id when
  a console account made it), CLIENT spans of the database, Redis and Celery; sampled at OTEL_SAMPLING_RATE (the
  caller's decision first), exported in batches (OTEL_MAX_QUEUE_SIZE, OTEL_BATCH_EXPORT_SCHEDULE_DELAY,
  OTEL_MAX_EXPORT_BATCH_SIZE, OTEL_BATCH_EXPORT_TIMEOUT).
- Metrics every OTEL_METRIC_EXPORT_INTERVAL ms: the web server's http.server.active_requests and http.server.duration,
  Celery's task runtime, and http.server.response.count (scope http_metrics) by status code, status class, route and
  method.
- OTLP over HTTP (OTLP_BASE_ENDPOINT + /v1/traces and /v1/metrics, or OTLP_TRACE_ENDPOINT / OTLP_METRIC_ENDPOINT) or
  gRPC (OTEL_EXPORTER_OTLP_PROTOCOL=grpc, the base endpoint); OTLP_API_KEY goes as a bearer token. OTEL_EXPORTER_TYPE
  "console" prints instead of exporting.
"""

import os
import platform
import socket

from django.conf import settings

_started = False
_response_count = None


def resource():
    from opentelemetry.sdk.resources import Resource

    host = socket.gethostname()
    return Resource({
        "service.name": settings.APPLICATION_NAME,
        "service.version": f"dify-{settings.APP_VERSION}-{settings.COMMIT_SHA}",
        "process.pid": os.getpid(),
        "deployment.environment.name": f"{settings.DEPLOY_ENV}-COMMUNITY",
        "host.name": host,
        "host.arch": platform.machine(),
        "custom.deployment.git_commit": settings.COMMIT_SHA,
        "host.id": host,
        "os.type": platform.system().lower(),
        "os.description": platform.platform(),
        "os.version": platform.version(),
    })


def _headers() -> dict:
    return {"authorization": f"Bearer {settings.OTLP_API_KEY}"} if settings.OTLP_API_KEY else {}


def _endpoint(kind: str) -> str:
    own = settings.OTLP_TRACE_ENDPOINT if kind == "traces" else settings.OTLP_METRIC_ENDPOINT
    return own or f"{settings.OTLP_BASE_ENDPOINT.rstrip('/')}/v1/{kind}"


def exporters():
    """(span exporter, metric exporter) for the configured type and protocol."""
    if settings.OTEL_EXPORTER_TYPE == "console":
        from opentelemetry.sdk.metrics.export import ConsoleMetricExporter
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter

        return ConsoleSpanExporter(), ConsoleMetricExporter()
    if settings.OTEL_EXPORTER_OTLP_PROTOCOL == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        base = settings.OTLP_BASE_ENDPOINT
        headers = tuple(_headers().items()) or None
        return OTLPSpanExporter(endpoint=base, insecure=True, headers=headers), \
            OTLPMetricExporter(endpoint=base, insecure=True, headers=headers)
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(endpoint=_endpoint("traces"), headers=_headers()), \
        OTLPMetricExporter(endpoint=_endpoint("metrics"), headers=_headers())


def _route(request) -> str | None:
    """The matched route; none for a path no route serves (the catch-all answering 404: zz, "GET /console/api/khong-co")."""
    match = getattr(request, "resolver_match", None)
    route = getattr(match, "route", None)
    if not route or match is None or getattr(match.func, "__name__", "") == "unknown_route":
        return None
    return "/" + route.lstrip("^").rstrip("$")


def _request_hook(span, request):
    return None


def _response_hook(span, request, response):
    method, route = request.method, _route(request)
    if span is not None and span.is_recording():
        # named by the route, or by the path when no route matched (Dify: "GET /console/api/khong-co" for a 404)
        span.update_name(f"{method} {route or request.path}")
        if route:
            span.set_attribute("http.route", route)
        else:  # the instrumentation named the catch-all route; a path no route serves has none (zz)
            try:
                del span._attributes["http.route"]  # the span is still open: its attributes can change
            except (AttributeError, KeyError, TypeError):
                pass
        console = getattr(request, "console", None)
        if console is not None:
            span.set_attribute("dify.tenant_id", str(console.tenant.id))
            span.set_attribute("gen_ai.user.id", str(console.account.id))
    if _response_count is not None:
        status = response.status_code
        attrs = {"status_code": str(status), "status_class": f"{status // 100}xx", "http.request.method": method}
        if route:
            attrs["http.route"] = route
        _response_count.add(1, attrs)


def setup():
    """Start the export once per process (the API and each worker)."""
    global _started, _response_count
    if _started or not settings.ENABLE_OTEL:
        return
    _started = True
    from opentelemetry import metrics, trace
    from opentelemetry.instrumentation.celery import CeleryInstrumentor
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
    from opentelemetry.instrumentation.redis import RedisInstrumentor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBasedTraceIdRatio

    span_exporter, metric_exporter = exporters()
    tracer_provider = TracerProvider(resource=resource(), sampler=ParentBasedTraceIdRatio(settings.OTEL_SAMPLING_RATE))
    tracer_provider.add_span_processor(BatchSpanProcessor(
        span_exporter, max_queue_size=settings.OTEL_MAX_QUEUE_SIZE, schedule_delay_millis=settings.OTEL_BATCH_EXPORT_SCHEDULE_DELAY,
        max_export_batch_size=settings.OTEL_MAX_EXPORT_BATCH_SIZE, export_timeout_millis=settings.OTEL_BATCH_EXPORT_TIMEOUT))
    trace.set_tracer_provider(tracer_provider)
    reader = PeriodicExportingMetricReader(metric_exporter, export_interval_millis=settings.OTEL_METRIC_EXPORT_INTERVAL,
                                           export_timeout_millis=settings.OTEL_METRIC_EXPORT_TIMEOUT)
    metrics.set_meter_provider(MeterProvider(resource=resource(), metric_readers=[reader]))
    _response_count = metrics.get_meter("http_metrics").create_counter(
        "http.server.response.count", unit="{response}",
        description="Total number of HTTP responses by status code, method and target")
    DjangoInstrumentor().instrument(request_hook=_request_hook, response_hook=_response_hook)
    PsycopgInstrumentor().instrument(enable_commenter=False)
    RedisInstrumentor().instrument()
    CeleryInstrumentor().instrument()
