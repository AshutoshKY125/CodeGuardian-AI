# ruff: noqa: E501  (test data reads best one per line)
"""ELK stack: alert rules (ElastAlert2) and Kibana dashboards are generated, complete and consistent."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rules = _load("build_rules", "monitoring/elk/elastalert/build_rules.py")
kb = _load("build_kibana", "monitoring/elk/kibana/build_dashboards.py")
OBJECTS = [json.loads(line) for line in kb.render().splitlines()]
SPEC_7_7 = {"High failure rate", "Scan duration degraded", "Scans failing", "Container instability", "Service down",
            "LLM throttling", "Token budget exceeded", "Webhook anomaly", "Gate fail-closed spike", "Exception spike",
            "Cost budget"}  # fmt: skip


# ------------------------------------------------------------------ ElastAlert2 rules
def test_rule_files_are_current():
    current = {p.name: p.read_text(encoding="utf-8") for p in rules.OUT.glob("*.yaml")}
    assert current == rules.render(), "run python monitoring/elk/elastalert/build_rules.py"


def test_all_spec_alerts_plus_ours_exist_with_unique_rule_names():
    alertnames = {r["rule"]["http_post2_payload"]["alertname"] for r in rules.RULES}
    assert SPEC_7_7 <= alertnames and len(alertnames) == 15
    names = [r["rule"]["name"] for r in rules.RULES]
    assert len(names) == len(set(names))  # ElastAlert2 needs unique rule names


def test_every_rule_posts_to_alert_sink_with_severity_runbook_and_dashboard():
    runbook = (ROOT / "monitoring/runbook.md").read_text(encoding="utf-8")
    anchors = {
        re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-")
        for h in re.findall(r"^## (.+)$", runbook, re.M)
    }
    dashboards = {o["id"] for o in OBJECTS if o["type"] == "dashboard"}
    for r in rules.RULES:
        rule, payload = r["rule"], r["rule"]["http_post2_payload"]
        assert rule["alert"] == ["post2"] and rule["http_post2_url"] == "http://alert-sink:8080/alerts"
        assert payload["severity"] in {"sev1", "sev2", "sev3"} and payload["summary"]
        assert payload["runbook_url"].split("#")[1] in anchors, rule["name"]
        assert payload["dashboard"] in dashboards, rule["name"]
        assert rule["realert"]["minutes"] >= 10  # no alert storms
        yaml.safe_load(json.dumps(rule))  # valid YAML for ElastAlert2


# ------------------------------------------------------------------ Kibana saved objects
def test_kibana_file_is_current():
    assert kb.OUT.read_text(encoding="utf-8") == kb.render(), (
        "run python monitoring/elk/kibana/build_dashboards.py"
    )


def test_seven_dashboards_with_valid_references():
    ids = {o["id"] for o in OBJECTS}
    dashboards = [o for o in OBJECTS if o["type"] == "dashboard"]
    assert sorted(d["id"] for d in dashboards) == ["cg-agents", "cg-errors", "cg-gate", "cg-host", "cg-llm",
                                                   "cg-platform", "cg-slo"]  # fmt: skip
    for d in dashboards:
        assert all(r["id"] in ids for r in d["references"]), d["id"]
        panels = json.loads(d["attributes"]["panelsJSON"])
        assert all(p["gridData"]["x"] + p["gridData"]["w"] <= 48 for p in panels)


def test_same_health_tiles_on_the_five_service_dashboards():
    def tiles(did):
        d = next(o for o in OBJECTS if o["id"] == did)
        vis = [
            next(o for o in OBJECTS if o["id"] == r["id"])
            for r in d["references"]
            if r["type"] == "visualization"
        ]
        return [v["attributes"]["title"] for v in vis[1:5]]  # [0] is the navigation bar

    expected = ["Scan failure rate", "p95 scan duration", "PR block rate", "Tokens per scan"]
    for did in ("cg-platform", "cg-agents", "cg-llm", "cg-gate", "cg-errors"):
        assert tiles(did) == expected, did


def test_ratio_numerators_are_restricted_to_their_denominator():
    """Regression: an unrestricted numerator showed 'PR decisions within 5 min = 6400 %'."""
    for o in OBJECTS:
        if o["type"] != "visualization":
            continue
        for s in json.loads(o["attributes"]["visState"])["params"]["series"]:
            for m in s["metrics"]:
                if m["type"] == "filter_ratio" and m["denominator"]["query"] not in ("", "*"):
                    assert m["numerator"]["query"].startswith(f"({m['denominator']['query']})"), o[
                        "attributes"
                    ]["title"]


def test_metric_queries_never_split_by_high_cardinality_fields():
    for o in OBJECTS:
        if o["type"] == "visualization":
            for s in json.loads(o["attributes"]["visState"])["params"]["series"]:
                assert s.get("terms_field") not in {"cg.scan_id", "trace.id", "span.id"}, o["attributes"][
                    "title"
                ]
