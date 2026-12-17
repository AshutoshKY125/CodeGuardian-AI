"""Phase 17: alert rules, contact point, runbook and alert sink (spec 7.7, 7.11)."""

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return mod


ba = _load("build_alerts", "monitoring/grafana/build_alerts.py")
CFG = ba.build()
RULES = CFG["groups"][0]["rules"]
SPEC_7_7 = [
    "High failure rate", "Scan duration degraded", "Scans failing", "Container instability", "Service down",
    "LLM throttling", "Token budget exceeded", "Webhook anomaly", "Gate fail-closed spike", "Exception spike",
    "Cost budget",
]  # fmt: skip


def test_generated_file_is_current():
    assert ba.OUT.read_text(encoding="utf-8") == ba.render(), "run python monitoring/grafana/build_alerts.py"


def test_all_spec_alerts_exist_with_unique_uids():
    titles = [r["title"] for r in RULES]
    assert set(SPEC_7_7) <= set(titles)
    assert len({r["uid"] for r in RULES}) == len(RULES)


def test_every_rule_has_severity_summary_runbook_and_fails_safe():
    runbook = (ROOT / "monitoring/runbook.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", runbook, re.M)
    anchors = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in headings}
    for r in RULES:
        assert r["labels"]["severity"] in {"sev1", "sev2", "sev3"}
        assert r["annotations"]["summary"]
        assert r["annotations"]["runbook_url"].split("#")[1] in anchors, r["title"]
        assert r["execErrState"] == "Error"  # a broken query must be visible, never silently OK
        refs = {d["refId"] for d in r["data"]}
        assert r["condition"] in refs
        math = next(d["model"]["expression"] for d in r["data"] if d["refId"] == r["condition"])
        assert set(re.findall(r"\$([A-Z])", math)) <= refs


def test_alerts_link_to_existing_dashboard_panels():
    bd = _load("build_dashboards", "monitoring/grafana/build_dashboards.py")
    dashboards = {n.removesuffix(".json"): json.loads(s) for n, s in bd.build().items()}
    upstream = ROOT / "monitoring/grafana/dashboards/node-exporter-full.json"  # grafana.com 1860
    dashboards["node-exporter-full"] = json.loads(upstream.read_text(encoding="utf-8"))
    for r in RULES:
        ann = r["annotations"]
        panels = dashboards[ann["__dashboardUid__"]]["panels"]
        ids = {str(p["id"]) for p in panels + [c for p in panels for c in p.get("panels", [])]}
        assert ann["__panelId__"] in ids


def test_contact_point_and_policy():
    (cp,) = CFG["contactPoints"]
    assert cp["receivers"][0]["settings"]["url"] == "http://alert-sink:8080/alerts"
    assert CFG["policies"][0]["receiver"] == cp["name"]
    assert CFG["policies"][0]["group_wait"] == "10s"  # detection within minutes (SLO: <= 5 min)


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


def test_slo_recording_rules_are_well_formed():
    import yaml

    doc = yaml.safe_load((ROOT / "monitoring/prometheus/rules/slo.rules.yml").read_text(encoding="utf-8"))
    names = [r["record"] for g in doc["groups"] for r in g["rules"]]
    assert all(re.fullmatch(r"cg:sli_[a-z_]+:ratio_\d+d", n) for n in names)
    assert len(names) == 4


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


def test_grafana_request_is_not_held_up_by_slack(monkeypatch):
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
