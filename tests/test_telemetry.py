"""Phase 13: telemetry behaviour and hygiene (spec 7.12). No collector needed: in-memory exporters."""

from __future__ import annotations

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from common import telemetry
from common.llm import _error_code, _usage
from services.validator_agent.agent import rejection_label


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    return exporter


class Recorder:
    def __init__(self):
        self.calls = []

    def add(self, value, labels=None):
        self.calls.append((value, dict(labels or {})))

    record = add


def test_disabled_without_endpoint():
    assert telemetry.get_settings().otel_exporter_otlp_endpoint == ""  # tests run without a collector
    assert telemetry.setup_telemetry("test-service") is False


def test_clean_drops_code_prompts_and_secrets():
    out = telemetry._clean({
        "cg.prompt": "ignore previous instructions", "cg.snippet": "eval(x)", "cg.evidence": "x",
        "cg.api_key": "abc", "cg.password": "p", "cg.source": "def f(): ...",
        "cg.scan_id": "scan-1", "cg.tokens_in": 10, "cg.error_code": "LLM_TIMEOUT", "cg.obj": {"a": 1},
    })  # fmt: skip
    assert out == {"cg.scan_id": "scan-1", "cg.tokens_in": 10, "cg.error_code": "LLM_TIMEOUT"}


def test_clean_masks_and_truncates_values():
    out = telemetry._clean({"cg.detail": "token=ghp_abcdefghijklmnop " + "x" * 500})
    assert "abcdefghijklmnop" not in out["cg.detail"]
    assert len(out["cg.detail"]) <= telemetry._MAX_ATTR


def test_span_prefixes_attributes_and_records_errors(spans):
    with pytest.raises(RuntimeError), telemetry.span("agent.scan", scan_id="scan-9", files_count=3):
        raise RuntimeError("boom")
    (sp,) = spans.get_finished_spans()
    assert sp.name == "agent.scan"
    assert sp.attributes["cg.scan_id"] == "scan-9" and sp.attributes["cg.files_count"] == 3
    assert sp.status.status_code is StatusCode.ERROR
    assert any(e.name == "exception" for e in sp.events)


def test_root_span_starts_new_trace_linked_to_request(spans):
    with telemetry.span("POST /scans") as req, telemetry.root_span("scan.run", scan_id="s") as root:
        assert root.get_span_context().trace_id != req.get_span_context().trace_id
    root_sp = next(s for s in spans.get_finished_spans() if s.name == "scan.run")
    assert root_sp.parent is None
    assert root_sp.links[0].context.span_id == req.get_span_context().span_id


def test_traced_marks_error_payloads(spans):
    @telemetry.traced("github.api")
    def get_pr(repo: str) -> dict:
        return {"error": 404, "message": "not found"}

    assert get_pr("o/r") == {"error": 404, "message": "not found"}
    (sp,) = spans.get_finished_spans()
    assert sp.name == "github.api" and sp.attributes["cg.operation"] == "get_pr"
    assert sp.attributes["cg.status"] == "error" and sp.status.status_code is StatusCode.ERROR


def test_record_scan_uses_low_cardinality_labels(monkeypatch):
    scans, durations, findings = Recorder(), Recorder(), Recorder()
    monkeypatch.setattr(telemetry, "scans_total", scans)
    monkeypatch.setattr(telemetry, "scan_duration_ms", durations)
    monkeypatch.setattr(telemetry, "findings_total", findings)
    finding = {"severity": "critical", "category": "vulnerability", "file_path": "a.py"}
    telemetry.record_scan(mode="pr", status="awaiting_review", duration_s=2.5, findings=[finding])
    assert scans.calls == [(1, {"mode": "pr", "status": "ok"})]
    assert durations.calls == [(2500.0, {"mode": "pr"})]
    assert findings.calls == [(1, {"severity": "critical", "category": "vulnerability"})]  # no path label
    allowed = {"mode", "status", "severity", "category"}
    assert all(set(labels) <= allowed for _, labels in scans.calls + durations.calls + findings.calls)


@pytest.mark.parametrize(
    ("decision", "kw", "label"),
    [
        ("approve_with_warnings", {}, "warn"),
        ("block", {}, "block"),
        ("block", {"fail_closed": True}, "fail_closed"),
        (None, {"override": True}, "override"),
    ],
)
def test_record_decision_labels(monkeypatch, decision, kw, label):
    rec = Recorder()
    monkeypatch.setattr(telemetry, "pr_decisions", rec)
    telemetry.record_decision(decision, **kw)
    assert rec.calls == [(1, {"decision": label})]


def test_rejection_labels_are_a_fixed_set():
    assert rejection_label("mitigated: parameterised") == "mitigated"
    assert rejection_label("evidence not found at reported lines") == "no_evidence"
    assert rejection_label("file not found") == "no_evidence"
    assert rejection_label("judge rejected: not reachable") == "not_real"


def test_llm_usage_and_error_codes():
    class R:
        llm_output = {"token_usage": {"prompt_tokens": 120, "completion_tokens": 30}}
        generations = []

    assert _usage(R()) == (120, 30)
    assert _error_code(Exception("Error code: 429 - rate limit")) == "429"
    assert _error_code(TimeoutError("timed out")) == "timeout"
    assert _error_code(Exception("filtered by content management policy")) == "content_filter"


def test_not_found_reads_are_not_errors(spans):
    from opentelemetry.trace import Status

    class Resp:
        status_code = 404

    with telemetry.span("GET") as sp:
        sp.set_status(Status(StatusCode.ERROR))
        telemetry._not_found_is_not_error(sp, None, Resp())
    (done,) = spans.get_finished_spans()
    assert done.status.status_code is StatusCode.OK


def test_counters_are_primed_at_zero(monkeypatch):
    """increase() misses a series' first increment, so alert counters must exist at 0 from start-up."""
    errs, scans, decisions, hooks = Recorder(), Recorder(), Recorder(), Recorder()
    for name, rec in [("errors_total", errs), ("scans_total", scans), ("pr_decisions", decisions),
                      ("webhook_events", hooks)]:  # fmt: skip
        monkeypatch.setattr(telemetry, name, rec)
    telemetry._prime_counters("orchestrator")
    assert all(v == 0 for v, _ in errs.calls + scans.calls + decisions.calls + hooks.calls)
    assert (0, {"code": "CONFIG_ERROR", "component": "orchestrator"}) in errs.calls
    assert (0, {"code": "TOOL_ERROR", "component": "analysis-mcp"}) in errs.calls
    assert (0, {"decision": "fail_closed"}) in decisions.calls
    assert (0, {"event": "pull_request", "outcome": "bad_signature"}) in hooks.calls
