# Phase 4 · Skill 3: Azure AI Search

> **Where this skill is used in CodeGuardian**
>
> | Phase | What uses it | Files |
> |---|---|---|
> | 1 · Azure foundation | The search service is created (Basic tier, Entra ID + keys) and roles are assigned | `infra/provision.sh` |
> | 4 · RAG knowledge base | The `security-knowledge` index, ingestion upload, hybrid `retrieve(query, language, k)` | `rag/search_index.py`, `rag/ingest.py`, `rag/retrieve.py` |
> | 5–6 · Scanner and validators | `security_knowledge_search` tool calls `retrieve()` | `rag/tool.py` |
> | 7 · Memory | The `finding-memory` index (semantic memory of confirmed findings) | `rag/search_index.py`, `rag/retrieve.py` |
> | 12 · Deploy | Managed identity with *Search Index Data Reader/Contributor*; no keys in Azure | `infra/`, Container Apps |
>
> **Prerequisites:** [Phase 4 · Skill 1: Embeddings and vector search](phase4_skill1_embeddings_and_vector_search.md), [Phase 4 · Skill 2: Chunking and ingestion](phase4_skill2_chunking_and_ingestion.md), [Phase 1 · Skill 3: Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [00 · Resources setup](../00_resources_setup.md) §3 (the search service and `.env` keys).
>
> **Estimated study time:** 8–10 hours (3–4 h reading, 5–6 h building and testing).
>
> **Learning objectives.** By the end you can:
> 1. Explain the parts of Azure AI Search: service, index, fields, documents, analyzers, vector profiles, semantic configuration.
> 2. Choose field attributes (`searchable`, `filterable`, `retrievable`, `facetable`, `sortable`, `key`) and explain their cost.
> 3. Define a vector field with an HNSW profile and a semantic configuration using the `azure-search-documents` SDK.
> 4. Upload, merge and delete documents in batches and check per-document results.
> 5. Write keyword, vector, hybrid and semantic queries, with OData filters, `select` and `top`.
> 6. Authenticate with Entra ID (preferred) or an API key, and pick the right RBAC roles.
> 7. Reason about tiers, limits and cost.
> 8. Build `rag/search_index.py` (both indexes) and `rag/retrieve.py` with `retrieve(query, language, k)`.

---

## 1. Why this skill exists

Skills 1 and 2 gave you vectors and well-labelled chunks. You now need somewhere to **store** them and a way to **query** them that combines:

* keyword search (BM25) for exact ids like `CWE-502` and API names like `yaml.load`,
* vector search for paraphrases,
* fusion of the two (RRF),
* filters on metadata (`language eq 'python'`),
* optional reranking (semantic ranker),
* with Entra ID authentication, managed identity in production and no keys in code.

You could combine a vector library (FAISS), a keyword engine and your own fusion code. Azure AI Search does all of this as one managed service, and it is the service the project specifies.

### Mental model: a library catalogue system

```
 Search SERVICE  (srch-codeguard<suffix>.search.windows.net)       = the library building
 ├── INDEX "security-knowledge"                                    = one catalogue (schema!)
 │     ├── FIELDS: id, content, content_vector, source, language…  = the columns on each card
 │     ├── VECTOR SEARCH: HNSW config + profile                    = the "shelved by meaning" map
 │     ├── SEMANTIC CONFIG: title / content / keywords fields      = the expert reranking librarian
 │     └── DOCUMENTS (chunks)                                      = the cards
 └── INDEX "finding-memory"                                        = a second catalogue
```

An index is **schema-first**: unlike a document database, you declare every field and what you can do with it *before* you upload anything. Some choices (a field's type, whether it's filterable, the vector dimension) cannot be changed later without rebuilding the index. That's why this guide spends time on schema design.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 The service

You created the service in Phase 1 (`infra/provision.sh`) or by hand ([00 · Resources setup](../00_resources_setup.md) §3):

```bash
# from infra/provision.sh (bash)
az search service create -g "$RG" -n "$SRCH" --sku basic -l "$LOC" \
  --auth-options aadOrApiKey --aad-auth-failure-mode http401WithBearerChallenge -o none
```

`--auth-options aadOrApiKey` turns on **role-based access (Entra ID) and API keys together**. Without it, only keys work and `DefaultAzureCredential` would get 403s.

Check it from PowerShell:

```powershell
az search service show -g rg-codeguardian-dev -n srch-codeguard<suffix> `
  --query "{sku:sku.name, auth:authOptions, semantic:semanticSearch, status:status}" -o json
```

Your `.env` needs `SEARCH_ENDPOINT=https://srch-codeguard<suffix>.search.windows.net`, `SEARCH_INDEX=security-knowledge`, `SEARCH_MEMORY_INDEX=finding-memory`, and optionally `SEARCH_API_KEY=<your-admin-key>` if you're not using Entra ID locally.

### 2.2 Indexes, fields and documents

A **document** is a JSON object whose keys match the index's **fields**. One field is the **key** (a unique string id). Field types use the Entity Data Model names:

| EDM type | Python value | Example field |
|---|---|---|
| `Edm.String` | `str` | `id`, `content`, `source` |
| `Edm.Boolean` | `bool` | `mandatory` |
| `Edm.Int32` / `Edm.Int64` / `Edm.Double` | `int` / `float` | a chunk ordinal |
| `Edm.DateTimeOffset` | ISO 8601 string | `updated_at` |
| `Collection(Edm.String)` | `list[str]` | tags |
| `Collection(Edm.Single)` | `list[float]` | `content_vector` |

### 2.3 Field attributes

Each field has attributes that decide what you can do with it. They also decide **storage and index size**, so don't switch everything on.

| Attribute | Means | Example in CodeGuardian |
|---|---|---|
| `key` | Unique document id (exactly one, string) | `id` |
| `searchable` | Full-text indexed (tokenised by an analyzer) and usable in BM25 search; for vectors, included in vector search | `content`, `title`, `content_vector` |
| `filterable` | Usable in `$filter` (exact match, ranges) | `language`, `cwe_id`, `owasp_id`, `mandatory`, `source` |
| `facetable` | Countable in facets ("how many chunks per source?") | `source`, `kind`, `language` |
| `sortable` | Usable in `$orderby` | `updated_at` |
| `retrievable` | Returned in results (the SDK calls the inverse `hidden`) | everything you want to cite |

Two subtleties:

* **Searchable vs filterable** are different indexes. `searchable` breaks `"CWE-89 SQL"` into tokens for relevance search. `filterable` stores the exact value for equality checks. A filter on `cwe_id eq 'CWE-89'` needs `filterable`; it is case-sensitive and exact.
* **Strings that are only filters** (like `language`) should be `filterable` but *not* `searchable`: they don't need an inverted text index.

The SDK has three helpers:

```python
from azure.search.documents.indexes.models import (
    SimpleField,
    SearchableField,
    SearchField,
    SearchFieldDataType,
)

SimpleField(
    name="language", type=SearchFieldDataType.String, filterable=True, facetable=True
)  # not searchable
SearchableField(name="content", analyzer_name="en.microsoft")  # searchable text
SearchField(
    name="content_vector",
    type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
    searchable=True,
    vector_search_dimensions=3072,
    vector_search_profile_name="cg-hnsw-profile",
)
```

### 2.4 Analyzers

An **analyzer** turns text into searchable terms at index time and query time: split into tokens, lower-case, remove stop words, reduce words to a stem ("hashing" → "hash"). That fixes part of the vocabulary-mismatch problem you saw with the toy BM25 in Skill 1.

| Analyzer | Behaviour | Use for |
|---|---|---|
| `standard.lucene` (default) | Tokenise + lower-case | General text |
| `en.lucene` | + English stemming (Lucene) | English prose |
| `en.microsoft` | + English lemmatisation (Microsoft NLP) | English prose; good default for guidance text |
| `keyword` | Whole value as one token | Ids if you want them searchable as exact tokens |

CodeGuardian uses `en.microsoft` for `content` and `title`. The analyzer is fixed when the field is created: changing it means rebuilding the index.

Test what an analyzer does with the Analyze API (from the SDK):

```python
from azure.search.documents.indexes.models import AnalyzeTextOptions
from common.azure_clients import get_credential
from azure.search.documents.indexes import SearchIndexClient

ic = SearchIndexClient("https://srch-codeguard<suffix>.search.windows.net", get_credential())
r = ic.analyze_text(
    "security-knowledge",
    AnalyzeTextOptions(text="Hashing passwords with bcrypt", analyzer_name="en.microsoft"),
)
print([t.token for t in r.tokens])
# e.g. ['hashing', 'hash', 'password', 'passwords', 'bcrypt']  (exact tokens depend on the analyzer)
```

*Version-sensitive: older SDKs used `AnalyzeTextOptions(..., analyzer_name=...)` the same way; check `pip show azure-search-documents`.*

### 2.5 Your first index and query (scratch)

```powershell
cd $HOME\scratch\embeddings; .\.venv\Scripts\Activate.ps1
pip install azure-search-documents azure-identity
$env:SEARCH_ENDPOINT = "https://srch-codeguard<suffix>.search.windows.net"
```

```python
# first_index.py
import os
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex,
    SimpleField,
    SearchableField,
    SearchFieldDataType,
)

endpoint = os.environ["SEARCH_ENDPOINT"]
cred = DefaultAzureCredential()

index = SearchIndex(
    name="scratch-tips",
    fields=[
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SearchableField(name="content", analyzer_name="en.microsoft"),
        SimpleField(name="language", type=SearchFieldDataType.String, filterable=True),
    ],
)
SearchIndexClient(endpoint, cred).create_or_update_index(index)

sc = SearchClient(endpoint, "scratch-tips", cred)
results = sc.upload_documents(
    documents=[
        {"id": "1", "content": "Use parameterized queries to prevent SQL injection.", "language": "any"},
        {"id": "2", "content": "Use yaml.safe_load instead of yaml.load.", "language": "python"},
        {"id": "3", "content": "Store passwords with bcrypt or Argon2id.", "language": "any"},
    ]
)
print([r.succeeded for r in results])

import time

time.sleep(2)  # indexing is near-real-time, not instant

for r in sc.search(search_text="hashing a password", select=["id", "content"], top=3):
    print(round(r["@search.score"], 3), r["id"], r["content"])
for r in sc.search(search_text="*", filter="language eq 'python'", select=["id"]):
    print("python:", r["id"])
```

Expected output (scores vary):

```
[True, True, True]
0.9xx 3 Store passwords with bcrypt or Argon2id.
python: 2
```

Notice that "hashing a password" found "Store passwords…" even though the words differ in form: the `en.microsoft` analyzer normalised "password"/"passwords". Delete the scratch index afterwards: `SearchIndexClient(endpoint, cred).delete_index("scratch-tips")`.

If you get **403 Forbidden**, your user lacks *Search Index Data Contributor*/*Search Service Contributor*, or role-based access isn't enabled on the service (2.1). Role assignments can take several minutes to apply.

### 2.6 Querying: the parameters you'll use most

| Parameter (SDK) | REST | Meaning |
|---|---|---|
| `search_text` | `search` | Keyword query; `"*"` matches everything |
| `filter` | `$filter` | OData boolean expression on filterable fields |
| `select` | `$select` | Fields to return (keep it small; never return vectors you don't need) |
| `top` | `$top` | Number of results (default 50) |
| `vector_queries` | `vectorQueries` | One or more vector queries |
| `query_type` | `queryType` | `simple` (default), `full` (Lucene syntax) or `semantic` |
| `semantic_configuration_name` | `semanticConfiguration` | Which semantic config to use |
| `facets` | `facet` | Counts per value, e.g. `["source"]` |
| `include_total_count` | `$count` | Total match count |

Each result is a dict with your selected fields plus `@search.score` (and `@search.reranker_score` with semantic ranking).

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Vector fields, algorithms and profiles

Vector search configuration has three layers that reference each other by name:

```
 field content_vector ──vector_search_profile_name──► PROFILE "cg-hnsw-profile"
                                                         │ algorithm_configuration_name
                                                         ▼
                                               ALGORITHM "cg-hnsw" (HNSW, cosine, m/ef params)
```

```python
from azure.search.documents.indexes.models import (
    VectorSearch,
    HnswAlgorithmConfiguration,
    HnswParameters,
    VectorSearchProfile,
    VectorSearchAlgorithmMetric,
)

vector_search = VectorSearch(
    algorithms=[
        HnswAlgorithmConfiguration(
            name="cg-hnsw",
            parameters=HnswParameters(
                m=4, ef_construction=400, ef_search=500, metric=VectorSearchAlgorithmMetric.COSINE
            ),
        )
    ],
    profiles=[VectorSearchProfile(name="cg-hnsw-profile", algorithm_configuration_name="cg-hnsw")],
)
```

Why the indirection? A profile can also attach a **vectorizer** (so the service embeds query text for you) and **compression** (scalar or binary quantisation). Several fields can share one profile.

Rules for the vector field:

* Type `Collection(Edm.Single)`, `searchable=True`, `vector_search_dimensions` equal to the embedding size (`EMBED_DIMENSIONS`), and a profile name.
* Vector fields are not filterable, facetable or sortable.
* You may set `stored=False` to save storage if you never need to read vectors back (they are still searchable). CodeGuardian keeps the default because storage is not a concern at this size.
* `vector_search_dimensions` can't be changed after creation: a new embedding size means a new index.

The other algorithm, `ExhaustiveKnnAlgorithmConfiguration`, does brute force; you can also request exhaustive search per query with `VectorizedQuery(..., exhaustive=True)` to measure HNSW recall (Skill 1, Level 3).

### 3.2 Semantic configuration

The semantic ranker needs to know which fields matter:

```python
from azure.search.documents.indexes.models import (
    SemanticSearch,
    SemanticConfiguration,
    SemanticPrioritizedFields,
    SemanticField,
)

semantic_search = SemanticSearch(
    default_configuration_name="cg-semantic",
    configurations=[
        SemanticConfiguration(
            name="cg-semantic",
            prioritized_fields=SemanticPrioritizedFields(
                title_field=SemanticField(field_name="title"),
                content_fields=[SemanticField(field_name="content")],
                keywords_fields=[SemanticField(field_name="topic"), SemanticField(field_name="cwe_id")],
            ),
        )
    ],
)
```

The ranker reads a limited number of tokens per document, prioritising title, then content, then keywords. Semantic ranking must also be **enabled on the service** (a billable feature with a free monthly allowance on paid tiers):

```powershell
az search service update -g rg-codeguardian-dev -n srch-codeguard<suffix> --semantic-search free
```

Check the current plans and availability on Microsoft Learn; they have changed over time. *Version-sensitive: older SDK versions named these classes `PrioritizedFields` and `SemanticSettings`; with `azure-search-documents` 11.4+ use the names above.*

### 3.3 Uploading documents

`SearchClient` has four write operations, each taking a list of dicts:

| Method | Behaviour |
|---|---|
| `upload_documents` | Insert or **replace** the whole document (upsert) |
| `merge_documents` | Update only the given fields; fails if the key doesn't exist |
| `merge_or_upload_documents` | Merge if exists, else insert |
| `delete_documents` | Delete by key (only the key field is needed) |

Each returns a list of `IndexingResult` with `.key`, `.succeeded`, `.status_code` and `.error_message`. **A batch can partially fail with HTTP 200 overall**, so always inspect the per-document results (Skill 2's `upload()` does).

Limits per request: up to 1,000 documents and 16 MB. Vector documents are large (a 3,072-float vector is ~60 KB as JSON), so batches of ~100 are safer.

For streaming large volumes, `SearchIndexingBufferedSender` batches and retries automatically:

```python
from azure.search.documents import SearchIndexingBufferedSender

with SearchIndexingBufferedSender(
    endpoint, "security-knowledge", cred, auto_flush_interval=30, initial_batch_action_count=100
) as sender:
    sender.upload_documents(documents=docs)
```

CodeGuardian's ingest uses explicit batches so you see every step; the buffered sender is a fine alternative.

Indexing is **near-real-time**: a document is usually searchable within a second or two of a successful upload. Tests that upload and immediately search need a short wait or a retry.

### 3.4 Keyword queries in depth

* `query_type="simple"` (default): words, `"phrases"`, `+must`, `-exclude`, `prefix*`, `|` for OR.
* `query_type="full"`: Lucene syntax with fields (`title:injection`), fuzzy (`pikle~1`), proximity, boosting (`sql^2`).
* `search_mode="any"` (default) matches documents with any term; `"all"` requires all terms.
* `search_fields=["title"]` restricts which searchable fields are matched.

For CodeGuardian, the agent's natural-language query goes into `search_text` as is, in simple mode. Do **not** let agents pass Lucene syntax through: a query containing `*` or `~` can become expensive or behave unexpectedly. Keep it simple and let vectors carry the semantics.

### 3.5 Vector and hybrid queries

```python
from azure.search.documents.models import VectorizedQuery
from rag.clients import embed_texts

q = "user input concatenated into a SQL string in Python"
vq = VectorizedQuery(vector=embed_texts([q])[0], k_nearest_neighbors=50, fields="content_vector")

# vector only
sc.search(search_text=None, vector_queries=[vq], select=["id", "source"], top=5)

# hybrid: BM25 + vector, fused with RRF by the service
sc.search(search_text=q, vector_queries=[vq], select=["id", "source"], top=5)
```

How the numbers interact in hybrid queries:

* `k_nearest_neighbors` (the vector leg) is how many candidates the vector search contributes to fusion.
* `top` is how many fused results come back.
* Setting `k_nearest_neighbors` (e.g. 50) larger than `top` (e.g. 5) gives RRF enough vector candidates to fuse with the keyword results. With `k_nearest_neighbors=top=5`, a document ranked 6th by vectors but 1st by keywords loses its vector contribution.

`@search.score` in hybrid results is the RRF score (small numbers like 0.03); in vector-only results it is a similarity-derived score; in keyword-only results it is BM25. **Never compare scores across query types.**

The SDK also offers `VectorizableTextQuery(text=..., fields=...)`, which asks the service to embed the query using a **vectorizer** configured on the profile (integrated vectorization). It removes the embedding call from your code, but requires configuring the service's access to Azure OpenAI. CodeGuardian embeds in Python with `rag/clients.py` so that ingestion and queries share exactly the same code path and configuration.

### 3.6 OData filters

Filters use a subset of OData syntax:

| Expression | Meaning |
|---|---|
| `language eq 'python'` | Equals (strings in single quotes, case-sensitive) |
| `language ne 'javascript'` | Not equals |
| `mandatory eq true` | Boolean |
| `cwe_id eq 'CWE-89'` | Exact id |
| `(language eq 'python' or language eq 'any') and cwe_id eq 'CWE-89'` | Combination; use parentheses |
| `search.in(cwe_id, 'CWE-89,CWE-564', ',')` | Membership in a list (faster than many `or`s) |
| `cwe_id ne null` | Has a value |
| `updated_at ge 2026-01-01T00:00:00Z` | Range on dates/numbers |
| `tags/any(t: t eq 'flask')` | Any element of a collection field |

**Escaping**: a single quote inside a string literal is doubled: `title eq 'O''Reilly'`. If any part of a filter value comes from untrusted input (an agent's tool argument, a file extension from a scanned repository), you must either escape it or, better, **validate it against an allow-list**. Otherwise input like `python' or language ne '` changes the filter's logic, a classic injection. `rag/retrieve.py` maps languages through an allow-list and validates CWE ids with a regex.

**Pre-filter vs post-filter for vectors.** With a filter and a vector query together, the service by default applies the filter *before* the vector search (`vector_filter_mode="preFilter"`), so you get k results that all pass the filter. Post-filtering can return fewer than k results when the filter is selective. Keep the default.

### 3.7 Semantic ranking in queries

```python
results = sc.search(
    search_text=q,
    vector_queries=[vq],
    top=5,
    query_type="semantic",
    semantic_configuration_name="cg-semantic",
    select=["id", "source", "title"],
)
for r in results:
    print(r["@search.reranker_score"], r["@search.score"], r["source"])
```

* The ranker re-scores the top 50 fused results; `@search.reranker_score` is 0–4 and comparable across queries.
* It adds latency (typically a few hundred ms) and is billed per query beyond the free allowance.
* Optional extras: `query_caption="extractive"` returns highlighted key sentences; `query_answer="extractive"` returns a direct answer when one exists.

Whether it helps CodeGuardian is an empirical question for Skill 4 (hybrid vs hybrid+semantic on the gold set).

### 3.8 Authentication and RBAC

Two ways to authenticate data-plane calls:

| | API keys | Entra ID (RBAC) |
|---|---|---|
| What | **Admin keys** (2, full read/write/manage) and **query keys** (read-only) | Tokens for users, service principals, managed identities |
| SDK | `AzureKeyCredential("<your-key>")` | `DefaultAzureCredential()` |
| Rotation | Manual | Automatic (tokens) |
| Granularity | Whole service | Role per scope |
| CodeGuardian | Optional for local dev only (`SEARCH_API_KEY`) | Always in Azure (managed identity) |

Built-in roles:

| Role | Allows | Who needs it in CodeGuardian |
|---|---|---|
| **Search Index Data Reader** | Query documents | Runtime agents (scanner, validator) in a least-privilege setup |
| **Search Index Data Contributor** | Read + write documents | Ingestion; Phase 7 memory writes |
| **Search Service Contributor** | Manage indexes (create/update/delete definitions), but not data | Ingestion (`ensure_indexes`) |
| Owner/Contributor (control plane) | Manage the service resource | You, via `az` |

`infra/provision.sh` assigns *Search Index Data Contributor* and *Search Service Contributor* to both the managed identity and you. Hardening option (Phase 13): give the runtime agents a separate identity with only *Search Index Data Reader*.

The single rule for client construction in this repo lives in `common/azure_clients.py`: if `SEARCH_API_KEY` is set (local dev only), use `AzureKeyCredential`; otherwise `DefaultAzureCredential`. You get a `SearchClient` with `search_client(index_name)`:

```python
from common.azure_clients import search_client

sc = search_client("security-knowledge")  # key if SEARCH_API_KEY is set, else Entra ID
```

If you use a key locally, use the **admin** key, because ingestion creates indexes; query keys can't. Never commit it: `.env` is gitignored, and in Azure the key fields stay empty.

### 3.9 Tiers, limits and cost

| Tier | Typical use | Notes |
|---|---|---|
| Free | Tutorials | Shared resources, very small storage and few indexes; no SLA |
| **Basic** | Dev/test and small production (CodeGuardian) | Dedicated; limited partitions/replicas; enough for thousands of chunks |
| Standard S1/S2/S3 | Production at scale | More storage, partitions, replicas, indexes |
| Storage Optimized L1/L2 | Very large, rarely-changing data | High storage, slower queries |

Key facts (verify exact numbers on the *Service limits* page, because they change and depend on when the service was created):

* You pay **per hour per search unit** (replicas × partitions), whether you query or not. A Basic service left running costs money every day; delete dev services you don't need (Phase 14 cleanup).
* Storage and **vector index size** limits are per partition; vector limits are separate from total storage.
* Replicas add query throughput and availability (SLA requires 2+ replicas for read, 3+ for read/write); partitions add storage.
* The semantic ranker has its own pricing beyond the free allowance.

For CodeGuardian: one Basic service, 1 replica, 1 partition, two small indexes. Your largest cost driver here is the hourly service charge, not queries.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Schema evolution

What you **can** change on an existing index: add new fields, add/modify vector profiles and semantic configurations, change scoring profiles, some HNSW query-time parameters. What you **cannot** change without rebuilding: a field's type, analyzer, key, `filterable`/`searchable`/`facetable`/`sortable` on existing fields, or `vector_search_dimensions`.

Rebuild pattern (zero downtime):

1. Create `security-knowledge-v2` with the new schema.
2. Ingest into it and run the Skill 4 gold set.
3. Switch `SEARCH_INDEX` in config (Container Apps environment variable) and restart.
4. Keep v1 for rollback, then delete it.

Azure AI Search also supports **index aliases** for this, in some API versions; check the current docs before relying on them.

`create_or_update_index` is the idempotent way to apply your schema from code: it succeeds when the definition is unchanged or only has compatible changes, and fails with a clear error on incompatible changes. That error is your signal to version the index.

### 4.2 Relevance tuning toolbox

In order of effort:

1. **Better chunks and metadata** (Skill 2): the biggest wins.
2. **Filters** (`language`, `cwe_id`): remove wrong-but-similar results.
3. **Hybrid** instead of vector only.
4. **k_nearest_neighbors** larger than `top`.
5. **Semantic ranker** with a reranker-score floor.
6. **Scoring profiles**: boost fields (e.g. `title` weight 2) or freshness. These affect BM25 and so affect hybrid ranking through RRF.
7. **Vector weights**: in recent API versions a `VectorizedQuery` can carry a `weight` to tilt RRF towards the vector leg. *Version-sensitive: check that your SDK and API version support it.*

Change one thing at a time and measure (Skill 4).

### 4.3 Failure modes

| Failure | What you see | Handling |
|---|---|---|
| Throttling | HTTP 503 or 429 under load | The SDK retries some errors; add backoff; add replicas for sustained load |
| Partial indexing failure | Some `IndexingResult.succeeded == False` | Inspect `error_message`; fix data; re-run (idempotent) |
| Wrong dimension | 400 on upload | `EMBED_DIMENSIONS` must equal the field dimension |
| Invalid filter | 400 "Invalid expression" | Unit-test `build_filter`; never concatenate unvalidated input |
| Field not filterable | 400 mentioning the field | Fix the schema (rebuild) |
| Auth | 401 (no/invalid token) or 403 (no role) | `az login`, role assignment, `--auth-options aadOrApiKey` |
| Semantic not enabled | 400 about semantic search | `az search service update --semantic-search free` or don't use `query_type="semantic"` |
| Service down/unreachable | Timeouts, connection errors | Tool returns "unavailable, do not cite"; scan continues on analyser evidence (Skill 1, 4.4) |

### 4.4 Security

* **No keys in Azure.** Container Apps use the managed identity; `SEARCH_API_KEY` stays empty there. If a key ever leaks, regenerate it (`az search admin-key renew`).
* **Network.** For production, consider disabling public network access and using a private endpoint inside the Container Apps virtual network. Out of scope for the capstone, but worth a sentence in the design note.
* **Filter injection.** Covered in 3.6: allow-lists and escaping.
* **Untrusted content in the memory index.** `finding-memory` stores evidence snippets from scanned repositories. When those are retrieved into a prompt, they must be wrapped as untrusted data (rule 4), and memory similarity alone never suppresses a finding.
* **Least privilege.** Readers for runtime, contributors for ingestion and memory writes.

### 4.5 Performance

* Reuse `SearchClient` instances (connection pooling): cache them with `lru_cache`.
* `select` only the fields you need; never select `content_vector` in retrieval.
* Small `top` (4–6) for the agent; larger `k_nearest_neighbors` (50) for fusion quality.
* Cache query embeddings (`embed_query` in `rag/clients.py`, Skill 1).
* Typical latency at this scale: tens of milliseconds for search, plus the embedding call, plus a few hundred ms if semantic ranking is on.

### 4.6 Testing

* **Unit tests** inject a fake `SearchClient` (any object with a `search(**kwargs)` method returning dicts) and assert on the `kwargs`: the filter string, `top`, that `search_text` is set for hybrid and `None` for vector-only, that `select` excludes the vector.
* **Schema tests** build the `SearchIndex` objects offline and assert field attributes (e.g. `language` is filterable, `content_vector` has `EMBED_DIMENSIONS`).
* **Integration tests** (opt-in, e.g. `pytest -m integration`) hit a real index with two or three known queries.

### 4.7 Observability

Azure AI Search can send diagnostic logs (operation, duration, result count, throttling) to Log Analytics: enable a diagnostic setting on the service pointing at `law-codeguardian`. In your code, log one structured line per retrieval (query length, filter, k, hit count, top ids, latency) with the `scan_id` from `common/logging.py`. Don't log full content.

---

## 5. Level 4 · Applying it in CodeGuardian

**You will build this.** Three modules: `rag/search_index.py` (schemas), changes to `rag/ingest.py` are already done in Skill 2 (it calls `ensure_indexes`), and `rag/retrieve.py` (queries). Clients come from `common/azure_clients.py` (`search_client`, `get_credential`, `openai_client`) and `rag/clients.py` (Skill 1: `embed_texts`, `embed_query`, `search_index_client`).

### Step 1: `rag/search_index.py`, both index definitions

```python
# rag/search_index.py  (you will build this)
"""Index definitions for the knowledge base and the semantic-memory index."""

from __future__ import annotations

from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    HnswParameters,
    SearchableField,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SemanticConfiguration,
    SemanticField,
    SemanticPrioritizedFields,
    SemanticSearch,
    SimpleField,
    VectorSearch,
    VectorSearchAlgorithmMetric,
    VectorSearchProfile,
)

from common.config import get_settings

VECTOR_PROFILE = "cg-hnsw-profile"
HNSW_CONFIG = "cg-hnsw"
SEMANTIC_CONFIG = "cg-semantic"


def _vector_search() -> VectorSearch:
    return VectorSearch(
        algorithms=[
            HnswAlgorithmConfiguration(
                name=HNSW_CONFIG,
                parameters=HnswParameters(
                    m=4, ef_construction=400, ef_search=500, metric=VectorSearchAlgorithmMetric.COSINE
                ),
            )
        ],
        profiles=[VectorSearchProfile(name=VECTOR_PROFILE, algorithm_configuration_name=HNSW_CONFIG)],
    )


def _vector_field(dimensions: int) -> SearchField:
    return SearchField(
        name="content_vector",
        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True,
        vector_search_dimensions=dimensions,
        vector_search_profile_name=VECTOR_PROFILE,
    )


def _facet(name: str, **kw) -> SimpleField:
    return SimpleField(name=name, type=SearchFieldDataType.String, filterable=True, facetable=True, **kw)


def knowledge_index(name: str, dimensions: int) -> SearchIndex:
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=True),
        SearchableField(name="content", analyzer_name="en.microsoft"),
        _vector_field(dimensions),
        SearchableField(name="title", analyzer_name="en.microsoft"),
        _facet("source"),
        _facet("kind"),
        _facet("topic"),
        _facet("language"),
        _facet("cwe_id"),
        _facet("owasp_id"),
        SimpleField(name="mandatory", type=SearchFieldDataType.Boolean, filterable=True, facetable=True),
        _facet("rule_id"),
        SimpleField(name="url", type=SearchFieldDataType.String),
        SimpleField(name="content_hash", type=SearchFieldDataType.String, filterable=True),
    ]
    semantic = SemanticSearch(
        default_configuration_name=SEMANTIC_CONFIG,
        configurations=[
            SemanticConfiguration(
                name=SEMANTIC_CONFIG,
                prioritized_fields=SemanticPrioritizedFields(
                    title_field=SemanticField(field_name="title"),
                    content_fields=[SemanticField(field_name="content")],
                    keywords_fields=[SemanticField(field_name="topic"), SemanticField(field_name="cwe_id")],
                ),
            )
        ],
    )
    return SearchIndex(name=name, fields=fields, vector_search=_vector_search(), semantic_search=semantic)


def memory_index(name: str, dimensions: int) -> SearchIndex:
    """Semantic memory: one document per confirmed finding (Phase 7 writes it)."""
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=True),  # fingerprint
        SearchableField(name="content", analyzer_name="en.microsoft"),
        _vector_field(dimensions),
        _facet("repo"),
        _facet("rule_id"),
        _facet("cwe_id"),
        _facet("language"),
        _facet("category"),
        _facet("severity"),
        _facet("status"),  # confirmed | fixed | false_positive
        SimpleField(name="file_path", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="fix_summary", type=SearchFieldDataType.String),
        SimpleField(
            name="updated_at", type=SearchFieldDataType.DateTimeOffset, filterable=True, sortable=True
        ),
    ]
    return SearchIndex(name=name, fields=fields, vector_search=_vector_search())


def ensure_indexes(index_client: SearchIndexClient) -> None:
    """Create or update both indexes. Safe to run repeatedly."""
    s = get_settings()
    index_client.create_or_update_index(knowledge_index(s.search_index, s.embed_dimensions))
    index_client.create_or_update_index(memory_index(s.search_memory_index, s.embed_dimensions))
```

Schema decisions mapped to the project's recommended fields:

| Recommended field | Definition | Why |
|---|---|---|
| `id` | key, filterable | Deterministic chunk id (Skill 2); filterable so you can look documents up by id |
| `content` | searchable, `en.microsoft` | BM25 leg of hybrid; returned for prompts |
| `content_vector` | `Collection(Edm.Single)`, `EMBED_DIMENSIONS`, HNSW cosine | Vector leg |
| `source` | filterable, facetable | Citations; pruning stale chunks by source; facet counts for sanity checks |
| `topic` | filterable, facetable | Filtering and the semantic keywords field |
| `language` | filterable, facetable | `language eq 'python' or language eq 'any'` |
| `cwe_id` | filterable, facetable | `cwe_id eq 'CWE-89'` |
| `owasp_id` | filterable, facetable | `owasp_id eq 'A03:2021'` |
| `mandatory` | Boolean, filterable | "Only mandatory org rules" queries |

Extras (`title`, `kind`, `rule_id`, `url`, `content_hash`) support citations, evaluation matchers and idempotent ingestion. Filter-only string fields are deliberately *not* searchable.

**The memory index** has the same vector setup (same embedding model and dimension, so a finding can be compared with both indexes), and metadata for Phase 7: `repo` (to scope lookups to one repository), `status` (`confirmed`, `fixed`, `false_positive`), `category`/`severity` (the `Finding` enums' values), and `updated_at`. Its key is the `Finding.fingerprint` (a 64-character sha256 hex string, which is a valid key).

### Step 2: Create the indexes and ingest

```powershell
# repo root, venv active, az login done; .env has SEARCH_ENDPOINT, SEARCH_INDEX, SEARCH_MEMORY_INDEX
pip install "azure-search-documents>=11.5" tiktoken
python -m rag.ingest --dry-run
python -m rag.ingest
```

Then check in the portal: *Search service → Indexes → security-knowledge*: the document count should equal your chunk count. Open *Search explorer*, switch to JSON view and try:

```json
{ "search": "pickle", "filter": "language eq 'python' or language eq 'any'", "select": "id,source,cwe_id,title", "top": 5 }
```

Facet check from Python (a quick data sanity test):

```python
from common.azure_clients import search_client

r = search_client().search(search_text="*", facets=["source,count:50", "kind"], top=0)
print(r.get_facets())
# {'source': [{'value': 'cwe', 'count': 38}, ...], 'kind': [{'value': 'owasp', 'count': 210}, ...]}
```

### Step 3: `rag/retrieve.py`

```python
# rag/retrieve.py  (you will build this)
"""Hybrid retrieval over the security knowledge index (Phase 4).

from rag.retrieve import retrieve
for p in retrieve("SQL built from user input with an f-string", language="python", k=5):
    print(p.citation(), p.score)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from azure.search.documents import SearchClient
from azure.search.documents.models import VectorizedQuery

from common.azure_clients import search_client
from common.config import get_settings
from common.logging import get_logger
from rag.clients import embed_query
from rag.search_index import SEMANTIC_CONFIG

log = get_logger(__name__)

# Allow-lists: filter values never come straight from untrusted input.
LANGUAGE_ALIASES = {
    "python": "python",
    "py": "python",
    "javascript": "javascript",
    "js": "javascript",
    "typescript": "javascript",
    "ts": "javascript",
}
_CWE = re.compile(r"^CWE-\d{1,5}$")
SELECT = [
    "id",
    "content",
    "title",
    "source",
    "kind",
    "topic",
    "language",
    "cwe_id",
    "owasp_id",
    "mandatory",
    "rule_id",
    "url",
]


@dataclass(frozen=True)
class Passage:
    id: str
    content: str
    title: str
    source: str
    kind: str
    topic: str
    language: str
    cwe_id: str | None
    owasp_id: str | None
    mandatory: bool
    rule_id: str | None
    url: str
    score: float  # RRF score (hybrid), similarity (vector) or BM25 (keyword)
    reranker_score: float | None  # 0-4, only when the semantic ranker is used

    def citation(self) -> str:
        label = self.rule_id or self.cwe_id or self.owasp_id or ""
        return f"[source: {self.source}{' ' + label if label else ''} | {self.title}]"


def normalise_language(language: str | None) -> str | None:
    if not language:
        return None
    return LANGUAGE_ALIASES.get(language.strip().lower())  # unknown -> None -> no language filter


def _odata_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"  # OData escapes a quote by doubling it


def build_filter(
    language: str | None = None, cwe_id: str | None = None, mandatory_only: bool = False
) -> str | None:
    parts: list[str] = []
    lang = normalise_language(language)
    if lang:
        parts.append(f"(language eq {_odata_str(lang)} or language eq 'any')")
    if cwe_id:
        if not _CWE.match(cwe_id):
            raise ValueError(f"malformed cwe_id: {cwe_id!r}")
        parts.append(f"cwe_id eq {_odata_str(cwe_id)}")
    if mandatory_only:
        parts.append("mandatory eq true")
    return " and ".join(parts) or None


@lru_cache
def _client(index_name: str) -> SearchClient:
    return search_client(index_name)  # key if SEARCH_API_KEY is set, else Entra ID


def retrieve(
    query: str,
    language: str | None = None,
    k: int = 5,
    *,
    cwe_id: str | None = None,
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid",
    semantic: bool = False,
    min_reranker_score: float | None = None,
    index_name: str | None = None,
    client: SearchClient | None = None,
) -> list[Passage]:
    """Return the top-k passages for `query`, filtered to `language` (plus 'any')."""
    query = query.strip()
    if not query:
        return []
    k = max(1, min(k, 20))
    sc = client or _client(index_name or get_settings().search_index)
    vector_queries = None
    if mode in ("hybrid", "vector"):
        # Ask the vector leg for more candidates than k so RRF has something to fuse.
        vector_queries = [
            VectorizedQuery(
                vector=list(embed_query(query)), k_nearest_neighbors=max(50, k), fields="content_vector"
            )
        ]
    kwargs: dict = {
        "search_text": query if mode in ("hybrid", "keyword") else None,
        "vector_queries": vector_queries,
        "filter": build_filter(language, cwe_id),
        "select": SELECT,
        "top": k,
    }
    if semantic:
        kwargs.update(query_type="semantic", semantic_configuration_name=SEMANTIC_CONFIG)
        if mode == "vector":
            kwargs["semantic_query"] = query  # the reranker needs query text

    t0 = time.perf_counter()
    results = sc.search(**kwargs)
    passages = [
        Passage(
            id=r["id"],
            content=r["content"],
            title=r.get("title") or "",
            source=r["source"],
            kind=r.get("kind") or "",
            topic=r.get("topic") or "",
            language=r.get("language") or "any",
            cwe_id=r.get("cwe_id"),
            owasp_id=r.get("owasp_id"),
            mandatory=bool(r.get("mandatory")),
            rule_id=r.get("rule_id"),
            url=r.get("url") or "",
            score=float(r["@search.score"]),
            reranker_score=r.get("@search.reranker_score"),
        )
        for r in results
    ]
    if min_reranker_score is not None and semantic:
        passages = [p for p in passages if (p.reranker_score or 0.0) >= min_reranker_score]
    log.info(
        "retrieve k=%d mode=%s semantic=%s filter=%s hits=%d ids=%s ms=%d",
        k,
        mode,
        semantic,
        kwargs["filter"],
        len(passages),
        [p.id for p in passages],
        int((time.perf_counter() - t0) * 1000),
    )
    return passages
```

Walk through the important decisions:

* **Signature.** `retrieve(query, language, k)` is the project's required signature; the keyword-only extras (`cwe_id`, `mode`, `semantic`, `min_reranker_score`) exist for Skill 4's experiments and for the validator. `client` lets tests inject a fake.
* **Language filter = "this language or language-neutral".** Unknown languages (e.g. `go`) produce no filter rather than an error, so the agent still gets general guidance.
* **CWE filter validated by regex.** A malformed id raises `ValueError` instead of producing a filter the agent controls.
* **`k` is clamped** to 1–20: a model asking for 500 passages would blow the prompt budget.
* **Hybrid by default**, with `k_nearest_neighbors=max(50, k)` for good fusion.
* **No vectors in `select`.**
* **Logging** goes through `common/logging.py`, which adds the `scan_id` and masks secrets. It logs ids, not content.
* **Results are a frozen dataclass**, not raw dicts, so callers (the tool, the evaluator) get a stable, typed contract.

Try it:

```powershell
python -c "from rag.retrieve import retrieve; [print(p.citation(), round(p.score, 4)) for p in retrieve('user input glued into SQL string', 'python', 5)]"
```

Expected (yours will differ):

```
[source: cwe CWE-89 | MITRE CWE > CWE-89: Improper Neutralization of Special Elements used in an SQL Command ('SQL Injection')] 0.0331
[source: owasp-cs-sql-injection CWE-89 | OWASP SQL Injection Prevention Cheat Sheet > Primary Defenses > Defense Option 1: ...] 0.0325
[source: fix-pairs CWE-89 | Remediation patterns > fix-sqli-py-001] 0.0318
[source: org-standards ORG-DB-001 | Acme Secure Coding Standard > ORG-DB-001: All SQL goes through parameterized queries] 0.0309
...
```

### Step 4: Semantic memory helpers (schema now, used in Phase 7)

Phase 7 records confirmed findings in Cosmos DB (`findings`, pk = repo). The **semantic memory** index lets the Code Validator ask "have we seen something like this before, and what happened?". Add these to `rag/retrieve.py` now so the schema is exercised; Phase 7 wires them in.

```python
# rag/retrieve.py (continued)  (you will build this; used from Phase 7)
# Move these imports up to the import block at the top of the file (ruff E402).
from datetime import UTC, datetime

from common.models import Finding
from rag.clients import embed_texts

MEMORY_STATUSES = {"confirmed", "fixed", "false_positive"}


def _memory_text(f: Finding) -> str:
    # What we embed: the issue in words plus the (untrusted) evidence snippet.
    return f"{f.title}\n{f.rule_id or ''} {f.cwe or ''}\n{f.explanation}\n\nEvidence:\n{f.evidence[:1500]}"


def remember_finding(
    f: Finding, repo: str, status: str, fix_summary: str = "", language: str = "any"
) -> None:
    if status not in MEMORY_STATUSES:
        raise ValueError(f"bad status {status!r}")
    content = _memory_text(f)
    doc = {
        "id": f.fingerprint,
        "content": content,
        "content_vector": embed_texts([content])[0],
        "repo": repo,
        "rule_id": f.rule_id,
        "cwe_id": f.cwe,
        "language": language,
        "category": f.category.value,
        "severity": f.severity.value,
        "status": status,
        "file_path": f.file_path,
        "fix_summary": fix_summary,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    (result,) = _client(get_settings().search_memory_index).upload_documents(documents=[doc])
    if not result.succeeded:
        raise RuntimeError(f"memory upsert failed: {result.error_message}")


def similar_findings(f: Finding, repo: str, k: int = 3) -> list[dict]:
    """Past findings in the same repo that look like this one. Advisory only: never auto-suppress."""
    vq = VectorizedQuery(
        vector=list(embed_query(_memory_text(f))), k_nearest_neighbors=max(20, k), fields="content_vector"
    )
    results = _client(get_settings().search_memory_index).search(
        search_text=None,
        vector_queries=[vq],
        filter=f"repo eq {_odata_str(repo)}",
        top=k,
        select=["id", "rule_id", "cwe_id", "status", "file_path", "fix_summary", "updated_at"],
    )
    return [dict(r) for r in results]
```

Two rules show up in this code:

* The key is `Finding.fingerprint` (rule + path + normalised-snippet hash, CLAUDE.md conventions), so remembering the same finding twice updates it instead of duplicating it.
* `similar_findings` is **advisory**. The evidence snippets came from scanned, untrusted repositories, so the validator shows them to the LLM as untrusted data, and suppression of false positives comes from the audited `feedback` container in Cosmos, never from vector similarity alone (CLAUDE.md rules 2 and 4). `repo` is quoted with `_odata_str` because repository names are external input.

### Step 5: Tests (`tests/test_rag_retrieve.py`)

```python
import pytest

import rag.retrieve as rr
from common.config import get_settings
from rag.search_index import knowledge_index, memory_index


class FakeSearch:
    def __init__(self, rows=None):
        self.rows, self.kwargs = rows or [], None

    def search(self, **kwargs):
        self.kwargs = kwargs
        return iter(self.rows)


ROW = {
    "id": "a",
    "content": "c",
    "title": "T",
    "source": "cwe",
    "kind": "cwe",
    "topic": "weakness",
    "language": "any",
    "cwe_id": "CWE-89",
    "owasp_id": "A03:2021",
    "mandatory": False,
    "rule_id": None,
    "url": "",
    "@search.score": 0.03,
}


@pytest.fixture(autouse=True)
def no_embeddings(monkeypatch):
    monkeypatch.setattr(rr, "embed_query", lambda q: (0.1, 0.2, 0.3))


def test_filter_language_and_any():
    assert rr.build_filter("py") == "(language eq 'python' or language eq 'any')"


def test_unknown_language_means_no_filter():
    assert rr.build_filter("cobol") is None


def test_cwe_filter_rejects_injection():
    with pytest.raises(ValueError):
        rr.build_filter(cwe_id="CWE-89' or 1 eq 1")


def test_hybrid_sends_text_and_vector():
    fake = FakeSearch([ROW])
    (p,) = rr.retrieve("sql injection", "python", 3, client=fake)
    assert fake.kwargs["search_text"] == "sql injection"
    assert fake.kwargs["vector_queries"][0].k_nearest_neighbors == 50
    assert "content_vector" not in fake.kwargs["select"]
    assert p.citation().startswith("[source: cwe CWE-89")


def test_vector_mode_has_no_search_text():
    fake = FakeSearch([])
    rr.retrieve("x y z", mode="vector", client=fake)
    assert fake.kwargs["search_text"] is None


def test_k_is_clamped():
    fake = FakeSearch([])
    rr.retrieve("x y z", k=500, client=fake)
    assert fake.kwargs["top"] == 20


def test_schema_attributes():
    idx = knowledge_index("k", get_settings().embed_dimensions)
    f = {x.name: x for x in idx.fields}
    assert f["language"].filterable and not f["language"].searchable
    assert f["content_vector"].vector_search_dimensions == get_settings().embed_dimensions
    assert {
        "id",
        "content",
        "content_vector",
        "source",
        "topic",
        "language",
        "cwe_id",
        "owasp_id",
        "mandatory",
    } <= set(f)
    assert "repo" in {x.name for x in memory_index("m", 8).fields}
```

`pytest -q` must pass offline. Then do a manual end-to-end check with the PowerShell one-liner in Step 3.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): field attributes by hand
**Goal:** for each of these fields decide `searchable / filterable / facetable / sortable / retrievable`: `content`, `language`, `cwe_id`, `url`, `content_hash`, `updated_at`, `content_vector`.
**You're done when** you can justify every "no".

<details><summary>Solution</summary>

`content`: searchable, retrievable. `language`/`cwe_id`: filterable, facetable, retrievable (not searchable). `url`: retrievable only. `content_hash`: filterable (lookups), retrievable. `updated_at`: filterable, sortable, retrievable. `content_vector`: searchable (vector), not filterable/facetable/sortable; retrievable only if you need to read vectors back. Every extra attribute costs index space and can't be removed later without a rebuild.
</details>

### Exercise 2: scratch index and analyzers
**Goal:** create a scratch index with two copies of the same text field, one using `standard.lucene` and one `en.microsoft`. Upload five tips and compare which documents match "hashing", "deserializing" and "queries".
**You're done when** you've found at least one query where the analyzers give different matches, and deleted the scratch index.

<details><summary>Solution sketch</summary>

Use `search_fields=["content_std"]` vs `search_fields=["content_en"]`. "hashing" typically matches "hash"/"hashed" only with the English analyzer. Use `analyze_text` to see the tokens and explain the difference.
</details>

### Exercise 3: OData filter workout
**Goal:** write filters for: (a) Python or language-neutral; (b) any of CWE-89, CWE-564 using `search.in`; (c) mandatory org rules only; (d) all fix pairs for CWE-502. Run each with `search_text="*"`.
**You're done when** each returns only matching documents and you've seen one 400 error from a deliberately broken filter.

<details><summary>Solution</summary>

(a) `language eq 'python' or language eq 'any'` (b) `search.in(cwe_id, 'CWE-89,CWE-564', ',')` (c) `kind eq 'org_standard' and mandatory eq true` (d) `kind eq 'fix_pair' and cwe_id eq 'CWE-502'`. A broken one: `language = 'python'` (OData uses `eq`, not `=`).
</details>

### Exercise 4: keyword vs vector vs hybrid on your index
**Goal:** for five queries (two with exact ids like `CWE-502`, `yaml.load`; three paraphrases), print the top 3 sources for `mode="keyword"`, `"vector"` and `"hybrid"`.
**You're done when** you have a table and can explain each winner using Skill 1's reasoning.

<details><summary>Solution sketch</summary>

```python
from rag.retrieve import retrieve

for q in [
    "CWE-502",
    "yaml.load",
    "attacker controls a file path",
    "objects created from uploaded bytes",
    "shell command built from request",
]:
    for m in ["keyword", "vector", "hybrid"]:
        print(m.ljust(7), q[:30].ljust(30), [p.source for p in retrieve(q, "python", 3, mode=m)])
```
</details>

### Exercise 5: semantic ranker
**Goal:** enable the semantic ranker (free plan), then compare `semantic=False` and `semantic=True` for the same five queries. Print `reranker_score`.
**You're done when** you can say whether reranking changed the top-1 for any query, and what reranker score floor would have removed obviously irrelevant results.

<details><summary>Solution sketch</summary>

Typical: relevant passages score 2–3+, tangential ones below ~1.5. A floor such as `min_reranker_score=1.5` drops the noise. Whether to enable it permanently is decided on the gold set in Skill 4, considering latency and cost.
</details>

### Exercise 6: idempotent schema
**Goal:** run `ensure_indexes` twice (no error). Then change `language` to `searchable=True` in `knowledge_index` and run again.
**You're done when** you've seen the incompatible-change error and can explain the versioned-index rebuild procedure (4.1). Revert the change.

<details><summary>Explanation</summary>

Changing attributes of an existing field is not allowed in place. The fix is a new index (`security-knowledge-v2`), full ingestion, evaluation, then switching `SEARCH_INDEX`.
</details>

### Exercise 7 (project-level): ship `retrieve()`
**Goal:** implement `rag/search_index.py`, `rag/retrieve.py` and `tests/test_rag_retrieve.py`; run `python -m rag.ingest`; run the PowerShell one-liner from Step 3 with three queries.
**You're done when** `pytest -q` and `ruff check .` are clean, the index document count matches the dry run, and each of the three queries returns its expected source in the top 5.

<details><summary>Checklist</summary>

`EMBED_DIMENSIONS` matches the deployment; both indexes exist in the portal; `retrieve()` logs one line per call with the filter and ids; no vectors are selected; no keys are in code (`git grep -i "search_api_key ="` finds only config).
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| 403 Forbidden with `DefaultAzureCredential` | Missing data-plane role, or RBAC not enabled on the service | Assign *Search Index Data Contributor* (+ *Search Service Contributor* for index management); `--auth-options aadOrApiKey`; wait a few minutes |
| 401 Unauthorized | Not signed in / wrong tenant / wrong key | `az login --tenant <id>`; check `SEARCH_API_KEY` is the admin key or blank |
| Can create documents but not indexes | Only *Data Contributor*, or a query key | Add *Search Service Contributor*, or use the admin key locally |
| `The field 'language' is not filterable` | Schema | Rebuild with `filterable=True` |
| `Invalid expression` in filter | `=` instead of `eq`, double quotes, missing parentheses | OData syntax: `language eq 'python'` |
| Filter matches nothing | Case or format mismatch (`cwe-89`, `Python`) | Normalise at ingest; filters are exact |
| Vector upload 400 about dimensions | `EMBED_DIMENSIONS` ≠ field dimension | Fix config; rebuild index if the model changed |
| Hybrid results seem to ignore vectors | `k_nearest_neighbors` too small | Use ~50 for the vector leg, `top` = k |
| Semantic query 400 | Semantic ranker not enabled or no semantic config | `az search service update --semantic-search free`; add the config |
| Search right after upload finds nothing | Near-real-time indexing | Wait 1–2 s or retry in tests |
| Results include huge payloads, slow | Selecting `content_vector` or all fields | Use `select` |
| Unexpected bill | Basic service left running | Delete unused services; budget alert |

---

## 8. Self-check quiz

1. What is the difference between a search service and an index?
2. Why must a field be `filterable` for `cwe_id eq 'CWE-89'`, and why isn't `searchable` enough?
3. Which SDK client manages index definitions, and which one queries documents?
4. What three named objects link a vector field to its HNSW parameters?
5. What does `upload_documents` do if a document with the same key exists?
6. Why can a batch upload "succeed" at HTTP level and still lose documents?
7. In a hybrid query, what are `k_nearest_neighbors` and `top`, and why is the first usually larger?
8. How do you escape a single quote in an OData string literal?
9. Why does `rag/retrieve.py` map languages through an allow-list instead of escaping?
10. What is `@search.reranker_score`'s range, and why is it more useful for thresholds than `@search.score`?
11. Which roles does ingestion need? Which do runtime agents need at minimum?
12. Name two index changes that require a rebuild.
13. Why is the `finding-memory` key the finding fingerprint?
14. Why is `similar_findings` advisory only?

<details><summary>Answers</summary>

1. The service is the billed resource (endpoint, capacity); an index is one schema + document collection inside it.
2. Filters use an exact-value structure that only exists for filterable fields; searchable fields are tokenised for relevance matching, not exact comparison.
3. `SearchIndexClient` manages indexes; `SearchClient` queries and writes documents.
4. Field → `VectorSearchProfile` → algorithm configuration (`HnswAlgorithmConfiguration` with `HnswParameters`).
5. Replaces it entirely (upsert).
6. Results are per document; individual documents can fail (`succeeded=False`) inside a 200 response.
7. `k_nearest_neighbors` = candidates from the vector leg fed to fusion; `top` = results returned. Larger k gives RRF more candidates to fuse.
8. Double it: `'O''Reilly'`.
9. Allow-lists guarantee only known values reach the filter (and normalise aliases like `py`); escaping only prevents syntax breakage, not unexpected but valid values.
10. 0–4; it's on a fixed scale across queries, whereas RRF/BM25 scores are relative to each query.
11. Ingestion: *Search Index Data Contributor* + *Search Service Contributor*. Runtime agents: *Search Index Data Reader*.
12. Changing a field's type/analyzer/attributes, changing `vector_search_dimensions`, changing the key.
13. So the same finding across scans maps to the same document (upsert, no duplicates), consistent with Cosmos memory.
14. Its contents derive from untrusted repository code and similarity isn't proof; suppression requires an audited human decision in Cosmos.
</details>

---

## 9. Interview / design-review questions

**Q1. Why not keep the knowledge base in Cosmos DB with its vector search instead of Azure AI Search?**

<details><summary>Model answer</summary>

Cosmos DB for NoSQL does support vector indexing and full-text search, and for the findings memory it is attractive (one store). For the knowledge base, AI Search offers mature BM25 with language analyzers, built-in hybrid RRF, a semantic reranker, faceting and a portal search explorer: all features retrieval quality depends on. The project document specifies AI Search for knowledge and a separate AI Search index for semantic memory, with Cosmos for operational state. I'd keep that split and note Cosmos vector search as an alternative in the design note.
</details>

**Q2. How would you roll out a schema change to production without downtime?**

<details><summary>Model answer</summary>

Version the index: create `security-knowledge-v2` from code, ingest into it (the ingestion is idempotent and source-driven), run the retrieval gold set and compare with v1, switch `SEARCH_INDEX` via a Container Apps revision (or an index alias where supported), watch logs and metrics, keep v1 for rollback, then delete it. Never mutate the live index destructively.
</details>

**Q3. An agent tool takes a `language` argument from the LLM. What can go wrong and how do you protect it?**

<details><summary>Model answer</summary>

The LLM's arguments can be influenced by prompt injection in scanned code, so treat them as untrusted. Concatenating them into OData allows filter injection (widening or narrowing results, or causing errors). Protection: a typed args schema with an enum (`python | javascript | any`), an allow-list mapping in `retrieve()`, regex validation for CWE ids, clamping `k`, and quoting/escaping any remaining string values. Plus least-privilege: the runtime identity can only read.
</details>

**Q4. Retrieval latency doubles under load during a batch of PR scans. How do you investigate?**

<details><summary>Model answer</summary>

Separate the legs: embedding latency (AOAI 429s/backoff?), search latency (service diagnostics in Log Analytics: throttling, query duration), semantic ranker latency. Check client reuse (no per-call client construction), embedding cache hit rate, `top`/`select` sizes. Remedies: add a replica (query throughput), reduce parallelism, cache, disable semantic ranking if it doesn't pay for itself in the gold-set numbers.
</details>

**Q5. How do you keep costs under control for this service?**

<details><summary>Model answer</summary>

The fixed hourly charge dominates: one Basic unit, 1 replica, 1 partition for dev; delete dev services when idle; a budget alert (Phase 13). Use the semantic ranker's free tier only if the evaluation shows a gain. Keep vectors at a dimension that fits the tier; consider compression or `stored=False` at scale. At query time, cost is mostly the downstream LLM tokens, which small `top` controls.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Search service** | The Azure resource hosting indexes, billed per search unit-hour |
| **Index** | Schema + documents; the unit you query |
| **Document** | A JSON object matching the index fields |
| **Key field** | Unique string id of a document |
| **Field attributes** | `searchable`, `filterable`, `facetable`, `sortable`, `retrievable` |
| **Analyzer** | Text processing at index/query time (tokenise, lower-case, stem/lemmatise) |
| **Vector field** | `Collection(Edm.Single)` with dimensions and a vector profile |
| **Vector profile** | Named binding of a vector field to an algorithm (and optional vectorizer/compression) |
| **HNSW configuration** | Algorithm parameters `m`, `efConstruction`, `efSearch`, metric |
| **Semantic configuration** | Title/content/keyword fields used by the semantic ranker |
| **OData filter** | Boolean expression language for `$filter` |
| **`search.in`** | OData function testing membership in a delimited list |
| **Pre-filtering** | Applying the filter before vector search (default) |
| **RRF** | Reciprocal Rank Fusion, used for hybrid queries |
| **`@search.score`** | Relevance score (meaning depends on query type) |
| **`@search.reranker_score`** | Semantic ranker score, 0–4 |
| **Admin key / query key** | Full-access / read-only API keys |
| **Search Index Data Reader/Contributor** | RBAC roles for reading / writing documents |
| **Search Service Contributor** | RBAC role for managing index definitions |
| **Replica / partition** | Units of query throughput / storage |
| **Semantic memory** | The `finding-memory` index of confirmed-finding embeddings |

---

## 11. Further reading (official)

* Azure AI Search documentation home: <https://learn.microsoft.com/azure/search/>
* Create an index: <https://learn.microsoft.com/azure/search/search-how-to-create-search-index>
* Vector search overview and creating a vector index: <https://learn.microsoft.com/azure/search/vector-search-overview>, <https://learn.microsoft.com/azure/search/vector-search-how-to-create-index>
* Hybrid search: <https://learn.microsoft.com/azure/search/hybrid-search-overview>
* Semantic ranking: <https://learn.microsoft.com/azure/search/semantic-search-overview>
* OData filter syntax: <https://learn.microsoft.com/azure/search/search-query-odata-filter>
* Analyzers: <https://learn.microsoft.com/azure/search/search-analyzers>
* Role-based access control: <https://learn.microsoft.com/azure/search/search-security-rbac>
* Service limits: <https://learn.microsoft.com/azure/search/search-limits-quotas-capacity>
* Choose a tier / pricing: <https://learn.microsoft.com/azure/search/search-sku-tier>
* Python SDK (`azure-search-documents`) reference: <https://learn.microsoft.com/python/api/overview/azure/search-documents-readme>
* SDK samples on GitHub: <https://github.com/Azure/azure-sdk-for-python/tree/main/sdk/search/azure-search-documents/samples>

---

## 12. Next step

Continue with **[Phase 4 · Skill 4: Retrieval evaluation and LangChain tools](phase4_skill4_retrieval_evaluation_and_langchain_tools.md)**, where you prove the index meets the ≥ 9/10 checkpoint, run the top-k / hybrid / chunk-size experiments, and wrap `retrieve()` as the `security_knowledge_search` tool the scanner will use in Phase 5.
