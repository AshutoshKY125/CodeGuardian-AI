# Azure resources used by CodeGuardian AI (billing cross-check)

Read live with `az` on **17 Dec 2026** (updated after the VM deployment): subscription *Azure subscription 1*, resource group **`Azure`**, region **East US**. This account has *Contributor* on the resource group only, so it cannot read Cost Management. Use this list to filter the bill by resource name.

**How to check the bill:** Azure portal → Cost Management → Cost analysis → scope *resource group `Azure`* → group by **Resource** → filter by the names below. Everything CodeGuardian creates has `ashu` or `cgashu` in its name.

## 1. In use every day (recreated each morning by `infra/bootstrap_daily.sh`)

The tenant's clean-up deletes these overnight. The bootstrap recreates them with the same names, so one name can appear as several resource instances on the bill.

| # | Resource name | Type | SKU / plan | Billing meters (what you pay for) | Used by |
|---|---|---|---|---|---|
| 1 | `foundry-ashu` | Azure AI Services (Foundry), `Microsoft.CognitiveServices/accounts`, kind AIServices | S0 | pay per token, see the deployments below; the account itself has no fixed fee | all LLM calls and embeddings |
| 1a | ↳ deployment `gpt-4.1` | model gpt-4.1 (2025-04-14) | **Global Standard**, rate limit 1,100 K tokens/min | input tokens and output tokens (Azure OpenAI meters "gpt 4.1 … Global … Input/Output Tokens") | scanner, validator, report, report validator |
| 1b | ↳ deployment `text-embedding-3-small` | model text-embedding-3-small (v1) | **Global Standard**, rate limit 50 K tokens/min | embedding tokens | RAG ingest and retrieval |
| 1c | ↳ `foundry-ashu/Azure-proj` | Foundry project | — | no separate charge | Foundry portal and project |
| 2 | `srch-codeguard-ashu` | Azure AI Search | **Basic**, 1 replica × 1 partition | **fixed hourly charge per search unit, billed even when idle.** Likely the largest fixed cost | RAG index `security-knowledge` (11 docs) |
| 3 | `cosmos-ashu` | Azure Cosmos DB for NoSQL | **Serverless**, Session consistency, periodic backup, 1 region | request units consumed + storage (GB) | database `codeguardian`, containers `findings`, `feedback`, `runs` (memory, suppressions, run history) |
| 4 | `stcodeguardashu` | Storage account | StorageV2, **Standard LRS**, Hot | capacity (GB), operations, egress | Blob container `reports` (JSON/HTML/PDF reports); on demo day also file share `cgwork` |

**Approximate list prices** (check the Azure pricing pages for your region and agreement):
- gpt-4.1 Global: about USD 2 per 1M input and USD 8 per 1M output tokens.
- text-embedding-3-small: about USD 0.02 per 1M tokens.
- AI Search Basic: about USD 0.10 per hour, roughly USD 74 a month if kept all month.
- Cosmos serverless: about USD 0.25 per million RU plus storage.
- Blob Hot LRS: cents per GB.

### Measured usage (our own telemetry, for comparison with the AI Services line)

From the monitoring stack (`cg_llm_tokens` in Prometheus until 18 Dec; now `cg.tokens_in/out` in Elasticsearch, ES|QL query `q6_tokens_per_day`):

| Measure | Value |
|---|---|
| gpt-4.1 prompt (input) tokens | 306,507 |
| gpt-4.1 completion (output) tokens | 75,907 |
| Estimated gpt-4.1 cost at list price | about USD 1.22 |
| Scans run | 44 (full and PR, including drills) |
| RAG retrievals (each = 1 embedding call + 1 search query) | 204 |

Not covered by these numbers: model usage on 14–15 Dec (before monitoring), embedding tokens for the daily re-ingest (11 small documents), and the smoke test's 1 chat + 1 embedding call each morning.

## 1b. Deployment VM (created 17 Dec 2026, `deploy/vm/`)

Runs the whole system (9 services + the ELK monitoring stack) at **https://codeguardian-ashu.eastus.cloudapp.azure.com**. It uses the same AI, Search, Cosmos and Storage resources as section 1.

| Resource name | Type | SKU | Billing |
|---|---|---|---|
| `vm-cg-ashu` | Virtual machine, Ubuntu 24.04 | **Standard_D4s_v4** (4 vCPU, 16 GB) | **per hour while running** (Linux pay-as-you-go, about USD 0.19/h ≈ USD 140/month if never stopped). `az vm deallocate -g Azure -n vm-cg-ashu` stops compute billing |
| `vm-cg-ashu-osdisk` | Managed disk | Premium SSD LRS, 64 GB (P6) | monthly per disk tier, billed even when the VM is deallocated |
| `vm-cg-ashu-ip` | Public IP, Standard, static, DNS name `codeguardian-ashu` | Standard | per hour |
| `vm-cg-ashuVMNic` | Network interface | — | free |
| `vm-cg-ashuVNET` | Virtual network | — | free (data transfer billed per GB out) |
| `vm-cg-ashu-nsg` | Network security group: 22 from the admin IP only; 80, 443, 8443 public | — | free |

East US had no quota for the DSv5 family, so DSv4 is used. All six resources contain `cg-ashu`.

## 2. Optional, created only when switched on

| Resource name | Type | When | Billing |
|---|---|---|---|
| `kv-cgashu-MMDD` (for example `kv-cgashu-1217`) | Key Vault, Standard | `WITH_KV=1 bash infra/bootstrap_daily.sh` (demo day) | per 10,000 operations (cents) |
| Budget `codeguardian-daily` | Consumption budget on the resource group (80 % / 100 % e-mail) | `BUDGET_EMAIL=… bash infra/bootstrap_daily.sh` | free |

## 3. Demo-day deployment (Phase 12, `infra/provision_shared.sh` + `infra/deploy.sh`)

Not present today. They were created for the Phase 12 deployment and deleted by the clean-up. When deployed:

| Resource name | Type | Billing |
|---|---|---|
| `acrcgashu` | Azure Container Registry, Basic | daily fixed fee + storage |
| `cae-cgashu` | Container Apps environment (Consumption) | no fixed fee on the consumption plan |
| `cgashu-orchestrator`, `cgashu-scanner-agent`, `cgashu-validator-agent`, `cgashu-report-agent`, `cgashu-report-validator-agent`, `cgashu-pr-gate-agent`, `cgashu-repo-mcp`, `cgashu-analysis-mcp`, `cgashu-github-mcp` | 9 Container Apps | vCPU-seconds and GiB-seconds while running, plus requests (monthly free grant first); the orchestrator keeps 1 replica (min 1), the others scale to 0 |
| `law-cgashu` | Log Analytics workspace (required by the environment) | ingestion per GB |
| `appi-cgashu` | Application Insights (v1.0 design; v1.1 used Grafana, v1.2 uses ELK instead) | ingestion via the workspace |
| `id-cgashu` | user-assigned managed identity | free |
| `kv-cgashu…` | Key Vault | operations |
| file share `cgwork` on `stcodeguardashu` | Azure Files (shared `/work` for repo-mcp and analysis-mcp) | capacity + transactions |

## 4. Not on Azure (no Azure bill)

| What | Where | Cost |
|---|---|---|
| Monitoring stack (v1.2): OpenTelemetry Collector, Elasticsearch, Logstash, Kibana, Filebeat, Metricbeat, Heartbeat, APM Server, ElastAlert2, alert-sink | Docker Desktop on the training VM | none (open source, local) |
| The 9 application containers (local mode) | Docker Desktop | none |
| GitHub App *CodeGuardian AI* and repository `AshutoshKY125/codeguardian-sandbox` | GitHub | free |
| Semgrep, Bandit, pip-audit, Gitleaks, Ruff | inside the analysis-mcp image | free (open source) |

## 5. In the same resource group but NOT ours (do not attribute to CodeGuardian)

19 resources belong to other projects or people:
- `aoai-codeguard-6fvq4`, `cae-codeguard-6fvq4`, `cosmos-codeguard-6fvq4`, `kv-codeguard-6fvq4`, `log-codeguard-6fvq4`, `srch-codeguard-6fvq4`, `id-codeguard`;
- `cosmos-maulic`, `maulicVM` (with its disk, NIC, IP and NSG);
- `vm-codeguardian` (with its disk, NIC, IP and NSG);
- `vnet-westus-1`.

**Note on similar names:** the `*-codeguard-6fvq4` set and `vm-codeguardian` (West US, D4as_v6, created 17 Dec 04:45 UTC, tag `app=codeguardian`) use the project's name, but this project did not create them. Ours always contain `ashu`. If `vm-codeguardian` belongs to your team, count it separately: it bills per hour while running.

Regenerate this list:
```bash
az resource list -g Azure --query "[?contains(name,'ashu')].{name:name,type:type,sku:sku.name}" -o table
az cognitiveservices account deployment list -g Azure -n foundry-ashu -o table
```
