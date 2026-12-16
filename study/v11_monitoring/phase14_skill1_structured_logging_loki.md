# Phase 14 (v1.1) · Skill 1: Structured Logging with Loki and Grafana Alloy

> **Where this skill is used in CodeGuardian**
> - **Phase 14** (main use): every container writes one JSON object per line; Alloy ships the lines to Loki; Grafana searches them and jumps between logs and traces.
> - **Phase 15**: error codes and exception types in logs feed error tracking.
> - **Phases 16–17**: the "Errors and Logs" dashboard and the log-based alerts (webhook anomaly, exception spike) use the queries written here.
>
> **Files involved:**
> - `common/logging.py`: schema, `ContextFilter`, `JsonFormatter`, `log_event`, `setup_logging`.
> - Events are emitted from:
>   - `services/orchestrator/graph.py`: `step.*`, `scan.*`
>   - `common/a2a_server.py`: `agent.step.*`
>   - `common/mcp_client.py`: `tool.call`
>   - `common/llm.py`: `llm.call`
>   - `services/orchestrator/webhook.py`: `webhook.rejected`
> - `services/orchestrator/main.py` sets `scan_id` for the whole run.
> - Configuration: `monitoring/alloy/config.alloy`, `monitoring/loki.yaml`, the Loki datasource in `monitoring/grafana/provisioning/datasources/datasources.yaml`.
> - Queries: `monitoring/queries/queries.yaml` and `check_queries.py`.
> - Tests: `tests/test_logging.py`.
>
> **Prerequisite:** [Phase 13 (v1.1) · Telemetry](phase13_skill1_otel_prometheus_tempo_grafana.md).
>
> **Estimated study time:** 4 to 6 hours.
>
> **Learning objectives.** By the end you can:
> 1. Explain why logs are structured (JSON) and what each field of the spec 7.4 schema is for.
> 2. Explain how `trace_id`, `span_id` and `scan_id` get onto every line without callers passing them.
> 3. Describe the log path *stdout → Alloy → Loki → Grafana*, and the difference between Loki **labels** and **structured metadata**.
> 4. Write LogQL: stream selectors, filters, `| json`, `line_format`, and metric queries such as `count_over_time` and `topk`.
> 5. Investigate a failed scan from logs and its trace without reading code.
> 6. Keep logs safe and affordable: masking, deny-listed fields, retention, noise control.

---

## 1. Why structured logs

Before Phase 14 a log line looked like `a2a validator-agent.validate_findings attempt=1 failed: transport`. That's fine for a human reading one stream, but useless for questions like *"how long did each step take in the last 50 scans?"*.

Structured logs are records with fields, so:
- tools can filter (`status="error"`), aggregate (`sum by (tool)`) and join (`trace_id` → trace);
- the same line still reads well in Grafana, because `event` is the human message.

The document's rule: **metrics tell you something is wrong, traces show where, logs explain why.** All three share `trace_id` and `scan_id`.

---

## 2. Level 1 · The schema (spec 7.4)

An example line, written by the validator agent during an LLM call:

```json
{"ts": "2026-12-16T13:20:56.530Z", "level": "INFO", "service": "validator-agent", "event": "llm.call",
 "logger": "llm", "trace_id": "fd37883ffd2332cbe3027682d77291e7", "span_id": "a1b2c3d4e5f60718",
 "scan_id": "scan-3bcefc3f3d4f", "deployment": "gpt-4.1", "agent": "validator-agent",
 "tokens_in": 2150, "tokens_out": 310, "status": "ok", "duration_ms": 1840}
```

| Field | Always? | Set by |
|---|---|---|
| `ts` | yes | formatter, **UTC** with milliseconds and a `Z` suffix |
| `level` | yes | DEBUG, INFO, WARNING, ERROR or CRITICAL (meanings in the table below) |
| `service` | yes | `setup_logging(level, service)` / `setup_telemetry(service)`, the same name as the trace's `service.name` |
| `event` | yes | the message: a dotted event name (`tool.call`) or a sentence |
| `trace_id`, `span_id` | yes (null outside a span) | `ContextFilter`, from the current OpenTelemetry span |
| `scan_id` | when applicable | `ContextFilter`, from `scan_id_var` (a ContextVar) |
| `agent`, `step`, `tool`, `duration_ms`, `tokens_in`, `tokens_out`, `status`, `error_code` | when applicable | `log_event(..., **fields)` |
| `exception_type`, `exception` | on errors | formatter, when `exc_info` is set (`log.exception(...)`); masked |

Levels, as the spec defines them:

| Level | Use for |
|---|---|
| INFO | milestones: step started or finished, scan completed |
| WARNING | recoverable: a retry, a tool error the scan survived, a bad webhook signature |
| ERROR | a step failed and the scan or PR may be affected |
| CRITICAL | the system cannot operate (missing config, security violation) |
| DEBUG | off by default (`LOG_LEVEL=INFO`) |

### Events emitted (the vocabulary)

| Event | From | Key fields |
|---|---|---|
| `step.started` / `step.completed` / `step.failed` | orchestrator nodes (`graph.guarded`) | `agent=orchestrator`, `step`, `duration_ms`, `status`, `error_code` |
| `agent.step.completed` / `agent.step.failed` | each agent's skill (`SkillExecutor`) | `agent`, `step` (skill), `duration_ms`, result counts |
| `tool.call` | every MCP call (`mcp_client.call_tool`) | `tool`, `mcp_server`, `status`, `duration_ms` |
| `llm.call` | every model call (`LLMTelemetry`) | `deployment`, `agent`, `tokens_in`, `tokens_out`, `duration_ms`, `status`, `error_code` |
| `scan.completed` / `scan.failed` | `graph._save_run` | `repository`, `mode`, `status`, `decision`, `duration_ms`, `findings_count`, `error_count` |
| `webhook.rejected` | `webhook.py` | `error_code=WEBHOOK_BAD_SIGNATURE`, `delivery_id` |

---

## 3. Level 2 · How the code does it

### 3.1 Context without passing anything

```python
class ContextFilter(logging.Filter):  # attached to the stdout handler
    def filter(self, record):
        record.service = _service
        record.trace_id, record.span_id = _trace_ids()  # current OTel span
        if not getattr(record, "scan_id", None):
            record.scan_id = scan_id_var.get()  # ContextVar
        return True
```

**`scan_id` must be set at the right place.** A ContextVar value set inside a coroutine is visible to that coroutine and to tasks it creates afterwards, never to its caller or its siblings.

LangGraph runs each node in its own copied context. The first version set `scan_id` inside each guarded node, so the unguarded `fail` node logged `scan.failed` with `scan_id: null`. The investigation drill could not find the failed scan by id. The fix is in `main._run`: set `scan_id_var` **once, around the whole graph run**, so every node inherits it.

`test_run_sets_scan_id_for_every_node` reproduces the bug: it fails without the fix and passes with it.

The agents set `scan_id_var` from the A2A message metadata in `SkillExecutor.execute`. The MCP servers don't receive a scan id, but their lines still carry the **`trace_id`**, which is enough to join them.

### 3.2 `log_event` and field hygiene

```python
log_event(
    log, "tool.call", logging.WARNING, tool="read_file", mcp_server="repo-mcp", status="error", duration_ms=42
)
```

Fields go into `record.ctx`, and `clean_fields()` runs them through three rules:
- **scalars only** (no dicts or lists of findings);
- **strings masked** with `mask_secrets` and truncated to 300 characters;
- **keys dropped** when they match `FORBIDDEN_KEY`: prompt, completion, snippet, evidence, secret, password, `*_key`, and the bare keys `code`, `source`, `content`, `text` and `body`.

It is the same deny-list as span attributes; there is one definition, in `common/logging.py`.

### 3.3 Third-party loggers

Uvicorn installs its own plain-text handlers. `setup_logging()` removes them and lets `uvicorn`, `uvicorn.access`, `mcp` and `httpx` propagate to our JSON handler. On top of that:
- probe lines (`/health`, `/ready`) are dropped;
- `httpx` and `azure` are raised to WARNING, because one line per HTTP call is noise and the trace already has it;
- MCP servers start uvicorn with `log_config=None`, so it doesn't reinstall its handlers.

### 3.4 Shipping: Alloy → Loki

`monitoring/alloy/config.alloy`, step by step:

1. `discovery.docker` lists containers **of this Compose project only**, filtered by the label `com.docker.compose.project=capstone_demo`. Your other Docker projects are never read.
2. `discovery.relabel` turns the compose service name into the `container` label.
3. `loki.source.docker` tails each container's stdout through the Docker socket.
4. `loki.process`:
   - `stage.json` extracts fields;
   - `stage.labels` promotes `level` and `service` to **labels**;
   - `stage.structured_metadata` stores `trace_id`, `scan_id` and `event` per line;
   - `stage.timestamp` uses our `ts`.
5. `loki.write` pushes to `http://loki:3100`.

**Labels vs structured metadata.** Loki indexes *streams*, and one stream is one unique label set. Labels must be low cardinality: `container`, `service` and `level` give about 15 × 5 streams. A `scan_id` label would create a new stream for every scan and degrade Loki.

Structured metadata is stored with each line. It is not a stream key, but it is filterable: `{container=~".+"} | scan_id="scan-..."`. It is the same rule as Prometheus labels vs span attributes in Phase 13.

**Security note:** Alloy mounts `/var/run/docker.sock`, which is root-equivalent on the Docker host. Only Alloy gets it, and it is for local development only. In Azure Container Apps the platform collects stdout instead.

### 3.5 Grafana correlations (provisioned)

| From | To | How |
|---|---|---|
| a log line | its trace | Loki **derived field** `TraceID`: matcher type *label* on `trace_id` → Tempo |
| a span | its logs | Tempo `tracesToLogsV2`: `{container=~".+"} \| trace_id="${__trace.traceId}"` with ±2 min |
| a latency point | a trace | Prometheus exemplars (Phase 13) |

---

## 4. Level 3 · LogQL and the query pack

### 4.1 LogQL in five steps

```logql
{service="orchestrator"}                                   # 1. stream selector (labels only)
{service="orchestrator", level="ERROR"}                    # 2. narrower stream
{container=~".+"} | scan_id="scan-3bcefc3f3d4f"            # 3. filter on structured metadata
{service="orchestrator"} | json | event="scan.failed"      # 4. parse the JSON body, filter on a field
sum by (tool) (count_over_time({container=~".+"} | json | event="tool.call" and status="error" [24h]))  # 5. metric query
```

`line_format` rewrites what you see: `| json | line_format "{{.service}} {{.event}} {{.duration_ms}}"`.

### 4.2 The pack (`monitoring/queries/queries.yaml`)

The six reference queries in spec 7.10 are written in KQL for Azure. Ours are the equivalents (PromQL for metrics, LogQL for logs), plus four of our own:

| Id | Question | Language |
|---|---|---|
| q1 | Scan duration over time (avg, p95) | PromQL |
| q2 | Failure rate per service | PromQL, from Tempo span metrics |
| q3 | Top exceptions, 24 h | LogQL |
| q4 | Everything in one scan | LogQL |
| q5 | Errors of one container | LogQL |
| q6 | Tokens by deployment per day | PromQL |
| q7 | Slowest agent steps | PromQL |
| q8 | Most frequent tool errors | LogQL |
| q9 | Scans per repository and outcome | LogQL |
| q10 | Failed scans with their trace id | LogQL |

`python monitoring/queries/check_queries.py --scan-id <id>` runs every query against the live stack. On 16 Dec 2026 all 11 passed.

*Lesson from q2:* a ratio whose numerator has no series (no errors yet) returns **no data**, not 0. Adding `or <denominator> * 0` makes healthy services show 0%.

### 4.3 Retention and cost

- **Retention:** Loki keeps 30 days (`retention_period: 720h` with the compactor), the same as Prometheus and Tempo.
- **Volume:** a full scan writes about 190 lines (about 60 KB). In a team setting, check ingestion with `sum(bytes_over_time({container=~".+"}[1d]))` and lower the level or sample `tool.call` lines if it grows.
- **Noise already removed:** probe access lines, per-request httpx lines, Azure SDK INFO lines.

---

## 5. Level 4 · Hands-on: investigate a failed scan

This is the Phase 14 practice task, as run on 16 Dec 2026. You can repeat it in Grafana.

1. **Break something:** `docker compose stop validator-agent`, then click **Run full scan** in the UI. The scan fails closed after about 40 s. Then run `docker compose start validator-agent`.
2. **Find the failed scan.** Grafana → Explore → **Loki**, run q10:
   ```logql
   {service="orchestrator"} | json | event="scan.failed"
   ```
   The line shows `scan_id`, `error_count` and `trace_id`.
3. **Read its timeline.** Run q4 with that id:
   ```logql
   {container=~".+"} | scan_id="scan-3bcefc3f3d4f"
   ```
   Read top to bottom: `prepare_repo` ok (2.7 s), `scan` ok (23 s), `validate_findings` started; two WARNING lines `a2a validator-agent... attempt=1/2 failed: transport`; `step.failed` (error_code `AgentCallError`, 11 s); `scan.failed` (37 s).
4. **Jump to the trace.** Expand any line and click **Open trace** (the `TraceID` derived field). In the waterfall, the red `POST` client span under `workflow.node.validate_findings` carries the exception event `httpx.ConnectError`. Nothing was listening at `validator-agent:8000`.
5. **Back to logs from the trace.** Click the span → **Logs for this span**. That gives about 200 lines for the trace across services, including the MCP servers.

**Conclusion:** the validator was down; the A2A client retried once and failed closed, which is the intended behaviour. Fix: start the service, then re-run the scan.

---

## 6. Exercises

1. **Add a field.** Make `tool.call` lines include `attempt` when the scanner retries a tool. Write a test in `tests/test_logging.py` first.
2. **Prove the hygiene.** Log `log_event(log, "x", source="def f(): ...", body="...")` and show that neither field reaches Loki.
3. **Cardinality.** Explain what would happen to Loki after 1000 scans if `scan_id` were a label, and why Prometheus has the same problem.
4. **A new query.** Write LogQL for "p95 of `llm.call` duration per agent over 1 h" using `| json | unwrap duration_ms` and `quantile_over_time`. Add it to the pack and run `check_queries.py`.
5. **Investigate a bad signature.** Send a forged webhook (Scene 7 in the presentation) and find it with `{service="orchestrator"} | json | event="webhook.rejected"`. Which field would you alert on?

---

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A container is missing from `container` label values | it has not logged since Alloy started, or it belongs to another Compose project | do a request, or check the project label filter |
| Lines appear but there is no `service` label | the line is not JSON (Grafana, Tempo) | expected; filter with `container=` instead |
| `scan_id` is null on some lines | logged outside the run's context (MCP servers, start-up) | join on `trace_id` instead |
| Uvicorn lines are plain text | `setup_logging` ran before uvicorn configured logging, or `log_config` was not `None` | call `setup_logging` from app creation; MCP servers pass `log_config=None` |
| Loki `/ready` returns 503 | warm-up | wait about 15 s |
| "Logs for this span" is empty | time shift too narrow, or the datasource UID is wrong | `tracesToLogsV2` uses ±2 min and `datasourceUid: loki` |

## 8. Self-check quiz

1. Why are `trace_id` and `scan_id` structured metadata in Loki rather than labels?
2. Which line of code makes `scan_id` appear on the `scan.failed` event?
3. What does `ContextFilter` do that a formatter alone could not reliably do?
4. A colleague logs `log_event(log, "finding", evidence=f.evidence)`. What reaches Loki?
5. Why does q2 use `or ... * 0`?

*Answers:*
1. Labels define streams; unbounded values explode the stream count.
2. `scan_id_var.set(scan_id)` in `main._run`, around `graph.ainvoke`.
3. It runs at emit time, inside the caller's context, so it captures the current span and scan id (a formatter might run later, or in another handler).
4. The event name only. `evidence` matches `FORBIDDEN_KEY` and is dropped.
5. Without it, services with zero errors return no data instead of 0%.

## 9. Further reading

- Loki labels and structured metadata: https://grafana.com/docs/loki/latest/get-started/labels/ and https://grafana.com/docs/loki/latest/get-started/labels/structured-metadata/
- LogQL: https://grafana.com/docs/loki/latest/query/
- Grafana Alloy `loki.source.docker`: https://grafana.com/docs/alloy/latest/reference/components/loki/loki.source.docker/
- Python logging cookbook (filters, context): https://docs.python.org/3/howto/logging-cookbook.html

## 10. Next step

Phase 15 is error tracking: a typed error taxonomy (spec 7.9) with codes on spans, logs and run records, retries with backoff, `/ready` probes, a blackbox availability check and an error catalogue.
