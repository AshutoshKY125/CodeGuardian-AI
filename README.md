# CodeGuardian AI

Agentic code review, vulnerability scanning and **pull-request security gate** on Microsoft Azure.
Static analysers find the evidence, LLM agents explain and validate it, and **deterministic code decides** whether a PR may merge. On any error, the gate fails closed.

<p align="center"><img src="docs/architecture.png" alt="Architecture" width="560"></p>

## What it does

- **Full scan:** scans a repository and produces an HTML / PDF / JSON report of vulnerabilities, bugs, errors and code smells, with severity, CWE/OWASP references, evidence and fixes.
- **PR gate:** a GitHub webhook scans each PR's changed files. The **`CodeGuardian AI`** check run plus a review approves the PR or blocks it. A reviewer can override a block, and the override is recorded.

| Measured on `evaluation/seeded_repo` (12 seeded defects) | Result | Target |
|---|---|---|
| Recall (all / vulnerabilities) | **0.92 / 1.00** | ≥ 0.80 / ≥ 0.90 |
| Precision | **0.85** | ≥ 0.80 |
| Severity accuracy | **1.00** | |
| Report validity (paths, lines and evidence exist) | **100%** | 100% |
| PR with SQL injection | **BLOCK**, then override → approve | block |
| Prompt-injection comment in repo | no effect | no effect |

## Architecture

| Component | Role | Tech |
|---|---|---|
| `services/orchestrator` | API + GitHub webhook; LangGraph workflow with retries, time budget, fail-closed routing and a human-review interrupt | FastAPI, LangGraph |
| `services/scanner_agent` | Static analysis + LLM review of the riskiest files (RAG-grounded) | LangChain, Azure OpenAI |
| `services/validator_agent` | Confirms or rejects each finding against the code; bounded severity changes | LLM judge + code rules |
| `services/report_agent` | Explains findings (LLM writes text only), builds the 9-section report, uploads it to Blob Storage | Jinja2 |
| `services/report_validator_agent` | Mechanical checks in Python + judgement on Foundry Agent Service (or a local model) | azure-ai-projects |
| `services/pr_gate_agent` | Deterministic policy; publishes the check run, review and comment | GitHub App |
| `services/maf_track` | The same gate on Microsoft Agent Framework (sequential + concurrent) | agent-framework |
| `mcp_servers/*` | `repo-mcp` (sandboxed clone/read), `analysis-mcp` (Semgrep, Bandit, pip-audit, Gitleaks, Ruff), `github-mcp` | MCP (streamable HTTP) |
| `rag/` | OWASP/CWE knowledge base, hybrid search | Azure AI Search |
| `common/` | `Finding` schema, config, Azure clients, A2A server/client, memory store, telemetry | Pydantic |

Agents call each other over **A2A** (agent cards, bearer auth, `scan_id` correlation) and reach tools only through **MCP**. Memory is kept in **Cosmos DB**: new/existing/fixed tracking and reviewer suppressions.

## Quick start (local)

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements-dev.txt
```
```powershell
Copy-Item .env.example .env   # fill it in: study/00_resources_setup.md says where each value comes from
```
```powershell
pytest; ruff check .
```
```powershell
python -m rag.search_index; python -m rag.ingest        # create the indexes and load the knowledge base
```
```powershell
docker compose up --build                                # every service; API at http://localhost:8080/docs
```

Without Docker, start the services with `uvicorn` / `python -m` (see `docker-compose.yml` for the ports). Set `AGENT_TRANSPORT=local` to run all agents in one process.

## Access: URLs, ports and logins

Passwords are only in `.env` (never committed). Locally every port is bound to `127.0.0.1`.

**Cloud (Azure VM `vm-cg-ashu`, East US)**

| What | URL | Login |
|---|---|---|
| Web app | https://codeguardian-ashu.eastus.cloudapp.azure.com/ui/ | `UI_USER` (first `FEEDBACK_REVIEWERS`) / `VM_UI_PASSWORD` |
| Presentation and demo guide | https://codeguardian-ashu.eastus.cloudapp.azure.com/ui/presentation.html | same |
| API docs (Swagger) | https://codeguardian-ashu.eastus.cloudapp.azure.com/docs | same |
| Health | https://codeguardian-ashu.eastus.cloudapp.azure.com/health | none |
| GitHub App webhook | https://codeguardian-ashu.eastus.cloudapp.azure.com/webhooks/github | HMAC signature (`GITHUB_WEBHOOK_SECRET`) |
| Kibana | https://codeguardian-ashu.eastus.cloudapp.azure.com:8443/ | `elastic` / `ELASTIC_PASSWORD`, or read-only `viewer` / `KIBANA_VIEWER_PASSWORD` |
| Slack alerts | channel `#codeguardian-alerts` (workspace *CodeGuardian AI*) | Slack account |

Only 80/443 (Caddy, Let's Encrypt), 8443 (Kibana) and SSH from the admin IP are open. Everything else on the VM is reachable through an SSH tunnel, for example `ssh -i ~/.ssh/cg_ashu_vm -L 5601:127.0.0.1:5601 -L 9200:127.0.0.1:9200 azureuser@codeguardian-ashu.eastus.cloudapp.azure.com`.

**Local (Docker Compose)**

| Port | Service | Useful URLs |
|---|---|---|
| 8080 | orchestrator (`ORCHESTRATOR_HOST_PORT`) | http://localhost:8080/ui/ (app) · http://localhost:8080/ui/presentation.html · http://localhost:8080/docs · `/health` · `/ready` |
| 8201 | scanner-agent (A2A) | http://localhost:8201/.well-known/agent-card.json · `/health` · `/ready` |
| 8202 | validator-agent (A2A) | same paths |
| 8203 | report-agent (A2A) | same paths |
| 8204 | report-validator-agent (A2A) | same paths |
| 8205 | pr-gate-agent (A2A) | same paths |
| 8101 | repo-mcp | http://localhost:8101/mcp (MCP streamable HTTP; try with `npx @modelcontextprotocol/inspector`) |
| 8102 | analysis-mcp | http://localhost:8102/mcp |
| 8103 | github-mcp | http://localhost:8103/mcp |
| 5601 | Kibana | http://localhost:5601 (`elastic` or `viewer`) → Dashboards → *CodeGuardian · 1–7*, Observability → APM, Discover |
| 9200 | Elasticsearch | http://localhost:9200 (basic auth `elastic`); `/_cat/indices?v`, `/_license` |
| 4318 | OTel Collector (OTLP/HTTP) | for services run outside Docker |
| 9096 | alert-sink | http://localhost:9096/alerts (received alerts) · http://localhost:9096/status (Slack on/off, sent, failed) |

Internal only (no host port): Logstash 5044 (Beats in), APM Server 8200 (OTLP from the collector), Filebeat, Metricbeat, Heartbeat, ElastAlert2.

**Other links**

| What | Where |
|---|---|
| GitHub App settings | https://github.com/settings/apps → *CodeGuardian AI* |
| Sandbox repository (demo PRs) | https://github.com/AshutoshKY125/codeguardian-sandbox/pulls |
| Slack app (webhook) | https://api.slack.com/apps → *CodeGuardian Alerts* → Incoming Webhooks |
| Azure resources | Azure portal → resource group `Azure` (list: [docs/azure_resources.md](docs/azure_resources.md)) |

### Monitoring and observability (v1.2: ELK stack)

`docker compose up -d` also starts the ELK stack (Elastic 8.19, free Basic licence). The v1.1 Grafana stack (Prometheus, Tempo, Loki, Alloy, Grafana) is kept at git tag `v1.1-grafana-stack`.
- Every service exports OpenTelemetry traces and metrics to an OTel Collector, which sends them to the Elastic **APM Server**, which writes them to Elasticsearch.
- Every container writes one JSON log line per event (`trace_id` and `scan_id` on each). **Filebeat** ships the lines to **Logstash**, which parses them, maps them to ECS (`service.name`, `log.level`, `trace.id`, ...), masks secrets and adds `cg.cost_usd`, and indexes them into the `logs-codeguardian-default` data stream (30-day retention).
- **Metricbeat** collects host and container metrics, **Heartbeat** probes `/health` and `/ready` of all 9 services, **ElastAlert2** runs the alert rules, and **Kibana** shows it all.

| What | URL |
|---|---|
| Kibana | http://localhost:5601: user `elastic` (`ELASTIC_PASSWORD` in `.env`) or read-only `viewer` (`KIBANA_VIEWER_PASSWORD`). Discover, APM → Traces, Dashboards |
| Elasticsearch | http://localhost:9200 (basic auth `elastic`) |
| Logs | Kibana → Dashboards → **5 Errors and Logs** → *All logs*, KQL `cg.scan_id : "scan-..."` for one scan; copy `trace.id` into APM |
| Errors and health | Each service has `/health` (liveness) and `/ready` (dependencies, error codes only). **1 Platform Health** shows Heartbeat results. Error codes: [monitoring/error_catalogue.md](monitoring/error_catalogue.md) |
| Dashboards | Kibana → Dashboards → **CodeGuardian · 1–7**: Platform Health, Agent Performance, LLM Usage and Cost, PR Gate and Quality, Errors and Logs, SLOs and Alerts, Host. Generated by `monitoring/elk/kibana/build_dashboards.py` (checked by `check_dashboards.py`); screenshots in [docs/dashboards/kibana](docs/dashboards/kibana/) |
| Alerts | 16 ElastAlert2 rules (15 alerts, generated by `monitoring/elk/elastalert/build_rules.py`) post to the local `alert-sink` (http://localhost:9096/alerts), which forwards to Slack when `SLACK_WEBHOOK_URL` is set. What to do when one fires: [monitoring/runbook.md](monitoring/runbook.md) |
| Hardening (Phase 18) | Per-scan token budget `MAX_TOKENS_PER_SCAN` (all agents; `BUDGET_EXCEEDED` fails closed). Prompt-injection attempts in scanned code are logged as `security.prompt_injection` and alerted, never obeyed. Telemetry audit over what Elasticsearch stored: `python monitoring/hygiene_audit.py`. Results: [evaluation/EVALUATION.md](evaluation/EVALUATION.md) |
| Cloud deployment | **https://codeguardian-ashu.eastus.cloudapp.azure.com** (Azure VM `vm-cg-ashu`, HTTPS, login required; Kibana on `:8443`). Deploy or update: `bash deploy/vm/deploy_vm.sh`; see [deploy/vm/README.md](deploy/vm/README.md) |
| End-to-end check | `python -m evaluation.e2e_check` checks every feature against the live stack (36/36 on the VM and 35/35 locally on 18 Dec, Slack included) and writes `docs/e2e_report.md` plus the proof table in the presentation (`--no-github` skips PR writes, `--only <text>` re-runs some checks). Fault drill: `python monitoring/drills/run_drill.py [1-4]` |
| Azure billing | Every Azure resource, SKU and billing meter, plus measured token use: [docs/azure_resources.md](docs/azure_resources.md). The ELK stack runs in containers and adds nothing to the Azure bill beyond the VM |
| Slack | put an Incoming Webhook URL in `SLACK_WEBHOOK_URL` (`.env`) and alert-sink posts every alert to the channel; `SLACK_MIN_SEVERITY` filters, `curl localhost:9096/status` shows delivery counts |
| Query pack | 13 ES\|QL queries in [monitoring/elk/queries/queries.yaml](monitoring/elk/queries/queries.yaml); run `python monitoring/elk/queries/check_queries.py` |

Configuration lives in [monitoring/](monitoring/). The guides are in [study/v11_monitoring](study/v11_monitoring/) (Phase 20 is the ELK stack).

### Daily start (the shared subscription deletes our Azure resources every night)

Run this once each day after `az login`. It is idempotent and takes about 10–15 minutes. It recreates the AI Services and model deployments, AI Search, Cosmos DB, Storage and Key Vault. It writes their endpoints and keys into `.env` without printing them, rebuilds the knowledge index, and checks every dependency.

```powershell
& "C:\Program Files\Git\bin\bash.exe" infra/bootstrap_daily.sh
```
```powershell
docker compose up -d --force-recreate
```

`python infra/smoke_daily.py` re-checks chat, embeddings, Search, Cosmos and Blob at any time.

The wipe deletes Cosmos memory (false-positive feedback and run history) and stored reports. It does not touch the GitHub App, the sandbox repo or local Docker images.

## Deploy to Azure

1. Create the resources yourself ([study/00_resources_setup.md](study/00_resources_setup.md)) or with `bash infra/provision.sh`.
2. Fill in `infra/.deploy.env` (template: `infra/deploy.env.example`). Put the Key Vault secrets `webhook-secret`, `github-private-key` and `a2a-shared-token` in Key Vault.
3. Run `bash infra/deploy.sh`. It builds the images with ACR Tasks and deploys to Container Apps: internal ingress everywhere except the orchestrator, managed identity, Key Vault secret references, and an Azure Files workspace.
4. Point the GitHub App webhook at `https://<orchestrator-fqdn>/webhooks/github`, then require the **`CodeGuardian AI`** status check in branch protection.
5. Optionally, run `bash infra/budget.sh` for a cost alert, and `python -m services.report_validator_agent.foundry --create` to host the report-validator agent on Foundry.

CI (`.github/workflows/ci.yml`) runs lint, tests and Gitleaks. `deploy.yml` deploys through OIDC.

## Configuration

Every setting lives in `.env` (local only; it is gitignored), read by `common/config.py`. Each `*_KEY` / `*_CONNECTION_STRING` is optional: leave it blank to use Entra ID (`az login` locally, managed identity in Azure). See `.env.example`.

## Web UI and demo

Start the stack (`docker compose up -d`) and open **http://localhost:8080**. From there you can:

- run a full scan and watch each step
- read the findings and open the report
- mark false positives
- run the PR gate on open pull requests
- override a block as a reviewer
- browse the history of runs

The presentation and demo script is at **http://localhost:8080/ui/presentation.html** (source: `services/orchestrator/ui/presentation.html`).

## Docs

- [SUMMARY.md](SUMMARY.md): requirements digest
- [PLAN.md](PLAN.md): phases and checkpoints
- [PROGRESS.md](PROGRESS.md): status, test evidence, open items
- [docs/design_note.md](docs/design_note.md): decisions, trade-offs, LangGraph vs MAF
- [study/](study/README.md): one study guide per skill per phase
- [CLAUDE.md](CLAUDE.md): project rules for contributors and AI assistants
