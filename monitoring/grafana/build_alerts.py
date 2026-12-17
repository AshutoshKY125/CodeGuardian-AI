# ruff: noqa: E501  (rule definitions read best one per line)
"""Phase 17: build CodeGuardian's Grafana-managed alerting (spec 7.7) as provisioning code.

Writes monitoring/grafana/provisioning/alerting/codeguardian.yaml (JSON is valid YAML) with:
  - one contact point, the local `alert-sink` webhook (monitoring/alert_sink/sink.py);
  - the notification policy (group by alert, 10 s group wait so drills are detected quickly);
  - the alert rules: the 11 of spec 7.7, "Critical error code" for the codes spec 7.9 marks "alert: yes", and
    "Prompt-injection attempt" (Phase 18 security event), and host disk/memory (node-exporter).

Each rule has a severity label (sev1..sev3), a summary, a runbook link (monitoring/runbook.md) and a link to
the dashboard panel that explains it. Provisioned rules cannot be edited in the Grafana UI: change this file.

    python monitoring/grafana/build_alerts.py            # write the provisioning file
    python monitoring/grafana/build_alerts.py --check    # exit 1 if it is out of date (tests)
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

OUT = Path(__file__).parent / "provisioning" / "alerting" / "codeguardian.yaml"
RUNBOOK = "monitoring/runbook.md"
FOLDER = "CodeGuardian"
CONTACT = "codeguardian-webhook"

# Budgets the token and cost alerts compare against (spec 7.7 "token budget", "cost budget").
DAILY_TOKEN_BUDGET = 2_000_000  # ~180 scans a day at the measured ~11 k tokens per scan
MONTHLY_LLM_BUDGET_USD = 20  # same default as BUDGET_AMOUNT in infra/bootstrap_daily.sh
PRICE_IN, PRICE_OUT = 2, 8  # USD per 1M tokens (gpt-4.1 list price), as on the LLM dashboard
SCAN_P95_TARGET_MS = 300_000  # PR gate target: under 5 minutes

SERVER = 'span_kind="SPAN_KIND_SERVER"'
EXC = '{container=~".+"} |= "exception_type" | json | exception_type != ""'


@dataclass
class Rule:
    uid: str
    title: str
    severity: str  # sev1 (page now) .. sev3 (next working day)
    summary: str
    anchor: str  # runbook section
    queries: dict[str, tuple[str, str, int]]  # refId -> (datasource uid, expr, seconds of history)
    condition: str = ""  # math expression over reduced refIds; default "$A > 0"
    for_: str = "0s"
    dashboard: tuple[str, str] | None = None  # (dashboard uid, panel title)
    extra_labels: dict[str, str] = field(default_factory=dict)


RULES = [
    Rule("cg-high-failure-rate", "High failure rate", "sev2",
         "{{ $labels.service }}: {{ humanizePercentage $values.A.Value }} of requests failing (threshold 5 % for 5 min)",
         "high-failure-rate",
         {"A": ("prometheus",
                f'(sum by (service) (rate(traces_spanmetrics_calls_total{{{SERVER}, status_code="STATUS_CODE_ERROR"}}[5m]))'
                f' / sum by (service) (rate(traces_spanmetrics_calls_total{{{SERVER}}}[5m])))'
                f' and on (service) sum by (service) (rate(traces_spanmetrics_calls_total{{{SERVER}}}[5m])) > 0.02', 600)},
         "$A > 0.05", "5m", ("cg-platform", "Failure rate per service")),
    Rule("cg-scan-duration-degraded", "Scan duration degraded", "sev3",
         "p95 scan duration over the last 15 min is {{ printf \"%.0f\" $values.A.Value }} ms (target 300000 ms = 5 min)",
         "scan-duration-degraded",
         {"A": ("prometheus", "histogram_quantile(0.95, sum by (le) (rate(cg_scan_duration_ms_bucket[15m])))", 900)},
         f"$A > {SCAN_P95_TARGET_MS}", "1m", ("cg-agents", "Scan duration p50 / p95")),
    Rule("cg-scans-failing", "Scans failing", "sev2",
         "{{ printf \"%.0f\" $values.A.Value }} scans failed or timed out in 30 min (threshold: more than 3)",
         "scans-failing",
         {"A": ("prometheus", 'sum(increase(cg_scans_total{status=~"failed|timeout"}[30m]))', 1800)},
         "$A > 3", "0s", ("cg-errors", "Failed and incomplete scans (open a line: TraceID link to Tempo)")),
    Rule("cg-container-instability", "Container instability", "sev1",
         "{{ $labels.service }}: more than 3 restarts in 15 min, or no ready replica",
         "container-instability",
         {"A": ("prometheus",
                'count by (service) ('
                '(max by (service) (label_replace(container_restarts, "service", "$1", "compose_service", "(.*)"))'
                ' - max by (service) (label_replace(container_restarts offset 15m, "service", "$1", "compose_service", "(.*)")) > 3)'
                ' or (max by (service) (probe_success{job="readiness"}) == 0))', 900)},
         "$A > 0", "2m", ("cg-platform", "Readiness (/ready)")),
    Rule("cg-service-down", "Service down", "sev1",
         "{{ $labels.service }} is not answering /health",
         "service-down",
         {"A": ("prometheus", 'count by (service) (probe_success{job="availability"} == 0)', 300)},
         "$A > 0", "1m", ("cg-platform", "Liveness (/health)")),
    Rule("cg-llm-throttling", "LLM throttling", "sev3",
         "{{ humanizePercentage $values.A.Value }} of model calls rate limited (429) over 10 min (threshold 10 %)",
         "llm-throttling",
         {"A": ("prometheus",
                '(sum(rate(cg_llm_errors{code="429"}[10m])) or vector(0))'
                ' / (sum(rate(cg_llm_latency_ms_count[10m])) + (sum(rate(cg_llm_errors[10m])) or vector(0)))', 600)},
         "$A > 0.1", "5m", ("cg-llm", "429 and timeout rate (share of model calls)")),
    Rule("cg-token-budget", "Token budget exceeded", "sev3",
         f"{{{{ printf \"%.0f\" $values.A.Value }}}} tokens in 24 h (budget {DAILY_TOKEN_BUDGET}); per-scan budget exceeded {{{{ printf \"%.0f\" $values.B.Value }}}} times in 1 h",
         "token-budget-exceeded",
         {"A": ("prometheus", "sum(increase(cg_llm_tokens[24h])) or vector(0)", 300),
          "B": ("prometheus", 'sum(increase(cg_errors_total{code="BUDGET_EXCEEDED"}[1h])) or vector(0)', 300)},
         f"$A > {DAILY_TOKEN_BUDGET} || $B > 0", "0s", ("cg-llm", "Tokens by agent and kind (selected range)")),
    Rule("cg-webhook-anomaly", "Webhook anomaly", "sev2",
         "{{ printf \"%.0f\" $values.A.Value }} webhooks with a bad signature in 10 min (threshold: more than 5)",
         "webhook-anomaly",
         {"A": ("prometheus", 'sum(increase(cg_webhook_events{outcome="bad_signature"}[10m]))', 600)},
         "$A > 5", "0s", ("cg-errors", "Webhook events by outcome"), {"security": "true"}),
    Rule("cg-fail-closed-spike", "Gate fail-closed spike", "sev2",
         "{{ printf \"%.0f\" $values.A.Value }} PR decisions failed closed in 30 min (threshold: more than 2)",
         "gate-fail-closed-spike",
         {"A": ("prometheus", 'sum(increase(cg_pr_decisions{decision="fail_closed"}[30m]))', 1800)},
         "$A > 2", "0s", ("cg-gate", "Decisions over time")),
    Rule("cg-exception-spike", "Exception spike", "sev3",
         "{{ printf \"%.0f\" $values.A.Value }} exceptions in 15 min, over 3x the 24 h baseline ({{ printf \"%.1f\" $values.B.Value }} per 15 min)",
         "exception-spike",
         {"A": ("loki", f"sum(count_over_time({EXC} [15m])) or vector(0)", 900),
          "B": ("loki", f"sum(count_over_time({EXC} [24h])) / 96 or vector(0)", 900)},
         "$A > 3 * $B && $A >= 5", "0s", ("cg-errors", "Top exceptions")),
    Rule("cg-cost-budget", "Cost budget", "sev3",
         f"Estimated LLM spend in 30 days is {{{{ humanizePercentage $values.A.Value }}}} of the {MONTHLY_LLM_BUDGET_USD} USD monthly budget (alerts at 80 %)",
         "cost-budget",
         {"A": ("prometheus",
                f'(sum(increase(cg_llm_tokens{{kind="prompt"}}[30d])) * {PRICE_IN} + sum(increase(cg_llm_tokens{{kind="completion"}}[30d])) * {PRICE_OUT})'
                f" / 1e6 / {MONTHLY_LLM_BUDGET_USD}", 300)},
         "$A >= 0.8", "0s", ("cg-llm", "Estimated cost per hour vs budget")),
    # Host health (node-exporter, dashboard 1860). Docker's data is on / (VM) or /var/lib (Docker Desktop).
    Rule("cg-host-disk", "Host disk almost full", "sev2",
         "{{ $labels.mountpoint }} has {{ humanizePercentage $values.A.Value }} free (threshold 15 %); Docker images, logs and traces live here",
         "host-disk-almost-full",
         {"A": ("prometheus", 'min by (mountpoint) (node_filesystem_avail_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"}'
                              ' / node_filesystem_size_bytes{job="node", fstype=~"ext4|xfs", mountpoint=~"/|/var/lib"})', 600)},
         "$A < 0.15", "5m", ("node-exporter-full", "Root FS Used")),
    Rule("cg-host-memory", "Host memory pressure", "sev3",
         "Only {{ humanizePercentage $values.A.Value }} of host memory available for 10 min (threshold 10 %)",
         "host-memory-pressure",
         {"A": ("prometheus", 'min(node_memory_MemAvailable_bytes{job="node"} / node_memory_MemTotal_bytes{job="node"})', 600)},
         "$A < 0.10", "10m", ("node-exporter-full", "RAM Used")),
    Rule("cg-prompt-injection", "Prompt-injection attempt", "sev2",
         "{{ printf \"%.0f\" $values.A.Value }} prompt-injection attempts in scanned code in 15 min (reported, not obeyed)",
         "prompt-injection-attempt",
         {"A": ("prometheus", 'sum(increase(cg_security_events{kind="prompt_injection"}[15m])) or vector(0)', 900)},
         "$A > 0", "0s", ("cg-errors", "Prompt-injection attempts"), {"security": "true"}),
    Rule("cg-critical-error-code", "Critical error code", "sev2",
         "{{ $labels.code }} in {{ $labels.component }}: {{ printf \"%.0f\" $values.A.Value }} in 10 min",
         "critical-error-code",
         {"A": ("prometheus",
                'sum by (code, component) (increase(cg_errors_total{code=~"CONFIG_ERROR|A2A_AUTH|A2A_UNREACHABLE|SCAN_TIMEOUT|BUDGET_EXCEEDED"}[10m]))', 600)},
         "$A > 0", "0s", ("cg-errors", "Errors by code and service")),
]  # fmt: skip


def panel_id(uid: str, title: str) -> int:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_dashboards", Path(__file__).parent / "build_dashboards.py"
    )
    bd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bd)
    built = bd.build()
    if f"{uid}.json" in built:
        d = json.loads(built[f"{uid}.json"])
    else:  # provisioned upstream dashboard (e.g. node-exporter-full = grafana.com 1860)
        d = json.loads((Path(__file__).parent / "dashboards" / f"{uid}.json").read_text(encoding="utf-8"))
    panels = d["panels"] + [c for p in d["panels"] for c in p.get("panels", [])]  # rows may nest panels
    return next(p["id"] for p in panels if p["title"] == title)


def _rule(r: Rule) -> dict:
    data: list[dict] = []
    for ref, (ds, expr, seconds) in r.queries.items():
        model = {"refId": ref, "expr": expr, "intervalMs": 1000, "maxDataPoints": 43200}
        model |= {"instant": True, "range": False} if ds == "prometheus" else {"queryType": "instant"}
        data.append({"refId": f"{ref}_raw", "relativeTimeRange": {"from": seconds, "to": 0}, "datasourceUid": ds,
                     "model": model | {"refId": f"{ref}_raw"}})  # fmt: skip
        # reduce to one number per series; a missing series (no data) stays missing, see noDataState
        data.append({"refId": ref, "datasourceUid": "__expr__", "relativeTimeRange": {"from": 0, "to": 0},
                     "model": {"refId": ref, "type": "reduce", "expression": f"{ref}_raw", "reducer": "last",
                               "settings": {"mode": "dropNN"}}})  # fmt: skip
    data.append({"refId": "FIRE", "datasourceUid": "__expr__", "relativeTimeRange": {"from": 0, "to": 0},
                 "model": {"refId": "FIRE", "type": "math", "expression": r.condition}})  # fmt: skip
    rule = {
        "uid": r.uid, "title": r.title, "condition": "FIRE", "data": data, "for": r.for_,
        "noDataState": "OK",  # no data = nothing happened (counters are primed, probes always report)
        "execErrState": "Error",  # a broken query is itself visible (state Error), never silently OK
        "labels": {"severity": r.severity, "team": "codeguardian"} | r.extra_labels,
        "annotations": {"summary": r.summary, "runbook_url": f"{RUNBOOK}#{r.anchor}"},
        "isPaused": False,
    }  # fmt: skip
    if r.dashboard:  # Grafana needs both: the alert then links to the panel that explains it
        rule["annotations"] |= {
            "__dashboardUid__": r.dashboard[0],
            "__panelId__": str(panel_id(*r.dashboard)),
        }
    return rule


def build() -> dict:
    return {
        "apiVersion": 1,
        "contactPoints": [{
            "orgId": 1, "name": CONTACT,
            "receivers": [{"uid": "cg-alert-sink", "type": "webhook", "disableResolveMessage": False,
                           "settings": {"url": "http://alert-sink:8080/alerts", "httpMethod": "POST"}}],
        }],
        "policies": [{
            "orgId": 1, "receiver": CONTACT, "group_by": ["grafana_folder", "alertname"],
            "group_wait": "10s", "group_interval": "1m", "repeat_interval": "4h",
        }],
        "groups": [{"orgId": 1, "name": "codeguardian", "folder": FOLDER, "interval": "1m",
                    "rules": [_rule(r) for r in RULES]}],
    }  # fmt: skip


def render() -> str:
    head = "# Generated by monitoring/grafana/build_alerts.py (Phase 17). Do not edit: change the script and re-run.\n"
    return head + json.dumps(build(), indent=2) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        if not ok:
            print("out of date - run python monitoring/grafana/build_alerts.py")
        return 0 if ok else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print("wrote", OUT, f"({len(RULES)} rules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
