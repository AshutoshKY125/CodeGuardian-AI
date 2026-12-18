# ruff: noqa: E501  (test data reads best one per line)
"""Alert receiver (monitoring/alert_sink/sink.py): ElastAlert2 and Grafana payloads, Slack forwarding."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_elastalert_flat_payload_becomes_an_alert_with_a_kibana_link(monkeypatch):
    """ElastAlert2 posts one flat alert; unresolved template fields ("" / "None") are dropped."""
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    monkeypatch.setenv("KIBANA_PUBLIC_URL", "https://host:8443")
    alert = sink.from_elastalert({
        "source": "elastalert", "status": "firing", "alertname": "Service down", "severity": "sev1",
        "summary": "analysis-mcp is not answering /health", "runbook_url": "monitoring/runbook.md#service-down",
        "dashboard": "cg-platform", "service": "analysis-mcp", "code": "None",
    })  # fmt: skip
    item = sink.summarise(alert)
    assert item["alertname"] == "Service down" and item["service"] == "analysis-mcp" and "code" not in item
    assert item["panel_url"] == "https://host:8443/app/dashboards#/view/cg-platform"
    assert item["runbook"].endswith("#service-down") and item["status"] == "firing"


def test_alert_sink_keeps_labels_but_not_whole_payload():
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    item = sink.summarise({
        "status": "firing", "startsAt": "2026-12-16T00:00:00Z",
        "labels": {"alertname": "Service down", "severity": "sev1", "service": "analysis-mcp", "other": "x"},
        "annotations": {"summary": "analysis-mcp is not answering /health",
                        "runbook_url": "monitoring/runbook.md#service-down"},
    })  # fmt: skip
    assert item["alertname"] == "Service down" and item["service"] == "analysis-mcp"
    assert "other" not in item and item["runbook"].endswith("#service-down")


# ------------------------------------------------------------------ Slack forwarding (alert-sink)
SLACK_ALERT = {
    "status": "firing", "startsAt": "2026-12-17T10:00:00Z", "panelURL": "https://grafana.example:8443/d/x?viewPanel=3",
    "labels": {"alertname": "Service down", "severity": "sev1", "service": "analysis-mcp"},
    "annotations": {"summary": "analysis-mcp is not answering /health",
                    "runbook_url": "monitoring/runbook.md#service-down"},
}  # fmt: skip


def test_slack_only_accepts_slack_webhook_urls(monkeypatch):
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    cases = [("https://hooks.slack.com/services/T/B/x", True), ("http://hooks.slack.com/services/x", False),
             ("https://evil.example/hooks.slack.com/", False), ("", False)]  # fmt: skip
    for url, ok in cases:
        monkeypatch.setenv("SLACK_WEBHOOK_URL", url)
        assert (sink.slack_url() is not None) is ok, url


def test_slack_severity_filter(monkeypatch):
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    monkeypatch.setenv("SLACK_MIN_SEVERITY", "sev2")
    assert sink.wants_slack({"severity": "sev1"}) and sink.wants_slack({"severity": "sev2"})
    assert not sink.wants_slack({"severity": "sev3"})


def test_slack_message_has_state_links_and_runbook(monkeypatch):
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    monkeypatch.setenv("RUNBOOK_BASE_URL", "https://github.com/o/r/blob/main")
    msg = sink.slack_message(sink.summarise(SLACK_ALERT))
    text = json.dumps(msg)
    assert "FIRING" in text and "sev1" in text and "Service down" in text and "analysis-mcp" in text
    urls = [e["url"] for b in msg["blocks"] if b["type"] == "actions" for e in b["elements"]]
    assert urls == ["https://grafana.example:8443/d/x?viewPanel=3",
                    "https://github.com/o/r/blob/main/monitoring/runbook.md#service-down"]  # fmt: skip
    resolved = sink.slack_message(sink.summarise(SLACK_ALERT | {"status": "resolved"}))
    assert "RESOLVED" in json.dumps(resolved)


def test_slack_post_round_trip_and_failure_never_logs_the_url(capsys):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    sink = _load("sink", "monitoring/alert_sink/sink.py")
    got = []

    class FakeSlack(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200 if self.path == "/ok" else 400)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), FakeSlack)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        item = sink.summarise(SLACK_ALERT)
        assert sink.post_to_slack(item, base + "/ok") is True
        assert got and got[0]["blocks"][0]["type"] == "header"
        assert sink.post_to_slack(item, base + "/secret-token-path", attempts=1) is False  # 400: no retry
    finally:
        srv.shutdown()
    out = capsys.readouterr().out
    assert "alert.slack_sent" in out and "alert.slack_failed" in out
    assert "secret-token-path" not in out and "127.0.0.1" not in out


def test_alert_request_is_not_held_up_by_slack(monkeypatch):
    sink = _load("sink", "monitoring/alert_sink/sink.py")
    calls = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/x")
    monkeypatch.setattr(sink, "post_to_slack", lambda item, url: calls.append(item["alertname"]))
    sink.forward([sink.summarise(SLACK_ALERT)])
    import time

    for _ in range(50):
        if calls:
            break
        time.sleep(0.02)
    assert calls == ["Service down"]
