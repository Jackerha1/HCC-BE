"""Log record fields the log format refers to."""

import logging


class TraceIdFilter(logging.Filter):
    """Adds `trace_id` (empty until request tracing exists) so LOG_FORMAT can always use it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "trace_id"):
            record.trace_id = ""
        return True
