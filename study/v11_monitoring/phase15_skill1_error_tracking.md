# Phase 15 (v1.1) · Skill 1: Error Tracking, Retries and Health Probes

> **Where this skill is used in CodeGuardian**
> - **Phase 15** (main use):
>   - every failure gets one code from a fixed taxonomy, attached to the span, log line, metric and run record;
>   - transient failures are retried with backoff, permanent ones fail fast;
>   - every service exposes `/health` and `/ready`, and a blackbox exporter probes them.
> - **Phase 16**: the "Errors and Logs" dashboard is built from `cg_errors_total`, the `scan.failed` events and `probe_success`.
> - **Phase 17**: alerts on error spikes, "service down", webhook anomalies and fail-closed spikes, with the runbook built on `monitoring/error_catalogue.md`.
>
> **Files involved:**
> - Taxonomy and classification: `common/errors.py` (`ErrorCode`, `classify`, `CGError`, `code_in_text`).
> - Error metric: `common/telemetry.py` (`record_error`, `cg.errors.total`, counter priming).
> - Retries:
>   - `common/mcp_client.py` (MCP tool calls)
>   - `common/a2a_client.py` (agent calls, `backoff_seconds`)
>   - `common/llm.py` (HTTP hook that counts 429s)
> - Readiness: `common/health.py` (`Readiness`, the checks), plus `/ready` in `common/a2a_server.py`, `services/orchestrator/main.py` and `mcp_servers/*/server.py`.
> - Run records: `services/orchestrator/graph.py` (`node_error`, `first_error`, `_save_run`).
> - Probes: `monitoring/blackbox.yml` and the `availability` / `readiness` jobs in `monitoring/prometheus/prometheus.yml`; the Container Apps readiness probe in `infra/deploy.py`.
> - Reference: `monitoring/error_catalogue.md`.
> - Tests: `tests/test_errors.py`, `tests/test_telemetry.py`.
>
> **Prerequisites:** [Phase 13 · Telemetry](phase13_skill1_otel_prometheus_tempo_grafana.md), [Phase 14 · Structured logging](phase14_skill1_structured_logging_loki.md).
>
> **Estimated study time:** 5 to 7 hours.
>
> **Learning objectives.** By the end you can:
> 1. Explain why an error taxonomy beats free-text error messages, and name CodeGuardian's codes and which are retryable.
> 2. Trace how a root cause inside one agent (such as a wrong deployment name) becomes the error code on the orchestrator's run record.
> 3. Choose correctly between retrying and failing fast, and implement exponential backoff with jitter. Know which operations must never be retried.
> 4. Explain liveness vs readiness, and design a readiness check that is accurate, cheap and safe.
> 5. Run synthetic availability checks with the Prometheus blackbox exporter.
> 6. Avoid the "first increment is invisible" counter trap in Prometheus.

---

## 1. Why this skill exists

Before Phase 15 a failed scan looked like this:

```
validate_findings: AgentCallError: validator-agent.validate_findings failed: task ended in TASK_STATE_FAILED
```

Is that a bug? An outage? A quota problem? A wrong setting? Nobody can tell without reading the validator's logs. And four other strings mean the same thing in different words, so you can't count them or alert on them.

After Phase 15 the same failure is:

```
validate_findings: [CONFIG_ERROR] AgentCallError: validator-agent.validate_findings failed: ...
run record: {"status": "failed", "error_code": "CONFIG_ERROR", "failed_step": "validate_findings", "duration_ms": 24007}
```

`CONFIG_ERROR` means "a setting is wrong, don't retry, fix the configuration", and the error catalogue tells you where to look. The code is **the same on the span, the log line, the metric and the run record**, so you can count it, chart it, alert on it and search for it.

---

## 2. Level 1 · The taxonomy (spec 7.9)

```python
class ErrorCode(StrEnum):
    LLM_RATE_LIMIT, LLM_TIMEOUT, LLM_CONTENT_FILTER, LLM_ERROR
    TOOL_TIMEOUT, TOOL_ERROR
    A2A_UNREACHABLE, A2A_AUTH
    GITHUB_API_ERROR, WEBHOOK_BAD_SIGNATURE
    VALIDATION_FAILED, SCAN_TIMEOUT, BUDGET_EXCEEDED
    CONFIG_ERROR
    STORE_ERROR  # added: Cosmos / Search / Blob failing (e.g. deleted by the cleanup job)
    INTERNAL_ERROR  # anything unclassified = a bug to fix
```

Design rules:
- **Small and fixed.** About 15 codes. That makes them safe as metric labels (low cardinality) and memorable for people.
- **Named by cause, not by place.** `CONFIG_ERROR` can happen in any agent; the place is `component` and `failed_step`.
- **Each code has an action.** `monitoring/error_catalogue.md` gives the meaning, likely cause, whether to retry, and what to do. That makes it the backbone of the Phase 17 runbook.

### Retryable or not

| Retryable (transient) | Not retryable (permanent: retrying wastes time and money) |
|---|---|
| `LLM_RATE_LIMIT`, `LLM_TIMEOUT`, `TOOL_TIMEOUT`, `TOOL_ERROR`, `A2A_UNREACHABLE`, `GITHUB_API_ERROR` | `CONFIG_ERROR`, `A2A_AUTH`, `WEBHOOK_BAD_SIGNATURE`, `LLM_CONTENT_FILTER`, `VALIDATION_FAILED`, `SCAN_TIMEOUT`, `BUDGET_EXCEEDED`, `INTERNAL_ERROR` |

A wrong deployment name will be just as wrong in 2 seconds, so failing fast is a feature. In drill 2 the scan failed in 24 s instead of burning retries.

---

## 3. Level 2 · How it works in the code

### 3.1 `classify(exc)`: any exception becomes a code, never raising

Rules are checked in order:
1. A `CGError` already knows its code.
2. An `AgentCallError` carries the remote agent's code.
3. A `[CODE]` marker in the message.
4. Exception groups are unwrapped (anyio task groups in the MCP client).
5. `TimeoutError` becomes `SCAN_TIMEOUT` or `TOOL_TIMEOUT`.
6. openai SDK errors:
   - `RateLimitError` → `LLM_RATE_LIMIT`
   - `APITimeoutError` → `LLM_TIMEOUT`
   - "content_filter" in the message → `LLM_CONTENT_FILTER`
   - `NotFoundError`, `AuthenticationError`, `PermissionDeniedError` → `CONFIG_ERROR` (wrong deployment, endpoint or key)
   - anything else → `LLM_ERROR`
7. Azure SDK errors: 401/403 → `CONFIG_ERROR`, otherwise `STORE_ERROR`.
8. httpx errors: timeouts → `TOOL_TIMEOUT`, connection errors → `TOOL_ERROR`.
9. Everything else → `INTERNAL_ERROR`.

**The cause chain.** The validator wraps model failures as `raise ValidationFailed(...) from exc`. Classifying only the outer exception would give `INTERNAL_ERROR` and hide the real cause. `classify` walks `__cause__` until something recognisable appears, so a wrong deployment name stays `CONFIG_ERROR` through any wrapping (`test_classify_follows_the_cause_chain`).

### 3.2 `record_error(exc, component)`: one call, four signals

```python
code = record_error(
    exc, "orchestrator"
)  # classify + cg_errors_total{code,component} + span error_code + span ERROR
log.exception("step.failed", extra={"ctx": {"step": name, "error_code": code}})  # + the log line
return {"errors": [node_error(name, code, detail)]}  # + state, then the run record
```

### 3.3 Crossing the A2A boundary without leaking details

An agent must not send exception text to the orchestrator (it could contain paths, prompts or secrets), but the orchestrator needs the root cause. So:

```
agent:         await updater.failed(Part(text=f"internal error [{code}]; see agent logs"))
orchestrator:  code = code_in_text(task.status.message) or INTERNAL_ERROR
               raise AgentCallError(..., retryable=is_retryable(code), code=code)
```

Only the code crosses. The details stay in the agent's log line, joined by `trace_id`.

### 3.4 Retries with exponential backoff and jitter

```python
def backoff_seconds(attempt, base=1.0, cap=20.0):
    return random.uniform(0, min(cap, base * 2 ** (attempt - 1)))  # "full jitter"
```

Why jitter? If 13 validator calls all hit a 429 at once and all wait exactly 2 s, they all retry at the same instant and get throttled again (a "thundering herd"). Random waits spread them out.

| Call | Policy | Why |
|---|---|---|
| Agent (A2A) | 2 attempts, backoff, retry only retryable codes | an agent restart is transient; a `CONFIG_ERROR` inside the agent is not |
| MCP tool | 3 attempts (0.5, 1, 2 s) **only for connection failures**; **never** `create_check_run`, `submit_review`, `post_comment` | a down server is transient. A write might have reached GitHub before the connection broke, so retrying could post the review twice. A *timeout* already waited the whole budget, and retrying could stall a scan for 30 minutes |
| Azure OpenAI | the SDK retries 429 and 5xx up to 5 times, honouring `Retry-After` | the server knows when quota frees up. Our httpx response hook **counts** every 429 attempt (`cg_llm_errors{code="429"}`, `cg_retries_total{component="llm"}`) because the SDK retries silently |

Every retry is counted in `cg_retries_total{component, error_code}` and logged (`tool.retry`, `a2a ... attempt=1 failed`). After the last attempt the call raises, and the graph **fails closed**.

### 3.5 Run records

The orchestrator writes these fields on every run in Cosmos `runs`; the UI's `/api/runs` also returns them:
- `error_code`, `failed_step` and `duration_ms`, parsed from the first node error (`"<step>: [<CODE>] ..."`);
- `complete`.

An **incomplete** full scan has these properties:
- some analysers or LLM reviews failed;
- it still reports `status=completed`;
- but it carries `complete=false`, `error_code=TOOL_ERROR` and `failed_step=scan`;
- it logs `scan.completed` at WARNING and counts `cg_scans_total{status="incomplete"}`.

This was found in drill 1. With every analyser down, the scan said "completed" and nothing else, and a reader would have trusted an empty report. PR scans already fail closed on an incomplete scan (the gate gets `scan_ok=False`).

### 3.6 Liveness vs readiness

| Endpoint | Question | Checks | Used by |
|---|---|---|---|
| `/health` | "Is the process alive?" | nothing (instant) | Docker HEALTHCHECK, Container Apps **liveness** (restarts a hung container), blackbox `availability` job every 10 s |
| `/ready` | "Can it do its job right now?" | **its own** dependencies | Container Apps **readiness** (stops routing traffic), blackbox `readiness` job every 60 s |

What each service checks:

| Service | Checks |
|---|---|
| orchestrator | Cosmos, Blob |
| scanner, report | Azure OpenAI and Search |
| validator, report-validator | Azure OpenAI |
| pr-gate | `github-mcp` is up |
| repo-mcp | git, workspace writable |
| analysis-mcp | semgrep, bandit, pip-audit, gitleaks, ruff on PATH |
| github-mcp | GitHub App configured, key file present |

Design rules:
- **Only codes in the body:** `{"status":"not_ready","checks":{"aoai":"CONFIG_ERROR"}}`. No hostnames or messages, because readiness endpoints are often reachable by more people than logs are.
- **Cached:** healthy results for 60 s, failures for only 10 s. One slow check must not hold a service out for a minute, as happened in testing.
- **Cheap:** Azure OpenAI is checked with `models.list` (endpoint and key, no tokens), not a chat call. It does **not** verify the deployment name; that shows up at first use as `CONFIG_ERROR`, which is exactly what drill 2 tests.
- **Check what you depend on, not what you are allowed to touch.** The first version checked the GitHub App key in `pr-gate-agent` and reported not ready. But by design (least privilege) pr-gate never holds the key; it reaches GitHub through `github-mcp`. The correct check is "is `github-mcp` up".

### 3.7 Synthetic availability: the blackbox exporter

The blackbox exporter replaces the App Insights availability test from v1.1. Prometheus asks it to probe each URL:

```yaml
- job_name: availability          # every 10 s, module http_2xx, targets http://<svc>:8000/health
  metrics_path: /probe
  relabel_configs: [... target -> __param_target, instance, service; __address__ -> blackbox:9115]
```

The result is `probe_success{job, service}` (1 or 0), plus `probe_duration_seconds` and `probe_http_status_code`.

*Locations:* v1.1 asks for at least two probe locations. Locally there is one; in Azure you would add a second prober outside the Container Apps environment (or use Azure's availability tests, which still work alongside Prometheus).

---

## 4. Level 3 · Production depth

### 4.1 The Prometheus "first increment" trap

`increase(cg_errors_total[15m])` showed **nothing** for the first `CONFIG_ERROR` in drill 2, even though the counter was at 1.

The reason: a counter series *appears* when it is first incremented, so Prometheus' first sample is already 1. `increase()` and `rate()` measure change *between samples*, and there is no earlier sample at 0. So the first-ever error of a kind is invisible to dashboards and alerts, which is exactly the one you most want to see.

The fix, a standard practice, is to **initialise counters at 0 for known label sets** at start-up. `_prime_counters()` does this for:
- every `ErrorCode` × the service;
- `TOOL_*` × each MCP server;
- `cg_scans_total` mode × status;
- `cg_pr_decisions`;
- `cg_webhook_events`.

After the fix the same drill showed `CONFIG_ERROR` immediately (`test_counters_are_primed_at_zero`).

### 4.2 Fail closed, everywhere

- No error path returns "no findings". A failed or incomplete PR scan is a **BLOCK** with the reason on the check run.
- Persistence failure doesn't crash the `fail` node (Phase 13 fix); the outcome stays in the graph state.
- Retries are bounded. The global `SCAN_TIMEOUT_SECONDS` budget still applies on top, so no retry loop can outlive the scan.

### 4.3 Error-handling anti-patterns we avoided

| Anti-pattern | Why it hurts | What we do |
|---|---|---|
| `except Exception: pass` | silent data loss | every handler calls `record_error` and logs with `exc_info` |
| Retry everything N times | wastes money on permanent errors and duplicates writes | retry by code; writes are never retried |
| Fixed sleep between retries | thundering herd | exponential backoff with full jitter |
| Exception text in API responses | leaks internals | only `[CODE]` crosses A2A, `/ready` and HTTP 500s |
| A different string for every failure | impossible to count or alert on | one taxonomy |

---

## 5. Level 4 · Hands-on: the three forced errors (Phase 15 checkpoint, run 16 Dec 2026)

Use the UI (**Run full scan**) or the API, then look in Grafana (Loki, Tempo, Prometheus) or the UI's History tab.

### Drill 1: stop an MCP server

```powershell
docker compose stop analysis-mcp
```

Run a full scan, then `docker compose start analysis-mcp`.

| Signal | What you see |
|---|---|
| Logs | `tool.call` WARNING `TOOL_ERROR` → `tool.retry` (×2, backoff) → `scan.tool_failed` → orchestrator `scan.completed` WARNING `error_code=TOOL_ERROR` |
| Trace | `tool.call` spans red, with `cg.error_code=TOOL_ERROR`; `agent.scan` red |
| Metric | `cg_errors_total{code="TOOL_ERROR", component="analysis-mcp"}` rising |
| Run record | `status=completed, complete=false, error_code=TOOL_ERROR, failed_step=scan` |

### Drill 2: wrong Azure OpenAI deployment name in one agent

Put this in a temporary override file (not `.env`):

```yaml
services:
  validator-agent:
    environment: { CHAT_DEPLOYMENT: does-not-exist }
```

```powershell
docker compose -f docker-compose.yml -f bad-deployment.yml up -d validator-agent
```

Run a scan, then restore with `docker compose up -d --force-recreate validator-agent`.

| Signal | What you see |
|---|---|
| Logs | validator `llm.call` WARNING `CONFIG_ERROR` → `agent.step.failed` ERROR → orchestrator `step.failed` → `scan.failed`, all `CONFIG_ERROR` |
| Trace | `llm.call` → `agent.validate` → `workflow.node.validate_findings`, all with `cg.error_code=CONFIG_ERROR`: the root cause crossed the A2A boundary |
| Metric | `cg_errors_total{code="CONFIG_ERROR"}` for validator-agent and orchestrator |
| Run record | `status=failed, error_code=CONFIG_ERROR, failed_step=validate_findings`, in 24 s (not retried) |

### Drill 3: webhook with a wrong signature

```powershell
curl.exe -s -o NUL -w "%{http_code}" -X POST localhost:8080/webhooks/github -H "X-GitHub-Event: pull_request" -H "X-GitHub-Delivery: drill-1" -H "X-Hub-Signature-256: sha256=0000000000000000000000000000000000000000000000000000000000000000" -d "{}"
```

| Signal | What you see |
|---|---|
| Response | `401`, before the body is parsed |
| Logs | `webhook.rejected` WARNING `error_code=WEBHOOK_BAD_SIGNATURE delivery_id=drill-1` |
| Trace | `POST /webhooks/github` 401 with `cg.error_code=WEBHOOK_BAD_SIGNATURE` |
| Metrics | `cg_webhook_events{outcome="bad_signature"}`, `cg_errors_total{code="WEBHOOK_BAD_SIGNATURE"}` |
| Run record | none: no scan was started, which is correct |

### Readiness and availability

```powershell
curl.exe -s localhost:8202/ready
```

Expected: `{"status":"ready","checks":{"aoai":"ok"}}`.

In Prometheus, `probe_success == 0` lists anything down. After the drills, all 18 probes (9 `/health`, 9 `/ready`) were up.

Queries q11–q13 in `monitoring/queries/queries.yaml` cover errors by code, down or not-ready services, and failed runs by code and step.

---

## 6. Exercises

1. **Classify a new failure.** Make the GitHub MCP tools raise `CGError(GITHUB_API_ERROR)` when GitHub returns 5xx, and write a test that it is retried (read-only tools only).
2. **Prove the no-duplicate rule.** Write a test that `post_comment` is attempted exactly once when the connection fails.
3. **The cause chain.** Wrap an `openai.RateLimitError` twice (`raise A from (B from rate_limit)`) and check `classify` still returns `LLM_RATE_LIMIT`.
4. **Readiness design.** The report agent also uploads to Blob in some setups. Should its `/ready` check Blob? Argue both sides, using the rule "check what you depend on".
5. **The first-increment trap.** In Prometheus, compare `increase(cg_errors_total[15m])` and `cg_errors_total` right after a brand-new error code appears, with and without priming. Explain the difference.
6. **Backoff maths.** With `base=1, cap=20` and full jitter, what is the expected total wait over 4 retries? Why is full jitter better than "exponential plus a small random amount"?

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A run fails with `INTERNAL_ERROR` | an unclassified exception (a bug, or a new library error type) | read `exception_type` in the log; add a rule to `classify` plus a test |
| `/ready` is 503 with `TIMEOUT` right after start-up | cold start (imports, TLS) | wait about 10 s (failures are re-checked after 10 s); persistent `TIMEOUT` means the dependency is slow |
| `/ready` reports `STORE_ERROR` | the cleanup job deleted a resource | `python infra/smoke_daily.py`, then `bash infra/bootstrap_daily.sh` |
| An alert doesn't fire on the first error | counter not primed for that label set | add it to `_prime_counters` |
| A review is posted twice | a write was retried | it must be in `NOT_IDEMPOTENT` in `common/mcp_client.py` |
| An A2A failure shows `INTERNAL_ERROR` but the agent log shows the real cause | the agent didn't send `[CODE]` (an old image) | rebuild the agent images |

## 8. Self-check quiz

1. Name three retryable and three non-retryable codes, and say why `CONFIG_ERROR` is not retryable.
2. How does the orchestrator learn that the validator failed because of a wrong deployment name, without the validator sending its exception text?
3. Why is `submit_review` never retried, but `read_file` is?
4. What is the difference between `/health` and `/ready`, and what would go wrong if Container Apps used `/ready` as the *liveness* probe?
5. Why did the first `CONFIG_ERROR` not appear in `increase(cg_errors_total[15m])`, and how was it fixed?
6. With all analysers down, why must a full scan not just say "completed"?

*Answers:*
1. Retryable: `LLM_RATE_LIMIT`, `TOOL_ERROR`, `A2A_UNREACHABLE`. Not retryable: `CONFIG_ERROR`, `WEBHOOK_BAD_SIGNATURE`, `VALIDATION_FAILED`. A wrong setting won't fix itself within seconds.
2. The agent sends only `[CONFIG_ERROR]` in the failed task's status; the client reads it with `code_in_text`.
3. A write may have reached GitHub before the connection broke, so retrying could duplicate it. A read is idempotent.
4. Liveness answers "restart me?"; readiness answers "send me traffic?". Using `/ready` for liveness would restart healthy containers every time Azure hiccups.
5. A new series starts at 1, and `increase()` has no earlier 0 sample. The fix is to prime counters at 0 at start-up.
6. Because a reader would trust an empty report. It is recorded as `complete=false` with `TOOL_ERROR` at step `scan`.

## 9. Further reading

- Exponential backoff and jitter (AWS Architecture Blog): https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/
- Kubernetes liveness, readiness and startup probes (concepts apply to Container Apps): https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/
- Prometheus blackbox exporter: https://github.com/prometheus/blackbox_exporter
- Prometheus counters and `increase()`: https://prometheus.io/docs/prometheus/latest/querying/functions/#increase
- OpenAI Python SDK retries: https://github.com/openai/openai-python#retries

## 10. Next step

Phase 16 builds the five Grafana dashboards (Platform Health, Agent Performance, LLM Usage and Cost, PR Gate and Quality, Errors and Logs) from the metrics, logs, traces and queries of Phases 13–15, provisioned as code.
