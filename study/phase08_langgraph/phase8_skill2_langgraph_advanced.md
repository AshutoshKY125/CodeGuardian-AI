# Phase 8 · Skill 2: LangGraph Advanced (Checkpoints, Human-in-the-Loop, Fan-out)

| | |
|---|---|
| **Where this is used in CodeGuardian** | Phase 7 ("add a LangGraph checkpointer so short-term state survives restarts"), Phase 8 (`services/orchestrator/graph.py` version 2, `services/orchestrator/checkpoint.py`, `services/orchestrator/runner.py`, `POST /scans`, `GET /scans/{id}`, `POST /scans/{id}/review` in `services/orchestrator/main.py`), Phase 10 (PR mode + the human override through the `human_review` interrupt), Phase 11 (comparing checkpointing and HITL with MAF). Config: `MAX_FILES`, `SCAN_TIMEOUT_SECONDS`, `MAX_REPORT_REBUILDS`, `COSMOS_ENDPOINT`, `COSMOS_DB` |
| **Prerequisites** | [LangGraph fundamentals](phase8_skill1_langgraph_fundamentals.md), [FastAPI](../phase07_memory/phase7_skill3_fastapi.md), [Azure Cosmos DB](../phase07_memory/phase7_skill2_azure_cosmos_db.md). Reading [Async Python](phase8_skill3_async_python.md) alongside is helpful. |
| **Estimated study time** | 8–10 hours |

**Learning objectives.** By the end of this guide you can:

1. Explain checkpoints, threads and super-steps, and choose a checkpointer (in-memory, SQLite, Postgres, Cosmos DB) for each environment.
2. Inspect, resume, replay and edit a run with `get_state`, `get_state_history` and `update_state`.
3. Pause for a human with `interrupt()` and resume with `Command(resume=...)`, and know the static `interrupt_before` alternative.
4. Fan out over a dynamic number of file groups with the **Send API** and merge with a reducer (map-reduce).
5. Bound everything: retry policies, the recursion limit, a global time budget, and fail-closed routing.
6. Stream progress events, compose subgraphs, and handle errors at the right layer.
7. Expose the graph through FastAPI and pass the Phase 8 checkpoint: *a broken report loops once, then fails closed*.

> **Version note.** Verified with `langgraph` 1.3, `langgraph-checkpoint` 4.x, `langgraph-checkpoint-sqlite` 3.x and `langchain-azure-cosmosdb` 1.1. Interrupt and checkpointer APIs changed significantly during 2024–2025 (`interrupt()` and `Command` arrived in 0.2.x; `MemorySaver` is now an alias of `InMemorySaver`). Run `pip show langgraph langgraph-checkpoint` and check the [persistence](https://docs.langchain.com/oss/python/langgraph/persistence) and [interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) docs for your version.

---

## 1. Why this skill exists

The version-1 graph from the previous guide runs start to finish in one process. Production asks harder questions:

- The container restarts in the middle of a 4-minute scan. **Where was it?**
- A PR is blocked and a tech lead wants to override it **tomorrow morning**, with a reason. The run must wait for days and then continue exactly where it stopped.
- A repo has 180 files. Scanning them one by one takes too long, so you scan **groups in parallel**, but no more than Azure OpenAI's quota allows.
- An agent hangs. The whole scan must finish, **blocked**, within `SCAN_TIMEOUT_SECONDS`.
- The API must answer `GET /scans/{id}` with live status.

LangGraph answers these with **persistence** (checkpointers), **interrupts**, the **Send API**, **retry policies** and **streaming**. A mental model for persistence: **a video game's save system.**

```
  thread_id = "scan-7c1e2a9b40d1"   (one save slot per scan or PR)

  super-step:   0              1             2..4 (parallel)       5                  ...
  node(s):   prepare_repo  -> route ->  scan  scan  scan   ->  validate_findings -> ...
  checkpoint:   [save 0]       [save 1]           [save 2]           [save 3]
                                                                         |
          crash here? restart, load the latest save, continue from the next step
          interrupt here? save, stop, wait (days); Command(resume=...) loads and continues
```

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Checkpointers and threads

A **checkpointer** saves a **checkpoint** (a snapshot of the state plus bookkeeping about what runs next) after every super-step. Checkpoints are grouped by **thread**: you choose a `thread_id` and pass it in the config. Same thread id = same conversation or run. A new thread id = a fresh start.

```python
import operator
from typing import Annotated, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    steps: Annotated[list[str], operator.add]


g = StateGraph(S)
g.add_node("a", lambda s: {"steps": ["a"]})
g.add_node("b", lambda s: {"steps": ["b"]})
g.add_edge(START, "a")
g.add_edge("a", "b")
g.add_edge("b", END)
app = g.compile(checkpointer=InMemorySaver())

cfg = {"configurable": {"thread_id": "scan-1"}}
print(app.invoke({"steps": []}, cfg))
snap = app.get_state(cfg)
print(snap.values, snap.next)
print([(h.metadata.get("step"), h.next) for h in app.get_state_history(cfg)])
```

Output:

```
{'steps': ['a', 'b']}
{'steps': ['a', 'b']} ()
[(2, ()), (1, ('b',)), (0, ('a',)), (-1, ('__start__',))]
```

- `get_state(cfg)` returns a **StateSnapshot**: `values` (the state), `next` (nodes due to run; empty means finished), `config`, `metadata`, `tasks`, and `interrupts`.
- `get_state_history(cfg)` lists every checkpoint, newest first. That is your audit trail of the run.
- With a checkpointer, **every** `invoke`/`stream` call must include a `thread_id`. Without one you get an error.

Calling `app.invoke({"steps": []}, cfg)` again with the same thread id starts a new run **on top of** the saved state. Because `steps` has a reducer, it would grow to `['a', 'b', 'a', 'b']`. CodeGuardian therefore uses **one thread per scan** (`thread_id = scan_id`) and never reuses it for a different scan.

### 2.2 Which checkpointer?

| Checkpointer | Package / import | Survives restart? | Shared across replicas? | Use |
|---|---|---|---|---|
| `InMemorySaver` (alias `MemorySaver`) | `langgraph` · `from langgraph.checkpoint.memory import InMemorySaver` | No | No | Unit tests, notebooks |
| `SqliteSaver` / `AsyncSqliteSaver` | `langgraph-checkpoint-sqlite` · `from langgraph.checkpoint.sqlite import SqliteSaver` / `from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver` | Yes (a file) | No (a local file) | Local dev, single-replica demos |
| `PostgresSaver` / `AsyncPostgresSaver` | `langgraph-checkpoint-postgres` · `from langgraph.checkpoint.postgres import PostgresSaver` | Yes | Yes | Production (Azure Database for PostgreSQL) |
| `CosmosDBSaverSync` / `CosmosDBSaver` (async) | `langchain-azure-cosmosdb` · `from langchain_azure_cosmosdb import CosmosDBSaverSync, CosmosDBSaver` | Yes | Yes | Production on the project's existing Cosmos account |
| Redis | `langgraph-checkpoint-redis` | Configurable | Yes | When Redis is already in the stack |

Install what you need:

```powershell
pip install langgraph-checkpoint-sqlite            # local development
pip install langchain-azure-cosmosdb               # durable option on Cosmos DB (Azure)
pip show langgraph-checkpoint-sqlite langchain-azure-cosmosdb | Select-String "Name|Version"
```

The project document asks for a checkpointer "backed by a durable store so that runs can pause for human approval and resume". In Azure, Container Apps can run 1 to 5 replicas, and a request to resume can land on a different replica than the one that started the run. **A local SQLite file does not satisfy that.** Use Cosmos DB (already provisioned) or Postgres there.

> **About `langchain-azure-cosmosdb`.** It is published from the `langchain-ai/langchain-azure` repository (Microsoft-maintained). Version 1.1 exports `CosmosDBSaverSync(database_name, container_name, *, endpoint=None, key=None)`, which uses `DefaultAzureCredential` when no key is given, and an async `CosmosDBSaver.from_conn_info(...)`. Its own environment-variable fallbacks are named `COSMOSDB_ENDPOINT`/`COSMOSDB_KEY` (not the project's `COSMOS_ENDPOINT`), so pass `endpoint=` explicitly from `Settings`. It calls `create_database_if_not_exists` and `create_container_if_not_exists` on startup. Under managed identity those are management operations, so **pre-create** a `checkpoints` container with partition key `/partition_key` in `infra/provision.sh`, so the calls only read. A community package named `langgraph-checkpoint-cosmosdb` also exists. Prefer the Microsoft one, and check its README for the current API.

### 2.3 Interrupts: pausing for a human

Inside a node, `interrupt(payload)` **pauses the run**. The checkpointer saves the state, and `invoke` returns with an `__interrupt__` entry containing your payload. Later, you resume by invoking the same thread with `Command(resume=value)`. Then `interrupt(...)` *returns* that value inside the node:

```python
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class S(TypedDict, total=False):
    decision: str


def human_review(s: S) -> dict:
    print("node started")  # runs AGAIN on resume (see below)
    answer = interrupt({"question": "override BLOCK?", "decision": s["decision"]})
    return {"decision": "APPROVE_OVERRIDE"} if answer.get("approve") else {}


g = StateGraph(S)
g.add_node("human_review", human_review)
g.add_edge(START, "human_review")
g.add_edge("human_review", END)
app = g.compile(checkpointer=InMemorySaver())

cfg = {"configurable": {"thread_id": "pr-42"}}
out = app.invoke({"decision": "BLOCK"}, cfg)
print(out["__interrupt__"][0].value)
print(app.get_state(cfg).next)
print(app.invoke(Command(resume={"approve": True}), cfg))
```

Output:

```
node started
{'question': 'override BLOCK?', 'decision': 'BLOCK'}
('human_review',)
node started
{'decision': 'APPROVE_OVERRIDE'}
```

**The node restarts from its first line on resume.** `node started` is printed twice. LangGraph does not freeze a Python stack frame. It re-executes the node, and this time `interrupt()` returns the resume value instead of pausing. Therefore:

- Put `interrupt()` at the **start** of the node, or make everything before it **idempotent** (no "post a GitHub comment" before the interrupt).
- The interrupt payload and resume value must be **JSON-serialisable** (they are stored in the checkpoint).
- Interrupts **require a checkpointer**.

**The static alternative** is `compile(interrupt_before=["human_review"])` (or `interrupt_after=`). The run stops before the node. You can inspect it, optionally change state with `update_state(cfg, {...})`, and continue with `app.invoke(None, cfg)`. This is simpler, but the node cannot receive a value, so you must inject the decision through `update_state`. LangGraph's docs recommend `interrupt()` for human-in-the-loop and static breakpoints for debugging. PLAN.md says "interrupt before `human_review`". The `interrupt()` call at the top of `human_review` meets that intent: the run pauses *before* any review logic executes.

### 2.4 The Send API: dynamic fan-out

Normal edges fan out to a **fixed** set of nodes. To run the **same** node once per item of a list whose length you only know at runtime (map), use `Send` from a router:

```python
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send


class S(TypedDict, total=False):
    groups: list[list[str]]
    findings: Annotated[list[str], operator.add]  # reduce: concatenate


class Group(TypedDict):
    files: list[str]


def plan(s: S) -> dict:
    return {"groups": [["a.py"], ["b.py", "c.py"], ["d.py"]]}


def fan_out(s: S) -> list[Send]:
    return [Send("scan_group", {"files": g}) for g in s["groups"]]


def scan_group(g: Group) -> dict:  # receives the Send payload, NOT the full state
    return {"findings": [f"checked {p}" for p in g["files"]]}


g = StateGraph(S)
g.add_node("plan", plan)
g.add_node("scan_group", scan_group)
g.add_edge(START, "plan")
g.add_conditional_edges("plan", fan_out, ["scan_group"])
g.add_edge("scan_group", END)
print(g.compile().invoke({}))
```

Output:

```
{'groups': [['a.py'], ['b.py', 'c.py'], ['d.py']], 'findings': ['checked a.py', 'checked b.py', 'checked c.py', 'checked d.py']}
```

Key facts:

- `Send(node, payload)`: the target node receives `payload` as its input, its own private "mini state". That is how each scan task knows *which* files to scan.
- All `Send` tasks run in the **same super-step**, in parallel.
- Their updates are merged into the main state through **reducers**. Without the `operator.add` on `findings`, you would get `InvalidUpdateError`.
- After the step, edges from `scan_group` continue. The next node runs **once** after all tasks finished (the "reduce" step).
- **Pitfall:** if the router returns an **empty list**, no task is scheduled and the run simply ends. CodeGuardian's router returns `"validate_findings"` when there are no files.

### 2.5 Retry policies

Transient failures (a 503 from an agent, a network blip) deserve a retry. LangGraph can retry a node for you:

```python
from langgraph.types import RetryPolicy

g.add_node(
    "scan",
    scan,
    retry_policy=RetryPolicy(max_attempts=3, initial_interval=1.0, backoff_factor=2.0, jitter=True),
)
```

`RetryPolicy` fields (LangGraph 1.3): `initial_interval=0.5`, `backoff_factor=2.0`, `max_interval=128.0`, `max_attempts=3`, `jitter=True`, `retry_on=<default>`. The default `retry_on` (`langgraph.types.default_retry_on`) retries `ConnectionError`, httpx/requests HTTP errors with a **5xx** status, and unknown exception types. It does **not** retry `ValueError`, `TypeError`, `LookupError`, `RuntimeError` or **`OSError`**, and `OSError` includes the built-in `TimeoutError`. It also does not retry 429s (a 4xx). So for CodeGuardian, always pass `retry_on` explicitly, for example `retry_on=(TimeoutError, ConnectionError)` or a predicate. If all attempts fail, the exception propagates out of `invoke`.

Choose **one** retry layer per call. If the HTTP client already retries 429s (Skill 3 uses `tenacity`) and the node also has a `RetryPolicy`, attempts multiply (3 × 3 = 9).

### 2.6 The recursion limit

Every run has a **recursion limit**: the maximum number of super-steps (default 25 in recent versions). Exceeding it raises `GraphRecursionError`. Set it per run:

```python
app.invoke(state, {"configurable": {"thread_id": scan_id}, "recursion_limit": 50})
```

CodeGuardian's longest legal path is about 12 super-steps (prepare, scan fan-out, validate, build, validate, build, validate, decide, review, publish). A limit of 50 leaves headroom and still catches runaway loops. Treat `GraphRecursionError` as a failure that blocks.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Resuming after a crash

If the process dies during step N, the last saved checkpoint is from step N−1. To continue, invoke the **same thread** with `None` as input:

```python
snap = app.get_state(cfg)
if snap.next:  # something was still due to run
    app.invoke(None, cfg)  # continue from the last checkpoint
```

The nodes in `snap.next` run again from scratch. Again: **idempotent side effects**. For CodeGuardian, a recovery job at startup can list `runs` documents with `status == "running"` and an old `updated_at`, and either resume them or fail them closed. Failing closed is simpler and always safe: re-running a scan is cheap compared with the risk of approving on half-done work.

**Durability.** LangGraph 1.x lets you choose when checkpoints are written: `durability="sync"` (before the next step starts; safest), `"async"` (in the background while the next step runs; the default in recent versions), or `"exit"` (only when the run finishes or pauses; fastest, but no mid-run recovery). Pass it to `invoke`/`stream`. For a security gate, `"sync"` costs a few milliseconds per step and gives the strongest guarantee. This parameter is version-sensitive, so check your version's docs.

### 3.2 Time travel and editing state

```python
history = list(app.get_state_history(cfg))  # newest first
before_report = next(h for h in history if h.next == ("build_report",))
app.invoke(None, before_report.config)  # re-run from that checkpoint (a fork)

app.update_state(cfg, {"report_defects": []})  # edit state as if a node had written it
```

Use time travel for debugging ("re-run the report build with the same findings after fixing the template"). Use `update_state` sparingly in production, and audit it: editing state is a powerful override. The CodeGuardian human override goes through `interrupt` + `Command(resume=...)`, so the decision is recorded *by the graph*, not patched in from outside.

### 3.3 `Command`: update and route from a node

Besides resuming, `Command` can be **returned by a node** to update state *and* choose the next node in one go:

```python
from typing import Literal

from langgraph.types import Command


def validate_report(s) -> Command[Literal["build_report", "publish", "fail"]]:
    defects = check(s["report_draft"])
    if not defects:
        return Command(update={"report_status": "approved"}, goto="publish")
    ...
```

This is convenient, but it mixes the side-effecting node with routing. CodeGuardian keeps routing in **pure router functions** (Skill 1), because they are easier to test and to draw. Know `Command(goto=...)` exists, because you will see it in examples and in multi-agent "handoff" patterns.

### 3.4 Streaming events

Stream modes (combine several by passing a list):

| Mode | Yields |
|---|---|
| `"values"` | Full state after each step |
| `"updates"` | `{node: update}` after each node |
| `"custom"` | Anything a node emits with `get_stream_writer()` |
| `"messages"` | LLM tokens and messages from LangChain chat models inside nodes |
| `"debug"` | Detailed internal events |

Progress from inside a node:

```python
from langgraph.config import get_stream_writer


def scan(g):
    write = get_stream_writer()
    write({"progress": f"scanning {len(g['files'])} files"})
    ...


for mode, chunk in app.stream(state, cfg, stream_mode=["updates", "custom"]):
    print(mode, chunk)
```

Output (shape):

```
custom {'progress': 'scanning 2 files'}
updates {'scan': {...}}
```

The API can turn these into `runs` updates (cheap, coarse) or a Server-Sent Events stream for a UI.

### 3.5 Subgraphs

A compiled graph can be a **node** in another graph. If the parent and the child share state keys, the child reads them and its updates flow back to the parent:

```python
class ReportCheck(TypedDict, total=False):
    report_draft: dict
    report_defects: list[str]


def mechanical(s: ReportCheck) -> dict:
    return {"report_defects": [] if s["report_draft"].get("ok") else ["count mismatch"]}


sub = StateGraph(ReportCheck)
sub.add_node("mechanical", mechanical)
sub.add_edge(START, "mechanical")
sub.add_edge("mechanical", END)

parent.add_node("validate_report", sub.compile())  # a subgraph as a node
```

With `{"scan_id": "s", "report_draft": {"ok": False}}` as parent input, the parent ends with `report_defects: ['count mismatch']`. Use subgraphs when a step is itself a multi-step workflow with its own routing. Phase 6B's Report Validator (mechanical checks, then LLM judgement, then merge) is a natural candidate. If the schemas differ, call the subgraph from a wrapper node and map the keys yourself. In Phase 9, the validator becomes a separate A2A service, so the subgraph becomes a remote call.

### 3.6 Error handling layers

| Layer | Handles | CodeGuardian |
|---|---|---|
| Inside the node, at the call boundary | Expected failures of one dependency | `scan` catches and returns `{"errors": [...]}` |
| `RetryPolicy` or HTTP client retries | Transient failures | One layer only (Skill 3: tenacity in the A2A/HTTP client) |
| Routers | Turning errors and budget overruns into the `fail` path | `ok_or_fail`, `route_after_report_check` |
| The runner around `invoke` | Unexpected exceptions, `GraphRecursionError`, bugs | Records the run as failed, BLOCK |
| A stale-run sweeper | The process died | Marks old `running` runs failed and publishes BLOCK |

Recent LangGraph versions also add per-node `timeout=` and `error_handler=` options to `add_node` (present in 1.3). They are new and version-sensitive. CodeGuardian implements the time budget explicitly in state (below), which works with any version and is easy to test.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Global time budgets that fail closed

`SCAN_TIMEOUT_SECONDS` (default 600) must hold for the **whole** run. Three mechanisms together:

1. **A deadline in state.** `prepare_repo` stores `deadline = clock() + timeout`. Every router checks `clock() > deadline` and routes to `fail`. Each `scan` task checks it before starting. The clock is injected (`Deps.clock`), so tests can fake time.
2. **Per-call timeouts** inside nodes (HTTP and A2A clients; Skill 3), so no single call can hang past the deadline.
3. **An outer hard timeout** around the whole run when using `ainvoke`: `async with asyncio.timeout(settings.scan_timeout_seconds + 30)`. This catches a node stuck in code you do not control (Skill 3).

Why not only the outer timeout? Because cancelling from outside gives no chance to *publish* a failure reason through the graph. The in-state deadline lets the graph reach `fail` cleanly. The outer timeout is the last resort, and the runner then publishes BLOCK itself.

### 4.2 Concurrency limits for fan-out

`Send` launches every group at once. With 200 files in groups of 20, that is 10 concurrent scanner calls, each making several LLM calls. That can hit Azure OpenAI tokens-per-minute limits (429). Controls:

- **`max_concurrency`** in the run config limits how many tasks LangGraph runs at once: `{"configurable": {...}, "max_concurrency": 4}` (verified with 1.3: a peak of 3 tasks with `max_concurrency=3`).
- **Group size** (`Deps.group_size`) trades parallelism against per-call context.
- **A semaphore in the client** (Skill 3) protects the quota even when several scans run at once in the same process. `max_concurrency` is per run.

### 4.3 Checkpointer operations

- **Size.** Each checkpoint stores the full state (plus pending writes). With 10 steps and 300 findings at about 1 KB each, a run writes a few MB in total. Keep file contents and raw outputs out of state (Skill 1).
- **Retention.** Checkpoints are working memory. Delete them when a run is finished and its outcome is in `runs` and Blob Storage. Recent checkpointers have `delete_thread(thread_id)`. Or set Cosmos TTL on the checkpoint container (for example 30 days) so paused runs that nobody resumes eventually disappear (and their PRs stay blocked: fail closed).
- **Security.** Checkpoints contain code snippets and findings. Same access controls as the memory containers: managed identity, no keys, private network if possible. Never put tokens or secrets in state.
- **Serialisation.** The default serializer (`JsonPlusSerializer`, msgpack-based) handles Pydantic models, dataclasses, enums and datetimes (the SQLite test below reloads `Finding` objects in a fresh saver). Because someone who can write to the checkpoint database could otherwise trigger unsafe deserialisation, `langgraph-checkpoint` 4.x logs a warning when it loads a type that is not on an allowlist: *"Deserializing unregistered type common.models.Finding from checkpoint. This will be blocked in a future version…"*. Register your types explicitly now, so a future upgrade does not break resuming:

  ```python
  from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

  CHECKPOINT_TYPES = [
      ("common.models", "Finding"),
      ("common.models", "Category"),
      ("common.models", "Severity"),
  ]
  serde = JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)
  saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False), serde=serde)
  ```

  Setting the environment variable `LANGGRAPH_STRICT_MSGPACK=true` opts into the stricter behaviour early. This mechanism is new and version-sensitive, so check the persistence docs for your version. Never switch on `pickle_fallback` to make a warning go away. The alternative is to keep only plain JSON types in state (`finding.model_dump(mode="json")`) and re-validate with `Finding.model_validate` in each node.
- **Upgrades.** Changing node names or state keys can break resuming old threads. Before deploying a structural change, let paused runs finish or fail them closed.

### 4.4 Human-in-the-loop security

The override path is a privileged action, the most attractive target in the system:

- **The API authorises, not the graph.** `POST /scans/{id}/review` checks the caller (Easy Auth identity) against the reviewer list *before* resuming. The graph just records what it receives.
- **The identity comes from auth**, not the request body. The runner adds `user` to the resume value.
- **A reason is mandatory.** The graph only approves if `approve`, `reason` and `user` are all present. Otherwise the decision stays BLOCK.
- **Store the override in Cosmos** (`type: "override"`: PR, user, reason, timestamp, findings fingerprints), as the gate policy skill requires. Do it in `publish`.
- **Only resume runs that are actually waiting** (`status == "awaiting_review"`; 409 otherwise), so nobody can inject a resume into a running scan.
- **The PR stays blocked while waiting.** In Phase 10, the check run is set to failure ("blocked, awaiting optional override") as soon as the run pauses. Silence never approves.

### 4.5 Observability

- Correlation: `thread_id == scan_id == the logging correlation id` (`common/logging.py`), and Phase 9 propagates it over A2A.
- Record each node's duration (from `updates` stream timing) on the run, or as OpenTelemetry spans in Phase 13.
- Metrics: runs by final status, rebuild count distribution, time-budget failures, interrupts waiting, override count. An alert on "override count > N per week" catches abuse.
- For a stuck run, `get_state(cfg).next` and `tasks` tell you exactly which node it is in. That is the "inspect the checkpoint and traces" fix from the project document's troubleshooting table.

### 4.6 Testing advanced behaviour

| Behaviour | Test technique |
|---|---|
| Fan-out and merge | Fake `scan_files` counts calls. Assert the number of groups and the merged list length. |
| Rebuild limit | Fake report validator always returns defects. Assert 2 builds, then `fail`. |
| Time budget | Injected clock that advances inside the fake scan |
| Interrupt and resume | `invoke` → assert `__interrupt__` and `get_state().next` → `invoke(Command(resume=...))` |
| Restart survival | SQLite file: run until the interrupt, create a **new** saver and graph, resume |
| API integration | `TestClient` + `InMemoryMemoryStore` + fake `Deps` |

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** All code below was tested together (30 tests passing) with LangGraph 1.3 and the repo's `common/` package. It upgrades the version-1 graph from the previous guide in place.

### 5.1 `services/orchestrator/graph.py` (version 2)

```python
"""CodeGuardian orchestration graph (Phase 8)."""

from __future__ import annotations

import operator
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from common.logging import get_logger
from common.models import Finding
from services.pr_gate_agent.policy import Decision, decide

log = get_logger(__name__)


class ScanState(TypedDict, total=False):
    # input
    scan_id: str
    repo: str
    ref: str
    mode: Literal["full", "pr"]
    deadline: float  # epoch seconds; set by prepare_repo from SCAN_TIMEOUT_SECONDS
    # working memory
    file_inventory: list[str]
    candidate_findings: Annotated[list[Finding], operator.add]  # fan-in reducer
    validated_findings: list[Finding]
    suppressed: list[dict]
    report_draft: dict
    report_status: Literal["pending", "approved", "defects", "failed"]
    report_defects: list[str]
    retry_count: int
    decision: str
    override: dict
    errors: Annotated[list[str], operator.add]


class ScanGroup(TypedDict):
    """Payload sent to one parallel `scan` task by the Send API."""

    scan_id: str
    repo: str
    files: list[str]
    deadline: float


@dataclass
class Deps:
    """Everything the graph calls. Phase 8: local functions. Phase 9: A2A clients. Tests: fakes."""

    list_files: Callable[[str, str, str], list[str]]  # (repo, ref, mode) -> paths
    scan_files: Callable[[str, list[str]], list[Finding]]  # (repo, files) -> candidates
    validate_findings: Callable[[str, list[Finding]], tuple[list[Finding], list[dict]]]
    build_report: Callable[[ScanState], dict]
    validate_report: Callable[[dict], list[str]]  # [] means approved
    publish: Callable[[ScanState], None]
    max_files: int = 200
    group_size: int = 20
    max_report_rebuilds: int = 2
    timeout_seconds: int = 600
    clock: Callable[[], float] = time.time


def build_graph(deps: Deps, checkpointer=None):
    def over_budget(s: ScanState) -> bool:
        return deps.clock() > s.get("deadline", float("inf"))

    # ---------- nodes: each returns a PARTIAL update ----------
    def prepare_repo(s: ScanState) -> dict[str, Any]:
        files = deps.list_files(s["repo"], s.get("ref", "main"), s.get("mode", "full"))
        update: dict[str, Any] = {
            "file_inventory": files[: deps.max_files],
            "deadline": deps.clock() + deps.timeout_seconds,
            "retry_count": 0,
            "report_status": "pending",
        }
        if len(files) > deps.max_files:
            log.warning("inventory truncated to MAX_FILES=%s (was %s)", deps.max_files, len(files))
        return update

    def scan(g: ScanGroup) -> dict[str, Any]:
        if deps.clock() > g["deadline"]:
            return {"errors": [f"time budget exceeded before scanning {len(g['files'])} files"]}
        try:
            return {"candidate_findings": deps.scan_files(g["repo"], g["files"])}
        except Exception as exc:  # a missing group means incomplete evidence: fail closed later
            return {"errors": [f"scan failed for group starting {g['files'][0]}: {exc!r}"]}

    def validate_findings(s: ScanState) -> dict[str, Any]:
        validated, suppressed = deps.validate_findings(s["repo"], s.get("candidate_findings", []))
        return {"validated_findings": validated, "suppressed": suppressed}

    def build_report(s: ScanState) -> dict[str, Any]:
        return {"report_draft": deps.build_report(s)}

    def validate_report(s: ScanState) -> dict[str, Any]:
        defects = deps.validate_report(s["report_draft"])
        if not defects:
            return {"report_status": "approved", "report_defects": []}
        return {
            "report_status": "defects",
            "report_defects": defects,
            "retry_count": s.get("retry_count", 0) + 1,
        }

    def decide_pr(s: ScanState) -> dict[str, Any]:
        ok = not s.get("errors") and s.get("report_status") == "approved"
        return {"decision": decide(s.get("validated_findings", []), scan_ok=ok, report_ok=ok).value}

    def human_review(s: ScanState) -> dict[str, Any]:
        # Pauses the run. The API resumes it with Command(resume={...}) after checking authorisation.
        answer = interrupt(
            {"scan_id": s["scan_id"], "decision": s["decision"], "question": "override BLOCK?"}
        )
        if answer.get("approve") and answer.get("reason") and answer.get("user"):
            return {"decision": "APPROVE_OVERRIDE", "override": answer}
        return {}

    def publish(s: ScanState) -> dict[str, Any]:
        deps.publish(s)
        return {}

    def fail(s: ScanState) -> dict[str, Any]:
        reason = s.get("errors") or [f"report invalid after {s.get('retry_count', 0)} attempts"]
        log.error("scan failed closed: %s", reason)
        out: dict[str, Any] = {"report_status": "failed", "decision": Decision.BLOCK.value}
        deps.publish({**s, **out})  # PR mode: check run = failure with the reason
        return out

    # ---------- routers: pure functions of state (and the injected clock) ----------
    def route_to_scan(s: ScanState) -> list[Send] | str:
        if s.get("errors") or over_budget(s):
            return "fail"
        files = s.get("file_inventory", [])
        if not files:
            return "validate_findings"  # nothing to scan: skip fan-out (an empty Send list would end the run)
        n = deps.group_size
        return [
            Send(
                "scan",
                {
                    "scan_id": s["scan_id"],
                    "repo": s["repo"],
                    "files": files[i : i + n],
                    "deadline": s["deadline"],
                },
            )
            for i in range(0, len(files), n)
        ]

    def ok_or_fail(next_node: str) -> Callable[[ScanState], str]:
        def route(s: ScanState) -> str:
            return "fail" if s.get("errors") or over_budget(s) else next_node

        return route

    def route_after_report_check(s: ScanState) -> str:
        if s.get("errors") or over_budget(s):
            return "fail"
        if s["report_status"] == "approved":
            return "decide_pr" if s.get("mode") == "pr" else "publish"
        return "build_report" if s.get("retry_count", 0) < deps.max_report_rebuilds else "fail"

    def route_after_decision(s: ScanState) -> str:
        return "human_review" if s["decision"] == Decision.BLOCK.value else "publish"

    g = StateGraph(ScanState)
    for name, fn in [
        ("prepare_repo", prepare_repo),
        ("scan", scan),
        ("validate_findings", validate_findings),
        ("build_report", build_report),
        ("validate_report", validate_report),
        ("decide_pr", decide_pr),
        ("human_review", human_review),
        ("publish", publish),
        ("fail", fail),
    ]:
        g.add_node(name, fn)

    g.add_edge(START, "prepare_repo")
    g.add_conditional_edges("prepare_repo", route_to_scan, ["scan", "validate_findings", "fail"])
    g.add_conditional_edges("scan", ok_or_fail("validate_findings"), ["validate_findings", "fail"])
    g.add_conditional_edges("validate_findings", ok_or_fail("build_report"), ["build_report", "fail"])
    g.add_edge("build_report", "validate_report")
    g.add_conditional_edges(
        "validate_report", route_after_report_check, ["decide_pr", "publish", "build_report", "fail"]
    )
    g.add_conditional_edges("decide_pr", route_after_decision, ["human_review", "publish"])
    g.add_edge("human_review", "publish")
    g.add_edge("publish", END)
    g.add_edge("fail", END)
    return g.compile(checkpointer=checkpointer)
```

What changed from version 1, and why:

| Change | Spec it satisfies |
|---|---|
| `route_to_scan` returns `Send("scan", ScanGroup)` per group of `group_size` files | "Fan-out the scan node over file groups … reducer on `candidate_findings`" (section 4.8) |
| `scan` takes a `ScanGroup`, not the full state | Each task only sees its files and the deadline |
| `deadline` in state + `over_budget` in every router | "global time budget; fail closed when exceeded" |
| `ok_or_fail` after `scan` and `validate_findings` | Any error anywhere leads to `fail` |
| `human_review` with `interrupt()` | "interrupt before `human_review` so the run pauses and can be resumed with a decision" |
| `override` key | Override details flow to `publish`, which stores them in Cosmos |
| `checkpointer` passed in | One thread per scan |

Two subtleties. Routers that read the clock are deterministic *given* the injected clock, which is how the tests stay reliable. And after the parallel `scan` tasks, `ok_or_fail` is evaluated once per task, but `validate_findings` (or `fail`) still runs once, because LangGraph de-duplicates triggers within a step.

A note on the gate for an empty inventory: a PR that only deletes files produces no files to scan, so the decision is APPROVE. That is correct per the policy table ("No findings → APPROVE"). If you would rather treat "nothing scanned" as suspicious, make it a policy decision in `decide()` and test it, not a quirk of the graph.

### 5.2 `services/orchestrator/checkpoint.py`

```python
"""Checkpointer factory: SQLite file locally, a durable store in Azure."""

from __future__ import annotations

import sqlite3
from pathlib import Path

# Types we store in ScanState; allow-listed for safe checkpoint deserialisation (see 4.3).
CHECKPOINT_TYPES = [
    ("common.models", "Finding"),
    ("common.models", "Category"),
    ("common.models", "Severity"),
]


def _serde():
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer  # version-sensitive

    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


def make_checkpointer(kind: str = "sqlite", path: str = ".checkpoints/graph.sqlite"):
    if kind == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    if kind == "sqlite":
        from langgraph.checkpoint.sqlite import SqliteSaver

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: FastAPI runs background tasks in worker threads.
        return SqliteSaver(sqlite3.connect(path, check_same_thread=False), serde=_serde())
    if kind == "cosmos":
        from langchain_azure_cosmosdb import CosmosDBSaverSync  # version-sensitive: check its README

        from common.config import get_settings

        s = get_settings()
        return CosmosDBSaverSync(
            database_name=s.cosmos_db,
            container_name="checkpoints",  # pre-created with partition key /partition_key
            endpoint=s.cosmos_endpoint,
            key=s.cosmos_key.get_secret_value() if s.cosmos_key else None,  # None -> DefaultAzureCredential
        )
    raise ValueError(f"unknown checkpointer kind: {kind}")
```

Add a config key `checkpointer: str = "sqlite"` to `Settings` (`CHECKPOINTER=cosmos` in Azure), and add `.checkpoints/` to `.gitignore`. Pre-create the Cosmos container in `infra/provision.sh`:

```bash
az cosmosdb sql container create -g "$RG" -a "$COSMOS" -d "$COSMOS_DB" -n checkpoints \
  --partition-key-path /partition_key --ttl 2592000 -o none 2>/dev/null || true   # 30-day TTL
```

The `cosmos` branch was checked against the `langchain-azure-cosmosdb` 1.1 constructor signature but not run against a live account in this guide. Run it once against your account and keep the integration test (Exercise 6).

### 5.3 `services/orchestrator/runner.py`

```python
"""Runs the graph for one scan and mirrors the outcome into the `runs` container."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from langgraph.types import Command

from common.logging import get_logger, scan_id_var

log = get_logger(__name__)


def thread_config(scan_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": scan_id}, "recursion_limit": 50}


def _status(out: dict[str, Any]) -> str:
    if "__interrupt__" in out:
        return "awaiting_review"
    return "failed" if out.get("report_status") == "failed" else "completed"


def run_graph(graph, store, run: dict[str, Any], resume: dict[str, Any] | None = None) -> None:
    token = scan_id_var.set(run["id"])
    try:
        run.update(status="running")
        store.save_run(run)
        payload = (
            Command(resume=resume)
            if resume is not None
            else {"scan_id": run["id"], "repo": run["repo"], "ref": run["ref"], "mode": run["mode"]}
        )
        out = graph.invoke(payload, thread_config(run["id"]))
        run.update(
            status=_status(out),
            decision=out.get("decision"),
            report_status=out.get("report_status"),
            errors=out.get("errors", []),
        )
    except Exception as exc:  # anything unexpected (incl. GraphRecursionError): fail closed and record why
        log.exception("graph crashed")
        run.update(status="failed", decision="BLOCK", errors=[f"orchestrator error: {exc!r}"])
    finally:
        run["updated_at"] = datetime.now(UTC).isoformat()
        store.save_run(run)
        scan_id_var.reset(token)
```

The `thread_id` is the `scan_id`, so one scan = one thread. The runner records `awaiting_review` when the graph pauses, and BLOCK on any unexpected error. In Phase 10, the runner (or `publish`/`fail`) also updates the GitHub check run.

### 5.4 Exposing the graph via FastAPI: `services/orchestrator/main.py` (Phase 8 changes)

Starting from the Phase 7 file, make these changes:

```python
from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from services.orchestrator.checkpoint import make_checkpointer
from services.orchestrator.deps import SettingsDep, StoreDep, UserDep, reviewers
from services.orchestrator.graph import build_graph
from services.orchestrator.runner import run_graph
from services.orchestrator.wiring import make_deps  # Skill 1, 5.4


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    if not hasattr(app.state, "store"):
        ...  # as in Phase 7
    if not hasattr(app.state, "graph"):  # tests inject a graph built with fake Deps
        app.state.graph = build_graph(
            make_deps(settings, app.state.store, agents=...),  # your Phase 5-7 agents
            make_checkpointer(settings.checkpointer),
        )
    yield


@app.post("/scans", status_code=status.HTTP_202_ACCEPTED, response_model=ScanAccepted)
def create_scan(
    req: ScanRequest, background: BackgroundTasks, store: StoreDep, request: Request
) -> ScanAccepted:
    scan_id = f"scan-{uuid.uuid4().hex[:12]}"
    run = {
        "id": scan_id,
        "repo": req.repo.lower(),
        "ref": req.ref,
        "mode": req.mode,
        "type": "run",
        "status": "queued",
        "created_at": datetime.now(UTC).isoformat(),
    }
    store.save_run(run)
    background.add_task(run_graph, request.app.state.graph, store, dict(run))
    return ScanAccepted(scan_id=scan_id, status="queued", status_url=f"/scans/{scan_id}")


class ReviewIn(BaseModel):
    approve: bool
    reason: str = Field(min_length=10, max_length=2000)


@app.post("/scans/{scan_id}/review", status_code=status.HTTP_202_ACCEPTED)
def review_scan(
    scan_id: str,
    body: ReviewIn,
    background: BackgroundTasks,
    request: Request,
    store: StoreDep,
    user: UserDep,
    settings: SettingsDep,
) -> dict:
    if user not in reviewers(settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only security reviewers may override")
    run = store.get_run(scan_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "scan not found")
    if run.get("status") != "awaiting_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "scan is not waiting for review")
    resume = {"approve": body.approve, "reason": body.reason, "user": user}  # user from auth, not body
    background.add_task(run_graph, request.app.state.graph, store, run, resume)
    return {"scan_id": scan_id, "status": "resuming"}
```

`GET /scans/{scan_id}` stays as in Phase 7: it reads the `runs` document. For live detail you can add `GET /scans/{scan_id}/state`, which returns `graph.get_state(thread_config(scan_id)).next` plus a few safe fields. Never return raw state to clients, because it contains code snippets.

### 5.5 Tests: `tests/test_graph.py`

```python
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from common.models import Finding
from services.orchestrator.graph import Deps, build_graph


def finding(path, sev="critical", validated=True):
    return Finding(
        id="x",
        category="vulnerability",
        severity=sev,
        title="t",
        file_path=path,
        start_line=1,
        end_line=1,
        evidence="eval(x)",
        explanation="e",
        rule_id="bandit:B307",
        suggested_fix="f",
        validated=validated,
    )


class Fake:
    def __init__(self, report_defects=None, files=None, scan_error_on=None):
        self.calls = {"build_report": 0, "scan": 0, "publish": []}
        self.report_defects = report_defects or []
        self.files = files if files is not None else [f"src/m{i}.py" for i in range(5)]
        self.scan_error_on = scan_error_on

    def deps(self, **kw):
        def scan_files(repo, files):
            self.calls["scan"] += 1
            if self.scan_error_on in files:
                raise TimeoutError("scanner agent did not answer")
            return [finding(p) for p in files if p.endswith("0.py")]

        def build_report(s):
            self.calls["build_report"] += 1
            return {"findings": len(s.get("validated_findings", []))}

        return Deps(
            list_files=lambda repo, ref, mode: self.files,
            scan_files=scan_files,
            validate_findings=lambda repo, c: (c, []),
            build_report=build_report,
            validate_report=lambda r: list(self.report_defects),
            publish=lambda s: self.calls["publish"].append(s.get("decision") or s.get("report_status")),
            group_size=2,
            **kw,
        )


def cfg(t="t1"):
    return {"configurable": {"thread_id": t}, "recursion_limit": 25}


def test_full_scan_happy_path():
    fake = Fake()
    app = build_graph(fake.deps(), InMemorySaver())
    out = app.invoke({"scan_id": "s1", "repo": "acme/shop", "mode": "full"}, cfg())
    assert fake.calls["scan"] == 3  # 5 files in groups of 2 -> 3 parallel tasks
    assert len(out["candidate_findings"]) == 1  # merged by the reducer
    assert out["report_status"] == "approved" and fake.calls["publish"] == ["approved"]


def test_broken_report_loops_once_then_fails_closed():
    """Phase 8 checkpoint: break the report on purpose."""
    fake = Fake(report_defects=["count mismatch: summary says 3, detail has 1"])
    app = build_graph(fake.deps(), InMemorySaver())
    out = app.invoke({"scan_id": "s2", "repo": "acme/shop", "mode": "pr"}, cfg("t2"))
    assert fake.calls["build_report"] == 2  # first build + exactly one rebuild
    assert out["report_status"] == "failed" and out["decision"] == "BLOCK"
    assert fake.calls["publish"] == ["BLOCK"]


def test_scanner_failure_fails_closed():
    fake = Fake(scan_error_on="src/m3.py")
    out = build_graph(fake.deps(), InMemorySaver()).invoke(
        {"scan_id": "s3", "repo": "acme/shop", "mode": "pr"}, cfg("t3")
    )
    assert out["decision"] == "BLOCK" and any("scanner agent" in e for e in out["errors"])


def test_time_budget_fails_closed():
    now = [0.0]
    fake = Fake()
    deps = fake.deps(timeout_seconds=60, clock=lambda: now[0])
    real_scan = deps.scan_files

    def slow_scan(repo, files):  # every scan "takes" 100 s of fake time
        now[0] += 100
        return real_scan(repo, files)

    deps.scan_files = slow_scan
    out = build_graph(deps, InMemorySaver()).invoke(
        {"scan_id": "s4", "repo": "acme/shop", "mode": "pr"}, cfg("t4")
    )
    assert out["decision"] == "BLOCK" and out["report_status"] == "failed"
    assert fake.calls["build_report"] == 0  # never got past the scan


def test_empty_inventory_still_completes():
    fake = Fake(files=[])
    out = build_graph(fake.deps(), InMemorySaver()).invoke(
        {"scan_id": "s5", "repo": "a/b", "mode": "pr"}, cfg("t5")
    )
    assert out["decision"] == "APPROVE"


def test_block_pauses_for_human_then_override_resumes():
    fake = Fake()
    app = build_graph(fake.deps(), InMemorySaver())
    out = app.invoke({"scan_id": "s6", "repo": "acme/shop", "mode": "pr"}, cfg("t6"))
    assert "__interrupt__" in out and out["decision"] == "BLOCK"
    assert app.get_state(cfg("t6")).next == ("human_review",)
    out = app.invoke(
        Command(resume={"approve": True, "user": "lead@contoso.com", "reason": "hotfix, ticket SEC-1"}),
        cfg("t6"),
    )
    assert out["decision"] == "APPROVE_OVERRIDE" and fake.calls["publish"] == ["APPROVE_OVERRIDE"]


def test_state_survives_restart_with_sqlite(tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    db = tmp_path / "cp.sqlite"
    fake = Fake()
    with SqliteSaver.from_conn_string(str(db)) as saver:
        build_graph(fake.deps(), saver).invoke(
            {"scan_id": "s7", "repo": "acme/shop", "mode": "pr"}, cfg("t7")
        )
    # "restart": brand-new saver and graph objects, same file
    with SqliteSaver.from_conn_string(str(db)) as saver:
        app = build_graph(fake.deps(), saver)
        snap = app.get_state(cfg("t7"))
        assert snap.next == ("human_review",)
        assert isinstance(snap.values["candidate_findings"][0], Finding)
        out = app.invoke(Command(resume={"approve": False}), cfg("t7"))
        assert out["decision"] == "BLOCK"
```

Expected: `pytest -q tests/test_graph.py` prints `7 passed`. The restart test is the Phase 7 checkpointer requirement ("short-term state survives restarts") as an automated test. The broken-report test is the Phase 8 checkpoint.

An API-level test (`tests/test_scans_api.py`) builds a small FastAPI app (or uses the real one with `app.state.graph` injected), posts a PR scan, asserts `status == "awaiting_review"`, posts a review, and asserts `decision == "APPROVE_OVERRIDE"`. `BackgroundTasks` complete before `TestClient` returns, so no sleeping is needed.

### 5.6 The Phase 8 checkpoint, by hand

1. `uvicorn services.orchestrator.main:app --port 8000` with real `Deps` and `CHECKPOINTER=sqlite`.
2. `POST /scans {"repo": "<you>/seeded-repo"}` → poll `GET /scans/{id}` until `completed`, with a report URL.
3. Break the report on purpose: temporarily make the Report Generator write a wrong count (or set an environment flag your report builder honours, for example `CG_CORRUPT_REPORT=1`, in a dev build only). Scan again. The logs show `build_report` twice, then `scan failed closed`, and the run is `failed` with decision BLOCK.
4. Inspect it:

```powershell
python -c "from services.orchestrator.checkpoint import make_checkpointer as m; from services.orchestrator.graph import build_graph; from tests.test_graph import Fake; g=build_graph(Fake().deps(), m('sqlite')); s=g.get_state({'configurable':{'thread_id':'<scan-id>'}}); print(s.next, s.values.get('retry_count'), s.values.get('report_defects'))"
```

Expected output for the broken run: `() 2 ['...your defect...']`.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Explore a checkpoint history
**Goal:** read checkpoints.
Run the version-2 graph on a fake PR scan with `InMemorySaver`. Print `get_state_history` as `(step, next, list(values))`.
**You're done when** you can point to the super-step where the three `scan` tasks ran together.

<details><summary>Hint</summary>

The checkpoint *before* the parallel step has `next == ('scan', 'scan', 'scan')`. The `Send` tasks appear as three entries of the same node name.
</details>

### Exercise 2: Interrupt re-execution
**Goal:** prove that a node re-runs on resume.
Add a counter to a fake side effect before `interrupt()` in a copy of `human_review`. Show that it runs twice. Then move the side effect after the interrupt and show that it runs once.
**You're done when** you can explain the rule in one sentence.

<details><summary>Answer</summary>

On resume, LangGraph re-executes the interrupted node from the top, and `interrupt()` returns the resume value instead of pausing. So code before `interrupt()` runs once per pause plus once on resume and must be idempotent, or be moved after the interrupt or into another node.
</details>

### Exercise 3: Static breakpoint version
**Goal:** compare `interrupt_before` with `interrupt()`.
Compile with `interrupt_before=["human_review"]`, remove the `interrupt()` call, and implement the override by `update_state(cfg, {"override": {...}})` followed by `invoke(None, cfg)`.
**You're done when** the override test passes with this variant. Write two sentences on why the project uses `interrupt()`.

<details><summary>Discussion</summary>

Both work. `interrupt()` keeps the protocol (question payload in, answer out) inside the node, so the graph records what was asked and what was answered, and validation of the answer lives in one place. `update_state` lets the caller write *any* key, which is a broader and riskier override surface.
</details>

### Exercise 4: Concurrency limit
**Goal:** bound the fan-out.
Make the fake `scan_files` sleep 50 ms and record the peak concurrency. Run with 20 files, `group_size=2` and `{"max_concurrency": 3}` in the config.
**You're done when** the peak is 3 and the result still contains every finding.

<details><summary>Hint</summary>

Sync nodes run in a thread pool, so use a `threading.Lock` around the counter. The async version is in Skill 3.
</details>

### Exercise 5: Retry policy versus in-node error capture
**Goal:** understand how they interact.
Give `scan` a `RetryPolicy(max_attempts=3, retry_on=TimeoutError)`. Make the fake raise `TimeoutError` twice and then succeed. What happens with the current `scan`, which catches every exception?
**You're done when** you have made the retry actually happen and the test proves 3 calls.

<details><summary>Answer</summary>

Because `scan` catches the exception and returns `errors`, the policy never sees an exception, so there is no retry and the run fails closed after one attempt. Either re-raise retryable errors (`except TimeoutError: raise`) and catch only the rest, or retry inside the client (Skill 3). Choose one layer.
</details>

### Exercise 6: Durable checkpointer on Cosmos
**Goal:** run the pause-and-resume test against Cosmos.
Pre-create the `checkpoints` container, set `CHECKPOINTER=cosmos`, and adapt `test_state_survives_restart_with_sqlite` into an opt-in integration test (`COSMOS_IT=1`).
**You're done when** a PR-mode run pauses in one Python process and is resumed with an override from **another** process.

<details><summary>Hints</summary>

Use a fresh `thread_id` per test run (uuid). Check the Data Explorer: items are partitioned by `partition_key` (derived from the thread id). If you get 403 on startup, the library tried to create the container: make sure it exists and the identity has the data-plane role.
</details>

### Exercise 7 (project): Phase 8 complete
**Goal:** upgrade `graph.py`, add `checkpoint.py`, `runner.py`, the review endpoint and tests to the repo.
**You're done when** the PLAN.md checkpoint passes: a full scan runs from one API call to a stored report, and a broken report loops once, then fails closed. Tick the Phase 8 box in PLAN.md.

<details><summary>Checklist</summary>

One `thread_id` per scan. `recursion_limit` is set. The deadline comes from `SCAN_TIMEOUT_SECONDS`. `max_concurrency` or a client semaphore bounds fan-out. The review endpoint checks reviewer, status 409 and reason. Overrides are stored in Cosmos. `.checkpoints/` is gitignored. All tests pass, and `ruff check .` is clean.
</details>

### Exercise 8 (stretch): Stale-run sweeper
**Goal:** handle crashed processes.
Write `sweep_stale_runs(store, graph, older_than=timedelta(minutes=15))` that finds `runs` with `status == "running"` and an old `updated_at`, and marks them `failed` with decision BLOCK (and, in Phase 10, a failing check run). Call it from the lifespan startup.
**You're done when** a test with a fake store proves that stale runs are failed and fresh ones are untouched.

<details><summary>Hint</summary>

Add `list_runs(status)` to the `MemoryStore` protocol. In Cosmos that is a cross-partition query, which is fine at startup. Do not resume automatically. Failing closed is the safe default, and a human can re-run.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ValueError: Checkpointer requires one or more of the following 'configurable' keys: thread_id ...` | Invoked a checkpointed graph without `thread_id` | Always pass `{"configurable": {"thread_id": scan_id}}` |
| State "remembers" the previous scan | Reused a thread id | One thread per scan (`thread_id = scan_id`) |
| Interrupt does nothing / error about checkpointer | Compiled without a checkpointer | `compile(checkpointer=...)` |
| Side effect happens twice around an interrupt | Node re-executes on resume | Idempotent side effects, or move them after `interrupt()` |
| Run ends right after `prepare_repo` with no error | `Send` router returned `[]` | Route to the next node when there is nothing to fan out |
| `InvalidUpdateError` after adding `Send` | Parallel tasks write a key without a reducer | Reducer on `candidate_findings` and `errors` |
| `GraphRecursionError` | Loop without an exit, or limit too small for the graph | Fix the router and counter. Set `recursion_limit` to about 50. |
| Resume works locally but not in Azure | SQLite file per replica, or `InMemorySaver` | Durable shared checkpointer (Cosmos or Postgres) |
| 403 when the Cosmos checkpointer starts | Library tries to create the container under managed identity | Pre-create the container in `provision.sh` |
| `sqlite3.ProgrammingError: SQLite objects created in a thread can only be used in that same thread` | Default `check_same_thread=True` with FastAPI background threads | `sqlite3.connect(path, check_same_thread=False)` |
| Many 429s from Azure OpenAI during scans | Unbounded fan-out | `max_concurrency`, smaller groups, a client semaphore with backoff (Skill 3) |
| Old paused runs fail after a deploy | State keys or node names changed | Keep backward-compatible state, or fail old runs closed before deploying |
| Retries never happen | Node swallows exceptions before `RetryPolicy` sees them | One retry layer. Re-raise retryable errors if using the policy. |

---

## 8. Self-check quiz

1. What is a thread, and what thread id does CodeGuardian use?
2. Which checkpointer would you use for unit tests, local dev and Azure, and why?
3. What does `get_state(cfg).next == ("human_review",)` tell you?
4. What happens inside the node when you resume with `Command(resume=v)`?
5. Why must the interrupt payload be JSON-serialisable?
6. What does a `Send` target node receive as input?
7. What happens if a `Send` router returns an empty list?
8. How do you limit the number of parallel `scan` tasks?
9. Why does CodeGuardian store a `deadline` in state instead of relying only on an outer timeout?
10. Why must the review endpoint add `user` itself instead of reading it from the body?
11. Name two risks of `update_state` in production.
12. What should happen to a run whose process died during `validate_findings`?
13. How many times does `build_report` run in the Phase 8 checkpoint test, and why?

<details><summary>Answers</summary>

1. A sequence of checkpoints identified by `thread_id`. CodeGuardian uses `thread_id = scan_id`.
2. `InMemorySaver` for tests (fast, no files). `SqliteSaver` for local dev (survives restarts). Cosmos (or Postgres) in Azure, because it is durable and shared across replicas.
3. The run is paused (interrupted, or stopped) before or inside `human_review`, waiting to be resumed.
4. The node re-executes from its first line, and `interrupt()` returns `v` instead of pausing.
5. It is stored in the checkpoint and returned to API clients.
6. The `Send` payload (its own private input), not the full graph state.
7. No tasks are scheduled and the run ends after that step.
8. `max_concurrency` in the run config, group size, and a semaphore in the client.
9. So routers can send the run to `fail` gracefully and publish the reason. The outer timeout is a last resort.
10. Identity must come from authentication. A body field can claim to be anyone.
11. It can write any key, bypassing node logic, and the edit is not a normal graph decision, so it is harder to audit.
12. A sweeper marks it failed (BLOCK) or resumes it from the last checkpoint with `invoke(None, cfg)`. CodeGuardian fails it closed.
13. Twice: the first build fails validation (retry_count 1 < 2, so rebuild), the second fails (retry_count 2, so `fail`).
</details>

---

## 9. Interview / design-review questions

**Q1. "Why not use Cosmos `runs` documents as the checkpointer and skip LangGraph persistence?"**
<details><summary>Model answer</summary>

They serve different purposes. A checkpointer stores the full, versioned execution state, including pending writes from parallel tasks and interrupt data, so the engine can resume precisely. Re-implementing that would be error-prone. `runs` is a small business record for the API and audits. We use both: the checkpointer (on Cosmos via the official saver, in its own container) as the engine's truth, and `runs` as a stable, queryable mirror maintained by the runner.
</details>

**Q2. "A blocked PR waits for an override for three days and the container was redeployed twice. Walk me through what happens."**
<details><summary>Model answer</summary>

When the run reached `human_review`, `interrupt()` saved a checkpoint in the durable checkpointer, the runner set `runs.status = awaiting_review`, and the check run showed failure, so the PR stays blocked. Redeployments do not matter because no process holds the run. Three days later, a reviewer calls `POST /scans/{id}/review`. Any replica authorises them, checks the status, and resumes the thread with `Command(resume={approve, reason, user})`. `human_review` re-executes, receives the answer, sets `APPROVE_OVERRIDE`, and `publish` stores the override in Cosmos and updates GitHub. Risks: the deploy changed state keys or node names (avoid by keeping compatibility, or fail old runs), and checkpoint TTL expired (the run stays blocked, and a re-run is needed).
</details>

**Q3. "How do you keep fan-out from melting your Azure OpenAI quota?"**
<details><summary>Model answer</summary>

Three levels. Per run, `max_concurrency` on the LangGraph config and a sensible group size. Per process, an `asyncio.Semaphore` around LLM and agent calls, so several concurrent scans share a budget. Per call, retries with exponential backoff and jitter on 429s that respect `Retry-After`. Plus budgets: `MAX_FILES`, `MAX_TOKENS_PER_FILE`, and the global deadline, after which we fail closed rather than retry forever. I would size concurrency from the deployment's tokens-per-minute quota and the average tokens per group, and alert on 429 rates.
</details>

**Q4. "Is the time budget really enforced if a node hangs?"**
<details><summary>Model answer</summary>

The in-state deadline is checked only at step boundaries, so a hanging node is not interrupted by it. That is why every external call inside nodes has its own timeout (HTTP or A2A clients), and why the runner can wrap `ainvoke` in `asyncio.timeout` as a hard stop. Cancellation is cooperative: async code is cancelled at the next `await`, and blocking sync code cannot be cancelled, so we avoid blocking calls in async nodes. If the hard timeout fires, the runner records failure and publishes BLOCK itself, because the graph never reached `fail`.
</details>

**Q5. "Compare `interrupt()` with a polling design where `human_review` checks Cosmos for an approval every minute."**
<details><summary>Model answer</summary>

Polling keeps a worker busy for days, costs RUs, and dies with the process, after which you need recovery logic anyway. `interrupt()` releases all resources: the run exists only as a checkpoint until someone resumes it, on any replica. It also makes the human decision an explicit, recorded input to the graph (payload asked, answer received) instead of a side channel. Polling's only advantage is no dependency on checkpointer semantics, which is not worth it.
</details>

**Q6. "What would you change to support 100 concurrent scans?"**
<details><summary>Model answer</summary>

Move execution off the web process: `POST /scans` enqueues to Service Bus, and worker replicas (scaled by KEDA on queue length in Container Apps) run the graph. Use async nodes and `ainvoke` with async clients for high concurrency per worker, plus a shared rate limiter for Azure OpenAI (per-process semaphores are not global, so use quota-aware batching or APIM in front of AOAI). Use a durable, shared checkpointer (Cosmos or Postgres) with TTL, and a per-repo lease so baselines are not raced. Observability: queue depth, run latency percentiles, 429 rates.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Checkpoint** | Snapshot of graph state plus scheduling info, saved after a super-step |
| **Checkpointer** | Storage backend for checkpoints (memory, SQLite, Postgres, Cosmos, …) |
| **Thread / thread_id** | A named sequence of checkpoints; one per scan in CodeGuardian |
| **StateSnapshot** | Result of `get_state`: values, next, tasks, interrupts, config, metadata |
| **Interrupt** | Pause inside a node (`interrupt(payload)`) until resumed with `Command(resume=...)` |
| **Static breakpoint** | `interrupt_before` / `interrupt_after` at compile or invoke time |
| **Command** | Object to resume a run, or returned by a node to update and `goto` |
| **Send** | Router output that schedules a node with a private payload; enables map-reduce |
| **Map-reduce** | Fan out work per item (map), merge results with a reducer (reduce) |
| **RetryPolicy** | Per-node automatic retry configuration |
| **Recursion limit** | Maximum super-steps per run |
| **max_concurrency** | Run config limiting parallel tasks |
| **Durability** | When checkpoints are written: `sync`, `async`, `exit` (1.x) |
| **Time travel** | Re-running from an earlier checkpoint in the history |
| **Subgraph** | A compiled graph used as a node of another graph |
| **Stale run** | A run marked running whose process died; failed closed by a sweeper |

---

## 11. Further reading (official documentation)

- Persistence (checkpointers, threads, state history): https://docs.langchain.com/oss/python/langgraph/persistence
- Interrupts (human-in-the-loop): https://docs.langchain.com/oss/python/langgraph/interrupts
- Graph API (Send, Command, reducers): https://docs.langchain.com/oss/python/langgraph/graph-api
- Streaming: https://docs.langchain.com/oss/python/langgraph/streaming
- Durable execution: https://docs.langchain.com/oss/python/langgraph/durable-execution
- LangGraph repository (checkpointer packages under `libs/`): https://github.com/langchain-ai/langgraph
- LangChain Azure integrations (Cosmos DB checkpointer): https://github.com/langchain-ai/langchain-azure
- Azure OpenAI quotas and limits: https://learn.microsoft.com/azure/ai-services/openai/quotas-limits

(If a deep link moved, start at https://docs.langchain.com/oss/python/langgraph/overview.)

---

## 12. Next step

The graph runs scans in parallel. To do that efficiently and safely, learn the async machinery underneath: **[Phase 8 · Skill 3: Async Python](phase8_skill3_async_python.md)**.
