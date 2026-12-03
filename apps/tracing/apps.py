from django.apps import AppConfig


class TracingConfig(AppConfig):
    name = "apps.tracing"
    label = "tracing"

    def ready(self):
        # the backend's own OpenTelemetry export, before the web handler loads its middleware (ENABLE_OTEL)
        from . import otel

        otel.setup()
