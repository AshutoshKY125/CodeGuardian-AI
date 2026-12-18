# ruff: noqa: E501  (rule definitions read best one per line)
"""ELK stack: build the ElastAlert2 rules (spec 7.7 + taxonomy + security + host) as code.

Writes one YAML file per rule into rules/ (ElastAlert2 reads every *.yaml there). Each rule queries
Elasticsearch and, on a match, POSTs a small JSON alert to alert-sink, which logs it, keeps it for the
drills (GET /alerts) and forwards it to Slack. Same 15 alerts and runbook anchors as the Grafana version.

    python monitoring/elk/elastalert/build_rules.py           # write rules/*.yaml
    python monitoring/elk/elastalert/build_rules.py --check   # exit 1 if out of date (tests)

Why ElastAlert2: Kibana's own rules are free, but its Slack and webhook connectors need a paid (Gold)
licence. ElastAlert2 is Apache-2.0 and keeps the rules in git.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent / "rules"
LOGS, TRACES, HEARTBEAT, METRICBEAT = "logs-codeguardian-*", "traces-apm*", "heartbeat-*", "metricbeat-*"
SINK = "http://alert-sink:8080/alerts"
RUNBOOK = "monitoring/runbook.md"
DAILY_TOKEN_BUDGET = 2_000_000
MONTHLY_LLM_BUDGET_USD = 20


def rule(uid, title, severity, summary, anchor, dashboard, index, rtype, query, realert=30, **extra) -> dict:
    payload = {
        "source": "elastalert", "status": "firing", "alertname": title, "severity": severity,
        "summary": summary, "runbook_url": f"{RUNBOOK}#{anchor}", "dashboard": dashboard,
    }  # fmt: skip
    for k in ("service", "code"):
        if k in extra:
            payload[k] = extra.pop(k)
    r = {
        "name": title if uid == anchor else f"{title} ({uid})",
        "type": rtype,
        "index": index,
        "filter": [{"query": {"query_string": {"query": query}}}],
        "realert": {"minutes": realert},
        "alert": ["post2"],
        "http_post2_url": SINK,
        "http_post2_payload": payload,
        "http_post2_timeout": 10,
    }
    r.update(extra)
    return {"uid": uid, "severity": severity, "anchor": anchor, "rule": r}


RULES = [
    rule("high-failure-rate", "High failure rate", "sev2", "{{service.name}}: more than 5 % of requests failing (5 min)",
         "high-failure-rate", "cg-platform", TRACES, "percentage_match", "processor.event:transaction",
         match_bucket_filter=[{"term": {"event.outcome": "failure"}}], max_percentage=5, min_denominator=20,
         query_key="service.name", buffer_time={"minutes": 5}, service="{{service.name}}"),
    rule("scan-duration-degraded", "Scan duration degraded", "sev3", "p95 scan duration over the last 15 min is above 5 minutes",
         "scan-duration-degraded", "cg-agents", LOGS, "metric_aggregation", 'event.action:"scan.completed"',
         metric_agg_key="cg.duration_ms", metric_agg_type="percentiles", percentile_range=95, max_threshold=300000,
         buffer_time={"minutes": 15}),
    rule("scans-failing", "Scans failing", "sev2", "More than 3 scans failed or timed out in 30 minutes",
         "scans-failing", "cg-errors", LOGS, "frequency", 'event.action:"scan.failed"', num_events=4, timeframe={"minutes": 30}),
    rule("container-instability", "Container instability", "sev1", "{{monitor.name}}: no ready replica (readiness failing)",
         "container-instability", "cg-platform", HEARTBEAT, "frequency", 'monitor.status:down AND tags:readiness',
         num_events=2, timeframe={"minutes": 3}, query_key="monitor.name", service="{{monitor.name}}"),
    rule("service-down", "Service down", "sev1", "{{monitor.name}} is not answering /health",
         "service-down", "cg-platform", HEARTBEAT, "frequency", 'monitor.status:down AND tags:liveness',
         num_events=5, timeframe={"minutes": 1}, query_key="monitor.name", realert=10, service="{{monitor.name}}"),
    rule("llm-throttling", "LLM throttling", "sev3", "Azure OpenAI is rate limiting model calls (429) - 10+ in 10 minutes",
         "llm-throttling", "cg-llm", LOGS, "frequency", 'cg.error_code:"LLM_RATE_LIMIT"', num_events=10, timeframe={"minutes": 10}),
    rule("token-budget-daily", "Token budget exceeded", "sev3", f"More than {DAILY_TOKEN_BUDGET:,} LLM tokens in 24 hours",
         "token-budget-exceeded", "cg-llm", LOGS, "metric_aggregation", 'event.action:"scan.completed"',
         metric_agg_key="cg.tokens_used", metric_agg_type="sum", max_threshold=DAILY_TOKEN_BUDGET, buffer_time={"hours": 24}, realert=240),
    rule("token-budget-scan", "Token budget exceeded", "sev3", "A scan hit its per-scan token budget (BUDGET_EXCEEDED)",
         "token-budget-exceeded", "cg-llm", LOGS, "frequency", 'cg.error_code:"BUDGET_EXCEEDED"', num_events=1, timeframe={"hours": 1}),
    rule("webhook-anomaly", "Webhook anomaly", "sev2", "More than 5 webhooks with a bad signature in 10 minutes",
         "webhook-anomaly", "cg-errors", LOGS, "frequency", 'event.action:"webhook.rejected"', num_events=6, timeframe={"minutes": 10}),
    rule("fail-closed-spike", "Gate fail-closed spike", "sev2", "More than 2 PR decisions failed closed in 30 minutes",
         "gate-fail-closed-spike", "cg-gate", LOGS, "frequency",
         'cg.mode:"pr" AND (event.action:"scan.failed" OR (event.action:"scan.completed" AND cg.complete:false))',
         num_events=3, timeframe={"minutes": 30}),
    rule("exception-spike", "Exception spike", "sev3", "Exceptions in the last 15 min are more than 3x the previous 15 min",
         "exception-spike", "cg-errors", LOGS, "spike", "cg.exception_type:*", spike_height=3, spike_type="up",
         timeframe={"minutes": 15}, threshold_cur=5),
    rule("cost-budget", "Cost budget", "sev3", f"Estimated LLM spend in 30 days reached 80 % of the {MONTHLY_LLM_BUDGET_USD} USD monthly budget",
         "cost-budget", "cg-llm", LOGS, "metric_aggregation", 'event.action:"llm.call"', metric_agg_key="cg.cost_usd",
         metric_agg_type="sum", max_threshold=MONTHLY_LLM_BUDGET_USD * 0.8, buffer_time={"days": 30}, realert=1440),
    rule("critical-error-code", "Critical error code", "sev2", "{{cg.error_code}} in {{service.name}}",
         "critical-error-code", "cg-errors", LOGS, "frequency",
         'cg.error_code:("CONFIG_ERROR" OR "A2A_AUTH" OR "A2A_UNREACHABLE" OR "SCAN_TIMEOUT" OR "BUDGET_EXCEEDED")',
         num_events=1, timeframe={"minutes": 10}, query_key="cg.error_code", code="{{cg.error_code}}", service="{{service.name}}"),
    rule("prompt-injection", "Prompt-injection attempt", "sev2", "Prompt-injection attempt in scanned code: {{cg.pattern}} at {{cg.file_path}}:{{cg.line}} (reported, not obeyed)",
         "prompt-injection-attempt", "cg-errors", LOGS, "frequency", 'event.action:"security.prompt_injection"',
         num_events=1, timeframe={"minutes": 15}),
    # Data disks = ext4/xfs filesystems of 10 GB or more: mount-point names differ between the VM and Docker Desktop.
    rule("host-disk", "Host disk almost full", "sev2", "A data disk ({{system.filesystem.mount_point}}) is more than 85 % full",
         "host-disk-almost-full", "cg-host", METRICBEAT, "metric_aggregation",
         "metricset.name:filesystem AND system.filesystem.type:(ext4 OR xfs) AND system.filesystem.total>=10000000000", metric_agg_key="system.filesystem.used.pct",
         metric_agg_type="max", max_threshold=0.85, buffer_time={"minutes": 5}, query_key="system.filesystem.mount_point"),
    rule("host-memory", "Host memory pressure", "sev3", "More than 90 % of host memory used for 10 minutes",
         "host-memory-pressure", "cg-host", METRICBEAT, "metric_aggregation", "metricset.name:memory",
         metric_agg_key="system.memory.actual.used.pct", metric_agg_type="min", max_threshold=0.90, buffer_time={"minutes": 10}),
]  # fmt: skip


def render() -> dict[str, str]:
    head = "# Generated by monitoring/elk/elastalert/build_rules.py. Do not edit: change the script and re-run.\n"
    return {
        f"{r['uid']}.yaml": head + json.dumps(r["rule"], indent=2) + "\n" for r in RULES
    }  # JSON is valid YAML


def main() -> int:
    files = render()
    if "--check" in sys.argv:
        current = {p.name: p.read_text(encoding="utf-8") for p in OUT.glob("*.yaml")}
        ok = current == files
        if not ok:
            print("out of date - run python monitoring/elk/elastalert/build_rules.py")
        return 0 if ok else 1
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.yaml"):
        if old.name not in files:
            old.unlink()
    for name, text in files.items():
        (OUT / name).write_text(text, encoding="utf-8", newline="\n")
    print(
        f"wrote {len(files)} rules ({len({r['rule']['http_post2_payload']['alertname'] for r in RULES})} alerts) to {OUT}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
