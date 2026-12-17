"""Phase 16: the provisioned dashboards are generated, consistent and complete (spec 7.6)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "build_dashboards", ROOT / "monitoring/grafana/build_dashboards.py"
)
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)

BUILT = {name: json.loads(s) for name, s in bd.build().items()}
HEADER = ["Scan failure rate", "p95 scan duration", "PR block rate", "Tokens per scan"]


def test_committed_json_matches_the_generator():
    for name, s in bd.build().items():
        assert (bd.OUT / name).read_text() == s, (
            f"{name} is stale: run python monitoring/grafana/build_dashboards.py"
        )


def test_six_dashboards_with_unique_uids_and_panel_ids():
    assert sorted(d["uid"] for d in BUILT.values()) == [
        "cg-agents",
        "cg-errors",
        "cg-gate",
        "cg-llm",
        "cg-platform",
        "cg-slo",
    ]
    for d in BUILT.values():
        ids = [p["id"] for p in d["panels"]]
        assert len(ids) == len(set(ids))
        assert all(p["gridPos"]["x"] + p["gridPos"]["w"] <= 24 for p in d["panels"])


def test_every_dashboard_starts_with_the_same_health_tiles():
    tiles = [[p for p in d["panels"] if p["type"] == "stat"][:4] for d in BUILT.values()]
    for t in tiles:
        assert [p["title"] for p in t] == HEADER
        assert t == tiles[0]  # same queries, colours and thresholds everywhere


def test_every_dashboard_has_a_time_range_and_a_filter():
    for d in BUILT.values():
        visible = {v["name"] for v in d["templating"]["list"] if v.get("hide", 0) != 2}
        assert d["time"]["from"].startswith("now-")
        assert visible & {"service", "repository"}, d["uid"]


def test_spec_panels_are_present():
    titles = {d["uid"]: " | ".join(p["title"] for p in d["panels"]).lower() for d in BUILT.values()}
    required = {
        "cg-platform": ["replicas", "restarts", "cpu", "memory", "request rate", "failure rate", "liveness",
                        "status codes", "application map"],
        "cg-agents": ["scans per hour", "p50 / p95", "slowest steps", "tool-call success", "retries",
                      "timeouts", "rejection rate", "rebuilds"],
        "cg-llm": ["tokens", "cost per scan", "budget", "latency", "429", "rag"],
        "cg-gate": ["prs scanned", "decisions", "overrides with reason", "time to decision", "severity",
                    "category", "new vs fixed", "false-positive", "top vulnerable files"],
        "cg-errors": ["errors by code", "top exceptions", "failed and incomplete scans", "error logs",
                      "webhook signature", "scan id"],
    }  # fmt: skip
    for uid, words in required.items():
        missing = [w for w in words if w not in titles[uid]]
        assert not missing, f"{uid} lacks {missing}"


def test_metric_queries_never_group_by_high_cardinality_labels():
    for d in BUILT.values():
        for p in d["panels"]:
            for t in p.get("targets", []):
                if t.get("datasource", {}).get("type") == "prometheus":
                    assert "scan_id" not in t["expr"] and "trace_id" not in t["expr"]
