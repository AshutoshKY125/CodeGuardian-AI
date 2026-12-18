# Observability cheat sheet (presentation notes)

A short guide to the monitoring and observability tools in CodeGuardian AI v1.2. Everything is free: Elastic Stack 8.19 on the free **Basic** licence, plus open-source add-ons.

## The three signals

| Signal | What it answers | Where you see it |
|---|---|---|
| **Logs** | What happened, line by line | Kibana → Discover |
| **Metrics** | How much and how fast (numbers over time) | Kibana → Dashboards, Infrastructure |
| **Traces** | Where one request spent its time, across services | Kibana → Observability → Applications (APM) |

Every log line and trace carries the same `scan_id`, so you can jump from a log line to its trace and back. This is **correlation**.

## The pipeline at a glance

```
Services (OpenTelemetry SDK) ──► OpenTelemetry Collector ──► APM Server ──► Elasticsearch ◄── Kibana (UI)
Container logs ──► Filebeat ──► Logstash ─────────────────────────────────► Elasticsearch
Host + Docker ──► Metricbeat ─────────────────────────────────────────────► Elasticsearch
Health pings  ──► Heartbeat ──────────────────────────────────────────────► Elasticsearch
Elasticsearch ──► ElastAlert2 ──► alert-sink ──► Slack
```

## The tools

| Tool | What it does | What it replaced (v1.1) | Port |
|---|---|---|---|
| **Elasticsearch** | The database. Stores logs, metrics, traces, uptime and alert history in one place, searchable in seconds. | Prometheus + Loki + Tempo | 9200 |
| **Kibana** | The web UI: search, dashboards, APM, Uptime, SLOs, Dev Tools. | Grafana | 5601 (cloud :8443) |
| **Logstash** | Cleans each log line: maps fields to the Elastic Common Schema (ECS), adds `cg.*` fields (scan id, agent, cost, tokens) and **masks secrets** before storing. | Loki pipeline stages | 5044 (internal) |
| **Filebeat** | Lightweight shipper. Reads the Docker container log files and sends them to Logstash. | Grafana Alloy | — |
| **OpenTelemetry (OTel) SDK + Collector** | The app's own instrumentation. Produces traces and custom metrics; the Collector forwards them over OTLP (OpenTelemetry Protocol). Vendor-neutral, so the backend can be swapped. | (kept) | 4318 |
| **APM Server** | Receives OTel data and stores it as Application Performance Monitoring (APM) traces and metrics. | Tempo | 8200 (internal) |
| **Metricbeat** | CPU, memory, disk and network for the host and every container. | node-exporter, cAdvisor | — |
| **Heartbeat** | Pings 18 endpoints (`/health` of every service, Kibana, Elasticsearch) on a schedule: up/down and response time. | Blackbox exporter | — |
| **ElastAlert2** | Open-source alert engine. Runs 16 rules against Elasticsearch on a schedule and fires 15 kinds of alert. | Grafana Alerting | — |
| **alert-sink** | Our small service. Receives alerts, keeps a history and forwards them to **Slack**. | (kept) | 9096 |
| **es-setup / kibana-setup** | One-shot containers. Create passwords, retention policy, data views, dashboards and saved searches as code, then exit. | Grafana provisioning | — |

**Why ElastAlert2 instead of Kibana alerting?** On the free licence, Kibana can't send alerts to Slack or webhooks; that needs a paid licence (Gold). ElastAlert2 is free and does the same job.

## Kibana: what you will click

| Page | Path | Show |
|---|---|---|
| Discover | ☰ → Analytics → Discover | Raw logs. Filter with KQL, e.g. `cg.scan_id : "scan-…"` or `log.level : "error"`. |
| Dashboards | ☰ → Analytics → Dashboards | The 7 dashboards below |
| APM | ☰ → Observability → Applications → Service Inventory / Traces | `scan.run` trace waterfall: every agent and tool call with its timing |
| Uptime | ☰ → Observability → Uptime → Uptime Monitors | 18 green or red monitors, response times |
| Infrastructure | ☰ → Observability → Infrastructure | Host and container CPU and memory |
| Alerts | Dashboard "6 SLOs and Alerts" or the alerts data view in Discover | Alert history written by ElastAlert2 |
| SLOs | ☰ → Observability → SLOs, plus the SLO dashboard | Availability and latency targets, error budget |
| Dev Tools | ☰ → Management → Dev Tools | `GET _cat/indices`, ES\|QL queries |

## The 7 dashboards

In Kibana, every dashboard title starts with "CodeGuardian · ".


| Dashboard | What it shows |
|---|---|
| **1 Platform Health** | Scans per minute, success rate, latency, service health |
| **2 Agent Performance** | Per-agent calls, duration and errors (scanner, validator, report, report-validator, PR gate) |
| **3 LLM Usage and Cost** | Tokens in/out, cost in USD, throttling (HTTP 429), per model deployment |
| **4 PR Gate and Quality** | BLOCK / APPROVE decisions, fail-closed count, overrides |
| **5 Errors and Logs** | Error codes, exceptions, recent error logs |
| **6 SLOs and Alerts** | Availability, p95 latency, error-budget burn, alert history |
| **7 Host** | CPU, memory and disk of the server and each container |

## The alerts (16 rules)

| Group | Rules |
|---|---|
| **Availability** | service-down, container-instability |
| **Scan health** | scans-failing, high-failure-rate, scan-duration-degraded, fail-closed-spike |
| **Errors** | critical-error-code, exception-spike |
| **LLM & cost** | llm-throttling, cost-budget, token-budget-scan, token-budget-daily |
| **Security** | prompt-injection, webhook-anomaly (forged or bad-signature webhooks) |
| **Host** | host-disk, host-memory |

How alerting behaves:
- Rules check every minute, or every 15 minutes for cost and daily tokens, and look back 5 minutes (`buffer_time`).
- **Realert** keeps Slack quiet: one message per incident. After an alert fires, the same alert is held back for 10 minutes for service-down and 30 minutes for the others.
- ElastAlert2 sends **firing** messages only, with no "resolved" message. Show recovery in Uptime.
- Each alert links to its section in `monitoring/runbook.md`.

## Data handling

| Topic | Detail |
|---|---|
| **Data streams** | `logs-codeguardian-*`, `traces-apm*`, `metrics-*`, `heartbeat-*`: append-only indices that roll over automatically. |
| **Retention** | Logs are kept for 30 days by an index lifecycle management (ILM) policy. |
| **Secret masking** | Logstash masks tokens and keys. The hygiene audit (`monitoring/hygiene_audit.py`) proves no secret reaches stored logs or spans. |
| **Cluster health "yellow"** | Normal on a single node: replica copies have nowhere to go. |

## Quick glossary

| Term | Meaning |
|---|---|
| **Span** | One step inside a trace (e.g. one agent call). |
| **KQL** (Kibana Query Language) | Simple filter syntax in Discover. |
| **ES\|QL** (Elasticsearch Query Language) | Piped query language for aggregations: `FROM logs-* \| STATS …`. 13 ready queries are in `monitoring/elk/queries/queries.yaml`. |
| **Data view** | Tells Kibana which indices to read (e.g. "CodeGuardian logs"). |
| **ECS** (Elastic Common Schema) | Standard field names, so all tools agree (`service.name`, `log.level`). |
| **SLO** (Service Level Objective) | A target such as "99% of scans succeed"; the **error budget** is the allowed 1%. |
| **p95** | 95% of requests are faster than this value. |
| **Fail closed** | On error or timeout the PR gate BLOCKS. A spike in these is an alert. |
