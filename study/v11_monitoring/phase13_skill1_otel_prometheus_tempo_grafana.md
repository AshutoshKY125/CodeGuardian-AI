# Phase 13 (v1.1) · Skill 1: Telemetry with OpenTelemetry, Prometheus, Tempo and Grafana

> **Where this skill is used in CodeGuardian**
> - **Phase 13** (main use): every service emits traces and metrics, so one scan or PR can be followed end to end.
> - **Phase 14**: logs join this pipeline (Loki); every log line carries the `trace_id` produced here.
> - **Phases 15–17**: error tracking, the five dashboards, alerts and SLOs are all built on these signals.
> - **Phase 19**: the demo shows a live trace and a dashboard.
>
> **Files involved:** `common/telemetry.py`, `common/llm.py` (LLM callback), `common/mcp_client.py` (`tool.call`), `common/a2a_server.py` (agent step spans), `common/a2a_client.py` (retry metric), `services/orchestrator/{main,graph,webhook}.py`, `services/validator_agent/agent.py`, `rag/retrieve.py`, `mcp_servers/*/server.py`, `monitoring/` (collector, Prometheus, Tempo, Grafana provisioning), `docker-compose.yml`, `tests/test_telemetry.py`.
>
> **Why not Azure Monitor?** Document v1.1 specifies Azure Monitor (Application Insights, Log Analytics, Workbooks). We build the **same specification** (section 7 of the project document) on an open-source stack:
> - It runs locally in Docker, so it survives the nightly deletion of our Azure resources.
> - It costs nothing.
> - It is vendor neutral: the services only speak OTLP, so moving to Azure Monitor later changes the collector's exporter, not the code.
>
> **Estimated study time:** 6 to 8 hours.
>
> **Learning objectives.** By the end you can:
> 1. Explain the OpenTelemetry model (resource, provider, tracer, span, context, meter, instrument, exporter, sampler) and OTLP.
> 2. Draw the pipeline *service → OTel Collector → Prometheus / Tempo → Grafana* and say what each part stores.
> 3. Explain how one trace crosses HTTP boundaries (W3C `traceparent`), and why httpx instrumentation alone makes A2A and MCP calls join the trace.
> 4. Read and extend `common/telemetry.py`: `setup_telemetry`, `span`, `root_span`, `traced`, `timed`, the metric catalogue.
> 5. Write TraceQL to find a scan's trace and PromQL for rates, percentiles and token usage.
> 6. Keep telemetry safe and cheap: hygiene rules, low-cardinality labels, sampling, noise control.

---

## 1. Why this skill exists

A scan crosses **8 processes**:
- the orchestrator
- 5 agents
- 3 MCP servers (`repo-mcp`, `analysis-mcp`, `github-mcp`)

It also calls Azure OpenAI, AI Search, Cosmos DB, Blob and GitHub. When a PR check comes back as "fail closed", you have to answer *which step, which service, which dependency, and why*. Without telemetry that takes reading 8 log streams by timestamp. With it, it takes one click.

The project document puts it as *"metrics tell you something is wrong, traces show where, and logs explain why"*. This guide covers the first two; Phase 14 adds logs.

---

## 2. Level 1 · Foundations

### 2.1 The three signals

| Signal | Shape | Question it answers | Our backend |
|---|---|---|---|
| **Metric** | number over time, with a few labels | "Is the failure rate up? What is p95 scan time?" | Prometheus |
| **Trace** | tree of timed spans for one request | "Where did *this* scan spend 70 s? Which call failed?" | Tempo |
| **Log** | timestamped event with fields | "What exactly did the validator say?" | Loki (Phase 14) |

Metrics are cheap and aggregate well, but they can't tell you about one request. Traces are detailed per request but expensive to keep for every request in production (hence sampling).

### 2.2 The OpenTelemetry vocabulary

- **Resource**: who is emitting. Ours: `service.name` (for example `validator-agent`), `service.namespace=codeguardian`, `deployment.environment=local`.
- **TracerProvider / Tracer**: the factory and handle that create spans.
- **Span**: one timed operation with a name, start and end, **attributes** (key/value), **events** (such as an exception), **status** (UNSET, OK or ERROR), a parent, and optional **links**.
- **Trace**: all spans that share a `trace_id`. The span without a parent is the **root**.
- **Context**: the "current span", stored in a `ContextVar`, so it follows `await` and `asyncio.create_task`.
- **Propagator**: writes and reads the context to and from carriers such as HTTP headers. The default is W3C TraceContext: `traceparent: 00-<trace_id>-<span_id>-01`.
- **MeterProvider / Meter / Instrument**:
  - Counter: only goes up (scans, tokens).
  - Histogram: a distribution (durations), giving percentiles.
- **Exporter**: sends data out. We use **OTLP over HTTP** (`/v1/traces`, `/v1/metrics`).
- **Sampler**: decides which traces are kept. `ParentBased(TraceIdRatioBased(1.0))` keeps everything and follows the caller's decision.

### 2.3 The pipeline

```
 orchestrator, 5 agents, 3 MCP servers
        │ OTLP/HTTP :4318  (traces + metrics)
        ▼
 ┌──────────────────┐   traces (OTLP gRPC)   ┌───────┐  service graph + span metrics
 │  OTel Collector  │ ─────────────────────► │ Tempo │ ─────────remote write──────┐
 │ (otelcol-contrib)│                        └───────┘                            ▼
 │  :8889 /metrics  │ ◄──────── scrape every 10 s ──────────────────────── ┌────────────┐
 └──────────────────┘                                                      │ Prometheus │
                                                                           └────────────┘
                         Grafana (:3001) queries Prometheus (PromQL) and Tempo (TraceQL)
```

Why a collector in the middle and not direct export?
- **One address** for every service.
- **Batching and memory limits.**
- **Defence in depth:** the `attributes/hygiene` processor deletes keys that must never leave the process, such as the `authorization` header and `gen_ai.prompt`.
- **Swappable backends:** change an exporter, not every service.

Prometheus *pulls*: it scrapes the collector's `:8889` every 10 s. Tempo *receives* pushed spans.

### 2.4 How names change on the way to Prometheus

| In code (OTel) | In Prometheus | Notes |
|---|---|---|
| counter `cg.scans.total` | `cg_scans_total` | dots become underscores; `add_metric_suffixes: false` keeps our names exact |
| histogram `cg.scan.duration_ms` | `cg_scan_duration_ms_bucket`, `_sum`, `_count` | the buckets come from our View (`MS_BUCKETS`) |
| resource `service.name` | label `service_name` (and `job`) | `resource_to_telemetry_conversion` |

---

## 3. Level 2 · How CodeGuardian is instrumented

### 3.1 One setup call per process

`common/telemetry.py::setup_telemetry(service, app=None)`:
- does nothing unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set (unit tests and scripts emit nothing);
- builds the Resource, a TracerProvider with a BatchSpanProcessor and OTLP exporter, and a MeterProvider with a PeriodicExportingMetricReader (interval from `OTEL_METRIC_EXPORT_INTERVAL`, 10 s in Compose) and a View that sets millisecond buckets for every `cg.*` histogram;
- auto-instruments **httpx** (A2A, MCP, Azure OpenAI and GitHub calls) and **requests** (the Azure SDKs);
- when given a FastAPI `app`, instruments incoming requests (`FastAPIInstrumentor.instrument_app`, excluding `/health` and `/ready` and the per-message `send`/`receive` spans).

Who calls it:

| Process | Where | Why there |
|---|---|---|
| 5 agents | `build_a2a_app()` right after `FastAPI(...)` | instrumentation adds middleware, so it must run before start-up |
| orchestrator | `main.py`, module level after `app = FastAPI(...)` | same reason; a `lifespan` hook would be too late |
| 3 MCP servers | `run_mcp_server(mcp, "repo-mcp")` replaces `mcp.run()` | wraps FastMCP's Starlette app in `OpenTelemetryMiddleware` so the server continues the caller's trace |

The module-level `tracer` and `meter` are **proxies**. Modules can create instruments at import time, before setup; they become real when the providers are set.

### 3.2 One trace per scan: root spans and propagation

```
webhook.github (orchestrator; PR mode only, also the UI "Run security gate")
└─ scan.run (orchestrator)                       attributes: cg.scan_id, cg.repository, cg.mode, cg.pr_number
   ├─ tool.call clone_repo ──HTTP──► repo-mcp: POST /mcp
   ├─ workflow.node.scan
   │   └─ POST (A2A) ──HTTP──► scanner-agent: POST /a2a/jsonrpc
   │                            └─ agent.scan
   │                               ├─ tool.call run_bandit ──► analysis-mcp
   │                               ├─ rag.retrieve
   │                               └─ llm.call  (cg.tokens_in/out, cg.deployment)
   ├─ workflow.node.validate_findings ──► validator-agent: agent.validate (cg.validated_count, cg.rejected_count)
   ├─ workflow.node.build_report       ──► report-agent: agent.report
   ├─ workflow.node.validate_report    ──► report-validator-agent: agent.validate_report
   ├─ workflow.node.decide_pr          ──► pr-gate-agent: gate.decide
   └─ workflow.node.publish            ──► pr-gate-agent: gate.publish ──► github-mcp: github.api ×N
```

Key points:

- **`root_span()`** starts a new trace (`context=Context()`) and *links* it to the HTTP request that started it. Each scan gets its own trace instead of hanging under a 5 ms `POST /scans` span.
- The orchestrator runs the graph in a background task. `asyncio.create_task` copies the current context, so the run stays inside `scan.run`.
- **Crossing processes takes no code of ours.** `HTTPXClientInstrumentor` injects `traceparent` into every outgoing httpx request. The A2A SDK and the MCP client both use httpx, and the FastAPI/ASGI instrumentation on the other side reads the header and continues the trace.
- Agent step spans come from `SkillExecutor.execute`, which wraps every skill with a span named from `SKILL_SPAN`. After the skill returns, `_result_attrs` copies **counts only** onto the span.

### 3.3 Helpers you will use

```python
from common.telemetry import span, root_span, set_attrs, timed, traced, step_duration_ms

with span("rag.retrieve", index=index, k=k) as sp:  # child of the current span
    ...
    set_attrs(sp, hits=len(results))  # keys become cg.hits, values cleaned

with timed(step_duration_ms, agent="orchestrator", step="scan"):  # ms histogram
    ...


@traced("github.api")  # span per call; {"error": ...} results mark ERROR
def get_pr_files(repo: str, pr_number: int): ...
```

Exceptions inside `span(...)` are recorded as an `exception` event, and the span status becomes ERROR automatically.

### 3.4 The metric catalogue (spec 7.3)

All of these are created in `common/telemetry.py`:

| Metric | Type | Labels | Recorded in |
|---|---|---|---|
| `cg.scans.total` | counter | mode, status (ok, failed, timeout) | `graph._save_run` → `record_scan` |
| `cg.scan.duration_ms` | histogram | mode | `record_scan` |
| `cg.step.duration_ms` | histogram | agent, step | `graph.guarded` (orchestrator nodes) and `SkillExecutor` (agent skills) |
| `cg.findings.total` | counter | severity, category | `record_scan` (validated findings) |
| `cg.validator.rejected` | counter | reason (not_real, no_evidence, mitigated) | `validator_agent.agent.validate_findings` |
| `cg.report.validation` | counter | result (approved, defects) | `graph.validate_report` |
| `cg.pr.decisions` | counter | decision (approve, warn, block, override, fail_closed) | `record_decision` from `_save_run` |
| `cg.pr.time_to_decision_ms` | histogram | none | `_save_run` (PR mode) |
| `cg.llm.tokens` | counter | deployment, kind (prompt, completion), agent | `LLMTelemetry.on_llm_end` |
| `cg.llm.latency_ms` | histogram | deployment, agent | `LLMTelemetry` |
| `cg.llm.errors` | counter | code (429, timeout, content_filter, other), deployment | `LLMTelemetry.on_llm_error` |
| `cg.tool.calls` / `cg.tool.duration_ms` | counter / histogram | tool, status | `mcp_client.call_tool` |
| `cg.retries.total` | counter | component, error_code | `A2AAgentClient.call` |
| `cg.rag.latency_ms`, `cg.rag.empty` | histogram, counter | index | `rag.retrieve.retrieve` |
| `cg.webhook.events` | counter | event, outcome (accepted, bad_signature, ignored, duplicate) | `webhook.github_webhook` |
| `cg.feedback.total` | counter | type | `main.feedback` |

### 3.5 LLM telemetry without touching the agents

`common/llm.get_chat_model()` attaches `LLMTelemetry`, a LangChain callback handler:
- `on_chat_model_start` opens an `llm.call` span;
- `on_llm_end` reads `token_usage` and records tokens and latency;
- `on_llm_error` maps the exception to a code.

`run_inline = True` makes LangChain call it in the caller's task, so the span sits in the right trace. Every agent that uses `get_chat_model()` (scanner, validator, report, report-validator) gets this for free, including calls made through `with_structured_output`.

---

## 4. Level 3 · Production depth

### 4.1 Telemetry hygiene (spec 7.12)

The rules:
- No secrets, source code, full prompts or personal data in attributes, metric labels or logs.
- Log `file_path:line` and ids, never code.

How the code enforces them:
- **`_clean()`** keeps only scalars, masks secret patterns (`mask_secrets`, the same patterns as the logger) and truncates to 200 characters. It drops keys that look like content: `prompt`, `completion`, `snippet`, `evidence`, `secret`, `password`, anything ending in `_key` or `key`, and the bare keys `code`, `source`, `content`, `text` and `body`. *Lesson from the tests:* the first version of the regex also dropped `error_code`, and `test_clean_drops_code_prompts_and_secrets` caught it.
- **The collector** deletes `authorization` headers and `gen_ai.prompt` / `gen_ai.completion` attributes as a second line of defence.
- **The LLM callback** records counts only, never message content.

### 4.2 Cardinality: what can be a label

Each unique label combination is a separate time series in Prometheus. So `scan_id`, `file_path`, `user` or `pr_number` as labels mean unbounded series, memory growth and slow queries.

Our rule: metric labels come from **small fixed sets**. High-cardinality values go on **span attributes**, which are indexed per trace and searchable in Tempo.

`test_record_scan_uses_low_cardinality_labels` checks that a finding's `file_path` never becomes a label.

### 4.3 Sampling

We keep 100% of traces (`OTEL_TRACES_SAMPLER_ARG=1.0`) because volume is tiny. In production a reasonable start is **10% parent-based sampling**, keeping 100% of error traces through tail sampling in the collector (`tail_sampling` processor). Metrics are never sampled, so counts and rates stay exact.

### 4.4 Noise control: what we turned off and why

The first live trace of one scan had 546 spans. Most were noise:
- **ASGI `http send` / `http receive` spans**, one per message chunk. Turned off with `exclude_spans=["receive", "send"]`.
- **The A2A SDK's own internal spans** (`EventQueueSource.enqueue_event` and similar). Turned off with `OTEL_INSTRUMENTATION_A2A_SDK_ENABLED=false`. The SDK reads it **at import time**, so it is set in Compose, not in code.
- **`/health` and `/ready` requests** (probes every 30 s) are excluded from tracing.

### 4.5 "Error" must mean failure

Cosmos point reads for findings never seen before return **404**. That is a normal "new finding" lookup, but the requests instrumentation marks every 4xx client span as ERROR. Left alone, this would fill the Errors dashboard and fire the "exception spike" alert in Phase 17 on every first scan.

`_not_found_is_not_error` is a `response_hook` that marks 404 lookups OK, keeping `http.status_code=404` as data. (The SDK ignores a reset to UNSET, hence OK.)

### 4.6 Telemetry must never break the product

- `setup_telemetry` catches every exception and logs a warning.
- With no endpoint, the API's no-op providers make every `span()` and `.add()` free.
- The collector being down only means the exporters drop data; requests are not blocked.
- A related fail-closed fix found while testing: when Cosmos was deleted mid-scan, the `fail` node crashed while *saving* the failed run, and the scan showed "running" forever. `_save_run` now logs store failures and the run still ends BLOCK (`test_fail_node_survives_store_outage`).

---

## 5. Level 4 · Hands-on in CodeGuardian

### 5.1 Start everything

```powershell
docker compose up -d --build
```

| What | URL | Login |
|---|---|---|
| Grafana | http://localhost:3001 | `admin` / `GRAFANA_ADMIN_PASSWORD` from `.env` |
| Prometheus | http://localhost:9090 | none (bound to 127.0.0.1) |
| Tempo API | http://localhost:3200 | none |
| App UI | http://localhost:8080 | none (header `X-User` for the API) |

The monitoring containers get **no** `env_file`, so they never see application secrets.

### 5.2 Produce a trace

In the app UI, click **Run full scan**, or:

```powershell
curl.exe -s -X POST localhost:8080/scans -H "Content-Type: application/json" -H "X-User: AshutoshKY125" -d '{\"repo\":\"AshutoshKY125/codeguardian-sandbox\",\"repo_url\":\"https://github.com/AshutoshKY125/codeguardian-sandbox\",\"mode\":\"full\"}'
```

### 5.3 Find it in Grafana

1. Open **Explore**, pick **Tempo**, and choose the **TraceQL** query type.
2. Paste the query and run it:
   ```
   { name = "scan.run" }
   ```
   To find one particular scan instead:
   ```
   { span.cg.scan_id = "scan-58333468d75f" }
   ```
3. Click the trace. The waterfall shows every service. Expand `agent.validate` and look at `cg.validated_count` and `cg.rejected_count`.
4. Switch the query type to **Service Graph**. It shows the call graph orchestrator → agents → MCP servers, built by Tempo from the spans.

More TraceQL:

```
{ status = error }                                        # every failing span
{ name = "llm.call" && span.cg.tokens_in > 3000 }         # expensive prompts
{ resource.service.name = "validator-agent" } | avg(duration) > 2s
```

### 5.4 PromQL in Explore → Prometheus

```promql
sum by (mode, status) (increase(cg_scans_total[1h]))                         # scans in the last hour
histogram_quantile(0.95, sum by (le) (rate(cg_scan_duration_ms_bucket[15m])))  # p95 scan duration (ms)
topk(5, histogram_quantile(0.95, sum by (le, agent, step) (rate(cg_step_duration_ms_bucket[1h]))))  # slowest steps
sum by (agent, kind) (increase(cg_llm_tokens[1d]))                          # tokens per agent per day
sum(rate(cg_tool_calls{status="error"}[5m])) / sum(rate(cg_tool_calls[5m]))  # tool error ratio
sum by (decision) (increase(cg_pr_decisions[1d]))                           # gate decisions
```

Counters are cumulative, so always wrap them in `rate()` or `increase()`. A raw counter only goes up and restarts at 0 when a container restarts.

### 5.5 What we verified (16 Dec 2026)

- **Full scan:** one trace of 508 spans across 7 services (orchestrator, scanner, validator, report, report-validator, repo-mcp, analysis-mcp). Every custom span was present and no false errors after the 404 fix.
- **PR gate on PR #4:** root `webhook.github` → `scan.run` → 7 nodes, `gate.decide` and `gate.publish` in `pr-gate-agent`, 4 `github.api` spans in `github-mcp`. Decision `approve` was counted in `cg_pr_decisions`.
- **Tokens:** `cg_llm_tokens` reported per agent, for example scanner 6643 prompt and 1745 completion.
- **Grafana:** both datasources answer, and Grafana can read the PR trace from Tempo.

---

## 6. Exercises

1. **Warm-up.** Run `pytest tests/test_telemetry.py -v` and read each test. Then break `_clean` (remove `snippet` from the regex) and watch which test fails.
2. **Find the slowest step.** Run two scans. Using only Explore → Prometheus, find which `agent/step` has the highest p95. Confirm it in one trace.
3. **Add an attribute.** Make `agent.scan` carry `cg.tools_used` (the list of analysers as a comma-joined string). Where is the best place for it? (Hint: the skill function can call `set_attrs()` because the executor's span is current.)
4. **Prove propagation.** Temporarily disable `HTTPXClientInstrumentor` and run a scan. How many traces do you get now, and what are their root names? Restore it.
5. **Cardinality trap.** Explain why `cg_findings_total{file_path=...}` would be a bad idea, and where file paths belong instead.
6. **Production sampling.** Write the collector `tail_sampling` policy that keeps 100% of traces with an ERROR span and 10% of the rest.

---

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| No `cg_*` metrics in Prometheus | `OTEL_EXPORTER_OTLP_ENDPOINT` empty, or the collector is down | `docker compose logs <svc> | findstr telemetry` should say `telemetry on`. Check http://localhost:9090/targets |
| Metrics appear about 10 s late | Export interval and scrape interval are both 10 s | Expected; lower `OTEL_METRIC_EXPORT_INTERVAL` only for demos |
| A scan shows as several traces | `traceparent` not propagated (instrumentation missing, or a client created before `setup_telemetry`) | Call setup before creating clients; check the MCP server runs through `run_mcp_server` |
| Huge traces full of `http send` | ASGI message spans not excluded | `exclude_spans=["receive","send"]` |
| Spans marked error for 404 reads | requests instrumentation default | `_not_found_is_not_error` response hook |
| Tempo `/ready` returns 503 right after start | ingester warm-up | wait about 15 s |
| Grafana won't start: "set GRAFANA_ADMIN_PASSWORD" | the variable is missing from `.env` | generate one (see `.env.example`) |
| Port 3000 already in use | another local app | Grafana is published on `GRAFANA_HOST_PORT`, default 3001 |

---

## 8. Self-check quiz

1. Why does a full scan start a *new* trace instead of continuing the `POST /scans` request trace? What connects the two?
2. Which line of our code makes the scanner's call to `analysis-mcp` part of the same trace?
3. Why is `cg.scan.duration_ms` a histogram and `cg.scans.total` a counter?
4. A colleague wants `scan_id` as a metric label "to filter dashboards". What do you answer, and what do you offer instead?
5. What happens to a scan if the OTel Collector is stopped? To its telemetry?
6. Why is `OTEL_INSTRUMENTATION_A2A_SDK_ENABLED` set in Compose rather than in `setup_telemetry`?
7. Which two places protect against a prompt leaking into telemetry?

*Answers:*
1. One trace per scan keeps the waterfall readable and the retention per scan; a span **link** connects it to the request.
2. None of ours: `HTTPXClientInstrumentor().instrument()` injects `traceparent`, and the ASGI middleware in `run_mcp_server` extracts it.
3. A histogram lets you compute percentiles; a counter counts events.
4. Unbounded cardinality. Use the span attribute `cg.scan_id` and TraceQL, or the scan's logs.
5. The scan works normally; its telemetry is dropped.
6. The SDK reads it at import time, before our setup runs.
7. `_clean()` in the process and the collector's `attributes/hygiene` processor (plus the callback never reading message content).

---

## 9. Glossary

- **OTLP**: the OpenTelemetry protocol (protobuf over HTTP or gRPC).
- **Collector**: an agent or gateway that receives, processes and exports telemetry.
- **TraceQL**: Tempo's query language for spans.
- **PromQL**: Prometheus' query language.
- **Exemplar**: a trace id attached to a histogram sample.
- **Service graph**: service-to-service edges derived from client/server span pairs.
- **Cardinality**: the number of distinct label combinations.
- **Parent-based sampling**: follow the caller's keep/drop decision.

## 10. Further reading

- OpenTelemetry Python: https://opentelemetry.io/docs/languages/python/
- Collector configuration: https://opentelemetry.io/docs/collector/configuration/
- Prometheus querying basics: https://prometheus.io/docs/prometheus/latest/querying/basics/
- Grafana Tempo and TraceQL: https://grafana.com/docs/tempo/latest/traceql/
- W3C Trace Context: https://www.w3.org/TR/trace-context/

## 11. Next step

Phase 14 adds structured logs. Container stdout goes through **Grafana Alloy** into **Loki**, every line carries `trace_id` and `scan_id`, and you can jump from a log line to its trace in Grafana.
