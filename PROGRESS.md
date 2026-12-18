# CodeGuardian AI: Progress and Open Items

_Last updated: 14 Dec 2026 (live verification of Phases 1–8 done)._ Update this file whenever a phase or a pending item changes._

## Phase status

| Phase | Code | Checkpoint (PLAN.md) | Notes |
|---|---|---|---|
| 1 Azure foundation | ✅ `infra/provision.sh`, `infra/smoke_test.py` | ✅ live: chat `gpt-4.1` + `text-embedding-3-small` (1536) + LangChain structured output | Config reduces a pasted Foundry/target URI to `https://<host>/` |
| 2 Project skeleton | ✅ `common/` (models, config, logging, azure_clients, llm, mcp_client), tests, pre-commit | ✅ 26 tests pass, ruff clean | Blank `.env` values count as unset; `Finding.evidence` keeps exact whitespace |
| 3 MCP servers | ✅ `mcp_servers/safety.py`, `repo_mcp`, `analysis_mcp` (+ `normalisers/`), `github_mcp` | ✅ live over streamable HTTP: list/read/traversal block, all 5 analysers (github-mcp not exercised yet) | Noise reduction: Bandit LOW dropped, pip-audit one finding per package, CWE-259≡798 de-dup |
| 4 RAG | ✅ `rag/` + 5 knowledge docs | ✅ 11 chunks ingested; 5/5 test queries return the right source first | Add more real OWASP/CWE material to reach the 10-question gold set |
| 5 Scanner agent | ✅ `services/scanner_agent/` | ✅ baseline: recall 0.91, vuln recall 1.0, precision 0.63 | Seeded repo `evaluation/seeded_repo/` + `ground_truth.csv` (12 defects), `evaluation/evaluate.py` |
| 6 Validation + reports | ✅ validator, report builder + **`enrich.py`** (LLM writes explanation/fix only), report validator | ✅ live: report approved on the first build | Without enrichment the validator rightly rejected link-only fixes. Rebuilds re-explain exactly the flagged findings. |
| 7 Memory | ✅ `common/memory.py`, `common/storage.py`, `POST /feedback` | ✅ live Cosmos: existing/fixed tagging, false-positive suppression, runs | Database `codeguardian` (serverless) |
| 8 LangGraph | ✅ `graph.py`, `main.py` | ✅ live: full scan completed (**P 0.85 / R 0.92 / vuln R 1.0 / sev-acc 1.0 / F1 0.88**); PR scan BLOCK → paused → override → approve | HTTP API itself not yet exercised (needs a real https repo for `clone_repo`) |
| 9 A2A services | ✅ `common/a2a_server.py`, `common/a2a_client.py`, `common/contracts.py`, `services/*/skills.py` + `main.py`, `services/orchestrator/agents.py`, `Dockerfile`, `mcp_servers/analysis_mcp/Dockerfile`, `docker-compose.yml` | ✅ live over A2A: full scan same quality, 13 findings tagged `existing`, PR block + override; drill: validator down → retry once → BLOCK; `scan_id` on agent logs; no-token call → 401 | Compose syntax valid; Docker engine wasn't running, so images not built yet. `AGENT_TRANSPORT=local\|a2a` |
| 10 PR gate | ✅ `services/orchestrator/webhook.py` (HMAC, dedup, check in_progress), `common/github_auth.py` (App JWT → installation token), `services/pr_gate_agent/publish.py` (check run + annotations + review, comment fallback), override republishes | ✅ unit: policy table, signature/tamper/unsigned/duplicate/ignored · ⏳ live GitHub PR test needs your repo + GitHub App | Private repos cloned with a token header (never in the URL) |
| 11 Microsoft platform | ✅ `services/report_validator_agent/foundry.py` (Foundry judgement, auto-fallback to local), `services/maf_track/` (separate `.venv-maf`) | ✅ MAF sequential + concurrent ran live · ⏳ Foundry needs `FOUNDRY_PROJECT_ENDPOINT` + `--create` | Comparison in `docs/design_note.md` |
| 12 Deploy | ✅ `infra/deploy.sh` (ACR Tasks build, Container Apps, internal ingress, MI, Key Vault refs, Azure Files `/work`), `infra/deploy.env.example`, `.github/workflows/ci.yml` + `deploy.yml` (OIDC) | ⏳ not run (needs ACR, CAE, identity, Key Vault secrets) | Bicep version of provisioning still pending |
| 13 Observability / eval / security | ✅ `common/telemetry.py` (App Insights metrics), `tests/test_prompt_injection.py`, `evaluation/evaluate.py`, `infra/budget.sh` | ✅ metrics no-op without a connection string; injection tests pass; eval meets targets | Workbook/KQL dashboards: see the Phase 13 skill 1 guide |
| 14 Docs / demo | ✅ `README.md`, `docs/design_note.md` | ⏳ demo rehearsal | |

### How to run the Phase 3–5 checkpoints

Set `CG_WORK_ROOT` (for example `C:/cg-work`) for every shell. Then:

```powershell
$env:CG_WORK_ROOT="C:/cg-work"; .\.venv\Scripts\python -m mcp_servers.repo_mcp.server
```
```powershell
$env:CG_WORK_ROOT="C:/cg-work"; .\.venv\Scripts\python -m mcp_servers.analysis_mcp.server
```
```powershell
npx @modelcontextprotocol/inspector
```
Point the Inspector at `http://localhost:8101/mcp`, `:8102/mcp` and `:8103/mcp`. Then build the knowledge base and run a scan:

```powershell
.\.venv\Scripts\python -m rag.search_index
```
```powershell
.\.venv\Scripts\python -m rag.ingest
```
```powershell
$env:CG_WORK_ROOT="C:/cg-work"; .\.venv\Scripts\python -m services.scanner_agent.agent <scan_id>
```

## End-to-end test log (15 Dec 2026, local Docker stack against live Azure + GitHub)

Setup: 9 containers (`docker compose`, orchestrator on **localhost:8080** because 8000 was taken), real Azure OpenAI / AI Search / Cosmos / Blob, GitHub App `codeguardian-ai-ashutoshky125` installed on private repo `AshutoshKY125/codeguardian-sandbox`.

| # | Feature | Result |
|---|---|---|
| F1 | All 9 services healthy | ✅ |
| F2 | Agent cards; A2A without token → 401; API without X-User → 401 | ✅ |
| F3 | Full scan via `POST /scans` of the private GitHub repo (App-token clone → 5 agents over A2A → Cosmos → Blob upload) | ✅ 83 s; P 0.79 / R 0.92 / vuln R 1.0 / sev-acc 1.0 |
| F4 | Feedback: non-reviewer 403, unknown fingerprint 404, reviewer marks false positive → rescan: 11 `existing`, finding moved to suppressed appendix | ✅ |
| F5 | PR gate on real PRs via signed webhook: PR #1 (injections) → check **failure**, 4 annotations, CHANGES_REQUESTED; PR #2 (docs) → check **success**, APPROVED | ✅ (after fix 5) |
| F6 | Override: non-reviewer 403, short reason 422; reviewer override → PR #1 check success + APPROVED; audit record (user, reason, time, 4 fingerprints) in Cosmos | ✅ |
| F7 | Unsigned / wrongly signed webhook → 401 | ✅ |

**Bugs found and fixed during E2E testing**
1. Shared image had no `git`, so repo-mcp couldn't clone. Failed closed correctly; added git to the `Dockerfile`.
2. `STORAGE_CONNECTION_STRING` held an account key, not a connection string. The client now accepts either (with `BLOB_ACCOUNT_URL`).
3. Suppressed findings were reported as "fixed". `diff_findings(still_present=...)` now excludes them.
4. AI + Bandit duplicate on the MD5 line (CWE-327 vs 328). Added the weak-hash CWE equivalence group.
5. **PR mode kept dependency findings for every PR**, so a docs-only PR was blocked. They're now kept only when the PR changes the requirements file.
6. Runs didn't record `pr_number` / `head_sha`, making overrides hard to target. Now stored.
7. Local port 8000 conflict, so the orchestrator host port is configurable (`ORCHESTRATOR_HOST_PORT`, default 8080).
8. Provisioning on Windows: `az` couldn't read Git-Bash `/tmp` paths (now `cygpath -m`), and the CLI needed the `application-insights` and `containerapp` extensions pre-installed.

## Demo UI (15 Dec 2026)

- `services/orchestrator/ui/` holds a vanilla HTML/CSS/JS single page served at `/` by the orchestrator.
- `services/orchestrator/ui_api.py` provides the endpoints behind it: `/api/config`, `/api/runs`, `/api/scans/{id}/progress|findings|report`, `/api/prs` and `/api/prs/scan`.
- The last of these, `/api/prs/scan`, runs the same code as a verified webhook; it's needed because GitHub can't reach localhost.
- github-mcp gained the `list_open_prs` and `get_pr` tools.
- Presentation and demo script: `/ui/presentation.html`.
- Fixes made while testing the UI:
  - The stepper showed clone as pending, and showed every step as done on a failed run. It now marks the failed step.
  - "Fixed" counted unreproduced AI findings. Only deterministic tool findings count now.
  - Bandit titles are now readable.
  - The history query now takes TOP as a parameter.
  - The deploy context no longer uploads `.venv-maf`.
  - Bash path conversion for `az` and Python under Git Bash.

## v1.1 Step 0: daily bootstrap (16 Dec 2026), done

The shared subscription deletes our resources every night. `bash infra/bootstrap_daily.sh` (Git Bash, after `az login`) rebuilds them idempotently and then:
- writes endpoints and keys into `.env` via `infra/set_env.py` (values are never printed);
- re-ingests the RAG index;
- runs `infra/smoke_daily.py` (chat, embed, search, cosmos, blob).

The warm run took 57 s.

Lessons from the first run:
- **Soft delete.** `foundry-ashu` was soft-deleted, so the script now **recovers** it, and its deployments `gpt-4.1` and `text-embedding-3-small` come back with it.
- **Model quota.** Subscription-wide GlobalStandard quota for `text-embedding-3-small` is 2000/2000 used. The script reuses any existing deployment of the model and only creates one if none exists.
- **Key Vault name.** `kv-cgashu` is held in soft delete outside our view, so the vault is now `kv-cgashu01`.
- **Git Bash paths.** Windows Python needs `cygpath -m` paths.
- **Docker Desktop.** It failed to start because of a stale `%LOCALAPPDATA%\docker-secrets-engine\engine.sock`. The fix: quit Docker, rename the folder aside, start again. Never use "Reset to factory defaults".

Verified after bootstrap:
- the stack is healthy;
- a full scan completed (13 findings, report built on the first pass, published);
- `/api/prs` lists the sandbox PRs;
- 43 tests pass.

The wipe loses Cosmos memory (all findings show as *new* the next day) and Blob reports.

## Host monitoring and Slack notifications (17 Dec 2026), done (Slack waits for a webhook URL)

**Host monitoring:**
- `node-exporter` (read-only host view, no published port) and Prometheus job `node`.
- grafana.com dashboard **1860 rev 46**, provisioned from `monitoring/grafana/dashboards/node-exporter-full.json` (uid, title, tags and default datasource changed; nothing else).
- Alerts *Host disk almost full* (< 15 % free on `/` or Docker's `/var/lib`, 5 min, sev2) and *Host memory pressure* (< 10 % available, 10 min, sev3), with runbook entries. **15 rules.**
- On the VM: 4 cores, 16 GB, `/` 61 GB, 87 % free.

**Slack:** alert-sink forwards each alert to a Slack Incoming Webhook when `SLACK_WEBHOOK_URL` is set.
- **Message:** Block Kit, with icon, FIRING/RESOLVED, severity, summary, service/code, and **Open in Grafana** and **Runbook** buttons.
- **Safety:** only `https://hooks.slack.com/` is accepted; delivery runs in the background with retries on 429/5xx; the URL is never logged; `SLACK_MIN_SEVERITY` filters; `GET /status` shows counts.
- **Why alert-sink rather than Grafana's Slack contact point:** a provisioned Grafana contact point needs the URL at start-up (an empty one stops Grafana), so Slack stays optional this way.
- Tested with a fake Slack server; the live test needs your webhook URL.

**End-to-end on the VM:** **35 passed, 0 failed, 1 skipped** (Slack pending).

**Found by deploying:** replacing the code folder left running containers on *stale bind mounts*: old dashboards, old rules, no new scrape job. `deploy_vm.sh` now restarts every container that mounts config.

## v1.2 Phase 20: ELK stack replaces the Grafana stack (18 Dec 2026), done

**Why:** the course asks for ELK. Only free (Basic licence) features are used; where Kibana needs a paid licence an open-source tool or a free feature takes its place.

| Before (v1.1) | Now (v1.2) | Notes |
|---|---|---|
| Loki + Grafana Alloy | **Filebeat → Logstash → Elasticsearch** | Logstash parses the JSON line, maps to ECS (`service.name`, `log.level`, `trace.id`, `event.action`), masks secrets, adds `cg.cost_usd`; data stream `logs-codeguardian-default`, 30-day retention, explicit `cg.*` mappings (`logs@custom`) |
| Tempo | **Elastic APM Server** (OTel Collector kept, exporter changed) | `traces-apm-*`; APM UI shows services, transactions and traces (service map is paid; not used) |
| Prometheus (metrics) | **APM metrics** (`metrics-apm.app.*`) + **Metricbeat** (system, docker) | The `cg.*` OTel metrics land unchanged |
| blackbox exporter | **Heartbeat** | 18 monitors: `/health` every 10 s, `/ready` every 60 s |
| node-exporter + dashboard 1860 | **Metricbeat system module** + dashboard **7 Host** | |
| Grafana dashboards | **Kibana**: 7 dashboards, 80 TSVB panels, 7 saved searches, 5 data views, generated as code (`build_dashboards.py`) and checked against live data (`check_dashboards.py`: 73 panels, 0 errors) | |
| Grafana alerting | **ElastAlert2** (open source): 16 rules / 15 alerts → `alert-sink` → Slack | Kibana's webhook/Slack connectors need Gold |
| Prometheus SLO rules | ES counts + TSVB tiles on **6 SLOs and Alerts** | Kibana SLOs need Platinum |
| PromQL/LogQL query pack | 13 **ES\|QL** queries + checker | |

**Verified on the VM:** 36/36 end-to-end through the SSH tunnel, Slack included (full scan 33 s, PR #1 BLOCK in 19 s, PR #2 APPROVE in 10 s, all 16 rules running, hygiene audit PASS). Locally: 35/35 end-to-end, 133 unit tests, hygiene audit PASS over 2,314 log lines and 1,135 spans, the prompt-injection alert delivered to alert-sink with a Kibana link.

**Fixed on the way:** Docker Desktop's binary `local` log driver (Filebeat can't read it → `json-file` with rotation); Filebeat container input needs an id (→ `filestream`); Metricbeat 8.19 dropped `-system.hostfs`; TSVB ratios above 100 % (numerator not restricted to the denominator); unmapped `cg.error_code` (explicit mappings + rollover); cost per scan empty (hourly series).

**Cost of the change:** the ELK stack uses about 4 GB of RAM (Elasticsearch 1.8 GB, Kibana 1 GB, Logstash 0.9 GB) against about 1 GB for the Grafana stack. On the 16 GB VM `ES_HEAP=2g`.

## Deployment to Azure VM (17 Dec 2026), done

**Live:** https://codeguardian-ashu.eastus.cloudapp.azure.com (UI, API, presentation; login = reviewer user + `VM_UI_PASSWORD` in `.env`). Grafana at `:8443`. The webhook `/webhooks/github` has no login and is HMAC-verified.

**VM:** `vm-cg-ashu`, Ubuntu 24.04, Standard_D4s_v4 (East US had no DSv5 quota), 64 GB Premium SSD, static IP with DNS label `codeguardian-ashu`.
- **Network:** NSG allows 22 from the admin IP only; 80, 443 and 8443 are public. Every service port is bound to 127.0.0.1.

**Deployment:** `deploy/vm/deploy_vm.sh` is repeatable. It copies the committed code, writes `.env` (mode 600), installs the GitHub App key for uid 10001 (mode 400), builds and starts Compose with the overlay `deploy/vm/docker-compose.vm.yml`, creates the Grafana viewer, and checks health.
- **Caddy:** Let's Encrypt TLS, plus basic auth that *overwrites* `X-User` with the authenticated user, so the header can't be spoofed. Verified from outside: 401 without login, a forged `X-User` replaced, forged webhook 401, internal ports unreachable.

**End-to-end on the VM** (SSH tunnel): **34/34 PASS**. Full scan 33 s; PR #1 blocked in 19 s; PR #2 approved in 10 s; P 0.846, R 0.917; telemetry audit PASS.

**Found by deploying:**
1. Git Bash converted `/home/...` paths. Fixed with `MSYS_NO_PATHCONV`.
2. The GitHub App key was unreadable by the containers' uid 10001. Docker Desktop on Windows hides file permissions, so it never showed locally. Every clone failed, **while `/ready` said `github_app: ok`**. Fixed: the deploy script installs the key for uid 10001, and readiness now signs an App JWT (regression test).

**GitHub webhook connected (user approved):** the App's webhook URL is now `https://codeguardian-ashu.eastus.cloudapp.azure.com/webhooks/github`, with the secret set to `WEBHOOK_SECRET` via `PATCH /app/hook/config`. Verified: GitHub redelivered the PR #4 `opened` event → VM 202 → gate → check run **success "CodeGuardian AI: approve"** on PR #4. Real PR opens and pushes now trigger the gate automatically.

**Open:**
- The VM bills per hour (`az vm deallocate` to pause).
- The nightly clean-up may delete it (then recreate with `deploy/vm/README.md`).
- While the VM is stopped, GitHub deliveries fail (they can be redelivered from the App settings).

## v1.1 Phase 19: end-to-end check, presentation and handover (17 Dec 2026), done

**End-to-end checker:** `evaluation/e2e_check.py` exercises every feature live and writes `docs/e2e_report.md` / `.json`, plus the proof table in `presentation.html`. **34/34 PASS** covering:
- platform: health, readiness, agent cards, UI;
- security: auth, input validation, webhook HMAC, real signed webhook with dedupe, path safety, reviewer roles, A2A auth;
- full scan: report, history and tokens, memory, RAG, injection event, evaluation;
- PR gate: block, approve, GitHub check run, human-in-the-loop, fail closed;
- observability: trace, logs, metrics, 6 dashboards (106 queries), 13 alerts, SLOs, 18 probes, telemetry audit;
- 129 unit tests.

**Found by it:** `repo: "../etc"` passed validation. Fixed: GitHub name rules, and `repo_url` must match `repo` for github.com (regression test).

**Presentation** (`/ui/presentation.html`) rebuilt for v1.1 as a 25-minute demo: v1.1 architecture and monitoring pipeline, project workflow with a commit per phase, bugs found live, live proof table, evaluation and drill results, dashboard gallery, where to show each part, 10 demo scenes (including trace, dashboards and a live fault with alert and runbook), extra proofs, troubleshooting.

**Also:**
- `docs/architecture.png` regenerated for v1.1, with measured results.
- `docs/azure_resources.md` lists every Azure resource for billing, plus measured token use (~USD 1.22 of gpt-4.1).
- The drill script moved into the repo as `monitoring/drills/run_drill.py`.
- The design note gained a section on what monitoring revealed.

## v1.1 Phase 18: hardening, cost controls and evaluation (17 Dec 2026), done

**Evaluation sheet:** `evaluation/EVALUATION.md`. Success criteria 1, 2, 3, 5, 6 and 7 are met; 4 (ACR and Container Apps deploy) is for demo day.
- **Re-run:** P 0.846 · R 0.917 · vulnerability recall 1.0 · F1 0.880. All 12 seeded issues were found; the remaining errors are 1 bug mislabelled as a smell and 1 duplicate smell.

**Per-scan token budget:** `MAX_TOKENS_PER_SCAN`, default 150,000 (`common/budget.py`).
- **How it works:** the orchestrator sends the remaining tokens in the A2A metadata; agents refuse LLM calls once it is spent and report `tokens_used` back.
- **Normal scan:** 23,405 tokens.
- **Budget set to 3,000:** the run failed closed with `BUDGET_EXCEEDED` at `validate_findings`; the alerts fired.
- **Visibility:** `cg_scan_tokens`, `tokens_used` on run records and logs, and the LLM dashboard's *Per-scan token budget* row.

**Prompt injection:** the detector `mcp_servers/analysis_mcp/injection.py` (tool `run_injection_scan`) emits `security.prompt_injection` events (file, line, pattern only) and `cg_security_events`, plus a 13th alert rule, a runbook entry and an Errors-dashboard *Security* row.
- The seeded `app/service.py:1` comment was detected and alerted 1 minute after the scan.
- A PR that includes that file was still BLOCKED on its findings.

**Telemetry hygiene:** live audit `monitoring/hygiene_audit.py`, run over 16,275 log lines, 9,392 spans and 30 metric labels: PASS. Tests prove it catches each kind of leak.

**Security review:** non-root images, internal ingress except the orchestrator, loopback-only ports, a least-privilege GitHub App, Key Vault on Azure. `pip-audit` of 105 pinned packages: 0 known vulnerabilities.

**Incidents:**
- Docker Desktop was terminated externally twice overnight (exit `0x40010004`).
- The nightly clean-up deleted AIS, Cosmos and Storage again. The bootstrap recreated them, and the Phase 17 "Container instability" alert caught the outage (readiness 0 on 5 services).

## v1.1 Phase 17: alerts, SLOs and incident response (16–17 Dec 2026), done

**Alerts as code:** `monitoring/grafana/build_alerts.py` generates Grafana-managed alerting (`provisioning/alerting/codeguardian.yaml`):
- **12 rules:** the 11 from spec 7.7 plus "Critical error code" for the taxonomy's alert-worthy codes. Each has a severity, a summary, a runbook link and a dashboard panel link.
- **Contact point:** the local `alert-sink` webhook (`monitoring/alert_sink/sink.py`, port 9096; deliveries also logged to Loki).
- **Policy:** group wait 10 s.

**SLOs:** 4 Prometheus recording rules (`monitoring/prometheus/rules/slo.rules.yml`), plus a log-based report-validity SLI. Dashboard **6 SLOs and Alerts** shows SLI vs target, error budget left, the alert list and deliveries.

**Runbook:** `monitoring/runbook.md`, one Confirm / Mitigate / Verify / Escalate entry per alert, plus the incident template.

**Drill (spec 7.11, report `monitoring/drills/2026-12-16-drill.md`):** all 4 scenarios fired alerts that reached the contact point, **time to detect 56 s – 3 min 28 s (SLO ≤ 5 min met)**; recovery 3–17 s.
1. analysis-mcp stopped: Service down, Container instability, Gate fail-closed spike.
2. Wrong deployment: Critical error code `CONFIG_ERROR`, Exception spike.
3. 10 forged webhooks: Webhook anomaly.
4. Time budget 20 s: Critical error code `SCAN_TIMEOUT`, Scans failing.

**Found and fixed:**
- **Incomplete PR scans were counted as `block`, not `fail_closed`,** so the fail-closed alert missed them. Fixed; it fired in the re-run.
- **Alert-sink log lines took the alert's `service` label.** Now logged as `alert_service`.
- **The PR-decision SLI matched no bucket:** OTel exports `le="300000.0"`.
- **Grafana crash-looped on `__dashboardUid__` without `__panelId__`.** Panel ids are now resolved by title.
- **Docker Desktop had stopped during the session.** Restarted; the availability SLO (97.4 %) shows the outage.

**Open:** a second probe location (Azure, Phase 12); email or Teams/Discord receivers once available; the "no webhooks on an active repository" check; burn-rate alerts.

## v1.1 Phase 16: five Grafana dashboards (16 Dec 2026), done

**Dashboards as code:** `monitoring/grafana/build_dashboards.py` generates the five spec 7.6 dashboards into `monitoring/grafana/dashboards/` (provisioned, folder *CodeGuardian*):
1. **Platform Health:** liveness/readiness tiles, availability, replicas, restarts, CPU, memory, request and failure rate, p95 latency, HTTP status codes, Tempo service map.
2. **Agent Performance:** scans per hour by mode/status, scan p50/p95 with exemplars, slowest steps, tool success rate and p95, retries, timeouts, report rebuilds, validator rejections.
3. **LLM Usage and Cost:** estimated cost (range, per scan, last 24 h vs daily budget; prices are dashboard variables), tokens by deployment/agent/kind, model latency, 429/timeout share, RAG latency and empty-result rate.
4. **PR Gate and Quality:** PRs scanned, decisions (pie, over time, per repository), overrides with reason, time to decision, false-positive rate, findings by severity/category, new vs fixed, top vulnerable files.
5. **Errors and Logs:** errors by code and service, failed/incomplete scans (trace link), top exceptions, webhook outcomes, ERROR logs, log search by scan id.

Every dashboard starts with the same four "is it healthy?" tiles (scan failure rate, p95 scan duration, PR block rate, tokens per scan) with shared colours and thresholds, and has time-range plus service or repository filters.

**New data sources:** the collector's `docker_stats` receiver (own Compose project only) for container metrics; Tempo span-metric dimension `http.status_code`; Alloy label `repository`; orchestrator `scan.completed` gains `new_findings`, `fixed_findings`, `build_count`, `override_user`, `override_reason`, plus one `report.file` event per file (counts and path only).

**Tools:** `check_dashboards.py` runs all 85 panel queries (0 errors); `create_viewer.py` creates the read-only `viewer` user (can read: 200, cannot save: 403); `screenshot_dashboards.py` captures `docs/dashboards/*.png` as the viewer. Load: 14 full scans and 8 PR scans.

**Found and fixed:**
- **Gate approved code it never scanned (fail open).** A PR scan that checked out the wrong ref (default `main`) found nothing in the PR's files and APPROVED. `clone_repo` now returns the commit, and a PR scan fails closed (`VALIDATION_FAILED`) unless it equals `head_sha`. Real PRs #1 and #3 now BLOCK with 2 findings each.
- **Orchestrator froze during scans.** Sync Cosmos/Blob calls and report rendering ran inside async nodes, so status requests stalled for 5–13 s with two scans running. They now run in worker threads (no slow polls in the re-run).
- **ERROR-log noise.** The MCP SDK logged an ERROR (`ClosedResourceError`) on every normal client disconnect: 550 lines in 3 hours. Filtered out; real tool failures still show on the caller side.
- **Invisible first increments, again:** report rebuilds, feedback and validator rejections are now primed at 0.
- Replica counts double-counted recreated containers (exporter `metric_expiration: 90s`).

**Not shown with data yet:** overrides (none recorded today; the override API call needs your OK) and false-positive feedback (marking a real finding would hide it from later demo scans).

## v1.1 Phase 15: error tracking and diagnostics (16 Dec 2026), done

**Taxonomy:** `common/errors.py` holds 16 codes (spec 7.9 plus `STORE_ERROR` and `INTERNAL_ERROR`). `classify()` maps any exception to a code, following the cause chain and unwrapping exception groups, and never raises. `record_error()` puts the code on the span, `cg_errors_total{code,component}` and the log line.

**Root cause across A2A:** a failed agent task carries only `[CODE]`; the orchestrator reads it back.

**Retries:**
- **A2A:** exponential backoff with full jitter, retryable codes only.
- **MCP:** 3 attempts for connection failures only; never for GitHub writes or timeouts.
- **LLM:** the SDK retries; an httpx hook counts every 429 or 5xx attempt in `cg_llm_errors` and `cg_retries_total`.

**Run records:** each run stores `error_code`, `failed_step`, `duration_ms` and `complete`. The UI history API returns them too.

**Probes:**
- `/ready` on all 9 services checks their own dependencies and returns codes only. Healthy results are cached 60 s, failures 10 s.
- Blackbox exporter jobs probe `/health` every 10 s and `/ready` every 60 s; `probe_success` shows all 18 up.
- Container Apps gets a readiness probe in `infra/deploy.py`.

**Docs and queries:** `monitoring/error_catalogue.md`, queries q11–q13, study guide `phase15_skill1_error_tracking.md`.

**Checkpoint (3 forced errors), all classified in logs, trace, metric and run record:**
1. `analysis-mcp` stopped → `TOOL_ERROR`, retried, run `complete=false`, `failed_step=scan`.
2. Wrong deployment in the validator → `CONFIG_ERROR` from the validator's `llm.call` through A2A to the run record; not retried, failed in 24 s.
3. Forged webhook signature ×3 → 401, `webhook.rejected`, `cg_webhook_events{bad_signature}=3`, `WEBHOOK_BAD_SIGNATURE`.

**Found and fixed:**
- **Silent incomplete scans.** A full scan with every analyser down reported "completed" and nothing else. It is now recorded as incomplete with its cause.
- **First errors invisible.** The first error of a kind didn't show in `increase()`. Counters are now primed at 0.
- **Wrong pr-gate readiness check.** pr-gate checked a GitHub key it must not hold; it now checks `github-mcp`.
- **Cold-start not-ready.** One slow AOAI check held the validator not-ready for 60 s. Failures are now cached only 10 s, with a 15 s check timeout.
- **Lost causes.** `classify` now follows `__cause__`, so wrapped errors keep their real code.
- **Another mid-day wipe.** The storage account was deleted again; the bootstrap recreated it.

**Tests:** 92 pass (27 new, mostly in `tests/test_errors.py`).

## v1.1 Phase 14: structured logging and Loki (16 Dec 2026), done

**Schema (spec 7.4):** `common/logging.py` writes one JSON object per line: `ts` (UTC), `level`, `service`, `event`, `trace_id`, `span_id`, `scan_id`, plus fields such as `agent`, `step`, `tool`, `duration_ms`, `tokens_in`/`tokens_out`, `status`, `error_code`, `exception_type`. A `ContextFilter` adds the context automatically. Fields are masked and deny-listed, sharing one definition with the span attributes. Uvicorn and MCP logs are routed through the same JSON handler, and probe and httpx noise is dropped.

**Events:** `step.*`, `agent.step.*`, `tool.call`, `llm.call`, `scan.completed`/`scan.failed`, `webhook.rejected`.

**Pipeline:** stdout → Grafana Alloy (this Compose project only) → Loki 3.4 (30-day retention). `level` and `service` are labels; `trace_id`, `scan_id` and `event` are structured metadata. Grafana links log → trace (derived field) and span → logs (`tracesToLogsV2`).

**Query pack:** `monitoring/queries/queries.yaml` holds the spec's 6 reference queries in PromQL/LogQL plus 4 of our own. All 11 pass `check_queries.py` against the live stack.

**Verified live:**
- A full scan produced 186 log lines across 5 services, all with one `trace_id` and none missing it.
- Failure drill (validator stopped): the failed scan was found with q10, and its timeline rebuilt with q4: retries, then `step.failed AgentCallError`, then `scan.failed`. The trace shows `httpx.ConnectError`.
- From that span, Grafana found 202 log lines.

**Found and fixed:**
- **`scan.failed` had no `scan_id`.** LangGraph runs nodes in copied contexts, so it is now set once around the whole run in `main._run`. The regression test fails without the fix.
- **q2 returned no data when there were no errors.** It now uses `or ... * 0`.

**Tests:** 65 pass (7 new).

## v1.1 Phase 13: telemetry foundation (16 Dec 2026), done

**Pipeline:** OpenTelemetry SDK (OTLP/HTTP) → OTel Collector → Prometheus (metrics) + Tempo (traces, service graph) → Grafana on :3001, all in `docker-compose.yml`. Configuration is in `monitoring/`, provisioned as code.

**Code changes:**
- `common/telemetry.py`: setup, `span` / `root_span` / `traced` / `timed`, the 17 catalogue metrics, hygiene `_clean`, `run_mcp_server`.
- `common/llm.py`: `LLMTelemetry` callback.
- `common/mcp_client.py`: `tool.call`.
- Agent step spans in `common/a2a_server.py`.
- Node spans and run metrics in `graph.py`.
- `webhook.github` root span and webhook metrics in `webhook.py`.
- Validator rejection reasons, `rag.retrieve`, and `github.api` spans in `github-mcp`.

**Tests:** 15 new in `tests/test_telemetry.py` and `test_common.py`; 58 pass.

**Verified live:**
- A full scan is one trace of 508 spans across 7 services.
- The PR gate on PR #4 is one `webhook.github` trace across 8 services, including `github-mcp`.
- `cg_*` metrics are in Prometheus: scans, durations, steps, tools, tokens and decisions.
- Grafana reads both datasources.

**Found and fixed:**
- **Fail-closed gap.** When Cosmos disappeared mid-scan, the `fail` node crashed while saving the run, and the scan stayed "running" forever. `_save_run` now tolerates store errors (regression test added).
- **False errors on 404 reads.** Cosmos 404 point reads were flagged as errors; a response hook marks them OK.
- **Hygiene regex too broad.** It also dropped `error_code` (caught by a test).
- **Span noise.** Per-message ASGI spans and A2A SDK internal spans are turned off; a trace went from 546 spans of mostly noise to useful ones.
- **Mid-day wipe.** The admin's auto-delete also ran during the day, not only overnight. Key Vault is now opt-in (`WITH_KV=1`, date-stamped name), because every wipe soft-deletes the vault name for 90 days.

## Azure environment (shared subscription, Contributor on RG `Azure` only)

Contributor can't create role assignments, so `infra/provision_shared.sh` uses a Key Vault in access-policy mode, service keys stored only in Key Vault (Container Apps secret refs), Cosmos data-plane RBAC (keyless), and ACR admin credentials kept in Key Vault. Resources: `acrcgashu`, `law-cgashu`, `appi-cgashu`, `cae-cgashu` (eastus), `id-cgashu`, `kv-cgashu`, file share `cgwork` on `stcodeguardashu`; apps are named `cgashu-*`. Reused: `Foundry-Ashu`, `srch-codeguard-ashu`, `cosmos-ashu`, `stcodeguardashu`. Deploy: `bash infra/deploy.sh` (one shared image + analysis image; YAML specs from `infra/deploy.py`).

## Needs your input next

1. **GitHub:** the repo link (for pushing) plus a GitHub App and sandbox repo for the live PR test (`study/00_resources_setup.md` §9–10), then fill `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY_PATH` and `WEBHOOK_SECRET` in `.env`.
2. **Blob Storage** (§4) for uploading reports.
3. **Optional:**
   - Foundry project → `FOUNDRY_PROJECT_ENDPOINT`, then run `python -m services.report_validator_agent.foundry --create` → `FOUNDRY_AGENT_ID`.
   - App Insights → `APPLICATIONINSIGHTS_CONNECTION_STRING`.
4. **For Azure deploy:** ACR, Container Apps environment, managed identity, Key Vault with the 3 secrets, and `infra/.deploy.env`.
5. **Docker Desktop running** to build and run `docker compose up --build`.

## Pending: code (do later)

- [ ] **Tests not yet written**, skipped to save tokens:
  - `mcp_servers/safety.py`: traversal, symlink escape, timeout
  - normalisers: one fixture per tool output in `tests/fixtures/`
  - `rag/ingest.chunk`
  - scanner `merge`, `evidence_matches`, `risk_score`
- [x] Seeded repo + ground truth + compact `evaluation/evaluate.py` (done). Still to do: the full evaluator from the Phase 13 guide (CI exit codes, experiment summaries).
- [ ] ~~Seeded vulnerable repo~~ in `evaluation/seeded_repo/` and `evaluation/ground_truth.csv` (spec in `.claude/skills/evaluate-scanner/SKILL.md`), plus `evaluation/evaluate.py`. Full code is in the Phase 13 skill 2 study guide.
- [ ] **Retrieval eval** (10-question gold set, ≥ 9/10): `evaluation/retrieval_eval.py`, code in the Phase 4 skill 4 guide.
- [ ] **Phase 6–8 tests:**
  - validator: `bounded_severity`, `evidence_at`
  - report: `mechanical_checks` with corrupted-report fixtures
  - memory: `diff_findings`, `active_suppressions`
  - graph: "a broken report loops once, then fails closed", using fake nodes
  - API: feedback auth and 404s (TestClient)
- [ ] **Durable checkpointer:** `main.py` uses `InMemorySaver`, so a restart loses paused reviews. Switch to SQLite, Postgres or Cosmos (see the Phase 8 skill 2 guide).
- [ ] **Real API authentication:** `X-User` header for now; Phase 9 adds Entra ID / signed tokens. Don't expose the API before then.
- [ ] **Phase 8 fan-out:** the scanner already parallelises internally. Optional: LangGraph `Send` fan-out per file group, as the study guide shows.
- [ ] **Phase 10:** the `publish` node posts nothing to GitHub yet. Add check run and review publishing through github-mcp.
- [ ] **Large files:** the scanner currently sends only the first `MAX_TOKENS_PER_FILE` tokens of big files. Add line windowing in Phase 8.
- [ ] **Config keys the guides introduce but `common/config.py` lacks:** `AUTH_MODE`, `CHECKPOINTER`, `SCAN_CONCURRENCY` (`FEEDBACK_REVIEWERS` is done). Add them when building Phases 7–9.
- [ ] **Microsoft Agent Framework** needs `mcp>=2.2`, which conflicts with this project's `mcp<2` pin (required by `langchain-mcp-adapters`). Give the MAF service its own requirements file in Phase 11.
- [x] "Max 2 report rebuilds" means 2 builds in total (the first plus one rebuild), implemented in `route_after_report_check`.

## Pending: study-guide clean-up (all 44 guides are written; these are consistency fixes)

- [ ] Turn plain-text cross-references into real links in the Phase 1, 5 and 6 guides (for example `study/phase04_*` → the actual file).
- [ ] **Phase 1 guides:** they teach workarounds for `provision.sh` bugs that are now fixed in the script (`MSYS_NO_PATHCONV`, suffix persistence, the `reports` container, serverless Cosmos, the Search role). Reword them as "the script does X because…".
- [ ] **Phase 2 skill 2 (Pydantic):** it describes `str_strip_whitespace` on `Finding` (now removed, so evidence keeps its whitespace) and blank keys becoming an empty `SecretStr` (now `env_ignore_empty=True`). Its settings table also misses `EMBED_DIMENSIONS`.
- [ ] **Phase 7 skill 2 (Cosmos):** it says provisioning creates a provisioned-throughput account (now serverless). Its TTL note still applies.
- [ ] **Phase 3–5 Level 4 sections vs the real code:** some file and function names differ. The guides use `rag/clients.py` where the real code is `rag/search_index.py` (which holds `embed_texts`/`index_client`), and the scanner details differ. Align the guides with the code.
- [ ] **`00_resources_setup.md`:** add a note that `az login` doesn't work inside Docker containers, so the local Docker Compose stack uses the optional keys in `.env`.
- [ ] Verify the snippets marked *version-sensitive* when you reach each phase (MCP, A2A SDK 1.x, LangChain 1.x, LangGraph, MAF, Foundry 2.x, azure-monitor-opentelemetry).

## Environment notes

- **Scanners:** Bandit, pip-audit and Semgrep come from `requirements-dev.txt`. **Gitleaks 8.30.1** isn't a pip package: it's the official GitHub release binary (checksum verified), copied to `.venv/Scripts/gitleaks.exe`. On a fresh clone, download it again from github.com/gitleaks/gitleaks/releases; the analysis-mcp Docker image installs it in Phase 12.
- **Azure (live, tested):** Cosmos DB account (serverless) with database `codeguardian` and containers `findings`, `feedback`, `runs` (pk `/repo`). AI Search indexes `security-knowledge` and `finding-memory` (1536 dims, for `text-embedding-3-small`).
- **Still blank in `.env`:** `AOAI_ENDPOINT` / `AOAI_API_KEY` / deployment names (blocks smoke test, ingest and LLM agents), and Blob (reports are built but not uploaded until it's set).

## How to re-run the live end-to-end check

Start repo-mcp and analysis-mcp with `CG_WORK_ROOT` pointing at a folder that contains a copy of `evaluation/seeded_repo` named `seeded`. Then run the graph with `workspace_ready: True`. This flag is for tests only and the API can't set it. Score the report with `python -m evaluation.evaluate <report.json>`.

## Key decisions so far

- **Secrets:** Gitleaks runs without `--redact` so the normaliser can mask the exact value. Raw output never leaves the analysis-mcp process, and any unmatched long token is masked as a fallback.
- **Severity:** findings for high-risk CWEs (injection, hard-coded credentials, deserialisation) are raised one level by the normaliser, so Bandit's *medium* SQL injection becomes `major` and blocks.
- **Report enrichment:** the LLM may rewrite only `explanation` and `suggested_fix`; location, evidence and severity are copied by code.
- **Fail reasons:** a failure always says why, including the report-validation defects when there was no node error.
- **Scanner output:** the LLM returns a strict `LLMFindingList`, which code converts to `Finding`. Findings whose evidence doesn't match the file are dropped and counted in `llm_rejected`.
- **`ScanResult.complete = False`** (tool error, LLM error or skipped files) means the orchestrator must **fail closed** in PR mode.
- **Azure clients** are built only in `common/azure_clients.py`. A key from `.env` is optional; otherwise `DefaultAzureCredential` is used.
- **Full scans** never trigger the gate. **PR scans** publish the BLOCK first (fail closed), then wait for an optional reviewer override.
- **Graph state** holds findings as JSON dicts, not Pydantic objects, so it is safe to checkpoint.
- **Docker images** are built from the repo root (`-f services/<svc>/Dockerfile .`).
- **`FOUNDRY_AGENT_ID`** is `name:version` (the current Foundry agents API).
