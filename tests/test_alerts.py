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
    for r in RULES:
        ann = r["annotations"]
        ids = {str(p["id"]) for p in dashboards[ann["__dashboardUid__"]]["panels"]}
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
