# ruff: noqa: E501  (panel definitions read best one per line)
"""ELK stack: build the Kibana data views, saved searches and 7 dashboards as code (one NDJSON file).

    python monitoring/elk/kibana/build_dashboards.py          # writes codeguardian.ndjson
    python monitoring/elk/kibana/build_dashboards.py --check  # exit 1 if out of date (tests)

The kibana-setup service imports the file on every start (POST /api/saved_objects/_import?overwrite=true),
so dashboards are reviewed in git like code. Panels use TSVB (it computes ratios with filter_ratio and
percentiles, which classic charts cannot); log tables are saved searches. Every dashboard starts with the
same four health tiles with the same thresholds (spec 7.6 design tip), like the v1.1 Grafana version.

Data sources (data views):
  cg-logs      logs-codeguardian-*   structured JSON logs (Filebeat -> Logstash): the business events
  cg-traces    traces-apm*           OpenTelemetry spans via APM Server
  cg-heartbeat heartbeat-*           /health and /ready probes
  cg-metricbeat metricbeat-*         host + container metrics
  cg-alerts    elastalert_status     alerts fired by ElastAlert2
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent / "codeguardian.ndjson"
VERSION = "8.19.0"
LOGS, TRACES, HB, MB = "logs-codeguardian-*", "traces-apm*", "heartbeat-*", "metricbeat-*"
GREEN, AMBER, RED, BLUE = (
    "rgba(84,179,153,1)",
    "rgba(214,191,87,1)",
    "rgba(224,79,79,1)",
    "rgba(96,146,192,1)",
)
SCAN_EVENTS = 'event.action:("scan.completed" or "scan.failed")'
PR_SCANS = f'cg.mode:"pr" and {SCAN_EVENTS}'

OBJECTS: list[dict] = []
_n = 0


def _id(prefix: str) -> str:
    global _n
    _n += 1
    return f"{prefix}-{_n:03d}"


# ------------------------------------------------------------------ data views and searches
DATA_VIEWS = {
    "cg-logs": (LOGS, "CodeGuardian logs"),
    "cg-traces": (TRACES, "CodeGuardian traces (APM)"),
    "cg-heartbeat": (HB, "CodeGuardian uptime (Heartbeat)"),
    "cg-metricbeat": (MB, "CodeGuardian host and containers (Metricbeat)"),
    "cg-alerts": ("elastalert_status", "CodeGuardian alerts (ElastAlert2)"),
}
for vid, (pattern, name) in DATA_VIEWS.items():
    OBJECTS.append({"type": "index-pattern", "id": vid, "attributes": {
        "title": pattern, "name": name, "timeFieldName": "alert_time" if vid == "cg-alerts" else "@timestamp"},
        "references": []})  # fmt: skip


def search(title: str, query: str, columns: list[str], view: str = "cg-logs") -> str:
    sid = _id("cg-search")
    source = {"query": {"query": query, "language": "kuery"}, "filter": [],
              "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index"}  # fmt: skip
    OBJECTS.append({"type": "search", "id": sid, "attributes": {
        "title": title, "columns": columns, "sort": [["alert_time" if view == "cg-alerts" else "@timestamp", "desc"]],
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(source)}},
        "references": [{"name": "kibanaSavedObjectMeta.searchSourceJSON.index", "type": "index-pattern", "id": view}]})  # fmt: skip
    return sid


# ------------------------------------------------------------------ TSVB building blocks
def m(kind: str, **kw) -> dict:
    return {"id": _id("m"), "type": kind, **kw}


def count() -> dict:
    return m("count")


def pct(field: str, p: str = "95") -> dict:
    return m(
        "percentile", field=field, percentiles=[{"id": _id("p"), "value": p, "mode": "line", "shade": 0.2}]
    )


def ratio(num: str, den: str, agg: str = "count", field: str | None = None) -> dict:
    """filter_ratio = count(numerator) / count(denominator). The numerator is always restricted to the
    denominator, so the result stays within 0..1 (an unrestricted numerator gave 6400 % in the first build)."""
    extra = {"field": field} if field else {}
    if den.strip() not in ("", "*"):
        num = f"({den}) and ({num})"
    return m("filter_ratio", numerator={"query": num, "language": "kuery"},
             denominator={"query": den, "language": "kuery"}, metric_agg=agg, **extra)  # fmt: skip


def series(
    metrics: list[dict],
    label: str = "",
    query: str = "",
    split: str | None = None,
    fmt: str = "number",
    chart: str = "line",
    stacked: str = "none",
    color: str = "#6092C0",
    template: str = "{{value}}",
    size: int = 10,
) -> dict:
    s = {"id": _id("s"), "color": color, "metrics": metrics, "label": label, "formatter": fmt, "value_template": template,
         "chart_type": chart, "stacked": stacked, "line_width": 2, "point_size": 1, "fill": 0.3 if chart == "line" else 0.7,
         "separate_axis": 0, "axis_position": "right", "override_index_pattern": 0, "series_drop_last_bucket": 0,
         "split_color_mode": "kibana", "palette": {"type": "palette", "name": "default"},
         "filter": {"query": query, "language": "kuery"}}  # fmt: skip
    if split:
        s |= {
            "split_mode": "terms",
            "terms_field": split,
            "terms_size": str(size),
            "terms_order_by": "_count",
        }
    else:
        s |= {"split_mode": "everything"}
    return s


def rules(thresholds: list[tuple[float, str]], key: str = "background_color_rules") -> dict:
    """Color rules: list of (value, color); TSVB applies the last rule whose 'gte' matches."""
    return {key: [{"id": _id("r"), "value": v, "operator": "gte",
                   ("background_color" if key == "background_color_rules" else "bar_color"): c} for v, c in thresholds]}  # fmt: skip


def tsvb(title: str, kind: str, index: str, srs: list[dict], **params) -> str:
    vid = _id("cg-vis")
    p = {"id": _id("panel"), "type": kind, "series": srs, "time_field": "@timestamp", "index_pattern": index,
         "use_kibana_indexes": False, "interval": "", "axis_position": "left", "axis_formatter": "number",
         "axis_scale": "normal", "show_legend": 1, "show_grid": 1, "tooltip_mode": "show_all", "drop_last_bucket": 0,
         "isModelInvalid": False, "max_lines_legend": 1, "truncate_legend": 1,
         "time_range_mode": "entire_time_range" if kind in ("metric", "top_n", "gauge", "table") else "last_value",
         "filter": {"query": "", "language": "kuery"}, "annotations": []}  # fmt: skip
    p.update(params)
    vis = {"title": title, "type": "metrics", "aggs": [], "params": p}
    OBJECTS.append({"type": "visualization", "id": vid, "attributes": {
        "title": title, "visState": json.dumps(vis), "uiStateJSON": "{}", "description": "", "version": 1,
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})}},
        "references": []})  # fmt: skip
    return vid


def metric(title, index, met, fmt="number", template="{{value}}", th=None, query=""):
    return tsvb(
        title,
        "metric",
        index,
        [series([met], title, query, fmt=fmt, template=template)],
        **(rules(th) if th else {}),
    )


def timeseries(title, index, srs):
    return tsvb(title, "timeseries", index, srs)


def topn(title, index, met, split, query="", fmt="number", template="{{value}}", th=None, size=10):
    return tsvb(title, "top_n", index, [series([met], title, query, split=split, fmt=fmt, template=template, size=size)],
                **(rules(th, "bar_color_rules") if th else {}))  # fmt: skip


def markdown(title: str, text: str) -> str:
    return tsvb(
        title, "markdown", LOGS, [series([count()], "x")], markdown=text, markdown_less="", markdown_css=""
    )


# ------------------------------------------------------------------ shared header and thresholds
T_FAIL = [(0, GREEN), (0.05, AMBER), (0.20, RED)]
T_SUCC = [(0, RED), (0.80, AMBER), (0.95, GREEN)]
T_P95 = [(0, GREEN), (120000, AMBER), (300000, RED)]
T_BLOCK = [(0, GREEN), (0.5, AMBER), (0.8, RED)]
T_TOKENS = [(0, GREEN), (100000, AMBER), (250000, RED)]
T_BAD = [(0, GREEN), (1, RED)]


def header() -> list[tuple[str, str, int, int]]:
    return [
        (
            metric(
                "Scan failure rate",
                LOGS,
                ratio(
                    'event.action:"scan.failed" or (event.action:"scan.completed" and cg.complete:false)',
                    SCAN_EVENTS,
                ),
                "percent",
                th=T_FAIL,
            ),
            "visualization",
            12,
            7,
        ),
        (
            metric(
                "p95 scan duration",
                LOGS,
                pct("cg.duration_ms"),
                template="{{value}} ms",
                th=T_P95,
                query=SCAN_EVENTS,
            ),
            "visualization",
            12,
            7,
        ),
        (
            metric(
                "PR block rate",
                LOGS,
                ratio('cg.decision:"block"', PR_SCANS),
                "percent",
                th=T_BLOCK,
                query=PR_SCANS,
            ),
            "visualization",
            12,
            7,
        ),
        (
            metric(
                "Tokens per scan",
                LOGS,
                m("avg", field="cg.tokens_used"),
                "0,0",
                th=T_TOKENS,
                query=SCAN_EVENTS,
            ),
            "visualization",
            12,
            7,
        ),
    ]


def dashboard(
    did: str, title: str, desc: str, panels: list[tuple[str, str, int, int]], time_from: str = "now-24h"
) -> None:
    x = y = row_h = 0
    pj, refs = [], []
    for i, (oid, otype, w, h) in enumerate(panels, 1):
        if x + w > 48:
            x, y, row_h = 0, y + row_h, 0
        pj.append({"panelIndex": str(i), "gridData": {"x": x, "y": y, "w": w, "h": h, "i": str(i)},
                   "embeddableConfig": {"enhancements": {}}, "panelRefName": f"panel_{i}", "type": otype, "version": VERSION})  # fmt: skip
        refs.append({"name": f"panel_{i}", "type": otype, "id": oid})
        x += w
        row_h = max(row_h, h)
    OBJECTS.append({"type": "dashboard", "id": did, "attributes": {
        "title": title, "description": desc, "panelsJSON": json.dumps(pj), "timeRestore": True, "timeFrom": time_from,
        "timeTo": "now", "refreshInterval": {"pause": False, "value": 30000},
        "optionsJSON": json.dumps({"useMargins": True, "syncColors": False, "syncCursor": True, "syncTooltips": False, "hidePanelTitles": False}),
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})}},
        "references": refs})  # fmt: skip


NAV = ("**CodeGuardian dashboards:** [1 Platform](#/view/cg-platform) · [2 Agents](#/view/cg-agents) · "
       "[3 LLM & cost](#/view/cg-llm) · [4 PR gate](#/view/cg-gate) · [5 Errors & logs](#/view/cg-errors) · "
       "[6 SLOs & alerts](#/view/cg-slo) · [7 Host](#/view/cg-host) · [APM traces](/app/apm/services) · [Discover](/app/discover)")  # fmt: skip


def nav():
    return (markdown("Navigation", NAV), "visualization", 48, 3)


TX = "processor.event:transaction"

# 1. Platform Health -------------------------------------------------------------------------------
dashboard("cg-platform", "CodeGuardian · 1 Platform Health", "Engineers on call: is every service up, ready and healthy?", [nav(), *header(),
    (topn("Liveness /health (share of probes up)", HB, ratio("monitor.status:up", "*"), "monitor.name", "tags:liveness", "percent", th=T_SUCC), "visualization", 24, 12),
    (topn("Readiness /ready (share of probes up)", HB, ratio("monitor.status:up", "*"), "monitor.name", "tags:readiness", "percent", th=T_SUCC), "visualization", 24, 12),
    (timeseries("Request rate per service (server transactions)", TRACES, [series([count()], "", TX, split="service.name")]), "visualization", 24, 12),
    (timeseries("Failure rate per service", TRACES, [series([ratio("event.outcome:failure", "*")], "", TX, split="service.name", fmt="percent")]), "visualization", 24, 12),
    (timeseries("p95 latency per service", TRACES, [series([pct("transaction.duration.us")], "", TX, split="service.name", fmt="us,ms,0")]), "visualization", 24, 12),
    (topn("HTTP status codes", TRACES, count(), "http.response.status_code", TX), "visualization", 24, 12),
    (timeseries("Container CPU (share of one core)", MB, [series([m("avg", field="docker.cpu.total.pct")], "", "metricset.name:cpu", split="container.name", fmt="percent", size=20)]), "visualization", 24, 12),
    (timeseries("Container memory", MB, [series([m("max", field="docker.memory.usage.total")], "", "metricset.name:memory", split="container.name", fmt="bytes", size=20)]), "visualization", 24, 12),
])  # fmt: skip

# 2. Agent Performance --------------------------------------------------------------------------------
dashboard("cg-agents", "CodeGuardian · 2 Agent Performance", "Engineers and trainers: how fast and reliable are the agents?", [nav(), *header(),
    (timeseries("Scans by mode and outcome", LOGS, [series([count()], "", SCAN_EVENTS, split="cg.status", chart="bar", stacked="stacked")]), "visualization", 24, 12),
    (timeseries("Scan duration p50 / p95", LOGS, [series([pct("cg.duration_ms", "50")], "p50", SCAN_EVENTS, template="{{value}} ms", color="#54B399"),
                                                   series([pct("cg.duration_ms")], "p95", SCAN_EVENTS, template="{{value}} ms", color="#E7664C")]), "visualization", 24, 12),
    (topn("Slowest steps (p95, ms)", LOGS, pct("cg.duration_ms"), "cg.step", 'event.action:"step.completed"', template="{{value}} ms"), "visualization", 16, 12),
    (topn("Tool-call success rate", LOGS, ratio('cg.status:"ok"', "*"), "cg.tool", 'event.action:"tool.call"', "percent", th=T_SUCC), "visualization", 16, 12),
    (topn("Tool p95 duration (ms)", LOGS, pct("cg.duration_ms"), "cg.tool", 'event.action:"tool.call"', template="{{value}} ms"), "visualization", 16, 12),
    (timeseries("Retries by error code", LOGS, [series([count()], "", 'event.action:"tool.retry" or message:*attempt*failed*', split="cg.error_code", chart="bar")]), "visualization", 24, 10),
    (metric("Report rebuilds", LOGS, count(), "0", th=[(0, GREEN), (1, AMBER)], query=f"{SCAN_EVENTS} and cg.build_count > 1"), "visualization", 12, 10),
    (metric("Timeouts", LOGS, count(), "0", th=T_BAD, query='cg.error_code:"SCAN_TIMEOUT"'), "visualization", 12, 10),
])  # fmt: skip


def cost_per_scan() -> str:
    """TSVB math: total estimated cost / number of scans (scans = docs that carry cg.tokens_used)."""
    cost, scans = m("sum", field="cg.cost_usd"), m("value_count", field="cg.tokens_used")
    div = m("math", variables=[{"id": _id("v"), "name": "a", "field": cost["id"]}, {"id": _id("v"), "name": "b", "field": scans["id"]}],
            script="params.b > 0 ? params.a / params.b : 0")  # fmt: skip
    # a time series: TSVB math cannot run over the entire time range (a single-value tile showed nothing)
    return tsvb("Estimated cost per scan (hourly)", "timeseries", LOGS, [series([cost, scans, div], "USD per scan",
                f'event.action:"llm.call" or {SCAN_EVENTS}', fmt="$0,0.0000", chart="bar")], interval="1h")  # fmt: skip


# 3. LLM Usage and Cost --------------------------------------------------------------------------------
LLM = 'event.action:"llm.call"'
dashboard("cg-llm", "CodeGuardian · 3 LLM Usage and Cost", "Tech lead and finance: tokens, estimated cost, budget, latency, rate limits.", [nav(), *header(),
    (metric("Estimated cost (selected range)", LOGS, m("sum", field="cg.cost_usd"), "$0,0.000", query=LLM), "visualization", 12, 7),
    (cost_per_scan(), "visualization", 12, 7),
    (metric("Model p95 latency", LOGS, pct("cg.duration_ms"), template="{{value}} ms", th=[(0, GREEN), (15000, AMBER), (40000, RED)], query=LLM), "visualization", 12, 7),
    (metric("Scans stopped by the token budget", LOGS, count(), "0", th=[(0, GREEN), (1, AMBER)], query=f'{SCAN_EVENTS} and cg.error_code:"BUDGET_EXCEEDED"'), "visualization", 12, 7),
    (timeseries("Tokens by agent (prompt + completion)", LOGS, [series([m("sum", field="cg.tokens_in")], "prompt", LLM, split="service.name", chart="bar", stacked="stacked")]), "visualization", 24, 12),
    (timeseries("Estimated cost over time (USD)", LOGS, [series([m("sum", field="cg.cost_usd")], "cost", LLM, fmt="$0,0.000", chart="bar")]), "visualization", 24, 12),
    (timeseries("Tokens per scan vs budget (150,000)", LOGS, [series([m("max", field="cg.tokens_used")], "max tokens in a scan", SCAN_EVENTS, fmt="0,0"),
                                                               series([m("static", value="150000")], "budget", "", fmt="0,0", color="#E7664C")]), "visualization", 24, 12),
    (timeseries("Model latency p50 / p95 and errors", LOGS, [series([pct("cg.duration_ms", "50")], "p50", f'{LLM} and cg.status:"ok"', template="{{value}} ms"),
                                                         series([pct("cg.duration_ms")], "p95", f'{LLM} and cg.status:"ok"', template="{{value}} ms", color="#E7664C"),
                                                         series([count()], "errors", f'{LLM} and cg.status:"error"', chart="bar", color="#E04F4F")]), "visualization", 24, 12),
])  # fmt: skip

# 4. PR Gate and Quality --------------------------------------------------------------------------------
dashboard("cg-gate", "CodeGuardian · 4 PR Gate and Quality", "Tech lead and managers: what did the gate decide, how fast, what does it find?", [nav(), *header(),
    (metric("PRs scanned", LOGS, count(), "0", query=PR_SCANS), "visualization", 12, 7),
    (metric("Overrides", LOGS, count(), "0", th=[(0, GREEN), (1, AMBER)], query='event.action:"scan.completed" and cg.override:true'), "visualization", 12, 7),
    (metric("p95 time to decision", LOGS, pct("cg.duration_ms"), template="{{value}} ms", th=T_P95, query=PR_SCANS), "visualization", 12, 7),
    (metric("Findings reported (selected range)", LOGS, m("sum", field="cg.findings_count"), "0,0", query=SCAN_EVENTS), "visualization", 12, 7),
    (topn("Decisions", LOGS, count(), "cg.decision", PR_SCANS), "visualization", 16, 12),
    (timeseries("Decisions over time", LOGS, [series([count()], "", PR_SCANS, split="cg.decision", chart="bar", stacked="stacked")]), "visualization", 16, 12),
    (topn("Decisions by repository", LOGS, count(), "cg.repository", SCAN_EVENTS), "visualization", 16, 12),
    (topn("Top vulnerable files (most vulnerabilities in one scan)", LOGS, m("max", field="cg.vulnerabilities"), "cg.file_path", 'event.action:"report.file"', size=10), "visualization", 24, 14),
    (timeseries("New vs fixed findings (full scans)", LOGS, [series([m("sum", field="cg.new_findings")], "new", 'event.action:"scan.completed" and cg.mode:"full"', chart="bar"),
                                                         series([m("sum", field="cg.fixed_findings")], "fixed", 'event.action:"scan.completed" and cg.mode:"full"', chart="bar", color="#54B399")]), "visualization", 24, 14),
    (search("Overrides with reason", 'event.action:"scan.completed" and cg.override:true', ["cg.repository", "cg.pr_number", "cg.override_user", "cg.override_reason"]), "search", 48, 12),
])  # fmt: skip

# 5. Errors and Logs --------------------------------------------------------------------------------
dashboard("cg-errors", "CodeGuardian · 5 Errors and Logs", "Everyone debugging: what failed in the last hour, why, and for which repository? Filter by cg.scan_id in the query bar to follow one scan.", [nav(), *header(),
    (metric("Classified errors", LOGS, count(), "0", th=T_BAD, query="cg.error_code:*"), "visualization", 12, 7),
    (metric("Failed or incomplete scans", LOGS, count(), "0", th=T_BAD, query='event.action:"scan.failed" or (event.action:"scan.completed" and cg.complete:false)'), "visualization", 12, 7),
    (metric("Webhook signature failures", LOGS, count(), "0", th=T_BAD, query='event.action:"webhook.rejected"'), "visualization", 12, 7),
    (metric("Prompt-injection attempts", LOGS, count(), "0", th=[(0, GREEN), (1, AMBER)], query='event.action:"security.prompt_injection"'), "visualization", 12, 7),
    (timeseries("Errors by code", LOGS, [series([count()], "", "cg.error_code:*", split="cg.error_code", chart="bar", stacked="stacked")]), "visualization", 24, 12),
    (topn("Top exceptions", LOGS, count(), "cg.exception_type", "cg.exception_type:*"), "visualization", 24, 12),
    (search("Failed and incomplete scans (open a row: trace.id links to APM)", 'event.action:"scan.failed" or (event.action:"scan.completed" and cg.complete:false)',
            ["cg.repository", "cg.mode", "cg.status", "cg.error_code", "cg.failed_step", "cg.duration_ms", "cg.scan_id", "trace.id"]), "search", 48, 12),
    (search("Security events (prompt injection)", 'event.action:"security.prompt_injection"', ["cg.pattern", "cg.file_path", "cg.line", "cg.scan_id"]), "search", 24, 12),
    (search("Recent ERROR logs", 'log.level:("ERROR" or "CRITICAL")', ["service.name", "event.action", "cg.error_code", "cg.exception_type", "cg.scan_id"]), "search", 24, 12),
    (search("All logs (filter with cg.scan_id : \"scan-...\" to follow one scan)", "*", ["service.name", "log.level", "event.action", "cg.step", "cg.tool", "cg.error_code", "cg.duration_ms", "cg.scan_id"]), "search", 48, 14),
], time_from="now-24h")  # fmt: skip

# 6. SLOs and Alerts --------------------------------------------------------------------------------
dashboard("cg-slo", "CodeGuardian · 6 SLOs and Alerts", "SLI vs target over the selected range (default 7 days) and the alerts ElastAlert2 sent.", [nav(),
    (metric("Orchestrator availability (target 99 %)", HB, ratio("monitor.status:up", "*"), "0.00%", th=[(0, RED), (0.98, AMBER), (0.99, GREEN)], query='monitor.name:"orchestrator" and tags:liveness'), "visualization", 12, 8),
    (metric("PR decisions within 5 min (target 95 %)", LOGS, ratio("cg.duration_ms < 300000", PR_SCANS), "0.00%", th=[(0, RED), (0.90, AMBER), (0.95, GREEN)]), "visualization", 12, 8),
    (metric("Scans without system error (target 95 %)", LOGS, ratio('event.action:"scan.completed" and not cg.complete:false', SCAN_EVENTS), "0.00%", th=[(0, RED), (0.90, AMBER), (0.95, GREEN)]), "visualization", 12, 8),
    (metric("LLM calls succeeding (target 99 %)", LOGS, ratio('cg.status:"ok"', LLM), "0.00%", th=[(0, RED), (0.98, AMBER), (0.99, GREEN)]), "visualization", 12, 8),
    (metric("Reports valid on 1st or 2nd build (target 98 %)", LOGS, ratio("cg.build_count <= 2", f"{SCAN_EVENTS} and cg.build_count >= 1"), "0.00%", th=[(0, RED), (0.96, AMBER), (0.98, GREEN)]), "visualization", 16, 8),
    (topn("Alerts fired by rule", "elastalert_status", count(), "rule_name", "", size=20), "visualization", 32, 8),
    (search("Alerts sent (ElastAlert2)", "*", ["rule_name", "alert_sent", "alert_exception"], view="cg-alerts"), "search", 24, 14),
    (search("Alert deliveries (alert-sink, also forwarded to Slack)", 'event.action:"alert.received"', ["cg.status", "cg.severity", "cg.alertname", "cg.alert_service", "cg.summary"]), "search", 24, 14),
], time_from="now-7d")  # fmt: skip

# 7. Host --------------------------------------------------------------------------------
DISK = "metricset.name:filesystem and system.filesystem.type:(ext4 or xfs) and system.filesystem.total >= 10000000000"
dashboard("cg-host", "CodeGuardian · 7 Host", "The machine running the stack (Metricbeat system module): CPU, memory, data disk, network.", [nav(),
    (metric("CPU used", MB, m("avg", field="system.cpu.total.norm.pct"), "percent", th=[(0, GREEN), (0.7, AMBER), (0.9, RED)], query="metricset.name:cpu"), "visualization", 12, 7),
    (metric("Memory used", MB, m("avg", field="system.memory.actual.used.pct"), "percent", th=[(0, GREEN), (0.8, AMBER), (0.9, RED)], query="metricset.name:memory"), "visualization", 12, 7),
    (metric("Data disk used", MB, m("max", field="system.filesystem.used.pct"), "percent", th=[(0, GREEN), (0.75, AMBER), (0.85, RED)], query=DISK), "visualization", 12, 7),
    (metric("Load (1 min)", MB, m("avg", field="system.load.1"), "0.00", query="metricset.name:load"), "visualization", 12, 7),
    (timeseries("CPU and memory", MB, [series([m("avg", field="system.cpu.total.norm.pct")], "CPU", "metricset.name:cpu", fmt="percent"),
                                      series([m("avg", field="system.memory.actual.used.pct")], "memory", "metricset.name:memory", fmt="percent", color="#E7664C")]), "visualization", 24, 12),
    (timeseries("Data disk used", MB, [series([m("max", field="system.filesystem.used.pct")], "", DISK, split="system.filesystem.mount_point", fmt="percent")]), "visualization", 24, 12),
    (topn("Container memory (top 10)", MB, m("max", field="docker.memory.usage.total"), "container.name", "metricset.name:memory", "bytes"), "visualization", 24, 12),
    (topn("Container CPU (top 10)", MB, m("avg", field="docker.cpu.total.pct"), "container.name", "metricset.name:cpu", "percent"), "visualization", 24, 12),
], time_from="now-1h")  # fmt: skip


def render() -> str:
    return "\n".join(json.dumps(o, sort_keys=True) for o in OBJECTS) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("ok" if ok else "out of date - run python monitoring/elk/kibana/build_dashboards.py")
        return 0 if ok else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    kinds = {}
    for o in OBJECTS:
        kinds[o["type"]] = kinds.get(o["type"], 0) + 1
    print(f"wrote {OUT.name}: {kinds}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
