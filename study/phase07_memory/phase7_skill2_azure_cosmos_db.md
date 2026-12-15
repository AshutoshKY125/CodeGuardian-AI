# Phase 7 · Skill 2: Azure Cosmos DB for NoSQL

| | |
|---|---|
| **Where this is used in CodeGuardian** | Phase 1 (`infra/provision.sh` creates the account, the `codeguardian` database and the `findings`, `feedback` and `runs` containers with partition key `/repo`, and grants the managed identity the data-plane role), Phase 7 (`common/storage.py`: `CosmosMemoryStore` + `InMemoryMemoryStore`, which you will build), Phase 8 (`runs` documents for `GET /scans/{id}`, optional Cosmos-backed checkpointer), Phase 10 (override audit records), Phase 12 (managed identity, keys disabled). Config keys: `COSMOS_ENDPOINT`, `COSMOS_DB`, optional `COSMOS_KEY` (local only). Client factory: `common/azure_clients.py::cosmos_client()` |
| **Prerequisites** | [Agent memory design](phase7_skill1_agent_memory_design.md), [Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [Azure data and platform services](../phase01_azure_foundation/phase1_skill4_azure_data_and_platform_services.md), [00 · Resources setup §5](../00_resources_setup.md) |
| **Estimated study time** | 6–8 hours |

**Learning objectives.** By the end of this guide you can:

1. Explain the Cosmos DB resource model (account → database → container → item) and what `id` and the partition key do.
2. Choose a partition key and justify `/repo` for CodeGuardian.
3. Estimate cost in Request Units (RU) and choose between serverless and provisioned throughput.
4. Pick a consistency level and explain "session" consistency.
5. Use the `azure-cosmos` Python SDK: connect with `DefaultAzureCredential` or a key; create, upsert, read, patch and query items with parameters; run cross-partition queries; use the async client.
6. Configure indexing policy and TTL, and use ETags for optimistic concurrency.
7. Grant data-plane RBAC, run the local emulator on Windows, and build a tested repository layer with a fake.

---

## 1. Why this skill exists

CodeGuardian must remember findings, human feedback and scan runs across scans, containers and restarts (see the previous guide). That needs a database that:

- stores **JSON documents** whose shape will evolve (you will add fields to `Finding` over time);
- answers **"everything for repo X"** quickly and cheaply;
- works with **managed identity**, so there are no passwords in containers;
- costs almost nothing when idle, because a capstone project scans a few times a day.

Azure Cosmos DB for NoSQL fits. It is a globally distributed, multi-model database service. The "NoSQL" API (formerly called the "SQL API" or "Core API") stores JSON documents and queries them with a SQL-like language.

A mental model: **a filing cabinet in a warehouse.**

```
 Account  (the warehouse: one endpoint URL, keys, RBAC, regions, consistency)
 └── Database "codeguardian"  (a room)
     ├── Container "findings"  (a filing cabinet; partition key = /repo)
     │    ├── drawer "acme/shop"     <- logical partition: all items with repo = "acme/shop"
     │    │     ├── item id=3f2a…  {"repo":"acme/shop","status":"open",...}
     │    │     └── item id=9b71…
     │    └── drawer "acme/billing"
     ├── Container "feedback"  (partition key = /repo)
     └── Container "runs"      (partition key = /repo)
```

- Each **item** (document) is found instantly if you know its **drawer** (partition key value) and its **label** (`id`). That is a *point read*, the cheapest operation.
- Looking through one drawer is a *single-partition query*. It is cheap.
- Looking through every drawer is a *cross-partition query*. It works, but it costs more and gets slower as the cabinet grows.
- The warehouse staff move drawers between physical shelves (**physical partitions**) as data grows. You never manage that yourself, but your choice of drawer label decides whether the load spreads evenly.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 The resource model

| Resource | What it is | CodeGuardian |
|---|---|---|
| **Account** | Top-level resource with a URI like `https://cosmos-codeguard4821.documents.azure.com:443/`. Holds keys, RBAC, regions and the default consistency level. | `cosmos-codeguard<suffix>` from `infra/provision.sh` |
| **Database** | A namespace for containers. Can optionally share throughput between containers. | `codeguardian` (`COSMOS_DB`) |
| **Container** | Holds items. Has a **partition key path**, an indexing policy, optional TTL, and (in provisioned mode) throughput. | `findings`, `feedback`, `runs` |
| **Item** | A JSON document, at most **2 MB**. Must have a string `id`. | One finding state, one feedback decision, one run |

Look at what `infra/provision.sh` already created:

```bash
az cosmosdb sql database create -g "$RG" -a "$COSMOS" -n "$COSMOS_DB" -o none 2>/dev/null || true
for c in findings feedback runs; do
  az cosmosdb sql container create -g "$RG" -a "$COSMOS" -d "$COSMOS_DB" -n "$c" \
    --partition-key-path /repo -o none 2>/dev/null || true
done
```

Check it from PowerShell (replace the names with yours):

```powershell
az cosmosdb sql container list -g rg-codeguardian-dev -a cosmos-codeguard<suffix> -d codeguardian --query "[].{name:name, pk:resource.partitionKey.paths[0], ttl:resource.defaultTtl}" -o table
```

Expected output:

```
Name      Pk     Ttl
--------  -----  -----
feedback  /repo
findings  /repo
runs      /repo
```

### 2.2 Items are JSON, plus system properties

When you write this item:

```json
{ "id": "scan-7c1e2a9b40d1", "repo": "acme/shop", "status": "queued" }
```

and read it back, Cosmos adds **system properties** that start with an underscore:

```json
{
  "id": "scan-7c1e2a9b40d1", "repo": "acme/shop", "status": "queued",
  "_rid": "xYZ...AA==", "_self": "dbs/.../docs/...", "_etag": "\"0b00a1c2-0000-0d00-0000-675d...\"",
  "_attachments": "attachments/", "_ts": 1765700000
}
```

- `_etag` changes on every write. You use it for optimistic concurrency (Level 2).
- `_ts` is the last-modified time in Unix seconds. TTL counts from it.
- Hide the underscore fields from API responses. The FastAPI guide strips them.

Rules for `id`: it is a string, unique **within a logical partition** (two items may share an `id` if their partition key values differ), at most 1,023 bytes, and it must not contain `/`, `\`, `?` or `#`. CodeGuardian's ids are a SHA-256 hex fingerprint, a UUID, or `scan-<hex>`, all of which are safe. A repo name like `acme/shop` contains `/`, so it can **never** be an `id`. It is fine as a partition key *value*.

### 2.3 The partition key

Every container has a **partition key path**, for example `/repo`. Every item's value at that path decides which logical partition it lives in. The partition key is chosen when the container is created and **cannot be changed** later (you would have to create a new container and copy the data).

A good partition key:

1. **Appears in almost every query's filter** (so queries are single-partition);
2. **Has many distinct values** (so data and load spread out);
3. **Spreads writes evenly** (no single "hot" value taking all the traffic);
4. **Keeps each logical partition under 20 GB** (the hard limit per logical partition).

For CodeGuardian, `/repo` wins on (1): every memory operation is "for this repo". It is fine on (2) and (3) for a multi-repo service, and it easily meets (4), because no repo has 20 GB of findings. The weak spot is a single-repo capstone, where every item has the same value. That is acceptable at this scale, because one logical partition can still serve up to 10,000 RU/s.

Compare the alternatives:

| Candidate | Problem |
|---|---|
| `/id` | Great spread, but "all findings for repo X" becomes a cross-partition query every time. |
| `/scan_id` | Good for runs, but feedback and baseline lookups span scans, so they would always cross partitions. |
| `/severity` | Only 4 values, so it is hot and lopsided. |
| `/repo` | Matches the access pattern. ✔ |

### 2.4 Request Units (RU)

Cosmos measures every operation in **Request Units**: a blend of CPU, memory and IO. Rough figures to remember:

| Operation | Approximate cost |
|---|---|
| Point read of a 1 KB item (`read_item` with id + partition key) | **1 RU** |
| Write (create/upsert/replace) of a 1 KB item with default indexing | **~5–10 RU** |
| Single-partition query returning a few small items | **~3 RU and up** |
| Cross-partition query | per-partition cost × the number of physical partitions touched |

Bigger items, more indexed properties, and more results cost more. The SDK tells you the exact charge in the `x-ms-request-charge` response header (Level 2 shows how to read it).

### 2.5 Serverless versus provisioned throughput

| Mode | You pay for | Good for | Limits |
|---|---|---|---|
| **Serverless** | RUs actually consumed, plus storage | Spiky or low traffic, dev/test, this capstone | Single region. Per-container burst limits. Check current limits in the docs. |
| **Provisioned (manual)** | A fixed RU/s per hour (minimum 400 RU/s per container, or shared at database level) | Steady, predictable load | You pay even when idle. |
| **Provisioned (autoscale)** | Scales between 10% and 100% of a max RU/s, billed by the highest value each hour | Variable production load | Minimum max of 1,000 RU/s. |

The capacity mode is chosen when the **account** is created. [00 · Resources setup](../00_resources_setup.md) recommends **Serverless** in the portal. Note that `infra/provision.sh` runs `az cosmosdb create` *without* `--capabilities EnableServerless`, which creates a **provisioned** account, where each container gets its own throughput (typically 400 RU/s each). Check what you have:

```powershell
az cosmosdb show -g rg-codeguardian-dev -n cosmos-codeguard<suffix> --query "{caps:capabilities[].name, freeTier:enableFreeTier}" -o json
```

If `caps` contains `EnableServerless`, you are serverless. If not, check each container's throughput with `az cosmosdb sql container throughput show ...`, and consider the free-tier discount (one account per subscription) or recreating the account as serverless while it is still empty. Changing capacity mode later is restricted, so check the current docs before trying.

### 2.6 Consistency levels in one table

Cosmos replicates data. The **consistency level** says how fresh a read is guaranteed to be:

| Level | Guarantee | Typical use |
|---|---|---|
| Strong | Always the latest committed write | Financial ledgers. Highest latency and cost. |
| Bounded staleness | At most K versions or T seconds behind | Multi-region apps that need near-strong |
| **Session** (default) | Within one client session you always read your own writes, in order | Almost all apps, including CodeGuardian |
| Consistent prefix | Never see writes out of order, but may lag | Feeds, timelines |
| Eventual | Eventually converges; no ordering | Counters, likes |

With **session** consistency, the orchestrator that just upserted a finding will read it back immediately, because the SDK passes a session token automatically. Another container (for example the validator service) might see the change a few milliseconds later. In a single-region account with session consistency, this practically never matters.

### 2.7 First program: hello Cosmos

Make sure your `.env` has `COSMOS_ENDPOINT` and `COSMOS_DB`, and that you have the data-plane role (Level 3, or [00 · Resources setup §5](../00_resources_setup.md)). Then, in a scratch file `hello_cosmos.py` run from the repo root:

```python
# hello_cosmos.py: run with: python hello_cosmos.py
from common.azure_clients import cosmos_client
from common.config import get_settings

s = get_settings()
client = cosmos_client(s)  # COSMOS_KEY if set in .env, otherwise DefaultAzureCredential (az login)
runs = client.get_database_client(s.cosmos_db).get_container_client("runs")

doc = {"id": "hello-1", "repo": "demo/hello", "type": "run", "status": "queued"}
runs.upsert_item(doc)
print(runs.read_item(item="hello-1", partition_key="demo/hello")["status"])

for item in runs.query_items(
    query="SELECT c.id, c.status FROM c WHERE c.repo = @repo",
    parameters=[{"name": "@repo", "value": "demo/hello"}],
    partition_key="demo/hello",
):
    print(item)

runs.delete_item(item="hello-1", partition_key="demo/hello")
```

Expected output:

```
queued
{'id': 'hello-1', 'status': 'queued'}
```

Look at `common/azure_clients.py`, which already exists, to see how the client is built:

```python
def cosmos_client(s: Settings | None = None) -> CosmosClient:
    from azure.cosmos import CosmosClient

    s = s or get_settings()
    endpoint = _require(s.cosmos_endpoint, "COSMOS_ENDPOINT")
    cred = s.cosmos_key.get_secret_value() if s.cosmos_key else get_credential()
    return CosmosClient(endpoint, credential=cred)
```

The same `credential=` parameter accepts either a key string or a `TokenCredential` (`DefaultAzureCredential`). With no `COSMOS_KEY`, your `az login` identity is used locally and the managed identity is used in Azure. `COSMOS_KEY` is a `SecretStr`, so it never shows up in logs or `repr()`.

---

## 3. Level 2 · Working knowledge (intermediate)

> **Version note.** Code here was checked against `azure-cosmos` 4.17. The core methods (`create_item`, `upsert_item`, `read_item`, `replace_item`, `patch_item`, `query_items`, `delete_item`) have been stable across 4.x, but keyword arguments are added over time. Run `pip show azure-cosmos` and compare with the [SDK reference](https://learn.microsoft.com/python/api/overview/azure/cosmos-readme).

### 3.1 Clients, proxies and lifetimes

```python
from azure.cosmos import CosmosClient, PartitionKey

client = CosmosClient(url, credential=cred)  # one per process: holds connections and caches
db = client.get_database_client("codeguardian")  # a cheap proxy: no network call
findings = db.get_container_client("findings")  # a cheap proxy: no network call
```

**Create the `CosmosClient` once per process and reuse it.** It is thread-safe and keeps a connection pool and routing caches. Creating one per request is a classic performance bug (slow, and it can exhaust sockets). In FastAPI, create it in the lifespan handler (see the next guide).

### 3.2 CRUD operations

```python
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,  # 412: ETag precondition failed
    CosmosHttpResponseError,  # base class: .status_code
    CosmosResourceExistsError,  # 409: id already exists in this partition
    CosmosResourceNotFoundError,  # 404
)

doc = {"id": "fb-1", "repo": "acme/shop", "type": "feedback", "decision": "fixed"}

findings.create_item(doc)  # insert; raises CosmosResourceExistsError if the id exists
findings.upsert_item(doc)  # insert or replace the whole document
findings.replace_item(item="fb-1", body={**doc, "decision": "false_positive"})  # must exist (404 otherwise)
item = findings.read_item(item="fb-1", partition_key="acme/shop")  # point read
findings.delete_item(item="fb-1", partition_key="acme/shop")
```

When do you use which?

| Method | Semantics | CodeGuardian use |
|---|---|---|
| `create_item` | Fail if it exists | `feedback` (append-only: a duplicate id is a bug) |
| `upsert_item` | Create or overwrite | `findings` state, `runs` status updates |
| `replace_item` | Overwrite only if it exists, optionally only if unchanged (ETag) | Leases, counters |
| `patch_item` | Change selected fields server-side | `mark_fixed` (set `status`, `fixed_at`, `ttl`) |
| `read_item` | Point read by id + partition key | `finding_exists`, `get_run` when the repo is known |

### 3.3 Partial updates with `patch_item`

```python
findings.patch_item(
    item=fingerprint,
    partition_key="acme/shop",
    patch_operations=[
        {"op": "set", "path": "/status", "value": "fixed"},
        {"op": "set", "path": "/ttl", "value": 365 * 24 * 3600},
        {"op": "incr", "path": "/times_fixed", "value": 1},
    ],
)
```

Patch operations are `add`, `set`, `replace`, `remove`, `incr` and `move`. Patching avoids a read-modify-write round trip and the lost-update race that comes with it.

### 3.4 Queries, parameters and why you never build SQL with f-strings

The query language looks like SQL, but `c` is an alias for each item in the container:

```python
items = findings.query_items(
    query=(
        "SELECT c.fingerprint, c.severity, c.file_path FROM c "
        "WHERE c.repo = @repo AND c.status = @status AND c.severity IN ('critical', 'major') "
        "ORDER BY c.last_seen_at DESC"
    ),
    parameters=[
        {"name": "@repo", "value": "acme/shop"},
        {"name": "@status", "value": "open"},
    ],
    partition_key="acme/shop",
)
for it in items:  # an iterator: pages are fetched lazily as you iterate
    print(it)
```

**Always use `parameters`.** CodeGuardian is a security tool scanning for SQL injection, so it must not contain an injection itself. `f"... WHERE c.repo = '{repo}'"` with a crafted repo name could change the query. Ruff's `S608` rule (enabled in `pyproject.toml` through the `S` selection) flags string-built SQL for the same reason.

Useful query features:

```sql
SELECT VALUE COUNT(1) FROM c WHERE c.repo = @repo AND c.status = 'open'      -- scalar result
SELECT c.severity, COUNT(1) AS n FROM c WHERE c.repo = @repo GROUP BY c.severity
SELECT * FROM c WHERE ARRAY_CONTAINS(@fps, c.fingerprint)                    -- @fps is a list parameter
SELECT TOP 10 * FROM c WHERE c.repo = @repo ORDER BY c._ts DESC
SELECT * FROM c WHERE STARTSWITH(c.file_path, "app/")
```

### 3.5 Single-partition versus cross-partition queries

- `partition_key="acme/shop"` → the SDK sends the query to one partition. Cheapest.
- No partition key → a **cross-partition** (fan-out) query. Older SDK versions required `enable_cross_partition_query=True`. Recent versions allow it by default, but passing the flag documents your intent:

```python
items = runs.query_items(
    query="SELECT * FROM c WHERE c.id = @id",
    parameters=[{"name": "@id", "value": "scan-7c1e2a9b40d1"}],
    enable_cross_partition_query=True,
)
```

CodeGuardian has exactly one cross-partition query: `GET /scans/{scan_id}`, where the client knows only the scan id. That is acceptable because it is rare, the `id` property is indexed, and the `runs` container is small. If it ever got expensive, you would encode the repo into the URL (`GET /repos/{owner}/{name}/scans/{id}`) and do a point read.

### 3.6 Reading the RU charge

```python
def show_charge(headers, _body):
    print("RU:", headers.get("x-ms-request-charge"))


runs.read_item(item="hello-1", partition_key="demo/hello", response_hook=show_charge)
```

Do this in a notebook or scratch script for each of your queries during development, then put the significant numbers in your design note. (`response_hook` is available on most operations in recent 4.x versions. Check your version.)

### 3.7 Indexing policy

By default Cosmos **indexes every property** of every item. That makes any query possible, but every write pays to update all those index entries. CodeGuardian's `findings` items contain a nested `finding` object with long text (`evidence`, `explanation`, `suggested_fix`) that you never filter on. Exclude it to make writes cheaper:

```json
{
  "indexingMode": "consistent",
  "automatic": true,
  "includedPaths": [ { "path": "/*" } ],
  "excludedPaths": [
    { "path": "/finding/*" },
    { "path": "/\"_etag\"/?" }
  ],
  "compositeIndexes": [
    [ { "path": "/status", "order": "ascending" }, { "path": "/last_seen_at", "order": "descending" } ]
  ]
}
```

Save that as `infra/cosmos/findings-index.json` and apply it with:

```powershell
az cosmosdb sql container update -g rg-codeguardian-dev -a cosmos-codeguard<suffix> -d codeguardian -n findings --idx "@infra/cosmos/findings-index.json"
```

Notes:

- **Composite indexes** are required for `ORDER BY` over more than one property, and they help filters combined with sorting.
- Changing the indexing policy triggers a background re-index. Queries still work during it, but they may be slower.
- Do not exclude anything you filter or sort on (`repo`, `status`, `fingerprint`, `severity`, `rule_id`, `file_path`, `last_seen_at`).

### 3.8 Time to live (TTL)

TTL deletes items automatically after a number of seconds since their last write (`_ts`). It works in two layers:

| Container `defaultTtl` | Item `ttl` | Result |
|---|---|---|
| not set | ignored | Items never expire (**item `ttl` does nothing!**) |
| `-1` | not set | Never expires |
| `-1` | `31536000` | This item expires one year after its last write |
| `15552000` (180 days) | not set | Expires after 180 days |
| `15552000` | `-1` | This item never expires |

This catches many people: CodeGuardian's `mark_fixed` sets `ttl` on fixed findings, which **does nothing unless the container has TTL turned on**. Turn it on:

```powershell
# findings: per-item TTL only (open findings live forever, fixed ones expire after 1 year)
az cosmosdb sql container update -g rg-codeguardian-dev -a cosmos-codeguard<suffix> -d codeguardian -n findings --ttl -1
# runs: expire after 180 days
az cosmosdb sql container update -g rg-codeguardian-dev -a cosmos-codeguard<suffix> -d codeguardian -n runs --ttl 15552000
# feedback: no TTL (it is the audit trail)
```

TTL deletion uses leftover RUs in the background and costs you nothing extra in provisioned mode. On serverless it consumes RUs like a delete.

### 3.9 Optimistic concurrency with ETags

Two writers read the same document, both change it, and both write it back. The second write silently overwrites the first: a **lost update**. ETags prevent this:

```python
from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosAccessConditionFailedError

doc = runs.read_item(item="lease-acme-shop", partition_key="acme/shop")
doc["holder"] = "scan-123"
try:
    runs.replace_item(
        item=doc["id"],
        body=doc,
        etag=doc["_etag"],
        match_condition=MatchConditions.IfNotModified,  # only if nobody changed it since my read
    )
except CosmosAccessConditionFailedError:  # HTTP 412
    print("someone else changed it first: re-read and decide again")
```

CodeGuardian uses this for an optional **per-repo scan lease**, so only one full scan per repo updates the baseline at a time (Exercise 5).

### 3.10 Transactional batches

Operations on items **in the same logical partition** can be grouped into one atomic batch (up to 100 operations). Either all succeed or none do:

```python
ops = [("upsert", (doc,)) for doc in finding_docs[:100]]
results = findings.execute_item_batch(batch_operations=ops, partition_key="acme/shop")
```

This fits CodeGuardian because a scan's findings share one partition (`/repo`). It is fewer round trips and all-or-nothing. If any operation fails, the SDK raises `CosmosBatchOperationError`. Batches across partitions are not possible.

### 3.11 The async client

For async code (FastAPI `async def` endpoints, async LangGraph nodes) use the async client with the **async** credential:

```python
import asyncio

from azure.cosmos.aio import CosmosClient
from azure.identity.aio import DefaultAzureCredential


async def main(endpoint: str) -> None:
    async with DefaultAzureCredential() as cred, CosmosClient(endpoint, credential=cred) as client:
        runs = client.get_database_client("codeguardian").get_container_client("runs")
        await runs.upsert_item({"id": "hello-async", "repo": "demo/hello", "status": "ok"})
        async for item in runs.query_items(  # note: NOT awaited; iterate with "async for"
            query="SELECT * FROM c WHERE c.repo = @r",
            parameters=[{"name": "@r", "value": "demo/hello"}],
            partition_key="demo/hello",
        ):
            print(item["id"])


asyncio.run(main("https://<cosmos-name>.documents.azure.com:443/"))
```

Rules: use `azure.identity.aio.DefaultAzureCredential` (the sync one does not work with the async client), close both (the `async with` does it), and never mix the sync client into `async def` code paths (it blocks the event loop; see [Async Python](../phase08_langgraph/phase8_skill3_async_python.md)). CodeGuardian's Phase 7 store is **synchronous** for simplicity. FastAPI runs plain `def` endpoints in a thread pool, so that is safe.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Data-plane RBAC (keyless access)

Cosmos DB has **two** permission systems:

| Plane | Controls | How you grant it |
|---|---|---|
| **Control plane** (Azure Resource Manager) | Create or delete accounts, databases, containers; change throughput, indexing, TTL | Normal Azure RBAC (`az role assignment create`, IAM blade), e.g. "Cosmos DB Operator" |
| **Data plane** | Read and write items, run queries | **Cosmos-specific** role assignments: `az cosmosdb sql role assignment create` |

Built-in data-plane roles:

| Role | Definition id |
|---|---|
| Cosmos DB Built-in Data Reader | `00000000-0000-0000-0000-000000000001` |
| Cosmos DB Built-in Data Contributor | `00000000-0000-0000-0000-000000000002` |

`infra/provision.sh` already grants the managed identity the contributor role at scope `/` (the whole account):

```bash
az cosmosdb sql role assignment create -g "$RG" -a "$COSMOS" --scope "/" \
  --principal-id "$PID" --role-definition-id 00000000-0000-0000-0000-000000000002 -o none 2>/dev/null || true
```

Grant yourself the same role for local development (PowerShell):

```powershell
$me = az ad signed-in-user show --query id -o tsv
az cosmosdb sql role assignment create -g rg-codeguardian-dev -a cosmos-codeguard<suffix> --scope "/" --principal-id $me --role-definition-id 00000000-0000-0000-0000-000000000002
```

Important consequences:

- Granting "Contributor" in the IAM blade does **not** give data access. You will get `403 Forbidden ... does not have required RBAC permissions`.
- Data-plane roles **cannot create databases or containers**. Code that calls `create_database_if_not_exists` or `create_container_if_not_exists` fails with 403 under managed identity. Create containers in infrastructure scripts, as `provision.sh` does, and only *get* them in application code. (Some libraries, such as the LangGraph Cosmos checkpointer in the next phase, call `create_container_if_not_exists`. Pre-create their container so the call only reads.)
- **Least privilege:** narrow the scope to a database or a container, e.g. `--scope "/dbs/codeguardian/colls/feedback"`. The validator agent needs only *Data Reader* on `feedback`.
- **Production:** disable key auth entirely, so a leaked key is useless: `az cosmosdb update -g <rg> -n <account> --disable-local-auth true`. Do this only after every service uses managed identity. (Your local `COSMOS_KEY` stops working too, so use `az login` instead.)
- Role assignments can take a few minutes to apply.

### 4.2 Throttling (429) and retries

If you exceed the provisioned RU/s (or a serverless burst limit), Cosmos returns **429 Too Many Requests** with a `x-ms-retry-after-ms` header. The Python SDK **retries 429s automatically** (by default up to 9 times, waiting up to 30 seconds in total) before raising `CosmosHttpResponseError` with `status_code == 429`. Therefore:

- Occasional 429s in metrics are normal. Repeated 429 errors reaching your code mean under-provisioning or a hot partition.
- Do not wrap Cosmos calls in your own aggressive retry loop on top of the SDK's, because the retries multiply.
- In a scan, memory writes are a few hundred operations at most. If you see throttling, batch them (3.10) and spread them out instead of firing them all in parallel.

Other transient errors (408 timeout, 503) are also retried by the SDK for reads. For writes, only idempotent operations are safe to retry. `upsert_item` is idempotent. `create_item` on a retry may raise 409 if the first attempt actually succeeded. In `add_feedback`, treat a 409 on retry as success only if the stored record is identical.

### 4.3 Failure modes and fail-closed

How should CodeGuardian behave when Cosmos is down?

| Operation | On failure | Why |
|---|---|---|
| Load feedback (before validation) | **Fail the scan** (BLOCK in PR mode) | Proceeding without feedback is safe for security, because it would show *more* findings, but it makes reports noisy and inconsistent. The stricter project rule "error → fail closed" applies. |
| Save findings or diff | Fail the scan | Without the baseline the report cannot show new/existing/fixed honestly. |
| Save the `runs` status | Retry, then log an error. The graph's checkpointer still holds the truth. | The status is a mirror, not the source of truth for the decision. |
| Feedback API write | Return 503 to the user | They can try again. Never pretend it was saved. |

Never catch `CosmosHttpResponseError` and carry on as if nothing happened.

### 4.4 Security checklist

- Keyless: managed identity in Azure, `az login` locally. `COSMOS_KEY` only in `.env`, which is gitignored, and only if you must.
- Disable local (key) auth in production.
- Least-privilege data roles per service, scoped to containers.
- Network: for a hardened deployment, use a private endpoint or restrict the firewall to the Container Apps environment's outbound IPs. For the capstone, public access with Entra ID auth is acceptable.
- Parameterised queries only.
- Mask secrets before writing evidence.
- Enable **continuous backup** (point-in-time restore) for the account if the feedback audit trail matters: `az cosmosdb update ... --backup-policy-type Continuous` (check the current CLI flags and tiers).
- Diagnostic settings: send `DataPlaneRequests` to Log Analytics to audit who read and wrote what.

### 4.5 Performance and cost engineering

- **Point reads beat queries.** If you know `id` + partition key, use `read_item` (1 RU) instead of `SELECT * WHERE c.id = ...` (about 3 RU).
- **Project only what you need.** `SELECT c.fingerprint, c.status` returns less data and costs fewer RUs than `SELECT *`.
- **Exclude long text from the index** (3.7).
- **Batch writes** within a partition (3.10).
- **Keep items small.** Store reports in Blob Storage and their URL in Cosmos.
- **Estimate:** a scan with 100 findings ≈ 1 query (~5 RU) + 100 reads (~100 RU) + 100 upserts (~1,000 RU) ≈ 1,100 RU. Serverless pricing is quoted per million RUs, so even 100 scans per day costs only cents. Verify with the [Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/) for your region.
- **Provisioned trap:** three containers at 400 RU/s each in manual mode cost money every hour, even when idle. For dev, prefer serverless or the free tier, and delete the resource group when you are done (Phase 14).

### 4.6 Hierarchical partition keys (awareness)

For very large tenants you can use up to three levels, e.g. `/repo` then `/file_dir`, so that one big repo spreads over several physical partitions while queries by repo still target a subset. Not needed for CodeGuardian, but a good answer when an interviewer asks "what if one repo is enormous?"

### 4.7 Testing strategy

| Layer | Test with | What it proves |
|---|---|---|
| Memory logic (`common/memory.py`) | Pure unit tests | Decisions are right |
| Orchestrator use (`remember_scan`) | `InMemoryMemoryStore` fake | Glue code is right |
| `CosmosMemoryStore` call shapes | `unittest.mock` container | Partition keys and parameters are passed |
| `CosmosMemoryStore` against a real engine | Emulator or dev account, marked `@pytest.mark.integration` | Queries actually work |

The fake must **behave like the real store** for everything your code relies on (409 on duplicate create, the `status` filter, repo scoping). When you find a difference, fix the fake and add a test.

### 4.8 The local emulator on Windows

The Azure Cosmos DB emulator runs the NoSQL API locally, so you can develop with no Azure costs:

1. Install it from Microsoft Learn ("Install and use the Azure Cosmos DB emulator"; the Windows installer is linked there). It runs at `https://localhost:8081/`, and its Data Explorer is at `https://localhost:8081/_explorer/index.html`.
2. The emulator uses one **well-known, publicly documented key** (shown on the Data Explorer page and in the docs). Put it in `.env` as `COSMOS_KEY=<emulator key from the docs>` and set `COSMOS_ENDPOINT=https://localhost:8081/`. It is not a secret, but keep the habit of leaving it out of code.
3. The emulator does **not** support Entra ID data-plane RBAC, so you must use the key there.
4. TLS: the emulator uses a self-signed certificate that the installer adds to the Windows certificate store. Python's `requests`/`certifi` stack does not use that store, so you may get `SSL: CERTIFICATE_VERIFY_FAILED`. For **local emulator only**, you can pass `connection_verify=False` to `CosmosClient`. Never do this against Azure. The cleaner alternative is exporting the emulator certificate and pointing `REQUESTS_CA_BUNDLE` or `SSL_CERT_FILE` at it.
5. Create the database and containers in the emulator yourself (the Data Explorer, or `client.create_database_if_not_exists(...)` in a setup script, which works because the key is a master key).

A Linux container image of the emulator also exists (see the emulator docs) if you prefer Docker Desktop. Its feature set differs from the Windows emulator, so check the docs for supported features.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** Code below was tested with `azure-cosmos` 4.17 call signatures and pytest against the repo's `common/models.py`.

### 5.1 Container design and example documents

All three containers use partition key `/repo`, with a lowercase `owner/name` value. Every document has a `type` field, so you can later store more than one kind of document in a container without confusion.

**`findings`**: one document per (repo, fingerprint), holding the *current state* of that finding.

```json
{
  "id": "3f2a9c...e1",
  "repo": "acme/shop",
  "type": "finding",
  "fingerprint": "3f2a9c...e1",
  "status": "open",
  "rule_id": "bandit:B608",
  "file_path": "app/db.py",
  "severity": "critical",
  "category": "vulnerability",
  "first_seen_scan": "scan-1a2b3c4d5e6f",
  "first_seen_at": "2026-12-01T09:00:00+00:00",
  "last_seen_scan": "scan-7c1e2a9b40d1",
  "last_seen_at": "2026-12-14T09:00:00+00:00",
  "times_seen": 5,
  "reopened": false,
  "finding": { "id": "CG-0003", "category": "vulnerability", "severity": "critical", "title": "SQL injection through string-formatted query", "file_path": "app/db.py", "start_line": 42, "end_line": 42, "evidence": "cur.execute(f\"SELECT * FROM users WHERE id={uid}\")", "explanation": "...", "rule_id": "bandit:B608", "cwe": "CWE-89", "owasp": "A03:2021 Injection", "suggested_fix": "...", "confidence": 0.93, "validated": true }
}
```

When a full scan no longer sees it: `status: "fixed"`, `fixed_in_scan`, `fixed_at`, and `ttl: 31536000`.

**`feedback`**: one document per decision, append-only.

```json
{
  "id": "6d0f6c1e-3e1b-4a53-9a7e-8b5e2f0c9d11",
  "repo": "acme/shop",
  "type": "feedback",
  "fingerprint": "3f2a9c...e1",
  "decision": "false_positive",
  "reason": "Table name comes from the ReportKind enum; no user input reaches this query.",
  "user": "alice@contoso.com",
  "created_at": "2026-12-14T10:15:00+00:00",
  "expires_at": null
}
```

**`runs`**: one document per scan.

```json
{
  "id": "scan-7c1e2a9b40d1",
  "repo": "acme/shop",
  "type": "run",
  "ref": "main",
  "mode": "full",
  "status": "completed",
  "created_at": "2026-12-14T09:00:00+00:00",
  "updated_at": "2026-12-14T09:03:12+00:00",
  "decision": null,
  "report_status": "approved",
  "counts": { "new": 2, "existing": 14, "fixed": 1, "suppressed": 3, "critical": 1, "major": 4 },
  "report_url": "https://<storage>.blob.core.windows.net/reports/acme/shop/scan-7c1e2a9b40d1.html",
  "tool_versions": { "bandit": "1.8.x", "semgrep": "1.x" },
  "errors": []
}
```

Phase 10 adds override records (`type: "override"`, with `pr`, `user`, `reason`, `timestamp` and `findings_fingerprints`), as the `pr-gate-policy` skill requires.

Infrastructure follow-ups to run once (PowerShell):

```powershell
$RG="rg-codeguardian-dev"; $ACC="cosmos-codeguard<suffix>"
az cosmosdb sql container update -g $RG -a $ACC -d codeguardian -n findings --ttl -1
az cosmosdb sql container update -g $RG -a $ACC -d codeguardian -n runs --ttl 15552000
az cosmosdb sql container update -g $RG -a $ACC -d codeguardian -n findings --idx "@infra/cosmos/findings-index.json"
```

Also add these lines to `infra/provision.sh` so the setup is repeatable (Phase 12 turns it into Bicep).

### 5.2 The repository layer: `common/storage.py`

```python
"""Persistence for long-term memory: a Protocol, a Cosmos implementation and an in-memory fake."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from common.memory import FeedbackRecord
from common.models import Finding

FIXED_TTL_SECONDS = 365 * 24 * 3600  # fixed findings are forgotten after a year


class MemoryStore(Protocol):
    def open_findings(self, repo: str) -> dict[str, dict[str, Any]]: ...
    def finding_exists(self, repo: str, fingerprint: str) -> bool: ...
    def upsert_finding_state(self, repo: str, scan_id: str, finding: Finding, now: datetime) -> None: ...
    def mark_fixed(self, repo: str, fingerprint: str, scan_id: str, now: datetime) -> None: ...
    def add_feedback(self, record: FeedbackRecord) -> None: ...
    def list_feedback(self, repo: str) -> list[FeedbackRecord]: ...
    def save_run(self, run: dict[str, Any]) -> None: ...
    def get_run(self, scan_id: str, repo: str | None = None) -> dict[str, Any] | None: ...


def _finding_doc(repo: str, scan_id: str, f: Finding, now: datetime, prev: dict | None) -> dict[str, Any]:
    return {
        "id": f.fingerprint,  # one document per (repo, fingerprint)
        "repo": repo,  # partition key
        "type": "finding",
        "fingerprint": f.fingerprint,
        "status": "open",
        "rule_id": f.rule_id,
        "file_path": f.file_path,
        "severity": f.severity.value,
        "category": f.category.value,
        "first_seen_scan": prev["first_seen_scan"] if prev else scan_id,
        "first_seen_at": prev["first_seen_at"] if prev else now.isoformat(),
        "last_seen_scan": scan_id,
        "last_seen_at": now.isoformat(),
        "times_seen": (prev.get("times_seen", 0) if prev else 0) + 1,
        "reopened": bool(prev and prev.get("status") == "fixed"),  # a regression
        "finding": f.model_dump(mode="json"),
    }


class CosmosMemoryStore:
    """Cosmos DB for NoSQL implementation. Containers are partitioned by /repo."""

    def __init__(self, client, database: str) -> None:
        db = client.get_database_client(database)
        self.findings = db.get_container_client("findings")
        self.feedback = db.get_container_client("feedback")
        self.runs = db.get_container_client("runs")

    def open_findings(self, repo: str) -> dict[str, dict[str, Any]]:
        items = self.findings.query_items(
            query="SELECT * FROM c WHERE c.repo = @repo AND c.status = 'open'",
            parameters=[{"name": "@repo", "value": repo}],
            partition_key=repo,  # single-partition query: cheap
        )
        return {d["fingerprint"]: d for d in items}

    def finding_exists(self, repo: str, fingerprint: str) -> bool:
        from azure.cosmos.exceptions import CosmosResourceNotFoundError

        try:
            self.findings.read_item(item=fingerprint, partition_key=repo)  # point read: 1 RU
            return True
        except CosmosResourceNotFoundError:
            return False

    def upsert_finding_state(self, repo: str, scan_id: str, finding: Finding, now: datetime) -> None:
        from azure.cosmos.exceptions import CosmosResourceNotFoundError

        try:
            prev = self.findings.read_item(item=finding.fingerprint, partition_key=repo)
        except CosmosResourceNotFoundError:
            prev = None
        # Replacing the whole document also drops any "ttl" set when it was marked fixed.
        self.findings.upsert_item(_finding_doc(repo, scan_id, finding, now, prev))

    def mark_fixed(self, repo: str, fingerprint: str, scan_id: str, now: datetime) -> None:
        self.findings.patch_item(
            item=fingerprint,
            partition_key=repo,
            patch_operations=[
                {"op": "set", "path": "/status", "value": "fixed"},
                {"op": "set", "path": "/fixed_in_scan", "value": scan_id},
                {"op": "set", "path": "/fixed_at", "value": now.isoformat()},
                {"op": "set", "path": "/ttl", "value": FIXED_TTL_SECONDS},
            ],
        )

    def add_feedback(self, record: FeedbackRecord) -> None:
        self.feedback.create_item(record.model_dump(mode="json"))  # create, never upsert: append-only

    def list_feedback(self, repo: str) -> list[FeedbackRecord]:
        items = self.feedback.query_items(
            query="SELECT * FROM c WHERE c.repo = @repo AND c.type = 'feedback'",
            parameters=[{"name": "@repo", "value": repo}],
            partition_key=repo,
        )
        return [FeedbackRecord.model_validate(i) for i in items]

    def save_run(self, run: dict[str, Any]) -> None:
        self.runs.upsert_item(run)

    def get_run(self, scan_id: str, repo: str | None = None) -> dict[str, Any] | None:
        from azure.cosmos.exceptions import CosmosResourceNotFoundError

        if repo:
            try:
                return self.runs.read_item(item=scan_id, partition_key=repo)
            except CosmosResourceNotFoundError:
                return None
        items = list(
            self.runs.query_items(
                query="SELECT * FROM c WHERE c.id = @id",
                parameters=[{"name": "@id", "value": scan_id}],
                enable_cross_partition_query=True,  # fan-out: fine for rare lookups
            )
        )
        return items[0] if items else None


class InMemoryMemoryStore:
    """Fake used by unit tests and by local runs without Azure. Same behaviour, no network."""

    def __init__(self) -> None:
        self.findings: dict[tuple[str, str], dict[str, Any]] = {}
        self.feedback: list[FeedbackRecord] = []
        self.runs: dict[str, dict[str, Any]] = {}

    def open_findings(self, repo: str) -> dict[str, dict[str, Any]]:
        return {fp: d for (r, fp), d in self.findings.items() if r == repo and d["status"] == "open"}

    def finding_exists(self, repo: str, fingerprint: str) -> bool:
        return (repo, fingerprint) in self.findings

    def upsert_finding_state(self, repo: str, scan_id: str, finding: Finding, now: datetime) -> None:
        prev = self.findings.get((repo, finding.fingerprint))
        self.findings[(repo, finding.fingerprint)] = _finding_doc(repo, scan_id, finding, now, prev)

    def mark_fixed(self, repo: str, fingerprint: str, scan_id: str, now: datetime) -> None:
        doc = self.findings[(repo, fingerprint)]
        doc.update(status="fixed", fixed_in_scan=scan_id, fixed_at=now.isoformat(), ttl=FIXED_TTL_SECONDS)

    def add_feedback(self, record: FeedbackRecord) -> None:
        if any(r.id == record.id for r in self.feedback):
            raise ValueError("conflict: id exists")  # mimic Cosmos 409
        self.feedback.append(record)

    def list_feedback(self, repo: str) -> list[FeedbackRecord]:
        return [r for r in self.feedback if r.repo == repo]

    def save_run(self, run: dict[str, Any]) -> None:
        self.runs[run["id"]] = dict(run)

    def get_run(self, scan_id: str, repo: str | None = None) -> dict[str, Any] | None:
        run = self.runs.get(scan_id)
        return dict(run) if run and (repo is None or run["repo"] == repo) else None
```

Walk-through of the important decisions:

- **Lazy `azure.cosmos` imports** inside methods mean the fake and the unit tests do not need the Azure SDK at import time. The same style is used in `common/azure_clients.py`.
- **`model_dump(mode="json")`** turns enums into strings and datetimes into ISO strings. Cosmos only stores JSON types, and passing a `datetime` object directly raises a serialisation error.
- **`FeedbackRecord.model_validate(i)`** on read validates what comes back from the database. Cosmos adds `_rid`, `_etag` and similar fields, and the `Settings`-style `extra="ignore"` default of Pydantic models ignores them.
- **`upsert_finding_state` reads before writing** to preserve `first_seen_*` and `times_seen`. That costs 1 RU per finding. An alternative is a `patch_item` with `incr` plus a `set` for the rest, falling back to `create_item` on 404.
- **`add_feedback` uses `create_item`**, so a duplicate id is an error, matching the append-only rule.

### 5.3 Wiring it up

In the orchestrator (built in the [FastAPI guide](phase7_skill3_fastapi.md)) the store is created once at startup:

```python
from common.azure_clients import cosmos_client
from common.storage import CosmosMemoryStore, InMemoryMemoryStore

store = (
    CosmosMemoryStore(cosmos_client(settings), settings.cosmos_db)
    if settings.cosmos_endpoint
    else InMemoryMemoryStore()  # local experiments without Azure; data is lost on restart
)
```

### 5.4 Tests

The behaviour tests from the previous guide (`tests/test_memory.py`) run against `InMemoryMemoryStore`. Add a **call-shape test** for the Cosmos implementation with a mock, so a refactor cannot silently drop the partition key:

```python
# tests/test_storage_cosmos.py
from unittest.mock import MagicMock

from common.storage import CosmosMemoryStore


def make_store():
    client = MagicMock()
    containers = {name: MagicMock(name=name) for name in ("findings", "feedback", "runs")}
    client.get_database_client.return_value.get_container_client.side_effect = containers.__getitem__
    return CosmosMemoryStore(client, "codeguardian"), containers


def test_open_findings_is_single_partition_and_parameterised():
    store, c = make_store()
    c["findings"].query_items.return_value = [{"fingerprint": "abc", "status": "open"}]
    assert store.open_findings("acme/shop") == {"abc": {"fingerprint": "abc", "status": "open"}}
    kwargs = c["findings"].query_items.call_args.kwargs
    assert kwargs["partition_key"] == "acme/shop"
    assert {"name": "@repo", "value": "acme/shop"} in kwargs["parameters"]
    assert "acme/shop" not in kwargs["query"]  # never interpolated into the SQL text


def test_feedback_is_created_not_upserted():
    from datetime import UTC, datetime

    from common.memory import FeedbackDecision, FeedbackRecord

    store, c = make_store()
    rec = FeedbackRecord(
        id="1",
        repo="acme/shop",
        fingerprint="f" * 64,
        decision=FeedbackDecision.FIXED,
        reason="fixed in PR #12",
        user="bob@contoso.com",
        created_at=datetime.now(UTC),
    )
    store.add_feedback(rec)
    c["feedback"].create_item.assert_called_once()
    c["feedback"].upsert_item.assert_not_called()
```

And an **integration test**, skipped unless you opt in:

```python
# tests/test_storage_integration.py
import os
import uuid
from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("COSMOS_IT"), reason="set COSMOS_IT=1 to run against Cosmos")


def test_roundtrip_against_real_cosmos():
    from common.azure_clients import cosmos_client
    from common.config import get_settings
    from common.storage import CosmosMemoryStore

    s = get_settings()
    store = CosmosMemoryStore(cosmos_client(s), s.cosmos_db)
    repo = f"it/{uuid.uuid4().hex[:8]}"  # a fresh partition per run
    store.save_run(
        {
            "id": "scan-it",
            "repo": repo,
            "type": "run",
            "status": "queued",
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    assert store.get_run("scan-it", repo=repo)["status"] == "queued"
```

Run the integration test with:

```powershell
$env:COSMOS_IT="1"; pytest -q tests/test_storage_integration.py; Remove-Item Env:COSMOS_IT
```

### 5.5 Checkpoint contribution

After Phase 7, open **Data Explorer** in the portal (or the emulator), select `findings`, and run:

```sql
SELECT c.status, COUNT(1) AS n FROM c WHERE c.repo = "acme/shop" GROUP BY c.status
```

After two identical scans you should see the open count unchanged and `times_seen` = 2 on each finding, which is evidence for the "second scan marks existing" checkpoint.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Explore with Data Explorer
**Goal:** get comfortable with items and system properties.
Insert three `runs` items for two different repos through Data Explorer. Run a single-partition query and a cross-partition query and compare the RU charge shown in "Query Stats".
**You're done when** you can explain why the cross-partition query costs more (or the same, on a tiny container with one physical partition).

<details><summary>Solution notes</summary>

On a small container there is only one physical partition, so both queries may cost about the same. The difference appears with many physical partitions, because a fan-out query pays per partition. That is why you design for single-partition queries *before* you need to.
</details>

### Exercise 2: SDK CRUD script
**Goal:** use every core method once.
Write `scratch/cosmos_crud.py` that creates a feedback item, tries to create it again (catch the 409), upserts a run, patches its status, reads it, queries by repo with parameters, and deletes everything it created. Print the RU charge of each step with `response_hook`.
**You're done when** the script runs twice in a row without errors and leaves no items behind.

<details><summary>Solution sketch</summary>

Use `uuid4()` ids, wrap the second `create_item` in `try/except CosmosResourceExistsError`, and use `finally:` blocks for the deletes. For `response_hook`, define `def hook(h, _): charges.append(float(h["x-ms-request-charge"]))`.
</details>

### Exercise 3: TTL experiment
**Goal:** see TTL rules in action.
In a test container (or the emulator) with `defaultTtl` unset, create an item with `"ttl": 10`. Wait 20 seconds and read it. Then set the container to `--ttl -1` and repeat.
**You're done when** you can state the TTL table from Level 2 from memory.

<details><summary>Answer</summary>

With no container TTL, the item survives (the item `ttl` is ignored). With `-1`, the item disappears shortly after 10 seconds. Reads return 404 as soon as it has expired, even before the background deletion physically removes it.
</details>

### Exercise 4: Indexing policy
**Goal:** reduce write cost.
Measure the RU of upserting a realistic `findings` document (with a 1 KB evidence and explanation) with the default policy, then with `/finding/*` excluded.
**You're done when** you have two numbers in your notes and the second is lower.

<details><summary>Hint</summary>

Wait for the re-index to finish (the portal shows progress) before measuring. Write cost depends on the number of indexed terms, so long text fields matter.
</details>

### Exercise 5: A per-repo lease with ETags
**Goal:** practise optimistic concurrency.
Implement `acquire_lease(runs, repo, holder, ttl_seconds=900) -> bool` that creates or takes over a `lease` document (`id="lease"`, partition `repo`) only if it is absent or expired, using `create_item` (409 means it exists) and `replace_item` with `etag` + `MatchConditions.IfNotModified`.
**You're done when** a test with two threads calling `acquire_lease` at the same time sees exactly one `True` (run against the emulator or a dev account).

<details><summary>Solution sketch</summary>

```python
from datetime import UTC, datetime, timedelta

from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosResourceExistsError


def acquire_lease(runs, repo: str, holder: str, ttl_seconds: int = 900) -> bool:
    now = datetime.now(UTC)
    body = {
        "id": "lease",
        "repo": repo,
        "type": "lease",
        "holder": holder,
        "expires_at": (now + timedelta(seconds=ttl_seconds)).isoformat(),
    }
    try:
        runs.create_item(body)
        return True
    except CosmosResourceExistsError:
        current = runs.read_item(item="lease", partition_key=repo)
        if datetime.fromisoformat(current["expires_at"]) > now:
            return False  # someone holds a valid lease
        try:
            runs.replace_item(
                item="lease", body=body, etag=current["_etag"], match_condition=MatchConditions.IfNotModified
            )
            return True
        except CosmosAccessConditionFailedError:
            return False  # lost the race
```
Release it by deleting with the same ETag precondition (`delete_item` also accepts `etag` and `match_condition`).
</details>

### Exercise 6: Async store
**Goal:** port one method to the async SDK.
Write `AsyncCosmosRuns` with `async def save(run)` and `async def get(scan_id)` using `azure.cosmos.aio` and `azure.identity.aio.DefaultAzureCredential`, and an `async def close()`.
**You're done when** a small `asyncio.run(main())` script saves and reads a run, and closes cleanly without "Unclosed client session" warnings.

<details><summary>Hint</summary>

Create the credential and client once, keep references, and close both in `close()` (`await client.close(); await cred.close()`). `query_items` returns an async iterator. Do not `await` it, use `async for`.
</details>

### Exercise 7 (project): Build `common/storage.py`
**Goal:** add the repository layer and its tests to the repo, plus the TTL and index commands to `infra/provision.sh`.
**You're done when** `pytest -q` passes (unit and mock tests), the integration test passes with `COSMOS_IT=1` against your account or the emulator, and `ruff check .` is clean.

<details><summary>Checklist</summary>

`common/memory.py` from Skill 1 exists. `common/storage.py` is as in Level 4. The tests are `tests/test_memory.py`, `tests/test_storage_cosmos.py` and `tests/test_storage_integration.py`. `provision.sh` has `--ttl` and `--idx` updates added after container creation. Nothing secret is committed (`gitleaks` pre-commit passes).
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `403 Forbidden ... Request blocked by Auth ... does not have required RBAC permissions` | You granted Azure RBAC in the IAM blade, not the Cosmos data-plane role, or the assignment has not propagated yet | `az cosmosdb sql role assignment create ... 00000000-0000-0000-0000-000000000002`, then wait about 5 minutes |
| 403 on `create_container_if_not_exists` with managed identity | Data-plane roles cannot do management operations | Create containers in `provision.sh`/Bicep. Application code only gets them. |
| `CosmosResourceNotFoundError` on a point read that "must exist" | Wrong partition key value (for example `Acme/Shop` versus `acme/shop`) | Normalise `repo` to lowercase everywhere. The partition key is part of the address. |
| `Entity with the specified id already exists` (409) | `create_item` with an existing id | Use `upsert_item` if overwriting is intended. For feedback, generate a new UUID. |
| Item `ttl` set but items never expire | Container `defaultTtl` not set | `az cosmosdb sql container update ... --ttl -1` |
| `TypeError: Object of type datetime is not JSON serializable` | Passing Pydantic models or datetimes directly | `model.model_dump(mode="json")` |
| Query returns nothing but Data Explorer shows items | Querying the wrong partition, or case mismatch in values | Check `partition_key=` and the stored value. Try the query without the partition key to compare. |
| `SSL: CERTIFICATE_VERIFY_FAILED` against `localhost:8081` | Emulator self-signed certificate | Export and trust the certificate, or `connection_verify=False` for the emulator only |
| Many 429s, slow scans | Under-provisioned RU/s or a burst of parallel writes | Batch writes per partition, reduce parallelism, or raise RU/s or use autoscale |
| `Invalid id: contains '/'` style errors | Using a repo name or path as `id` | Ids are fingerprints, UUIDs or `scan-…`. Repo names go in the partition key. |
| High bill with no traffic | Provisioned containers at 400 RU/s each | Use serverless or the free tier for dev, or delete the resource group when done |
| `Settings` has no `cosmos_key` | Old `common/config.py` | Pull the latest. `cosmos_key: SecretStr | None` is an optional field. |

---

## 8. Self-check quiz

1. List the four levels of the Cosmos resource model.
2. Which two values address a point read?
3. Why is `/repo` a good partition key for CodeGuardian, and what is its weakness in a single-repo capstone?
4. What is the size limit of an item, and of a logical partition?
5. Roughly how many RUs does a 1 KB point read cost?
6. What does session consistency guarantee?
7. What is the difference between `create_item` and `upsert_item`, and which does `feedback` use?
8. Why must you use query `parameters`?
9. Your item has `"ttl": 3600` but never expires. Why?
10. What does `MatchConditions.IfNotModified` do, and which HTTP status signals failure?
11. Why does a data-plane role fail on `create_container_if_not_exists`?
12. What two changes do you make to use the async client?
13. Name two ways to lower write RU cost.
14. Why should the `CosmosClient` be a process-wide singleton?

<details><summary>Answers</summary>

1. Account → database → container → item.
2. `id` and the partition key value.
3. Every memory query filters by repo, so queries are single-partition. In a single-repo capstone all items share one logical partition, which is fine at this scale (limits are 20 GB and 10,000 RU/s per logical partition).
4. 2 MB per item. 20 GB per logical partition.
5. About 1 RU.
6. Within one client session you always read your own writes, in order.
7. `create_item` fails with 409 if the id exists. `upsert_item` overwrites. `feedback` uses `create_item` (append-only).
8. To prevent injection and to let Cosmos cache query plans. Ruff `S608` flags string-built SQL.
9. The container's `defaultTtl` is not set, so item `ttl` is ignored. Set the container TTL to `-1`.
10. The write succeeds only if the item's `_etag` still equals the one you read. Otherwise the SDK raises `CosmosAccessConditionFailedError` (HTTP 412).
11. Creating containers is a control-plane (management) operation. Data-plane roles only cover items and queries.
12. Import `CosmosClient` from `azure.cosmos.aio` and `DefaultAzureCredential` from `azure.identity.aio`. Then `await` the operations, iterate queries with `async for`, and close the client and credential.
13. Exclude unqueried paths (long text) from indexing, keep items small, batch writes within a partition, and avoid read-before-write when a patch will do.
14. It holds connection pools and routing caches. Creating one per request is slow and can exhaust sockets.
</details>

---

## 9. Interview / design-review questions

**Q1. "Why Cosmos DB and not Azure SQL or PostgreSQL for findings memory?"**
<details><summary>Model answer</summary>

The data is document-shaped and evolves with the `Finding` schema. The access pattern is almost entirely "by repo", which maps perfectly to a partition key. Serverless billing fits a bursty, low-volume workload. Managed identity works through data-plane RBAC, and the service needs no patching. A relational database would also work and would give us joins and ad-hoc reporting. If heavy analytics were required, I would export to a warehouse (Cosmos supports analytical store / Fabric mirroring) rather than run analytics on the operational store. The decision is reversible because all access goes through the `MemoryStore` protocol.
</details>

**Q2. "A teammate wants to use `/id` as the partition key because it 'distributes perfectly'. Respond."**
<details><summary>Model answer</summary>

Perfect distribution is only half the goal. The other half is that your hot queries target one partition. With `/id`, "open findings for repo X" and "feedback for repo X" become fan-out queries across every physical partition, which costs more RUs and adds latency that grows with data size. `/repo` keeps every scan's memory operations in one logical partition and still distributes across many repos. If one repo grew too big or too hot, I would use hierarchical partition keys (`/repo`, `/dir`) rather than give up locality.
</details>

**Q3. "How would you guarantee that a feedback record can never be altered?"**
<details><summary>Model answer</summary>

Layers: (1) Application: only `create_item` is used, and no endpoint updates or deletes feedback. (2) Identity: developers have no direct Cosmos access, and the orchestrator identity could be given a custom data-plane role that allows create and read but not replace or delete on the `feedback` container (Cosmos supports custom role definitions with specific data actions). (3) Platform: disable key auth so nobody can bypass RBAC with a master key. Turn on continuous backup for point-in-time restore. Send diagnostic logs (`DataPlaneRequests`) to Log Analytics and alert on replace or delete operations against `feedback`. For stronger tamper-evidence, also hash-chain records (each stores the hash of the previous one) or export to immutable Blob storage.
</details>

**Q4. "Two full scans of the same repo run concurrently. What can go wrong, and what would you do?"**
<details><summary>Model answer</summary>

Both read the same baseline, and their writes interleave. Upserts are idempotent, so the main risk is that one scan marks a finding fixed while the other re-opens it, or `times_seen` gets miscounted. The next scan self-corrects, so for a capstone I would document it. In production I would add a per-repo lease document using ETag preconditions (create, or replace if expired, with `IfNotModified`), so only one full scan per repo updates the baseline. The second scan either waits, or runs in "read-only diff" mode like a PR scan.
</details>

**Q5. "Your Cosmos bill tripled overnight. How do you investigate?"**
<details><summary>Model answer</summary>

Check Azure Monitor metrics for Total Request Units by operation type and container. Then check the diagnostic logs (`CDBDataPlaneRequests`) for the top operations by RU and their callers. Typical culprits: a new cross-partition query in a hot path (for example `GET /scans/{id}` polled every second by a UI), a loop doing per-item queries instead of one query, an indexing policy change re-indexing, or a bug creating huge items. Fixes: switch to point reads, add caching or longer poll intervals, exclude paths from the index, batch writes. On provisioned mode, also check that autoscale max or manual RU/s did not get raised.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Account** | Top-level Cosmos resource with an endpoint, keys, RBAC, regions and default consistency |
| **Container** | Collection of items with a partition key, indexing policy, TTL and (provisioned) throughput |
| **Item** | A JSON document, up to 2 MB, with a string `id` |
| **Partition key** | Property path whose value decides an item's logical partition; immutable per container |
| **Logical partition** | All items with the same partition key value (≤ 20 GB) |
| **Physical partition** | Internal storage and compute unit holding many logical partitions; managed by Cosmos |
| **Point read** | Read by `id` + partition key, the cheapest operation |
| **Cross-partition query** | Query without a partition key, fanned out to all physical partitions |
| **RU (Request Unit)** | Normalised cost of an operation |
| **Serverless** | Pay per RU consumed |
| **Provisioned / autoscale** | Pay for reserved RU/s per hour, fixed or auto-scaled |
| **Consistency level** | Freshness guarantee for reads (strong … eventual); session is the default |
| **ETag** | Version token (`_etag`) used for optimistic concurrency |
| **TTL** | Automatic expiry in seconds; requires container `defaultTtl` |
| **Indexing policy** | Which paths are indexed and how; affects query capability and write cost |
| **Data-plane RBAC** | Cosmos-specific role assignments for item access with Entra ID |
| **Emulator** | Local Cosmos engine for development; key auth only |
| **Transactional batch** | Atomic group of up to 100 operations within one logical partition |

---

## 11. Further reading (official documentation)

- Azure Cosmos DB for NoSQL overview: https://learn.microsoft.com/azure/cosmos-db/nosql/
- Partitioning and horizontal scaling: https://learn.microsoft.com/azure/cosmos-db/partitioning-overview
- Request Units: https://learn.microsoft.com/azure/cosmos-db/request-units
- Serverless: https://learn.microsoft.com/azure/cosmos-db/serverless
- Consistency levels: https://learn.microsoft.com/azure/cosmos-db/consistency-levels
- Indexing policies: https://learn.microsoft.com/azure/cosmos-db/index-policy
- Time to live: https://learn.microsoft.com/azure/cosmos-db/nosql/time-to-live
- Role-based access control for the data plane: https://learn.microsoft.com/azure/cosmos-db/how-to-setup-rbac
- Emulator: https://learn.microsoft.com/azure/cosmos-db/emulator
- Python SDK overview: https://learn.microsoft.com/python/api/overview/azure/cosmos-readme
- Python SDK source and samples: https://github.com/Azure/azure-sdk-for-python/tree/main/sdk/cosmos/azure-cosmos
- `az cosmosdb` CLI reference: https://learn.microsoft.com/cli/azure/cosmosdb

---

## 12. Next step

You can now store memory. Next, give developers a way to write feedback and start scans: **[Phase 7 · Skill 3: FastAPI](phase7_skill3_fastapi.md)**.
