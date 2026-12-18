# Phase 20 (v1.2) · Skill 1: The ELK Stack (Elasticsearch, Logstash, Kibana, Beats, APM, ElastAlert2)

> **Where this skill is used in CodeGuardian**
> - All monitoring and observability since v1.2: logs, traces, metrics, uptime probes, host metrics, dashboards and alerts.
> - It **replaces** Prometheus, Tempo, Loki, Grafana Alloy, Grafana, the blackbox exporter and node-exporter (v1.1, kept at git tag `v1.1-grafana-stack`).
>
> **Files involved:**
> - Compose: `docker-compose.yml` (services `elasticsearch`, `es-setup`, `kibana`, `kibana-setup`, `logstash`, `filebeat`, `apm-server`, `metricbeat`, `heartbeat`, `elastalert`, `otel-collector`, `alert-sink`).
> - Config: `monitoring/elk/` (`setup/es_setup.sh`, `logstash/pipeline/codeguardian.conf`, `filebeat.yml`, `apm-server.yml`, `metricbeat.yml`, `heartbeat.yml`), `monitoring/otel-collector.yaml`.
> - As code: `monitoring/elk/kibana/build_dashboards.py` → `codeguardian.ndjson`; `monitoring/elk/elastalert/build_rules.py` → `rules/*.yaml`; checkers `kibana/check_dashboards.py` and `queries/check_queries.py`.
> - Receiver: `monitoring/alert_sink/sink.py` (`from_elastalert`). Tests: `tests/test_elk.py`, `tests/test_alert_sink.py`.
>
> **Prerequisites:** [Phase 13 · Telemetry](phase13_skill1_otel_prometheus_tempo_grafana.md), [Phase 14 · Structured logging](phase14_skill1_structured_logging_loki.md), [Phase 17 · Alerts and SLOs](phase17_skill1_alerts_slos_incidents.md). The concepts there (three signals, log schema, SLIs, alert design) carry over unchanged.
>
> **Estimated study time:** 5 to 6 hours.

---

## 1. Why this skill exists

The course asks for the ELK stack. The question for this phase was: **can we swap the whole observability backend without touching the application?** We could, because the services were instrumented with open standards:
- traces and metrics leave every service as **OpenTelemetry (OTLP)**, so only the collector's exporter changed;
- logs are **one JSON object per line on stdout**, so only the shipper changed.

The rule for this phase: **use only free features** (Elastic's Basic licence and open-source tools). Where Kibana's feature needs a paid tier, a free alternative takes its place.

---

## 2. Level 1 · Concepts

### 2.1 What "ELK" means today

- **E**lasticsearch: a distributed search and analytics engine. It stores JSON documents in indices and answers full-text and aggregation queries.
- **L**ogstash: a pipeline that receives events, parses and enriches them, then writes them out.
- **K**ibana: the UI on top of Elasticsearch (Discover, dashboards, APM, Uptime).

Later Elastic added **Beats**, small single-purpose shippers (Filebeat for files, Metricbeat for metrics, Heartbeat for probes), and **APM Server**, which receives traces. "Elastic Stack" is the current name for all of it.

### 2.2 Every element: what it does, what it replaces, trade-offs

| Element | What it does here | Replaces (v1.1) | Trade-off |
|---|---|---|---|
| **Elasticsearch 8.19** | One store for logs, traces, metrics, probe results and alert history; data streams with 30-day retention | Loki, Tempo, Prometheus storage | Heavier (about 1.8 GB RAM here), needs `vm.max_map_count=262144`; in exchange: one query language and full-text search over everything |
| **Logstash** | Parses the JSON log line, maps fields to ECS, drops noise, masks secrets, adds `cg.cost_usd` | Alloy's processing stages | JVM, about 0.9 GB RAM; Elasticsearch ingest pipelines could do most of it, but Logstash is the "L" in ELK and keeps parsing out of the store |
| **Filebeat** | Reads every CodeGuardian container's log file and sends it to Logstash | Grafana Alloy (log collection) | Needs `json-file` logs (Docker Desktop's default `local` driver is binary) |
| **APM Server** | Receives OTLP traces and metrics from the OTel Collector; writes `traces-apm-*` and `metrics-apm.*` | Tempo (traces), Prometheus (app metrics) | The service map is paid; trace view, transactions and errors are free |
| **OpenTelemetry Collector** | Kept: receives OTLP from services, removes risky attributes, batches, exports to APM Server | (unchanged) | One extra hop, but services never depend on the backend |
| **Metricbeat** | Host (CPU, memory, disk, network) and container metrics | node-exporter, cAdvisor-style metrics | Inside a container on Docker Desktop it sees the Linux VM's filesystems, not Windows drives |
| **Heartbeat** | 18 HTTP monitors: `/health` every 10 s, `/ready` every 60 s | blackbox exporter | Results are documents, so availability is a simple count |
| **Kibana** | 7 dashboards, Discover, APM UI; read-only `viewer` user | Grafana | TSVB panels are generated as code; Lens is nicer to click but harder to generate |
| **ElastAlert2** (open source) | Runs 16 rules every minute against Elasticsearch, posts to `alert-sink` | Grafana alerting | Kibana alerting with Slack/webhook connectors needs Gold; ElastAlert2 is one more container but free and rules are files |
| **alert-sink** (ours) | Receives alerts, keeps them, forwards to Slack | (unchanged; now also accepts ElastAlert's flat payload) | |

**Paid features deliberately not used:** Kibana alert connectors (Gold), APM service map and anomaly detection (Platinum), Kibana SLOs (Platinum), machine-learning jobs.

### 2.3 Key Elasticsearch ideas

- **Document / index / mapping:** a log line is a JSON document; a mapping says each field's type. `keyword` is exact (filter, group by); `text` is analysed (full-text search); `long`/`float` are numbers.
- **Data stream:** an append-only alias over hidden, time-ordered indices (`logs-codeguardian-default` → `.ds-logs-codeguardian-default-2026.12.18-000001`). Naming is `type-dataset-namespace`, and Elasticsearch's built-in `logs-*-*` template applies automatically.
- **Component template `logs@custom`:** the official hook to extend that template. We use it for 30-day retention and explicit `cg.*` mappings.
- **ECS (Elastic Common Schema):** standard field names (`service.name`, `log.level`, `trace.id`, `event.action`). Kibana's APM and Logs UIs understand them, so a log line links to its trace.
- **Query languages:** KQL in the search bar (`cg.scan_id : "scan-…"`), Query DSL in JSON (what ElastAlert2 and our scripts send), **ES|QL** piped queries (`FROM … | WHERE … | STATS …`) for the query pack.

### 2.4 Mapping v1.1 concepts to ELK

| v1.1 | v1.2 |
|---|---|
| LogQL `{service="orchestrator"} \| json \| event="scan.failed"` | KQL `service.name : "orchestrator" and event.action : "scan.failed"` |
| TraceQL `{ name = "scan.run" }` | APM → Traces, or `traces-apm*` with `span.name : "scan.run"` |
| PromQL `increase(cg_errors_total[1h])` | ES\|QL `FROM logs-codeguardian-* \| WHERE cg.error_code IS NOT NULL \| STATS COUNT(*) BY cg.error_code` |
| `probe_success == 0` | Heartbeat documents `monitor.status : "down"` |
| Grafana alert rule (PromQL + `for:`) | ElastAlert2 rule (`frequency`, `spike`, `metric_aggregation`, `percentage_match`) |

---

## 3. Level 2 · How it works in the code

### 3.1 The data flow

```
services ──OTLP──▶ OTel Collector ──OTLP──▶ APM Server ──▶ Elasticsearch ◀── Kibana (7 dashboards, APM, Discover)
services ──stdout JSON──▶ docker json-file ──▶ Filebeat ──▶ Logstash ──▶ Elasticsearch
host + containers ──▶ Metricbeat ──▶ Elasticsearch          9 services ◀── Heartbeat ──▶ Elasticsearch
Elasticsearch ◀── ElastAlert2 (every minute) ──post2──▶ alert-sink ──▶ Slack
```

### 3.2 Logstash: parse, ECS, enrich, mask

From `monitoring/elk/logstash/pipeline/codeguardian.conf`:

```ruby
json { source => "message" target => "cg" skip_on_invalid_json => true }
mutate { rename => { "[cg][service]" => "[service][name]"  "[cg][trace_id]" => "[trace][id]" ... } }
if [log][logger] =~ /^(httpx|mcp\.client)/ and [log][level] == "INFO" { drop { } }   # noise
if [event][action] == "llm.call" { ruby { code => '... cost_usd = (in*2 + out*8) / 1e6 ...' } }
mutate { gsub => [ "message", "(?i)(api[_-]?key|secret|password|token)(\s*[=:]\s*)[^\s'\"]+", "\1\2****" ] }
```

Everything that is not ECS stays under `cg.*`. The output writes to the data stream `logs-codeguardian-default`.

### 3.3 One-shot setup containers

- `es-setup` (`setup/es_setup.sh`) runs after Elasticsearch is healthy. It sets the `kibana_system` password, creates the read-only `viewer` user, writes `logs@custom` (retention + `cg.*` mappings), and rolls the data stream over so new mappings apply.
- `kibana-setup` imports `codeguardian.ndjson` through `POST /api/saved_objects/_import?overwrite=true`.

Both are idempotent: re-running them (the VM deploy does) changes nothing that is already right.

### 3.4 Dashboards as code

`build_dashboards.py` writes 5 data views, 80 TSVB visualisations, 7 saved searches and 7 dashboards. Every service dashboard starts with the same four health tiles (scan failure rate, p95 scan duration, PR block rate, tokens per scan) with green/amber/red thresholds. `check_dashboards.py` sends every panel's query to Kibana's TSVB endpoint and reports errors and empty panels, so a wrong field name is caught before a demo.

### 3.5 Alerts as code

`build_rules.py` writes one YAML file per rule. Example (generated `rules/service-down.yaml`):

```yaml
name: Service down
type: frequency            # 5 failed liveness probes within 1 minute, per service
index: heartbeat-*
filter: [{query: {query_string: {query: "monitor.status:down AND tags:liveness"}}}]
num_events: 5
timeframe: {minutes: 1}
query_key: monitor.name
realert: {minutes: 10}     # no alert storms
alert: [post2]
http_post2_url: http://alert-sink:8080/alerts
http_post2_payload: {alertname: Service down, severity: sev1, summary: "{{monitor.name}} is not answering /health",
                     runbook_url: "monitoring/runbook.md#service-down", dashboard: cg-platform}
```

Rule types used: `frequency` (N events in a window), `spike` (exception rate ×3 vs the previous window), `metric_aggregation` (p95 duration, token sums, cost, host disk and memory), `percentage_match` (failed transactions). `alert-sink.from_elastalert()` turns the flat payload into the same alert shape Grafana used, with an **Open dashboard** link to Kibana.

---

## 4. Level 3 · Lessons from the migration

| Symptom | Cause | Fix |
|---|---|---|
| Filebeat shipped nothing | Docker Desktop's default `local` log driver is binary | `json-file` logging with rotation (`x-logging` anchor in compose) |
| Filebeat config error "id required" | The old `container` input is deprecated | `filestream` input with `id: container-${data.docker.container.id}` and the `container` parser |
| Metricbeat refused to start | 8.19 removed the `-system.hostfs` flag | `hostfs: "/hostfs"` in the module config |
| "PR decisions within 5 min: 6400 %" | A TSVB filter ratio's numerator counts the whole index | Numerator = `(denominator) AND (condition)`; a unit test guards it |
| "Field cg.error_code not found" | Dynamic mapping only creates a field when a value first arrives | Explicit `cg.*` mappings in `logs@custom` + rollover |
| Cost per scan always empty | TSVB math over the whole time range | Hourly time series |
| e2e: only 14 of 16 rules ran | Cost and daily-token rules run every 15 minutes | Check window widened to 30 minutes |
| ElastAlert cycle overran; "Service down" ran every ~10 min | Default `buffer_time` 30 min: every rule re-read 30 minutes (up to 10 000 docs) each minute on a busy machine, with a 20 s client timeout | `buffer_time` 5 min (frequency rules keep their windows in memory), `es_conn_timeout` 60; runs now take under 1 s |
| Drill: "Service down" arrived after 512 s | The rule matched after ~100 s, but the same service had alerted 2 minutes earlier and `realert: 10 min` held it back | Intended: one message per incident; wait 10 minutes between drills on the same service |

**Resource cost:** about 4 GB RAM for the ELK stack against about 1 GB for the Grafana stack. On the 16 GB VM Elasticsearch gets a 2 GB heap (`ES_HEAP=2g`).

---

## 5. Level 4 · Hands-on

1. Start everything and open Kibana: `docker compose up -d`, then http://localhost:5601 as `viewer` (password `KIBANA_VIEWER_PASSWORD` in `.env`).
2. Run a scan from the UI. In **Dashboards → CodeGuardian · 5 Errors and Logs → All logs**, filter `cg.scan_id : "<id>"`. Copy a `trace.id` and open it in **APM → Traces**.
3. Run the query pack: `python monitoring/elk/queries/check_queries.py`. Paste `q4_one_scan` into **Discover → ES|QL** and read the scan step by step.
4. Change a threshold in `build_rules.py`, run it, then `docker compose restart elastalert`. Run `pytest tests/test_elk.py` and see the "file is current" test catch a forgotten regeneration.
5. Stop a service (`docker compose stop analysis-mcp`) and watch *Service down* reach `http://localhost:9096/alerts` within about a minute. Start it again.
6. Run `python monitoring/hygiene_audit.py`: it reads what Elasticsearch actually stored and checks for secrets, code and personal data.
7. Full proof: `python -m evaluation.e2e_check --no-github` (35/35 locally on 18 Dec).

---

## 6. Self-check

1. Why did the services need no code change when the backend moved from Grafana to ELK?
2. What is the difference between a `keyword` and a `text` field, and which one does `cg.scan_id` need?
3. Why do we use ElastAlert2 rather than Kibana alerting rules?
4. What does Logstash do that Filebeat alone would not?
5. A TSVB ratio shows more than 100 %. What is the likely cause?
6. Which two ELK elements together replace Prometheus?
7. Name one thing the Grafana stack did better and one thing ELK does better.
