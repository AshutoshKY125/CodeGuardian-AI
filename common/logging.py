"""Structured JSON logging (Phase 14, monitoring spec 7.4): one JSON object per line on stdout.

Every line carries, without the caller passing anything:
    ts (UTC), level, service, event, logger, trace_id, span_id, scan_id
`service` is the cloud role name (set by setup_logging / setup_telemetry); `trace_id` comes from the
current OpenTelemetry span, so a log line joins its trace in Kibana (logs -> APM trace). `scan_id`
travels in a ContextVar through async code (set by the graph and by A2A skill execution).

Optional fields from the spec go in `extra={"ctx": {...}}`, most easily through `log_event()`:
    log_event(log, "tool.call", tool="read_file", status="ok", duration_ms=42)
Allowed: agent, step, tool, duration_ms, tokens_in, tokens_out, error_code, status, ... (scalars).
Keys that look like code, prompts or secrets are dropped and every string is masked (spec 7.12).

Collected from container stdout by Filebeat and parsed by Logstash into Elasticsearch (monitoring/elk/;
the v1.1 Grafana version used Alloy and Loki).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

scan_id_var: ContextVar[str | None] = ContextVar("scan_id", default=None)
_service = os.environ.get("OTEL_SERVICE_NAME", "codeguardian")

# Mask obvious secrets before anything is written to logs.
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|token)(\s*[=:]\s*)(['\"]?)([^\s'\"]{4})[^\s'\"]*"),
    re.compile(r"\b(ghp_|github_pat_|sk-)([A-Za-z0-9_]{4})[A-Za-z0-9_]+"),
]
# Field names whose values would be code, prompts or secrets (shared with telemetry attributes).
FORBIDDEN_KEY = re.compile(
    r"prompt|completion|snippet|evidence|secret|password"
    r"|^(code|source|source_code|content|text|body)$|(^|_)key$",
    re.IGNORECASE,
)
_MAX_FIELD = 300
REQUIRED = ("ts", "level", "service", "event", "trace_id")


def mask_secrets(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(r"\1\2\3\4****", text)
    return _SECRET_PATTERNS[1].sub(r"\1\2****", text)


def set_service(name: str) -> None:
    global _service
    _service = name


def _trace_ids() -> tuple[str | None, str | None]:
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
    except Exception:  # telemetry must never break logging
        return None, None
    if not ctx.is_valid:
        return None, None
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")


def clean_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Scalars only, masked and truncated; content-like keys dropped."""
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if v is None or FORBIDDEN_KEY.search(k):
            continue
        if isinstance(v, bool | int | float):
            out[k] = v
        elif isinstance(v, str):
            out[k] = mask_secrets(v)[:_MAX_FIELD]
    return out


class ContextFilter(logging.Filter):
    """Adds service, trace_id, span_id and scan_id to every record (attach to the handler)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = _service
        record.trace_id, record.span_id = _trace_ids()
        if not getattr(record, "scan_id", None):
            record.scan_id = scan_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "service"):  # formatter used without the filter (tests, ad hoc)
            ContextFilter().filter(record)
        ts = datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds")
        payload: dict[str, Any] = {
            "ts": ts.replace("+00:00", "Z"),
            "level": record.levelname,
            "service": record.service,
            "event": mask_secrets(record.getMessage()),
            "logger": record.name,
            "trace_id": record.trace_id,
            "span_id": record.span_id,
            "scan_id": record.scan_id,
        }
        payload.update(clean_fields(getattr(record, "ctx", None) or {}))
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            payload["exception"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


# uvicorn/httpx loggers: route through our JSON handler; drop noisy per-request lines.
_ROUTED = ("uvicorn", "uvicorn.error", "uvicorn.access", "mcp", "httpx")


class _DropProbes(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not ("/health" in msg or "/ready" in msg)


class _DropBenignDisconnects(logging.Filter):
    """The MCP SDK logs ERROR "Error in standalone SSE writer" (anyio ClosedResourceError) every time a
    client closes its session normally - i.e. after every tool call. Found in Phase 16: 550 such lines
    in 3 hours buried real errors and would trip the error-log alert. Real MCP failures still surface
    through tool.call logs, spans and cg_errors_total on the calling side."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        return not (
            record.name.startswith("mcp.server.streamable_http")
            and exc is not None
            and type(exc).__name__ == "ClosedResourceError"
        )


def setup_logging(level: str = "INFO", service: str | None = None) -> None:
    if service:
        set_service(service)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(ContextFilter())
    handler.addFilter(_DropBenignDisconnects())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in _ROUTED:  # uvicorn installs its own plain-text handlers; replace them
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True
    logging.getLogger("uvicorn.access").addFilter(_DropProbes())
    logging.getLogger("httpx").setLevel("WARNING")  # one line per HTTP call is noise; traces have it
    logging.getLogger("azure").setLevel("WARNING")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: Any) -> None:
    """Log a named event with spec fields:  log_event(log, "step.completed", step="scan", duration_ms=12)"""
    logger.log(level, event, extra={"ctx": fields})
