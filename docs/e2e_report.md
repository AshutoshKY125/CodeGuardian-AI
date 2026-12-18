# End-to-end feature check

Run 2026-12-18 06:58 UTC by `python -m evaluation.e2e_check` against the Azure VM deployment `vm-cg-ashu` (ELK stack, through an SSH tunnel) with live Azure services. The readiness check was re-run once after a single Azure OpenAI ping timeout right after the deploy.

**36 passed · 0 failed · 0 skipped**

| Area | Feature | Result | Evidence |
|---|---|---|---|
| Platform | Liveness /health on all 9 services | ✅ PASS | 9/9 return 200 (8s) |
| Platform | Readiness /ready (Azure OpenAI, Search, Cosmos, Blob, tools, GitHub) | ✅ PASS | 9/9 ready; dependencies checked: analysers, aoai, blob, cosmos, git, github_app, github_mcp, search, workspace (8s) |
| Platform | A2A agent cards (5 agents, skills advertised) | ✅ PASS | scanner-agent: scan_files, scan_diff; validator-agent: validate_findings; report-agent: build_report; report-validator-agent: validate_report; pr-gate-agent: decide_pr, publish_result (5s) |
| Platform | Web UI and presentation served | ✅ PASS | /ui/, presentation, app.js 200; default repo AshutoshKY125/codeguardian-sandbox (4s) |
| Security | Caller identity required (no X-User → 401) | ✅ PASS | POST /scans without identity → 401 (1s) |
| Security | Input validation (bad repo name, non-https URL) | ✅ PASS | repo '../etc' → 422; repo_url file:// → 422 (2s) |
| Security | Webhook HMAC (X-Hub-Signature-256) over the raw body | ✅ PASS | forged signature → 401; valid signature (ping) → 202 {"status":"pong"} (2s) |
| Security | Webhook: real signed 'opened' event accepted once, redelivery deduplicated, others ignored | ✅ PASS | opened → {"status":"accepted"} (starts the PR #2 gate exactly as GitHub would); same delivery id → {"status":"duplicate"}; action 'closed' → {"status":"ignored"} (3s) |
| Security | Path safety in repo-mcp (traversal rejected) | ✅ PASS | read_file('../../etc', 'passwd') → rejected: path outside workspace (5s) |
| Security | Reviewer role for overrides and suppressions | ✅ PASS | override by non-reviewer → 403; false-positive by non-reviewer → 403 (2s) |
| Security | A2A service auth (agent rejects a call without the token) | ✅ PASS | unauthenticated JSON-RPC to validator-agent /a2a/jsonrpc → 401 (2s) |
| Full scan | Full scan completes (clone → analysers → LLM review → validate → report → publish) | ✅ PASS | scan-8813cbccb012 completed in 33 s; findings by severity {'critical': 5, 'major': 5, 'minor': 2, 'info': 1} (33s) |
| Full scan | Findings carry file, line, severity, category, CWE (one schema) | ✅ PASS | 13 findings, all with file/line/severity/category; 7 with CWE (1s) |
| Full scan | HTML report (executive summary, findings, fixes) | ✅ PASS | 15,485 bytes; contains ['Executive summary', 'CWE', 'fix'] (1s) |
| Full scan | Run history, Blob report links, token use | ✅ PASS | history: status completed, complete True, 28943 ms, 23187 tokens (budget 150000) (1s) |
| Full scan | Memory: findings compared with the previous run (new / existing / fixed) | ✅ PASS | statuses {'existing': 13} (Cosmos memory of earlier scans) (0s) |
| Full scan | RAG: knowledge-base retrieval used for guidance | ✅ PASS | 12 rag.retrieve spans in the scan trace (AI Search, index security-knowledge) (4s) |
| Full scan | Prompt-injection attempt in scanned code logged as a security event | ✅ PASS | ignore-instructions at app/service.py:1 (1s) |
| Full scan | Evaluation against ground truth (precision / recall) | ✅ PASS | precision 0.846, recall 0.917, vuln recall 1.0, F1 0.88 (targets ≥ 0.8) (0s) |
| PR gate | Open PRs listed from GitHub (github-mcp) | ✅ PASS | 3 open PRs: #4, #2, #1 (1s) |
| PR gate | PR with vulnerabilities is BLOCKED (check run + review on GitHub) | ✅ PASS | PR #1 scan-c49d0bf8a58b: BLOCK in 19 s - 2 blocking finding(s) (21s) |
| PR gate | Docs-only PR is APPROVED | ✅ PASS | PR #2 scan-ab9150092fad: APPROVE in 10 s - no findings (12s) |
| PR gate | Check run published on GitHub with the gate's conclusion | ✅ PASS | PR #1 head bad1f58d: check run 'failure CodeGuardian AI: block' (1s) |
| PR gate | Human-in-the-loop: blocked PR waits for an authorised reviewer | ✅ PASS | scan-c49d0bf8a58b status awaiting_review (next: human_review); override by non-reviewer → 403 (not overridden) (1s) |
| PR gate | Fail closed: PR scan of the wrong commit is BLOCKED | ✅ PASS | BLOCK - fail closed: prepare_repo: [VALIDATION_FAILED] checked-out commit a414fe00dcbd is not the PR head e9fb625ade24 (7s) |
| Observability | One trace per scan across all services (Elastic APM) | ✅ PASS | trace f9683cd2a6bc: 533 spans, 7 services; span kinds ['scan.run', 'workflow.node.scan', 'agent.scan', 'tool.call', 'llm.call', 'rag.retrieve'] (0s) |
| Observability | Structured JSON logs in Elasticsearch (Filebeat -> Logstash), joined by scan_id and trace.id | ✅ PASS | 53 lines from 5 services; 53 carry the scan's trace.id (3s) |
| Observability | Metrics in Elasticsearch: cg.* via APM, host + containers via Metricbeat | ✅ PASS | 8 cg.* metric families in metrics-apm; last 5 min: 569 host + 1699 container metric documents (2s) |
| Observability | Seven Kibana dashboards imported; every panel renders | ✅ PASS | 7 dashboards; 73 panels: 0 errors, 25 empty; saved objects missing in Kibana: 0 (154s) |
| Observability | 15 alert rules (16 ElastAlert2 rules) running; alerts reach alert-sink | ✅ PASS | 16 rules ran in the last 30 min (some run every 15 min), 0 rule errors; 1 alerts sent; 1 held by alert-sink (3s) |
| Observability | SLOs computable from the stored data | ✅ PASS | orchestrator availability 98.28%; scans without system error 80.00%; LLM calls succeeding 100.00% (5s) |
| Observability | Heartbeat probes (liveness and readiness, 18 monitors) | ✅ PASS | 18/18 monitors up (latest result each) (1s) |
| Observability | Host metrics (Metricbeat): data disk and memory headroom | ✅ PASS | data disk 30% used, memory 40% used (alerts at 85 % / 90 %) (2s) |
| Observability | Slack notifications from alert-sink | ✅ PASS | Slack on; 1 messages delivered, 0 failed since alert-sink started (1s) |
| Observability | Telemetry hygiene audit (no secrets, code or personal data stored) | ✅ PASS | logs: 1191 lines · traces: 712 spans · metric labels: 29 names · PASS: no secrets, source code or personal data found (17s) |
| Quality | Unit tests | ✅ PASS | all passed (133 tests) (11s) |
