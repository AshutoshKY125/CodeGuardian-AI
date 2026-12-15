# Phase 4 · Skill 2: Chunking and Ingestion

> **Where this skill is used in CodeGuardian**
>
> | Phase | What uses it | Files |
> |---|---|---|
> | 4 · RAG knowledge base | Turning OWASP, CWE, secure-coding guides, org standards and fix pairs into clean, labelled, embedded chunks | `rag/data/` (sources + `manifest.json`), `rag/ingest.py` |
> | 5–6 · Scanner and validators | Retrieve those chunks through `security_knowledge_search` | `rag/retrieve.py`, `rag/tool.py` |
> | 7 · Memory | The same "deterministic id + content hash + upsert" idea is reused for the `finding-memory` index | `rag/search_index.py`, Phase 7 code |
> | 13 · Hardening | Scheduled re-ingestion, data-quality gates in CI | `rag/ingest.py --dry-run` in CI |
>
> **Prerequisites:** [Phase 4 · Skill 1: Embeddings and vector search](phase4_skill1_embeddings_and_vector_search.md) (you have `rag/clients.py` with `embed_texts`), [Phase 2 · Skill 2: Pydantic](../phase02_project_skeleton/phase2_skill2_pydantic.md), [Phase 2 · Skill 3: Testing with pytest](../phase02_project_skeleton/phase2_skill3_pytest.md).
>
> **Estimated study time:** 8–10 hours (3 h reading, 5–7 h building `rag/ingest.py` and its tests, plus collecting sources).
>
> **Learning objectives.** By the end you can:
> 1. Choose, license-check and record knowledge sources in a manifest.
> 2. Convert sources to clean Markdown/text and explain why format matters for retrieval.
> 3. Count tokens with `tiktoken` and explain why tokens, not characters, are the unit of chunking.
> 4. Implement fixed-size, recursive, heading-aware, one-chunk-per-entity and pair chunking, and pick the right one per source.
> 5. Configure chunk size (500–800 tokens) and overlap (10–15%) and justify the numbers.
> 6. Design chunk metadata (`source, topic, language, cwe_id, owasp_id, mandatory`) for filtering and citations.
> 7. Generate deterministic chunk ids and make re-ingestion idempotent (unchanged chunks are skipped, stale chunks deleted).
> 8. Embed in batches with retry and backoff, and gate the pipeline on data-quality checks.

---

## 1. Why this skill exists

Retrieval can only return what ingestion put in the index, **in the shape ingestion gave it**. Most RAG quality problems are ingestion problems that look like model problems:

* The scanner asks about `yaml.load`, and the right advice exists, but it was split across two chunks, so neither chunk alone looks relevant.
* The right chunk is retrieved, but it is 4,000 tokens of a whole cheat sheet, so the key sentence is buried and the prompt is expensive.
* A chunk about Java deserialisation is returned for a Python file, because nothing records the language.
* After you fixed a typo in the org standards and re-ran ingestion, the index now holds both the old and the new rule, and the agent cites the old one.

### Mental model: preparing index cards for an open-book exam

You are allowed one box of index cards in an exam. A good card:

* covers **one idea** completely (not half an idea, not five),
* has a **header** saying where it came from ("OWASP SQLi Cheat Sheet › Defense Option 1"),
* has **tags** in the corner (`CWE-89`, `python`, `mandatory`) so you can grab the right subset fast,
* has a **card number** that stays the same when you rewrite the card, so you replace it instead of adding a duplicate.

Ingestion is the card-making factory:

```
 rag/data/  ──► LOAD ──► CONVERT ──► CHUNK ──► LABEL ──► CHECK ──► EMBED ──► UPSERT ──► PRUNE
 (sources +     read     clean       split     metadata   quality   batches   by id     delete
  manifest)     files    Markdown    by        + id +     gate      + retry   (skip     stale ids
                                     tokens    hash                           unchanged)
```

Every arrow is a function in `rag/ingest.py`, and every function is unit-testable without Azure, except the last three.

---

## 2. Level 1 · Foundations (beginner)

Work in your scratch folder for Levels 1–3:

```powershell
cd $HOME\scratch\embeddings; .\.venv\Scripts\Activate.ps1
pip install tiktoken pydantic
```

### 2.1 What is a "document", a "chunk" and a "source"?

* A **source** is where knowledge comes from: "OWASP SQL Injection Prevention Cheat Sheet", "MITRE CWE list", "Acme secure coding standard".
* A **document** is a loaded file from a source (one Markdown file, one CSV).
* A **chunk** is the unit you embed, index and retrieve: a passage of a few hundred tokens plus metadata.

The search index holds chunks, not documents. When an agent "retrieves", it gets chunks.

### 2.2 Tokens, not characters

Models read **tokens**: pieces of words. Limits and prices are in tokens, so chunk sizes must be in tokens too.

```python
# tokens.py
import tiktoken

enc = tiktoken.get_encoding("cl100k_base")  # the tokenizer used by text-embedding-3-*
text = "Use parameterized queries: cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))"
ids = enc.encode(text)
print(len(ids), "tokens for", len(text), "characters")
print(ids[:8])
print([enc.decode([i]) for i in ids[:8]])
```

Output:

```
23 tokens for 90 characters
[10464, 5852, 1534, 20126, 25, 8291, 7925, 493]
['Use', ' parameter', 'ized', ' queries', ':', ' cursor', '.execute', "('"]
```

Rules of thumb for English prose: 1 token ≈ 4 characters ≈ 0.75 words. Code is **denser** (more tokens per character) because of punctuation and identifiers. So "800 characters" might be 200 tokens of prose or 300 tokens of code. Always measure with the real tokenizer.

> Why `cl100k_base`? It is the encoding for `text-embedding-3-small/large`. Chat models such as GPT-4o / GPT-4.1 use `o200k_base`. For chunking for *embedding*, use the embedding model's encoding. `tiktoken.encoding_for_model("text-embedding-3-large")` returns it too. *Version-sensitive: check `pip show tiktoken`.*

### 2.3 Why chunk at all?

Three reasons:

1. **Input limit.** Embedding models accept at most 8,191 tokens per input. A long cheat sheet won't fit.
2. **Precision.** One vector for a 5,000-token document is an "average" of many topics; it is close to everything and to nothing. A 600-token chunk about "Defense Option 1: Prepared Statements" has a sharp meaning.
3. **Prompt budget.** You paste chunks into the LLM's prompt. Five 700-token chunks is 3,500 tokens; five whole documents would be 25,000.

But chunks that are **too small** lose context ("Use this instead." — instead of what?). The project's target, **500–800 tokens with 10–15% overlap**, is a widely used middle ground for reference text. Skill 4 shows you how to test whether it's right for your data.

### 2.4 Strategy 1: fixed-size chunking

The simplest approach: cut every N tokens.

```python
# fixed.py
import tiktoken

enc = tiktoken.get_encoding("cl100k_base")


def fixed_chunks(text: str, size: int = 600, overlap: int = 80) -> list[str]:
    ids = enc.encode(text)
    step = size - overlap
    return [enc.decode(ids[i : i + size]) for i in range(0, max(len(ids) - overlap, 1), step)]


doc = " ".join(f"Sentence {i} explains parameterized queries." for i in range(400))
chunks = fixed_chunks(doc)
print(len(chunks), [len(enc.encode(c)) for c in chunks][:4])
print(repr(chunks[1][:60]))
```

Typical output:

```
6 [600, 600, 600, 600]
' 69 explains parameterized queries. Sentence 70 explains ...'
```

Notice the second chunk starts in the middle of a sentence. Fixed-size chunking is predictable and fast, but it **ignores structure**: it cuts sentences, code blocks and tables in half. Use it only as a last resort for unstructured text.

### 2.5 Overlap

Overlap repeats the end of chunk *n* at the start of chunk *n+1*:

```
chunk 1: [==================== 600 ====================]
chunk 2:                                    [== 80 ==][================ 520 ===============]
                                            (repeated)
```

Why? If a key idea straddles the boundary, overlap makes sure at least one chunk contains it whole. 10–15% of the chunk size is the usual band: below that, boundary ideas get lost; above that, you pay to store and embed the same text many times and retrieval returns near-duplicate chunks.

### 2.6 Strategy 2: recursive splitting

**Recursive splitting** tries the most meaningful separator first and falls back to finer ones only when a piece is still too big:

```
 section  ─(too big)→  paragraphs ("\n\n")  ─(still too big)→  lines ("\n")  ─(still)→  tokens
```

Then it **packs** consecutive small pieces back together up to the target size. This keeps paragraphs whole whenever possible. LangChain's `RecursiveCharacterTextSplitter` is the best-known implementation; we write our own in Level 4 so that it counts tokens, never cuts inside a fenced code block, and has no extra dependency.

### 2.7 Strategy 3: heading-aware (structure-aware) chunking

Markdown sources (OWASP cheat sheets, secure-coding guides) already have structure: `#`, `##`, `###` headings. Heading-aware chunking:

1. splits the document into **sections** at headings,
2. remembers the **heading trail** (for example `SQL Injection Prevention › Primary Defenses › Defense Option 1`),
3. chunks each section separately (recursively, if long),
4. prefixes each chunk with its trail.

That prefix (a *contextual header*) is surprisingly powerful: a chunk that says only "Use prepared statements with bind variables" now also contains "SQL Injection Prevention Cheat Sheet", which helps both keyword and vector search, and gives you a human-readable citation for free.

### 2.8 Strategy 4: one chunk per entity

Some sources are naturally a list of **entities**: CWE entries, organisation rules, API reference items. Each entity is already a self-contained unit with an id. Chunk exactly one entity per chunk and put its id in metadata (`cwe_id`, `rule_id`). Splitting a CWE entry across chunks, or packing two CWEs into one, would break the most useful filter you have (`cwe_id eq 'CWE-89'`).

### 2.9 Strategy 5: pair chunks

Remediation examples are **pairs**: vulnerable code and fixed code. Separately, the "before" chunk teaches the agent nothing about the fix, and the "after" chunk looks like ordinary code. Keep them **in the same chunk**, with a short explanation:

```
CWE-89 remediation (python): f-string SQL to parameterized query

Vulnerable:
    cur.execute(f"SELECT * FROM users WHERE name = '{name}'")

Fixed:
    cur.execute("SELECT * FROM users WHERE name = %s", (name,))

Why: Parameters are sent separately from the SQL text, so input cannot change the query structure.
```

### 2.10 Choosing a strategy per source (the CodeGuardian table)

This table comes straight from the project document's section 4.6, *RAG Knowledge Base Design*:

| Source | Content | Strategy | Key metadata |
|---|---|---|---|
| OWASP Top 10 and cheat sheets | Vulnerability classes, secure coding guidance | Heading-aware, section-level | `owasp_id`, `language`, `topic` |
| CWE entries (selected) | Weakness descriptions, examples, mitigations | One chunk per weakness | `cwe_id` (+ severity hint) |
| Language secure-coding guides | Python / JavaScript practices | Heading-aware | `language` |
| Organisation coding standards | Naming, error handling, logging, dependency policy | One chunk per rule | `rule_id`, `mandatory` |
| Remediation patterns | Before/after fixes | Pair chunks | `cwe_id`, `language` |

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Collecting sources and checking licences

You are building an internal tool that stores and redistributes passages from other people's documents, so licences matter. Record the licence for every source in the manifest (3.3), and show attribution (source title and URL) in citations.

| Source | Where | Format | Licence (check the source; it can change) |
|---|---|---|---|
| OWASP Top 10 (2021) | GitHub repo `OWASP/Top10`, folder `2021/docs/` | Markdown | Creative Commons BY-SA 4.0 |
| OWASP Cheat Sheet Series | GitHub repo `OWASP/CheatSheetSeries`, folder `cheatsheets/` | Markdown | Creative Commons BY-SA 4.0 |
| MITRE CWE | cwe.mitre.org → *Downloads* (CSV per view, or XML) | CSV / XML | MITRE CWE Terms of Use (free use with the copyright notice) |
| Python secure coding | Python docs security considerations, Bandit docs, your trainer's guide | HTML / Markdown | PSF / Apache 2.0 / internal |
| JavaScript secure coding | OWASP Node.js / Nodejs Security cheat sheets | Markdown | CC BY-SA 4.0 |
| Org coding standards | Provided by the trainer (sample) | Markdown | Internal |
| Remediation pairs | Written by you, based on the above | JSONL | Internal |

Practical tips:

* **Be selective.** Start with the cheat sheets that match your seeded vulnerabilities (SQL injection, OS command injection, deserialisation, cryptographic storage, secrets management, XSS, input validation, logging) and the CWEs they map to (CWE-89, 78, 77, 22, 79, 502, 327, 328, 798, 259, 312, 532, 20, 611, 918, 400…). A focused corpus of a few hundred chunks beats a sprawling one for this project.
* **Pin versions.** Record the commit or download date in the manifest so you can reproduce the index.
* **Don't scrape what has a download.** OWASP publishes Markdown on GitHub; MITRE publishes CSV and XML. Downloading the official files is cleaner and more reliable than scraping HTML.

Getting the OWASP Markdown with Git (PowerShell, outside the repo):

```powershell
cd $HOME\scratch
git clone --depth 1 https://github.com/OWASP/CheatSheetSeries.git
git clone --depth 1 https://github.com/OWASP/Top10.git
# copy only what you need into the repo:
$dst = "C:\Users\Administrator\Desktop\Trainings\capstone_demo\rag\data\owasp"
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item .\CheatSheetSeries\cheatsheets\SQL_Injection_Prevention_Cheat_Sheet.md $dst
Copy-Item .\CheatSheetSeries\cheatsheets\OS_Command_Injection_Defense_Cheat_Sheet.md $dst
Copy-Item .\CheatSheetSeries\cheatsheets\Deserialization_Cheat_Sheet.md $dst
Copy-Item .\Top10\2021\docs\A03_2021-Injection.md $dst
```

File names in these repositories occasionally change; browse the folder if a path is missing.

### 3.2 Converting to Markdown/text

Embeddings are computed from text, so **whatever noise you ingest, you embed**: navigation menus, cookie banners, page numbers, repeated footers. Clean first:

| Input | Conversion | Watch out for |
|---|---|---|
| Markdown (OWASP) | Use as is; strip front matter and HTML comments | Relative image links, badges, tables of contents |
| HTML | Extract the main content (e.g. `BeautifulSoup`, select the article element), convert to Markdown | Menus, footers, "edit this page" links |
| PDF | Text extraction (e.g. `pypdf`) | Hyphenation, headers/footers on every page, broken tables |
| CSV / XML (CWE) | Parse fields and build your own text | Field delimiters such as `::` inside CWE CSV columns |
| DOCX | `python-docx` paragraphs with heading styles | Tables, tracked changes |

A small cleaner for OWASP Markdown:

```python
import re


def clean_markdown(md: str) -> str:
    md = re.sub(r"^---\n.*?\n---\n", "", md, flags=re.S)  # YAML front matter
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)  # HTML comments
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)  # images
    md = re.sub(r"\n{3,}", "\n\n", md)  # collapse blank lines
    return md.strip()
```

Keep **code blocks** intact: in security guidance, the code example is often the most valuable part.

### 3.3 The manifest: one place that describes every source

Rather than hard-coding sources in Python, describe them in `rag/data/manifest.json`. Ingestion reads the manifest; adding a source is a data change, not a code change.

```json
{
  "sources": [
    {"source": "owasp-cs-sql-injection", "kind": "owasp", "loader": "markdown",
     "path": "owasp/SQL_Injection_Prevention_Cheat_Sheet.md",
     "title": "OWASP SQL Injection Prevention Cheat Sheet",
     "url": "https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html",
     "license": "CC BY-SA 4.0", "topic": "injection", "language": "any",
     "owasp_id": "A03:2021", "cwe_id": "CWE-89"},

    {"source": "cwe", "kind": "cwe", "loader": "cwe_csv", "path": "cwe/cwe_selected.csv",
     "title": "MITRE CWE", "url": "https://cwe.mitre.org/", "license": "MITRE CWE Terms of Use",
     "topic": "weakness", "language": "any",
     "cwe_owasp_map": {"CWE-89": "A03:2021", "CWE-78": "A03:2021", "CWE-79": "A03:2021",
                       "CWE-502": "A08:2021", "CWE-798": "A07:2021", "CWE-327": "A02:2021"}},

    {"source": "guide-python", "kind": "guide", "loader": "markdown",
     "path": "guides/python_secure_coding.md", "title": "Python Secure Coding Guide",
     "url": "", "license": "internal", "topic": "secure-coding", "language": "python"},

    {"source": "org-standards", "kind": "org_standard", "loader": "org_rules",
     "path": "org/org_standards.md", "title": "Acme Secure Coding Standard",
     "url": "", "license": "internal", "topic": "org-standard", "language": "any"},

    {"source": "fix-pairs", "kind": "fix_pair", "loader": "fix_pairs", "path": "fixes/fix_pairs.jsonl",
     "title": "Remediation patterns", "url": "", "license": "internal",
     "topic": "remediation", "language": "any",
     "cwe_owasp_map": {"CWE-89": "A03:2021", "CWE-502": "A08:2021"}}
  ]
}
```

Notes on the design:

* `source` is a short, stable slug. It appears in every chunk id and in every citation, so **never rename it casually**.
* `kind` selects behaviour and supports filters (`kind eq 'fix_pair'`).
* `loader` names the function that parses this file type.
* Source-level defaults (`language`, `owasp_id`, `cwe_id`) are inherited by every chunk unless the loader overrides them (for example the CWE loader sets `cwe_id` per row).
* `cwe_owasp_map` lets CWE and fix-pair chunks carry an `owasp_id` too. Fill it from the OWASP Top 10 2021 "mapped CWEs" lists.
* The OWASP id format is `A03:2021`, which matches the `Finding.owasp` validator in `common/models.py` (`^A\d{2}:\d{4}\b`), and the CWE format `CWE-89` matches `Finding.cwe` (`^CWE-\d+$`). Keeping the index and the schema in the same format means an agent can copy an id from a passage straight into a `Finding`.

### 3.4 Metadata design

Metadata does three jobs: **filtering** (only Python or language-neutral guidance), **citation** (which document, which section) and **debugging** (why was this chunk returned?). The recommended fields from the project document, plus a few practical additions:

| Field | Type | Example | Purpose |
|---|---|---|---|
| `id` | string (key) | `owasp-cs-sql-injection-9af44133dac6e6889717` | Stable identity for upserts |
| `content` | text | `OWASP SQLi Cheat Sheet > … \n\n Prepared statements …` | What is searched and shown |
| `content_vector` | float[3072] | | Vector search |
| `source` | string | `owasp-cs-sql-injection` | Citation, filtering, pruning |
| `topic` | string | `injection`, `weakness`, `remediation` | Filtering, facets |
| `language` | string | `python`, `javascript`, `any` | Filter: `language eq 'python' or language eq 'any'` |
| `cwe_id` | string or null | `CWE-89` | Filter and mapping to `Finding.cwe` |
| `owasp_id` | string or null | `A03:2021` | Mapping to `Finding.owasp` |
| `mandatory` | bool | `true` | Org rules that must be enforced |
| *additions* | | | |
| `title` | string | heading trail | Citations; semantic ranker title field |
| `kind` | string | `owasp`, `cwe`, `guide`, `org_standard`, `fix_pair` | Filtering, evaluation matchers |
| `rule_id` | string or null | `ORG-DB-001` | Citing org rules |
| `url` | string | link to the public page | Attribution |
| `content_hash` | string | sha256 of `content` | Skip unchanged chunks on re-ingest |

Two design choices worth understanding:

* **`language = "any"` instead of null.** OData filters on null are awkward (`language eq null`), and you want "Python OR language-neutral" in one clause. A sentinel value makes that simple.
* **`cwe_id` is a single string, not a list.** That makes the filter `cwe_id eq 'CWE-89'` work exactly as the project asks. A cheat sheet that covers several CWEs gets its *primary* CWE; the others still match through keyword and vector search because the text mentions them. If you later need multi-valued tags, use a `Collection(Edm.String)` field and the filter `cwe_ids/any(c: c eq 'CWE-89')` (Skill 3).

### 3.5 Deterministic chunk ids

Each chunk needs a key. Three options:

| Id scheme | Re-run with no changes | Edit one paragraph | Problem |
|---|---|---|---|
| Random UUID | Every chunk duplicated | Duplicated | Index grows forever |
| Hash of **content** | Same ids (good) | Edited chunk gets a new id; the old one stays | Stale chunks pile up unless you prune |
| Hash of **location** (source + heading trail + part number) | Same ids | Same id, new content → overwritten | Must detect "changed" separately (content hash) |

CodeGuardian uses **location-based ids plus a content hash**:

```python
import hashlib, re


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "x"


def chunk_id(source: str, section_path: list[str], part: int) -> str:
    raw = f"{source}|{' > '.join(section_path)}|{part}"
    return f"{slug(source)}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"


print(chunk_id("owasp-cs-sql-injection", ["SQL Injection Prevention Cheat Sheet", "Primary Defenses"], 0))
# owasp-cs-sql-injection-<20 hex chars>, identical on every run
```

Azure AI Search keys may contain only letters, digits, `_`, `-` and `=`, which this format respects. The readable prefix makes debugging easier ("why is `cwe-…` showing up?").

### 3.6 Idempotent re-ingestion

*Idempotent* means running ingestion twice gives the same index as running it once. The algorithm:

```
1. Build all chunks locally          → {id: content_hash}           ("desired state")
2. Read the index for these sources  → {id: content_hash}           ("current state")
3. new or changed  = ids where desired hash != current hash         → embed + upload
4. unchanged       = ids where hashes match                         → skip (no embedding cost)
5. stale           = ids in current but not in desired              → delete
```

This is the same reconcile-desired-with-current idea used by Kubernetes, Terraform and `az ... create` scripts that check "show" first (like `infra/provision.sh`). It gives you cheap re-runs, safe edits and no duplicates.

### 3.7 Batching embeddings with retry and backoff

You learned in Skill 1 that the embedding API accepts lists. For ingestion:

* **Batch size** 16–128 inputs. With 650-token chunks, 64 inputs ≈ 42,000 tokens per request. If your deployment has 30K TPM (the `CAPACITY=30` default in `provision.sh` gives roughly 30,000 tokens per minute), one such batch already exceeds a minute's quota, so expect 429s. Either raise the embedding deployment's capacity, or reduce the batch size and accept a slower ingest.
* **Retry only transient errors**: 429 (rate limit), timeouts, connection errors, 5xx. Never retry 400 (bad input) or 401/403 (auth): they won't fix themselves.
* **Exponential backoff with jitter**: wait `random(0, min(cap, base^attempt))` seconds. Jitter prevents many workers retrying in lockstep. If the response has a `Retry-After` header, honour it.

```python
import random, time

RETRYABLE = ("RateLimitError", "APITimeoutError", "APIConnectionError", "InternalServerError")


def with_backoff(fn, *args, attempts=6, base=2.0, cap=60.0):
    for attempt in range(1, attempts + 1):
        try:
            return fn(*args)
        except Exception as exc:
            if type(exc).__name__ not in RETRYABLE or attempt == attempts:
                raise
            retry_after = getattr(getattr(exc, "response", None), "headers", {}).get("retry-after")
            delay = float(retry_after) if retry_after else random.uniform(0, min(cap, base**attempt))
            time.sleep(delay)
```

The `openai` client already retries (`max_retries`, set to 6 in `rag/clients.py`). The outer loop is for long ingests where an occasional burst of 429s outlasts the client's retries. Libraries such as `tenacity` do the same thing declaratively; the hand-written version shows you exactly what happens.

### 3.8 Data quality checks

A **quality gate** runs before any Azure call and refuses to ingest bad data. Checks worth having:

| Check | Severity | Why |
|---|---|---|
| Empty chunk | Error | The embedding API rejects it |
| Chunk > max tokens | Error | Breaks the size contract |
| Chunk < ~40 tokens | Warning | Usually a heading with no body: low-value noise |
| Duplicate id | Error | Two chunks would overwrite each other |
| Duplicate content | Warning | Same text from two sources; wastes top-k slots |
| Unknown `kind` / `language` | Error | Breaks filters silently |
| Malformed `cwe_id` / `owasp_id` | Error | Agents would copy a bad id into a `Finding` |
| CWE chunk without `cwe_id`, org rule without `rule_id` | Error | Loses the most useful filter/citation |
| Secret-looking strings | Error | Rule 5: no secrets anywhere |
| "Ignore previous instructions" style phrases | Warning | Possible prompt injection in a source |
| Licence missing in the manifest | Error | Legal/attribution |

A pipeline that fails loudly on bad data is the ingestion equivalent of *fail closed*.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Chunk size is a hypothesis, not a constant

500–800 tokens is a sensible starting point, not a truth. Effects to expect:

* **Smaller chunks (200–400)**: more precise matches, better for short factual queries ("which CWE is pickle?"), but more chunks, more near-duplicates in top-k, and less context per passage.
* **Larger chunks (800–1,200)**: more context per passage, better for "explain and fix" queries, but blurrier vectors and higher prompt cost.

Treat it as an experiment: ingest the same sources twice with different `TARGET_TOKENS` into two indexes, run the gold set from Skill 4 on both, and record hit@k and MRR. Choose with data.

### 4.2 Token budget: header + body

The contextual header ("OWASP SQL Injection Prevention Cheat Sheet > Primary Defenses > Defense Option 1…") counts against the chunk budget. The packing function must reserve room for it, or chunks will exceed `MAX_TOKENS`. In the Level 4 code, `budget = MAX_TOKENS - header_tokens`.

### 4.3 Code blocks are atomic

Never split inside a fenced code block: half a code example is worse than none, and an unclosed ```` ``` ```` fence can make the rest of the chunk render as code. Track fence state while splitting (the Level 4 `_blocks` function does). If a single code block is larger than the budget (rare in cheat sheets), split it by lines as a last resort and accept it.

### 4.4 Overlap pitfalls

* Overlap duplicates text, so **duplicate retrieval** rises: two adjacent chunks can both appear in top-5, wasting a slot. Mitigations: keep overlap at ~10–15%, and optionally deduplicate results by `(source, section)` in `retrieve()`.
* Overlap across **section boundaries** is usually wrong: the end of "Defense Option 1" prefixed to "Defense Option 2" mixes topics. Apply overlap only within a section (the Level 4 code does, because each section is packed separately).
* Entity and pair chunks get **no overlap**: each one is complete by construction.

### 4.5 Scale and resumability

At CodeGuardian's size (hundreds to a few thousand chunks) a single-process ingest finishes in minutes. At larger scale:

* **Upload after each embedded batch**, not at the end, so a crash halfway loses at most one batch; the next run's hash comparison skips what already landed.
* **Bound concurrency** (e.g. 4 workers) to stay under TPM.
* **Upload batch size** is limited by request size (16 MB) and count (1,000 documents per batch). A 3,072-dim vector serialised as JSON is roughly 60 KB, so keep upload batches around 100 documents.
* Azure AI Search also offers **indexers** and **integrated vectorization** (a skillset that chunks and embeds for you from Blob Storage). They are good for large document estates. CodeGuardian uses a "push" pipeline in Python because it needs custom chunking per source type and custom metadata, and because writing it teaches the concepts.

### 4.6 Security of the ingestion pipeline

* **Sources are curated.** Only files listed in the manifest are ingested. Never point the ingester at a scanned repository (rule 4: repository content is untrusted).
* **Secrets.** The quality gate blocks chunks that look like private keys or tokens. Some security docs contain *example* secrets; redact them in your copy (replace with `<example-key>`).
* **Prompt-injection text in sources.** Even reputable sources can contain phrases like "ignore previous instructions" as *examples* of attacks (the OWASP LLM materials do). The gate warns; a human decides whether to keep it. Retrieval output is always wrapped as reference data (Skill 4).
* **Least privilege.** The ingest job needs *Search Index Data Contributor* (write documents) and *Search Service Contributor* (create/update the index definition). The runtime agents only need *Search Index Data Reader*. In this project `infra/provision.sh` gives the shared managed identity the Contributor roles for simplicity; in a stricter setup, give ingestion its own identity.
* **Supply chain.** Pin the commit of the OWASP repos you copied from and record the CWE download version.

### 4.7 Testing the pipeline

Everything up to "embed" is pure Python, so test it thoroughly without Azure:

* Section splitting ignores `#` inside code fences.
* No chunk exceeds `MAX_TOKENS` (property-style test over all real sources: run the chunker on `rag/data/` in CI).
* Chunk ids are stable across runs and change when the location changes.
* Org rules parse `Mandatory: yes` into `True`.
* Fix pairs keep before and after in one chunk.
* Quality gate catches a planted secret and a malformed CWE id.
* The reconcile logic (new/changed/unchanged/stale) with a fake search client.

Run `python -m rag.ingest --dry-run` in CI (a pre-commit hook or a GitHub Actions step) so a bad source edit fails the build before it reaches the index.

### 4.8 Observability and cost

Log per run: sources processed, chunk count, total tokens, new/changed/unchanged/stale counts, embedding tokens billed, duration, and failures. Keep a copy of the dry-run output (`rag/data/.chunks.jsonl`, gitignored) to inspect chunk boundaries by eye. Cost is dominated by the first full ingest (well under a dollar at this size, Skill 1); re-runs cost almost nothing because unchanged chunks are skipped.

---

## 5. Level 4 · Applying it in CodeGuardian

**You will build this.** The target layout:

```
rag/
  __init__.py            (exists)
  clients.py             (Skill 1)  aoai_client, embed_texts, search_index_client
                                    (auth comes from common/azure_clients.py)
  search_index.py        (Skill 3)  index definitions, ensure_indexes()
  ingest.py              (this guide)
  retrieve.py            (Skill 3)
  tool.py                (Skill 4)  security_knowledge_search
  data/
    .gitkeep             (exists)
    manifest.json
    owasp/*.md
    cwe/cwe_selected.csv
    guides/python_secure_coding.md, javascript_secure_coding.md
    org/org_standards.md
    fixes/fix_pairs.jsonl
tests/
  test_rag_ingest.py
```

Add the new dependency to `requirements.txt` (keep the file's style; pin exact versions once validated):

```
tiktoken>=0.8
```

Add `rag/data/.chunks.jsonl` to `.gitignore` (it is a generated artefact).

### Step 1: Prepare the data files

1. Copy 6–10 OWASP cheat sheets and the relevant OWASP Top 10 pages into `rag/data/owasp/` (3.1).
2. CWE: from cwe.mitre.org → *Downloads*, get the CSV for the "Research Concepts" view (1000) or "Software Development" view (699). Filter it to the CWEs you need (about 30–40) and save as `rag/data/cwe/cwe_selected.csv`. You can filter with a few lines of Python, or in Excel; keep the header row. The loader uses the columns `CWE-ID`, `Name`, `Description`, `Extended Description` and `Potential Mitigations`. *Version-sensitive: MITRE's CSV columns occasionally change; open the file and check the header before running.*
3. Write `rag/data/org/org_standards.md` in this format (the trainer's sample standard converts easily):

   ```markdown
   # Acme Secure Coding Standard

   ### ORG-DB-001: All SQL goes through parameterized queries
   Mandatory: yes
   Language: python

   Never build SQL with f-strings, `%` formatting or concatenation. Use `cursor.execute(sql, params)`.

   ### ORG-LOG-002: Do not log secrets
   Mandatory: yes
   Language: any

   Never log tokens, passwords or connection strings. Use `common.logging.mask_secrets`.
   ```

4. Write 10–20 fix pairs in `rag/data/fixes/fix_pairs.jsonl`, one JSON object per line, covering your seeded vulnerability types:

   ```json
   {"id": "fix-sqli-py-001", "cwe_id": "CWE-89", "language": "python", "title": "f-string SQL to parameterized query", "before": "cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")", "after": "cur.execute(\"SELECT * FROM users WHERE name = %s\", (name,))", "why": "Parameters are sent separately from the SQL text, so input cannot change the query structure."}
   {"id": "fix-deser-py-001", "cwe_id": "CWE-502", "language": "python", "title": "pickle.loads on request data to json.loads", "before": "obj = pickle.loads(request.data)", "after": "obj = json.loads(request.data)", "why": "pickle can execute arbitrary code during loading; JSON only produces data."}
   ```

5. Write the manifest (3.3), one entry per file.

### Step 2: The chunking core (top of `rag/ingest.py`)

```python
"""Build the CodeGuardian security knowledge index (Phase 4).

python -m rag.ingest --dry-run        # chunk + check only, writes rag/data/.chunks.jsonl
python -m rag.ingest                  # create/update index, embed changed chunks, upload, prune
python -m rag.ingest --source cwe     # only one source
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import tiktoken
from pydantic import BaseModel, Field

ENC = tiktoken.get_encoding("cl100k_base")  # tokenizer of text-embedding-3-* models

MAX_TOKENS = 800  # upper bound per chunk (body + context header)
TARGET_TOKENS = 650  # pack paragraphs up to about this size
OVERLAP_TOKENS = 80  # ~12% of TARGET_TOKENS
MIN_TOKENS = 40  # smaller chunks are merged or dropped

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def count_tokens(text: str) -> int:
    return len(ENC.encode(text))


@dataclass
class Section:
    path: list[str]  # heading trail, e.g. ["SQL Injection Prevention", "Defense Option 1"]
    body: str


def split_markdown_sections(md: str, max_level: int = 3) -> list[Section]:
    """Split on headings up to `max_level`, never inside fenced code blocks."""
    sections: list[Section] = []
    trail: list[str] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append(Section(path=list(trail), body=body))
        buf.clear()

    for line in md.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m and len(m.group(1)) <= max_level:
            flush()
            level = len(m.group(1))
            trail[:] = trail[: level - 1] + [m.group(2).strip()]
            continue
        buf.append(line)
    flush()
    return sections
```

How `trail` works: a heading of level *n* keeps the first *n − 1* entries of the trail and appends itself. So after `#  Cheat Sheet`, `## Primary Defenses`, `### Option 1` the trail is `["Cheat Sheet", "Primary Defenses", "Option 1"]`; a following `### Option 2` keeps `trail[:2]` and gives `["Cheat Sheet", "Primary Defenses", "Option 2"]`; a following `## Additional Defenses` keeps `trail[:1]` and gives `["Cheat Sheet", "Additional Defenses"]`. That is exactly a breadcrumb. Headings deeper than `max_level` stay inside the body. Note that `# comment` lines inside a fenced Python block are **not** treated as headings, which a naive `line.startswith("#")` would get wrong.

Next, recursive splitting and packing with overlap:

```python
def _blocks(text: str) -> list[str]:
    """Paragraphs, keeping each fenced code block as one atomic block."""
    blocks, cur, in_fence = [], [], False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        if not in_fence and not line.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _split_long(block: str, limit: int) -> list[str]:
    """Last resort for a block bigger than `limit`: lines, then raw token windows."""
    if count_tokens(block) <= limit:
        return [block]
    out, cur = [], ""
    for line in block.splitlines():
        cand = f"{cur}\n{line}" if cur else line
        if count_tokens(cand) <= limit:
            cur = cand
            continue
        if cur:
            out.append(cur)
        if count_tokens(line) <= limit:
            cur = line
        else:  # a single enormous line: cut by tokens
            ids = ENC.encode(line)
            out.extend(ENC.decode(ids[i : i + limit]) for i in range(0, len(ids), limit))
            cur = ""
    if cur:
        out.append(cur)
    return out


def _tail(text: str, n_tokens: int) -> str:
    ids = ENC.encode(text)
    return ENC.decode(ids[-n_tokens:]) if len(ids) > n_tokens else text


def pack(body: str, budget: int, target: int = TARGET_TOKENS, overlap: int = OVERLAP_TOKENS) -> list[str]:
    """Greedy-pack blocks into windows of about `target` tokens (hard cap `budget`), with overlap."""
    target = min(target, budget)
    pieces: list[str] = []
    for b in _blocks(body):
        pieces.extend(_split_long(b, target))
    chunks: list[str] = []
    cur = ""
    for p in pieces:
        cand = f"{cur}\n\n{p}" if cur else p
        if count_tokens(cand) <= target or not cur:
            cur = cand
            continue
        chunks.append(cur)
        carry = _tail(cur, overlap)
        cur = f"{carry}\n\n{p}"
        if count_tokens(cur) > budget:  # overlap would overflow: drop it
            cur = p
    if cur:
        chunks.append(cur)
    return chunks


def merge_small_sections(sections: list[Section], min_tokens: int = MIN_TOKENS) -> list[Section]:
    """Fold tiny sections (e.g. a one-line intro) into the following section."""
    out: list[Section] = []
    carry: Section | None = None
    for s in sections:
        if carry is not None:
            heading = carry.path[-1] if carry.path else ""
            s = Section(path=s.path, body=f"{heading}\n{carry.body}\n\n{s.body}".strip())
            carry = None
        if count_tokens(s.body) < min_tokens:
            carry = s
            continue
        out.append(s)
    if carry is not None:
        if out:
            out[-1].body += f"\n\n{carry.body}"
        else:
            out.append(carry)
    return out


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "x"


def chunk_id(source: str, section_path: list[str], part: int) -> str:
    """Deterministic, index-safe key: same source + location -> same id on every run."""
    raw = f"{source}|{' > '.join(section_path)}|{part}"
    return f"{slug(source)}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
```

Walk through `pack` with a long section of twelve ~130-token paragraphs and `target=650`: it adds paragraphs while the total stays ≤ 650, emits a chunk (~565 tokens), starts the next chunk with the last 80 tokens of the previous one, and continues. On a test run the chunk sizes were `[565, 645, 306]`. The overlap carry is cut by tokens, so it can start mid-sentence; that's acceptable for overlap (it is context, not the chunk's main content).

### Step 3: The data model and `make_chunk`

```python
KINDS = {"owasp", "cwe", "guide", "org_standard", "fix_pair"}
LANGUAGES = {"python", "javascript", "any"}
_CWE = re.compile(r"^CWE-\d+$")
_OWASP = re.compile(r"^A\d{2}:\d{4}$")
DATA_DIR = Path(__file__).parent / "data"


class SourceSpec(BaseModel):
    """One entry of rag/data/manifest.json."""

    source: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,47}$")
    kind: str
    loader: str
    path: str
    title: str
    url: str = ""
    license: str = Field(min_length=1)
    topic: str
    language: str = "any"
    owasp_id: str | None = None
    cwe_id: str | None = None
    cwe_owasp_map: dict[str, str] = {}


class Chunk(BaseModel):
    id: str
    content: str
    title: str
    source: str
    kind: str
    topic: str
    language: str = "any"
    cwe_id: str | None = None
    owasp_id: str | None = None
    mandatory: bool = False
    rule_id: str | None = None
    url: str = ""
    content_hash: str = ""

    def to_document(self, vector: list[float]) -> dict:
        return {**self.model_dump(), "content_vector": vector}


def make_chunk(spec: SourceSpec, path: list[str], part: int, body: str, **meta) -> Chunk:
    header = " > ".join([spec.title, *path])  # contextual header helps retrieval and citations
    content = f"{header}\n\n{body.strip()}"
    fields = {
        "title": header,
        "source": spec.source,
        "kind": spec.kind,
        "topic": spec.topic,
        "language": spec.language,
        "cwe_id": spec.cwe_id,
        "owasp_id": spec.owasp_id,
        "url": spec.url,
    }
    fields.update({k: v for k, v in meta.items() if v is not None})
    return Chunk(
        id=chunk_id(spec.source, path, part), content=content, content_hash=content_hash(content), **fields
    )
```

`SourceSpec` uses Pydantic exactly like `common/models.py` does for `Finding`: validation at the boundary. A manifest entry without a licence, or with a source slug containing spaces, fails before any work is done. The `source` pattern also makes it safe to put source names into OData filters later (they cannot contain a quote).

`Chunk` field names match the index field names exactly (Skill 3), so `to_document` is a plain dict merge.

### Step 4: One loader per source type

```python
def load_markdown(spec: SourceSpec, text: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    for sec in merge_small_sections(split_markdown_sections(text)):
        header_tokens = count_tokens(" > ".join([spec.title, *sec.path])) + 2
        for part, body in enumerate(pack(sec.body, budget=MAX_TOKENS - header_tokens)):
            chunks.append(make_chunk(spec, sec.path, part, body))
    return chunks


def load_cwe_csv(spec: SourceSpec, text: str) -> list[Chunk]:
    """One chunk per weakness (split only if a single entry is very long)."""
    chunks: list[Chunk] = []
    for row in csv.DictReader(io.StringIO(text)):
        cwe = f"CWE-{row['CWE-ID'].strip()}"
        mitigations = [
            m.split("DESCRIPTION:", 1)[-1].strip()
            for m in (row.get("Potential Mitigations") or "").split("::")
            if "DESCRIPTION:" in m
        ]
        body = "\n\n".join(
            p
            for p in [
                f"{cwe}: {row['Name']}",
                row.get("Description", ""),
                row.get("Extended Description", ""),
                ("Mitigations:\n" + "\n".join(f"- {m}" for m in mitigations)) if mitigations else "",
            ]
            if p
        )
        path = [f"{cwe}: {row['Name']}"]
        header_tokens = count_tokens(" > ".join([spec.title, *path])) + 2
        for part, piece in enumerate(pack(body, budget=MAX_TOKENS - header_tokens)):
            chunks.append(
                make_chunk(
                    spec,
                    path,
                    part,
                    piece,
                    cwe_id=cwe,
                    owasp_id=spec.cwe_owasp_map.get(cwe),
                    topic="weakness",
                )
            )
    return chunks


_RULE = re.compile(r"^###\s+(?P<rule>[A-Z]+-[A-Z]+-\d{3}):\s*(?P<title>.+)$", re.M)


def load_org_rules(spec: SourceSpec, text: str) -> list[Chunk]:
    """Rule-level chunks: '### ORG-DB-001: Title' followed by 'Mandatory:' and 'Language:' lines."""
    chunks: list[Chunk] = []
    matches = list(_RULE.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end() : end].strip()
        mandatory = bool(re.search(r"^Mandatory:\s*yes\b", body, re.M | re.I))
        lang_m = re.search(r"^Language:\s*(\w+)", body, re.M | re.I)
        language = lang_m.group(1).lower() if lang_m else "any"
        rule = m.group("rule")
        heading = f"{rule}: {m.group('title')}"
        chunks.append(
            make_chunk(
                spec, [heading], 0, f"{heading}\n{body}", rule_id=rule, mandatory=mandatory, language=language
            )
        )
    return chunks


def load_fix_pairs(spec: SourceSpec, text: str) -> list[Chunk]:
    """Pair chunks: vulnerable and fixed code stay together in ONE chunk."""
    chunks: list[Chunk] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        p = json.loads(line)
        lang = p["language"]
        body = (
            f"{p['cwe_id']} remediation ({lang}): {p['title']}\n\n"
            f"Vulnerable:\n```{lang}\n{p['before']}\n```\n\n"
            f"Fixed:\n```{lang}\n{p['after']}\n```\n\n"
            f"Why: {p['why']}"
        )
        chunks.append(
            make_chunk(
                spec,
                [p["id"]],
                0,
                body,
                cwe_id=p["cwe_id"],
                language=lang,
                owasp_id=spec.cwe_owasp_map.get(p["cwe_id"]),
            )
        )
    return chunks


LOADERS = {
    "markdown": load_markdown,
    "cwe_csv": load_cwe_csv,
    "org_rules": load_org_rules,
    "fix_pairs": load_fix_pairs,
}


def load_manifest(data_dir: Path = DATA_DIR) -> list[SourceSpec]:
    raw = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    return [SourceSpec(**s) for s in raw["sources"]]


def build_chunks(specs: list[SourceSpec], data_dir: Path = DATA_DIR) -> list[Chunk]:
    chunks: list[Chunk] = []
    for spec in specs:
        text = (data_dir / spec.path).read_text(encoding="utf-8")
        chunks.extend(LOADERS[spec.loader](spec, text))
    return chunks
```

Each loader implements one strategy from the table in 2.10. The CWE loader is "one chunk per entity" (it only splits if a single entry exceeds the budget, and then every part still carries the `cwe_id`). The org loader extracts `rule_id`, `mandatory` and `language` from the text. The fix-pair loader keeps before and after together. Add the `clean_markdown` function from 3.2 to `load_markdown` if your sources contain front matter or HTML comments.

### Step 5: The quality gate

```python
_SECRET_HINT = re.compile(r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})")
_INJECTION_HINT = re.compile(r"(?i)ignore (all )?(previous|prior) instructions")


def quality_report(chunks: list[Chunk]) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). Errors stop the ingest; warnings are printed."""
    errors, warnings = [], []
    seen_ids: dict[str, str] = {}
    seen_hash: dict[str, str] = {}
    for c in chunks:
        n = count_tokens(c.content)
        if not c.content.strip():
            errors.append(f"{c.id}: empty content")
        if n > MAX_TOKENS:
            errors.append(f"{c.id}: {n} tokens > {MAX_TOKENS}")
        if n < MIN_TOKENS:
            warnings.append(f"{c.id}: only {n} tokens")
        if c.id in seen_ids:
            errors.append(f"{c.id}: duplicate id (also {seen_ids[c.id]})")
        seen_ids[c.id] = c.title
        if c.content_hash in seen_hash:
            warnings.append(f"{c.id}: same text as {seen_hash[c.content_hash]}")
        seen_hash[c.content_hash] = c.id
        if c.kind not in KINDS:
            errors.append(f"{c.id}: unknown kind {c.kind!r}")
        if c.language not in LANGUAGES:
            errors.append(f"{c.id}: unknown language {c.language!r}")
        if c.cwe_id and not _CWE.match(c.cwe_id):
            errors.append(f"{c.id}: malformed cwe_id {c.cwe_id!r}")
        if c.owasp_id and not _OWASP.match(c.owasp_id):
            errors.append(f"{c.id}: malformed owasp_id {c.owasp_id!r}")
        if c.kind == "cwe" and not c.cwe_id:
            errors.append(f"{c.id}: CWE chunk without cwe_id")
        if c.kind == "org_standard" and not c.rule_id:
            errors.append(f"{c.id}: org rule without rule_id")
        if _SECRET_HINT.search(c.content):
            errors.append(f"{c.id}: looks like it contains a secret")
        if _INJECTION_HINT.search(c.content):
            warnings.append(f"{c.id}: contains an instruction-like phrase; review the source")
    return errors, warnings
```

A duplicate id usually means two sections in one document have the **same heading trail** (for example two "Examples" subsections under the same parent). Fix it by making the headings distinct in your copy, or extend `chunk_id` to include a section ordinal.

### Step 6: The Azure side (embed, upsert, prune)

```python
EMBED_BATCH = 64
UPLOAD_BATCH = 100  # 3,072-dim vectors are ~60 KB of JSON each; stay well under 16 MB per request
_RETRYABLE = ("RateLimitError", "APITimeoutError", "APIConnectionError", "InternalServerError")


def with_backoff(fn, *args, attempts: int = 6, base: float = 2.0, cap: float = 60.0):
    """Retry transient Azure OpenAI errors with exponential backoff and full jitter."""
    for attempt in range(1, attempts + 1):
        try:
            return fn(*args)
        except Exception as exc:  # noqa: BLE001 - we re-raise anything non-transient
            if type(exc).__name__ not in _RETRYABLE or attempt == attempts:
                raise
            retry_after = getattr(getattr(exc, "response", None), "headers", {}).get("retry-after")
            delay = float(retry_after) if retry_after else random.uniform(0, min(cap, base**attempt))  # noqa: S311
            print(f"  transient {type(exc).__name__}, retry {attempt}/{attempts - 1} in {delay:.1f}s")
            time.sleep(delay)
    raise RuntimeError("unreachable")


def existing_hashes(search_client, sources: list[str]) -> dict[str, str]:
    """id -> content_hash for documents already in the index for these sources."""
    flt = " or ".join(f"source eq '{s}'" for s in sources)  # source names are validated slugs
    return {
        d["id"]: d.get("content_hash", "")
        for d in search_client.search(search_text="*", filter=flt, select=["id", "content_hash"], top=100000)
    }


def upload(search_client, docs: list[dict]) -> None:
    for i in range(0, len(docs), UPLOAD_BATCH):
        results = search_client.upload_documents(documents=docs[i : i + UPLOAD_BATCH])
        failed = [r.key for r in results if not r.succeeded]
        if failed:
            raise RuntimeError(f"{len(failed)} documents failed to index, e.g. {failed[:3]}")


def run(source: str | None, dry_run: bool) -> int:
    specs = load_manifest()
    if source:
        specs = [s for s in specs if s.source == source]
        if not specs:
            print(f"unknown source {source!r}")
            return 2
    chunks = build_chunks(specs)
    errors, warnings = quality_report(chunks)
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    tokens = sum(count_tokens(c.content) for c in chunks)
    print(f"{len(chunks)} chunks from {len(specs)} sources, {tokens} tokens")
    if errors:
        return 1
    if dry_run:
        out = DATA_DIR / ".chunks.jsonl"
        out.write_text("\n".join(c.model_dump_json() for c in chunks), encoding="utf-8")
        print(f"dry run: wrote {out}")
        return 0

    from common.azure_clients import search_client
    from common.config import get_settings
    from rag.clients import embed_texts, search_index_client
    from rag.search_index import ensure_indexes

    ensure_indexes(search_index_client())
    sc = search_client(get_settings().search_index)  # key if SEARCH_API_KEY is set, else Entra ID

    before = existing_hashes(sc, [sp.source for sp in specs])
    todo = [c for c in chunks if before.get(c.id) != c.content_hash]
    print(f"{len(todo)} new or changed, {len(chunks) - len(todo)} unchanged")

    uploaded = 0
    for i in range(0, len(todo), EMBED_BATCH):
        batch = todo[i : i + EMBED_BATCH]
        vectors = with_backoff(embed_texts, [c.content for c in batch])
        upload(sc, [c.to_document(v) for c, v in zip(batch, vectors, strict=True)])  # resumable
        uploaded += len(batch)
        print(f"  embedded and uploaded {uploaded}/{len(todo)}")

    stale = sorted(set(before) - {c.id for c in chunks})
    if stale:
        sc.delete_documents(documents=[{"id": k} for k in stale])
    print(f"uploaded {uploaded}, deleted {len(stale)} stale")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", help="only ingest this manifest source")
    ap.add_argument("--dry-run", action="store_true", help="chunk and check only; no Azure calls")
    args = ap.parse_args()
    sys.exit(run(args.source, args.dry_run))


if __name__ == "__main__":
    main()
```

Design notes:

* **Azure imports are inside `run`, after the dry-run return.** `--dry-run` works offline, in CI and in unit tests, with no Azure packages configured.
* **Exit codes** (0 ok, 1 quality errors, 2 bad argument) let CI fail the build.
* Clients come from `common/azure_clients.py` (`search_client`) and `rag/clients.py` (`search_index_client`), so the "key if set, otherwise `DefaultAzureCredential`" rule is the same as in every other service.
* `ensure_indexes` comes from `rag/search_index.py` (Skill 3) and creates or updates both `security-knowledge` and `finding-memory`. Until you finish Skill 3, run only `--dry-run`.
* `existing_hashes` reads only `id` and `content_hash` (not the big vectors). Matching all documents with `search_text="*"` and a filter is the standard way to list documents; the SDK pages through results for you.
* `upload_documents` **replaces** a document with the same key: that is the upsert. Each result has `.succeeded` and `.key`; a partial failure raises, so the run fails loudly instead of silently missing chunks.
* Upload happens **per embedded batch**, so a crash loses at most one batch and the next run resumes thanks to the hash comparison.
* The `# noqa: S311` is because the project's ruff config enables the Bandit (`S`) rules: `random` is fine for jitter, it is not used for security.

### Step 7: Run it

```powershell
# from the repo root, venv active, az login done, .env has SEARCH_ENDPOINT etc.
pip install tiktoken
python -m rag.ingest --dry-run
```

Expected (numbers depend on your sources):

```
WARN  org-standards-...: only 31 tokens
412 chunks from 12 sources, 241,880 tokens
dry run: wrote ...\rag\data\.chunks.jsonl
```

Open `.chunks.jsonl` and read ten random chunks. Are the boundaries sensible? Does every CWE chunk have `cwe_id`? Then, after Skill 3:

```powershell
python -m rag.ingest
# 412 new or changed, 0 unchanged
#   embedded and uploaded 64/412 ...
# uploaded 412, deleted 0 stale
python -m rag.ingest
# 0 new or changed, 412 unchanged
# uploaded 0, deleted 0 stale        <- idempotent
```

### Step 8: Tests (`tests/test_rag_ingest.py`)

```python
from rag.ingest import (
    MAX_TOKENS,
    Chunk,
    SourceSpec,
    chunk_id,
    count_tokens,
    load_fix_pairs,
    load_org_rules,
    pack,
    quality_report,
    split_markdown_sections,
)

SPEC = SourceSpec(
    source="test-src",
    kind="org_standard",
    loader="org_rules",
    path="x",
    title="Test",
    license="internal",
    topic="t",
)


def test_code_comments_are_not_headings():
    md = "# Title\n\nText\n\n```python\n# not a heading\nx = 1\n```\n"
    secs = split_markdown_sections(md)
    assert len(secs) == 1 and "# not a heading" in secs[0].body


def test_pack_respects_budget():
    body = "\n\n".join("word " * 200 for _ in range(10))
    assert all(count_tokens(c) <= 700 for c in pack(body, budget=700))


def test_chunk_id_is_deterministic():
    assert chunk_id("s", ["a", "b"], 0) == chunk_id("s", ["a", "b"], 0)
    assert chunk_id("s", ["a", "b"], 0) != chunk_id("s", ["a", "c"], 0)


def test_org_rules_metadata():
    text = "### ORG-DB-001: Use params\nMandatory: yes\nLanguage: python\n\nDo it."
    (c,) = load_org_rules(SPEC, text)
    assert c.rule_id == "ORG-DB-001" and c.mandatory and c.language == "python"


def test_fix_pair_in_one_chunk():
    spec = SPEC.model_copy(update={"kind": "fix_pair"})
    line = (
        '{"id":"f1","cwe_id":"CWE-89","language":"python","title":"t",'
        '"before":"bad()","after":"good()","why":"w"}'
    )
    (c,) = load_fix_pairs(spec, line)
    assert "bad()" in c.content and "good()" in c.content and c.cwe_id == "CWE-89"


def test_quality_gate_blocks_secret_and_bad_cwe():
    c = Chunk(
        id="a",
        content="x " * 50 + "ghp_" + "A" * 30,
        title="t",
        source="s",
        kind="guide",
        topic="t",
        cwe_id="CWE89",
    )
    errors, _ = quality_report([c])
    assert any("secret" in e for e in errors) and any("cwe_id" in e for e in errors)


def test_real_sources_fit(tmp_path):
    # Runs the real manifest if present: no chunk may exceed MAX_TOKENS.
    from rag.ingest import DATA_DIR, build_chunks, load_manifest

    if not (DATA_DIR / "manifest.json").exists():
        return
    assert all(count_tokens(c.content) <= MAX_TOKENS for c in build_chunks(load_manifest()))
```

Note the test with `"ghp_" + "A" * 30`: the secret-looking string is built at runtime so that Gitleaks in your pre-commit hook doesn't flag the test file itself.

Run `pytest -q` and `ruff check .`. Both must be clean (Definition of done).

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): token intuition
**Goal:** count tokens for (a) a paragraph of English, (b) 20 lines of Python, (c) a minified JSON blob of similar character length. Compute characters per token for each.
**You're done when** you can state which is densest and why it matters for `MAX_TOKENS_PER_FILE`-style budgets.

<details><summary>Solution sketch</summary>

Typical: prose ~4.2 chars/token, Python ~3, minified JSON ~2.5. Code and data use more tokens per character, so a "6,000-token" file budget (`MAX_TOKENS_PER_FILE`) covers fewer characters of code than of prose. Always count with the tokenizer.
</details>

### Exercise 2: compare fixed vs heading-aware
**Goal:** chunk the OWASP SQL Injection Prevention Cheat Sheet with `fixed_chunks` (2.4) and with `load_markdown`. For each, print the first 80 characters of every chunk.
**You're done when** you can point to at least two fixed-size chunks that start mid-sentence or mid-code-block, and confirm the heading-aware chunks start with a heading trail.

<details><summary>Solution sketch</summary>

```python
from pathlib import Path
from rag.ingest import SourceSpec, load_markdown

spec = SourceSpec(
    source="owasp-cs-sql-injection",
    kind="owasp",
    loader="markdown",
    path="",
    title="OWASP SQLi",
    license="CC BY-SA 4.0",
    topic="injection",
)
text = Path("rag/data/owasp/SQL_Injection_Prevention_Cheat_Sheet.md").read_text(encoding="utf-8")
for c in load_markdown(spec, text):
    print(repr(c.content[:80]))
```
</details>

### Exercise 3: overlap experiment
**Goal:** run `pack` on a long section with overlap 0, 80 and 200. Report the number of chunks and the total tokens (sum of chunk sizes) for each.
**You're done when** you can state the storage overhead of each overlap setting as a percentage.

<details><summary>Solution sketch</summary>

Total tokens grow roughly by `overlap × (chunks − 1)`. With 650-token chunks, overlap 80 adds ~12%, overlap 200 adds ~30% and creates more chunks. 80 is the project's 10–15% band.
</details>

### Exercise 4: CWE loader from the real download
**Goal:** download the CWE CSV, filter it to 30 CWEs relevant to your seeded repository, and run `load_cwe_csv`. Check that each CWE yields exactly one chunk.
**Hints:** `csv.DictReader`; keep the header; watch the `::`-delimited mitigation field.
**You're done when** `len({c.cwe_id for c in chunks}) == len(chunks)` (or you can explain each exception: a very long entry split in two).

<details><summary>Solution sketch</summary>

```python
import csv

keep = {"89", "78", "79", "22", "502", "798", "327", "328", "532", "20", "611", "918"}
with (
    open("1000.csv", newline="", encoding="utf-8") as f,
    open("rag/data/cwe/cwe_selected.csv", "w", newline="", encoding="utf-8") as out,
):
    r = csv.DictReader(f)
    w = csv.DictWriter(out, fieldnames=r.fieldnames)
    w.writeheader()
    for row in r:
        if row["CWE-ID"].strip() in keep:
            w.writerow(row)
```
If your CSV has a leading index column or a BOM, open with `encoding="utf-8-sig"`.
</details>

### Exercise 5: idempotence with a fake index
**Goal:** write a `FakeSearchClient` with `search(...)`, `upload_documents(...)` and `delete_documents(...)` backed by a dict, monkeypatch `embed_texts` and `ensure_indexes`, and test that: a first run uploads N; a second run uploads 0; editing one chunk uploads 1; removing a section deletes its chunks.
**You're done when** all four assertions pass offline.

<details><summary>Solution sketch</summary>

Refactor `run` slightly so it accepts injected `search_client` and `embed` arguments (defaulting to the real ones). The fake `search` returns `[{"id": k, "content_hash": v["content_hash"]} for k, v in store.items() if v["source"] in wanted]` (parse the sources from the filter string, or ignore the filter in the fake). `upload_documents` returns objects with `.key` and `.succeeded=True`.
</details>

### Exercise 6: write the org standards and fix pairs
**Goal:** convert the trainer's org standard into the `### ORG-XXX-000:` format (at least 12 rules, at least 5 mandatory), and write 15 fix pairs covering every vulnerability type in `evaluation/seeded_repo/`.
**You're done when** `python -m rag.ingest --dry-run` reports no errors and every rule has a `rule_id`.

<details><summary>Solution sketch</summary>

Cover at least: SQL injection (sqlite3/psycopg), command injection (`subprocess` with `shell=True` → list args), path traversal (`open(base + name)` → resolve and check prefix), pickle/yaml (`yaml.load` → `yaml.safe_load`), weak hash (`md5` → `hashlib.scrypt`/argon2), hard-coded secret (literal → `os.environ` / Key Vault), XSS (string HTML → template autoescape), SSRF (allow-list hosts).
</details>

### Exercise 7 (project-level): full ingestion into Azure
**Goal:** after Skill 3's `rag/search_index.py` exists, run `python -m rag.ingest` against your search service, then run it again, then edit one org rule and run it again.
**You're done when** the three runs report "N new", "0 new" and "1 new" respectively, and the Azure portal's *Indexes → security-knowledge* shows the expected document count.

<details><summary>What to check if it fails</summary>

401/403: role assignments (Search Index Data Contributor + Search Service Contributor) or a missing `az login`. "Field content_vector has wrong dimensions": `EMBED_DIMENSIONS` does not match the deployment, so fix config and recreate the index. 429s: lower `EMBED_BATCH` or raise the deployment capacity.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Chunks start mid-sentence everywhere | Fixed-size chunking | Heading-aware + paragraph packing |
| `# comment` lines in code became chunk boundaries | Heading regex runs inside code fences | Track fence state (`_FENCE`) |
| Index doubles in size on each run | Random ids or content-hash ids with no pruning | Location-based ids + content hash + stale deletion |
| Edited rule appears twice in results | Heading text changed, so the id changed, and stale wasn't pruned | Run the full reconcile (stale deletion) |
| `duplicate id` error | Two sections with identical heading trails | Make headings unique, or add a section ordinal to the id |
| 400 from embeddings: input invalid | Empty chunk or > 8,191 tokens | Quality gate before embedding |
| Many 429s during ingest | Batch tokens exceed TPM | Smaller `EMBED_BATCH`, backoff, more deployment capacity |
| `Request Entity Too Large` on upload | Too many large vector documents in one batch | `UPLOAD_BATCH` ≈ 100 |
| Python questions return Java advice | No `language` metadata or no filter | Set `language` per source; filter in `retrieve()` (Skill 3) |
| CWE filter returns nothing | `cwe_id` stored as `89` or `cwe-89` | Normalise to `CWE-89` at ingest; validate with regex |
| Gitleaks blocks your commit | A source or test contains a real-looking key | Redact examples; build test strings at runtime |
| `UnicodeDecodeError` reading a source | File not UTF-8 / has BOM | `encoding="utf-8-sig"`, or re-save as UTF-8 |

---

## 8. Self-check quiz

1. Why do we measure chunk size in tokens and not characters?
2. Which tokenizer encoding matches `text-embedding-3-large`?
3. Give two reasons chunks should not be too large and one reason they should not be too small.
4. What does 12% overlap on a 650-token chunk mean in tokens?
5. Why should overlap not cross section boundaries?
6. Which chunking strategy fits CWE entries, and why?
7. Why are before/after fix examples kept in one chunk?
8. Why does CodeGuardian use `language = "any"` rather than null?
9. Compare random ids, content-hash ids and location-based ids for re-ingestion.
10. What are the three outcomes of comparing desired and current `{id: hash}` maps?
11. Which HTTP errors should the embedding retry loop retry, and which not?
12. Why are Azure imports placed after the dry-run return in `run()`?
13. Why must the OWASP id format in the index match the `Finding.owasp` validator?

<details><summary>Answers</summary>

1. Model limits and prices are in tokens, and the chars-per-token ratio varies a lot between prose and code.
2. `cl100k_base`.
3. Too large: blurry embeddings (less precise retrieval), higher prompt cost (and the 8,191 input cap). Too small: loses context, so the chunk can't be understood alone.
4. About 80 tokens repeated from the end of the previous chunk.
5. It mixes unrelated topics into a chunk's start, confusing both retrieval and the reader.
6. One chunk per entity: each CWE is self-contained with an id, enabling `cwe_id` filters and clean citations.
7. Separately, neither half shows the transformation; together they teach the fix.
8. To express "Python or language-neutral" simply (`language eq 'python' or language eq 'any'`) and avoid null-handling in OData.
9. Random: duplicates on every run. Content-hash: stable for unchanged text, but edits create new ids and leave stale ones. Location-based: edits overwrite the same id; you detect change with a separate content hash and prune ids whose location disappeared.
10. New or changed (embed and upload), unchanged (skip), stale (delete).
11. Retry 429, timeouts, connection errors and 5xx; do not retry 400/401/403.
12. So that `--dry-run` works offline and in CI without Azure configuration, and unit tests don't need Azure packages.
13. So agents can copy ids directly from passages into `Finding` without failing validation.
</details>

---

## 9. Interview / design-review questions

**Q1. Your retrieval hit rate is 7/10. How do you decide whether chunking is the problem?**

<details><summary>Model answer</summary>

Look at the misses one by one. For each, find the chunk that *should* have been returned and check: does it exist (data gap)? Does it contain the answer on its own (chunk boundary problem)? Is it labelled correctly (metadata/filter problem)? Was it ranked 6–10 (ranking problem, not chunking)? If the answer is split across chunks, or the chunk is a 1,000-token mix of topics, chunking is the cause: try heading-aware splitting, adjust size, or add contextual headers. Then re-run the gold set and compare.
</details>

**Q2. How do you make ingestion safe to run on a schedule (e.g., nightly)?**

<details><summary>Model answer</summary>

Idempotence (deterministic ids, content hash, upsert, stale pruning), a quality gate that fails the run instead of publishing bad data, exit codes and alerts, least-privilege identity for the job, pinned source versions (re-ingesting a moving target changes answers unpredictably), and logging of counts and cost. For zero-downtime large changes (like a new embedding model or a schema change), build a new index (`security-knowledge-v2`) and switch the `SEARCH_INDEX` setting (or use an index alias, where available) after evaluating it.
</details>

**Q3. You switch from `text-embedding-3-large` to `-3-small`. What's the migration plan?**

<details><summary>Model answer</summary>

Vectors from different models are incompatible and the dimension changes (3,072 → 1,536), so the vector field definition changes too. Create a new index with the new dimension, ingest everything into it (content hashes don't help, because every vector must be recomputed), run the retrieval gold set on both indexes, and switch `SEARCH_INDEX`/`EMBED_DIMENSIONS`/`EMBED_DEPLOYMENT` together only if quality holds. Keep the old index until the new one is verified, then delete it.
</details>

**Q4. Should the ingester accept documents uploaded by developers through the CodeGuardian API?**

<details><summary>Model answer</summary>

Not directly. The knowledge base grounds security decisions, so it must contain curated, reviewed content. User-submitted documents are untrusted and could carry prompt injection or wrong guidance that would then be cited as authoritative. A safe design is a review workflow: submissions go to a staging area, a security owner approves, and the manifest (in Git, reviewed by PR) lists them. That keeps provenance and auditability.
</details>

**Q5. What metadata would you add next, and why?**

<details><summary>Model answer</summary>

Candidates: `severity_hint` for CWE entries (the project document mentions it) to help the validator calibrate severity; `framework` (django, flask, express) for more precise filtering; `version`/`retrieved_at` for provenance; `cwe_ids` as a collection for multi-CWE cheat sheets. Each new field should serve a concrete filter, citation or evaluation need, and must be added to the index schema, the `Chunk` model and the quality gate together.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Source** | Origin of knowledge (a cheat sheet, the CWE list, an org standard) |
| **Manifest** | `rag/data/manifest.json`: list of sources with loader, metadata and licence |
| **Loader** | Function that parses one source type into chunks |
| **Chunk** | A retrievable passage plus metadata, the unit of indexing |
| **Token** | A piece of text as seen by the model; the unit of limits and cost |
| **tiktoken** | OpenAI's tokenizer library; `cl100k_base` for `text-embedding-3-*` |
| **Fixed-size chunking** | Cutting every N tokens regardless of structure |
| **Recursive splitting** | Splitting by the coarsest separator first and falling back to finer ones |
| **Heading-aware chunking** | Splitting at document headings and keeping a heading trail |
| **Contextual header** | The heading trail prefixed to a chunk's text |
| **Entity chunking** | One chunk per self-contained item (a CWE, a rule) |
| **Pair chunk** | Before and after code kept together in one chunk |
| **Overlap** | Tokens repeated between adjacent chunks to protect boundary ideas |
| **Deterministic id** | A key computed from stable inputs, identical on every run |
| **Content hash** | Hash of a chunk's text used to detect changes |
| **Idempotent** | Running twice gives the same result as running once |
| **Upsert** | Insert or replace by key (`upload_documents` in Azure AI Search) |
| **Stale chunk** | A chunk in the index whose source location no longer exists |
| **Backoff with jitter** | Increasing, randomised waits between retries |
| **Quality gate** | Checks that block ingestion of bad data |

---

## 11. Further reading (official)

* tiktoken: <https://github.com/openai/tiktoken>
* Chunking large documents for vector search (Azure AI Search): <https://learn.microsoft.com/azure/search/vector-search-how-to-chunk-documents>
* Azure AI Search: add, update or delete documents (push model): <https://learn.microsoft.com/azure/search/search-how-to-load-search-index>
* Azure AI Search service limits (document and request size): <https://learn.microsoft.com/azure/search/search-limits-quotas-capacity>
* Azure OpenAI quotas and limits: <https://learn.microsoft.com/azure/ai-services/openai/quotas-limits>
* OWASP Cheat Sheet Series: <https://cheatsheetseries.owasp.org/> and source <https://github.com/OWASP/CheatSheetSeries>
* OWASP Top 10: <https://owasp.org/Top10/>
* MITRE CWE downloads and terms of use: <https://cwe.mitre.org/data/downloads.html> and <https://cwe.mitre.org/about/termsofuse.html>
* Python `csv`, `json`, `hashlib`: <https://docs.python.org/3/library/csv.html>, <https://docs.python.org/3/library/hashlib.html>
* Pydantic: <https://docs.pydantic.dev/latest/>

---

## 12. Next step

Continue with **[Phase 4 · Skill 3: Azure AI Search](phase4_skill3_azure_ai_search.md)**, where you define the `security-knowledge` and `finding-memory` indexes (`rag/search_index.py`), run the full ingest into Azure, and build `rag/retrieve.py` with hybrid search and filters.
