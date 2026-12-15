# Phase 8 · Skill 1: LangGraph Fundamentals

| | |
|---|---|
| **Where this is used in CodeGuardian** | Phase 8: `services/orchestrator/graph.py` (`ScanState`, the nodes `prepare_repo, scan, validate_findings, build_report, validate_report, decide_pr, publish, human_review, fail`, and `route_after_report_check`), `tests/test_graph.py` (you will build these). Phase 9: nodes call agents over A2A. Phase 10: the PR-mode run. Phase 11: compared with the Microsoft Agent Framework |
| **Prerequisites** | [LangChain](../phase05_scanner_agent/phase5_skill2_langchain.md), [Agent design and planning loops](../phase05_scanner_agent/phase5_skill3_agent_design_and_planning_loops.md), [Report validation and guardrails](../phase06_validation_agents/phase6_skill3_report_validation_and_guardrails.md), [Agent memory design](../phase07_memory/phase7_skill1_agent_memory_design.md), [FastAPI](../phase07_memory/phase7_skill3_fastapi.md) |
| **Estimated study time** | 6–8 hours |

**Learning objectives.** By the end of this guide you can:

1. Explain why a workflow with loops, branches and failure paths is better modelled as a graph than as a chain.
2. Build a `StateGraph` with a typed state (TypedDict or Pydantic), nodes that return **partial updates**, normal edges, `START` and `END`.
3. Route with **conditional edges** and router functions, including loops with a retry limit.
4. Merge parallel updates with **reducers** (`Annotated[list, operator.add]`).
5. Compile, `invoke` and `stream` a graph, and draw it as a Mermaid diagram.
6. Test nodes and routers in isolation, and test whole graphs with fake dependencies.
7. Build CodeGuardian's `ScanState` and main pipeline from section 4.8 of the project document, including the "broken report loops once, then fails closed" test.

> **Version note.** Code in this guide was run with `langgraph` 1.3 (and `langgraph-checkpoint` 4.x). The core API used here (`StateGraph`, `add_node`, `add_edge`, `add_conditional_edges`, `START`, `END`, `compile`, `invoke`, `stream`) has been stable since 0.2, but LangGraph moves fast. Run `pip show langgraph` and check the [official docs](https://docs.langchain.com/oss/python/langgraph/overview) when something does not match. Pin the version in `requirements.txt` once it works.

---

## 1. Why this skill exists

By Phase 7 you have the parts: a scanner, a code validator, a report generator, a report validator, a gate policy and memory. Now you must **orchestrate** them. Here is the specification (section 4.8 of the project document), restated:

- Run `prepare_repo → scan → validate_findings → build_report → validate_report`.
- After `validate_report`: if the report is approved, go to `publish` (full scan) or `decide_pr` (PR mode). If it has defects and fewer than 2 attempts were used, go **back** to `build_report`. Otherwise go to `fail`.
- After `decide_pr`: a block may go to `human_review`.
- Fan the scan out over file groups and merge the results.
- Persist state so runs can pause for a human and resume.

Try writing that as a plain function:

```python
def run(repo):
    files = prepare(repo)
    cands = scan(files)
    findings = validate(cands)
    for attempt in range(2):
        report = build(findings)
        if check(report):
            break
    else:
        return fail()
    ...
```

It works for the happy path. Then reality arrives: *pause for a human for two days and resume after a restart*, *scan 10 groups in parallel and merge*, *stream progress to the API*, *show exactly where a run is*, *time-box everything*, *test each step alone*. A hand-written function turns into a tangle of flags and `try` blocks.

A **chain** (Phase 5's LangChain `prompt | llm | parser`) is a straight pipe: A then B then C. It cannot loop back or branch on results. LangGraph adds what chains lack:

| Need | Chain | LangGraph |
|---|---|---|
| Branch on a result | Awkward | Conditional edges |
| Loop (retry the report) | No | Edges back to earlier nodes, with a limit |
| Parallel fan-out and merge | Limited | Multiple edges or `Send`, plus reducers |
| Pause and resume (human-in-the-loop) | No | Checkpointer + interrupts |
| Inspect the current step | No | `get_state()` shows values and the next node |
| Stream progress | Tokens only | Node-by-node updates |

A mental model: **a board game.**

```
   The STATE is the game board: one shared dictionary every player can see.
   A NODE is a player's turn: it looks at the board and says "change these squares".
   An EDGE says whose turn is next. A CONDITIONAL EDGE is a dice roll
   decided by a rule (a router function) that looks at the board.
   A REDUCER is the house rule for when two players change the same square
   in the same turn ("add both cards to the pile" instead of "last one wins").
   The CHECKPOINTER photographs the board after every turn, so you can stop
   the game and continue tomorrow.

          START
            |
       prepare_repo
            |
          scan
            |
     validate_findings
            |
       build_report  <-------------------+
            |                            |  defects and retry_count < 2
      validate_report ------------------>+
        |      |      \
        |      |       \ defects and retry_count >= 2
        |      |        v
        |      |       fail --> END      (BLOCK: fail closed)
        |      v
        |   decide_pr (PR mode)
        |      |
        v      v
         publish --> END
```

---

## 2. Level 1 · Foundations (beginner)

Install LangGraph into your venv (it is already in `requirements.txt`):

```powershell
pip install -r requirements.txt
pip show langgraph | Select-String "Version"
```

### 2.1 Your first graph

`scratch/lg_hello.py`:

```python
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict):
    text: str
    steps: Annotated[list[str], operator.add]  # reducer: lists are concatenated


def shout(s: State) -> dict:
    return {"text": s["text"].upper(), "steps": ["shout"]}


def exclaim(s: State) -> dict:
    return {"text": s["text"] + "!", "steps": ["exclaim"]}


g = StateGraph(State)
g.add_node("shout", shout)
g.add_node("exclaim", exclaim)
g.add_edge(START, "shout")
g.add_edge("shout", "exclaim")
g.add_edge("exclaim", END)
app = g.compile()

print(app.invoke({"text": "hello", "steps": []}))
```

Output:

```
{'text': 'HELLO!', 'steps': ['shout', 'exclaim']}
```

Read it slowly, because every later concept is here:

1. **`State`** declares the keys of the shared state and their types.
2. **Nodes are plain functions** taking the current state and returning a **partial update**, a dict with only the keys they change. `shout` did not return `steps: ['shout', ...old]`; it returned just `["shout"]`.
3. **How updates are applied** depends on the key. `text` has no reducer, so the new value **replaces** the old one. `steps` has the reducer `operator.add`, so the new list is **added to** the old one (`[] + ["shout"]`, then `["shout"] + ["exclaim"]`).
4. **Edges** define order. `START` and `END` are special node names for the entry and the exit.
5. **`compile()`** checks the structure (for example, that every node is reachable and edges point to real nodes) and returns a runnable app.
6. **`invoke(input)`** runs to the end and returns the final state.

### 2.2 Streaming: watch it run

```python
for chunk in app.stream({"text": "hello", "steps": []}, stream_mode="updates"):
    print(chunk)
```

Output:

```
{'shout': {'text': 'HELLO', 'steps': ['shout']}}
{'exclaim': {'text': 'HELLO!', 'steps': ['exclaim']}}
```

`stream_mode="updates"` yields `{node_name: the update it returned}` after each step. `stream_mode="values"` yields the **full state** after each step. You will use streaming to report scan progress.

### 2.3 Conditional edges

A **router function** reads the state and returns the name of the next node:

```python
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    severity: str
    decision: str


def classify(s: S) -> dict:
    return {}  # a node may change nothing


def block(s: S) -> dict:
    return {"decision": "BLOCK"}


def approve(s: S) -> dict:
    return {"decision": "APPROVE"}


def route(s: S) -> Literal["block", "approve"]:
    return "block" if s["severity"] in ("critical", "major") else "approve"


g = StateGraph(S)
for name, fn in [("classify", classify), ("block", block), ("approve", approve)]:
    g.add_node(name, fn)
g.add_edge(START, "classify")
g.add_conditional_edges("classify", route)
g.add_edge("block", END)
g.add_edge("approve", END)
app = g.compile()

print(app.invoke({"severity": "major"}))
print(app.invoke({"severity": "minor"}))
```

Output:

```
{'severity': 'major', 'decision': 'BLOCK'}
{'severity': 'minor', 'decision': 'APPROVE'}
```

Three ways to tell LangGraph which nodes a router can return (it needs to know for validation and drawing):

```python
g.add_conditional_edges("classify", route)  # from Literal[...] return type
g.add_conditional_edges("classify", route, ["block", "approve"])  # explicit list
g.add_conditional_edges("classify", route, {"block": "block", "approve": "approve"})  # mapping: label -> node
```

The mapping form lets a router return labels that differ from node names (`{"bad": "block"}`). The project document's sketch uses the mapping form.

**Routers must be pure.** They only read state and return a name. No LLM calls, no writes, no side effects. Then routing is deterministic and trivially testable, which matches CodeGuardian's rule that *decisions are code*.

### 2.4 Loops

An edge can point back to an earlier node. That is how the report-rebuild loop works:

```python
def route_after_check(s) -> Literal["build", "done", "fail"]:
    if s["ok"]:
        return "done"
    return "build" if s["attempts"] < 2 else "fail"
```

**Every loop needs a counter in the state and an exit condition.** As an extra safety net, LangGraph stops any run after a **recursion limit** of super-steps (the default is 25 in recent versions; set it per run with `config={"recursion_limit": 50}`) and raises `GraphRecursionError`. Never rely on that limit as your normal exit. It is a guard against bugs.

### 2.5 Parallel nodes and why reducers exist

If two edges leave the same node, both targets run **in the same super-step**, in parallel:

```python
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    findings: Annotated[list[str], operator.add]
    last: str


g = StateGraph(S)
g.add_node("bandit", lambda s: {"findings": ["B608 app/db.py"]})
g.add_node("semgrep", lambda s: {"findings": ["sqli app/db.py", "xss app/web.py"]})
g.add_node("merge", lambda s: {"last": f"{len(s['findings'])} findings"})
g.add_edge(START, "bandit")
g.add_edge(START, "semgrep")
g.add_edge(["bandit", "semgrep"], "merge")  # wait for BOTH before merge
g.add_edge("merge", END)
print(g.compile().invoke({}))
```

Output:

```
{'findings': ['B608 app/db.py', 'sqli app/db.py', 'xss app/web.py'], 'last': '3 findings'}
```

Now remove the reducer and let two parallel nodes write the same plain key:

```python
class Bad(TypedDict, total=False):
    last: str


# nodes "a" and "b" both return {"last": ...} in the same step
```

You get:

```
InvalidUpdateError: At key 'last': Can receive only one value per step. Use an Annotated key to handle multiple values.
```

That error is LangGraph protecting you from a race. Without a reducer, it cannot know which value should win. **Rule: any key written by parallel branches needs a reducer.** In CodeGuardian, `candidate_findings` (written by parallel scan groups) and `errors` (written by anyone) have `operator.add`.

### 2.6 Drawing the graph

```python
print(app.get_graph().draw_mermaid())
```

prints Mermaid text you can paste into any Mermaid viewer (VS Code Markdown preview with a Mermaid extension, GitHub Markdown in a ```` ```mermaid ```` block, or mermaid.live). Solid arrows are normal edges and dotted arrows are conditional edges. `draw_ascii()` needs the extra package `grandalf`, and `draw_mermaid_png()` calls a web rendering service by default, so prefer the text form for offline work. Draw your graph after every structural change. Most routing bugs are visible in the picture.

### 2.7 Testing a node is testing a function

Because nodes are plain functions, test them directly:

```python
def test_shout():
    assert shout({"text": "hi", "steps": []}) == {"text": "HI", "steps": ["shout"]}


def test_route():
    assert route({"severity": "critical"}) == "block"
    assert route({"severity": "info"}) == "approve"
```

No graph, no LLM, no Azure. This is the main reason to keep nodes small and routers pure.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 State schemas: TypedDict versus Pydantic

| | `TypedDict` | Pydantic `BaseModel` |
|---|---|---|
| Node receives | a `dict` (`s["repo"]`) | a model instance (`s.repo`) |
| Input validation | none at runtime | **input to `invoke` is validated** |
| Node output validation | none | **not validated** (a node returning `{"retry_count": -5}` is accepted even with `Field(ge=0)`) |
| Defaults | no (`total=False` makes keys optional) | yes (`= 0`) |
| Speed and simplicity | simplest | a little overhead |

The node-output point surprises people. Try it:

```python
from pydantic import BaseModel, Field


class S(BaseModel):
    repo: str
    retry_count: int = Field(default=0, ge=0)


# a node returning {"retry_count": -5} -> final state contains retry_count=-5, no error
```

Invoking with `{"retry_count": 1}` (no `repo`) raises a `ValidationError`, but node updates are applied without validation (checked with LangGraph 1.3). CodeGuardian uses a **`TypedDict` state whose values are Pydantic objects** (`list[Finding]`). Each `Finding` was validated when it was created, so you get validation where it matters, with simple dict access in nodes. The project document allows either form ("a TypedDict or Pydantic model").

With `TypedDict, total=False`, every key is optional, so nodes use `s.get("retry_count", 0)` for keys that may not be set yet. Set required inputs (`scan_id`, `repo`, `mode`) in `invoke` and access them with `s["repo"]`, so a missing one fails loudly.

### 3.2 How updates are merged, precisely

After a super-step, LangGraph collects every update returned by the nodes that ran, then applies them key by key:

- **No reducer:** the new value replaces the old one. If two updates in the same step set the key, you get `InvalidUpdateError`.
- **Reducer `f`:** `new_state[key] = f(old_value, update_value)`, applied once per update.

Common reducers:

```python
import operator
from typing import Annotated

findings: Annotated[list[Finding], operator.add]  # concatenate lists
errors: Annotated[list[str], operator.add]
counts: Annotated[dict[str, int], lambda a, b: {**a, **b}]  # merge dicts (b wins per key)
best: Annotated[float, max]  # keep the maximum
```

A custom reducer is any function `(current, update) -> new`. Example: deduplicate findings by fingerprint while merging:

```python
def merge_unique(current: list[Finding], new: list[Finding]) -> list[Finding]:
    seen = {f.fingerprint for f in current}
    return current + [f for f in new if f.fingerprint not in seen]
```

**Gotcha:** with `operator.add`, a node that returns the *whole* list (`{"findings": s["findings"] + [x]}`) doubles the data. With a reducer, return only the **new** items.

**Gotcha 2:** the initial value for a reducer key is the type's empty value if you do not provide one. Passing `{"steps": []}` in the input is explicit and clear.

### 3.3 Node return values and side effects

A node may:

- return a dict of updates (the normal case);
- return `{}` or `None` to change nothing;
- perform side effects, such as calling an agent, writing to Cosmos, or posting to GitHub.

Side effects are where production bugs live, because a node may be **re-run** (after a crash before its checkpoint was saved, under a retry policy, or after an interrupt resume; see the next guide). Make side-effecting nodes **idempotent**: posting the same check run twice should update it, not create a duplicate. Keep side effects at the edges of the graph: `publish`, `fail`, and the calls inside `scan` or `validate_findings`.

### 3.4 Dependency injection for nodes

Nodes need the scanner, the validator and so on. Three approaches:

| Approach | Example | Trade-off |
|---|---|---|
| Module-level globals | `scanner = ScannerAgent()` at import | Hard to test, hidden coupling |
| Closures from a factory | `def build_graph(deps): def scan(s): deps.scan_files(...)` | Simple, explicit, easy to fake. **CodeGuardian uses this.** |
| LangGraph runtime context | `StateGraph(State, context_schema=Ctx)`, nodes receive `runtime: Runtime[Ctx]` | Built-in, but the API has changed between versions (`config["configurable"]` earlier, `context_schema` in newer versions). Check your version. |

The factory approach means Phase 8 can use local functions, Phase 9 can pass A2A clients, and tests can pass fakes, all without changing the graph.

### 3.5 `invoke`, `stream`, config and `get_state`

```python
config = {"recursion_limit": 50}  # plus {"configurable": {"thread_id": ...}} once you add a checkpointer
final = app.invoke(initial_state, config)

for update in app.stream(initial_state, config, stream_mode="updates"):
    node, delta = next(iter(update.items()))
    print("finished", node, "changed", list(delta or {}))
```

Async equivalents are `await app.ainvoke(...)` and `async for ... in app.astream(...)` (see [Async Python](phase8_skill3_async_python.md)). `get_state(config)` and the checkpointer come in the [next guide](phase8_skill2_langgraph_advanced.md).

### 3.6 Edge cases worth knowing

- **A node with no outgoing edge** makes the run stop after it, silently, if it is not connected to `END`. `compile()` catches nodes that cannot be reached, but always draw the graph.
- **Multiple outgoing normal edges** mean parallel execution, not "pick one". Use a conditional edge to pick one.
- **Waiting for several branches:** `add_edge(["a", "b"], "c")` makes `c` wait for both. Two separate edges `a → c` and `b → c` would let `c` run when *either* finishes. If both finish in the same step, `c` still runs only once in that step.
- **Node names** must be unique and must not clash with state keys.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Fail closed by construction

CodeGuardian's rule: *any error, timeout or report-validation failure blocks the PR.* Design the graph so that **every abnormal path leads to `fail`**:

1. **Expected failures become state, not exceptions.** If the scanner times out, the `scan` node catches it and returns `{"errors": ["scan failed: ..."]}`. A router after the node sends any state with errors to `fail`.
2. **Unexpected exceptions** propagate out of `invoke`. The code that calls the graph (the runner, next guide) catches them, records the run as failed, and publishes BLOCK.
3. **Loops are bounded** by `retry_count` and, as a backstop, by `recursion_limit`.
4. **Time is bounded** by a global deadline (next guide).
5. **The decision node uses code** (`services/pr_gate_agent/policy.py::decide`), never the LLM's opinion.

Why catch exceptions inside `scan` instead of letting them fly? Because routing to `fail` lets the graph *publish* the failure (check run = failure with the reason) and record it in state. An exception just stops the run, leaving the outside world to clean up. Both paths must end in BLOCK, but the in-graph path gives better reasons and audit.

Be careful with broad `except Exception`. Catch it only at a boundary (a call to another agent or tool) and turn it into an error *record*, never into success.

### 4.2 State design for checkpointing

Everything in state is serialised at each checkpoint (next guide). So:

- Keep state **small**: file paths, findings, structured report data. Not file contents, raw tool output or rendered HTML.
- Keep state **serialisable**: plain types, Pydantic models and enums work with LangGraph's default serializer. Avoid open file handles, clients and lambdas in state. Those belong in `Deps`.
- **Never put secrets in state.** Checkpoints are stored in a database and are visible to anyone who can read it.
- Treat state like an **API**: renaming a key breaks resuming old checkpoints. Add keys instead, and keep old ones until old runs have finished.

### 4.3 Determinism and observability

- Same state in → same route out. Routers depend only on state.
- Log at node boundaries with the `scan_id` (`common/logging.py` already carries it through `scan_id_var`).
- Stream `updates` to record per-node durations into the `runs` document or traces.
- LangSmith (LangChain's tracing service) can trace graphs, but CodeGuardian's tracing target is Azure Application Insights via OpenTelemetry (Phase 13). Do not send repository code to third-party tracing without approval.

### 4.4 Testing pyramid for graphs

| Level | What | How |
|---|---|---|
| Unit | Each router, each node | Call the function with a dict |
| Graph | Paths through the graph | Build the graph with fake `Deps` that record calls. Assert the path, the final state and side effects. |
| Contract | Real agents behind `Deps` | Phase 9 tests against running services |
| End to end | API → graph → Azure | Phase 12 smoke test |

Graph tests should cover **every edge**: happy full scan, happy PR, PR block, report rebuild that recovers, report rebuild that fails, scanner crash, empty inventory.

### 4.5 Cost and performance

LangGraph's overhead (milliseconds per step) is negligible next to LLM calls (seconds). What matters:

- the number of LLM calls per scan, which the graph controls through `MAX_FILES` and the retry limit;
- parallelism in `scan`, bounded to avoid Azure OpenAI 429s (next two guides);
- checkpoint size × number of steps, which is why state is kept small.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** This guide builds **version 1** of `services/orchestrator/graph.py`: the sequential pipeline with conditional routing and fail-closed paths. The [next guide](phase8_skill2_langgraph_advanced.md) upgrades the same file with the checkpointer, fan-out with `Send`, the global time budget and the `human_review` interrupt. The code was tested with LangGraph 1.3 and the repo's `common/models.py`.

### 5.1 The gate policy dependency

The `decide_pr` node calls the gate policy, which you build in Phase 10 under the `pr-gate-policy` skill. If you do not have it yet, create the minimal version now (it is exactly the policy in CLAUDE.md and the skill):

```python
# services/pr_gate_agent/policy.py
from enum import StrEnum

from common.models import Category, Finding, Severity

BLOCKING = {Severity.CRITICAL, Severity.MAJOR}
GATED = {Category.VULNERABILITY, Category.BUG, Category.ERROR}


class Decision(StrEnum):
    APPROVE = "APPROVE"
    APPROVE_WITH_WARNINGS = "APPROVE_WITH_WARNINGS"
    BLOCK = "BLOCK"


def decide(findings: list[Finding], scan_ok: bool, report_ok: bool) -> Decision:
    if not scan_ok or not report_ok:
        return Decision.BLOCK  # fail closed
    if any(f.validated and f.severity in BLOCKING and f.category in GATED for f in findings):
        return Decision.BLOCK
    if findings:
        return Decision.APPROVE_WITH_WARNINGS
    return Decision.APPROVE
```

### 5.2 `ScanState`

Section 4.8 lists the state: `scan_id, repo, ref, mode, file_inventory, candidate_findings, validated_findings, report_draft, report_status, retry_count, decision, errors`. CodeGuardian adds `suppressed` (Phase 7 memory) and `report_defects` (the Report Validator's list, which `build_report` uses to fix the report).

```python
class ScanState(TypedDict, total=False):
    scan_id: str
    repo: str
    ref: str
    mode: Literal["full", "pr"]
    file_inventory: list[str]
    candidate_findings: Annotated[list[Finding], operator.add]
    validated_findings: list[Finding]
    suppressed: list[dict]
    report_draft: dict
    report_status: Literal["pending", "approved", "defects", "failed"]
    report_defects: list[str]
    retry_count: int
    decision: str
    errors: Annotated[list[str], operator.add]
```

### 5.3 The full version-1 graph: `services/orchestrator/graph.py`

```python
"""CodeGuardian orchestration graph, version 1: sequential pipeline with conditional routing."""

from __future__ import annotations

import operator
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from common.models import Finding
from services.pr_gate_agent.policy import Decision, decide


class ScanState(TypedDict, total=False): ...  # as in 5.2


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
    max_report_rebuilds: int = 2


def build_graph(deps: Deps, checkpointer=None):
    # ---------- nodes: each returns a PARTIAL update ----------
    def prepare_repo(s: ScanState) -> dict[str, Any]:
        files = deps.list_files(s["repo"], s.get("ref", "main"), s.get("mode", "full"))
        return {"file_inventory": files[: deps.max_files], "retry_count": 0, "report_status": "pending"}

    def scan(s: ScanState) -> dict[str, Any]:
        try:
            return {"candidate_findings": deps.scan_files(s["repo"], s["file_inventory"])}
        except Exception as exc:  # incomplete evidence: fail closed
            return {"errors": [f"scan failed: {exc!r}"]}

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

    def publish(s: ScanState) -> dict[str, Any]:
        deps.publish(s)
        return {}

    def fail(s: ScanState) -> dict[str, Any]:
        out: dict[str, Any] = {"report_status": "failed", "decision": Decision.BLOCK.value}
        deps.publish({**s, **out})  # PR mode: check run = failure with the reason
        return out

    # ---------- routers: pure functions of state ----------
    def after_scan(s: ScanState) -> Literal["validate_findings", "fail"]:
        return "fail" if s.get("errors") else "validate_findings"

    def route_after_report_check(s: ScanState) -> Literal["decide_pr", "publish", "build_report", "fail"]:
        if s["report_status"] == "approved":
            return "decide_pr" if s.get("mode") == "pr" else "publish"
        return "build_report" if s.get("retry_count", 0) < deps.max_report_rebuilds else "fail"

    g = StateGraph(ScanState)
    g.add_node("prepare_repo", prepare_repo)
    g.add_node("scan", scan)
    g.add_node("validate_findings", validate_findings)
    g.add_node("build_report", build_report)
    g.add_node("validate_report", validate_report)
    g.add_node("decide_pr", decide_pr)
    g.add_node("publish", publish)
    g.add_node("fail", fail)

    g.add_edge(START, "prepare_repo")
    g.add_edge("prepare_repo", "scan")
    g.add_conditional_edges("scan", after_scan)
    g.add_edge("validate_findings", "build_report")
    g.add_edge("build_report", "validate_report")
    g.add_conditional_edges("validate_report", route_after_report_check)
    g.add_edge("decide_pr", "publish")
    g.add_edge("publish", END)
    g.add_edge("fail", END)
    return g.compile(checkpointer=checkpointer)
```

Compare it with the document's sketch:

| Document sketch | This implementation | Why |
|---|---|---|
| `retry_count < 2` hard-coded | `deps.max_report_rebuilds` from `MAX_REPORT_REBUILDS` | Config keys from Appendix B |
| `s['report_status'] == 'approved'` | Same, but the status is a `Literal` | Typos become type errors |
| No error path after `scan` | `after_scan` router | Fail closed if the scanner breaks |
| Mapping dict on `add_conditional_edges` | `Literal` return types | Equivalent. The graph can still be drawn. |
| `checkpointer` global | Parameter | Tests use none or an in-memory one |

**Where is `retry_count` incremented?** In `validate_report`, each time it finds defects. Trace the broken-report case with `MAX_REPORT_REBUILDS=2`:

```
build_report (#1) -> validate_report: defects, retry_count 0 -> 1 -> route: 1 < 2 -> build_report
build_report (#2) -> validate_report: defects, retry_count 1 -> 2 -> route: 2 < 2 is False -> fail
```

So the report is built twice: it "loops back once and then fails safely", which is exactly the Phase 8 checkpoint in PLAN.md and the project document. Note the wording: CLAUDE.md says "at most 2 report rebuilds", and here `MAX_REPORT_REBUILDS` counts **failed validations allowed**, which gives one rebuild. If your team reads it as "2 rebuilds after the first build" (3 builds), change the comparison to `<=`, and update the test. Write your interpretation into the design note so a reviewer does not have to guess.

Draw it to check the structure:

```powershell
python -c "from tests.test_graph import Fake; from services.orchestrator.graph import build_graph; print(build_graph(Fake().deps()).get_graph().draw_mermaid())"
```

The output includes lines like these (dotted `-.->` arrows are conditional):

```
	prepare_repo --> scan;
	scan -.-> fail;
	scan -.-> validate_findings;
	validate_report -.-> build_report;
	validate_report -.-> decide_pr;
	validate_report -.-> fail;
	validate_report -.-> publish;
```

### 5.4 Wiring real dependencies (Phase 8, before A2A)

Each `Deps` field maps to something you built earlier:

| `Deps` field | Phase 8 implementation |
|---|---|
| `list_files` | repo-mcp `clone_repo` + `list_files` (Phase 3). In PR mode, github-mcp `get_pr_files` (Phase 10). |
| `scan_files` | The Phase 5 scanner agent |
| `validate_findings` | Phase 6A validator wrapped with Phase 7 memory: `validate_with_memory(...)`, then `remember_scan(...)` |
| `build_report` | Phase 6 Report Generator. Pass `report_defects` so it can fix them on a rebuild. |
| `validate_report` | Phase 6B Report Validator (mechanical checks in Python + LLM judgement) returning a list of defects |
| `publish` | Save the report to Blob, update the `runs` document. In PR mode, github-mcp check run + review (Phase 10). |

A sketch of `services/orchestrator/wiring.py` (you will build this; adapt names to your Phase 5–7 code):

```python
from common.config import Settings
from common.storage import MemoryStore
from services.orchestrator.graph import Deps
from services.orchestrator.memory import remember_scan


def make_deps(settings: Settings, store: MemoryStore, agents) -> Deps:
    def validate(repo, candidates):
        validated, suppressed = agents.validate_with_memory(repo, candidates, store)
        # baseline update happens here in Phase 8; move it into `publish` if you prefer
        # to update memory only for scans that produce a valid report
        remember_scan(store, repo, agents.current_scan_id(), validated + [s.finding for s in suppressed])
        return validated, [s.model_dump(mode="json") for s in suppressed]

    return Deps(
        list_files=agents.list_files,
        scan_files=agents.scan_files,
        validate_findings=validate,
        build_report=agents.build_report,
        validate_report=agents.validate_report,
        publish=agents.publish,
        max_files=settings.max_files,
        max_report_rebuilds=settings.max_report_rebuilds,
    )
```

The scan id is available in state, so a cleaner variant passes it to `validate_findings` as an argument. Decide when to update the memory baseline: after validation, or only when the report was approved (in `publish`). Updating only on success avoids "fixed" counts from scans that failed half-way. That is the safer choice, and Exercise 6 asks you to implement it.

### 5.5 Tests: `tests/test_graph.py`

```python
from common.models import Finding
from services.orchestrator.graph import Deps, ScanState, build_graph


def finding(path: str, severity: str = "critical") -> Finding:
    return Finding(
        id="x",
        category="vulnerability",
        severity=severity,
        title="eval of input",
        file_path=path,
        start_line=1,
        end_line=1,
        evidence="eval(x)",
        explanation="e",
        rule_id="bandit:B307",
        suggested_fix="use ast.literal_eval",
        validated=True,
    )


class Fake:
    """Records calls so tests can assert on the path through the graph."""

    def __init__(self, report_defects: list[str] | None = None, scan_error: Exception | None = None):
        self.calls: list[str] = []
        self.published: list[str] = []
        self.report_defects = report_defects or []
        self.scan_error = scan_error

    def deps(self) -> Deps:
        def scan_files(repo, files):
            self.calls.append("scan")
            if self.scan_error:
                raise self.scan_error
            return [finding("src/app.py")]

        def build_report(s: ScanState) -> dict:
            self.calls.append("build_report")
            return {"count": len(s.get("validated_findings", []))}

        return Deps(
            list_files=lambda repo, ref, mode: ["src/app.py", "src/util.py"],
            scan_files=scan_files,
            validate_findings=lambda repo, c: (c, []),
            build_report=build_report,
            validate_report=lambda r: list(self.report_defects),
            publish=lambda s: self.published.append(s.get("decision") or s["report_status"]),
        )


def test_full_scan_publishes_approved_report():
    fake = Fake()
    out = build_graph(fake.deps()).invoke({"scan_id": "s1", "repo": "acme/shop", "mode": "full"})
    assert out["report_status"] == "approved"
    assert fake.published == ["approved"]


def test_pr_with_critical_vuln_is_blocked():
    fake = Fake()
    out = build_graph(fake.deps()).invoke({"scan_id": "s2", "repo": "acme/shop", "mode": "pr"})
    assert out["decision"] == "BLOCK"


def test_broken_report_loops_once_then_fails_closed():
    fake = Fake(report_defects=["path does not exist: src/ghost.py"])
    out = build_graph(fake.deps()).invoke({"scan_id": "s3", "repo": "acme/shop", "mode": "pr"})
    assert fake.calls.count("build_report") == 2  # first build + one rebuild
    assert out["report_status"] == "failed" and out["decision"] == "BLOCK"
    assert fake.published == ["BLOCK"]


def test_scanner_crash_fails_closed():
    fake = Fake(scan_error=TimeoutError("scanner did not answer"))
    out = build_graph(fake.deps()).invoke({"scan_id": "s4", "repo": "acme/shop", "mode": "pr"})
    assert out["decision"] == "BLOCK" and "scanner did not answer" in out["errors"][0]
    assert "build_report" not in fake.calls
```

Expected: `pytest -q tests/test_graph.py` prints `4 passed`. Also unit-test the routers on their own. Since they are closures inside `build_graph`, either move them to module level with `max_report_rebuilds` as a parameter, or test them through the graph as above. Module-level routers are easier to test. Exercise 3 asks you to do that refactor.

### 5.6 Hooking the graph into the API (preview)

In the FastAPI guide, `run_scan` was a placeholder that failed closed. With the graph it becomes:

```python
def run_scan(graph, store, run: dict) -> None:
    out = graph.invoke(
        {"scan_id": run["id"], "repo": run["repo"], "ref": run["ref"], "mode": run["mode"]},
        {"recursion_limit": 50},
    )
    run.update(
        status="failed" if out.get("report_status") == "failed" else "completed",
        decision=out.get("decision"),
        errors=out.get("errors", []),
    )
    store.save_run(run)
```

The [next guide](phase8_skill2_langgraph_advanced.md) makes this robust (exception handling, checkpointer thread per scan, `awaiting_review` status, resume endpoint).

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Three-node counter
**Goal:** feel partial updates and reducers.
Build a graph with nodes `a → b → c` where each appends its name to `trail: Annotated[list[str], operator.add]` and increments `count: int` (no reducer). Print `stream_mode="values"` output.
**You're done when** you can explain why `trail` grows but `count` is replaced.

<details><summary>Solution sketch</summary>

Each node returns `{"trail": ["a"], "count": s["count"] + 1}`. `values` mode prints the full state after each step: `trail` accumulates through the reducer, and `count` is overwritten with the incremented value.
</details>

### Exercise 2: Reproduce `InvalidUpdateError`, then fix it two ways
**Goal:** understand concurrent writes.
Make two parallel nodes write `status: str`. Observe the error. Fix it (a) with a reducer that keeps the "worst" status, and (b) by giving each branch its own key.
**You're done when** both fixes work and you can say when each is better.

<details><summary>Solution sketch</summary>

(a) `status: Annotated[str, worst]` with `def worst(a, b): order = ["ok", "warn", "error"]; return max(a or "ok", b, key=order.index)`. (b) `bandit_status` and `semgrep_status`. Separate keys are clearer when the number of branches is fixed. A reducer is needed when the number of branches is dynamic (fan-out).
</details>

### Exercise 3: Pure, module-level routers
**Goal:** make routing unit-testable.
Move `route_after_report_check` to module level with the signature `route_after_report_check(s: ScanState, max_rebuilds: int = 2) -> str`, and wire it with `functools.partial` or a lambda. Write a parametrised test covering all five outcomes: approved+full, approved+pr, defects with retry 0, defects with retry 1, defects with retry 2.
**You're done when** the test is parametrised and the graph tests still pass.

<details><summary>Solution sketch</summary>

```python
@pytest.mark.parametrize(
    "state,expected",
    [
        ({"report_status": "approved", "mode": "full"}, "publish"),
        ({"report_status": "approved", "mode": "pr"}, "decide_pr"),
        ({"report_status": "defects", "retry_count": 0}, "build_report"),
        ({"report_status": "defects", "retry_count": 1}, "build_report"),
        ({"report_status": "defects", "retry_count": 2}, "fail"),
    ],
)
def test_route(state, expected):
    assert route_after_report_check(state, 2) == expected
```
When wiring with a lambda, pass the explicit list of destinations to `add_conditional_edges`, because a lambda has no `Literal` return annotation.
</details>

### Exercise 4: A report that recovers
**Goal:** cover the "rebuild fixes it" edge.
Make the fake report validator return defects the first time and `[]` the second time. Assert that the build count is 2, that `report_status` is `approved`, and that it was published once.
**You're done when** the test passes and you have checked that `build_report` receives `report_defects` on the second call.

<details><summary>Hint</summary>

Use an iterator: `answers = iter([["bad count"], []])` and `validate_report=lambda r: next(answers)`. In `build_report`, record `s.get("report_defects")` to assert it was `["bad count"]` on the second call.
</details>

### Exercise 5: Pydantic state experiment
**Goal:** learn where validation happens.
Rebuild the hello graph with a Pydantic `BaseModel` state. Show that bad *input* raises a `ValidationError` and a bad *node output* does not.
**You're done when** you can explain why CodeGuardian validates `Finding` objects when they are created instead of relying on state validation.

<details><summary>Answer</summary>

LangGraph validates the input to `invoke` against the model, but node updates are merged without re-validation (as of 1.x). Validating at the source (`Finding(...)` constructors in normalisers and agents) catches bad data where it is produced, whatever the state schema type.
</details>

### Exercise 6 (project): Build `graph.py` version 1
**Goal:** add `services/orchestrator/graph.py`, `services/pr_gate_agent/policy.py` (if missing) and `tests/test_graph.py` to the repo. Wire real dependencies in a `wiring.py`, and update the memory baseline only in `publish` for approved full scans.
**You're done when** the four tests pass, `ruff check .` is clean, and a local run against the seeded repo prints a published report.

<details><summary>Checklist</summary>

The `Deps` pattern is used, with no globals. `MAX_FILES` and `MAX_REPORT_REBUILDS` come from settings. The scanner exception path routes to `fail`. The Mermaid diagram matches the section 4.8 design. `remember_scan` runs in `publish` with `mode=s["mode"]`.
</details>

### Exercise 7 (stretch): Stream progress into `runs`
**Goal:** live status for `GET /scans/{id}`.
Replace `invoke` in `run_scan` with `stream(stream_mode="updates")`, and after each update write `{"current_node": node, "updated_at": ...}` to the run document.
**You're done when** polling `GET /scans/{id}` during a slow fake scan shows the node names changing.

<details><summary>Hint</summary>

Each streamed item is `{node_name: update}`. Write to Cosmos at most once per node (not per token) to save RUs. Use `stream_mode="values"` at the end, or call `get_state` (next guide), to get the final state.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `InvalidUpdateError: At key 'x': Can receive only one value per step` | Two parallel nodes wrote a key without a reducer | Add `Annotated[..., reducer]` or separate keys |
| Findings duplicated after merging | Node returned the whole list for a reducer key | Return only new items |
| `KeyError: 'retry_count'` | `total=False` key read before it was set | `s.get("retry_count", 0)`, or initialise it in `prepare_repo` |
| `GraphRecursionError` | A loop without a working exit condition, or the limit is too low for a big fan-out | Fix the counter and router. Raise `recursion_limit` only if the graph is genuinely long. |
| Graph ends early, no error | A node has no outgoing edge, or a router returned a name you did not intend | Draw the graph. Add `Literal` return types. |
| `ValueError: ... unknown node` or similar at compile | Edge or router target misspelled | Use constants for node names, or `Literal` types checked by your editor |
| Router "randomly" chooses | Router reads something outside state (time, globals, LLM) | Make routers pure. Put time into state (deadline) and compare in a deterministic way. |
| Two branches both "won" | Used two normal edges where a conditional edge was meant | Normal edges = parallel. Conditional edge = choice. |
| Side effect happened twice | Node re-ran (retry or resume) | Make side effects idempotent (upsert, update an existing check run) |
| `draw_ascii` ImportError | Needs `grandalf` | Use `draw_mermaid()` |

---

## 8. Self-check quiz

1. What does a LangGraph node return?
2. What happens when two nodes in the same step update a key without a reducer?
3. What does `Annotated[list[Finding], operator.add]` mean?
4. Name three ways to declare a router's possible destinations.
5. Why must router functions be pure?
6. What is the difference between two normal edges from a node and one conditional edge?
7. How does `add_edge(["a", "b"], "c")` differ from `add_edge("a", "c"); add_edge("b", "c")`?
8. Which stream mode gives per-node deltas?
9. With `MAX_REPORT_REBUILDS=2` and the increment in `validate_report`, how many times is a permanently broken report built?
10. Why does the `scan` node catch exceptions and return `errors` instead of raising?
11. Which keys in `ScanState` have reducers, and why?
12. Is a node update validated when the state is a Pydantic model?
13. What is the recursion limit for, and why is it not the main loop guard?

<details><summary>Answers</summary>

1. A dict with a partial update (only changed keys), or `{}`/`None` for no change.
2. `InvalidUpdateError`.
3. `candidate_findings` updates are concatenated to the current list instead of replacing it.
4. A `Literal[...]` return annotation, a list of node names, or a mapping dict from labels to node names.
5. So routing is deterministic, testable and free of side effects. Decisions are code.
6. Two normal edges run both targets in parallel. A conditional edge picks targets based on state.
7. The list form waits for both `a` and `b`. Separate edges trigger `c` when either finishes.
8. `stream_mode="updates"`.
9. Twice (one build plus one rebuild), then `fail`.
10. So the graph can route to `fail`, publish the reason and record it in state. Unexpected exceptions are still caught by the runner.
11. `candidate_findings` (written by parallel scan groups) and `errors` (any node may add errors, including parallel ones).
12. No. Input to `invoke` is validated, node updates are not (LangGraph 1.x).
13. It is a safety net that stops runaway loops caused by bugs. The real guard is an explicit counter and an exit condition in state.
</details>

---

## 9. Interview / design-review questions

**Q1. "Why LangGraph instead of a hand-written `while` loop?"**
<details><summary>Model answer</summary>

For a five-step happy path, a function is fine. CodeGuardian needs bounded loops, branching by mode, parallel fan-out with merge, durable pause and resume for human review, progress streaming, and inspection of where a run is stuck. LangGraph gives these as primitives (conditional edges, reducers, `Send`, checkpointers, interrupts, `get_state`), and the structure is explicit and drawable, which helps reviews and audits. The cost is a dependency on a fast-moving library, which we mitigate by pinning versions and keeping nodes as plain functions behind a `Deps` interface, so the business logic could move to another orchestrator such as MAF (Phase 11).
</details>

**Q2. "Where would you put the LLM in this graph?"**
<details><summary>Model answer</summary>

Inside nodes, behind `Deps`: the scanner, the code validator and the judgement checks of the report validator. Never in routers and never in `decide_pr`. Routing and the gate are deterministic code over validated state, which keeps the decision auditable and immune to prompt injection in the scanned repo. An LLM may produce *data* (findings, explanations, a list of report defects). Code decides what happens next.
</details>

**Q3. "A teammate made every node catch all exceptions and return `{}` so the graph 'never crashes'. Review that."**
<details><summary>Model answer</summary>

That converts failures into silent success. A scanner crash would produce zero findings, the gate would approve, and the bug would ship. Catch exceptions only at boundaries where you can turn them into an explicit error record (`errors` with a reason), and route any state with errors to `fail`, which blocks. Unknown exceptions should propagate to the runner, which records the run as failed and blocks. Fail closed means errors are always visible and always block.
</details>

**Q4. "How do you test that the graph wiring matches the design?"**
<details><summary>Model answer</summary>

Three ways. Unit tests for each router, covering every branch. Path tests with a fake `Deps` that records calls, one per edge (happy full, happy PR, block, rebuild-and-recover, rebuild-and-fail, scanner crash, empty inventory). And a snapshot of `draw_mermaid()` output compared in a test or reviewed in PRs, so structural changes are visible in diffs. Plus the Phase 8 checkpoint test (broken report loops once, then fails closed) as a named regression test.
</details>

**Q5. "TypedDict or Pydantic for the state? Defend your choice."**
<details><summary>Model answer</summary>

TypedDict at the top level, with Pydantic objects inside. Node updates are not re-validated with a Pydantic state anyway, so the benefit is mainly input validation, which we get by validating the API request (`ScanRequest`) and by constructing `Finding` objects at the source. TypedDict keeps nodes simple (dict access, partial updates) and serialisation predictable for checkpoints. If the state grew complex with many defaults and invariants, I would revisit, but I would still validate at the producers.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **StateGraph** | LangGraph builder for graphs whose nodes communicate through a shared state |
| **State schema** | The type (TypedDict or Pydantic) declaring state keys and reducers |
| **Node** | A function `state -> partial update` |
| **Edge** | A fixed transition from one node to the next |
| **Conditional edge** | A transition chosen by a router function at runtime |
| **Router** | Pure function `state -> next node name(s)` |
| **START / END** | Virtual entry and exit nodes |
| **Super-step** | One round in which all scheduled nodes run (possibly in parallel), then updates are applied |
| **Reducer** | Function merging an update into the current value of a key |
| **Compile** | Validate the structure and produce a runnable graph |
| **invoke / stream** | Run to completion / run while yielding intermediate results |
| **Recursion limit** | Maximum number of super-steps per run; raises `GraphRecursionError` |
| **Fail closed** | Every error path ends in the safe outcome (BLOCK) |
| **Deps** | CodeGuardian's dataclass of injected functions or clients used by nodes |

---

## 11. Further reading (official documentation)

- LangGraph overview: https://docs.langchain.com/oss/python/langgraph/overview
- Graph API concepts (state, nodes, edges, reducers): https://docs.langchain.com/oss/python/langgraph/graph-api
- Using the Graph API (how-tos): https://docs.langchain.com/oss/python/langgraph/use-graph-api
- LangGraph source and examples: https://github.com/langchain-ai/langgraph
- Python `typing.TypedDict` and `Annotated`: https://docs.python.org/3/library/typing.html
- Python `operator` module: https://docs.python.org/3/library/operator.html

(LangChain moved its docs to `docs.langchain.com` in 2025. If a deep link moves again, start from the overview page.)

---

## 12. Next step

Continue with **[Phase 8 · Skill 2: LangGraph advanced (checkpoints, HITL, fan-out)](phase8_skill2_langgraph_advanced.md)**.
