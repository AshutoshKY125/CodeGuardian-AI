# CodeGuardian error catalogue

Source of truth: `common/errors.py` (`ErrorCode`, `classify`, `RETRYABLE`). The same code appears in:
- the span attribute `cg.error_code`, and the span is marked ERROR;
- the log field `cg.error_code` (Elasticsearch, `logs-codeguardian-*`);
- the metric `cg.errors.total` (labels `code`, `component`) and `cg.retries.total` for retries (Elastic APM metrics);
- the run record (`error_code`, `failed_step`, `duration_ms` in Cosmos `runs` and the UI History tab);
- node error strings in state: `<step>: [<CODE>] <detail>`.

**Every failure fails closed.** A run that cannot finish ends as BLOCK (PR mode) or `failed` (full mode), never as "no findings".

## Codes

| Code | Meaning | Likely cause | Retry? | Action |
|---|---|---|---|---|
| `LLM_RATE_LIMIT` | Azure OpenAI returned 429 | quota or TPM exhausted (the shared subscription's quota is often full) | yes: the SDK backs off and honours `Retry-After`, up to 5 times; every 429 is counted | lower parallelism (semaphores in the scanner and validator), raise the deployment capacity, or wait. Check `cg_llm_errors{code="429"}` |
| `LLM_TIMEOUT` | the model did not answer within 120 s | overloaded model, very large prompt | yes (SDK) | check `cg_llm_latency_ms` p95; reduce `MAX_TOKENS_PER_FILE` |
| `LLM_CONTENT_FILTER` | Azure content filter blocked the prompt or completion | scanned code contains text that trips the filter | no | expected occasionally; the finding is skipped. If frequent, review the filter configuration |
| `LLM_ERROR` | other model API failure (5xx, malformed response) | service incident | yes (SDK, 5xx) | check Azure status; re-run |
| `TOOL_TIMEOUT` | an MCP tool call exceeded its timeout | the analyser is slow on a big repository | **no** (it already waited the full budget) | lower `MAX_FILES`; check `cg_tool_duration_ms` |
| `TOOL_ERROR` | MCP server unreachable, or a tool crashed or reported an error | `analysis-mcp` or `repo-mcp` down or restarting; analyser crash | connection failures: up to 3 attempts with backoff (0.5, 1, 2 s), except GitHub writes. Tool-reported errors: no | `docker compose ps`; check `/ready` (missing analyser = `CONFIG_ERROR`); restart the server, re-run |
| `A2A_UNREACHABLE` | an agent could not be reached or timed out | agent container down, wrong `*_A2A_URL` | one retry with exponential backoff, then fail closed | start the agent; check `probe_success{service=...}` |
| `A2A_AUTH` | the agent rejected the bearer token (401/403) | `A2A_SHARED_TOKEN` differs between services | no | align the token in `.env` (locally) or Key Vault (Azure); redeploy |
| `GITHUB_API_ERROR` | GitHub API call failed | rate limit, missing App permission, check run not found | 5xx and rate limits | check the `github.api` spans; App permissions (checks:write, pull_requests:write) |
| `WEBHOOK_BAD_SIGNATURE` | `X-Hub-Signature-256` did not verify | wrong secret, or a forged or tampered request | no | **security event**: compare GitHub delivery history with `cg_webhook_events{outcome="bad_signature"}`; rotate `WEBHOOK_SECRET` if tampering is suspected |
| `VALIDATION_FAILED` | the report was still defective after the rebuild limit (`MAX_REPORT_REBUILDS=2`) | the LLM keeps citing wrong lines or paths | rebuilds up to the limit, then fail closed | read `report_defects` on the run; check `cg_report_validation{result="defects"}` |
| `SCAN_TIMEOUT` | the global scan budget (`SCAN_TIMEOUT_SECONDS`) ran out | slow model or tools, big repository | no, fail closed | compare `cg_scan_duration_ms` p95 with the budget; lower `MAX_FILES` |
| `BUDGET_EXCEEDED` | token or file budget exceeded (Phase 18) | unusually large PR, a loop | no, fail closed | check the cost dashboard per agent and repository |
| `CONFIG_ERROR` | a setting or credential is wrong or missing | wrong deployment name, endpoint or key; missing tool or GitHub App key | no | `/ready` shows which check fails; fix `.env` or Key Vault; rerun `infra/bootstrap_daily.sh` after a wipe |
| `STORE_ERROR` | Cosmos, Search or Blob failed | resource deleted by the nightly or mid-day cleanup, throttling | no (the run still fails closed and the state keeps the outcome) | `python infra/smoke_daily.py`; rerun `infra/bootstrap_daily.sh` |
| `INTERNAL_ERROR` | unclassified exception (a bug) | code defect | no | open the trace and the `exception` field in the log; fix and add a classification or test |

## Where to look first

1. **Which runs failed and why:** Kibana **5 Errors and Logs** → *Failed and incomplete scans* (or KQL `event.action : "scan.failed"`) shows `cg.error_code`, `cg.failed_step` and `trace.id`.
2. **What happened in a run:** KQL `cg.scan_id : "<id>"` in *All logs*, or ES|QL query `q4_one_scan`.
3. **Root cause:** open the trace in Kibana **APM** (by `trace.id`) and look for the failed span. Its `cg.error_code` and `exception` event name the cause, even when it happened inside another agent.
4. **Is it widespread?** **5 Errors and Logs** → *Errors by code*, or ES|QL query `q11_errors_by_code`.
5. **Is a dependency down?** **1 Platform Health** → *Readiness /ready* (Heartbeat) or ES|QL `q12_not_ready` shows which service, and `curl http://localhost:<port>/ready` shows which check.
