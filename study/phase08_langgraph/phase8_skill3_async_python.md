# Phase 8 · Skill 3: Async Python

| | |
|---|---|
| **Where this is used in CodeGuardian** | Phase 8: parallel scanning of file groups with a concurrency limit (`services/orchestrator/parallel.py`, `services/orchestrator/bounded.py`, which you will build), async LangGraph nodes and `ainvoke`, the hard global timeout around a run. Phase 7/8: FastAPI `async def` vs `def` endpoints. Phase 9: async A2A and HTTP clients (`httpx.AsyncClient`), retries with backoff. Phase 3: MCP clients are async. Phase 13: timeouts and 429 protection for Azure OpenAI |
| **Prerequisites** | Python functions, exceptions and context managers. [FastAPI](../phase07_memory/phase7_skill3_fastapi.md), [LangGraph fundamentals](phase8_skill1_langgraph_fundamentals.md), [LangGraph advanced](phase8_skill2_langgraph_advanced.md) |
| **Estimated study time** | 6–8 hours |

**Learning objectives.** By the end of this guide you can:

1. Explain the event loop, coroutines, `await` and tasks, and why async helps for IO-bound work like LLM and HTTP calls.
2. Run work concurrently with `asyncio.gather` and `asyncio.TaskGroup`, and handle their errors (`ExceptionGroup`, `except*`).
3. Apply timeouts (`asyncio.timeout`, `asyncio.wait_for`) and understand cancellation.
4. Bound concurrency with `asyncio.Semaphore` to protect Azure OpenAI from 429s.
5. Make async HTTP calls with `httpx.AsyncClient`, and add retries with exponential backoff and jitter using `tenacity`.
6. Mix sync and async correctly (`asyncio.to_thread`, `run_in_executor`) in FastAPI and LangGraph.
7. Spot and fix the classic pitfalls: blocking calls in async code and coroutines that were never awaited.
8. Build CodeGuardian's bounded, retrying, time-boxed parallel scanner and test it.

> **Python versions.** Your machine runs Python 3.14, and the containers run Python 3.11. Everything here works on 3.11+: `asyncio.TaskGroup`, `asyncio.timeout`, `ExceptionGroup` and `except*` were all added in 3.11. Avoid APIs newer than 3.11 in project code. Also avoid `asyncio.get_event_loop()` outside a running loop: it is deprecated and behaves differently across versions. Use `asyncio.run()` at the top level and `asyncio.get_running_loop()` inside coroutines.

---

## 1. Why this skill exists

A CodeGuardian scan is mostly **waiting**: for Azure OpenAI to answer (seconds per call), for MCP tools, for other agents over HTTP, for Cosmos DB. If you scan 10 file groups one after another and each takes 20 seconds, the scan takes 200 seconds, and your PR-gate latency target is under 5 minutes in total. During those 200 seconds, the CPU does almost nothing.

Async Python lets one thread **wait on many things at once**. Ten groups at 20 seconds each, run concurrently, take about 20 seconds (if the quota allows). But unbounded concurrency causes its own failure: fire 50 LLM calls at once and Azure OpenAI answers **429 Too Many Requests**. So you need concurrency **with limits, timeouts and retries**. That is what this guide builds.

A mental model: **a chef in a kitchen.**

```
  Synchronous chef (one task at a time):
    put pasta on (10 min wait) ... stares at pot ... then chops salad ... then bakes bread
    total = sum of all waits

  Async chef (one person, the EVENT LOOP):
    put pasta on  -> "await boiling": instead of staring, switch to the next job
    chop salad    -> done
    bread in oven -> "await oven": switch
    pasta ready?  -> the timer rings (the IO completes), come back and drain it
    total ~= the longest single wait, as long as the chef never STOPS (blocks)

  Blocking call inside async code = the chef falls asleep at the stove:
    every other dish waits, the timers ring and nobody answers.

  Semaphore = only 4 burners: the 5th pot waits for a free burner.
```

Async is **concurrency, not parallelism**. There is one thread, and things overlap only while they *wait*. For CPU-heavy work (parsing a huge file, hashing), async does not help. Use threads or processes for that (or keep it small).

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Coroutines and `await`

```python
import asyncio
import time


async def fetch(name: str, delay: float) -> str:  # "async def" defines a coroutine function
    await asyncio.sleep(delay)  # "await" = pause here, let others run
    return f"{name} done"


async def main() -> None:
    t = time.perf_counter()
    a = await fetch("a", 1)  # waits 1 s
    b = await fetch("b", 1)  # then waits another 1 s
    print(a, b, f"{time.perf_counter() - t:.1f}s")


asyncio.run(main())  # creates the event loop, runs main, closes the loop
```

Output:

```
a done b done 2.0s
```

Vocabulary:

- `async def fetch(...)` defines a **coroutine function**. Calling `fetch("a", 1)` does **not** run it. It creates a **coroutine object**, a paused computation.
- `await coro` runs the coroutine until it finishes, **yielding control to the event loop whenever it waits**, and gives you the return value.
- `await` can only be used inside `async def`.
- `asyncio.run(main())` is the entry point: one call per program (or per test).

Awaiting one thing after another is still sequential (2.0 s). To overlap, you need **tasks**.

### 2.2 Running things concurrently: `gather`

```python
async def main() -> None:
    t = time.perf_counter()
    results = await asyncio.gather(fetch("a", 1), fetch("b", 1))
    print(results, f"{time.perf_counter() - t:.1f}s")
```

Output:

```
['a done', 'b done'] 1.0s
```

`gather` wraps each coroutine in a **Task** (scheduled on the event loop right away), waits for all of them, and returns results **in the order you passed them** (not the order they finished).

### 2.3 Tasks

```python
async def main() -> None:
    task = asyncio.create_task(fetch("bg", 1))  # starts running "in the background" now
    print("doing other work")
    await asyncio.sleep(0.5)
    print(await task)  # wait for it and get the result
```

A Task runs concurrently with the code that created it. **Always keep a reference and eventually await it** (or put it in a TaskGroup). The event loop holds only weak references to tasks, so an unreferenced task can be garbage-collected mid-flight, and an exception in a task nobody awaits is only reported as "Task exception was never retrieved".

### 2.4 `TaskGroup`: structured concurrency (3.11+)

```python
async def boom() -> None:
    raise ValueError("boom")


async def main() -> None:
    try:
        async with asyncio.TaskGroup() as tg:
            ok = tg.create_task(fetch("ok", 1))
            tg.create_task(boom())
    except* ValueError as eg:  # "except*" handles an ExceptionGroup (3.11+)
        print("group:", eg.exceptions)
```

Output:

```
group: (ValueError('boom'),)
```

`TaskGroup` guarantees that when the `async with` block exits, **every task in it has finished**. If any task fails, the group **cancels the others** and raises an `ExceptionGroup` with the failures. That is exactly the fail-closed behaviour CodeGuardian wants: if one file group cannot be scanned, the scan is incomplete, so stop the rest and fail.

`gather` versus `TaskGroup`:

| | `asyncio.gather` | `asyncio.TaskGroup` |
|---|---|---|
| On first failure | Raises that exception, but **the other tasks keep running** | Cancels the remaining tasks, raises `ExceptionGroup` |
| Collect errors as values | `return_exceptions=True` → results list contains exception objects | No (wrap each task yourself if needed) |
| Leaks tasks? | Possible | No: all tasks are done when the block exits |
| Use when | You want every result, including partial failures (best effort) | All-or-nothing work (CodeGuardian's scan) |

```python
r = await asyncio.gather(fetch("ok", 0.1), boom(), return_exceptions=True)
print(r)  # ['ok done', ValueError('boom')]
```

### 2.5 Timeouts

```python
async def main() -> None:
    try:
        async with asyncio.timeout(0.5):  # 3.11+: a deadline for the whole block
            await fetch("slow", 2)
    except TimeoutError:
        print("timed out")
```

Output: `timed out`.

- `asyncio.timeout(seconds)` cancels whatever is running inside the block when the deadline passes and raises the built-in `TimeoutError`.
- `await asyncio.wait_for(coro, timeout=s)` does the same for a single awaitable (older API, still fine).
- In Python 3.11+, `asyncio.TimeoutError` is the same class as the built-in `TimeoutError`.

### 2.6 Cancellation, briefly

A timeout works by **cancelling** a task: the event loop raises `asyncio.CancelledError` *at the `await` where the task is currently paused*. Consequences:

- Cancellation can only happen at an `await`. Code that never awaits (a CPU loop, `time.sleep`) cannot be cancelled until it reaches one.
- `CancelledError` derives from `BaseException`, not `Exception`, so `except Exception:` does not swallow it. **Never** catch it and carry on. If you catch it for clean-up, re-raise it.
- Clean up with `try/finally` or `async with`. They run during cancellation.

### 2.7 Semaphores: bounding concurrency

```python
sem = asyncio.Semaphore(3)  # at most 3 holders at a time


async def limited(i: int) -> int:
    async with sem:  # waits here if 3 are already inside
        await asyncio.sleep(0.1)
        return i


async def main() -> None:
    t = time.perf_counter()
    await asyncio.gather(*(limited(i) for i in range(9)))
    print(f"{time.perf_counter() - t:.1f}s")  # 9 jobs, 3 at a time, 0.1 s each -> ~0.3 s
```

Create the semaphore **inside** the running event loop (inside an `async def`, or lazily) when targeting older Python versions. On 3.10+, creating it at import time works because primitives bind to a loop lazily, but one semaphore must not be shared across different event loops (for example across separate `asyncio.run` calls in tests).

### 2.8 Mixing in blocking code: `asyncio.to_thread`

Some libraries are synchronous only (the sync Cosmos SDK, `subprocess.run`, file hashing). Calling them directly inside `async def` **blocks the loop**. Push them to a worker thread:

```python
async def main() -> None:
    t = time.perf_counter()
    await asyncio.gather(asyncio.to_thread(time.sleep, 1), asyncio.to_thread(time.sleep, 1))
    print(f"to_thread {time.perf_counter() - t:.1f}s")  # ~1.0 s: both slept in threads
```

`asyncio.to_thread(func, *args)` (3.9+) is the friendly form of `loop.run_in_executor(None, func, *args)`. Use `run_in_executor` with a `ProcessPoolExecutor` for CPU-heavy work.

### 2.9 The two classic bugs

**Bug 1: blocking inside async.**

```python
async def bad(i):
    time.sleep(1)  # BLOCKS the event loop: nothing else runs
    return i


await asyncio.gather(bad(1), bad(2))  # takes 2 s, not 1 s
```

Fix: `await asyncio.sleep(1)`, an async library (`httpx.AsyncClient` instead of `requests`), or `await asyncio.to_thread(blocking_fn)`.

**Bug 2: forgetting `await`.**

```python
async def main():
    fetch("forgotten", 0)  # creates a coroutine object, never runs it
```

Python prints:

```
RuntimeWarning: coroutine 'fetch' was never awaited
```

Nothing happened, silently. In CodeGuardian this could mean "the check run was never updated". Run your tests with `python -X dev` or `PYTHONASYNCIODEBUG=1` to get these warnings with tracebacks, and turn `RuntimeWarning` into an error in pytest (Level 3).

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Async HTTP with httpx

`httpx` (already in `requirements.txt`) has a sync `Client` and an async `AsyncClient` with the same API:

```python
import httpx


async def get_agent_card(base_url: str) -> dict:
    async with httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(10.0, connect=3.0)) as client:
        r = await client.get("/.well-known/agent-card.json")  # A2A agent card path; check your SDK version
        r.raise_for_status()  # 4xx/5xx -> httpx.HTTPStatusError
        return r.json()
```

Production rules:

- **Reuse one `AsyncClient`** per process (connection pooling, TLS reuse). Create it in the FastAPI lifespan and close it at shutdown (`await client.aclose()`).
- **Always set timeouts.** httpx's default is 5 seconds for each phase. Set them explicitly per dependency: an LLM-backed agent may need 120 s for reading, but connecting should fail in 3 s.
- **Limits:** `httpx.Limits(max_connections=20, max_keepalive_connections=10)` caps sockets.
- `raise_for_status()` turns error codes into exceptions, which your retry logic can inspect (`exc.response.status_code`).

### 3.2 Retries with exponential backoff and jitter (tenacity)

When a call fails transiently (429 throttling, 503, a dropped connection), retrying **immediately** makes things worse: every client retries at the same moment (a "thundering herd"). The standard fix is **exponential backoff with jitter**: wait 1 s, 2 s, 4 s, … with randomness, up to a cap, and a maximum number of attempts.

`tenacity` is the usual library (`pip install tenacity`, then add it to `requirements.txt`):

```python
import httpx
from tenacity import (
    AsyncRetrying,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)


def retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504)
    return isinstance(exc, (httpx.TransportError, TimeoutError))


@retry(
    retry=retry_if_exception(retryable),
    stop=stop_after_attempt(3),
    wait=wait_random_exponential(multiplier=1, max=20),
    reraise=True,
)
async def call_agent(client: httpx.AsyncClient, payload: dict) -> dict:
    r = await client.post("/tasks", json=payload)
    r.raise_for_status()
    return r.json()
```

- The decorator works on `async def` functions too.
- `reraise=True` re-raises the **original** exception after the last attempt (instead of tenacity's `RetryError`), which keeps error handling simple.
- **Only retry what is safe to retry.** Reads and idempotent writes are fine. A non-idempotent POST might execute twice, so give it an idempotency key (for example the `scan_id` plus the group index).
- **Respect `Retry-After`.** Azure OpenAI 429 responses include a `Retry-After` (and `retry-after-ms`) header. A custom `wait` function can read it from `exc.response.headers`. Exercise 5 covers that.
- **Do not stack retry layers.** The `openai` SDK already retries 429s and 5xx (`max_retries`, default 2). If you call the SDK inside a tenacity-wrapped function, attempts multiply. Decide where retries live: CodeGuardian retries at the **agent call** level (scanner group) and sets the SDK's `max_retries` low.

The iterator form (`AsyncRetrying`) is handy when you want the retry loop *inside* a function, combined with a semaphore and a timeout. That is what the Level 4 code uses.

### 3.3 Async in FastAPI

| Endpoint | Runs on | Inside it, use |
|---|---|---|
| `async def` | The event loop | Only `await`-able, non-blocking calls |
| `def` | A worker thread from the anyio pool | Blocking calls are fine |

```python
@app.get("/agents/scanner/card")
async def scanner_card(request: Request) -> dict:
    client: httpx.AsyncClient = request.app.state.http  # created in lifespan
    r = await client.get(f"{settings.scanner_a2a_url}/.well-known/agent-card.json")
    return r.json()
```

Background tasks follow the same rule: `background.add_task(async_fn, ...)` runs it on the loop, and `background.add_task(sync_fn, ...)` runs it in a thread. CodeGuardian's Phase 8 runner is sync (sync Cosmos store, `graph.invoke`), so it runs in a thread. That is fine. If you switch to `graph.ainvoke` and async clients, make the runner `async def`.

### 3.4 Async in LangGraph

- Nodes can be `async def`. Then you must run the graph with `await app.ainvoke(...)` or `async for ... in app.astream(...)`.
- You can mix sync and async nodes when using `ainvoke`. LangGraph runs sync nodes in a thread pool, so they do not block the loop.
- Calling `invoke` (sync) on a graph that has async nodes fails. Use `ainvoke`.
- Async checkpointers: `AsyncSqliteSaver` (`langgraph.checkpoint.sqlite.aio`, needs `aiosqlite`, installed with `langgraph-checkpoint-sqlite`), `AsyncPostgresSaver`, the async `CosmosDBSaver`. Use them with `ainvoke`.
- Parallel `Send` tasks that are async run concurrently on the event loop. `max_concurrency` in the config bounds them **per run**.
- LangGraph's node timeouts and the global `asyncio.timeout` both rely on **cancellation**, so they only interrupt async code at an `await`.

### 3.5 Choosing the concurrency limit

How many groups should run at once? Work it out from the quota:

```
Azure OpenAI deployment quota:     TPM = 150,000 tokens per minute (example)
Tokens per scanned group:          ~12,000 (prompt + files + output)
One group takes:                   ~20 s  -> one "slot" uses 12,000 tokens per 20 s = 36,000 TPM
Safe concurrency ~= 0.8 * TPM / TPM-per-slot = 0.8 * 150,000 / 36,000 ~= 3
```

Also check the **requests-per-minute** limit (RPM), which is derived from TPM for most deployments. Make the limit a setting (for example `SCAN_CONCURRENCY=3`), and lower it if 429s appear in metrics. If several scans run in the same process, they should share **one** semaphore (process-wide) so that the *total* stays under quota. That is why CodeGuardian's `BoundedScanner` owns the semaphore and is created once in the lifespan.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Failure modes of concurrent code

| Failure | Symptom | Defence |
|---|---|---|
| Unbounded fan-out | 429 storms, latency spikes, quota exhaustion | Semaphore + `max_concurrency` + backoff |
| No timeouts | A scan hangs forever, the PR check never completes | Per-call timeouts + a global deadline + a hard outer timeout |
| Retry storms | Outage gets worse, cost spikes | Exponential backoff + jitter + max attempts + one retry layer |
| Partial results treated as complete | Missed vulnerabilities and the gate approves | TaskGroup all-or-nothing → fail closed |
| Blocking call in async code | Everything stalls, health checks time out, containers restart | `to_thread`, async libraries, debug mode in tests |
| Lost tasks | "Task exception was never retrieved", work silently missing | TaskGroup, keep references |
| Swallowed cancellation | Timeouts do not work | Never catch `CancelledError` without re-raising |
| Shared mutable state | Race-y counters (rare with one thread, but `to_thread` work is truly parallel) | Keep mutations on the loop thread, or use locks |

### 4.2 Timeout layering for one scan

```
  outer hard limit:   asyncio.timeout(SCAN_TIMEOUT_SECONDS + 30) around graph.ainvoke   (runner)
  graph deadline:     state["deadline"], checked by routers -> fail node                  (graph.py)
  per group:          asyncio.timeout(per_group_timeout) around one scanner call          (bounded.py)
  per HTTP request:   httpx.Timeout(read=120, connect=3)                                  (A2A client)
```

Each layer is shorter than the one above, so the inner layer normally fires first with the most specific error, and the outer layer only catches surprises. When the outer layer fires, the runner records failure and publishes BLOCK itself, because the graph did not get to run `fail`.

### 4.3 Observability for async code

- **Context propagates.** `contextvars` (like `common/logging.py`'s `scan_id_var`) are copied into each task when it is created, and into `asyncio.to_thread`. So logs from parallel scan groups carry the right `scan_id` automatically. (Note that a plain `ThreadPoolExecutor.submit` does **not** copy context. Prefer `to_thread`.)
- Log retries (tenacity's `before_sleep` hook) with the attempt number and status code. A rising retry rate is an early warning.
- Metrics: in-flight calls (the semaphore occupancy), 429 count, time waiting for the semaphore, per-group duration.
- `PYTHONASYNCIODEBUG=1` or `asyncio.run(main(), debug=True)` logs callbacks that block the loop for more than 100 ms. Use it in development to find hidden blocking calls.

### 4.4 Testing async code

- Use `pytest-asyncio` (already in `requirements-dev.txt`). Mark async tests with `@pytest.mark.asyncio`, or set `asyncio_mode = "auto"` in `pyproject.toml` (the repo currently sets only `asyncio_default_fixture_loop_scope`, so use the marker).
- **Fake time instead of sleeping.** Make delays tiny (`0.01`), and make retry waits injectable so tests do not wait for real backoff. tenacity lets you pass `wait=wait_none()` in tests.
- Test the **limits**: record peak concurrency with a counter in the fake.
- Test **failure semantics**: one failing group raises, a timeout raises `TimeoutError`, a 429 is retried and a 400 is not.
- Turn "never awaited" into a failure:

```toml
[tool.pytest.ini_options]
filterwarnings = ["error::RuntimeWarning"]
```

### 4.5 Cost

Concurrency does not reduce token cost; it reduces wall-clock time. Retries **increase** cost, because a retried LLM call is paid again if the first attempt was processed. Cap attempts (3), never retry 4xx errors other than 429 and 408, and count retries in the per-scan cost metrics (Phase 13).

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** Tested on Python 3.14 (code is 3.11-compatible) with httpx 0.29, tenacity 9.x, pytest-asyncio and LangGraph 1.3. Add `tenacity` to `requirements.txt` and pin it.

There are two ways to run file groups in parallel, and CodeGuardian uses both:

| Approach | Where the fan-out happens | Concurrency bound |
|---|---|---|
| **A. LangGraph `Send`** (the Phase 8 graph) | The graph schedules one `scan` task per group | `max_concurrency` per run + a **process-wide** `BoundedScanner` semaphore |
| **B. Inside one node** (`scan_groups`) | One node runs a `TaskGroup` over groups | The semaphore inside `scan_groups` |

A is the design in section 4.8 of the document (fan-out in the graph, reducer on `candidate_findings`). B is useful inside the scanner agent service itself (Phase 9), where it receives a batch of files and must parallelise its own LLM calls. Both share the same building blocks.

### 5.1 Building block: `scan_groups` (`services/orchestrator/parallel.py`)

```python
"""Bounded-concurrency scanning of file groups (Phase 8, async)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_random_exponential

from common.models import Finding

ScanFn = Callable[[list[str]], Awaitable[list[Finding]]]


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504)
    return isinstance(exc, (httpx.TransportError, TimeoutError))


async def scan_groups(
    groups: list[list[str]],
    scan_one: ScanFn,
    *,
    max_concurrency: int = 4,
    per_group_timeout: float = 120,
    total_timeout: float = 600,
    attempts: int = 3,
) -> list[Finding]:
    """Scan every group, at most `max_concurrency` at a time. Any group failing -> raise (fail closed)."""
    sem = asyncio.Semaphore(max_concurrency)

    async def one(files: list[str]) -> list[Finding]:
        async with sem:  # bound concurrency: protects Azure OpenAI from 429 storms
            async for attempt in AsyncRetrying(
                retry=retry_if_exception(_retryable),
                stop=stop_after_attempt(attempts),
                wait=wait_random_exponential(multiplier=1, max=20),
                reraise=True,
            ):
                with attempt:
                    async with asyncio.timeout(per_group_timeout):
                        return await scan_one(files)
        raise AssertionError("unreachable")

    async with asyncio.timeout(total_timeout):
        async with asyncio.TaskGroup() as tg:  # first failure cancels the others
            tasks = [tg.create_task(one(g), name=f"scan:{g[0]}") for g in groups]
    return [f for t in tasks for f in t.result()]
```

Read it from the inside out:

1. `asyncio.timeout(per_group_timeout)`: one attempt may not hang.
2. `AsyncRetrying(...)`: retry only transient errors (429, 5xx, transport errors, timeouts), with jittered exponential backoff, at most `attempts` times, then re-raise the original error.
3. `async with sem`: at most `max_concurrency` groups are *inside* at once. Note that the semaphore is held during backoff sleeps too, which deliberately slows everything down when the service is throttling.
4. `TaskGroup`: all groups run concurrently up to the bound. The first permanent failure cancels the rest and raises `ExceptionGroup`.
5. `asyncio.timeout(total_timeout)`: the whole fan-out has a deadline.
6. Results are flattened **in group order**, so output is deterministic for the report.

The caller treats `ExceptionGroup` and `TimeoutError` as "scan incomplete", which means fail closed.

### 5.2 Building block: a process-wide `BoundedScanner` (`services/orchestrator/bounded.py`)

For approach A, each `Send` task is a separate node execution, so the semaphore must live **outside** the node, in an object created once (in the FastAPI lifespan) and shared by every run in the process:

```python
"""A process-wide, bounded, retrying async caller for scanner calls (protects Azure OpenAI quota)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_random_exponential

from common.models import Finding
from services.orchestrator.parallel import _retryable


class BoundedScanner:
    def __init__(
        self,
        scan_one: Callable[[str, list[str]], Awaitable[list[Finding]]],
        *,
        max_concurrency: int = 4,
        per_call_timeout: float = 120,
        attempts: int = 3,
    ) -> None:
        self._scan_one = scan_one
        self._sem = asyncio.Semaphore(max_concurrency)
        self._timeout = per_call_timeout
        self._attempts = attempts
        self.in_flight = 0
        self.peak = 0  # exposed for tests and metrics

    async def __call__(self, repo: str, files: list[str]) -> list[Finding]:
        async with self._sem:
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            try:
                async for attempt in AsyncRetrying(
                    retry=retry_if_exception(_retryable),
                    stop=stop_after_attempt(self._attempts),
                    wait=wait_random_exponential(multiplier=1, max=20),
                    reraise=True,
                ):
                    with attempt:
                        async with asyncio.timeout(self._timeout):
                            return await self._scan_one(repo, files)
            finally:
                self.in_flight -= 1
        raise AssertionError("unreachable")
```

`scan_one` is the real call. In Phase 8 that is the scanner agent function (made async). In Phase 9 it is the A2A client call to `scanner-agent` with `httpx.AsyncClient`.

### 5.3 The async `scan` node

In the Phase 8 graph, make `Deps.scan_files` an async callable (the `BoundedScanner` instance) and make the `scan` node async. The node keeps its fail-closed contract: any exception becomes an `errors` entry, and the router sends the run to `fail`:

```python
    async def scan(g: ScanGroup) -> dict[str, Any]:
        if deps.clock() > g["deadline"]:
            return {"errors": [f"time budget exceeded before scanning {len(g['files'])} files"]}
        try:
            return {"candidate_findings": await deps.scan_files(g["repo"], g["files"])}
        except Exception as exc:  # after BoundedScanner's retries: incomplete evidence -> fail closed
            return {"errors": [f"scan failed for group starting {g['files'][0]}: {exc!r}"]}
```

`except Exception` does not catch `CancelledError` (a `BaseException`), so the outer timeout still works. The other nodes can stay sync. LangGraph runs them in threads under `ainvoke`. Update the `Deps` type hint for `scan_files` to `Callable[[str, list[str]], Awaitable[list[Finding]]]`, and update the fakes in `tests/test_graph.py` to `async def`.

### 5.4 The async runner with a hard timeout

```python
# services/orchestrator/runner.py (async variant)
import asyncio


async def run_graph_async(graph, store, run: dict, settings, resume: dict | None = None) -> None:
    token = scan_id_var.set(run["id"])
    try:
        run.update(status="running")
        await asyncio.to_thread(store.save_run, run)  # sync Cosmos store -> thread
        payload = (
            Command(resume=resume)
            if resume is not None
            else {"scan_id": run["id"], "repo": run["repo"], "ref": run["ref"], "mode": run["mode"]}
        )
        config = {**thread_config(run["id"]), "max_concurrency": settings.scan_concurrency}
        async with asyncio.timeout(settings.scan_timeout_seconds + 30):  # last-resort hard stop
            out = await graph.ainvoke(payload, config)
        run.update(
            status=_status(out),
            decision=out.get("decision"),
            report_status=out.get("report_status"),
            errors=out.get("errors", []),
        )
    except TimeoutError:
        run.update(status="failed", decision="BLOCK", errors=["hard time limit exceeded"])
    except Exception as exc:
        log.exception("graph crashed")
        run.update(status="failed", decision="BLOCK", errors=[f"orchestrator error: {exc!r}"])
    finally:
        run["updated_at"] = datetime.now(UTC).isoformat()
        await asyncio.to_thread(store.save_run, run)
        scan_id_var.reset(token)
```

Add `scan_concurrency: int = 3` to `Settings` (and `SCAN_CONCURRENCY=3` to `.env.example`). Use an async checkpointer with `ainvoke` (`AsyncSqliteSaver` locally, the async `CosmosDBSaver` in Azure). Async checkpointers are async context managers, so open them in the FastAPI lifespan:

```python
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=3.0))
    app.state.scanner = BoundedScanner(
        make_scan_one(app.state.http, settings), max_concurrency=settings.scan_concurrency
    )
    async with AsyncSqliteSaver.from_conn_string(".checkpoints/graph.sqlite") as saver:
        app.state.graph = build_graph(make_deps(settings, app.state.store, scanner=app.state.scanner), saver)
        yield
    await app.state.http.aclose()
```

(`make_scan_one` and `make_deps` are your wiring functions. `AsyncSqliteSaver.from_conn_string` is version-sensitive, so check it with `pip show langgraph-checkpoint-sqlite`.)

### 5.5 Tests

`tests/test_parallel.py`:

```python
import asyncio

import httpx
import pytest

from common.models import Finding
from services.orchestrator.parallel import scan_groups


def f(p):
    return Finding(
        id="x",
        category="bug",
        severity="minor",
        title="t",
        file_path=p,
        start_line=1,
        end_line=1,
        evidence="x",
        explanation="e",
        suggested_fix="s",
    )


@pytest.mark.asyncio
async def test_concurrency_is_bounded():
    active = peak = 0

    async def scan_one(files):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return [f(p) for p in files]

    out = await scan_groups([[f"a{i}.py"] for i in range(10)], scan_one, max_concurrency=3)
    assert len(out) == 10 and peak == 3


@pytest.mark.asyncio
async def test_retries_429_then_succeeds():
    calls = 0
    req = httpx.Request("POST", "https://aoai.example/chat")

    async def scan_one(files):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))
        return [f(files[0])]

    out = await scan_groups([["a.py"]], scan_one)
    assert calls == 3 and len(out) == 1


@pytest.mark.asyncio
async def test_one_group_failing_fails_everything():
    async def scan_one(files):
        if files[0] == "bad.py":
            raise ValueError("boom")
        await asyncio.sleep(1)
        return []

    with pytest.raises(ExceptionGroup):
        await scan_groups([["ok.py"], ["bad.py"]], scan_one)


@pytest.mark.asyncio
async def test_total_timeout():
    async def scan_one(files):
        await asyncio.sleep(5)
        return []

    with pytest.raises(TimeoutError):
        await scan_groups([["a.py"]], scan_one, total_timeout=0.05)
```

The retry test really sleeps through backoff (a few seconds). To make it instant, add a `wait` parameter to `scan_groups` (defaulting to `wait_random_exponential(...)`) and pass `wait=wait_none()` in the test. Exercise 2 asks you to do that.

`tests/test_async_graph.py` proves that async `Send` tasks share one bound:

```python
import asyncio
import operator
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from services.orchestrator.bounded import BoundedScanner


class S(TypedDict, total=False):
    groups: list[list[str]]
    found: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]


@pytest.mark.asyncio
async def test_async_send_nodes_share_a_bound():
    async def fake_scan(repo, files):
        await asyncio.sleep(0.02)
        return []

    scanner = BoundedScanner(fake_scan, max_concurrency=2)

    async def scan(g: dict) -> dict:
        try:
            await scanner("acme/shop", g["files"])
            return {"found": g["files"]}
        except Exception as exc:
            return {"errors": [repr(exc)]}

    g = StateGraph(S)
    g.add_node("prepare", lambda s: {"groups": [[f"f{i}.py"] for i in range(8)]})
    g.add_node("scan", scan)
    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", lambda s: [Send("scan", {"files": x}) for x in s["groups"]], ["scan"])
    g.add_edge("scan", END)
    app = g.compile(checkpointer=InMemorySaver())
    async with asyncio.timeout(5):
        out = await app.ainvoke({}, {"configurable": {"thread_id": "a1"}})
    assert len(out["found"]) == 8 and scanner.peak == 2
```

Expected: `pytest -q tests/test_parallel.py tests/test_async_graph.py` prints `5 passed` (the retry test takes a few seconds until you inject the wait).

### 5.6 How this meets the project requirements

| Requirement | Mechanism |
|---|---|
| "Fan-out the scan node over file groups and merge results (reducer)" | `Send` per group + `operator.add` on `candidate_findings` |
| PLAN risk: "AOAI 429 or quota limits → reduce fan-out parallelism, retry with backoff" | `BoundedScanner` semaphore (`SCAN_CONCURRENCY`) + tenacity on 429/5xx |
| "Global timeout; fail closed" | Graph deadline + per-call timeout + outer `asyncio.timeout` → BLOCK |
| "A stopped agent leads to retry, then fail closed" (Phase 9 checkpoint) | Transport errors are retried 3 times, then the exception becomes `errors`, which routes to `fail` |
| PR gate latency < 5 min | Concurrency turns N × group time into about N / concurrency × group time |

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Sequential versus concurrent
**Goal:** feel the difference.
Write `async def fake_llm(i)` that sleeps a random 0.5–1.5 s. Run 10 calls sequentially, then with `gather`, then with a `Semaphore(3)`. Print the timings.
**You're done when** you can predict each timing before running it (about the sum, about the max, and about the ceiling of 10/3 × the average).

<details><summary>Solution sketch</summary>

Sequential ≈ 10 s. `gather` ≈ the slowest call (~1.5 s). Semaphore(3) ≈ 4 waves × ~1 s ≈ 3.5–4.5 s. Use `random.seed(0)` for reproducible numbers.
</details>

### Exercise 2: Injectable backoff
**Goal:** fast, deterministic retry tests.
Add a `wait` parameter to `scan_groups` and `BoundedScanner`, defaulting to `wait_random_exponential(multiplier=1, max=20)`. In tests, pass `tenacity.wait_none()`.
**You're done when** the 429 test runs in under 0.1 s and still asserts 3 calls.

<details><summary>Hint</summary>

`wait` objects are plain values, so pass them straight to `AsyncRetrying(wait=wait)`. Do the same for `stop` if you want to test "gives up after N".
</details>

### Exercise 3: Find the blocking call
**Goal:** debug a stalled loop.
Write an async "scanner" that accidentally calls `time.sleep(0.5)` and `requests.get(...)` (or `hashlib` over a 200 MB bytes object). Run 4 of them with `gather` under `asyncio.run(main(), debug=True)`.
**You're done when** you have seen the "Executing … took … seconds" debug warning, fixed each call (`asyncio.sleep`, `httpx.AsyncClient`, `asyncio.to_thread`), and the total time dropped.

<details><summary>Notes</summary>

Debug mode reports callbacks slower than 100 ms (`loop.slow_callback_duration`). CPU-bound hashing still uses the GIL in threads, so for heavy CPU work use a `ProcessPoolExecutor` via `loop.run_in_executor`. For CodeGuardian's small files, `to_thread` is enough.
</details>

### Exercise 4: Cancellation hygiene
**Goal:** see why you must not swallow `CancelledError`.
Write a coroutine with `try: await asyncio.sleep(10) except BaseException: return "swallowed"`. Wrap it in `asyncio.timeout(0.1)`. What happens? Fix it.
**You're done when** you can explain the output and your fixed version raises `TimeoutError`.

<details><summary>Answer</summary>

Swallowing the cancellation makes the coroutine return normally, so the timeout machinery cannot do its job. `asyncio.timeout` may then let the value through, depending on the Python version. Either way, the task did not stop the way the caller intended. Catch `Exception` (which does not include `CancelledError`), or re-raise in `except asyncio.CancelledError: cleanup(); raise`.
</details>

### Exercise 5: Respect `Retry-After`
**Goal:** be a polite client of Azure OpenAI.
Write a custom tenacity wait: if the exception is an `httpx.HTTPStatusError` with a `retry-after-ms` or `Retry-After` header, wait that long (capped at 30 s), otherwise fall back to jittered exponential backoff.
**You're done when** a test with a fake 429 response carrying `Retry-After: 2` sees a computed wait of 2 s (assert on the wait function's return value; do not actually sleep).

<details><summary>Solution sketch</summary>

```python
from tenacity import wait_random_exponential

_fallback = wait_random_exponential(multiplier=1, max=20)


def wait_retry_after(retry_state) -> float:
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    if isinstance(exc, httpx.HTTPStatusError):
        h = exc.response.headers
        if "retry-after-ms" in h:
            return min(float(h["retry-after-ms"]) / 1000, 30.0)
        if h.get("retry-after", "").isdigit():
            return min(float(h["retry-after"]), 30.0)
    return _fallback(retry_state)
```
</details>

### Exercise 6: `gather` versus `TaskGroup` semantics
**Goal:** choose the right tool.
Implement `best_effort_scan(groups)` with `gather(return_exceptions=True)` that returns findings plus a list of failed groups, and compare it with `scan_groups`. Write down when each is appropriate in CodeGuardian.
**You're done when** both are tested and your note says which one the PR gate must use, and why.

<details><summary>Answer</summary>

The PR gate must use all-or-nothing (`TaskGroup`): a missing group means missing evidence, which must block. Best effort is acceptable for *non-gating* work, such as building optional report sections ("code quality metrics unavailable for 2 files") or a full-repo scan report that clearly lists skipped files in "Scope and method". Never approve a PR on best-effort results.
</details>

### Exercise 7 (project): Async scan in the graph
**Goal:** convert the Phase 8 graph's `scan` node to async with a shared `BoundedScanner`, switch the runner to `ainvoke` with `AsyncSqliteSaver`, and add `SCAN_CONCURRENCY` to settings.
**You're done when** all graph tests pass (updated to async fakes), the concurrency test shows the bound, a scanner that times out leads to BLOCK, and `ruff check .` is clean.

<details><summary>Checklist</summary>

`tenacity` is pinned in `requirements.txt`. One `httpx.AsyncClient` and one `BoundedScanner` are created in the lifespan and closed at shutdown. `max_concurrency` is in the run config. No blocking calls in `async def` (the sync store is wrapped in `to_thread`). `filterwarnings = ["error::RuntimeWarning"]` is added to pytest config and the suite still passes.
</details>

### Exercise 8 (stretch): One global budget across replicas
**Goal:** think beyond one process.
Your semaphore limits concurrency per process, but Container Apps may run 5 replicas. Design (no code required) how to keep the **total** Azure OpenAI usage under quota.
**You're done when** you have compared at least two options with their trade-offs.

<details><summary>Discussion</summary>

Options: (1) Divide the budget: per-replica limit = total / max replicas (simple, wastes capacity when few replicas run). (2) A distributed rate limiter, such as a token bucket in Redis (accurate, adds a dependency). (3) Azure API Management in front of Azure OpenAI with token-limit policies, plus multiple backends or deployments for load balancing (central control, extra cost). (4) A queue with a fixed pool of workers (natural back-pressure). For the capstone, (1) plus backoff is enough. Mention (3) in the design note as the production path.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `RuntimeWarning: coroutine '...' was never awaited` | Called an async function without `await` | Add `await`. Enable `-X dev` and treat `RuntimeWarning` as an error in tests. |
| Concurrent code is as slow as sequential | A blocking call inside `async def` (`time.sleep`, `requests`, sync SDK) | Use async libraries or `await asyncio.to_thread(...)` |
| `RuntimeError: asyncio.run() cannot be called from a running event loop` | Calling `asyncio.run` inside async code (FastAPI, Jupyter) | Just `await` the coroutine. In Jupyter, use top-level `await`. |
| `SyntaxError: 'await' outside async function` | `await` in a plain `def` | Make the function `async def`, or run it with `asyncio.run` at the top level |
| `TypeError: object list can't be used in 'await' expression` | Awaited a non-awaitable (for example the result of a sync function) | Only await coroutines, tasks and futures |
| Timeout never fires | The code inside does not `await` (blocking), or `CancelledError` is swallowed | Remove blocking calls. Re-raise `CancelledError`. |
| 429 errors keep coming even with retries | Concurrency too high, retries synchronised, retry layers stacked | Lower `SCAN_CONCURRENCY`, add jitter, honour `Retry-After`, keep one retry layer (set the `openai` SDK `max_retries` low) |
| `ExceptionGroup` not caught by `except ValueError` | TaskGroup wraps errors in a group | Use `except* ValueError`, or catch `ExceptionGroup` and inspect `.exceptions` |
| Tests hang | A fake awaits forever, or a missing timeout | Wrap test bodies in `asyncio.timeout(5)` |
| `Task was destroyed but it is pending!` | Created a task and dropped the reference, or the loop closed early | Use TaskGroup, or keep and await tasks |
| `Unclosed client session` / `Unclosed connector` warnings | `AsyncClient` or Cosmos async client not closed | `async with`, or close in lifespan shutdown |
| `ImportError: ... aiosqlite` | `AsyncSqliteSaver` needs `aiosqlite` | `pip install langgraph-checkpoint-sqlite` (it brings aiosqlite), or install `aiosqlite` |
| Sync graph call fails with async nodes | Used `invoke` on a graph with async nodes | Use `await graph.ainvoke(...)` |

---

## 8. Self-check quiz

1. What does calling an `async def` function return?
2. What is the event loop, and when does it switch between coroutines?
3. Why is async helpful for CodeGuardian's scans but not for CPU-heavy hashing?
4. How does `TaskGroup` behave when one task fails, compared with `gather`?
5. What does `gather(..., return_exceptions=True)` change?
6. How do `asyncio.timeout` and cancellation work, and where can cancellation take effect?
7. Why must you not swallow `CancelledError`?
8. What does a semaphore do, and why must CodeGuardian's be process-wide?
9. Which HTTP errors should be retried, and which should not?
10. What are exponential backoff and jitter, and why both?
11. When do you use `asyncio.to_thread`?
12. Which FastAPI endpoint type should call the sync Cosmos SDK?
13. How do you run a LangGraph graph that has async nodes?
14. Why are retries a cost concern?
15. How do `contextvars` such as `scan_id_var` behave across tasks?

<details><summary>Answers</summary>

1. A coroutine object. Nothing runs until it is awaited or scheduled as a task.
2. A scheduler running in one thread. It switches whenever the running coroutine awaits something that is not ready yet.
3. Scans mostly wait on network IO, which async overlaps. Hashing uses the CPU continuously, and async cannot overlap CPU work on one thread.
4. TaskGroup cancels the remaining tasks and raises an `ExceptionGroup`. `gather` raises the first exception and leaves the other tasks running.
5. Exceptions are returned as values in the result list instead of raised.
6. When the deadline passes, the running task is cancelled: `CancelledError` is raised at its current `await`, and `asyncio.timeout` converts it to `TimeoutError`. It can only take effect at an `await`.
7. The task would keep running and timeouts and shutdowns would not work. Clean up, then re-raise.
8. It limits how many holders run a section at once. Process-wide, so that all concurrent scans in the process share the Azure OpenAI budget.
9. Retry 429, 408, 5xx, connection and transport errors, and timeouts. Do not retry other 4xx (400, 401, 403, 404, 422): they will fail again.
10. Waits that grow exponentially between attempts (less pressure on a struggling service), plus randomness so clients do not retry in lockstep.
11. To call blocking (sync) code from async code without blocking the event loop.
12. A plain `def` endpoint (FastAPI runs it in a thread), or wrap the call with `to_thread`.
13. `await graph.ainvoke(...)` or `async for ... in graph.astream(...)`, ideally with an async checkpointer.
14. A retried LLM call that was processed is billed again. Cap attempts and only retry transient errors.
15. Each task gets a copy of the context at creation (also `to_thread`), so the `scan_id` set before the fan-out appears in every group's logs.
</details>

---

## 9. Interview / design-review questions

**Q1. "Why not just use threads for parallel scanning?"**
<details><summary>Model answer</summary>

Threads would work for IO-bound calls, and CodeGuardian already uses a thread pool for sync FastAPI endpoints. Async scales to many concurrent waits with less memory and no thread-safety hazards in our own code. It gives structured concurrency (TaskGroup cancels siblings on failure) and first-class timeouts through cancellation, which threads lack: you cannot cancel a blocked thread. The ecosystem we use (httpx, MCP clients, the A2A SDK, async LangGraph, the Cosmos aio client) is async-native. Where a library is sync-only, `to_thread` bridges it.
</details>

**Q2. "Your scan sometimes takes 9 minutes even though the timeout is 10 and each group has a 2-minute timeout. Explain and fix."**
<details><summary>Model answer</summary>

Per-group timeouts multiply by retries and by waves of the semaphore: with 3 attempts × 2 minutes, plus backoff, one group can legitimately take over 6 minutes, and groups queued behind the semaphore start late. Fix with a shared deadline: compute the remaining time from the global deadline and use `min(per_call_timeout, remaining)` for each attempt. Stop retrying when the remaining time is less than a minimum attempt. Keep the outer `asyncio.timeout` as the hard stop. Also size concurrency and group count so the expected time fits well inside the budget, and fail closed rather than let one slow group consume the gate's latency target.
</details>

**Q3. "Where do retries belong: the openai SDK, tenacity around the agent call, or LangGraph's RetryPolicy?"**
<details><summary>Model answer</summary>

Exactly one layer per failure type, close to where you understand the failure. For Azure OpenAI 429s, the SDK's built-in retry respects `Retry-After` and is fine for single calls. But when the scanner makes many calls, I prefer one explicit layer at the agent-call level (tenacity with a semaphore and a deadline-aware timeout), with the SDK's `max_retries` reduced to 0 or 1, so the attempt count is predictable and observable. I would avoid LangGraph RetryPolicy on the same node, because nesting multiplies attempts (3 × 3 × 3) and cost. Document the choice.
</details>

**Q4. "A colleague put `requests.post(...)` inside an `async def` A2A client. What's the impact in production?"**
<details><summary>Model answer</summary>

Every call blocks the event loop for its whole duration. In the orchestrator, all concurrent scans, the health endpoint and webhook handling freeze while one request waits. Container Apps health probes time out, replicas restart, and scans die mid-run (they fail closed, but latency and reliability collapse). Timeouts based on cancellation cannot interrupt it either. Fix: `httpx.AsyncClient` (or `to_thread` as a stopgap). Prevent: a lint rule (`ASYNC` rules in ruff, such as ASYNC210 for blocking HTTP in async functions), plus asyncio debug mode in tests.
</details>

**Q5. "How would you prove in tests that the PR gate never approves when a scan group fails?"**
<details><summary>Model answer</summary>

Graph-level tests with fake async scanners: one raising a permanent error, one timing out, one returning 429 until retries are exhausted. Each must end with `decision == "BLOCK"`, `report_status == "failed"`, and an error message naming the group, and `build_report` must never be called. A `scan_groups` unit test asserts that `ExceptionGroup` and `TimeoutError` propagate. A property-style test over random failure patterns asserts "any failure implies BLOCK". And the Phase 9 checkpoint test: stop the scanner container and confirm retry, then fail closed.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Event loop** | Single-threaded scheduler running coroutines and IO callbacks |
| **Coroutine** | Object produced by calling an `async def` function; runs when awaited |
| **await** | Suspend until the awaitable completes, letting the loop run others |
| **Task** | A coroutine scheduled to run concurrently on the loop |
| **gather** | Run awaitables concurrently and collect their results in order |
| **TaskGroup** | Structured concurrency: all tasks finish, or the rest are cancelled on failure (3.11+) |
| **ExceptionGroup / except\*** | Container for multiple exceptions, and syntax to handle them (3.11+) |
| **Cancellation** | Raising `CancelledError` inside a task at its current `await` |
| **asyncio.timeout** | Context manager imposing a deadline via cancellation (3.11+) |
| **Semaphore** | Counter limiting concurrent holders |
| **Backoff / jitter** | Growing waits between retries / randomness to avoid synchronised retries |
| **Idempotent** | Safe to repeat with the same effect |
| **to_thread / run_in_executor** | Run blocking functions in a thread (or process) pool |
| **Blocking call** | A call that holds the thread without yielding to the loop |
| **429** | HTTP Too Many Requests: rate or quota exceeded |
| **Back-pressure** | Slowing producers when consumers or quotas are saturated |

---

## 11. Further reading (official documentation)

- asyncio overview: https://docs.python.org/3/library/asyncio.html
- Coroutines and tasks (gather, TaskGroup, timeout, to_thread): https://docs.python.org/3/library/asyncio-task.html
- Synchronization primitives (Semaphore, Lock): https://docs.python.org/3/library/asyncio-sync.html
- Developing with asyncio (debug mode, common mistakes): https://docs.python.org/3/library/asyncio-dev.html
- Exception groups and `except*`: https://docs.python.org/3/tutorial/errors.html#raising-and-handling-multiple-unrelated-exceptions
- HTTPX async support: https://www.python-httpx.org/async/
- HTTPX timeouts: https://www.python-httpx.org/advanced/timeouts/
- Tenacity: https://tenacity.readthedocs.io/
- pytest-asyncio: https://pytest-asyncio.readthedocs.io/
- FastAPI concurrency and async/await: https://fastapi.tiangolo.com/async/
- LangGraph overview (async invoke and stream): https://docs.langchain.com/oss/python/langgraph/overview
- Azure OpenAI quotas and limits: https://learn.microsoft.com/azure/ai-services/openai/quotas-limits

---

## 12. Next step

Phase 8 is done when its checkpoint passes. Next, split the agents into separate services: **[Phase 9 · Skill 1: Docker and Docker Compose](../phase09_a2a_services/phase9_skill1_docker_and_compose.md)**.
