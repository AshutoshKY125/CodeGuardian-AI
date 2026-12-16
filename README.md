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

### Monitoring (Phase 13+)

`docker compose up -d` also starts the monitoring stack:
- Every service exports OpenTelemetry traces and metrics to an OTel Collector, which sends traces to Tempo and metrics to Prometheus.
- Every container writes one JSON log line per event (`trace_id` and `scan_id` on each), and Grafana Alloy ships the lines to Loki.

| What | URL |
|---|---|
| Grafana | http://localhost:3001: user `admin`, password `GRAFANA_ADMIN_PASSWORD` in `.env`. Explore → Tempo → TraceQL `{ name = "scan.run" }` |
| Prometheus | http://localhost:9090: for example `sum by (mode,status) (increase(cg_scans_total[1h]))` |
| Logs | Grafana → Explore → Loki: `{container=~".+"} \| scan_id="scan-..."` for one scan; **Open trace** on any line |
| Errors and health | Each service has `/health` (liveness) and `/ready` (dependencies, error codes only). Prometheus `probe_success == 0` lists anything down. Error codes are explained in [monitoring/error_catalogue.md](monitoring/error_catalogue.md) |
| Query pack | [monitoring/queries/queries.yaml](monitoring/queries/queries.yaml); run `python monitoring/queries/check_queries.py` to check it |

Configuration lives in [monitoring/](monitoring/). The guides are in [study/v11_monitoring](study/v11_monitoring/).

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
