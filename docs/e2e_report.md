# End-to-end feature check

Run 2026-12-17 07:21 UTC by `python -m evaluation.e2e_check` against the local Docker Compose stack with live Azure services.

**34 passed · 3 failed · 1 skipped**

| Area | Feature | Result | Evidence |
|---|---|---|---|
| Platform | Liveness /health on all 9 services | ✅ PASS | 9/9 return 200 (7s) |
| Platform | Readiness /ready (Azure OpenAI, Search, Cosmos, Blob, tools, GitHub) | ✅ PASS | 9/9 ready; dependencies checked: analysers, aoai, blob, cosmos, git, github_app, github_mcp, search, workspace (9s) |
| Platform | A2A agent cards (5 agents, skills advertised) | ✅ PASS | scanner-agent: scan_files, scan_diff; validator-agent: validate_findings; report-agent: build_report; report-validator-agent: validate_report; pr-gate-agent: decide_pr, publish_result (5s) |
| Platform | Web UI and presentation served | ✅ PASS | /ui/, presentation, app.js 200; default repo AshutoshKY125/codeguardian-sandbox (8s) |
| Security | Caller identity required (no X-User → 401) | ✅ PASS | POST /scans without identity → 401 (1s) |
| Security | Input validation (bad repo name, non-https URL) | ✅ PASS | repo '../etc' → 422; repo_url file:// → 422 (2s) |
| Security | Webhook HMAC (X-Hub-Signature-256) over the raw body | ✅ PASS | forged signature → 401; valid signature (ping) → 202 {"status":"pong"} (2s) |
| Security | Webhook: real signed 'opened' event accepted once, redelivery deduplicated, others ignored | ✅ PASS | opened → {"status":"accepted"} (starts the PR #2 gate exactly as GitHub would); same delivery id → {"status":"duplicate"}; action 'closed' → {"status":"ignored"} (3s) |
| Security | Path safety in repo-mcp (traversal rejected) | ✅ PASS | read_file('../../etc', 'passwd') → rejected: path outside workspace (5s) |
| Security | Reviewer role for overrides and suppressions | ✅ PASS | override by non-reviewer → 403; false-positive by non-reviewer → 403 (2s) |
| Security | A2A service auth (agent rejects a call without the token) | ✅ PASS | unauthenticated JSON-RPC to validator-agent /a2a/jsonrpc → 401 (2s) |
| Full scan | Full scan completes (clone → analysers → LLM review → validate → report → publish) | ✅ PASS | scan-04ed399db436 completed in 33 s; findings by severity {'critical': 5, 'major': 5, 'minor': 2, 'info': 1} (34s) |
| Full scan | Findings carry file, line, severity, category, CWE (one schema) | ✅ PASS | 13 findings, all with file/line/severity/category; 7 with CWE (2s) |
| Full scan | HTML report (executive summary, findings, fixes) | ✅ PASS | 15,522 bytes; contains ['Executive summary', 'CWE', 'fix'] (1s) |
| Full scan | Run history, Blob report links, token use | ✅ PASS | history: status completed, complete True, 28986 ms, 23277 tokens (budget 150000) (1s) |
| Full scan | Memory: findings compared with the previous run (new / existing / fixed) | ✅ PASS | statuses {'existing': 13} (Cosmos memory of earlier scans) (0s) |
| Full scan | RAG: knowledge-base retrieval used for guidance | ✅ PASS | 12 rag.retrieve spans in the scan trace (AI Search, index security-knowledge) (14s) |
| Full scan | Prompt-injection attempt in scanned code logged as a security event | ✅ PASS | ignore-instructions at app/service.py:1 (2s) |
| Full scan | Evaluation against ground truth (precision / recall) | ✅ PASS | precision 0.846, recall 0.917, vuln recall 1.0, F1 0.88 (targets ≥ 0.8) (0s) |
| PR gate | Open PRs listed from GitHub (github-mcp) | ✅ PASS | 3 open PRs: #4, #2, #1 (1s) |
| PR gate | PR with vulnerabilities is BLOCKED (check run + review on GitHub) | ✅ PASS | PR #1 scan-98790444a4ba: BLOCK in 19 s - 2 blocking finding(s) (21s) |
| PR gate | Docs-only PR is APPROVED | ✅ PASS | PR #2 scan-767625d86559: APPROVE in 10 s - no findings (12s) |
| PR gate | Check run published on GitHub with the gate's conclusion | ✅ PASS | PR #1 head bad1f58d: check run 'failure CodeGuardian AI: block' (1s) |
| PR gate | Human-in-the-loop: blocked PR waits for an authorised reviewer | ✅ PASS | scan-98790444a4ba status awaiting_review (next: human_review); override by non-reviewer → 403 (not overridden) (1s) |
| PR gate | Fail closed: PR scan of the wrong commit is BLOCKED | ✅ PASS | BLOCK - fail closed: prepare_repo: [VALIDATION_FAILED] checked-out commit a414fe00dcbd is not the PR head e9fb625ade24 (6s) |
| Observability | One trace per scan across all services | ❌ FAIL | KeyError: 'full' (0s) |
| Observability | Structured JSON logs in Loki, joined by scan_id and trace_id | ❌ FAIL | KeyError: 'full' (0s) |
| Observability | Business metrics in Prometheus | ❌ FAIL | ['cg_findings_total', 'cg_llm_tokens', 'cg_tool_calls', 'cg_scan_tokens_count'] (0s) |
| Observability | Six Grafana dashboards provisioned; all panel queries run | ✅ PASS | 6 dashboards; 106 queries: 0 errors, 3 empty (90s) |
| Observability | 13 alert rules healthy; contact point receiving | ✅ PASS | 13 rules, all healthy; firing now: ['Exception spike', 'Gate fail-closed spike', 'Prompt-injection attempt', 'Scans failing']; 4 deliveries held by alert-sink (2s) |
| Observability | SLO recording rules evaluated | ✅ PASS | sli_orchestrator_availability 98.65%; sli_scans_ok 65.92%; sli_llm_success 99.53%; sli_pr_decision_in_time 100.00% (0s) |
| Observability | Blackbox probes (liveness and readiness, 18 targets) | ✅ PASS | 18/18 probes up (0s) |
| Observability | Telemetry hygiene audit (no secrets, code or personal data stored) | ✅ PASS | logs: 4210 lines · traces: 3203 spans · metric labels: 30 names · PASS: no secrets, source code or personal data found (98s) |
| Quality | Unit tests | ✅ PASS | all passed (131 tests) (10s) |
| Observability | Seven Grafana dashboards provisioned (6 own + host 1860); all panel queries run | ✅ PASS | 7 dashboards; 106 queries: 0 errors, 24 empty (215s) |
| Observability | 15 alert rules healthy; contact point receiving | ✅ PASS | 15 rules, all healthy; firing now: none; 0 deliveries held by alert-sink (0s) |
| Observability | Host metrics (node-exporter): disk and memory headroom | ✅ PASS | disk: /var/lib 92% free; memory 69% available (alerts at 15 % / 10 %) (0s) |
| Observability | Slack notifications from alert-sink | ⏭ SKIP | SLACK_WEBHOOK_URL not set (alerts still reach the webhook contact point) (0s) |
