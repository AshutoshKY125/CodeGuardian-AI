"""OpenTelemetry for every CodeGuardian service (Phase 13, monitoring spec section 7).

    services --OTLP/HTTP--> OTel Collector --> Elastic APM Server --> Elasticsearch --> Kibana
    (v1.1 used Tempo + Prometheus + Grafana; only the collector's exporter changed.)

Call `setup_telemetry(service_name, app)` once at start-up (A2A services do it in build_a2a_app, MCP
servers in run_mcp_server, the orchestrator at import). It is a no-op unless
OTEL_EXPORTER_OTLP_ENDPOINT is set, so unit tests and scripts emit nothing.

- service.name = the cloud role name shown in Kibana APM (orchestrator, scanner-agent, repo-mcp, ...).
- Auto-instrumented: incoming FastAPI/ASGI requests, outgoing httpx (A2A, MCP, Azure OpenAI, GitHub)
  and requests (Azure SDKs). httpx injects W3C `traceparent`, so one scan = one trace across services.
- Custom spans (spec 7.5) through `span()` / `root_span()`; custom metrics (spec 7.3) are the module
  level instruments below. Names use dots (cg.scans.total), as stored in Elasticsearch (metrics-apm.*).
- Noise control: no per-message ASGI send/receive spans; the A2A SDK's internal spans are off
  (OTEL_INSTRUMENTATION_A2A_SDK_ENABLED=false, read at import time, so it is set in Compose).
- Sampling: 100% here (OTEL_TRACES_SAMPLER_ARG=1.0); production would use ~10% parent-based.
- Hygiene (spec 7.12): attributes pass through `_clean()`. Only scalars, masked, truncated, never keys
  that look like code, prompts or secrets. Metric labels must come from small fixed sets: never
  scan ids, paths or user names (those go on spans and logs).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import metrics, trace
from opentelemetry.trace import Link, Span

from common.config import get_settings
from common.logging import FORBIDDEN_KEY, get_logger, mask_secrets, set_service

log = get_logger("telemetry")
_enabled = False
_service = "codeguardian"
SAMPLE_RATIO = float(os.environ.get("OTEL_TRACES_SAMPLER_ARG", "1.0"))
# Histogram buckets in milliseconds: tool calls take ms, LLM calls seconds, scans minutes.
MS_BUCKETS = (50, 100, 250, 500, 1000, 2500, 5000, 10_000, 20_000, 30_000, 60_000, 90_000, 120_000,
              180_000, 300_000, 600_000)  # fmt: skip

# Proxy tracer/meter: valid before setup (no-op) and real after it, so modules can import them freely.
tracer = trace.get_tracer("codeguardian")
meter = metrics.get_meter("codeguardian")
_c, _h = meter.create_counter, meter.create_histogram

# ---------------------------------------------------------------- metric catalogue (spec 7.3)
scans_total = _c("cg.scans.total", description="Scans by mode, status (ok|failed|timeout|incomplete)")
scan_duration_ms = _h("cg.scan.duration_ms", description="End-to-end scan latency")
step_duration_ms = _h("cg.step.duration_ms", description="Duration per agent step")
findings_total = _c("cg.findings.total", description="Validated findings by severity, category")
validator_rejected = _c("cg.validator.rejected", description="Candidates rejected by reason")
report_validation = _c("cg.report.validation", description="Report checks (approved|defects)")
pr_decisions = _c("cg.pr.decisions", description="approve|warn|block|override|fail_closed")
pr_time_to_decision_ms = _h("cg.pr.time_to_decision_ms", description="PR wait time")
llm_tokens = _c("cg.llm.tokens", description="Tokens by deployment, kind, agent")
llm_latency_ms = _h("cg.llm.latency_ms", description="Model response time")
llm_errors = _c("cg.llm.errors", description="LLM errors by code (429|timeout|content_filter)")
tool_calls = _c("cg.tool.calls", description="MCP tool calls by tool and status")
tool_duration_ms = _h("cg.tool.duration_ms", description="MCP tool call duration")
retries_total = _c("cg.retries.total", description="Retries by component and error code")
rag_latency_ms = _h("cg.rag.latency_ms", description="Retrieval latency")
rag_empty = _c("cg.rag.empty", description="Retrievals that returned nothing")
webhook_events = _c("cg.webhook.events", description="accepted|bad_signature|ignored|duplicate")
feedback_total = _c("cg.feedback.total", description="Developer feedback by type")
errors_total = _c("cg.errors.total", description="Classified errors by code and component (spec 7.9)")
scan_tokens = _h("cg.scan.tokens", description="LLM tokens spent by one scan, all agents (Phase 18 budget)")
security_events = _c("cg.security.events", description="Security events by kind (prompt_injection)")


def service_name() -> str:
    return _service


def enabled() -> bool:
    return _enabled


def setup_telemetry(service: str, app: Any = None) -> bool:
    """Configure tracing + metrics export for this process. Safe to call more than once."""
    global _enabled, _service
    _service = service
    set_service(service)  # log lines carry the same service name as spans
    endpoint = get_settings().otel_exporter_otlp_endpoint.rstrip("/")
    if not _enabled and endpoint:
        try:
            _configure(service, endpoint)
            _enabled = True
            log.info("telemetry on: service=%s endpoint=%s", service, endpoint)
        except Exception as exc:  # telemetry must never break the service
            log.warning("telemetry disabled: %s", exc)
    if _enabled:
        _prime_counters(service)
    if _enabled and app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(
            app, excluded_urls="health,ready", exclude_spans=["receive", "send"]
        )
    return _enabled


init_telemetry = setup_telemetry  # backwards-compatible name


def _prime_counters(service: str) -> None:
    """Start alert-relevant counters at 0 for their known label sets. Rate functions (in v1.1 Prometheus'
    increase()/rate()) cannot see the FIRST increment of a series that did not exist before, so without this
    the first-ever error of a kind would never show on a dashboard or fire an alert (found in the
    Phase 15 drill: a first CONFIG_ERROR was invisible to increase(cg_errors_total[15m]))."""
    from common.errors import ErrorCode

    for code in ErrorCode:
        errors_total.add(0, {"code": str(code), "component": service})
    for server in ("repo-mcp", "analysis-mcp", "github-mcp"):  # MCP failures are counted per server
        for code in (ErrorCode.TOOL_ERROR, ErrorCode.TOOL_TIMEOUT):
            errors_total.add(0, {"code": str(code), "component": server})
    if service == "orchestrator":
        for mode in ("full", "pr"):
            for status in ("ok", "failed", "timeout", "incomplete"):
                scans_total.add(0, {"mode": mode, "status": status})
        for decision in ("approve", "warn", "block", "override", "fail_closed"):
            pr_decisions.add(0, {"decision": decision})
        for event in ("pull_request", "ping", "other"):
            for outcome in ("accepted", "bad_signature", "ignored", "duplicate"):
                webhook_events.add(0, {"event": event, "outcome": outcome})
        for result in ("approved", "defects"):  # Phase 16: a first rebuild was invisible on the dashboard
            report_validation.add(0, {"result": result})
        for kind in ("false_positive", "accepted_risk", "fixed"):
            feedback_total.add(0, {"type": kind})
    if service in ("scanner-agent", "validator-agent", "report-agent", "report-validator-agent"):
        security_events.add(0, {"kind": "prompt_injection"})  # Phase 18: first attempt must alert
    if service == "validator-agent":
        for reason in ("not_real", "no_evidence", "mitigated"):
            validator_rejected.add(0, {"reason": reason})


def _configure(service: str, endpoint: str) -> None:
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.requests import RequestsInstrumentor
    from opentelemetry.sdk.metrics import Histogram, MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    os.environ.setdefault("OTEL_PYTHON_EXCLUDED_URLS", "health,ready")
    resource = Resource.create({
        "service.name": service, "service.namespace": "codeguardian",
        "deployment.environment": get_settings().deploy_env,
    })  # fmt: skip
    tp = TracerProvider(resource=resource, sampler=ParentBased(TraceIdRatioBased(SAMPLE_RATIO)))
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")))
    trace.set_tracer_provider(tp)
    view = View(instrument_type=Histogram, instrument_name="cg.*",
                aggregation=ExplicitBucketHistogramAggregation(MS_BUCKETS))  # fmt: skip
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics"))
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader], views=[view]))
    HTTPXClientInstrumentor().instrument()  # A2A, MCP, Azure OpenAI, GitHub: spans + traceparent
    RequestsInstrumentor().instrument(
        response_hook=_not_found_is_not_error
    )  # Azure SDKs (Cosmos, Search, Blob)


def _not_found_is_not_error(sp: Span, _request: Any, response: Any) -> None:
    """A 404 from a point read ("is this finding already known?") is a normal miss, not a failure:
    keep it out of error rates and alerts. The SDK ignores resets to UNSET, so the lookup is marked OK
    (the call worked; the item is absent). http.status_code=404 stays on the span."""
    from opentelemetry.trace import Status, StatusCode

    if getattr(response, "status_code", None) == 404:
        sp.set_status(Status(StatusCode.OK))


# ---------------------------------------------------------------- spans
_FORBIDDEN_KEY = FORBIDDEN_KEY  # same deny-list as log fields (common/logging.py)
_MAX_ATTR = 200


def _clean(attrs: dict[str, Any]) -> dict[str, Any]:
    """Telemetry hygiene: scalars only, masked and truncated; refuse keys that suggest code or secrets."""
    out: dict[str, Any] = {}
    for k, v in attrs.items():
        if v is None or _FORBIDDEN_KEY.search(k.rsplit(".", 1)[-1]):
            continue
        if isinstance(v, bool | int | float):
            out[k] = v
        elif isinstance(v, str):
            out[k] = mask_secrets(v)[:_MAX_ATTR]
    return out


def set_attrs(target: Span | None = None, **attrs: Any) -> None:
    """Add attributes to the given span (default: the current span). Keys are prefixed with cg."""
    sp = target or trace.get_current_span()
    sp.set_attributes(_clean({k if "." in k else f"cg.{k}": v for k, v in attrs.items()}))


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Span]:
    """Child span of the current one. Exceptions are recorded and mark the span as error."""
    with tracer.start_as_current_span(name) as sp:
        set_attrs(sp, **attrs)
        yield sp


@contextmanager
def root_span(name: str, **attrs: Any) -> Iterator[Span]:
    """Start a NEW trace (one per scan / PR run), linked to whatever request was current."""
    current = trace.get_current_span().get_span_context()
    links = [Link(current)] if current.is_valid else []
    with tracer.start_as_current_span(name, context=otel_context.Context(), links=links) as sp:
        set_attrs(sp, **attrs)
        yield sp


@contextmanager
def timed(histogram, **labels: str) -> Iterator[None]:
    """Record the block's duration in ms on a histogram (labels: small fixed sets only)."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        histogram.record((time.perf_counter() - t0) * 1000, labels)


def trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


# ---------------------------------------------------------------- business metrics helpers
DECISION_LABEL = {"approve": "approve", "approve_with_warnings": "warn", "warn": "warn", "block": "block"}


def record_scan(*, mode: str, status: str, duration_s: float, findings: list[dict] | None = None) -> None:
    """Called once per finished run (orchestrator _save_run)."""
    # ok | failed | timeout (spec 7.3) plus "incomplete": finished, but some analysers/LLM reviews failed
    outcome = status if status in ("timeout", "failed", "incomplete") else "ok"
    scans_total.add(1, {"mode": mode, "status": outcome})
    scan_duration_ms.record(duration_s * 1000, {"mode": mode})
    for f in findings or []:
        findings_total.add(1, {"severity": str(f.get("severity")), "category": str(f.get("category"))})


def record_decision(decision: str | None, *, override: bool = False, fail_closed: bool = False) -> None:
    label = "override" if override else "fail_closed" if fail_closed else DECISION_LABEL.get(str(decision))
    if label:
        pr_decisions.add(1, {"decision": label})


def traced(span_name: str, **static: Any):
    """Decorator: run a (sync or async) function inside a span; `operation` = function name.
    A dict result with an "error" key marks the span status as error (MCP tools return errors as data)."""
    import functools
    import inspect

    from opentelemetry.trace import StatusCode

    def mark(sp: Span, result: Any) -> Any:
        err = isinstance(result, dict) and "error" in result
        set_attrs(sp, status="error" if err else "ok", http_status=result.get("error") if err else None)
        if err:
            sp.set_status(StatusCode.ERROR)
        return result

    def deco(fn):
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def aw(*a, **kw):
                with span(span_name, operation=fn.__name__, **static) as sp:
                    return mark(sp, await fn(*a, **kw))

            return aw

        @functools.wraps(fn)
        def w(*a, **kw):
            with span(span_name, operation=fn.__name__, **static) as sp:
                return mark(sp, fn(*a, **kw))

        return w

    return deco


def run_mcp_server(mcp: Any, service: str) -> None:
    """Serve a FastMCP server over streamable HTTP with tracing (replaces mcp.run(...)).
    The ASGI middleware continues the caller's trace from the incoming `traceparent` header."""
    import uvicorn

    from common.logging import setup_logging

    setup_logging(get_settings().log_level, service)
    setup_telemetry(service)
    app = mcp.streamable_http_app()
    if _enabled:
        from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

        app = OpenTelemetryMiddleware(app, excluded_urls="health,ready", exclude_spans=["receive", "send"])
    uvicorn.run(app, host=mcp.settings.host, port=mcp.settings.port, log_config=None)  # keep JSON logging


def record_error(exc: BaseException | None, component: str, code: Any = None) -> str:
    """Classify an error (spec 7.9), count it in cg.errors.total{code,component}, tag the current span.
    Returns the code string so callers can log it and put it in error messages."""
    from common.errors import classify

    code = str(code or (classify(exc) if exc is not None else "INTERNAL_ERROR"))
    errors_total.add(1, {"code": code, "component": component})
    sp = trace.get_current_span()
    set_attrs(sp, error_code=code)
    if exc is not None:
        sp.record_exception(exc)
    from opentelemetry.trace import StatusCode

    sp.set_status(StatusCode.ERROR)
    return code
