# End-to-end feature check

Run 2026-12-18 05:20 UTC by `python -m evaluation.e2e_check` against the local Docker Compose stack with live Azure services.

**35 passed · 0 failed · 1 skipped**

| Area | Feature | Result | Evidence |
|---|---|---|---|
| Platform | Liveness /health on all 9 services | ✅ PASS | 9/9 return 200 (0s) |
| Platform | Readiness /ready (Azure OpenAI, Search, Cosmos, Blob, tools, GitHub) | ✅ PASS | 9/9 ready; dependencies checked: analysers, aoai, blob, cosmos, git, github_app, github_mcp, search, workspace (2s) |
| Platform | A2A agent cards (5 agents, skills advertised) | ✅ PASS | scanner-agent: scan_files, scan_diff; validator-agent: validate_findings; report-agent: build_report; report-validator-agent: validate_report; pr-gate-agent: decide_pr, publish_result (0s) |
| Platform | Web UI and presentation served | ✅ PASS | /ui/, presentation, app.js 200; default repo AshutoshKY125/codeguardian-sandbox (0s) |
| Security | Caller identity required (no X-User → 401) | ✅ PASS | POST /scans without identity → 401 (0s) |
| Security | Input validation (bad repo name, non-https URL) | ✅ PASS | repo '../etc' → 422; repo_url file:// → 422 (0s) |
| Security | Webhook HMAC (X-Hub-Signature-256) over the raw body | ✅ PASS | forged signature → 401; valid signature (ping) → 202 {"status":"pong"} (0s) |
| Security | Webhook: real signed 'opened' event accepted once, redelivery deduplicated, others ignored | ✅ PASS | opened → {"status":"accepted"} (starts the PR #2 gate exactly as GitHub would); same delivery id → {"status":"duplicate"}; action 'closed' → {"status":"ignored"} (1s) |
| Security | Path safety in repo-mcp (traversal rejected) | ✅ PASS | read_file('../../etc', 'passwd') → rejected: path outside workspace (4s) |
| Security | Reviewer role for overrides and suppressions | ✅ PASS | override by non-reviewer → 403; false-positive by non-reviewer → 403 (0s) |
| Security | A2A service auth (agent rejects a call without the token) | ✅ PASS | unauthenticated JSON-RPC to validator-agent /a2a/jsonrpc → 401 (0s) |
| Full scan | Full scan completes (clone → analysers → LLM review → validate → report → publish) | ✅ PASS | scan-91773e3ebc26 completed in 68 s; findings by severity {'critical': 6, 'major': 4, 'minor': 2, 'info': 1} (68s) |
| Full scan | Findings carry file, line, severity, category, CWE (one schema) | ✅ PASS | 13 findings, all with file/line/severity/category; 7 with CWE (0s) |
| Full scan | HTML report (executive summary, findings, fixes) | ✅ PASS | 15,418 bytes; contains ['Executive summary', 'CWE', 'fix'] (0s) |
| Full scan | Run history, Blob report links, token use | ✅ PASS | history: status completed, complete True, 67308 ms, 23121 tokens (budget 150000) (1s) |
| Full scan | Memory: findings compared with the previous run (new / existing / fixed) | ✅ PASS | statuses {'existing': 13} (Cosmos memory of earlier scans) (0s) |
| Full scan | RAG: knowledge-base retrieval used for guidance | ✅ PASS | 12 rag.retrieve spans in the scan trace (AI Search, index security-knowledge) (0s) |
| Full scan | Prompt-injection attempt in scanned code logged as a security event | ✅ PASS | ignore-instructions at app/service.py:1 (0s) |
| Full scan | Evaluation against ground truth (precision / recall) | ✅ PASS | precision 0.846, recall 0.917, vuln recall 1.0, F1 0.88 (targets ≥ 0.8) (0s) |
| PR gate | Open PRs listed from GitHub (github-mcp) | ✅ PASS | 3 open PRs: #4, #2, #1 (1s) |
| PR gate | PR with vulnerabilities is BLOCKED (check run + review on GitHub) | ✅ PASS | PR #1 scan-ab686c7d56ab: BLOCK in 41 s - 2 blocking finding(s) (44s) |
| PR gate | Docs-only PR is APPROVED | ✅ PASS | PR #2 scan-1352347a56c4: APPROVE in 16 s - no findings (19s) |
| PR gate | Check run published on GitHub with the gate's conclusion | ✅ PASS | PR #1 head bad1f58d: check run 'failure CodeGuardian AI: block' (1s) |
| PR gate | Human-in-the-loop: blocked PR waits for an authorised reviewer | ✅ PASS | scan-ab686c7d56ab status awaiting_review (next: human_review); override by non-reviewer → 403 (not overridden) (0s) |
| PR gate | Fail closed: PR scan of the wrong commit is BLOCKED | ✅ PASS | BLOCK - fail closed: prepare_repo: [VALIDATION_FAILED] checked-out commit a414fe00dcbd is not the PR head e9fb625ade24 (8s) |
| Observability | One trace per scan across all services (Elastic APM) | ✅ PASS | trace 9d294903d79b: 520 spans, 7 services; span kinds ['workflow.node.scan', 'agent.scan', 'tool.call', 'llm.call', 'rag.retrieve'] (0s) |
| Observability | Structured JSON logs in Elasticsearch (Filebeat -> Logstash), joined by scan_id and trace.id | ✅ PASS | 162 lines from 5 services; 162 carry the scan's trace.id (0s) |
| Observability | Metrics in Elasticsearch: cg.* via APM, host + containers via Metricbeat | ✅ PASS | 8 cg.* metric families in metrics-apm; last 5 min: 577 host + 1663 container metric documents (0s) |
| Observability | Seven Kibana dashboards imported; every panel renders | ✅ PASS | 7 dashboards; 73 panels: 0 errors, 26 empty; saved objects missing in Kibana: 0 (17s) |
| Observability | 15 alert rules (16 ElastAlert2 rules) running; alerts reach alert-sink | ✅ PASS | 16 rules ran in the last 30 min (some run every 15 min), 0 rule errors; 1 alerts sent; 0 held by alert-sink (0s) |
| Observability | SLOs computable from the stored data | ✅ PASS | orchestrator availability 99.54%; scans without system error 87.50%; LLM calls succeeding 100.00% (0s) |
| Observability | Heartbeat probes (liveness and readiness, 18 monitors) | ✅ PASS | 18/18 monitors up (latest result each) (0s) |
| Observability | Host metrics (Metricbeat): data disk and memory headroom | ✅ PASS | data disk 5% used, memory 56% used (alerts at 85 % / 90 %) (0s) |
| Observability | Slack notifications from alert-sink | ⏭ SKIP | SLACK_WEBHOOK_URL not set (alerts still reach the webhook receiver) (0s) |
| Observability | Telemetry hygiene audit (no secrets, code or personal data stored) | ✅ PASS | logs: 2314 lines · traces: 1135 spans · metric labels: 29 names · PASS: no secrets, source code or personal data found (2s) |
| Quality | Unit tests | ✅ PASS | all passed (133 tests) (14s) |
