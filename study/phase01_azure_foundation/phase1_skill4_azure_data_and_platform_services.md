# Phase 1 · Skill 4: Azure Data and Platform Services

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 1: every resource that [`infra/provision.sh`](../../infra/provision.sh) creates other than Azure OpenAI and Key Vault. Log Analytics `law-codeguardian` and Container Apps environment `cae-codeguardian` (Phases 12–13), Container Registry `acrcodeguard<SUF>` (Phase 12), AI Search `srch-codeguard<SUF>` (Phase 4 knowledge index, Phase 7 semantic memory), Cosmos DB `cosmos-codeguard<SUF>` with database `codeguardian` and containers `findings`, `feedback`, `runs` (Phases 7, 8, 10), Storage `stcodeguard<SUF>` with container `reports` (Phases 6, 8). Python access goes through [`common/azure_clients.py`](../../common/azure_clients.py), configured by [`common/config.py`](../../common/config.py) and [`.env.example`](../../.env.example). |
| **Prerequisites** | [Skill 1: Azure fundamentals and CLI](phase1_skill1_azure_fundamentals_and_cli.md), [Skill 3: Identity, RBAC and Key Vault](phase1_skill3_identity_rbac_keyvault.md). [`../00_resources_setup.md`](../00_resources_setup.md) shows where every value goes in `.env`. |
| **Estimated study time** | 6–8 hours |
| **Packages** | `azure-search-documents`, `azure-cosmos`, `azure-storage-blob`, `azure-identity` (all in [`requirements.txt`](../../requirements.txt)). Check versions with `pip show azure-search-documents azure-cosmos azure-storage-blob`. |

**Learning objectives.** By the end of this guide you will be able to:

1. Explain what each Phase 1 platform and data service is for, and which CodeGuardian component uses it.
2. Describe Log Analytics workspaces and run a basic KQL query.
3. Explain what a Container Apps environment and a container registry are, and how they relate to the images you build in Phase 12.
4. Choose an Azure AI Search tier, explain replicas and partitions, and enable Entra ID authentication.
5. Model data in Cosmos DB for NoSQL: account, database, container, item, partition key, request units (RU/s), and throughput modes.
6. Use a Storage account and Blob containers safely (no public access, Entra ID auth, user delegation SAS).
7. Connect to Search, Cosmos and Blob from Python through `common/azure_clients.py` with no keys.
8. Verify the whole Phase 1 environment with a checklist of `az` commands and portal checks.

> This is a conceptual, CLI-level introduction. Deeper guides come later: AI Search indexing and hybrid retrieval in the **Phase 4** guides (`study/phase04_*`), Cosmos DB memory design in the **Phase 7** guides (`study/phase07_*`), and Container Apps, ACR builds and Log Analytics in the **Phase 12** guides (`study/phase12_*`).

---

## 1. Why this skill exists

An agent system is more than a model. CodeGuardian needs somewhere to **run** containers, somewhere to **store images**, somewhere to **send logs**, a **knowledge base** to ground the LLM, a **database** that remembers findings and feedback across scans, and a **file store** for reports. Azure has a managed service for each, so you don't run your own servers for any of them.

### Mental model: a small company's office

- **Container Registry (ACR)**: the warehouse where finished products (container images) are stored, labelled by version.
- **Container Apps environment**: the office floor where workers (containers) sit. They share a network and a mailroom (logs), and the building manager hires and sends home workers with demand (scaling).
- **Log Analytics workspace**: the company's diary. Every worker writes in it, and you can search it later.
- **AI Search**: the reference library, with a librarian who finds by keyword *and* by meaning.
- **Cosmos DB**: the filing cabinets, one drawer per repository (partition key `/repo`), where the company remembers what it found and what developers said about it.
- **Blob Storage**: the archive room for finished reports (HTML, PDF, JSON).

```
            GitHub webhook / POST /scans
                        │
┌───────────────────────▼─────────────── Container Apps environment cae-codeguardian ─────────────┐
│  orchestrator (external)  ──A2A──▶  scanner · validator · report · report-validator · pr-gate     │
│        │                              │            (internal ingress)                            │
│        └──────────MCP──────────▶ repo-mcp · analysis-mcp · github-mcp                            │
└──────┬─────────────┬────────────────┬──────────────────┬───────────────────┬──────────────────┬───┘
  pulls images   stdout/stderr    embeddings+chat     retrieve chunks     findings/feedback   reports
       ▼             ▼                ▼                   ▼                 runs, checkpoints     ▼
  ACR acrcodeguard  Log Analytics   Azure OpenAI       AI Search             Cosmos DB         Blob Storage
                    law-codeguardian (Skill 2)         srch-codeguard        cosmos-codeguard  stcodeguard/reports
          all access by managed identity id-codeguard + RBAC (Skill 3); secrets from Key Vault
```

| Resource | Created in Phase 1 because… | First used |
|---|---|---|
| Log Analytics | The Container Apps environment needs a log destination at creation | 12 (logs), 13 (dashboards) |
| Container Apps environment | Slow to create; apps are added to it in Phase 12 | 12 |
| Container Registry | Holds images for every service | 9 (optional), 12 |
| AI Search | Knowledge base and semantic memory | 4 |
| Cosmos DB | Long-term memory and checkpoints | 7 |
| Storage + `reports` | Report archive | 6/8 |

([`00_resources_setup.md`](../00_resources_setup.md) has the same "first needed" map, with the `.env` keys for each.)

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Log Analytics workspace

A **Log Analytics workspace** is a store for log and metric records, part of **Azure Monitor**. Many sources write into it: Container Apps (console and system logs), Application Insights (traces, requests, exceptions, in Phase 13) and diagnostic settings of other resources (Key Vault access logs, Azure OpenAI metrics). Records land in **tables**, and you query them with **KQL** (Kusto Query Language).

A workspace has two identifiers. Skill 1 met them in `provision.sh`: the **ARM resource ID** and the **workspace (customer) ID**, a GUID used by agents and queries.

```powershell
az monitor log-analytics workspace show -g rg-codeguardian-dev -n law-codeguardian `
  --query "{customerId:customerId, retentionDays:retentionInDays, sku:sku.name}" -o table
```

Your first KQL query. The `Usage` table records ingestion volume, so it exists even before any app runs:

```powershell
$ws = az monitor log-analytics workspace show -g rg-codeguardian-dev -n law-codeguardian --query customerId -o tsv
az monitor log-analytics query -w $ws --analytics-query "Usage | summarize MB=sum(Quantity) by DataType | top 5 by MB" -o table
```

Expected: an empty result or a few rows on a fresh workspace. Once apps run (Phase 12) you will query `ContainerAppConsoleLogs_CL`. KQL reads top to bottom like a pipeline: `Table | where ... | project ... | summarize ... | order by ...`.

### 2.2 Container images and Azure Container Registry

A **container image** is a packaged, read-only file system plus metadata (start command, port, user). A **container** is a running instance of an image. You build images from a `Dockerfile` (the project convention: `python:3.11-slim`, pinned requirements, non-root `appuser`, port 8000, HEALTHCHECK).

A **registry** stores images by **repository** and **tag**: `acrcodeguard4821.azurecr.io/orchestrator:3f2a1c9`. **Azure Container Registry (ACR)** is a private registry in your subscription.

```powershell
az acr show -g rg-codeguardian-dev -n acrcodeguard4821 --query "{login:loginServer, sku:sku.name, admin:adminUserEnabled}" -o table
az acr repository list -n acrcodeguard4821 -o table      # empty until Phase 12
```

`adminUserEnabled` must be `false`: images are pulled with the managed identity and **AcrPull** (Skill 3).

### 2.3 The Container Apps environment

**Azure Container Apps (ACA)** runs containers without you managing servers or Kubernetes. An **environment** is the secure boundary that a group of apps shares: one virtual network, one log destination, and internal DNS so apps can call each other. Every CodeGuardian service (orchestrator, five agents, three MCP servers) becomes a **container app** in `cae-codeguardian`.

Key ideas you will use in Phase 12:

- **Ingress**: *external* (reachable from the internet; only the orchestrator, because GitHub must reach its webhook) or *internal* (reachable only from inside the environment; every agent and MCP server, per rule 9).
- **Revisions**: each deployment creates an immutable revision; traffic can be split between revisions.
- **Scaling**: rules from `--min-replicas` to `--max-replicas` (1 to 5 for the orchestrator per the `azure-deploy` skill). Scale to zero costs nothing on the Consumption plan.
- **Secrets**: including Key Vault references (Skill 3, section 3.7).

```powershell
az containerapp env show -g rg-codeguardian-dev -n cae-codeguardian `
  --query "{state:properties.provisioningState, domain:properties.defaultDomain, logs:properties.appLogsConfiguration.destination}" -o table
```

Expected: `Succeeded`, a default domain like `<random>.centralindia.azurecontainerapps.io`, and `log-analytics`.

### 2.4 Azure AI Search

**Azure AI Search** is a managed search engine. You create **indexes** (like tables, with a schema of fields), push **documents** into them, and query with full-text (keyword, BM25 ranking), **vector** (similarity of embeddings) or **hybrid** search (both, merged with Reciprocal Rank Fusion). Optionally a **semantic ranker** re-ranks results with a language model.

CodeGuardian's knowledge index `security-knowledge` (`SEARCH_INDEX`) will hold chunks of OWASP, CWE and secure-coding guidance with fields `id, content, content_vector, source, topic, language, cwe_id, owasp_id, mandatory` (PLAN.md Phase 4). `content_vector` stores the 3,072-dimension embeddings from the `embed` deployment (Skill 2). [`00_resources_setup.md`](../00_resources_setup.md) also lists a second index for semantic memory (`SEARCH_MEMORY_INDEX`), matching the design's "embeddings of confirmed findings and fixes" (section 4.5 of the project document).

```powershell
az search service show -g rg-codeguardian-dev -n srch-codeguard4821 `
  --query "{sku:sku.name, replicas:replicaCount, partitions:partitionCount, auth:authOptions, status:status}" -o json
```

In Phase 1 there are no indexes yet. Phase 4 creates them.

### 2.5 Azure Cosmos DB for NoSQL

**Cosmos DB** is a globally distributed, schemaless database. CodeGuardian uses the **NoSQL API** (JSON documents queried with a SQL-like language; the CLI calls it `sql`). The hierarchy is:

```
Account   cosmos-codeguard4821      (endpoint https://cosmos-codeguard4821.documents.azure.com:443/)
└── Database   codeguardian         (COSMOS_DB)
    ├── Container  findings   partition key /repo   ← previous findings per repo, fix status
    ├── Container  feedback   partition key /repo   ← false positives, suppressions, overrides
    └── Container  runs       partition key /repo   ← scan/PR run records
        └── Item  {"id": "...", "repo": "org/app", ...}   (a JSON document, ≤ 2 MB)
```

Two concepts make or break Cosmos designs.

**Partition key.** Every container declares a JSON path (here `/repo`). Items with the same value form a **logical partition**, stored together. Queries that filter on the partition key (`WHERE c.repo = 'org/app'`) go to one partition and are cheap. Queries without it **fan out** across all partitions. CodeGuardian almost always works on one repository at a time, so `/repo` is a natural key. `(id, partition key)` together uniquely identify an item, and a point read needs both.

**Request units (RU).** Cosmos measures every operation in RUs, a blend of CPU, I/O and memory. Reading one 1 KB item by id and partition key costs about 1 RU. Writes and queries cost more. You either **provision** RU/s or pay per RU consumed (**serverless**). Exceed provisioned RU/s and you get **429** responses, like Azure OpenAI.

### 2.6 Storage accounts and Blob containers

A **storage account** is a namespace for several storage services: Blob (objects/files), Queue, Table and Files. CodeGuardian uses **Blob**. Inside the account, **containers** group **blobs** (files). Reports land at, for example, `reports/<repo>/<scan_id>/report.html`.

```
https://stcodeguard4821.blob.core.windows.net / reports / org-app/scan-123/report.html
         └─ account (BLOB_ACCOUNT_URL)            └─ container (REPORT_CONTAINER)  └─ blob name
```

Note: Blob has no real folders. `org-app/scan-123/` is just a prefix in the blob name that tools display as folders.

```powershell
az storage account show -g rg-codeguardian-dev -n stcodeguard4821 `
  --query "{kind:kind, sku:sku.name, publicBlob:allowBlobPublicAccess, tls:minimumTlsVersion, sharedKey:allowSharedKeyAccess}" -o table
az storage container-rm list --storage-account stcodeguard4821 -g rg-codeguardian-dev --query "[].name" -o tsv
```

Expected: `StorageV2`, `Standard_LRS`, `False`, `TLS1_2`, and the container `reports`. If `reports` is missing, you hit the first-run trap described in Skill 1, section 5.2. Fix it with `az storage container-rm create --storage-account stcodeguard4821 -g rg-codeguardian-dev -n reports`.

### 2.7 Connecting from Python, the CodeGuardian way

All services get their SDK clients from [`common/azure_clients.py`](../../common/azure_clients.py). The rule, from its docstring: *if a key or connection string is set in config (local dev only) use it, otherwise use Microsoft Entra ID through `DefaultAzureCredential`*. With `SEARCH_API_KEY`, `COSMOS_KEY` and `STORAGE_CONNECTION_STRING` blank in `.env` (recommended), your `az login` identity is used, and it has the data roles from `provision.sh`.

Fill `.env` from `infra/.deploy.env` first (see [`00_resources_setup.md`](../00_resources_setup.md)):

```powershell
Copy-Item .env.example .env      # once
# then copy SEARCH_ENDPOINT, COSMOS_ENDPOINT, BLOB_ACCOUNT_URL, ... from infra\.deploy.env into .env
```

A three-service "hello" script:

```python
# hello_data.py  (run from the repo root with the venv active)
from common.azure_clients import blob_service_client, cosmos_client, get_credential
from common.config import get_settings

s = get_settings()

# Cosmos: list containers in the database
db = cosmos_client(s).get_database_client(s.cosmos_db)
print("cosmos containers:", [c["id"] for c in db.list_containers()])

# Blob: does the reports container exist?
bsc = blob_service_client(s)
print("reports exists:", bsc.get_container_client(s.report_container).exists())

# Search: list index names (needs Search Service Contributor or Reader on the service)
from azure.search.documents.indexes import SearchIndexClient

idx = SearchIndexClient(endpoint=s.search_endpoint, credential=get_credential())
print("search indexes:", list(idx.list_index_names()))
```

Expected on a fresh Phase 1 environment:

```
cosmos containers: ['findings', 'feedback', 'runs']     (order may vary)
reports exists: True
search indexes: []
```

> Listing containers with Entra ID relies on Cosmos data-plane read metadata permissions, which the Built-in Data Contributor role includes. If your version behaves differently, `db.get_container_client("findings").read()` is an alternative check.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Log Analytics: retention, cost and useful queries

- **Cost** comes mainly from **ingestion** (per GB) and from retention beyond the included period. Container Apps console logs from chatty services can add up, so log JSON at `INFO` (the `LOG_LEVEL` key), not `DEBUG`, in Azure.
- **Retention** defaults to 30 days for the analytics tier; raise it with `az monitor log-analytics workspace update --retention-time <days>`.
- A **daily cap** (`--quota` on `workspace update`, in GB/day) is a dev-environment safety net. Logging stops when it's reached, so don't rely on it in production.

Queries you will use from Phase 12 on (table names depend on the environment's log configuration; with the Log Analytics destination they are `ContainerAppConsoleLogs_CL` and `ContainerAppSystemLogs_CL`):

```kusto
// Last 50 log lines from the orchestrator
ContainerAppConsoleLogs_CL
| where ContainerAppName_s == "orchestrator"
| project TimeGenerated, Log_s
| order by TimeGenerated desc
| take 50

// Everything for one scan, across all services (scan_id is in our JSON logs)
ContainerAppConsoleLogs_CL
| where Log_s has "scan-123"
| project TimeGenerated, ContainerAppName_s, Log_s
| order by TimeGenerated asc
```

The second query is why [`common/logging.py`](../../common/logging.py) writes JSON with a `scan_id` field: one correlation ID lets you follow a scan across ten services. Phase 13 adds Application Insights traces on top.

### 3.2 Container Apps environments: options worth knowing

- **Plans.** New environments use the **workload profiles** model, which includes a serverless **Consumption** profile (pay per vCPU-second and GiB-second, scale to zero) plus optional **dedicated** profiles. CodeGuardian's small services fit Consumption.
- **Networking.** By default the environment gets a Microsoft-managed network. You can instead bring your own VNet (`--infrastructure-subnet-resource-id`) and make the whole environment internal. That is a production option (private endpoints to Cosmos/Search/Storage), not needed for the capstone. The network choice is fixed at creation, so changing it means recreating the environment.
- **Service discovery.** Apps in the same environment reach each other by app name over the environment's internal DNS. Apps with internal ingress get an FQDN of the form `<app>.internal.<defaultDomain>`. The `*_A2A_URL` and `*_MCP_URL` keys in `.env.example` point at `localhost` ports locally and will hold these internal addresses in Azure (Phase 12).
- **Logs.** Set at environment creation (`--logs-workspace-id` / `--logs-workspace-key`, as in `provision.sh`). Newer CLI versions can also send logs through Azure Monitor diagnostic settings.

### 3.3 ACR: SKUs, tags and builds

| SKU | Storage included | Notable features | CodeGuardian |
|---|---|---|---|
| Basic | smallest | private registry, `az acr build` | ✔ dev |
| Standard | more, higher throughput | — | — |
| Premium | most | geo-replication, private endpoints, content trust | production option |

**Tags.** Tag images with the **git commit** (`TAG=$(git rev-parse --short HEAD)`, per the `azure-deploy` skill), not just `latest`. Commit tags are immutable in practice, traceable to source, and make rollbacks a matter of `az containerapp update --image ...:<old-tag>`.

**`az acr build`** uploads your build context and builds the image *in Azure*, so you don't need to push from Docker Desktop:

```bash
TAG=$(git rev-parse --short HEAD)
az acr build -r "$ACR" -t orchestrator:"$TAG" ./services/orchestrator
```

A quick, harmless way to try it now (the image is tiny and you can delete it):

```powershell
mkdir $env:TEMP\acr-hello; Set-Location $env:TEMP\acr-hello
'FROM mcr.microsoft.com/k8se/quickstart:latest' | Out-File -Encoding ascii Dockerfile
az acr build -r acrcodeguard4821 -t hello:v1 .
az acr repository show-tags -n acrcodeguard4821 --repository hello -o table
az acr repository delete -n acrcodeguard4821 --repository hello --yes
```

**Never bake secrets into images.** Anything in a layer is readable by anyone who can pull the image, even if a later layer "deletes" it.

### 3.4 AI Search: tiers, replicas, partitions and auth

| Tier | Use | Notes |
|---|---|---|
| Free | experiments | shared, small storage, limited indexes, no SLA; one per subscription |
| **Basic** | small production / CodeGuardian dev | dedicated; supports vector, hybrid and semantic ranker; a few replicas and partitions |
| Standard S1–S3 | larger workloads | more storage per partition, more indexes, up to 12 replicas and partitions |
| Storage Optimised L1/L2 | very large, slowly changing corpora | high storage, higher latency |

Limits per tier (storage per partition, number of indexes, vector index size) change over time. Check "Service limits for tiers and SKUs" on Microsoft Learn before sizing.

- **Partitions** split the index across storage units. Add them for **more storage and indexing throughput**.
- **Replicas** are copies of the index. Add them for **more query throughput and high availability** (two replicas for a read SLA, three for read/write).
- You pay per **search unit** = replicas × partitions. Basic with 1 × 1 is the cheapest dedicated configuration. You can't change tier in place: moving from Basic to S1 means a new service and re-indexing, which is easy for CodeGuardian because `rag/ingest.py` rebuilds the index from source.

**Authentication.** `--auth-options` decides what the data plane accepts:

| Setting | Accepts |
|---|---|
| `apiKeyOnly` (default for new services) | admin/query keys only |
| `aadOrApiKey` (what `provision.sh` sets) | Entra ID tokens **and** keys |
| Local auth disabled (`--disable-local-auth`) | Entra ID only (hardening, Skill 3 section 4.3) |

Keys come in two kinds: **admin keys** (full read/write, including index management) and **query keys** (read-only). In [`common/azure_clients.py`](../../common/azure_clients.py), `search_client()` uses `AzureKeyCredential(SEARCH_API_KEY)` if set, otherwise `get_credential()`.

### 3.5 Cosmos DB: throughput modes, consistency, and indexing

**Throughput modes:**

| Mode | You pay for | Good for | Caveats |
|---|---|---|---|
| Provisioned, manual | a fixed RU/s per hour (minimum 400 per container or shared database) | steady load | Pay 24/7 even when idle |
| Provisioned, autoscale | the max RU/s reached each hour (scales between 10% and 100% of max) | spiky load | Minimum max is 1,000 RU/s |
| **Serverless** | RUs consumed + storage | dev, low or intermittent traffic | Chosen at account creation, can't switch back; single region; per-container limits |
| Free tier (account option) | first 1,000 RU/s and 25 GB free | one dev account per subscription | Must be enabled at creation |

`provision.sh` runs `az cosmosdb create` with defaults (provisioned) and creates three containers without `--throughput`, so each gets dedicated manual throughput (400 RU/s by default at the time of writing): 1,200 RU/s billed around the clock. For a learning environment you can choose cheaper options **before** running the script, because the script only creates the account if `show` fails:

```bash
# Option A: serverless (pay per request)
az cosmosdb create -g "$RG" -n "cosmos-codeguard$SUF" --locations regionName="$LOC" --capabilities EnableServerless
# Option B: free tier (if not already used in this subscription)
az cosmosdb create -g "$RG" -n "cosmos-codeguard$SUF" --locations regionName="$LOC" --enable-free-tier true
```

(Also available: shared database throughput with `az cosmosdb sql database create ... --throughput 400`, so the three containers share 400 RU/s. That only takes effect if the containers are created without their own throughput after the database exists with shared throughput.)

**Consistency levels** (account default `Session`): Strong, Bounded Staleness, Session, Consistent Prefix, Eventual. *Session* guarantees that within one client session you read your own writes, which is what a scan workflow needs. Keep the default.

**Indexing.** By default Cosmos indexes every property of every item, which makes ad-hoc queries possible but costs RUs on writes. Phase 7 can tune the indexing policy (exclude big text fields such as `evidence`).

**Querying from Python.** Point operations and single-partition queries:

```python
from common.azure_clients import cosmos_client
from common.config import get_settings

s = get_settings()
findings = cosmos_client(s).get_database_client(s.cosmos_db).get_container_client("findings")

findings.upsert_item(
    {
        "id": "fp-abc123",
        "repo": "org/app",
        "rule_id": "bandit:B608",
        "file_path": "app/db.py",
        "status": "open",
    }
)

# single-partition query: cheap
items = findings.query_items(
    query="SELECT c.id, c.rule_id, c.status FROM c WHERE c.repo = @repo AND c.status = @st",
    parameters=[{"name": "@repo", "value": "org/app"}, {"name": "@st", "value": "open"}],
    partition_key="org/app",
)
for it in items:
    print(it)
```

Always use **parameters** (`@repo`), never string formatting. The same SQL injection that CodeGuardian detects applies to Cosmos SQL too.

You can see the RU cost of the last operation in the response headers (`x-ms-request-charge`), for example via `findings.client_connection.last_response_headers["x-ms-request-charge"]`. Treat that attribute as a debugging aid; it's not a stable public API.

### 3.6 Storage: redundancy, tiers and secure access

**Redundancy** (`--sku`): `Standard_LRS` (three copies in one datacenter; cheapest, what dev uses), `Standard_ZRS` (across availability zones), `Standard_GRS`/`RAGRS` (copied to the paired region), `GZRS`. Production reports might use ZRS.

**Access tiers**: Hot (frequent access), Cool, Cold, Archive (offline; hours to rehydrate). **Lifecycle management** rules can move or delete old reports automatically, for example "delete report blobs older than 180 days".

**Access methods, from worst to best:**

| Method | Problem |
|---|---|
| Public (anonymous) container | Anyone with the URL reads your vulnerability reports. Disabled by `--allow-blob-public-access false`. |
| Account key / connection string | Full control of the whole account; long-lived. Local-only fallback via `STORAGE_CONNECTION_STRING`. |
| Account SAS (signed with the key) | Same root secret; hard to revoke. |
| **User delegation SAS** | Signed with a key obtained via **Entra ID**; time-limited, scoped to one blob, revocable by revoking the delegation key. Works even with shared-key access disabled. |
| **Entra ID + RBAC** (what services use) | No secret at all. |

When the orchestrator "returns a report link" (Flow A, step 7), it should be a short-lived **user delegation SAS** for that single blob, or a link through the orchestrator's own authenticated API. Never a public URL.

```python
from datetime import datetime, timedelta, timezone
from azure.storage.blob import BlobSasPermissions, generate_blob_sas
from common.azure_clients import blob_service_client
from common.config import get_settings

s = get_settings()
bsc = blob_service_client(s)  # Entra ID when STORAGE_CONNECTION_STRING is blank
blob_name = "org-app/scan-123/report.html"
bsc.get_blob_client(s.report_container, blob_name).upload_blob(
    b"<html><body>demo report</body></html>", overwrite=True
)

now = datetime.now(timezone.utc)
udk = bsc.get_user_delegation_key(now - timedelta(minutes=5), now + timedelta(hours=1))
sas = generate_blob_sas(
    account_name=bsc.account_name,
    container_name=s.report_container,
    blob_name=blob_name,
    user_delegation_key=udk,
    permission=BlobSasPermissions(read=True),
    expiry=now + timedelta(hours=1),
)
print(f"{bsc.url}{s.report_container}/{blob_name}?{sas}")
```

Getting a user delegation key requires the `generateUserDelegationKey` data action, which *Storage Blob Data Contributor* includes. Treat the printed URL as a secret for its lifetime: don't log it.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Cost: what bills while you sleep

| Resource | Billing model | Idle cost | Lever |
|---|---|---|---|
| AI Search Basic | per search unit per hour | **highest fixed cost** | Delete between long breaks; rebuild with `rag/ingest.py` |
| Cosmos DB provisioned | RU/s per hour per container | significant with 3 × 400 RU/s | Serverless, free tier or shared throughput |
| Container Apps (Consumption) | vCPU/memory seconds + requests | ~0 when scaled to zero | `--min-replicas 0` for agents in dev |
| ACR Basic | per day | small | — |
| Log Analytics | per GB ingested | ~0 idle | Log level, daily cap in dev |
| Storage LRS | per GB + operations | tiny | Lifecycle rules |
| Key Vault | per operation | tiny | — |
| Azure OpenAI Standard | per token | 0 idle | Budgets in code (Skill 2) |

Check the Azure pricing calculator for current numbers, and look at **Cost analysis** grouped by resource after the first week (Skill 1, section 4.2).

### 4.2 Failure modes and resilience

- **Cosmos 429 (RU exhaustion).** The SDK retries throttled requests automatically up to a limit. Persistent 429s mean you need more RU/s, a better partition key, or cheaper queries (point reads, single-partition queries, a tuned indexing policy).
- **Hot partitions.** One huge repository could make `/repo` uneven. A logical partition is limited to 20 GB, and its throughput to a share of the container's RU/s. For CodeGuardian's scale this is fine. At larger scale, **hierarchical partition keys** (for example `/repo` then `/scan_id`) are the tool. Note that you can't change a container's partition key later; you create a new container and migrate.
- **Search throttling (503/429)** under heavy indexing on Basic: batch uploads (e.g. 100–1,000 documents per batch) and retry with backoff.
- **Storage** is highly available; failures are usually auth (403) or name errors (404).
- **Container Apps**: failing health probes cause restarts. Every service exposes `/health` (CLAUDE.md conventions). A crashing agent should lead the orchestrator to retry, then **fail closed** (Phase 9 checkpoint).
- **Fail closed, again.** If Cosmos is unavailable when the validator must check suppressions, the safe behaviour is to *not* suppress (report the finding) or block, never to silently skip memory and approve.

### 4.3 Security hardening checklist (production)

1. **Entra ID only**: disable local auth on Search, Cosmos and (shared key) Storage (Skill 3, section 4.3).
2. **Network**: private endpoints for Cosmos, Search, Storage, Key Vault and Azure OpenAI, with a VNet-integrated internal Container Apps environment; disable public network access on data services.
3. **ACR**: admin user off (done), Microsoft Defender for Containers for image vulnerability scanning, Premium + private endpoint in production.
4. **Data protection**: blob soft delete and versioning for reports; Cosmos continuous backup (point-in-time restore) for `feedback`, because overrides are audit records (gate policy: "reason, user and timestamp stored in Cosmos").
5. **Diagnostics**: send Key Vault, Storage, Cosmos and Search diagnostic logs to `law-codeguardian`.
6. **Least privilege per service** (Skill 3, section 4.2).

### 4.4 Testing and local development

- **Unit tests stay offline.** Wrap Cosmos, Search and Blob access in small repository-style functions (`save_finding`, `load_feedback(repo)`), and test the logic with fakes. `pytest -q` must not need Azure.
- **Emulators.** The Azure Cosmos DB emulator (Windows installer or Docker image) and **Azurite** (Azure Storage emulator, `npm install -g azurite` or Docker) let you run integration tests locally. They use well-known *emulator* keys (not secrets), which is exactly the kind of local setting `COSMOS_KEY` / `STORAGE_CONNECTION_STRING` exist for. There is no local AI Search emulator; use a dev service.
- **Integration tests against Azure**: mark them (`@pytest.mark.azure`) and run them deliberately, like `infra/smoke_test.py`.

### 4.5 Observability across services

Each service should emit, per operation: service, `scan_id`, latency, outcome and, where available, cost signals (Cosmos request charge, OpenAI tokens). Platform metrics give you the rest without code: Cosmos *Total Request Units* and *429s*, Search *Search latency* and *Throttled queries*, Container Apps *Replica count* and *Restarts*. Phase 13 puts them in one workbook (scans per day, duration, block rate, rejection rate, tokens per scan).

---

## 5. Level 4 · Applying it in CodeGuardian

### 5.1 Where each Phase 1 resource ends up in the code

| Config key ([`.env.example`](../../.env.example) / [`common/config.py`](../../common/config.py)) | From `infra/.deploy.env` | Client in [`common/azure_clients.py`](../../common/azure_clients.py) | Optional local key | Used by |
|---|---|---|---|---|
| `SEARCH_ENDPOINT`, `SEARCH_INDEX` (+ `SEARCH_MEMORY_INDEX`) | yes | `search_client(index_name)` | `SEARCH_API_KEY` | `rag/ingest.py`, `rag/retrieve.py`, scanner, validator |
| `COSMOS_ENDPOINT`, `COSMOS_DB` | yes | `cosmos_client()` | `COSMOS_KEY` | validator (feedback), orchestrator (runs, checkpoints), pr-gate (overrides) |
| `BLOB_ACCOUNT_URL`, `REPORT_CONTAINER` | yes | `blob_service_client()` | `STORAGE_CONNECTION_STRING` | report agent, orchestrator |
| `ACR`, `CAE`, `IDENTITY_ID` | yes | — (deploy-time only) | — | Phase 12 scripts |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | no (Phase 13) | OpenTelemetry exporter | — | all services |

### 5.2 Phase 4 preview: the knowledge index (you will build this)

`rag/ingest.py` will create the index with fields from PLAN.md. A sketch to show what Search needs from Phase 1 (dimension 3072 from the smoke test, Entra auth from `--auth-options aadOrApiKey`):

```python
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    SearchableField,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)
from common.azure_clients import get_credential
from common.config import get_settings

s = get_settings()
fields = [
    SimpleField(name="id", type=SearchFieldDataType.String, key=True),
    SearchableField(name="content", type=SearchFieldDataType.String),
    SearchField(
        name="content_vector",
        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True,
        vector_search_dimensions=3072,
        vector_search_profile_name="hnsw",
    ),
    SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="topic", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="language", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="cwe_id", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="owasp_id", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="mandatory", type=SearchFieldDataType.Boolean, filterable=True),
]
index = SearchIndex(
    name=s.search_index,
    fields=fields,
    vector_search=VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw-algo")],
        profiles=[VectorSearchProfile(name="hnsw", algorithm_configuration_name="hnsw-algo")],
    ),
)
SearchIndexClient(s.search_endpoint, get_credential()).create_or_update_index(index)
```

> Version note: `azure-search-documents` model class names and parameters (especially for vector search) have changed between major versions. Check against your installed version (`pip show azure-search-documents`) and the Phase 4 guides.

### 5.3 Phase 7 preview: memory in Cosmos (you will build this)

Each finding is stored with its **fingerprint** (`rule_id + file_path + sha256(normalised snippet)`, implemented as `Finding.fingerprint` in [`common/models.py`](../../common/models.py)) as the item `id`, and the repository as the partition key. That makes "have we seen this finding before?" a **point read** (about 1 RU), which is how the second scan tags findings `existing` (Phase 7 checkpoint):

```python
from azure.cosmos.exceptions import CosmosResourceNotFoundError


def seen_before(findings_container, repo: str, fingerprint: str) -> bool:
    try:
        findings_container.read_item(item=fingerprint, partition_key=repo)
        return True
    except CosmosResourceNotFoundError:
        return False
```

Overrides from the PR gate go into `feedback` with `reason`, `user` and `timestamp`, as the gate policy requires.

### 5.4 Phase 12 preview: apps in the environment (you will build this)

Every app lands in `cae-codeguardian`, pulls from ACR with the managed identity, and logs to `law-codeguardian` automatically:

```bash
az containerapp create -g "$RG" -n scanner-agent --environment "$CAE" \
  --image "$ACR.azurecr.io/scanner-agent:$TAG" --target-port 8000 --ingress internal \
  --user-assigned "$IDENTITY_ID" --registry-identity "$IDENTITY_ID" --registry-server "$ACR.azurecr.io" \
  --min-replicas 0 --max-replicas 3 \
  --env-vars AZURE_CLIENT_ID="$MI_CLIENT" SEARCH_ENDPOINT="$SEARCH_ENDPOINT" COSMOS_ENDPOINT="$COSMOS_ENDPOINT" ...
```

### 5.5 Verify everything: the Phase 1 checklist

Run this in **Git Bash** from the repo root after `provision.sh` (with `MSYS_NO_PATHCONV=1`). It only reads; it creates nothing.

```bash
export MSYS_NO_PATHCONV=1
source infra/.deploy.env
name() { echo "$1" | sed -E 's#https://([^.]+)\..*#\1#'; }
AOAI=$(name "$AOAI_ENDPOINT"); SRCH=$(name "$SEARCH_ENDPOINT"); COSMOS=$(name "$COSMOS_ENDPOINT")
ST=$(name "$BLOB_ACCOUNT_URL"); KV=$(name "$KEYVAULT_URL")

echo "1. Subscription";          az account show --query "{sub:name, user:user.name}" -o tsv
echo "2. All resources";         az resource list -g "$RG" --query "[].{name:name, type:type}" -o table
echo "3. Log Analytics";         az monitor log-analytics workspace show -g "$RG" -n law-codeguardian --query provisioningState -o tsv
echo "4. Container Apps env";    az containerapp env show -g "$RG" -n "$CAE" --query "properties.provisioningState" -o tsv
echo "5. ACR (admin must be false)"; az acr show -n "$ACR" --query "{sku:sku.name, admin:adminUserEnabled}" -o tsv
echo "6. AOAI deployments";      az cognitiveservices account deployment list -g "$RG" -n "$AOAI" --query "[].name" -o tsv
echo "7. Search (auth must not be apiKeyOnly)"; az search service show -g "$RG" -n "$SRCH" --query "{sku:sku.name, auth:authOptions}" -o json
echo "8. Cosmos containers + partition keys"
for c in findings feedback runs; do
  printf '   %s: ' "$c"
  az cosmosdb sql container show -g "$RG" -a "$COSMOS" -d "$COSMOS_DB" -n "$c" --query "resource.partitionKey.paths[0]" -o tsv
done
echo "9. Storage (public must be false) + reports container"
az storage account show -g "$RG" -n "$ST" --query "{public:allowBlobPublicAccess, tls:minimumTlsVersion}" -o tsv
az storage container-rm show --storage-account "$ST" -g "$RG" -n "$REPORT_CONTAINER" --query name -o tsv
echo "10. Key Vault RBAC mode";  az keyvault show -n "$KV" --query properties.enableRbacAuthorization -o tsv
echo "11. Identity";             az identity show -g "$RG" -n id-codeguard --query "{principalId:principalId, clientId:clientId}" -o tsv
```

**Expected results:**

| # | Check | Pass when |
|---|---|---|
| 1 | Subscription | The one you intended |
| 2 | Resources | Log Analytics, Container Apps env, ACR, Azure OpenAI, Search, Cosmos, Storage, Key Vault, managed identity all listed |
| 3–4 | Workspace, environment | `Succeeded` |
| 5 | ACR | `Basic` and `false` |
| 6 | AOAI | `chat` and `embed` |
| 7 | Search | `basic`, `authOptions` showing `aadOrApiKey` |
| 8 | Cosmos | each container prints `/repo` |
| 9 | Storage | `False`, `TLS1_2`, and `reports` |
| 10 | Key Vault | `true` |
| 11 | Identity | two GUIDs |

Then the **data-plane checks**, which prove your identity and roles work end to end:

```powershell
python infra/smoke_test.py      # chat + embed via Entra ID  (Skill 2)
python hello_data.py            # Cosmos + Blob + Search via common/azure_clients.py (section 2.7)
```

Finally, the identity audit from [Skill 3, section 5.2](phase1_skill3_identity_rbac_keyvault.md), and these **portal checks**:

1. Resource group → *Overview*: all resources present, all in one region.
2. Resource group → *Access control (IAM)* → *Role assignments*: `id-codeguard` and you, with the expected roles (Cosmos data roles won't appear here, which is expected).
3. Cosmos DB → *Data Explorer*: database `codeguardian` with three containers.
4. Storage → *Containers*: `reports`, access level *Private*.
5. Azure OpenAI → Foundry portal → *Deployments*: `chat`, `embed`; *Chat playground* answers.
6. Cost Management → *Budgets*: a budget exists on the resource group.

When all of that is green, the Phase 1 checkpoint is met: *all resources appear in the portal; a test call to the chat deployment returns a response.* Update the PLAN.md checkpoint when you complete the phase (Definition of done in CLAUDE.md).

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Resource inventory
**Goal:** one command that prints a table of name, type and location for everything in `rg-codeguardian-dev`, sorted by type.
**You're done when** the table matches the diagram in section 1.

<details><summary>Solution</summary>

```powershell
az resource list -g rg-codeguardian-dev --query "sort_by([], &type)[].{name:name, type:type, location:location}" -o table
```
</details>

### Exercise 2 (warm-up): First KQL
**Goal:** query the `Usage` table in `law-codeguardian` for the last 24 hours, summarised by `DataType`.
**You're done when** the query runs (an empty result is fine on a new workspace) and you can explain each pipe stage.

<details><summary>Solution</summary>

```powershell
$ws = az monitor log-analytics workspace show -g rg-codeguardian-dev -n law-codeguardian --query customerId -o tsv
az monitor log-analytics query -w $ws --analytics-query "Usage | where TimeGenerated > ago(24h) | summarize MB=sum(Quantity) by DataType | order by MB desc" -o table
```
</details>

### Exercise 3: Partition-key thinking
**Goal:** for each of these queries, say whether it is single-partition or cross-partition with `/repo` as the key, and estimate whether it is cheap: (a) read finding `fp-1` for `org/app`; (b) all open findings for `org/app`; (c) all findings with `cwe = 'CWE-89'` across all repos; (d) count runs per repo.
**You're done when** you can justify each answer and propose how you'd serve (c) if it became a frequent dashboard query.

<details><summary>Answers</summary>

(a) Point read: about 1 RU. (b) Single-partition query: cheap. (c) Cross-partition fan-out: more expensive, and latency grows with the number of partitions. (d) Cross-partition aggregate. For frequent (c)/(d), precompute: write aggregates to a summary container or use the change feed to maintain counts, or send analytics to Log Analytics instead of querying the operational store.
</details>

### Exercise 4: Cosmos round-trip and RU cost
**Goal:** with `common.azure_clients.cosmos_client()` and no `COSMOS_KEY`, upsert three items into `runs` for two different repos, run a single-partition query for one repo, and print the request charge after each operation.
**You're done when** you see that the point read is cheaper than the query and the query cheaper than a cross-partition query (`enable_cross_partition_query=True`, no `partition_key`). Delete the test items afterwards.

<details><summary>Hint</summary>

After each call: `container.client_connection.last_response_headers.get("x-ms-request-charge")`. It's a debugging aid that may change between SDK versions.
</details>

### Exercise 5: Safe report link
**Goal:** upload a small HTML file to `reports/demo/scan-001/report.html` with Entra ID, generate a 15-minute read-only user delegation SAS, open it in a browser, then confirm the same URL *without* the SAS returns an error.
**You're done when** the SAS link works, the bare URL fails (public access is off), and the link stops working after expiry.

### Exercise 6: ACR build without Docker
**Goal:** use `az acr build` to build the tiny `hello` image from section 3.3, list its tags, then delete the repository.
**You're done when** `az acr repository list -n <acr>` no longer shows `hello`.

### Exercise 7 (project-level): Verification script
**Goal:** turn the checklist in 5.5 into a script that prints PASS/FAIL per check and exits non-zero on any FAIL. Keep it outside `infra/` (for example in a scratch folder) unless you decide to add it to the repo yourself.
**You're done when** it passes on your environment, and fails clearly if you temporarily change `REPORT_CONTAINER` to a non-existent name in the environment.

<details><summary>Solution sketch</summary>

```bash
#!/usr/bin/env bash
set -uo pipefail          # no -e: we want to run every check
export MSYS_NO_PATHCONV=1
source infra/.deploy.env
fail=0
check() { local label="$1" expected="$2"; shift 2
  local got; got=$("$@" 2>/dev/null | tr -d '\r')
  if [[ "$got" == "$expected" ]]; then echo "PASS $label"; else echo "FAIL $label (got '$got', want '$expected')"; fail=1; fi; }
ST=$(echo "$BLOB_ACCOUNT_URL" | sed -E 's#https://([^.]+)\..*#\1#')
check "acr admin disabled" "false" az acr show -n "$ACR" --query adminUserEnabled -o tsv
check "reports container"  "$REPORT_CONTAINER" az storage container-rm show --storage-account "$ST" -g "$RG" -n "$REPORT_CONTAINER" --query name -o tsv
# ... one line per row of the table in 5.5
exit $fail
```
</details>

### Exercise 8 (project-level, stretch): Cost-optimised dev environment
**Goal:** in a **separate** resource group (`RG=rg-codeguardian-test`), pre-create a **serverless** Cosmos account named as `provision.sh` expects, then run `provision.sh` with a new `SUF` so it reuses that account. Compare the Cosmos cost model with your main environment, then delete the test group.
**You're done when** `az cosmosdb show ... --query capabilities` lists `EnableServerless`, the three containers exist with `/repo`, and the test group is deleted (and soft-deleted Key Vault/AI resources purged or left to expire).

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `reports` container missing | First-run 403 swallowed by `\|\| true` (no data role yet) | `az storage container-rm create ...` or rerun after 5 min |
| Cosmos containers missing or wrong partition key | Git Bash path conversion of `/repo` | `MSYS_NO_PATHCONV=1`; recreate the containers |
| Cosmos 403 with Entra ID | Missing Cosmos data-plane role | Skill 3, section 3.3 |
| Cosmos 403 on `create_container_if_not_exists` | Data RBAC excludes management ops | Create containers via CLI/Bicep |
| Cosmos 429 | RU/s exhausted | Point reads, partition-key filters, more RU/s or serverless |
| Cross-partition query error | Query without partition key and without cross-partition enabled | Pass `partition_key=`, or `enable_cross_partition_query=True` deliberately |
| Search 403 / 401 with token | Search in `apiKeyOnly`; missing role | `az search service update --auth-options aadOrApiKey --aad-auth-failure-mode http401WithBearerChallenge`; roles |
| Vector field dimension mismatch on upload | Index dimensions ≠ embedding model output | Use 3072 for `text-embedding-3-large`; recreate index if wrong |
| Can't change Search tier | Tier is fixed at creation | New service + re-ingest |
| Blob 403 with `az storage ... --auth-mode login` | No Storage Blob Data role | Assign *Storage Blob Data Contributor*; wait |
| `PublicAccessNotPermitted` | Trying to make a container public | Don't; use user delegation SAS |
| `ContainerAppConsoleLogs_CL` not found | No app has logged yet, or logs go via diagnostic settings to differently named tables | Wait for an app to run; check `properties.appLogsConfiguration` |
| ACA env creation fails `MissingSubscriptionRegistration` | `Microsoft.App` / `Microsoft.OperationalInsights` not registered | `az provider register ... --wait` |
| Image pull failure in ACA | AcrPull missing or `--registry-identity` not set | Skill 3; `azure-deploy` skill troubleshooting |
| Monthly bill higher than expected | Search Basic + provisioned Cosmos always on | Section 4.1 levers; budget alerts |

---

## 8. Self-check quiz

1. Which CodeGuardian components use Cosmos DB, AI Search and Blob Storage respectively?
2. What is the difference between a workspace's customer ID and its ARM resource ID, and which does the Container Apps environment need?
3. Why is only the orchestrator given external ingress?
4. Why tag images with the git commit rather than `latest`?
5. What do replicas and partitions in AI Search give you?
6. What does `--auth-options aadOrApiKey` change, and why does CodeGuardian need it?
7. Define a logical partition. Why is `/repo` a good partition key here?
8. What is a request unit, and roughly what does a 1 KB point read cost?
9. Name the Cosmos throughput modes and one trade-off of serverless.
10. Why is a user delegation SAS better than an account SAS for report links?
11. Which Phase 1 resource is usually the largest fixed cost in dev, and how can you reduce it?
12. Why must Cosmos queries use parameters?
13. What does the verification checklist prove that `provision.sh`'s "Done" message does not?

<details><summary>Answers</summary>

1. Cosmos: validator (feedback), orchestrator (runs, checkpoints), pr-gate (override records), memory tagging. Search: RAG retrieval for scanner/validators, ingest, semantic memory. Blob: report agent/orchestrator storing HTML/PDF/JSON reports.
2. Customer ID is the workspace GUID used by agents and queries; the ARM ID is the management path. The environment needs the customer ID (plus the shared key, as in `provision.sh`).
3. Only it must receive GitHub webhooks and API calls; everything else is reached internally (rule 9: least privilege, smaller attack surface).
4. Traceability to source, immutability, and easy rollback; `latest` is ambiguous and mutable.
5. Partitions: more storage and indexing throughput. Replicas: more query throughput and availability (SLA).
6. It enables Entra ID tokens alongside keys; without it `DefaultAzureCredential` can't access Search.
7. All items sharing one partition key value, stored together. CodeGuardian queries per repository, so most operations stay in one partition.
8. A normalised cost unit for Cosmos operations; about 1 RU.
9. Manual provisioned, autoscale, serverless (plus free tier as an account discount). Serverless must be chosen at creation and is single-region with per-container limits.
10. It's signed with an Entra-derived key, is scoped and time-limited, can be revoked, and works with shared-key access disabled; an account SAS depends on the account key.
11. AI Search Basic. Delete it during long breaks and rebuild the index with the ingest script.
12. To prevent query injection, the same class of bug CodeGuardian detects.
13. That each resource exists with the right settings (partition keys, auth modes, no public access, RBAC mode), and that the data plane actually works with your identity, since `|| true` could have hidden failures.
</details>

---

## 9. Interview / design-review questions

**Q1. Why Cosmos DB for memory instead of Azure SQL or just Blob files?**
<details><summary>Model answer</summary>

The data is JSON-shaped (findings mirror the Pydantic `Finding` model), the access pattern is per repository (a natural partition key), most reads are point lookups by fingerprint, and the schema evolves as the project grows. Cosmos gives schemaless documents, cheap point reads, Entra ID data-plane RBAC and serverless pricing for dev. LangGraph also has checkpointer integrations for document stores. Azure SQL would work too (relational reporting is nicer) but needs schema migrations. Blob alone would make "have we seen this fingerprint?" and feedback queries awkward and racy. Reports are large, immutable artefacts, so they go to Blob, and Cosmos stores the metadata and links.
</details>

**Q2. The knowledge index and the semantic memory index: same index or separate? Why?**
<details><summary>Model answer</summary>

Separate, as the design specifies. They have different lifecycles (knowledge is rebuilt from curated sources by an ingest job; memory grows at runtime from confirmed findings), different trust levels (curated guidance vs derived from scanned, untrusted repositories), different access (runtime needs read on knowledge, write on memory) and different retention. Mixing them risks repository-derived text being retrieved as if it were authoritative guidance, which is a prompt-injection path. Separate indexes allow separate permissions and filters.
</details>

**Q3. How would you make the data tier private for a production deployment?**
<details><summary>Model answer</summary>

Create a VNet-integrated Container Apps environment (internal, or external only for the orchestrator behind a WAF/Front Door). Add private endpoints for Cosmos, Search, Storage, Key Vault, Azure OpenAI and ACR (Premium), with private DNS zones linked to the VNet, and disable public network access on each service. Keep Entra-only auth. Note that this must be designed in, not retrofitted: the environment's network mode is fixed at creation, and portal tools such as Data Explorer then need network access from an admin network. Verify with the same checklist from inside the VNet.
</details>

**Q4. Your Cosmos bill jumps after you add a dashboard. What happened, and what do you change?**
<details><summary>Model answer</summary>

The dashboard likely runs cross-partition aggregate queries (e.g. findings by CWE across all repos) frequently, fanning out across all partitions and consuming many RUs, possibly on fully indexed large text fields. Fix: move analytics off the operational store (emit metrics/events to Log Analytics/App Insights, which Phase 13 already uses for the workbook), or maintain pre-aggregated documents via the change feed. Tune the indexing policy to exclude large fields like `evidence`, and measure request charges per query before and after.
</details>

**Q5. A reviewer asks: "What stops a report link from leaking findings to the internet?" Answer.**
<details><summary>Model answer</summary>

The storage account disallows public blob access, so there are no anonymous URLs. Services authenticate with managed identity and RBAC. Links given to humans are short-lived, read-only user delegation SAS tokens scoped to a single blob, which can be revoked by revoking user delegation keys, or links served through the orchestrator's authenticated endpoint. Shared-key access can be disabled entirely so no account-key SAS can exist. Reports mask secrets found by Gitleaks (rule 5). Storage diagnostic logs record reads for audit.
</details>

**Q6. What would you put in Bicep first if you replaced `provision.sh`, and why?**
<details><summary>Model answer</summary>

The parts where the script is weakest: Cosmos (account mode, database, containers with partition keys and throughput, data-plane role assignments), Storage (container, public access, shared-key policy), Search (auth options) and all RBAC assignments. Those are where `|| true` hides failures and where drift matters most. Declarative templates make settings explicit, previewable with `what-if`, and identical across environments. The slow, stable pieces (Log Analytics, Container Apps environment, ACR) follow next, and app deployments stay in a separate template or pipeline stage because they change on every commit.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Azure Monitor** | Azure's monitoring platform (metrics, logs, alerts). |
| **Log Analytics workspace** | A log store queried with KQL. |
| **KQL** | Kusto Query Language: `Table \| where \| project \| summarize`. |
| **Customer ID** | A workspace's GUID used by agents and queries. |
| **Container image / container** | Packaged file system and metadata / a running instance of it. |
| **ACR** | Azure Container Registry, a private image registry. |
| **Repository / tag** | Image name / version label within a registry. |
| **`az acr build`** | Build an image in Azure from a local context. |
| **Container Apps environment** | A shared boundary (network, logs, DNS) for container apps. |
| **Ingress (external/internal)** | Whether an app is reachable from the internet or only inside the environment. |
| **Revision** | An immutable snapshot of a container app's configuration. |
| **Azure AI Search** | Managed search engine with keyword, vector and hybrid search. |
| **Index / document / field** | Search schema / record / attribute. |
| **Replica / partition / search unit** | Query copy / storage shard / billing unit (replicas × partitions). |
| **Hybrid search** | Keyword plus vector results merged (RRF). |
| **Cosmos DB for NoSQL** | Document database queried with a SQL-like language. |
| **Account / database / container / item** | Cosmos hierarchy. |
| **Partition key / logical partition** | Path that groups items / all items with one key value. |
| **Request unit (RU)** | Normalised cost of a Cosmos operation. |
| **Serverless / provisioned / autoscale** | Cosmos throughput models. |
| **Consistency level** | Trade-off between freshness and performance; default Session. |
| **Storage account** | Namespace for Blob, Queue, Table and File services. |
| **Blob / container** | A stored object / a group of blobs. |
| **LRS / ZRS / GRS** | Local, zone and geo redundancy. |
| **User delegation SAS** | Time-limited URL signature derived from Entra ID credentials. |
| **Shared key** | Storage account key auth; disable it for Entra-only access. |
| **Private endpoint** | A private IP in your VNet for a PaaS service. |

---

## 11. Further reading (official documentation)

- Log Analytics workspace overview: https://learn.microsoft.com/azure/azure-monitor/logs/log-analytics-workspace-overview
- KQL overview: https://learn.microsoft.com/kusto/query/
- Monitor logs in Azure Container Apps with Log Analytics: https://learn.microsoft.com/azure/container-apps/log-monitoring
- Azure Container Apps overview: https://learn.microsoft.com/azure/container-apps/overview
- Container Apps environments: https://learn.microsoft.com/azure/container-apps/environment
- Ingress in Azure Container Apps: https://learn.microsoft.com/azure/container-apps/ingress-overview
- Azure Container Registry introduction: https://learn.microsoft.com/azure/container-registry/container-registry-intro
- ACR Tasks quick build (`az acr build`): https://learn.microsoft.com/azure/container-registry/container-registry-tutorial-quick-task
- Azure AI Search overview: https://learn.microsoft.com/azure/search/search-what-is-azure-search
- Choose a tier and capacity: https://learn.microsoft.com/azure/search/search-sku-tier
- Service limits for tiers: https://learn.microsoft.com/azure/search/search-limits-quotas-capacity
- Vector search overview: https://learn.microsoft.com/azure/search/vector-search-overview
- Azure Cosmos DB for NoSQL: https://learn.microsoft.com/azure/cosmos-db/nosql/
- Partitioning and horizontal scaling: https://learn.microsoft.com/azure/cosmos-db/partitioning-overview
- Request units: https://learn.microsoft.com/azure/cosmos-db/request-units
- Serverless in Cosmos DB: https://learn.microsoft.com/azure/cosmos-db/serverless
- Consistency levels: https://learn.microsoft.com/azure/cosmos-db/consistency-levels
- Azure Cosmos DB Python SDK: https://learn.microsoft.com/python/api/overview/azure/cosmos-readme
- Storage account overview: https://learn.microsoft.com/azure/storage/common/storage-account-overview
- Blob storage introduction: https://learn.microsoft.com/azure/storage/blobs/storage-blobs-introduction
- Create a user delegation SAS (Python): https://learn.microsoft.com/azure/storage/blobs/storage-blob-user-delegation-sas-create-python
- Azure Storage Blob Python SDK: https://learn.microsoft.com/python/api/overview/azure/storage-blob-readme
- Azure AI Search Python SDK: https://learn.microsoft.com/python/api/overview/azure/search-documents-readme
- Azurite emulator: https://learn.microsoft.com/azure/storage/common/storage-use-azurite
- Azure pricing calculator: https://azure.microsoft.com/pricing/calculator/

---

## 12. Next step

Phase 1 is complete when the checklist in section 5.5 is green. Continue with the **Phase 2 (project skeleton) guides** in the `study/` folder, where you set up the virtual environment, the `common/` package (Finding schema, config loader, logging) and pre-commit hooks. To review Phase 1, return to [Skill 1](phase1_skill1_azure_fundamentals_and_cli.md).
