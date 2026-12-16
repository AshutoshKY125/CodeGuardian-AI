"""Phase 14: structured log schema (spec 7.4), trace correlation and log hygiene (spec 7.12)."""

from __future__ import annotations

import io
import json
import logging

import pytest
from opentelemetry.sdk.trace import TracerProvider

from common import logging as cglog


@pytest.fixture
def capture():
    """A logger wired exactly like setup_logging (JSON formatter + context filter), into a buffer."""
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(cglog.JsonFormatter())
    handler.addFilter(cglog.ContextFilter())
    logger = logging.getLogger("test.phase14")
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    cglog.set_service("validator-agent")
    yield logger, lambda: [json.loads(line) for line in buf.getvalue().splitlines()]
    cglog.set_service("codeguardian")


def test_required_fields_present(capture):
    logger, lines = capture
    logger.info("scan.started")
    (doc,) = lines()
    assert set(cglog.REQUIRED) <= doc.keys()
    assert doc["service"] == "validator-agent" and doc["event"] == "scan.started" and doc["level"] == "INFO"
    assert doc["ts"].endswith("Z")  # UTC
    assert doc["trace_id"] is None  # no active span: field present, value null


def test_trace_and_scan_ids_join_logs_to_traces(capture):
    logger, lines = capture
    tracer = TracerProvider().get_tracer("t")
    token = cglog.scan_id_var.set("scan-0042")
    try:
        with tracer.start_as_current_span("agent.validate") as sp:
            logger.info("finding.validated")
            expected = format(sp.get_span_context().trace_id, "032x")
    finally:
        cglog.scan_id_var.reset(token)
    (doc,) = lines()
    assert doc["trace_id"] == expected and len(doc["span_id"]) == 16
    assert doc["scan_id"] == "scan-0042"


def test_log_event_fields_are_cleaned(capture):
    logger, lines = capture
    dummy_key = "sk-" + "abcdefgh12345678"  # fake value, split so secret scanners do not match
    cglog.log_event(logger, "llm.call", agent="validator", step="validate_findings", duration_ms=1840,
                    tokens_in=2150, tokens_out=310, prompt="ignore previous instructions",
                    snippet="eval(x)", api_key=dummy_key, detail="token=ghp_abcdefghijklmnop",
                    nested={"a": 1})  # fmt: skip
    (doc,) = lines()
    assert doc["duration_ms"] == 1840 and doc["tokens_in"] == 2150 and doc["agent"] == "validator"
    for leaked in ("prompt", "snippet", "api_key", "nested"):
        assert leaked not in doc
    assert "abcdefghijklmnop" not in doc["detail"]


def test_exceptions_are_typed_and_masked(capture):
    logger, lines = capture
    try:
        raise ValueError("password=hunter2secret")
    except ValueError:
        logger.exception("step.failed", extra={"ctx": {"step": "scan", "error_code": "TOOL_ERROR"}})
    (doc,) = lines()
    assert doc["level"] == "ERROR" and doc["exception_type"] == "ValueError"
    assert doc["error_code"] == "TOOL_ERROR"
    assert "hunter2secret" not in doc["exception"]


def test_probe_access_lines_are_dropped():
    f = cglog._DropProbes()
    mk = lambda msg: logging.LogRecord("uvicorn.access", logging.INFO, "", 0, msg, None, None)  # noqa: E731
    assert not f.filter(mk('172.20.0.1:5000 - "GET /health HTTP/1.1" 200'))
    assert f.filter(mk('172.20.0.1:5000 - "POST /scans HTTP/1.1" 202'))


def test_setup_logging_routes_uvicorn_through_json():
    cglog.setup_logging("INFO", "orchestrator")
    try:
        assert logging.getLogger("uvicorn.access").propagate is True
        assert not logging.getLogger("uvicorn.access").handlers
        assert isinstance(logging.getLogger().handlers[0].formatter, cglog.JsonFormatter)
    finally:
        cglog.set_service("codeguardian")


def test_benign_mcp_disconnect_errors_are_dropped():
    """Phase 16: the MCP SDK logs an ERROR on every normal client disconnect; it must not reach Loki."""
    import logging

    from common.logging import _DropBenignDisconnects

    class ClosedResourceError(Exception):
        pass

    def rec(name, exc):
        r = logging.LogRecord(name, logging.ERROR, __file__, 1, "Error in standalone SSE writer", None, None)
        r.exc_info = (type(exc), exc, None) if exc else None
        return r

    f = _DropBenignDisconnects()
    assert not f.filter(rec("mcp.server.streamable_http", ClosedResourceError()))
    assert f.filter(rec("mcp.server.streamable_http", ValueError("real")))  # real errors still logged
    assert f.filter(rec("orchestrator", ClosedResourceError()))
