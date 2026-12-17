# ruff: noqa: E501  (panel definitions read best one per line)
"""Phase 16: build the five CodeGuardian Grafana dashboards (spec 7.6) as provisioned JSON.

Dashboards as code: one script, so every dashboard shares the same header tiles, colours, thresholds
and filters ("use the same colours and thresholds on every dashboard"). Grafana loads the output from
monitoring/grafana/dashboards/ (see provisioning/dashboards/dashboards.yaml); edits made in the UI are
not saved back, so change this file and re-run:

    python monitoring/grafana/build_dashboards.py            # writes the five JSON files
    python monitoring/grafana/build_dashboards.py --check    # exit 1 if the JSON is out of date (tests)

Metrics come from Prometheus (cg_* from the services, traces_* from Tempo, container_* from the
collector's docker_stats receiver, probe_success from blackbox); logs from Loki; the service map from Tempo.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TEMPO = {"type": "tempo", "uid": "tempo"}

# ------------------------------------------------------------------ shared colours and thresholds
GREEN, AMBER, RED, BLUE, PURPLE, GREY = "green", "#FF9830", "red", "blue", "purple", "text"
COLOURS = {
    # scan status
    "ok": GREEN, "incomplete": AMBER, "failed": RED, "timeout": "dark-red",
    # gate decision
    "approve": GREEN, "warn": "yellow", "block": RED, "fail_closed": "dark-red", "override": PURPLE,
    # severity
    "critical": "dark-red", "major": AMBER, "minor": "yellow", "info": BLUE,
    # category
    "vulnerability": RED, "bug": AMBER, "error": "dark-orange", "code_smell": BLUE,
}  # fmt: skip


def steps(*pairs: tuple[float | None, str]) -> dict:
    """Threshold steps: steps((None, GREEN), (0.05, AMBER), (0.2, RED))."""
    return {"mode": "absolute", "steps": [{"value": v, "color": c} for v, c in pairs]}


# Same thresholds wherever the number appears (green / amber / red).
T_FAILURE = steps((None, GREEN), (0.05, AMBER), (0.20, RED))  # share of scans or requests failing
T_SUCCESS = steps((None, RED), (0.80, AMBER), (0.95, GREEN))  # success / availability share
T_SCAN_P95 = steps((None, GREEN), (120_000, AMBER), (300_000, RED))  # target: PR gate < 5 min
T_BLOCK = steps((None, GREEN), (0.50, AMBER), (0.80, RED))
T_TOKENS = steps((None, GREEN), (100_000, AMBER), (250_000, RED))  # tokens per scan
T_COUNT_BAD = steps((None, GREEN), (1, RED))  # any occurrence is bad (errors, bad signatures, restarts)
T_COUNT_WARN = steps((None, GREEN), (1, AMBER))
T_BUDGET = steps((None, GREEN), (0.80, AMBER), (1.0, RED))
T_LLM_P95 = steps((None, GREEN), (15_000, AMBER), (40_000, RED))
T_CPU = steps((None, GREEN), (70, AMBER), (90, RED))
T_NONE = steps((None, BLUE))

SVC = 'service=~"$service"'  # Prometheus label added by blackbox/Tempo relabelling
SVC_NAME = 'service_name=~"$service"'  # resource attribute of cg_* metrics
COMPOSE = 'compose_service=~"$service"'


# ------------------------------------------------------------------ panel builders
class Grid:
    """Lays panels out left to right, wrapping at 24 columns."""

    def __init__(self) -> None:
        self.x = self.y = self.row_h = 0
        self.panels: list[dict] = []

    def add(self, panel: dict, w: int, h: int) -> dict:
        if self.x + w > 24:
            self.x, self.y, self.row_h = 0, self.y + self.row_h, 0
        panel["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        panel["id"] = len(self.panels) + 1
        self.x += w
        self.row_h = max(self.row_h, h)
        self.panels.append(panel)
        return panel

    def row(self, title: str) -> None:
        if self.x:
            self.x, self.y, self.row_h = 0, self.y + self.row_h, 0
        self.add({"type": "row", "title": title, "collapsed": False, "panels": []}, 24, 1)
        self.x, self.y, self.row_h = 0, self.y + 1, 0


def prom(expr: str, legend: str = "", *, instant: bool = False, exemplar: bool = False, ref: str = "A",
         fmt: str = "time_series") -> dict:  # fmt: skip
    t = {"datasource": PROM, "refId": ref, "expr": expr, "legendFormat": legend or "__auto", "format": fmt}
    t |= {"instant": True, "range": False} if instant else {"range": True, "instant": False}
    if exemplar:
        t["exemplar"] = True
    return t


def loki(expr: str, legend: str = "", *, instant: bool = False, ref: str = "A", kind: str = "range") -> dict:
    t = {"datasource": LOKI, "refId": ref, "expr": expr, "legendFormat": legend, "queryType": kind}
    if instant:
        t["queryType"] = "instant"
    return t


def overrides_for(names: list[str]) -> list[dict]:
    return [
        {
            "matcher": {"id": "byName", "options": n},
            "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": COLOURS[n]}}],
        }
        for n in names
        if n in COLOURS
    ]


def _base(
    kind: str, title: str, desc: str, targets: list[dict], unit: str, thresholds: dict, ds: dict
) -> dict:
    return {
        "type": kind,
        "title": title,
        "description": desc,
        "datasource": ds,
        "targets": targets,
        "fieldConfig": {
            "defaults": {"unit": unit, "thresholds": thresholds, "noValue": "0"},
            "overrides": [],
        },
    }


def stat(title, expr, *, unit="short", th=T_NONE, desc="", decimals=None, ds=PROM, link=None, no_value="0",
         mappings=None, colour_mode="background", legend="", instant=True):  # fmt: skip
    targets = [prom(expr, legend, instant=instant)] if ds is PROM else [loki(expr, legend, instant=True)]
    p = _base("stat", title, desc, targets, unit, th, ds)
    d = p["fieldConfig"]["defaults"]
    d["noValue"] = no_value
    d["color"] = {"mode": "thresholds"}
    if decimals is not None:
        d["decimals"] = decimals
    elif unit == "short":
        d["decimals"] = 0  # counts: increase() extrapolates (8.19 PRs), show whole numbers
    if mappings:
        d["mappings"] = mappings
    if link:
        d["links"] = [{"title": link[0], "url": link[1]}]
    p["options"] = {
        "colorMode": colour_mode, "graphMode": "none", "justifyMode": "center", "textMode": "auto",
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "wideLayout": True,
    }  # fmt: skip
    return p


def timeseries(title, targets, *, unit="short", th=T_NONE, desc="", stack=False, bars=False, colours=(),
               ds=PROM, min0=True, th_lines=False):  # fmt: skip
    p = _base("timeseries", title, desc, targets, unit, th, ds)
    custom = {
        "drawStyle": "bars" if bars else "line", "lineWidth": 2, "fillOpacity": 80 if bars else 12,
        "showPoints": "never", "spanNulls": True,
        "stacking": {"mode": "normal" if stack else "none", "group": "A"},
        "thresholdsStyle": {"mode": "dashed" if th_lines else "off"},
    }  # fmt: skip
    if min0:
        p["fieldConfig"]["defaults"]["min"] = 0
    p["fieldConfig"]["defaults"]["custom"] = custom
    p["fieldConfig"]["defaults"]["color"] = {"mode": "palette-classic"}
    p["fieldConfig"]["overrides"] = overrides_for(list(colours))
    p["options"] = {
        "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
        "tooltip": {"mode": "multi", "sort": "desc"},
    }
    return p


def bargauge(title, expr, legend, *, unit="short", th=T_NONE, desc="", colours=(), ds=PROM, decimals=None,
             max_=None):  # fmt: skip
    targets = [prom(expr, legend, instant=True)] if ds is PROM else [loki(expr, legend, instant=True)]
    p = _base("bargauge", title, desc, targets, unit, th, ds)
    d = p["fieldConfig"]["defaults"]
    d["color"] = {"mode": "thresholds"}
    if decimals is not None:
        d["decimals"] = decimals
    if max_ is not None:
        d["max"] = max_
    d["min"] = 0  # otherwise the smallest bar looks empty
    p["fieldConfig"]["overrides"] = overrides_for(list(colours))
    p["options"] = {
        "displayMode": "basic", "orientation": "horizontal", "showUnfilled": True, "valueMode": "color",
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        "minVizHeight": 16, "maxVizHeight": 28, "namePlacement": "left", "sizing": "manual",
    }  # fmt: skip
    return p


def piechart(title, expr, legend, *, desc="", colours=()):
    p = _base("piechart", title, desc, [prom(expr, legend, instant=True)], "short", T_NONE, PROM)
    p["fieldConfig"]["defaults"]["color"] = {"mode": "palette-classic"}
    p["fieldConfig"]["defaults"]["decimals"] = 0
    p["fieldConfig"]["overrides"] = overrides_for(list(colours))
    p["options"] = {
        "pieType": "donut", "displayLabels": ["name", "value"],
        "legend": {"displayMode": "table", "placement": "right", "showLegend": True, "values": ["value", "percent"]},
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    }  # fmt: skip
    return p


def table(title, targets, *, desc="", ds=PROM, transformations=None, overrides=None, unit="short", sort=None):
    p = _base("table", title, desc, targets, unit, T_NONE, ds)
    p["fieldConfig"]["defaults"]["custom"] = {"align": "auto", "cellOptions": {"type": "auto"}}
    p["fieldConfig"]["overrides"] = overrides or []
    p["transformations"] = transformations or []
    p["options"] = {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}
    if sort:
        p["options"]["sortBy"] = [{"displayName": sort, "desc": True}]
    return p


def logs(title, expr, *, desc=""):
    p = _base("logs", title, desc, [loki(expr)], "short", T_NONE, LOKI)
    p["options"] = {
        "showTime": True, "wrapLogMessage": True, "prettifyLogMessage": False, "enableLogDetails": True,
        "sortOrder": "Descending", "dedupStrategy": "none", "showLabels": False, "showCommonLabels": False,
    }  # fmt: skip
    return p


def service_map(title, desc=""):
    p = _base("nodeGraph", title, desc, [{"datasource": TEMPO, "refId": "A", "queryType": "serviceMap"}],
              "short", T_NONE, TEMPO)  # fmt: skip
    p["options"] = {}
    return p


def text(content: str) -> dict:
    return {
        "type": "text",
        "title": "",
        "options": {"mode": "markdown", "content": content},
        "transparent": True,
    }


# ------------------------------------------------------------------ shared header: "is it healthy?"
SCANS_RANGE = "sum(increase(cg_scans_total[$__range]))"
FAIL_SHARE = 'sum(increase(cg_scans_total{status!="ok"}[$__range])) / ' + SCANS_RANGE
P95_SCAN = "histogram_quantile(0.95, sum by (le) (increase(cg_scan_duration_ms_bucket[$__range])))"
DECIDED = 'sum(increase(cg_pr_decisions{decision!="override"}[$__range]))'
BLOCK_SHARE = 'sum(increase(cg_pr_decisions{decision=~"block|fail_closed"}[$__range])) / ' + DECIDED
TOKENS_PER_SCAN = "sum(increase(cg_llm_tokens[$__range])) / " + SCANS_RANGE
COST = '(sum(increase(cg_llm_tokens{kind="prompt"}[RANGE])) * $price_in + sum(increase(cg_llm_tokens{kind="completion"}[RANGE])) * $price_out) / 1e6'  # noqa: E501


def header(g: Grid) -> None:
    """The four numbers that answer "is it healthy?", identical on every dashboard (spec 7.6 design tip)."""
    tiles = [
        ("Scan failure rate", FAIL_SHARE, "percentunit", T_FAILURE, "Share of scans that failed, timed out or "
         "finished incomplete in the selected range. Details: Errors and Logs.", ("Errors and Logs", "/d/cg-errors")),
        ("p95 scan duration", P95_SCAN, "ms", T_SCAN_P95, "95th percentile end-to-end scan time (target for the PR "
         "gate: under 5 minutes).", ("Agent Performance", "/d/cg-agents")),
        ("PR block rate", BLOCK_SHARE, "percentunit", T_BLOCK, "Blocked or fail-closed PR decisions as a share of all "
         "gate decisions (overrides excluded).", ("PR Gate and Quality", "/d/cg-gate")),
        ("Tokens per scan", TOKENS_PER_SCAN, "short", T_TOKENS, "Average LLM tokens (prompt + completion) per scan.",
         ("LLM Usage and Cost", "/d/cg-llm")),
    ]  # fmt: skip
    for title, expr, unit, th, desc, link in tiles:
        g.add(stat(title, expr, unit=unit, th=th, desc=desc, decimals=1 if unit != "short" else 0, link=link,
                   no_value="–"), 6, 4)  # fmt: skip


# ------------------------------------------------------------------ variables
def v_service(label_source: str = "label_values(probe_success, service)") -> dict:
    return {
        "type": "query", "name": "service", "label": "Service", "datasource": PROM,
        "query": {"query": label_source, "refId": "PrometheusVariableQueryEditor-VariableQuery"},
        "definition": label_source, "refresh": 2, "sort": 1, "multi": True, "includeAll": True, "allValue": ".*",
        "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
    }  # fmt: skip


def v_repository() -> dict:
    return {
        "type": "query", "name": "repository", "label": "Repository", "datasource": LOKI,
        "query": {"label": "repository", "stream": "", "type": 1, "refId": "LokiVariableQueryEditor-VariableQuery"},
        "definition": "label_values(repository)", "refresh": 2, "sort": 1, "multi": True, "includeAll": True,
        "allValue": ".*", "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
    }  # fmt: skip


def v_text(name: str, label: str, value: str, hide: int = 0) -> dict:
    return {"type": "textbox", "name": name, "label": label, "query": value, "hide": hide,
            "current": {"text": value, "value": value}, "options": [{"selected": True, "text": value, "value": value}]}  # fmt: skip


PRICES = [
    v_text("price_in", "USD per 1M prompt tokens", "2"),  # gpt-4.1 list price; edit for your contract
    v_text("price_out", "USD per 1M completion tokens", "8"),
    v_text("daily_budget", "Daily LLM budget (USD)", "5"),
    v_text("scan_token_budget", "Per-scan token budget", "150000"),  # = MAX_TOKENS_PER_SCAN (Phase 18)
]


def dashboard(uid: str, title: str, desc: str, g: Grid, variables: list[dict]) -> dict:
    return {
        "uid": uid, "title": title, "description": desc, "tags": ["codeguardian"], "editable": True,
        "schemaVersion": 39, "version": 1, "graphTooltip": 1, "refresh": "30s", "timezone": "browser",
        "time": {"from": "now-6h", "to": "now"},
        "timepicker": {"refresh_intervals": ["10s", "30s", "1m", "5m", "15m"]},
        "templating": {"list": variables + PRICES_HIDDEN},
        "annotations": {"list": [{
            "builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
            "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard",
        }]},
        "links": [{"title": "CodeGuardian dashboards", "type": "dashboards", "tags": ["codeguardian"],
                   "asDropdown": True, "includeVars": True, "keepTime": True}],
        "panels": g.panels,
    }  # fmt: skip


# Header tiles use the prices; dashboards that do not show them keep them as hidden variables.
PRICES_HIDDEN: list[dict] = []


# ------------------------------------------------------------------ 1. Platform Health
def platform_health() -> dict:
    g = Grid()
    header(g)
    g.row("Availability (blackbox probes every 10 s / 60 s)")
    up = [
        {
            "type": "value",
            "options": {"0": {"text": "DOWN", "color": RED}, "1": {"text": "UP", "color": GREEN}},
        }
    ]
    ready = [{"type": "value", "options": {"0": {"text": "NOT READY", "color": RED},
                                           "1": {"text": "READY", "color": GREEN}}}]  # fmt: skip
    g.add(stat("Liveness (/health)", f'probe_success{{job="availability", {SVC}}}', legend="{{service}}",
               th=steps((None, RED), (1, GREEN)), mappings=up, desc="Blackbox probe of each service's /health: "
               "is the process answering?"), 12, 5)  # fmt: skip
    g.add(stat("Readiness (/ready)", f'probe_success{{job="readiness", {SVC}}}', legend="{{service}}",
               th=steps((None, RED), (1, GREEN)), mappings=ready, desc="Blackbox probe of /ready: can the service "
               "reach its own dependencies (Azure OpenAI, Search, Cosmos, Blob, tools, GitHub)?"), 12, 5)  # fmt: skip
    g.add(timeseries("Availability over time", [prom(f'avg by (service) (avg_over_time(probe_success{{job="availability", {SVC}}}[5m]))', "{{service}}")],
                     unit="percentunit", th=T_SUCCESS, desc="5-minute availability per service (1 = always up).",
                     min0=False), 24, 6)  # fmt: skip
    g.row("Containers (replicas, restarts, CPU, memory)")
    g.add(bargauge("Replicas (running containers)", f"count by (compose_service) (container_uptime{{{COMPOSE}}})",
                   "{{compose_service}}", th=steps((None, RED), (1, GREEN)), desc="Containers running per service "
                   "(Container Apps replica count when deployed)."), 6, 9)  # fmt: skip
    g.add(bargauge("Restarts", f"max by (compose_service) (container_restarts{{{COMPOSE}}})", "{{compose_service}}",
                   th=T_COUNT_WARN, desc="Docker restart count per container (since it was created)."), 6, 9)  # fmt: skip
    g.add(timeseries("CPU (% of one core)", [prom(f"max by (compose_service) (container_cpu_utilization{{{COMPOSE}}})", "{{compose_service}}")],
                     unit="percent", th=T_CPU), 6, 9)  # fmt: skip
    g.add(timeseries("Memory", [prom(f"max by (compose_service) (container_memory_usage_total{{{COMPOSE}}})", "{{compose_service}}")],
                     unit="bytes"), 6, 9)  # fmt: skip
    g.row("Requests (server spans from Tempo span metrics)")
    srv = f'span_kind="SPAN_KIND_SERVER", {SVC}'
    g.add(timeseries("Request rate per service", [prom(f"sum by (service) (rate(traces_spanmetrics_calls_total{{{srv}}}[$__rate_interval]))", "{{service}}")],
                     unit="reqps", desc="Incoming requests per second (probes are excluded)."), 8, 8)  # fmt: skip
    q2 = (f'(sum by (service) (rate(traces_spanmetrics_calls_total{{{srv}, status_code="STATUS_CODE_ERROR"}}[5m]))'
          f" or sum by (service) (rate(traces_spanmetrics_calls_total{{{srv}}}[5m])) * 0)"
          f" / sum by (service) (rate(traces_spanmetrics_calls_total{{{srv}}}[5m]))")  # fmt: skip
    g.add(timeseries("Failure rate per service", [prom(q2, "{{service}}")], unit="percentunit", th=T_FAILURE,
                     th_lines=True, desc="Share of server spans with status ERROR (query q2)."), 8, 8)  # fmt: skip
    g.add(timeseries("p95 latency per service", [prom(f"histogram_quantile(0.95, sum by (le, service) (rate(traces_spanmetrics_latency_bucket{{{srv}}}[$__rate_interval])))", "{{service}}")],
                     unit="s"), 8, 8)  # fmt: skip
    g.add(bargauge("HTTP status codes (selected range)",
                   f"sum by (http_status_code) (increase(traces_spanmetrics_calls_total{{{srv}, http_status_code!=\"\"}}[$__range]))",
                   "{{http_status_code}}", th=T_NONE, decimals=0, desc="Ingress status codes of all server requests."), 8, 8)  # fmt: skip
    g.add(service_map("Application map (Tempo service graph)", "Who calls whom, with request rate and errors. "
                      "Click a node for its traces."), 16, 12)  # fmt: skip
    return dashboard("cg-platform", "CodeGuardian · 1 Platform Health",
                     "Engineers on call: is every service up, ready and healthy?", g, [v_service()])  # fmt: skip


# ------------------------------------------------------------------ 2. Agent Performance
def agent_performance() -> dict:
    g = Grid()
    header(g)
    g.row("Scans")
    g.add(timeseries("Scans per hour by mode and status", [prom("sum by (mode, status) (increase(cg_scans_total[1h]))", "{{mode}} {{status}}")],
                     unit="short", stack=True, desc="Finished scans in the previous hour (rolling): ok / incomplete / failed / timeout."), 12, 8)  # fmt: skip
    g.add(timeseries("Scan duration p50 / p95", [
        prom("histogram_quantile(0.50, sum by (le, mode) (rate(cg_scan_duration_ms_bucket[$__rate_interval])))", "p50 {{mode}}", exemplar=True),
        prom("histogram_quantile(0.95, sum by (le, mode) (rate(cg_scan_duration_ms_bucket[$__rate_interval])))", "p95 {{mode}}", ref="B")],
        unit="ms", th=T_SCAN_P95, th_lines=True, desc="Exemplar dots link to the trace of a real scan."), 12, 8)  # fmt: skip
    g.row("Agent steps and tools")
    g.add(bargauge("Slowest steps by agent (p95, selected range)",
                   f"topk(10, histogram_quantile(0.95, sum by (le, agent, step) (increase(cg_step_duration_ms_bucket{{{SVC_NAME}}}[$__range]))))",
                   "{{agent}} · {{step}}", unit="ms", th=steps((None, GREEN), (30_000, AMBER), (90_000, RED))), 12, 9)  # fmt: skip
    g.add(timeseries("Step duration p95 over time", [prom(f"histogram_quantile(0.95, sum by (le, agent, step) (rate(cg_step_duration_ms_bucket{{{SVC_NAME}}}[$__rate_interval])))", "{{agent}} · {{step}}")],
                     unit="ms"), 12, 9)  # fmt: skip
    ok_share = (f'sum by (tool) (increase(cg_tool_calls{{status="ok", {SVC_NAME}}}[$__range])) / '
                f"sum by (tool) (increase(cg_tool_calls{{{SVC_NAME}}}[$__range]))")  # fmt: skip
    g.add(bargauge("Tool-call success rate (selected range)", ok_share, "{{tool}}", unit="percentunit", th=T_SUCCESS,
                   max_=1, desc="MCP tool calls that returned without error, per tool."), 8, 10)  # fmt: skip
    g.add(timeseries("Tool p95 duration", [prom(f"histogram_quantile(0.95, sum by (le, tool) (rate(cg_tool_duration_ms_bucket{{{SVC_NAME}}}[$__rate_interval])))", "{{tool}}")],
                     unit="ms"), 8, 10)  # fmt: skip
    g.add(timeseries("Retries by component and error code", [prom("sum by (component, error_code) (increase(cg_retries_total[$__rate_interval]))", "{{component}} {{error_code}}")],
                     bars=True, stack=True, desc="Backoff retries (A2A, MCP, LLM 429/5xx). Steady retries = a struggling dependency."), 8, 10)  # fmt: skip
    g.row("Loops, validation and report rebuilds")
    g.add(stat("Timeouts (selected range)", 'sum(increase(cg_scans_total{status="timeout"}[$__range])) + sum(increase(cg_errors_total{code="SCAN_TIMEOUT"}[$__range]))',
               th=T_COUNT_BAD, desc="Scans that hit SCAN_TIMEOUT_SECONDS plus step-level timeouts (loop guard)."), 4, 6)  # fmt: skip
    g.add(stat("Report rebuilds (selected range)", 'sum(increase(cg_report_validation{result="defects"}[$__range]))',
               th=T_COUNT_WARN, desc="Report drafts the Report Validator sent back (max 2 per scan, then fail closed)."), 4, 6)  # fmt: skip
    rej = "sum(increase(cg_validator_rejected[$__range]))"
    g.add(stat("Validator rejection rate", f"({rej} or vector(0)) / (({rej} or vector(0)) + sum(increase(cg_findings_total[$__range])))",
               unit="percentunit", decimals=1, th=steps((None, BLUE)), no_value="–",
               desc="Candidate findings the Code Validator rejected (not real, no evidence, mitigated)."), 4, 6)  # fmt: skip
    g.add(bargauge("Rejections by reason", "sum by (reason) (increase(cg_validator_rejected[$__range]))", "{{reason}}",
                   decimals=0), 6, 6)  # fmt: skip
    g.add(piechart("Report validation outcome", "sum by (result) (increase(cg_report_validation[$__range]))", "{{result}}"), 6, 6)  # fmt: skip
    return dashboard("cg-agents", "CodeGuardian · 2 Agent Performance",
                     "Engineers and trainers: how fast and how reliably do the agents work?", g,
                     [v_service("label_values(cg_step_duration_ms_count, service_name)")])  # fmt: skip


# ------------------------------------------------------------------ 3. LLM Usage and Cost
def llm_usage() -> dict:
    g = Grid()
    header(g)
    g.row("Cost (estimate: tokens x the prices in the dashboard variables)")
    g.add(stat("Estimated cost (selected range)", COST.replace("RANGE", "$__range"), unit="currencyUSD", decimals=3,
               th=steps((None, BLUE))), 6, 5)  # fmt: skip
    g.add(stat("Estimated cost per scan", f"({COST.replace('RANGE', '$__range')}) / {SCANS_RANGE}", unit="currencyUSD",
               decimals=4, th=steps((None, GREEN), (0.25, AMBER), (1, RED)), no_value="–"), 6, 5)  # fmt: skip
    g.add(stat("Last 24 h vs daily budget", f"({COST.replace('RANGE', '24h')}) / $daily_budget", unit="percentunit",
               decimals=1, th=T_BUDGET, desc="Spend in the last 24 hours as a share of the daily budget variable. "
               "Amber at 80 %, red over budget."), 6, 5)  # fmt: skip
    g.add(stat("Model p95 latency", "histogram_quantile(0.95, sum by (le) (increase(cg_llm_latency_ms_bucket[$__range])))",
               unit="ms", th=T_LLM_P95, no_value="–"), 6, 5)  # fmt: skip
    g.add(timeseries("Estimated cost per hour vs budget", [
        prom(COST.replace("RANGE", "1h"), "spend (rolling 1 h)"),
        prom("$daily_budget / 24", "budget per hour", ref="B")], unit="currencyUSD"), 24, 7)  # fmt: skip
    g.row("Tokens")
    g.add(timeseries("Tokens per minute by deployment and agent", [prom(f"sum by (deployment, agent) (rate(cg_llm_tokens{{{SVC_NAME}}}[$__rate_interval])) * 60", "{{deployment}} · {{agent}}")],
                     stack=True, unit="short"), 12, 8)  # fmt: skip
    g.add(bargauge("Tokens by agent and kind (selected range)", f"sum by (agent, kind) (increase(cg_llm_tokens{{{SVC_NAME}}}[$__range]))",
                   "{{agent}} · {{kind}}", decimals=0), 12, 8)  # fmt: skip
    g.row("Latency, rate limits and retrieval")
    g.add(timeseries("Model latency p50 / p95", [
        prom("histogram_quantile(0.50, sum by (le, deployment) (rate(cg_llm_latency_ms_bucket[$__rate_interval])))", "p50 {{deployment}}"),
        prom("histogram_quantile(0.95, sum by (le, deployment) (rate(cg_llm_latency_ms_bucket[$__rate_interval])))", "p95 {{deployment}}", ref="B")],
        unit="ms", th=T_LLM_P95), 8, 8)  # fmt: skip
    calls = "scalar(sum(rate(cg_llm_latency_ms_count[5m])) + (sum(rate(cg_llm_errors[5m])) or vector(0)))"
    g.add(timeseries("429 and timeout rate (share of model calls)", [prom(f"sum by (code) (rate(cg_llm_errors[5m])) / {calls}", "{{code}}")],
                     unit="percentunit", th=T_FAILURE, th_lines=True, desc="Failed model calls by cause (429 = rate limited, timeout, "
                     "content_filter, other) as a share of all model calls, last 5 minutes."), 8, 8)  # fmt: skip
    g.add(timeseries("RAG latency p95 and empty-result rate", [
        prom("histogram_quantile(0.95, sum by (le) (rate(cg_rag_latency_ms_bucket[$__rate_interval])))", "p95 latency"),
        prom("(sum(rate(cg_rag_empty[$__rate_interval])) or vector(0)) / sum(rate(cg_rag_latency_ms_count[$__rate_interval]))", "empty-result rate", ref="B")],
        unit="ms", desc="p95 retrieval latency (left axis) and share of retrievals with no knowledge-base hits (right axis)."), 8, 8)  # fmt: skip
    g.panels[-1]["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": "empty-result rate"}, "properties": [
        {"id": "unit", "value": "percentunit"}, {"id": "custom.axisPlacement", "value": "right"}, {"id": "max", "value": 1}]})  # fmt: skip
    g.row("Per-scan token budget (Phase 18: MAX_TOKENS_PER_SCAN, all agents together)")
    g.add(timeseries("Tokens per scan vs budget", [
        prom("histogram_quantile(0.95, sum by (le) (rate(cg_scan_tokens_bucket[$__rate_interval])))", "p95 tokens per scan"),
        prom("max(cg_scan_tokens_sum / cg_scan_tokens_count)", "average (since start)", ref="B"),
        prom("$scan_token_budget", "budget", ref="C")],
        unit="short", desc="Tokens one scan spent across scanner, validator, report and report validator. A scan that "
        "reaches the budget is stopped and fails closed with BUDGET_EXCEEDED."), 16, 7)  # fmt: skip
    g.add(stat("Scans stopped by the token budget", 'sum(increase(cg_errors_total{code="BUDGET_EXCEEDED", component="orchestrator"}[$__range]))',
               th=T_COUNT_WARN, desc="Runs that failed closed with BUDGET_EXCEEDED in the selected range."), 8, 7)  # fmt: skip
    return dashboard("cg-llm", "CodeGuardian · 3 LLM Usage and Cost",
                     "Tech lead and finance: tokens, estimated cost, budget, model latency and rate limits.", g,
                     [v_service("label_values(cg_llm_tokens, service_name)")] + PRICES)  # fmt: skip


# ------------------------------------------------------------------ 4. PR Gate and Quality
RUNS = '{service="orchestrator", repository=~"$repository"} | json'


def pr_gate() -> dict:
    g = Grid()
    header(g)
    g.row("Gate decisions")
    decisions = ["approve", "warn", "block", "fail_closed", "override"]
    g.add(stat("PRs scanned (selected range)", 'sum(increase(cg_scans_total{mode="pr"}[$__range]))', th=steps((None, BLUE))), 6, 5)  # fmt: skip
    g.add(stat("Overrides (selected range)", 'sum(increase(cg_pr_decisions{decision="override"}[$__range]))',
               th=T_COUNT_WARN, desc="Reviewer overrides of a block. Each needs a reason, user and timestamp."), 6, 5)  # fmt: skip
    g.add(stat("p95 time to decision", "histogram_quantile(0.95, sum by (le) (increase(cg_pr_time_to_decision_ms_bucket[$__range])))",
               unit="ms", th=T_SCAN_P95, no_value="–", desc="Time from scan start to the gate decision (target under 5 min)."), 6, 5)  # fmt: skip
    g.add(stat("False-positive feedback rate", "(sum(increase(cg_feedback_total{type=\"false_positive\"}[$__range])) or vector(0)) / sum(increase(cg_findings_total[$__range]))",
               unit="percentunit", decimals=1, th=T_FAILURE, no_value="–",
               desc="Findings developers marked false positive, as a share of findings reported."), 6, 5)  # fmt: skip
    g.add(piechart("Decisions (selected range)", "sum by (decision) (increase(cg_pr_decisions[$__range]))", "{{decision}}",
                   colours=decisions), 8, 8)  # fmt: skip
    g.add(timeseries("Decisions over time", [prom("sum by (decision) (increase(cg_pr_decisions[$__rate_interval]))", "{{decision}}")],
                     bars=True, stack=True, colours=decisions), 8, 8)  # fmt: skip
    g.add(timeseries("Time to decision p50 / p95", [
        prom("histogram_quantile(0.50, sum by (le) (rate(cg_pr_time_to_decision_ms_bucket[$__rate_interval])))", "p50", exemplar=True),
        prom("histogram_quantile(0.95, sum by (le) (rate(cg_pr_time_to_decision_ms_bucket[$__rate_interval])))", "p95", ref="B")],
        unit="ms", th=T_SCAN_P95, th_lines=True), 8, 8)  # fmt: skip
    g.add(table("Decisions by repository (from run logs)", [loki(
        f'sum by (repository, decision) (count_over_time({RUNS} | event="scan.completed" or event="scan.failed" | decision!="" [$__range]))',
        instant=True)], ds=LOKI, desc="Filter with the Repository variable.",
        transformations=[{"id": "labelsToFields", "options": {"mode": "columns"}},
                         {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value #A": "runs"}}}]), 8, 8)  # fmt: skip
    g.add(logs("Overrides with reason", f'{RUNS} | event="scan.completed" and override="true" | line_format "{{{{.repository}}}} PR #{{{{.pr_number}}}} approved by {{{{.override_user}}}}: {{{{.override_reason}}}}"',
               desc="Every override, who made it and why (also stored in Cosmos with a timestamp)."), 16, 8)  # fmt: skip
    g.row("Findings")
    sev = ["critical", "major", "minor", "info"]
    cat = ["vulnerability", "bug", "error", "code_smell"]
    g.add(bargauge("Findings by severity", "sum by (severity) (increase(cg_findings_total[$__range]))", "{{severity}}",
                   colours=sev, decimals=0), 6, 8)  # fmt: skip
    g.add(bargauge("Findings by category", "sum by (category) (increase(cg_findings_total[$__range]))", "{{category}}",
                   colours=cat, decimals=0), 6, 8)  # fmt: skip
    g.add(timeseries("New vs fixed findings per run", [
        loki(f'sum(sum_over_time({RUNS} | event="scan.completed" and mode="full" | unwrap new_findings [$__interval]))', "new"),
        loki(f'sum(sum_over_time({RUNS} | event="scan.completed" and mode="full" | unwrap fixed_findings [$__interval]))', "fixed", ref="B")],
        ds=LOKI, bars=True, desc="Full scans only: findings not seen in the previous run vs deterministic findings "
        "that disappeared (PR scans never mark anything fixed)."), 12, 8)  # fmt: skip
    g.add(table("Top vulnerable files (latest scans)", [loki(
        f'topk(10, max by (repository, file_path) (max_over_time({RUNS} | event="report.file" | unwrap vulnerabilities [$__range])))', instant=True, ref="A"),
        loki(f'topk(10, max by (repository, file_path) (max_over_time({RUNS} | event="report.file" | unwrap findings [$__range])))', instant=True, ref="B")],
        ds=LOKI, desc="Files with the most vulnerabilities (then most findings) in one scan, per repository.",
        transformations=[{"id": "merge", "options": {}},
                         {"id": "organize", "options": {"excludeByName": {"Time": True},
                                                        "renameByName": {"Value #A": "vulnerabilities", "Value #B": "findings"}}},
                         {"id": "sortBy", "options": {"sort": [{"field": "vulnerabilities", "desc": True}]}}]), 24, 9)  # fmt: skip
    return dashboard("cg-gate", "CodeGuardian · 4 PR Gate and Quality",
                     "Tech lead and managers: what did the gate decide, how fast, and what is it finding?", g,
                     [v_repository()])  # fmt: skip


# ------------------------------------------------------------------ 5. Errors and Logs
def errors_logs() -> dict:
    g = Grid()
    header(g)
    g.row("What failed?")
    g.add(stat("Classified errors (selected range)", 'sum(increase(cg_errors_total{component=~"$service"}[$__range]))',
               th=T_COUNT_BAD, decimals=0, desc="All errors by taxonomy code (monitoring/error_catalogue.md)."), 6, 5)  # fmt: skip
    g.add(stat("Failed or incomplete scans", 'sum(increase(cg_scans_total{status!="ok"}[$__range]))', th=T_COUNT_BAD,
               decimals=0), 6, 5)  # fmt: skip
    g.add(stat("Webhook signature failures", 'sum(increase(cg_webhook_events{outcome="bad_signature"}[$__range]))',
               th=T_COUNT_BAD, decimals=0, desc="Webhooks rejected because X-Hub-Signature-256 did not verify."), 6, 5)  # fmt: skip
    g.add(stat("ERROR log lines", 'sum(count_over_time({service=~"$service", level=~"ERROR|CRITICAL"}[$__range]))',
               ds=LOKI, th=T_COUNT_BAD, decimals=0), 6, 5)  # fmt: skip
    g.add(timeseries("Errors by code and service", [prom('sum by (code, component) (increase(cg_errors_total{component=~"$service"}[$__rate_interval])) > 0', "{{code}} · {{component}}")],
                     bars=True, stack=True, desc="Query q11. Look the code up in the error catalogue."), 12, 9)  # fmt: skip
    g.add(table("Errors by code and service (selected range)", [prom('sum by (code, component) (increase(cg_errors_total{component=~"$service"}[$__range])) > 0', instant=True, fmt="table")],
                transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value": "errors", "component": "service"}}}],
                sort="errors", overrides=[{"matcher": {"id": "byName", "options": "errors"},
                                           "properties": [{"id": "decimals", "value": 0}]}]), 12, 9)  # fmt: skip
    g.row("Why? Failed runs and exceptions")
    failed = ('{service="orchestrator", repository=~"$repository"} | json | event="scan.failed" or complete="false" '
              '| line_format "{{.repository}} {{.mode}} {{.status}} {{.error_code}} at {{.failed_step}} ({{.duration_ms}} ms) scan={{.scan_id}}"')  # fmt: skip
    g.add(logs("Failed and incomplete scans (open a line: TraceID link to Tempo)", failed,
               desc="Query q10/q13. Expand a line and click the trace_id link to see the full trace."), 14, 9)  # fmt: skip
    g.add(table("Top exceptions", [loki('topk(10, sum by (service, exception_type) (count_over_time({container=~".+", service=~"$service"} | json | exception_type != "" [$__range])))', instant=True)],
                ds=LOKI, sort="count", transformations=[{"id": "labelsToFields", "options": {"mode": "columns"}},
                                                        {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value #A": "count"}}}]), 10, 9)  # fmt: skip
    g.add(timeseries("Webhook events by outcome", [prom("sum by (outcome) (increase(cg_webhook_events[$__rate_interval]))", "{{outcome}}")],
                     bars=True, stack=True, colours=()), 8, 8)  # fmt: skip
    g.add(timeseries("ERROR log lines by service", [loki('sum by (service) (count_over_time({service=~"$service", level=~"ERROR|CRITICAL"}[$__interval]))', "{{service}}")],
                     ds=LOKI, bars=True, stack=True), 16, 8)  # fmt: skip
    g.row("Security")
    g.add(stat("Prompt-injection attempts", 'sum(increase(cg_security_events{kind="prompt_injection"}[$__range]))',
               th=T_COUNT_WARN, desc="Text in scanned code that addresses an AI reviewer. Reported, never obeyed."), 6, 8)  # fmt: skip
    g.add(logs("Security events (file, line, pattern; open a line for its scan and trace)",
               '{service="scanner-agent"} | json | event="security.prompt_injection" | line_format "{{.pattern}} at {{.file_path}}:{{.line}} scan={{.scan_id}}"'),
          18, 8)  # fmt: skip
    g.row("Logs")
    g.add(logs("Recent ERROR logs", '{service=~"$service", level=~"ERROR|CRITICAL"}'), 24, 9)
    g.add(logs("Log search by scan id (type a scan id in the Scan id box)",
               '{container=~".+"} | scan_id!="" | scan_id=~"${scan_id}.*" | json | line_format "{{.service}} {{.level}} {{.event}} {{.step}}{{.tool}} {{.error_code}} {{.duration_ms}}"',
               desc="Query q4: every log line of one scan from all services, newest first."), 24, 10)  # fmt: skip
    return dashboard("cg-errors", "CodeGuardian · 5 Errors and Logs",
                     "Everyone debugging: what failed in the last hour, why, and for which repository?", g,
                     [v_service(), v_repository(), v_text("scan_id", "Scan id", "")])  # fmt: skip


# ------------------------------------------------------------------ 6. SLOs and Alerts (Phase 17)
# (title, SLI query, target, window, description). Prometheus SLIs are recording rules in
# monitoring/prometheus/rules/slo.rules.yml; the report SLI comes from run logs.
REPORT_OK = (
    '{service="orchestrator"} | json | event="scan.completed" and build_count >= 1 and build_count <= 2'
)
REPORT_ALL = '{service="orchestrator"} | json | (event="scan.completed" and build_count >= 1) or failed_step="validate_report"'
SLOS = [
    (
        "Orchestrator availability",
        "cg:sli_orchestrator_availability:ratio_30d",
        0.99,
        "30 d",
        "Successful /health probes.",
        PROM,
    ),
    (
        "PR decisions within 5 min",
        "cg:sli_pr_decision_in_time:ratio_30d",
        0.95,
        "30 d",
        "Gate decisions delivered in under 5 minutes.",
        PROM,
    ),
    (
        "Scans without system error",
        "cg:sli_scans_ok:ratio_7d",
        0.95,
        "7 d",
        "Scans that finished ok (not failed, timed out or incomplete).",
        PROM,
    ),
    (
        "Reports valid on 1st or 2nd attempt",
        f"sum(count_over_time({REPORT_OK} [7d])) / sum(count_over_time({REPORT_ALL} [7d]))",
        0.98,
        "7 d",
        "Reports approved by the Report Validator within two builds (from run logs).",
        LOKI,
    ),
    (
        "LLM calls succeeding",
        "cg:sli_llm_success:ratio_7d",
        0.99,
        "7 d",
        "Model calls that succeeded, retries included.",
        PROM,
    ),
]


def slos_alerts() -> dict:
    g = Grid()
    header(g)
    g.row("Service level objectives (spec 7.8): SLI vs target")
    for title, expr, target, window, desc, ds in SLOS:
        th = steps((None, RED), (target - (1 - target), AMBER), (target, GREEN))  # amber: within one budget
        g.add(stat(f"{title} ({window}, target {target:.0%})", expr, unit="percentunit", decimals=2, th=th, ds=ds,
                   no_value="–", desc=f"{desc} Green: at or above the {target:.0%} target."), 5 if title != SLOS[-1][0] else 4, 5)  # fmt: skip
    g.row("Error budget left (1 = untouched, 0 = spent, below 0 = SLO broken)")
    for title, expr, target, _window, _, ds in SLOS:
        budget = f"1 - (1 - ({expr})) / {1 - target:.4f}"
        g.add(stat(f"{title}: budget left", budget, unit="percentunit", decimals=0, ds=ds, no_value="–",
                   th=steps((None, RED), (0, AMBER), (0.25, GREEN))), 5 if title != SLOS[-1][0] else 4, 4)  # fmt: skip
    g.row("Alerts")
    al = {"type": "alertlist", "title": "Alert rules (firing and pending first)", "description": "Grafana-managed rules "
          "from monitoring/grafana/build_alerts.py. Each links to its runbook entry and dashboard panel.",
          "options": {"viewMode": "list", "groupMode": "default", "groupBy": [], "maxItems": 20, "sortOrder": 1,
                      "dashboardAlerts": False, "alertName": "", "alertInstanceLabelFilter": "", "folder": None,
                      "datasource": "grafana", "showInstances": True,
                      "stateFilter": {"firing": True, "pending": True, "noData": False, "normal": True, "error": True}}}  # fmt: skip
    g.add(al, 10, 12)
    g.add(logs("Alert deliveries (contact point: alert-sink webhook)",
               '{service="alert-sink"} | json | event="alert.received" | line_format "{{.status}} {{.severity}} {{.alertname}} {{.alert_service}}{{.code}} - {{.summary}}"',
               desc="Every notification Grafana delivered to the webhook, firing and resolved."), 14, 12)  # fmt: skip
    return dashboard("cg-slo", "CodeGuardian · 6 SLOs and Alerts",
                     "Are we meeting our objectives, how much error budget is left, and what is alerting?", g,
                     [v_service()])  # fmt: skip


BUILDERS = [platform_health, agent_performance, llm_usage, pr_gate, errors_logs, slos_alerts]


def build() -> dict[str, str]:
    out: dict[str, str] = {}
    for b in BUILDERS:
        d = b()
        # Hidden price variables so the header's cost-based tiles resolve on every dashboard.
        names = {v["name"] for v in d["templating"]["list"]}
        d["templating"]["list"] += [v | {"hide": 2} for v in PRICES if v["name"] not in names]
        out[f"{d['uid']}.json"] = json.dumps(d, indent=2) + "\n"
    return out


def main() -> int:
    files = build()
    if "--check" in sys.argv:
        stale = [n for n, s in files.items() if not (OUT / n).exists() or (OUT / n).read_text() != s]
        if stale:
            print("out of date:", ", ".join(stale), "- run python monitoring/grafana/build_dashboards.py")
        return 1 if stale else 0
    OUT.mkdir(exist_ok=True)
    for n, s in files.items():
        (OUT / n).write_text(s, encoding="utf-8", newline="\n")
        print("wrote", OUT / n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
