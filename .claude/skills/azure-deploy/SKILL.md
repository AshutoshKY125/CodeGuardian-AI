---
name: azure-deploy
description: Use when provisioning Azure resources for CodeGuardian (Phase 1), building images to ACR, or deploying/updating services on Azure Container Apps (Phase 12), including managed identity, Key Vault secrets, ingress and scaling.
---

# Deploy to Azure

All infrastructure is scripted in `infra/` (az CLI script or Bicep) so it can be repeated in a fresh resource group. Do not click-ops anything you cannot reproduce.

## Resources (Phase 1)
Resource group, ACR (Basic), Log Analytics, Container Apps env `cae-codeguardian`, Azure OpenAI with deployments **`chat`** and **`embed`**, AI Search (Basic+), Cosmos DB (NoSQL), Storage, Key Vault, and the user-assigned identity `id-codeguard`.

Roles for the identity: Cognitive Services OpenAI User · Search Index Data Contributor · Cosmos DB Built-in Data Contributor · Storage Blob Data Contributor · Key Vault Secrets User · AcrPull.

## Build
```bash
TAG=$(git rev-parse --short HEAD)
# build context = repo root so the image can COPY common/
az acr build -r $ACR -t orchestrator:$TAG -f services/orchestrator/Dockerfile .
```
Build one image per service and per MCP server. The `analysis-mcp` image must contain semgrep, bandit, pip-audit and gitleaks. Images run as non-root and contain no secrets.

## Deploy
- **orchestrator**: `--ingress external`, `--target-port 8000`, `--min-replicas 1 --max-replicas 5`.
- **All agents and MCP servers**: `--ingress internal`.
- Every app gets `--user-assigned $IDENTITY_ID --registry-identity $IDENTITY_ID`.
- Secrets are Key Vault references and are exposed as `secretref:` (`webhook-secret`, `github-private-key`). Never pass a literal secret in `--env-vars`.
- Env vars follow Appendix B: `AOAI_ENDPOINT, CHAT_DEPLOYMENT=chat, EMBED_DEPLOYMENT=embed, SEARCH_ENDPOINT, SEARCH_INDEX, COSMOS_ENDPOINT, COSMOS_DB, BLOB_ACCOUNT_URL, REPORT_CONTAINER, *_MCP_URL, *_A2A_URL, MAX_FILES, MAX_TOKENS_PER_FILE, SCAN_TIMEOUT_SECONDS`.
- Use `az containerapp update --image ...:$TAG` for rollouts.

## After deploy
1. `curl https://<orchestrator-fqdn>/health`
2. Point the GitHub App webhook to `https://<orchestrator-fqdn>/webhooks/github`.
3. Open a test PR and confirm the check and review appear, and that logs show up in Log Analytics.
4. Set an Azure budget alert on the RG. Stop or scale apps to zero after the demo.

## Troubleshooting
| Symptom | Fix |
|---|---|
| Image pull fails | AcrPull missing, or `--registry-identity` not set |
| AOAI 404 | Use the deployment name (`chat`), not the model name |
| AOAI 429 | Raise capacity, lower fan-out, add backoff |
| A2A call fails | Internal FQDN, ingress setting, token audience |
| Webhook 401 | Secret mismatch between GitHub and KV, or the body was not hashed raw |

Always confirm with the user before creating billable resources or deleting a resource group.
