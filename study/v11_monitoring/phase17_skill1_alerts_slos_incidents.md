# Phase 17 (v1.1) · Skill 1: Alerts, SLOs and Incident Response

> **Where this skill is used in CodeGuardian**
> - **Phase 17** (main use): 12 Grafana-managed alert rules (the 11 of spec 7.7 plus "Critical error code"), a webhook contact point, SLO recording rules and tiles (spec 7.8), a runbook entry per alert (7.11), and a 4-scenario fault-injection drill with a post-incident review.
> - **Phase 18**: the per-scan token budget (`BUDGET_EXCEEDED`) feeds the existing "Token budget exceeded" and "Critical error code" alerts.
> - **Phase 19**: the live demo injects a fault, the alert fires, and the runbook is followed.
>
> **Files involved:**
> - Alerts as code: `monitoring/grafana/build_alerts.py` → `monitoring/grafana/provisioning/alerting/codeguardian.yaml` (rules, contact point, notification policy).
> - Contact point: `monitoring/alert_sink/sink.py` (service `alert-sink` in `docker-compose.yml`, port 9096).
> - SLIs: `monitoring/prometheus/rules/slo.rules.yml` (loaded via `rule_files` in `prometheus.yml`); dashboard "6 SLOs and Alerts" (`slos_alerts()` in `build_dashboards.py`).
> - Runbook: `monitoring/runbook.md`. Drill report: `monitoring/drills/2026-12-16-drill.md`.
> - Tests: `tests/test_alerts.py`.
>
> **Prerequisites:** Phases [13](phase13_skill1_otel_prometheus_tempo_grafana.md), [14](phase14_skill1_structured_logging_loki.md), [15](phase15_skill1_error_tracking.md) and [16](phase16_skill1_grafana_dashboards.md).
>
> **Estimated study time:** 6 to 8 hours.
>
> **Learning objectives.** By the end you can:
> 1. Turn a written alert condition ("more than 3 failed scans in 30 minutes") into a correct PromQL or LogQL rule with the right window, `for` duration and no-data behaviour.
> 2. Explain Grafana-managed alerting: queries, reduce and math expressions, pending and firing states, contact points, notification policies, grouping.
> 3. Define SLIs and SLOs, compute them with recording rules, and read an error budget.
> 4. Write a runbook entry that leads from an alert to the fix.
> 5. Run a fault-injection drill, measure time to detect and to recover, and write a blameless post-incident review.

---

## 1. Why this skill exists

The Phase 16 dashboards only help when someone is looking at them. Nobody watches a dashboard at 2 a.m., or while presenting. Alerts turn "someone might notice" into "the right person is told within minutes, with a link to what to do".

Bad alerting is as harmful as none. An alert that fires constantly (like the 550 harmless MCP ERROR lines found in Phase 16 would have caused) teaches people to ignore alerts. So every rule here is:
- **symptom-based** where possible (scans fail, PRs are blocked, a service is down), rather than every cause;
- **actionable**: each has a runbook entry, with Confirm, Mitigate, Verify and Escalate steps;
- **tested**: the drill proves it fires, and the unit tests prove it is well formed.

---

## 2. Level 1 · Concepts

### 2.1 Alert anatomy (Grafana-managed)

```
query (PromQL/LogQL) ──▶ reduce (last value per series) ──▶ math condition ($A > 3) ──▶ state
                                                                    │
   Normal ──(condition true)──▶ Pending ──(true for `for`)──▶ Firing ──▶ notification policy ──▶ contact point
      ▲                                                          │
      └────────────────────(condition false)──── Resolved ◀──────┘   (a "resolved" notification is sent too)
```

- **One alert instance per series.** "Service down" returns one series per down service, so `analysis-mcp` and `repo-mcp` would be two alerts with their own labels.
- **`for`:** how long the condition must hold before firing. It filters blips at the cost of slower detection.
- **No data / error states:** `noDataState: OK` (no data means nothing happened; our counters are primed and the probes always report). `execErrState: Error`: a broken query shows as an error and is never silently "OK".
- **Labels** (`severity`, `team`, `service`, `code`) route and group notifications. **Annotations** (`summary`, `runbook_url`, dashboard panel) tell the human what to do.

### 2.2 Severity

| Severity | Meaning | CodeGuardian examples |
|---|---|---|
| sev1 | act now | Service down, Container instability |
| sev2 | within the hour; PRs are affected | Scans failing, Gate fail-closed spike, Webhook anomaly, High failure rate, Critical error code |
| sev3 | next working day | Scan duration degraded, LLM throttling, budgets, Exception spike |

### 2.3 SLI, SLO, error budget

- **SLI** (indicator): a ratio of good events to all events, for example scans that finished ok ÷ all scans.
- **SLO** (objective): the target for the SLI over a window, for example ≥ 95 % over 7 days.
- **Error budget:** the allowed badness, 1 − target. With 95 %, 5 of every 100 scans may fail. **Budget left** = 1 − (1 − SLI) / (1 − target): 100 % is untouched, 0 % is spent, negative means the SLO is broken.

The budget turns reliability into a decision. With budget left, ship features; with it spent, fix reliability first.

### 2.4 Detection and recovery metrics

- **TTD** (time to detect): fault → the first alert notification. Spec SLO: ≤ 5 minutes in a drill.
- **TTR** (time to recover): detection → service healthy again.

Both are measured in the drill (Section 5).

---

## 3. Level 2 · How it works in the code

### 3.1 The 12 rules

| Rule | Query (simplified) | Fires when | `for` | Sev |
|---|---|---|---|---|
| High failure rate | server-span errors ÷ requests per service, 5 m, only services with traffic | > 5 % | 5 m | 2 |
| Scan duration degraded | `histogram_quantile(0.95, …cg_scan_duration_ms_bucket[15m])` | > 300 000 ms | 1 m | 3 |
| Scans failing | `sum(increase(cg_scans_total{status=~"failed\|timeout"}[30m]))` | > 3 | 0 | 2 |
| Container instability | restarts in 15 m > 3, or readiness probe = 0, per service | any | 2 m | 1 |
| Service down | `probe_success{job="availability"} == 0` per service | any | 1 m | 1 |
| LLM throttling | 429s ÷ model calls, 10 m | > 10 % | 5 m | 3 |
| Token budget exceeded | tokens in 24 h; `BUDGET_EXCEEDED` in 1 h | > 2 000 000, or > 0 | 0 | 3 |
| Webhook anomaly | `increase(cg_webhook_events{outcome="bad_signature"}[10m])` | > 5 | 0 | 2 |
| Gate fail-closed spike | `increase(cg_pr_decisions{decision="fail_closed"}[30m])` | > 2 | 0 | 2 |
| Exception spike | LogQL: exceptions in 15 m vs 24 h ÷ 96 | > 3× baseline and ≥ 5 | 0 | 3 |
| Cost budget | estimated LLM spend in 30 d ÷ 20 USD | ≥ 80 % | 0 | 3 |
| Critical error code | `increase(cg_errors_total{code=~"CONFIG_ERROR\|A2A_…\|SCAN_TIMEOUT\|BUDGET_EXCEEDED"}[10m])` | > 0 | 0 | 2 |

Why the windows matter:
- **Counting rules** ("more than 3 in 30 minutes") put the window in the query (`increase(...[30m])`) and use `for: 0`. Adding a `for` would only delay them.
- **Rate rules** ("5 % for 5 minutes") use a window and a `for`.
- **"p95 above target for 15 minutes"** is written as the p95 *of the last 15 minutes*, plus a 1-minute `for`. A `for: 15m` on a 5-minute p95 would take at least 15 minutes to detect.

### 3.2 Alerts as code

`build_alerts.py` holds each rule as one `Rule(...)` line: title, severity, summary template, runbook anchor, queries, condition, `for`, and the dashboard panel title. It generates the verbose Grafana JSON: for each query a raw query, a `reduce` (last, drop non-numbers), and one `math` condition named `FIRE`.

The panel link is resolved **by title** from the dashboard generator, so a layout change can't break it. (Grafana refuses a rule with `__dashboardUid__` but no `__panelId__`; that crash-looped Grafana once during this phase.)

`tests/test_alerts.py` checks:
- the file is current;
- all 11 spec alerts exist;
- every rule has a severity, a summary and a runbook anchor that exists in `runbook.md`;
- `execErrState` is `Error`;
- the math only refers to queries that exist;
- every dashboard panel link points to a real panel.

### 3.3 Contact point and routing

- **Contact point** `codeguardian-webhook` → `http://alert-sink:8080/alerts`.
- **Policy:** group by folder and alert name; `group_wait 10s` (first notification quickly), `group_interval 1m` (new instances of a firing group), `repeat_interval 4h` (reminders).
- **`alert-sink`** (standard library only, read-only mounted script, non-root) logs each alert as one JSON line `event: alert.received`. Alloy ships it to Loki, so deliveries appear next to the logs that caused them and on the SLO dashboard. `GET /alerts` returns the last 100 for the drill. It keeps the labels it needs (`alertname`, `severity`, `service`, `code`, `component`) and the summary, not the whole payload.
- **Email, Teams or Discord:** add a receiver to `build()` in `build_alerts.py` once an SMTP server or a webhook URL is available (secrets via environment variables, never in the file).

### 3.4 SLO recording rules

| SLO (spec 7.8) | Recording rule / source | Target | Window |
|---|---|---|---|
| Orchestrator availability | `avg_over_time(probe_success{job="availability",service="orchestrator"}[30d])` | 99 % | 30 d |
| PR decisions within 5 min | `increase(…time_to_decision_ms_bucket{le="300000"}[30d]) / increase(…_count[30d])` | 95 % | 30 d |
| Scans without system error | ok scans ÷ all scans | 95 % | 7 d |
| Reports valid on 1st or 2nd build | Loki: `scan.completed` with `build_count` 1–2 ÷ all runs that reached validation | 98 % | 7 d |
| LLM calls succeeding | 1 − final errors ÷ (calls + final errors); 429s are retried, so they're excluded | 99 % | 7 d |
| Time to detect (drill) | measured per drill | ≤ 5 min | per drill |

Recording rules compute the expensive 30-day ratios once a minute, so the dashboard and any future SLO alert read one cheap series.

**Trap found here:** the OpenTelemetry exporter writes histogram bounds as `le="300000.0"`, so `le="300000"` matched nothing. The rule now uses `le=~"300000(\\.0)?"`. Always check label values (`/api/v1/label/le/values`) before writing a bucket matcher.

---

## 4. Level 3 · Production depth

### 4.1 Symptoms over causes, and the noise budget

Most rules watch what users feel: scans failing, PRs blocked, a service down. Cause alerts ("Critical error code") are limited to codes the taxonomy says need a human. Remove or tune a rule that fires without anyone needing to act. Each false page costs trust.

### 4.2 What the drill teaches about rule design

- **A timeout makes scans faster, not slower.** Lowering the time budget (drill 4) does **not** fire "Scan duration degraded", because timed-out scans end early. The failure is caught by "Scans failing" and "Critical error code: SCAN_TIMEOUT". One symptom can hide another; alert on outcomes as well as latency.
- **Counting windows keep firing after recovery.** "Scans failing" looks back 30 minutes, so it resolves up to 30 minutes after the fix. That's expected; the runbook says to confirm recovery with a new scan, not by waiting for "resolved".
- **One fault, several alerts.** A stopped container fires "Service down" and "Container instability". Grouping by alert name keeps this to two notifications rather than one per evaluation.

### 4.3 Multi-window burn-rate alerts (next step)

Production SLO alerting usually pages on the **burn rate**: how fast the budget is being spent. For example, a 1-hour and a 5-minute window both burning faster than 14.4× (which would spend 2 % of a 30-day budget in an hour). The recording rules make this a small addition:

```promql
(1 - avg_over_time(probe_success{job="availability",service="orchestrator"}[1h])) / (1 - 0.99) > 14.4
and
(1 - avg_over_time(probe_success{job="availability",service="orchestrator"}[5m])) / (1 - 0.99) > 14.4
```

This isn't enabled, because a local laptop stack has too little traffic for meaningful burn rates. Note it as future work.

### 4.4 Blameless post-incident reviews

A review records the timeline, impact, detection, root cause and follow-ups, and asks "how did the system let this happen?" rather than "who did it?". The drill report in `monitoring/drills/` uses the runbook's incident template.

---

## 5. Level 4 · Hands-on: the fault-injection drill (16 Dec 2026)

Full report: [monitoring/drills/2026-12-16-drill.md](../../monitoring/drills/2026-12-16-drill.md).

### Setup

```powershell
python monitoring/grafana/build_alerts.py          # 12 rules + contact point + policy
docker compose up -d alert-sink                    # the webhook receiver
docker compose restart prometheus grafana          # load recording rules and alerting
```
Check: Grafana → Alerting → Alert rules: 12 rules, all *Normal*, health *ok*. Prometheus → Status → Rules: 4 SLI rules *ok*. `curl http://localhost:9096/alerts` → `[]`.

### The four scenarios (spec 7.11)

| # | Inject | Expected signal | Delivered (time to detect) |
|---|---|---|---|
| 1 | `docker compose stop analysis-mcp`, then 3 PR scans | tool errors, PRs fail closed, alert | Service down 2 m 2 s; Container instability 2 m 54 s; on the re-run, Gate fail-closed spike 2 m 31 s |
| 2 | validator-agent with `CHAT_DEPLOYMENT=does-not-exist`, 2 scans | LLM errors, failed scans with a code, exception spike | Critical error code `CONFIG_ERROR` 1 m 59 s; Exception spike 59 s |
| 3 | 10 webhooks with a wrong signature | bad-signature counter and alert, no scans | Webhook anomaly 56 s (all 10 rejected with 401) |
| 4 | orchestrator `SCAN_TIMEOUT_SECONDS=20`, 4 scans | `SCAN_TIMEOUT`, alerts, fail-closed | Critical error code `SCAN_TIMEOUT` 1 m 48 s; Scans failing 1 m 51 s |

**Every alert arrived within 5 minutes (slowest: 3 min 28 s), so the detection SLO was met.** Every affected scan was blocked (fail closed) with the right error code. Recovery took 3–17 s once the fault was removed, and "resolved" notifications followed about a minute later.

### What the drill found

1. **"Gate fail-closed spike" didn't fire in scenario 1.** An incomplete PR scan is blocked by the gate's policy ("fail closed: scan failed or incomplete"), but the metric counted it as an ordinary `block`. Fixed in `_save_run` (an incomplete PR scan is now `fail_closed`), covered by a regression test, and the re-run fired the alert in 2 m 31 s. *A drill tests the metrics as well as the alerts.*
2. **The alert receiver's log line had the wrong `service`.** The alert's label overwrote it. Fixed: logged as `alert_service`.
3. **"Scan duration degraded" stayed quiet in scenario 4,** because timed-out scans are shorter (see 4.2).

### Follow the runbook (scenario 2 as an example)

1. The notification says *"CONFIG_ERROR in validator-agent: 54 in 10 min"*, with a link to [runbook.md#critical-error-code](../../monitoring/runbook.md#critical-error-code).
2. **Confirm:** Errors and Logs → *Errors by code and service* shows `CONFIG_ERROR · validator-agent`. *Failed and incomplete scans* shows `failed CONFIG_ERROR at validate_findings`. *Top exceptions* shows `OpenAIModelNotFoundError`. `curl localhost:8202/ready` (validator-agent) returns `CONFIG_ERROR`.
3. **Mitigate:** the catalogue row for `CONFIG_ERROR` says "fix the setting, don't retry". Correct `CHAT_DEPLOYMENT` and recreate the container.
4. **Verify:** `/ready` 200, a new scan completes, and the alert resolves once its 10-minute window has passed.

### Read the SLOs

Dashboard **6 SLOs and Alerts** after the drill: orchestrator availability 97.41 % (target 99 %, budget −159 %) and scans without system error 61.4 % (target 95 %, budget −672 %). Both are broken, honestly, by tonight's Docker outage and by the drills themselves. LLM success 99.45 % (budget 45 % left); PR decisions in time and report validity 100 %.

---

## 6. Exercises

1. Add the multi-window burn-rate alert from 4.3 for "Scans without system error". Which recording rule would you add first?
2. "Scans failing" uses `> 3`. With `increase()` extrapolation, can exactly 3 failures fire it? Test with Prometheus' graph view.
3. Add a Discord or Teams receiver to `build_alerts.py` that reads its URL from an environment variable, and explain how Grafana interpolates environment variables in provisioning files.
4. Write the missing "no webhook events for the expected period on an active repository" rule. What makes it noisy on a laptop?
5. Change "Scan duration degraded" to fire within 2 minutes of a slowdown. What do you trade away?

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Grafana restarting after editing alerts | invalid provisioning file (for example `__dashboardUid__` without `__panelId__`) | `docker compose logs grafana`, fix the generator, re-run |
| Rule health `error` | the query fails | Alerting → rule → *Query and conditions*; run the query in Explore |
| Rule never fires | wrong label value (for example `le="300000"`), or the series never existed (prime counters) | check `/api/v1/series`, `/api/v1/label/<name>/values` |
| Firing but no notification | policy or contact point | Alerting → Contact points → *Test*; `docker compose logs alert-sink` |
| Alert keeps firing after the fix | the counting window still contains the failures | wait the window out; confirm with a new scan |
| SLI tile "–" | no events in the window (for example no PR decisions) | expected; generate traffic |

---

## 8. Self-check quiz

1. Why does "Scans failing" use `for: 0s` but "High failure rate" `for: 5m`?
2. What do `noDataState: OK` and `execErrState: Error` mean, and why that choice here?
3. Calculate the budget left for an SLI of 97.3 % with a 99 % target.
4. Why did "Scan duration degraded" not fire in drill 4, and which rules caught it?
5. What does `group_wait` change for time to detect?
6. Why does the LLM success SLI exclude 429s?
7. Name the four parts of a runbook entry.

<details><summary>Answers</summary>

1. The counting window is in the query ("more than 3 in 30 min"), so waiting longer only delays detection. A rate needs to persist to be more than a blip.
2. No data counts as normal, because counters are primed and probes always report, so silence means nothing happened. A query error becomes a visible Error state, never a silent OK.
3. 1 − (1 − 0.973) / (1 − 0.99) = 1 − 0.027 / 0.01 = −1.7: the budget is overspent 2.7 times and the SLO is broken.
4. Timed-out scans end early, so the p95 drops. "Scans failing" and "Critical error code (SCAN_TIMEOUT)" fired.
5. It's the wait before the first notification of a new group: a lower value means faster detection but less batching.
6. A 429 is retried; the call usually succeeds afterwards. Only final failures break the user-visible call.
7. Confirm, Mitigate, Verify, Escalate.
</details>

---

## 9. Further reading

- Grafana: [Alerting fundamentals](https://grafana.com/docs/grafana/latest/alerting/fundamentals/), [File provisioning for alerting](https://grafana.com/docs/grafana/latest/alerting/set-up/provision-alerting-resources/file-provisioning/).
- Google SRE Book, chapters *Service Level Objectives* and *Monitoring Distributed Systems*. SRE Workbook, *Alerting on SLOs* (multi-window burn rates).
- Rob Ewaschuk, *My Philosophy on Alerting* (symptoms over causes).
- PagerDuty, *Incident Response* documentation (roles, blameless reviews).

## 10. Next step

[Phase 18](README.md): hardening and the evaluation re-run (per-scan token budget, prompt-injection security event, telemetry hygiene test).
