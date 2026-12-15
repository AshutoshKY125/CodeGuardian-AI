# 00 · Resources Setup: What to Create and Where Every Key Goes

You create the cloud and GitHub resources yourself. This page tells you **what** to create, **when** (which phase first needs it), **which settings** to choose, and **exactly where** each endpoint, key or connection string goes in this repository.

> **The one rule.** Every value goes into **`.env`** in the project root and nowhere else. `.env` is gitignored, so it is never committed. Create it from the template:
>
> ```powershell
> Copy-Item .env.example .env
> ```
>
> The code reads `.env` through [`common/config.py`](../common/config.py). Azure SDK clients are built in one place, [`common/azure_clients.py`](../common/azure_clients.py). Each `*_KEY`, `*_CONNECTION_STRING` and `*_TOKEN` field is **optional**: leave it blank and the code signs in with your Azure CLI login (`az login`) through Microsoft Entra ID. Keys are a local-development shortcut. The deployed system never uses them (it uses managed identity and Key Vault, Phase 12).

---

## 0. Before you start

| Item | Why |
|---|---|
| Azure subscription where you can create resource groups and assign roles (Owner, or Contributor + User Access Administrator) | Creating resources **and** granting roles to yourself and the managed identity |
| `az login` done on this machine | Lets DefaultAzureCredential work with no keys |
| A GitHub account | Test repository, PAT and GitHub App |
| A budget alert (see §12) | Azure OpenAI, AI Search Basic and Container Apps cost money even when idle |

Pick these once and use them everywhere:

| Setting | Suggested value |
|---|---|
| Resource group | `rg-codeguardian-dev` |
| Region | one region that offers Azure OpenAI with your chosen models (for example `centralindia`, `eastus2`, `swedencentral`). Check in the portal under **Azure OpenAI → Model availability**. |
| Name suffix | a few random digits, for example `4821`, because many names must be globally unique |

> **Shortcut:** [`infra/provision.sh`](../infra/provision.sh) creates everything in §1–§8 in one go (Git Bash: `bash infra/provision.sh`) and writes the endpoints to `infra/.deploy.env`. You can create the resources by hand instead (recommended while learning: you see every setting). Either way, copy the values into `.env` as shown below.

---

## Quick map: resource → phase → `.env` keys

| # | Resource | First needed | `.env` keys you fill |
|---|---|---|---|
| 1 | Resource group | Phase 1 | none |
| 2 | Azure OpenAI + 2 deployments | Phase 1 | `AOAI_ENDPOINT`, `CHAT_DEPLOYMENT`, `EMBED_DEPLOYMENT`, `AOAI_API_VERSION`, *(opt)* `AOAI_API_KEY` |
| 3 | Azure AI Search | Phase 4 | `SEARCH_ENDPOINT`, `SEARCH_INDEX`, `SEARCH_MEMORY_INDEX`, *(opt)* `SEARCH_API_KEY` |
| 4 | Storage account + `reports` container | Phase 6 | `BLOB_ACCOUNT_URL`, `REPORT_CONTAINER`, *(opt)* `STORAGE_CONNECTION_STRING` |
| 5 | Cosmos DB for NoSQL + DB + 3 containers | Phase 7 | `COSMOS_ENDPOINT`, `COSMOS_DB`, *(opt)* `COSMOS_KEY` |
| 6 | Key Vault | Phase 1 (used from Phase 10) | `KEYVAULT_URL` |
| 7 | User-assigned managed identity | Phase 1 (used in Phase 12) | none (used in deploy commands as `IDENTITY_ID`) |
| 8 | Log Analytics + Container Apps environment + Container Registry | Phase 1 (used in Phase 12) | none (deploy-time names `ACR`, `CAE`) |
| 9 | GitHub test repo + fine-grained PAT | Phase 3 | `GITHUB_TOKEN` |
| 10 | GitHub App + webhook secret (+ smee.io channel) | Phase 10 | `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY_PATH`, `WEBHOOK_SECRET` |
| 11 | Azure AI Foundry project + agent | Phase 11 | `FOUNDRY_PROJECT_ENDPOINT`, `FOUNDRY_AGENT_ID` |
| 12 | Application Insights | Phase 13 (earlier is fine) | `APPLICATIONINSIGHTS_CONNECTION_STRING` |

The local URLs (`*_MCP_URL`, `*_A2A_URL`) are already filled in `.env.example` with fixed local ports. You only change them in Azure, where Container Apps sets them to internal addresses.

---

## 1. Resource group (Phase 1)

**Create:** Portal → Resource groups → Create → name `rg-codeguardian-dev`, your region.
**CLI:** `az group create -n rg-codeguardian-dev -l <region>`
**`.env`:** nothing.

---

## 2. Azure OpenAI (Phase 1, used from Phase 4 onwards)

**Create the resource:** Portal → *Azure OpenAI* → Create → resource group, region, name `aoai-codeguard<suffix>`, pricing tier **Standard S0**. Network: *All networks* while learning.

**Create two deployments.** Open the resource → *Go to Azure AI Foundry portal* → **Deployments → Deploy model**:

| Deployment name (exactly) | Model (pick what your region offers) | Type / capacity |
|---|---|---|
| `chat` | a current GPT chat model (for example `gpt-4.1` or `gpt-4o`) | Standard, about 30K TPM |
| `embed` | `text-embedding-3-large` (or `-small`) | Standard, about 30K TPM |

> The code calls **deployment names**, never model names. If you name a deployment something else, change `CHAT_DEPLOYMENT` / `EMBED_DEPLOYMENT` to match.

**Grant yourself access (keyless mode):** resource → *Access control (IAM)* → Add role assignment → **Cognitive Services OpenAI User** → your user.

**Where the values go:**

| `.env` key | Where to find it |
|---|---|
| `AOAI_ENDPOINT` | Resource → *Keys and Endpoint* → **Endpoint** (`https://aoai-codeguard<suffix>.openai.azure.com/`) |
| `CHAT_DEPLOYMENT` | `chat` (the deployment name you chose) |
| `EMBED_DEPLOYMENT` | `embed` |
| `AOAI_API_VERSION` | keep `2024-10-21` unless a guide tells you to use a newer GA version |
| `AOAI_API_KEY` *(optional)* | Resource → *Keys and Endpoint* → **KEY 1**. Leave blank if you have the role above. |

**Check it works:** `.\.venv\Scripts\python infra\smoke_test.py`. It should print `chat : CodeGuardian OK` and the embedding dimensions.

---

## 3. Azure AI Search (Phase 4)

**Create:** Portal → *AI Search* → Create → name `srch-codeguard<suffix>`, tier **Basic** (Free also works for early experiments but has no RBAC and tight limits).
After creation: *Settings → Keys* → **API access control = Both** (role-based + API keys).

**Grant yourself:** IAM → **Search Index Data Contributor** and **Search Service Contributor** (the latter lets you create indexes).

| `.env` key | Where to find it |
|---|---|
| `SEARCH_ENDPOINT` | Overview → **Url** (`https://srch-codeguard<suffix>.search.windows.net`) |
| `SEARCH_INDEX` | `security-knowledge` (your code creates it in Phase 4) |
| `SEARCH_MEMORY_INDEX` | `finding-memory` (semantic memory of confirmed findings, Phase 7) |
| `SEARCH_API_KEY` *(optional)* | *Settings → Keys* → **Primary admin key**. Use the admin key, because the ingest script creates indexes. |

You do **not** create the indexes by hand. The Phase 4 guide has you write `rag/ingest.py`, which creates them.

---

## 4. Storage account + `reports` container (Phase 6)

**Create:** Portal → *Storage accounts* → Create → name `stcodeguard<suffix>` (lowercase, no dashes), **Standard / LRS**. On the *Advanced* tab, turn **off** "Allow enabling anonymous access on individual containers".
Then: *Data storage → Containers* → **+ Container** → name `reports`, access level **Private**.

**Grant yourself:** IAM → **Storage Blob Data Contributor**. Note that the *Owner* role alone does **not** grant data access.

| `.env` key | Where to find it |
|---|---|
| `BLOB_ACCOUNT_URL` | *Endpoints* → **Blob service** (`https://stcodeguard<suffix>.blob.core.windows.net`) |
| `REPORT_CONTAINER` | `reports` |
| `STORAGE_CONNECTION_STRING` *(optional)* | *Security + networking → Access keys* → **Connection string** (key1) |

---

## 5. Cosmos DB for NoSQL (Phase 7)

**Create:** Portal → *Azure Cosmos DB* → Create → **Azure Cosmos DB for NoSQL** → name `cosmos-codeguard<suffix>`. Capacity mode: **Serverless** (cheapest for learning). If you use provisioned throughput instead, apply the free-tier discount if offered.

**Create the database and containers:** *Data Explorer* → **New Container**:

| Database | Container | Partition key |
|---|---|---|
| `codeguardian` | `findings` | `/repo` |
| `codeguardian` | `feedback` | `/repo` |
| `codeguardian` | `runs` | `/repo` |

**Grant yourself data access (keyless):** Cosmos DB has its **own** data-plane RBAC, which you can't grant from the IAM blade. Run:

```powershell
$me = az ad signed-in-user show --query id -o tsv
az cosmosdb sql role assignment create -g rg-codeguardian-dev -a cosmos-codeguard<suffix> --scope "/" --principal-id $me --role-definition-id 00000000-0000-0000-0000-000000000002
```

| `.env` key | Where to find it |
|---|---|
| `COSMOS_ENDPOINT` | Overview → **URI** (`https://cosmos-codeguard<suffix>.documents.azure.com:443/`) |
| `COSMOS_DB` | `codeguardian` |
| `COSMOS_KEY` *(optional)* | *Settings → Keys* → **PRIMARY KEY** |

> **No Azure yet?** The Cosmos DB emulator for Windows works for Phase 7 development. Set `COSMOS_ENDPOINT=https://localhost:8081/` and `COSMOS_KEY` to the well-known emulator key from Microsoft's emulator docs.

---

## 6. Key Vault (Phase 1, filled in Phase 10)

**Create:** Portal → *Key vaults* → Create → name `kv-codeguard<suffix>`. On the *Access configuration* tab choose **Azure role-based access control**.
**Grant yourself:** IAM → **Key Vault Secrets Officer** (to add secrets).

| `.env` key | Where to find it |
|---|---|
| `KEYVAULT_URL` | Overview → **Vault URI** |

**Secrets you will store here later** (Phase 10 and Phase 12), named exactly:

| Secret name | Value |
|---|---|
| `webhook-secret` | the same random string you put in the GitHub App webhook (§10) |
| `github-private-key` | the full contents of the GitHub App `.pem` file |

Deployed apps read these through Container Apps *secretref*. Locally you keep using `.env`.

---

## 7. User-assigned managed identity (Phase 1, used in Phase 12)

**Create:** Portal → *Managed Identities* → Create → name `id-codeguard`.
**Grant it these roles** (IAM on each resource → Add role assignment → *Managed identity*):

| Role | Scope |
|---|---|
| Cognitive Services OpenAI User | Azure OpenAI |
| Search Index Data Contributor | AI Search |
| Storage Blob Data Contributor | Storage account |
| Key Vault Secrets User | Key Vault |
| AcrPull | Container Registry |
| Cosmos DB Built-in Data Contributor | Cosmos (use the `az cosmosdb sql role assignment create` command above with the identity's **principal id**) |

Not used in `.env`. Its **resource id** (Overview → JSON view → `id`) is the `IDENTITY_ID` used in Phase 12 deploy commands.

---

## 8. Log Analytics, Container Apps environment, Container Registry (Phase 1, used in Phase 12)

| Create | Settings |
|---|---|
| Log Analytics workspace `law-codeguardian` | defaults |
| Container Apps environment `cae-codeguardian` | *Monitoring* tab → use the workspace above |
| Container Registry `acrcodeguard<suffix>` | SKU **Basic**; leave **Admin user disabled** (pulls use the managed identity) |

Nothing goes in `.env`. The names are used by the deploy commands in the Phase 12 guides.

---

## 9. GitHub test repository + Personal Access Token (Phase 3)

1. Create a **private** repository, for example `codeguardian-sandbox`. Push the seeded vulnerable project into it (built in the evaluation guide, `evaluation/seeded_repo/`). **Only scan repositories you own.**
2. Create a **fine-grained PAT**: GitHub → Settings → Developer settings → *Fine-grained tokens* → Generate.
   - Repository access: **Only select repositories → codeguardian-sandbox**
   - Permissions: **Contents: Read**, **Pull requests: Read and write**, **Checks: Read and write** (*Checks* may require a GitHub App to write; the PAT is for read experiments)
   - Expiry: 30 days

| `.env` key | Value |
|---|---|
| `GITHUB_TOKEN` | the `github_pat_...` token |

---

## 10. GitHub App + webhook (Phase 10)

**Webhook delivery to your laptop:** go to https://smee.io → *Start a new channel* and copy the URL. Later you will forward it to `http://localhost:8000/webhooks/github` (the Phase 10 guide shows how).

**Generate a webhook secret:**
```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

**Create the App:** GitHub → Settings → Developer settings → *GitHub Apps* → **New GitHub App**:

| Field | Value |
|---|---|
| Name | `CodeGuardian AI <your-handle>` |
| Homepage URL | your repository URL |
| Webhook URL | the smee.io URL (later: `https://<orchestrator-fqdn>/webhooks/github`) |
| Webhook secret | the hex string generated above |
| Repository permissions | **Checks: Read & write**, **Pull requests: Read & write**, **Contents: Read-only**, Metadata: Read-only |
| Subscribe to events | **Pull request** |
| Where can it be installed | Only on this account |

After creating it: note the **App ID**, then *Private keys* → **Generate a private key**. A `.pem` file downloads. Move it **outside the repository**, for example `C:\Users\<you>\secrets\codeguardian-app.private-key.pem`. Finally, **Install App** → choose `codeguardian-sandbox`.

| `.env` key | Value |
|---|---|
| `GITHUB_APP_ID` | the numeric App ID |
| `GITHUB_PRIVATE_KEY_PATH` | full path to the `.pem` (forward slashes are fine) |
| `WEBHOOK_SECRET` | the same hex string you typed into the App |
| `GITHUB_PRIVATE_KEY` | leave blank locally (in Azure it comes from Key Vault) |

**Branch protection (end of Phase 10):** sandbox repo → Settings → *Branches* (or *Rules → Rulesets*) → protect `main` → **Require status checks to pass** → add **`CodeGuardian AI`**.

---

## 11. Azure AI Foundry project + Report Validator agent (Phase 11)

1. Portal → **Azure AI Foundry** → create a **project** (it creates or uses a Foundry resource) in the same region. Connect your Azure OpenAI resource, or deploy a model inside the project.
2. Grant yourself the **Azure AI User** role (or the role the current docs name for building agents) on the Foundry resource or project.
3. Create the agent `report-validator` (the Phase 11 guide walks through it in the playground and the SDK).

| `.env` key | Where to find it |
|---|---|
| `FOUNDRY_PROJECT_ENDPOINT` | Foundry portal → your project → *Overview* → **Project endpoint** |
| `FOUNDRY_AGENT_ID` | the agent **name** plus pinned version, for example `report-validator:1` (the current Foundry Agent Service addresses agents by name and version; the older `asst_...` ids belong to the deprecated "classic" agents API) |

---

## 12. Application Insights + budget (Phase 13, but set the budget on day 1)

**App Insights:** Portal → *Application Insights* → Create → **workspace-based**, using `law-codeguardian`.

| `.env` key | Where to find it |
|---|---|
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Overview → **Connection String** (this is an ingestion string, not an admin key, but still keep it out of git) |

**Budget alert (do this now):** Portal → *Cost Management → Budgets* → scope `rg-codeguardian-dev` → monthly amount you're comfortable with → alerts at 50%, 80% and 100% to your email.

---

## 13. Final checklist

```powershell
# 1. .env exists and is ignored by git (should print ".env")
git check-ignore .env

# 2. Config loads (prints endpoints, never secrets)
.\.venv\Scripts\python -c "from common.config import get_settings as g; s=g(); print(s.aoai_endpoint, s.search_endpoint, s.cosmos_endpoint)"

# 3. Azure OpenAI works
.\.venv\Scripts\python infra\smoke_test.py

# 4. Unit tests still pass
.\.venv\Scripts\python -m pytest
```

**If something fails**

| Error | Usual cause |
|---|---|
| `401` / `PermissionDenied` with blank keys | Missing data-plane role for your user. Role assignments take up to about 5 minutes to apply. |
| `DeploymentNotFound` (404) | `CHAT_DEPLOYMENT` doesn't match the deployment name |
| `429` | Deployment TPM too low. Raise capacity in Foundry → Deployments. |
| Cosmos `Forbidden ... RBAC` | You used the IAM blade. Cosmos needs `az cosmosdb sql role assignment create`. |
| `RuntimeError: X is not configured` | That `.env` key is empty (the message names it) |

**Never:** paste keys into `.env.example`, code, notebooks, screenshots or chat; commit a `.pem`; or turn on the ACR admin user or anonymous blob access. If a key leaks, **regenerate it** in the portal immediately (Keys → Regenerate).
