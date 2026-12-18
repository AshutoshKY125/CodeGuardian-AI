# CodeGuardian AI: Learn-by-Building Study Path

You learn each skill **when the project needs it**. Every phase of [PLAN.md](../PLAN.md) has one study guide per skill it uses. Each guide goes from beginner to the level used in this kind of end-to-end production system, and finishes by applying the skill to CodeGuardian.

## How to use this

For each phase:

1. **Read the phase's guides in order** (skill 1 → skill N). Do the Level 1–3 examples in a scratch folder. Don't copy them into the repo.
2. **Do the exercises.** Try them before opening the `<details>` solutions.
3. **Build the phase** using each guide's *Level 4 · Applying it in CodeGuardian* section, PLAN.md and the project skills in `.claude/skills/`.
4. **Pass the phase checkpoint** in PLAN.md before moving on.
5. **Take the self-check quiz.** If you miss more than 3, reread the levels you missed.
6. Tick the box below.

Every guide has the same shape: *why it exists → Level 1 foundations → Level 2 working knowledge → Level 3 production depth → Level 4 applying it in CodeGuardian → exercises → troubleshooting → quiz → interview questions → glossary → official reading*.

**Before Phase 1:** read **[00 · Resources setup](00_resources_setup.md)**. It covers what to create in Azure and GitHub, and exactly where each endpoint, key and connection string goes (`.env` only).

> Fast-moving libraries (MCP, A2A, LangChain/LangGraph, Microsoft Agent Framework, Azure AI Foundry) change often. Snippets marked *version-sensitive* must be checked against the version you install (`pip show <package>`) and the official docs.

---

## Stage 1: Foundation

### Phase 1: Azure foundation
- [ ] [Skill 1 · Azure fundamentals and Azure CLI](phase01_azure_foundation/phase1_skill1_azure_fundamentals_and_cli.md)
- [ ] [Skill 2 · Azure OpenAI](phase01_azure_foundation/phase1_skill2_azure_openai.md)
- [ ] [Skill 3 · Identity, RBAC and Key Vault](phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md)
- [ ] [Skill 4 · Azure data and platform services](phase01_azure_foundation/phase1_skill4_azure_data_and_platform_services.md)
- [ ] Checkpoint: `python infra/smoke_test.py` answers

### Phase 2: Project skeleton *(already built: study it against the real code)*
- [ ] [Skill 1 · Python project setup](phase02_project_skeleton/phase2_skill1_python_project_setup.md)
- [ ] [Skill 2 · Pydantic](phase02_project_skeleton/phase2_skill2_pydantic.md)
- [ ] [Skill 3 · Testing with pytest](phase02_project_skeleton/phase2_skill3_pytest.md)
- [ ] [Skill 4 · Code quality, Git and pre-commit](phase02_project_skeleton/phase2_skill4_code_quality_git_precommit.md)
- [ ] Checkpoint: `pytest` green, `ruff check .` clean

## Stage 2: Tools and knowledge

### Phase 3: MCP servers
- [ ] [Skill 1 · Model Context Protocol](phase03_mcp_servers/phase3_skill1_model_context_protocol.md)
- [ ] [Skill 2 · Static analysis tools (SAST)](phase03_mcp_servers/phase3_skill2_static_analysis_tools.md)
- [ ] [Skill 3 · Secure tool design](phase03_mcp_servers/phase3_skill3_secure_tool_design.md)
- [ ] [Skill 4 · GitHub REST API](phase03_mcp_servers/phase3_skill4_github_rest_api.md)
- [ ] Checkpoint: MCP Inspector lists, reads and runs tools; `run_bandit` returns valid Finding JSON

### Phase 4: RAG knowledge base
- [ ] [Skill 1 · Embeddings and vector search](phase04_rag/phase4_skill1_embeddings_and_vector_search.md)
- [ ] [Skill 2 · Chunking and ingestion](phase04_rag/phase4_skill2_chunking_and_ingestion.md)
- [ ] [Skill 3 · Azure AI Search](phase04_rag/phase4_skill3_azure_ai_search.md)
- [ ] [Skill 4 · Retrieval evaluation and LangChain tools](phase04_rag/phase4_skill4_retrieval_evaluation_and_langchain_tools.md)
- [ ] Checkpoint: at least 9 of 10 test queries return the right source

## Stage 3: Single agent to multi-agent

### Phase 5: Scanner agent
- [ ] [Skill 1 · LLMs and prompt engineering](phase05_scanner_agent/phase5_skill1_llm_and_prompt_engineering.md)
- [ ] [Skill 2 · LangChain](phase05_scanner_agent/phase5_skill2_langchain.md)
- [ ] [Skill 3 · Agent design and planning loops](phase05_scanner_agent/phase5_skill3_agent_design_and_planning_loops.md)
- [ ] Checkpoint: baseline recall and false-positive count recorded

### Phase 6: Validation agents and reports
- [ ] [Skill 1 · Code validation and false-positive reduction](phase06_validation_agents/phase6_skill1_code_validation_and_false_positives.md)
- [ ] [Skill 2 · Report generation](phase06_validation_agents/phase6_skill2_report_generation.md)
- [ ] [Skill 3 · Report validation and guardrails](phase06_validation_agents/phase6_skill3_report_validation_and_guardrails.md)
- [ ] Checkpoint: false positives drop; a corrupted report is caught

### Phase 7: Memory
- [ ] [Skill 1 · Agent memory design](phase07_memory/phase7_skill1_agent_memory_design.md)
- [ ] [Skill 2 · Azure Cosmos DB](phase07_memory/phase7_skill2_azure_cosmos_db.md)
- [ ] [Skill 3 · FastAPI](phase07_memory/phase7_skill3_fastapi.md)
- [ ] Checkpoint: a second scan tags findings `existing`; false positives are suppressed

## Stage 4: Orchestration and A2A

### Phase 8: LangGraph orchestration
- [ ] [Skill 1 · LangGraph fundamentals](phase08_langgraph/phase8_skill1_langgraph_fundamentals.md)
- [ ] [Skill 2 · LangGraph advanced (checkpoints, HITL, fan-out)](phase08_langgraph/phase8_skill2_langgraph_advanced.md)
- [ ] [Skill 3 · Async Python](phase08_langgraph/phase8_skill3_async_python.md)
- [ ] Checkpoint: a full scan runs from one API call; a broken report loops once, then fails closed

### Phase 9: Agents as A2A services
- [ ] [Skill 1 · Docker and Docker Compose](phase09_a2a_services/phase9_skill1_docker_and_compose.md)
- [ ] [Skill 2 · A2A protocol](phase09_a2a_services/phase9_skill2_a2a_protocol.md)
- [ ] [Skill 3 · Service auth and distributed tracing](phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md)
- [ ] Checkpoint: every hop is A2A with one correlation id; a stopped agent leads to fail closed

## Stage 5: PR gate and Microsoft platform

### Phase 10: PR gate
- [ ] [Skill 1 · Webhooks and HMAC](phase10_pr_gate/phase10_skill1_webhooks_and_hmac.md)
- [ ] [Skill 2 · GitHub Apps, Checks and Reviews](phase10_pr_gate/phase10_skill2_github_apps_checks_reviews.md)
- [ ] [Skill 3 · Policy-as-code and human-in-the-loop](phase10_pr_gate/phase10_skill3_policy_as_code_and_hitl.md)
- [ ] Checkpoint: the SQL-injection PR is blocked; the docs-only PR is approved

### Phase 11: Microsoft agent platform
- [ ] [Skill 1 · Azure AI Foundry Agent Service](phase11_microsoft_agent_platform/phase11_skill1_foundry_agent_service.md)
- [ ] [Skill 2 · Microsoft Agent Framework](phase11_microsoft_agent_platform/phase11_skill2_microsoft_agent_framework.md)
- [ ] Checkpoint: the orchestrator uses the Foundry agent; the LangGraph vs MAF comparison is written

## Stage 6: Deploy, harden, present

### Phase 12: Containerise and deploy
- [ ] [Skill 1 · Production Dockerfiles](phase12_deploy/phase12_skill1_production_dockerfiles.md)
- [ ] [Skill 2 · Azure Container Registry](phase12_deploy/phase12_skill2_azure_container_registry.md)
- [ ] [Skill 3 · Azure Container Apps](phase12_deploy/phase12_skill3_azure_container_apps.md)
- [ ] [Skill 4 · Infrastructure as Code (Bicep) and CI/CD](phase12_deploy/phase12_skill4_iac_bicep_and_cicd.md)
- [ ] Checkpoint: a real PR triggers the deployed system

### v1.1 monitoring track (Prometheus + Grafana; replaces Azure Monitor)
- [ ] [Phase 13 · Telemetry with OpenTelemetry, Prometheus, Tempo and Grafana](v11_monitoring/phase13_skill1_otel_prometheus_tempo_grafana.md)
- [ ] [Phase 14 · Structured logging with Loki and Grafana Alloy](v11_monitoring/phase14_skill1_structured_logging_loki.md)
- [ ] [Phase 15 · Error tracking, retries and health probes](v11_monitoring/phase15_skill1_error_tracking.md)
- [ ] [Phase 16 · Grafana dashboards as code](v11_monitoring/phase16_skill1_grafana_dashboards.md)
- [ ] [Phase 17 · Alerts, SLOs and incident response](v11_monitoring/phase17_skill1_alerts_slos_incidents.md)
- [ ] [Phase 18 · Hardening: token budgets, prompt-injection events, telemetry audit, evaluation](v11_monitoring/phase18_skill1_hardening_cost_evaluation.md)
- [ ] [Phase 19 · Host monitoring (1860), Slack alerts and deploying to a VM](v11_monitoring/phase19_skill1_host_monitoring_slack_deployment.md)

### v1.2 ELK stack (replaces Prometheus, Tempo, Loki, Alloy and Grafana)
The Phase 13–17 guides still teach the concepts (instrumentation, log schema, errors, dashboards, alerts, SLOs); their Grafana-stack configuration is kept at git tag `v1.1-grafana-stack`. Phase 20 maps every piece to ELK.
- [ ] [Phase 20 · The ELK stack: Elasticsearch, Logstash, Kibana, Beats, APM and ElastAlert2](v11_monitoring/phase20_skill1_elk_stack.md)

### Phase 13: Observability, evaluation, security
- [ ] [Skill 1 · Observability with OpenTelemetry](phase13_observability_eval_security/phase13_skill1_observability_opentelemetry.md)
- [ ] [Skill 2 · LLM and agent evaluation](phase13_observability_eval_security/phase13_skill2_llm_evaluation.md)
- [ ] [Skill 3 · AI security and cost control](phase13_observability_eval_security/phase13_skill3_ai_security_and_cost.md)
- [ ] Checkpoint: success criteria met, or the gaps are listed

### Phase 14: Demo and handover
- [ ] [Skill 1 · Documentation and demo](phase14_demo/phase14_skill1_documentation_and_demo.md)
- [ ] Checkpoint: submission checklist complete

---

## Where secrets and settings live (quick reminder)

| What | Where |
|---|---|
| Your local endpoints, optional keys and tokens | `.env` (copied from `.env.example`; gitignored) |
| How code reads them | `common/config.py` (`get_settings()`) |
| How Azure clients pick key vs Entra ID | `common/azure_clients.py` |
| Endpoints from the provisioning script | `infra/.deploy.env` (gitignored, no secrets) |
| Secrets in Azure | Key Vault → Container Apps `secretref:` |
| GitHub App private key locally | a `.pem` **outside** the repository, path in `GITHUB_PRIVATE_KEY_PATH` |
