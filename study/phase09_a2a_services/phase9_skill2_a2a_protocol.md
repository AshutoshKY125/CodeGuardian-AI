# Phase 9 · Skill 2: The A2A (Agent2Agent) Protocol

> **Where this skill is used in CodeGuardian**
> - **Phase 9** (this phase): every agent becomes an A2A server. `services/scanner_agent/` (skills `scan_files`, `scan_diff`), `services/validator_agent/` (`validate_findings`), `services/report_agent/` (`build_report`), `services/report_validator_agent/` (`validate_report`), `services/pr_gate_agent/` (`decide_pr`, `publish_result`). Each has `agent.py` (pure logic), `a2a_server.py` (A2A wrapper and agent card) and `main.py` (FastAPI app). The orchestrator gets an A2A client in `services/orchestrator/a2a_client.py`, used by the LangGraph nodes in `services/orchestrator/graph.py`.
> - **Phase 10**: the PR-mode graph calls `scan_diff` and the pr-gate agent's `decide_pr` / `publish_result` over A2A.
> - **Phase 11**: the Foundry-hosted report validator can be reached through an A2A endpoint.
>
> **Prerequisites:** [Phase 9 · Skill 1: Docker and Compose](phase9_skill1_docker_and_compose.md), [Phase 3 · Skill 1: Model Context Protocol](../phase03_mcp_servers/phase3_skill1_model_context_protocol.md), [Phase 8 · Skill 1: LangGraph fundamentals](../phase08_langgraph/phase8_skill1_langgraph_fundamentals.md), [Phase 8 · Skill 3: Async Python](../phase08_langgraph/phase8_skill3_async_python.md), [Phase 7 · Skill 3: FastAPI](../phase07_memory/phase7_skill3_fastapi.md), [Phase 2 · Skill 2: Pydantic](../phase02_project_skeleton/phase2_skill2_pydantic.md).
>
> **Estimated study time:** 10–12 hours (4 h concepts and the hello-agent lab, 2 h production topics, 4–6 h turning the scanner into an A2A service and wiring the orchestrator client).
>
> **Learning objectives.** By the end you can:
> 1. Explain why A2A exists and how it differs from MCP (agents versus tools).
> 2. Read and write an **Agent Card**, and know where it is published.
> 3. Describe the **task lifecycle** and the meaning of each state, and the roles of **messages**, **parts** and **artifacts**.
> 4. Choose between synchronous, streaming and push-notification interaction.
> 5. Build an A2A server with the official Python SDK (`AgentExecutor`, `DefaultRequestHandler`, route factories) and a client (card resolution, `create_client`, `send_message`).
> 6. Implement CodeGuardian's scanner-agent and the orchestrator's **timeout → retry once → fail closed** client.

> **Version warning (read this first).** The A2A Python SDK (`a2a-sdk` on PyPI) changed substantially between 0.3 and 1.0. In 1.0 the core types became **Protobuf classes** instead of Pydantic models, enum values became `TASK_STATE_COMPLETED`-style names, the `TextPart`/`DataPart` wrappers were removed, the application classes (`A2AStarletteApplication`, `A2AFastAPIApplication`) were replaced by route factories, and the client moved to `create_client(...)`. This guide was checked against **`a2a-sdk` 1.4.1** (the release current when it was written) and the 1.0 migration guide. Many blog posts and older samples still show the 0.2/0.3 API. Run `pip show a2a-sdk`, and if your version differs, compare with the SDK's `samples/` folder and `docs/migrations/` in the official repository before copying code. Snippets that depend on the SDK version are marked **(version-sensitive)**.

---

## Why this skill exists

After Skill 1 your agents run in separate containers. They now need a way to talk to each other. You could invent your own HTTP API for each agent (`POST /scan` with some JSON), and for one team and five agents that would even work. But it breaks down quickly:

- every agent has a different request shape, error shape and way to report "still working";
- a long scan (minutes) does not fit a single HTTP request/response cycle, so you invent polling, then streaming, then callbacks, differently for each agent;
- nobody can discover what an agent can do without reading its code;
- you cannot swap your report validator for the Foundry-hosted one (Phase 11) without rewriting the caller.

**A2A (Agent2Agent)** is an open protocol, started by Google in 2025 and now governed under the Linux Foundation, that standardises exactly this: how one agent **discovers** another, **sends it work**, **tracks the work** while it runs, and **receives results**. Microsoft Foundry Agent Service and the Microsoft Agent Framework support it, which is why the project document asks you to use it.

### A2A versus MCP: agents versus tools

You already know MCP from Phase 3. The two protocols are complementary, and the project document puts it in one sentence: *MCP standardises how agents reach tools; A2A standardises how agents reach each other.*

| | MCP | A2A |
|---|---|---|
| Talks to | a **tool** or data source | another **agent** |
| The other side is | deterministic, narrow: `read_file(path, start, end)` | autonomous, opaque: it may plan, call an LLM, use its own tools |
| Unit of work | a tool call: arguments in, result out | a **task** with a lifecycle (submitted → working → completed/failed...) |
| Discovery | `tools/list` after connecting | an **Agent Card** published at a well-known URL before connecting |
| Duration | usually seconds | seconds to hours; supports streaming and push notifications |
| Typical caller | an LLM deciding which tool to use | an orchestrator or another agent delegating a goal |
| In CodeGuardian | `repo-mcp`, `analysis-mcp`, `github-mcp` | scanner, validator, report, report-validator, pr-gate agents |

An analogy: MCP is a power-tool socket. The drill does exactly what you tell it, and you can see all its settings. A2A is hiring a contractor. You see their business card (what they offer and how to contact them), you hand them a job, they tell you when they start and when they finish, and they give you deliverables. You do not see how they work inside.

```
                 ┌───────────────────────── CodeGuardian ─────────────────────────┐
                 │                                                                │
  POST /scans ──▶│  orchestrator (LangGraph)                                      │
                 │     │ A2A: SendMessage(skill=scan_files)                       │
                 │     ├────────────▶ scanner-agent ──MCP──▶ repo-mcp, analysis-mcp│
                 │     │ A2A: validate_findings                                   │
                 │     ├────────────▶ validator-agent ──MCP──▶ repo-mcp           │
                 │     │ A2A: build_report                                        │
                 │     ├────────────▶ report-agent                                │
                 │     │ A2A: validate_report                                     │
                 │     ├────────────▶ report-validator-agent ──MCP──▶ repo-mcp    │
                 │     │ A2A: decide_pr / publish_result (PR mode)                │
                 │     └────────────▶ pr-gate-agent ──MCP──▶ github-mcp           │
                 └────────────────────────────────────────────────────────────────┘
          agent ↔ agent = A2A                          agent ↔ tool = MCP
```

A useful rule: if the thing on the other side has its own reasoning loop and you want to delegate a goal, use A2A. If it performs one well-defined operation, use MCP.

---

## Level 1 · Foundations (beginner)

### 1.1 The cast of characters

A2A has a small vocabulary. Learn these seven words and the rest follows.

| Term | What it is | CodeGuardian example |
|---|---|---|
| **A2A client** | The caller. Sends messages, reads tasks. | The orchestrator |
| **A2A server** (remote agent) | An agent reachable over A2A | scanner-agent |
| **Agent Card** | A JSON document describing the agent: name, description, version, endpoint(s), skills, capabilities, security | `GET http://scanner-agent:8000/.well-known/agent-card.json` |
| **Skill** | One capability listed on the card (id, name, description, tags, examples, input/output media types) | `scan_files`, `scan_diff` |
| **Message** | One turn of communication with a `role` (user or agent) and a list of **parts** | "Scan these 12 files of repo X at ref Y" |
| **Task** | The stateful unit of work the server creates for a request; has an id, a context id, a status and artifacts | "task 7f3e... for scan_id scan-42: working" |
| **Artifact** | An output produced by a task, made of parts | `scan_result` = JSON with `list[Finding]` |

A **part** is a piece of content inside a message or artifact. In A2A 1.0 a part is one of: `text`, `raw` (bytes), `url` (a link to a file) or `data` (structured JSON-like data). Each part can carry a `media_type` (for example `application/json`) and its own `metadata`.

A **context id** groups related tasks and messages into one conversation. CodeGuardian uses the `scan_id` as the context id, so all tasks of one scan share it.

### 1.2 The Agent Card

Every A2A server publishes its card at a **well-known path**:

```
GET <base-url>/.well-known/agent-card.json
```

(Older versions of the protocol used `/.well-known/agent.json`; current SDKs serve and fetch `agent-card.json`. `a2a.utils.constants.AGENT_CARD_WELL_KNOWN_PATH` holds the value for your installed version.)

A simplified card for the CodeGuardian scanner, as JSON:

```json
{
  "name": "scanner-agent",
  "description": "Finds vulnerabilities, bugs, code smells and errors in a repository by combining static-analysis evidence with LLM reasoning. Returns CodeGuardian Finding JSON.",
  "version": "0.9.0",
  "supportedInterfaces": [
    {"protocolBinding": "JSONRPC", "protocolVersion": "1.0", "url": "http://scanner-agent:8000/a2a/jsonrpc"}
  ],
  "capabilities": {"streaming": false, "pushNotifications": false},
  "defaultInputModes": ["application/json"],
  "defaultOutputModes": ["application/json"],
  "skills": [
    {
      "id": "scan_files",
      "name": "Scan files",
      "description": "Scan a list of repository files. Input: ScanFilesInput JSON. Output artifact 'scan_result': ScanOutput JSON with list[Finding].",
      "tags": ["security", "sast", "codeguardian"],
      "inputModes": ["application/json"],
      "outputModes": ["application/json"]
    },
    {
      "id": "scan_diff",
      "name": "Scan a pull-request diff",
      "description": "Scan the files changed in a PR. Input: ScanDiffInput JSON. Output: ScanOutput JSON.",
      "tags": ["security", "pull-request"],
      "inputModes": ["application/json"],
      "outputModes": ["application/json"]
    }
  ],
  "securitySchemes": {
    "entra": {"httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "JWT"}}
  },
  "securityRequirements": [{"schemes": {"entra": {"list": []}}}]
}
```

Things to notice:

- The card says **where** to send requests (`supportedInterfaces[].url`) and **which wire format** (`protocolBinding`: `JSONRPC`, `HTTP+JSON` or `GRPC`). In protocol versions before 1.0, the card had a single top-level `url` and `preferredTransport`.
- It says **how to authenticate** (`securitySchemes` and `securityRequirements`), but it never contains credentials. The card is public metadata.
- Skills describe capabilities in natural language plus tags and media types. A2A skills do **not** carry a JSON Schema field. CodeGuardian names its Pydantic input and output models in the description and uses `application/json`; the models themselves are the real contract, enforced in code on both sides.

### 1.3 The task lifecycle

When a client sends a message, the server can answer in one of two ways: with a single **Message** (for quick, stateless replies, such as "hello"), or by creating a **Task** and moving it through states. CodeGuardian agents always use tasks, because scans take time and the orchestrator needs a definite final state.

```
                    ┌──────────────┐
   SendMessage ───▶ │  SUBMITTED   │  task accepted, not started
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐  ◀──── status updates while running
                    │   WORKING    │
                    └──┬───┬───┬───┘
        needs more     │   │   │    needs credentials
        input from     │   │   └────────────▶ AUTH_REQUIRED ──(client supplies)──┐
        the client ────┘   │                                                    │
            ▼              │                                                    ▼
      INPUT_REQUIRED ──(client sends another message, same task id)──▶ back to WORKING
                           │
       terminal states ────┼────────────┬────────────┬─────────────┐
                           ▼            ▼            ▼             ▼
                      COMPLETED      FAILED      CANCELED      REJECTED
                  (artifacts ready) (error while  (client     (agent refused:
                                     working)     cancelled)   bad input, policy)
```

In SDK 1.x the enum names are prefixed: `TaskState.TASK_STATE_SUBMITTED`, `TASK_STATE_WORKING`, `TASK_STATE_INPUT_REQUIRED`, `TASK_STATE_AUTH_REQUIRED`, `TASK_STATE_COMPLETED`, `TASK_STATE_FAILED`, `TASK_STATE_CANCELED`, `TASK_STATE_REJECTED` (plus `TASK_STATE_UNSPECIFIED` as the protobuf zero value).

The four **terminal** states are final: a completed task never becomes working again. For CodeGuardian, only `COMPLETED` with a valid artifact counts as success. **Everything else is a failure for gate purposes** (fail closed).

`REJECTED` versus `FAILED` is a useful distinction. `REJECTED` means "I will not do this" (unknown skill, input that fails validation, payload over budget); retrying the same request will not help. `FAILED` means "I tried and something went wrong" (an AOAI 429, an MCP server down); a retry might succeed.

### 1.4 The wire format: JSON-RPC 2.0

The most common A2A binding is **JSON-RPC 2.0 over HTTP**: the client `POST`s a JSON envelope naming a method, and the server answers with a result or an error.

```json
{"jsonrpc": "2.0", "id": 1, "method": "SendMessage",
 "params": {"message": {"messageId": "b6f0...", "role": "ROLE_USER",
                         "parts": [{"text": "hello"}]}}}
```

A successful response contains `result` (a task or a message); a failure contains `error` with a numeric `code` and a `message`. The method names in protocol 1.0 are `SendMessage`, `SendStreamingMessage`, `GetTask`, `ListTasks`, `CancelTask`, `SubscribeToTask`, the push-notification configuration methods, and `GetExtendedAgentCard`. Protocol 0.3 used lower-case slash names (`message/send`, `message/stream`, `tasks/get`, `tasks/cancel`).

You will rarely write this JSON by hand: the SDK does it. But seeing it once demystifies the protocol, and it is what you look for in logs and traces. **(version-sensitive:** field casing, enum spelling and the `A2A-Version` header are defined by the protocol version your server speaks.)

### 1.5 Lab: a hello A2A agent with the official SDK

Work in a scratch folder with its own venv (not in the CodeGuardian repo).

```powershell
mkdir a2a-lab; cd a2a-lab
py -3.11 -m venv .venv; .\.venv\Scripts\Activate.ps1      # or your Python 3.14; containers use 3.11
pip install "a2a-sdk[http-server]" fastapi uvicorn httpx
pip show a2a-sdk                                          # note the version
```

`hello_server.py` **(version-sensitive, a2a-sdk 1.x)**:

```python
"""A minimal A2A agent that upper-cases text. Run: python hello_server.py"""

import uvicorn
from fastapi import FastAPI

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Part,
    Task,
    TaskState,
    TaskStatus,
)

BASE_URL = "http://127.0.0.1:9999"


class UpperExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        msg, task_id, context_id = context.message, context.task_id, context.context_id
        if msg is None or not task_id or not context_id:
            return
        # Task-lifecycle pattern: enqueue the Task first, then status/artifact updates.
        await event_queue.enqueue_event(
            Task(
                id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                history=[msg],
            )
        )
        updater = TaskUpdater(event_queue=event_queue, task_id=task_id, context_id=context_id)
        await updater.start_work()
        text = context.get_user_input()
        await updater.add_artifact(parts=[Part(text=text.upper())], name="result", last_chunk=True)
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue=event_queue, task_id=context.task_id or "", context_id=context.context_id or ""
        )
        await updater.cancel()


card = AgentCard(
    name="upper-agent",
    description="Upper-cases text.",
    version="0.1.0",
    capabilities=AgentCapabilities(streaming=True, push_notifications=False),
    default_input_modes=["text/plain"],
    default_output_modes=["text/plain"],
    skills=[
        AgentSkill(
            id="upper", name="Upper-case", description="Return the input in upper case.", tags=["demo"]
        )
    ],
    supported_interfaces=[
        AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=f"{BASE_URL}/a2a/jsonrpc")
    ],
)

handler = DefaultRequestHandler(
    agent_executor=UpperExecutor(), task_store=InMemoryTaskStore(), agent_card=card
)

app = FastAPI()
add_a2a_routes_to_fastapi(
    app,
    agent_card_routes=create_agent_card_routes(agent_card=card),
    jsonrpc_routes=create_jsonrpc_routes(request_handler=handler, rpc_url="/a2a/jsonrpc"),
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9999)
```

> If an import path fails, the SDK sample `samples/hello_world_agent.py` in the official repository shows the exact module paths for your version (some classes are also importable from submodules such as `a2a.server.tasks.task_updater`).

Run it and fetch the card:

```powershell
python hello_server.py
# second window:
Invoke-RestMethod http://127.0.0.1:9999/.well-known/agent-card.json | ConvertTo-Json -Depth 6
```

Expected output: JSON with `name: upper-agent`, the skill and the interface URL.

`hello_client.py` **(version-sensitive)**:

```python
import asyncio
import uuid

import httpx

from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_artifact_text
from a2a.types import Message, Part, Role, SendMessageRequest, TaskState


async def main() -> None:
    async with httpx.AsyncClient(timeout=30) as http:
        card = await A2ACardResolver(http, "http://127.0.0.1:9999").get_agent_card()
        print("found agent:", card.name, [s.id for s in card.skills])

        client = await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http))
        msg = Message(role=Role.ROLE_USER, message_id=str(uuid.uuid4()), parts=[Part(text="hello a2a")])
        async for event in client.send_message(SendMessageRequest(message=msg)):
            if event.HasField("task"):
                task = event.task
                print("state:", TaskState.Name(task.status.state))
                for artifact in task.artifacts:
                    print("artifact", artifact.name, "=", get_artifact_text(artifact))
        await client.close()


asyncio.run(main())
```

Expected output:

```
found agent: upper-agent ['upper']
state: TASK_STATE_COMPLETED
artifact result = HELLO A2A
```

Read the code against the vocabulary: the client **resolved the card**, chose the JSON-RPC interface it advertises, **sent a message** with one text **part**, and received a **task** in a terminal state with one **artifact**.

Note that `send_message` always returns an async iterator of `StreamResponse` objects, even when streaming is off; with `streaming=False` you get exactly one item. Each item holds exactly one of `task`, `message`, `status_update` or `artifact_update`, which you test with `HasField(...)` because these are Protobuf messages.

### 1.6 What the server-side pieces do

```
HTTP request ─▶ JSON-RPC route ─▶ DefaultRequestHandler ─▶ your AgentExecutor.execute(context, queue)
                (create_jsonrpc_   (protocol logic: create      (your logic: read input,
                 routes)            task ids, store tasks,        do the work, enqueue Task,
                                    stream or aggregate events)   status and artifact events)
                                          │
                                          ▼
                                    TaskStore (InMemoryTaskStore / database)
```

- **`AgentExecutor`**: the one class you write. `execute()` receives a `RequestContext` (the incoming message, task id, context id, metadata) and an `EventQueue`. You publish events to the queue. `cancel()` handles cancellation.
- **`TaskUpdater`**: a helper that creates correctly-shaped status and artifact events (`start_work()`, `add_artifact()`, `complete()`, `failed()`, `reject()`, `requires_input()`, `cancel()`).
- **`DefaultRequestHandler`**: implements the protocol methods (send, stream, get task, cancel, ...), consumes your events, stores the task and builds responses. In SDK 1.x it takes the `agent_card` as a constructor argument.
- **`InMemoryTaskStore`**: keeps tasks in a dictionary. Fine for one replica; lost on restart.
- **Route factories**: `create_agent_card_routes(...)` serves the card at the well-known path; `create_jsonrpc_routes(...)` serves the JSON-RPC endpoint; `add_a2a_routes_to_fastapi(...)` mounts them on your FastAPI app (and documents them in `/docs`). You can still add your own routes, such as `/health`.

In SDK 1.x the server enforces one of two event patterns per execution: **message-only** (enqueue exactly one `Message` and stop) or **task lifecycle** (enqueue a `Task` first, then any number of status and artifact updates until a terminal state). Mixing them raises an error. CodeGuardian always uses the task-lifecycle pattern.

---

## Level 2 · Working knowledge (intermediate)

### 2.1 Three ways to wait for a result

| Mode | How | Good for | CodeGuardian |
|---|---|---|---|
| **Synchronous (blocking) request** | `SendMessage`; the server holds the HTTP request until the task reaches a terminal (or interrupted) state, then returns the task | Tasks that finish within an HTTP timeout (seconds to a few minutes) | **Default for all agent calls** (scans are bounded by `SCAN_TIMEOUT_SECONDS`) |
| **Return immediately + poll** | Configuration `return_immediately=true`; the server returns the task in `SUBMITTED`/`WORKING`; the client calls `GetTask` until terminal | Long jobs when you cannot hold connections open | Option for very large full scans |
| **Streaming (SSE)** | `SendStreamingMessage`; the server keeps the HTTP response open and pushes `Task`, `TaskStatusUpdateEvent` and `TaskArtifactUpdateEvent` items as **Server-Sent Events** | Progress reporting, partial results, UIs | Useful for showing scan progress; not needed for the gate |
| **Push notifications** | The client registers a webhook URL for the task; the server `POST`s updates to it | Hours-long tasks, clients that go offline, serverless callers | Not used (the orchestrator is always on) |

With the SDK client, `ClientConfig(streaming=True)` (the default) uses streaming when the card says `capabilities.streaming=true`; otherwise it falls back to a blocking `SendMessage`. Your code reads the same iterator either way, which is convenient.

Streaming changes timeout behaviour: with streaming, the **read timeout** applies between events, so a slow but chatty agent does not time out, while a hung one does. With blocking calls, the read timeout must cover the whole task duration. Section 3.2 returns to this.

### 2.2 Messages, parts and metadata in practice

Build parts according to what you are sending:

```python
from a2a.types import Part

Part(text="Scan the auth module")  # natural language
Part(text='{"files": ["app/db.py"]}', media_type="application/json")  # JSON as text (CodeGuardian's choice)
Part(raw=b"%PDF-1.7 ...", media_type="application/pdf", filename="report.pdf")
Part(url="https://<storage>.blob.core.windows.net/reports/scan-42.html", media_type="text/html")
```

There is also `Part(data=...)` for structured data, built from a `google.protobuf.Value` (the helper `a2a.helpers.new_data_part(dict)` does the conversion). Be aware of a Protobuf detail the SDK documents: **numbers in `data` parts are stored as doubles**, so `start_line: 12` comes back as `12.0`. Pydantic in lax mode accepts `12.0` for an `int` field, but it is an easy source of subtle bugs (and fingerprints computed from `str(12.0)` would differ). CodeGuardian therefore sends Pydantic JSON as a **text part with `media_type="application/json"`**: the bytes on the wire are exactly what `model_dump_json()` produced, and `model_validate_json()` on the other side gives back identical models.

**Metadata** is a free-form key/value map on messages, tasks, artifacts and the send request. CodeGuardian puts two keys on every message:

```python
metadata = {"skill": "scan_files", "scan_id": "scan-42"}
```

- `skill` tells the executor which skill to run. A2A does not route by skill id on its own; skills on the card are advertisements, and the server decides what to do with a message. Using an explicit metadata key makes the dispatch deterministic, instead of letting an LLM infer intent from text.
- `scan_id` is the correlation id required by CLAUDE.md. The server puts it in `common.logging.scan_id_var` so every log line carries it, and on spans (Skill 3).

On the server, read message metadata with Protobuf's JSON helper:

```python
from google.protobuf.json_format import MessageToDict

meta = MessageToDict(context.message.metadata) if context.message else {}
```

`context.metadata` (in SDK 1.x) returns the metadata of the **send request** rather than the message, already converted to a dict. CodeGuardian reads both and lets message metadata win.

### 2.3 Artifacts

An artifact is the deliverable. It has an `artifact_id`, a `name`, optional `description` and `metadata`, and parts. Large outputs can be streamed in chunks (`append=True` for later chunks, `last_chunk=True` on the final one). Rules of thumb:

- Use **one artifact per logical output** with a stable `name` the client can look up (`scan_result`, `validated_findings`, `report`, `report_validation`, `gate_decision`).
- Keep artifacts **reasonably small**. For CodeGuardian, findings JSON for a scan is kilobytes to a few megabytes. The HTML/PDF report itself should go to Blob Storage, with only its URL in the artifact (`Part(url=...)`), so you do not push megabytes through every hop.
- The final `Task` returned to a blocking client contains all artifacts in `task.artifacts`.

### 2.4 Contexts, multi-turn and input-required

A task can pause in `INPUT_REQUIRED` and wait for the client to send another message with the same `task_id`. That is how conversational agents ask clarifying questions. CodeGuardian agents never do this: their inputs are fully specified by the orchestrator, and a question from an agent would be a reason to fail. Human-in-the-loop in CodeGuardian lives in the **orchestrator's LangGraph** (`human_review` interrupt, Phase 10 Skill 3), not inside agents, because the audit record and the gate decision belong in one place.

### 2.5 Cancellation

`CancelTask` asks the server to stop a task. Your executor's `cancel()` is called; it should stop work (for example by setting a flag the `execute()` loop checks, or cancelling an `asyncio.Task`) and emit a `CANCELED` status. CodeGuardian cancels a scanner task when the orchestrator's global timeout fires, so that the scanner stops spending tokens on a scan that has already failed closed.

### 2.6 The agent card in the SDK, with security

**(version-sensitive)** The SDK types mirror the JSON from 1.2. Security schemes are declared like this:

```python
from a2a.types import AgentCard, HTTPAuthSecurityScheme, SecurityRequirement, SecurityScheme, StringList

card = AgentCard(
    # ... name, description, version, interfaces, skills ...
    security_schemes={
        "entra": SecurityScheme(
            http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="bearer", bearer_format="JWT")
        )
    },
    security_requirements=[SecurityRequirement(schemes={"entra": StringList(list=[])})],
)
```

Declaring security on the card is **documentation for clients**; it does not enforce anything. Enforcement is your server's job (token validation middleware, Skill 3). The SDK's client-side `AuthInterceptor` can read these schemes and attach a bearer token from a `CredentialService`; CodeGuardian uses a plain `httpx.Auth` instead, which works regardless of SDK version (Skill 3).

The card can also be **signed** (`signatures` field, JWS) so clients can verify it was not tampered with in transit or by a compromised proxy, and an agent can offer an **extended card** with more detail to authenticated clients only.

### 2.7 Transports

| Binding | Wire | Notes |
|---|---|---|
| `JSONRPC` | JSON-RPC 2.0 over HTTP POST; SSE for streaming | The most widely supported; CodeGuardian uses this |
| `HTTP+JSON` | REST-style resources (`POST .../message:send`) | Created with `create_rest_routes(...)` |
| `GRPC` | Protocol Buffers over HTTP/2 | Needs the `grpc` extra; efficient for high volume |

A server can expose several bindings at once (several `AgentInterface` entries on the card); the client picks the first one it supports, or its preferred one (`ClientConfig.supported_protocol_bindings`).

### 2.8 Calling A2A from LangGraph

The LangGraph node does not care about A2A details. It calls a small function that returns Pydantic models or raises. The LangGraph state and routing from Phase 8 stay the same; only the node bodies change from in-process function calls to A2A calls:

```python
# Phase 8 (in-process)
findings = await scanner_agent.run(ScanFilesInput(...))

# Phase 9 (A2A)
result = await agents.scanner.call("scan_files", ScanFilesInput(...), ScanOutput)
```

This is the payoff of keeping agent logic pure in `agent.py` (step 1 of the `a2a-agent-service` skill): the A2A layer is a thin adapter on both sides.

---

## Level 3 · Production depth (advanced)

### 3.1 Treat every remote agent's output as untrusted input

An A2A response is data from another process that may have been given a malicious repository to read. A prompt injection inside scanned code could make the scanner's LLM emit odd output. Therefore the orchestrator must:

- **validate every artifact against the Pydantic model** (`ScanOutput.model_validate_json`) and treat a validation error as a failed call (fail closed);
- never execute or `eval` anything from an artifact, never follow URLs from an artifact except to your own Blob container;
- never let free text from a task status message drive control flow. Route on `task.status.state` and validated models only.

The same holds in the other direction: the agent validates its inputs and **rejects** anything that does not match the schema or exceeds budgets (`MAX_FILES`), without echoing the bad input back in the rejection message (it might contain secrets or injection text that ends up in logs).

### 3.2 Timeouts: there are several, and they must nest

```
global scan timeout (SCAN_TIMEOUT_SECONDS = 600, LangGraph level, Phase 8)
 └─ per-agent call budget (asyncio.timeout around the whole A2A call)        e.g. 180 s
     └─ httpx timeouts: connect (5 s), read (> expected task time), write, pool
         └─ server-side work: MCP tool timeouts, AOAI request timeouts, scanner timeouts
```

Principles:

- **Inner timeouts must be shorter than outer ones**, otherwise the outer fires first and you lose the precise error.
- The **connect timeout** should be short (a few seconds): an unreachable agent should fail fast so the single retry has time to run.
- For blocking calls, the **read timeout** must exceed the agent's realistic task time. Wrap the call in `asyncio.timeout(...)` as the authoritative per-call budget; it covers everything including card resolution.
- Two attempts must fit in the remaining global budget. If the scan has 100 s left, do not start an attempt with a 180 s budget; use `min(per_call_budget, remaining_global_budget)`.

### 3.3 Retries: exactly once, and only when it can help

The project rule is **retry once, then fail closed**. "Once" is deliberate: unlimited retries hide outages, multiply LLM costs and can blow the PR-gate latency target (< 5 minutes).

| Failure | Retry? | Why |
|---|---|---|
| Connection refused / DNS failure | Yes | The container may be restarting |
| Timeout | Yes | Transient overload |
| HTTP 502/503/504 | Yes | Transient upstream issue |
| Task `FAILED` | Yes | Maybe an AOAI 429 or MCP hiccup |
| Task `REJECTED` | **No** | Same input will be rejected again |
| HTTP 401/403 | **No** | Configuration problem; retrying only adds noise |
| Artifact fails Pydantic validation | **No**, fail closed | Contract broken; investigate |
| JSON-RPC error "method not found" / version mismatch | **No** | Deployment mismatch |

Add a short **jittered backoff** (for example 1–2 s random) between the attempts so that many concurrent scans do not retry in lockstep.

**Idempotency:** a retry can execute the same work twice if the first attempt actually reached the agent and only the response was lost. For the scanner, validator and report agents this is harmless (they are read-only with respect to the outside world). For `publish_result`, which writes a check run and review to GitHub, it is not: a duplicate review would be posted. Make side-effecting skills idempotent with a key (for example `scan_id + head_sha`): the pr-gate agent checks "have I already published for this key?" before writing. Phase 10 Skill 2 covers this for check runs.

### 3.4 Task stores and scaling

`InMemoryTaskStore` keeps tasks in the memory of one process. With one replica and blocking calls, that is fine: the task lives only for the duration of the request. It breaks when:

- you scale an agent to several replicas **and** use polling or `SubscribeToTask`: the `GetTask` may hit a replica that never saw the task;
- the replica restarts during a task.

Production options: a database-backed task store (the SDK ships SQL-based stores as optional extras; check the SDK docs for your version), sticky sessions, or keeping calls blocking so tasks never need to outlive a request. CodeGuardian uses blocking calls with in-memory stores, and the orchestrator's LangGraph checkpointer is the durable source of truth.

### 3.5 Versioning and compatibility

- Put a `version` on every card and bump it when a skill's input or output model changes.
- Make **additive** changes to Pydantic models (new optional fields) so older callers keep working; the shared `common.models.Finding` is the contract everywhere, and changing it affects all agents at once (see the `finding-schema` skill).
- Pin `a2a-sdk` to the same version in all services; mixed SDK versions can disagree on protocol version (the SDK can serve 0.3-compatible endpoints with `enable_v0_3_compat=True` if you must interoperate).
- The orchestrator can check `card.version` and skill ids at startup and refuse to start if a required skill is missing. That turns a deployment mismatch into a clear startup error instead of a runtime failure in the middle of a PR scan.

### 3.6 Observability hooks

Every A2A call is an HTTP request, so the OpenTelemetry instrumentation in Skill 3 traces it automatically (client span in the orchestrator, server span in the agent, linked by the `traceparent` header). Add attributes with business meaning: `codeguardian.scan_id`, `a2a.skill`, `a2a.task_id`, `a2a.task_state`, `codeguardian.findings_count`. Log one structured line per call with the outcome and duration. These become the dashboard metrics in Phase 13 (validator rejection rate, duration per agent).

### 3.7 Testing strategy

1. **Unit-test `agent.py`** without any A2A: plain `async def run(input) -> output` with fakes for MCP and the LLM.
2. **Contract-test the executor in-process**: mount the FastAPI app on an `httpx.ASGITransport` and call it with the real SDK client. No network, no Docker, real protocol (example in Level 4).
3. **Test the client's failure logic** with fakes: a fake transport that times out once then succeeds (expect success on attempt 2), always times out (expect `AgentCallError`), returns `REJECTED` (expect no retry), returns an invalid artifact (expect fail closed).
4. **End-to-end in Compose**: the Phase 9 checkpoint, plus the stop/pause drill.

### 3.8 Cost

A2A itself is cheap: a few kilobytes of JSON per hop. The costs it can multiply are LLM calls: a retry of the scanner repeats its LLM work. Keep retries to one, cancel tasks on global timeout, and log `tokens_used` in each agent's result metadata so you can attribute cost per hop (Phase 13).

---

## Level 4 · Applying it in CodeGuardian

You will build the scanner-agent as an A2A service and the orchestrator's A2A client, following `.claude/skills/a2a-agent-service/SKILL.md`. The other four agents follow the same template with their own skills.

### 4.1 Files to create (you will build this)

```
services/scanner_agent/
  __init__.py          (exists)
  agent.py             pure logic: input/output models, scan_files(), scan_diff()
  a2a_server.py        agent card + ScannerExecutor
  main.py              FastAPI app: /health, A2A routes, auth + tracing (Skill 3)
  requirements.txt     pinned
  Dockerfile           from Skill 1
services/orchestrator/
  a2a_client.py        A2AAgentClient with timeout -> retry once -> fail closed
  agents.py            one client per agent, built from settings
tests/
  test_scanner_a2a.py  in-process contract test
  test_a2a_client.py   failure-handling tests
```

### 4.2 `services/scanner_agent/agent.py`: pure logic

Keep A2A out of this file. It exposes typed inputs, typed outputs and async functions. The bodies call the scanner you built in Phase 5.

```python
"""Scanner agent logic. No A2A here: unit-testable on its own."""

from __future__ import annotations

from pydantic import BaseModel, Field

from common.config import get_settings
from common.models import Finding


class ScanFilesInput(BaseModel):
    scan_id: str = Field(min_length=1, max_length=100)
    repo: str = Field(min_length=1, description="owner/name or clone URL already prepared by repo-mcp")
    ref: str = Field(min_length=1)
    files: list[str] = Field(min_length=1)


class ScanDiffInput(BaseModel):
    scan_id: str = Field(min_length=1, max_length=100)
    repo: str
    pr_number: int = Field(ge=1)
    head_sha: str = Field(pattern=r"^[0-9a-f]{7,40}$")
    files: list[str] = Field(min_length=1)
    diff: str = Field(description="Unified diff from github-mcp; untrusted data")


class ScanOutput(BaseModel):
    findings: list[Finding]
    files_scanned: int
    truncated: bool = False  # True when MAX_FILES cut the input


class InputRejected(ValueError):
    """Input is valid JSON but violates a budget or rule. Maps to A2A REJECTED."""


def _enforce_budget(files: list[str]) -> tuple[list[str], bool]:
    max_files = get_settings().max_files
    if len(files) > 10 * max_files:
        raise InputRejected(f"too many files: {len(files)} (limit {max_files})")
    return files[:max_files], len(files) > max_files


async def scan_files(inp: ScanFilesInput) -> ScanOutput:
    files, truncated = _enforce_budget(inp.files)
    findings = await _run_scanner(inp.repo, inp.ref, files)
    return ScanOutput(findings=findings, files_scanned=len(files), truncated=truncated)


async def scan_diff(inp: ScanDiffInput) -> ScanOutput:
    files, truncated = _enforce_budget(inp.files)
    findings = await _run_scanner(inp.repo, inp.head_sha, files, diff=inp.diff)
    return ScanOutput(findings=findings, files_scanned=len(files), truncated=truncated)


async def _run_scanner(repo: str, ref: str, files: list[str], diff: str | None = None) -> list[Finding]:
    """Call the Phase 5 scanner (static analysers via analysis-mcp + LLM explanation with RAG)."""
    from services.scanner_agent.scanner import run_scan  # your Phase 5 implementation

    return await run_scan(repo=repo, ref=ref, files=files, diff=diff)
```

`services.scanner_agent.scanner.run_scan` stands for whatever you named your Phase 5 entry point. Adapt the import.

### 4.3 `services/scanner_agent/a2a_server.py`: card and executor **(version-sensitive)**

```python
"""A2A wrapper for the scanner agent: agent card + executor."""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from google.protobuf.json_format import MessageToDict
from pydantic import BaseModel, ValidationError

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    Message,
    Part,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    Task,
    TaskState,
    TaskStatus,
)
from common.logging import scan_id_var
from services.scanner_agent import agent

log = logging.getLogger("scanner_agent.a2a")
JSON = "application/json"
AGENT_VERSION = "0.9.0"


@dataclass(frozen=True)
class SkillHandler:
    input_model: type[BaseModel]
    fn: Callable[[BaseModel], Awaitable[BaseModel]]


HANDLERS: dict[str, SkillHandler] = {
    "scan_files": SkillHandler(agent.ScanFilesInput, agent.scan_files),
    "scan_diff": SkillHandler(agent.ScanDiffInput, agent.scan_diff),
}


def build_agent_card() -> AgentCard:
    public_url = os.environ.get("A2A_PUBLIC_URL", "http://localhost:8201").rstrip("/")
    return AgentCard(
        name="scanner-agent",
        description=(
            "CodeGuardian Repo Scanner. Combines static-analysis evidence with LLM reasoning and "
            "returns findings as CodeGuardian Finding JSON. Repository content is treated as data."
        ),
        version=AGENT_VERSION,
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        skills=[
            AgentSkill(
                id="scan_files",
                name="Scan files",
                description="Input: ScanFilesInput JSON. Output artifact 'scan_result': ScanOutput JSON (list[Finding]).",
                tags=["codeguardian", "security", "sast"],
                input_modes=[JSON],
                output_modes=[JSON],
            ),
            AgentSkill(
                id="scan_diff",
                name="Scan a pull-request diff",
                description="Input: ScanDiffInput JSON. Output artifact 'scan_result': ScanOutput JSON (list[Finding]).",
                tags=["codeguardian", "security", "pull-request"],
                input_modes=[JSON],
                output_modes=[JSON],
            ),
        ],
        supported_interfaces=[
            AgentInterface(
                protocol_binding="JSONRPC", protocol_version="1.0", url=f"{public_url}/a2a/jsonrpc"
            )
        ],
        security_schemes={
            "entra": SecurityScheme(
                http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="bearer", bearer_format="JWT")
            )
        },
        security_requirements=[SecurityRequirement(schemes={"entra": StringList(list=[])})],
    )


def _metadata(context: RequestContext) -> dict:
    meta = dict(context.metadata or {})
    if context.message is not None:
        meta.update(MessageToDict(context.message.metadata))
    return meta


def _json_payload(message: Message) -> str:
    for part in message.parts:
        if part.HasField("text") and part.media_type in ("", JSON):
            return part.text
    raise ValueError("no JSON text part in message")


class ScannerExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        msg, task_id, context_id = context.message, context.task_id, context.context_id
        if msg is None or not task_id or not context_id:
            return

        await event_queue.enqueue_event(
            Task(
                id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                history=[msg],
            )
        )
        updater = TaskUpdater(event_queue=event_queue, task_id=task_id, context_id=context_id)

        meta = _metadata(context)
        token = scan_id_var.set(str(meta.get("scan_id") or "") or None)
        try:
            skill = meta.get("skill")
            handler = HANDLERS.get(skill)  # type: ignore[arg-type]
            if handler is None:
                await updater.reject(updater.new_agent_message([Part(text="unknown or missing skill")]))
                return
            try:
                payload = handler.input_model.model_validate_json(_json_payload(msg))
            except (ValidationError, ValueError) as exc:
                # Do not echo the input back: it may contain secrets or injected text.
                log.warning(
                    "rejecting %s: invalid input (%d errors)", skill, getattr(exc, "error_count", lambda: 1)()
                )
                await updater.reject(updater.new_agent_message([Part(text="input failed schema validation")]))
                return

            await updater.start_work()
            log.info("skill %s started", skill)
            try:
                result = await handler.fn(payload)
            except agent.InputRejected as exc:
                await updater.reject(updater.new_agent_message([Part(text=str(exc))]))
                return

            await updater.add_artifact(
                parts=[Part(text=result.model_dump_json(), media_type=JSON)],
                name="scan_result",
                last_chunk=True,
            )
            await updater.complete()
            log.info("skill %s completed", skill)
        except Exception:
            log.exception("skill failed")
            await updater.failed(updater.new_agent_message([Part(text="internal error; see agent logs")]))
        finally:
            scan_id_var.reset(token)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue=event_queue, task_id=context.task_id or "", context_id=context.context_id or ""
        )
        await updater.cancel()
```

Design notes:

- **Explicit dispatch table** (`HANDLERS`): the skill id from metadata selects a function. No LLM decides which skill runs.
- **Validate, then start work.** Invalid input is `REJECTED` before the task ever becomes `WORKING`, so the client knows not to retry.
- **Generic error text** on failure. The details go to the agent's logs (tagged with `scan_id`), not to the caller.
- **`scan_id_var`** from `common/logging.py` is set for the duration of the task, so every log line inside the scanner, including those from MCP client calls, carries the correlation id.
- Cancellation here only reports `CANCELED`; to really stop work, keep a dict of `asyncio.Task`s per `task_id` and cancel the right one.

### 4.4 `services/scanner_agent/main.py`: the FastAPI app **(version-sensitive)**

```python
"""scanner-agent service: FastAPI + A2A. Run locally: uvicorn services.scanner_agent.main:app --port 8201"""

from __future__ import annotations

from fastapi import FastAPI

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from common.config import get_settings
from common.logging import setup_logging
from services.scanner_agent.a2a_server import ScannerExecutor, build_agent_card

setup_logging(get_settings().log_level)

card = build_agent_card()
handler = DefaultRequestHandler(
    agent_executor=ScannerExecutor(), task_store=InMemoryTaskStore(), agent_card=card
)

app = FastAPI(title="scanner-agent", version=card.version)
add_a2a_routes_to_fastapi(
    app,
    agent_card_routes=create_agent_card_routes(agent_card=card),
    jsonrpc_routes=create_jsonrpc_routes(request_handler=handler, rpc_url="/a2a/jsonrpc"),
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# Skill 3 adds here: install_inbound_auth(app, "scanner-agent") and install_tracing(app, "scanner-agent")
```

Run it on Windows (with your venv active and `az login` done, so the Phase 5 scanner can reach Azure):

```powershell
$env:A2A_PUBLIC_URL = "http://localhost:8201"
uvicorn services.scanner_agent.main:app --port 8201
Invoke-RestMethod http://localhost:8201/.well-known/agent-card.json | Select-Object name, version
```

#### Why `A2A_PUBLIC_URL` matters

The card tells clients where to send requests. The client does not reuse the URL it fetched the card from; it uses the interface URL **inside** the card. If the scanner advertises `http://localhost:8201/a2a/jsonrpc` while running in Compose, the orchestrator container will send requests to its own localhost and fail. So each environment sets the URL that **callers** can reach:

| Environment | `A2A_PUBLIC_URL` for the scanner |
|---|---|
| Running on Windows directly | `http://localhost:8201` |
| Docker Compose | `http://scanner-agent:8000` (set in `docker-compose.yml`, Skill 1) |
| Azure Container Apps | `https://scanner-agent.internal.<env-domain>` (internal FQDN, Phase 12) |

A consequence: when the stack runs in Compose, fetching the card from Windows works (`localhost:8201` is published), but a client on Windows that uses the card will try `scanner-agent:8000`, which Windows cannot resolve. Test from inside the network (`docker compose exec orchestrator ...`) or temporarily run the agent on the host.

### 4.5 `services/orchestrator/a2a_client.py`: timeout → retry once → fail closed **(version-sensitive)**

```python
"""A2A client for CodeGuardian agents: timeout -> retry once -> fail closed."""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, create_client
from a2a.types import Message, Part, Role, SendMessageRequest, Task, TaskState

log = logging.getLogger("orchestrator.a2a")
JSON = "application/json"
OutT = TypeVar("OutT", bound=BaseModel)


class AgentCallError(RuntimeError):
    """The agent call failed after the allowed attempts. Callers must fail closed."""

    def __init__(self, agent: str, skill: str, reason: str, retryable: bool) -> None:
        super().__init__(f"{agent}.{skill} failed: {reason}")
        self.agent, self.skill, self.reason, self.retryable = agent, skill, reason, retryable


class A2AAgentClient:
    def __init__(
        self,
        name: str,
        base_url: str,
        *,
        call_timeout_s: float,
        auth: httpx.Auth | None = None,
        max_attempts: int = 2,  # = one retry. Do not raise without a design review.
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.call_timeout_s = call_timeout_s
        self.max_attempts = max_attempts
        self._http = httpx.AsyncClient(
            auth=auth,
            timeout=httpx.Timeout(connect=5.0, read=call_timeout_s, write=30.0, pool=5.0),
        )
        self._client = None  # created lazily from the agent card

    async def _get_client(self):
        if self._client is None:
            card = await A2ACardResolver(self._http, self.base_url).get_agent_card()
            self._client = await create_client(
                card, client_config=ClientConfig(streaming=False, httpx_client=self._http)
            )
        return self._client

    async def call(
        self,
        skill: str,
        payload: BaseModel,
        output_model: type[OutT],
        *,
        scan_id: str,
        deadline: float | None = None,  # time.monotonic() value of the global scan deadline
    ) -> OutT:
        last: AgentCallError | None = None
        for attempt in range(1, self.max_attempts + 1):
            budget = self.call_timeout_s
            if deadline is not None:
                budget = min(budget, deadline - time.monotonic())
            if budget <= 1:
                raise AgentCallError(self.name, skill, "global scan deadline reached", retryable=False)

            started = time.monotonic()
            try:
                async with asyncio.timeout(budget):
                    result = await self._call_once(skill, payload, output_model, scan_id)
                log.info(
                    "a2a %s.%s ok attempt=%d %.1fs", self.name, skill, attempt, time.monotonic() - started
                )
                return result
            except AgentCallError as exc:
                last = exc
            except TimeoutError:
                last = AgentCallError(self.name, skill, f"timeout after {budget:.0f}s", retryable=True)
            except (httpx.TransportError, A2AClientError) as exc:
                last = AgentCallError(self.name, skill, f"transport: {type(exc).__name__}", retryable=True)
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                last = AgentCallError(self.name, skill, f"http {code}", retryable=code in (502, 503, 504))

            self._client = None  # re-resolve the card on the next attempt
            log.warning("a2a %s.%s attempt=%d failed: %s", self.name, skill, attempt, last.reason)
            if not last.retryable or attempt == self.max_attempts:
                break
            await asyncio.sleep(1 + random.random())  # jittered backoff before the single retry

        assert last is not None
        raise last  # the graph node turns this into state["errors"] and routes to `fail`

    async def _call_once(
        self, skill: str, payload: BaseModel, output_model: type[OutT], scan_id: str
    ) -> OutT:
        client = await self._get_client()
        message = Message(
            role=Role.ROLE_USER,
            message_id=str(uuid.uuid4()),
            context_id=scan_id,
            parts=[Part(text=payload.model_dump_json(), media_type=JSON)],
            metadata={"skill": skill, "scan_id": scan_id},
        )
        task: Task | None = None
        async for event in client.send_message(SendMessageRequest(message=message)):
            if event.HasField("task"):
                task = event.task
            elif event.HasField("message"):
                raise AgentCallError(self.name, skill, "agent replied with a message, expected a task", False)
        if task is None:
            raise AgentCallError(self.name, skill, "no task in response", retryable=True)

        state = task.status.state
        if state == TaskState.TASK_STATE_REJECTED:
            raise AgentCallError(self.name, skill, "rejected by agent", retryable=False)
        if state != TaskState.TASK_STATE_COMPLETED:
            raise AgentCallError(self.name, skill, f"task ended in {TaskState.Name(state)}", retryable=True)

        for artifact in task.artifacts:
            for part in artifact.parts:
                if part.HasField("text") and part.media_type == JSON:
                    try:
                        return output_model.model_validate_json(part.text)
                    except ValidationError:
                        raise AgentCallError(
                            self.name, skill, "artifact failed schema validation", False
                        ) from None
        raise AgentCallError(self.name, skill, "no JSON artifact", retryable=False)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
        await self._http.aclose()
```

Read it as a decision procedure:

1. Compute the attempt's budget (never past the global scan deadline).
2. Try once inside `asyncio.timeout`. Success requires `COMPLETED` **and** an artifact that validates against the expected Pydantic model.
3. On a retryable failure, back off 1–2 s and try exactly once more. On a non-retryable failure (rejected, schema mismatch, 401/403), stop immediately.
4. After the last attempt, raise `AgentCallError`. There is no code path that returns "empty findings" on failure: an empty list would look like a clean PR and the gate would approve it. **That is the core of fail closed.**

> **SDK exception names (version-sensitive).** `A2AClientError` and `A2AClientTimeoutError` are exported by `a2a.client` in SDK 1.x. Depending on the version and transport, some HTTP errors surface as `httpx` exceptions instead. Catching both, as above, is deliberately belt-and-braces. Verify by running the failure drill.

### 4.6 `services/orchestrator/agents.py` and a graph node (you will build this)

```python
"""One A2A client per agent, built from Appendix B settings."""

from __future__ import annotations

from dataclasses import dataclass

from common.config import get_settings
from services.orchestrator.a2a_client import A2AAgentClient
from common.service_auth import outbound_auth  # Skill 3: bearer token for the target agent


@dataclass
class Agents:
    scanner: A2AAgentClient
    validator: A2AAgentClient
    report: A2AAgentClient
    report_validator: A2AAgentClient
    pr_gate: A2AAgentClient


def build_agents() -> Agents:
    s = get_settings()
    per_call = min(300, s.scan_timeout_seconds // 2)  # two attempts must fit in the scan budget
    mk = lambda name, url: A2AAgentClient(name, url, call_timeout_s=per_call, auth=outbound_auth(name))  # noqa: E731
    return Agents(
        scanner=mk("scanner-agent", s.scanner_a2a_url),
        validator=mk("validator-agent", s.validator_a2a_url),
        report=mk("report-agent", s.report_a2a_url),
        report_validator=mk("report-validator-agent", s.report_validator_a2a_url),
        pr_gate=mk("pr-gate-agent", s.prgate_a2a_url),
    )
```

For the failure drill you want a shorter per-call budget than five minutes. Add an optional setting such as `a2a_call_timeout_seconds: int = 0` (0 = derive from `SCAN_TIMEOUT_SECONDS`) to `common/config.py` and `.env.example` when you build this, and set it to `20` in your local `.env` while testing.

The scan node in `services/orchestrator/graph.py` changes from an in-process call to:

```python
from services.orchestrator.a2a_client import AgentCallError
from services.scanner_agent.agent import ScanFilesInput, ScanOutput  # shared models only, no logic


async def scan(state: ScanState) -> dict:
    try:
        out = await AGENTS.scanner.call(
            "scan_files",
            ScanFilesInput(
                scan_id=state["scan_id"], repo=state["repo"], ref=state["ref"], files=state["file_inventory"]
            ),
            ScanOutput,
            scan_id=state["scan_id"],
            deadline=state["deadline"],
        )
    except AgentCallError as exc:
        return {"errors": [f"scan: {exc.reason}"]}  # router sends this to `fail`
    return {"candidate_findings": out.findings}
```

Importing `ScanFilesInput`/`ScanOutput` from `services.scanner_agent.agent` couples the orchestrator image to the scanner package. Two clean alternatives: move the I/O models to `common/contracts.py` (recommended once all five agents exist), or copy only the model module into the orchestrator image. Either way the **models are shared, the logic is not**.

The router after `scan` (Phase 8) must send the run to `fail` whenever `errors` is non-empty. In PR mode, `fail` leads to a failing check run with the error reason (Phase 10).

### 4.7 In-process contract test (you will build this)

```python
# tests/test_scanner_a2a.py  (version-sensitive: SDK client API)
import httpx
import pytest

from common.models import Category, Finding, Severity
from services.orchestrator.a2a_client import A2AAgentClient, AgentCallError
from services.scanner_agent import agent
from services.scanner_agent.agent import ScanFilesInput, ScanOutput

pytestmark = pytest.mark.asyncio


@pytest.fixture
def scanner_app(monkeypatch):
    monkeypatch.setenv("A2A_PUBLIC_URL", "http://scanner-agent:8000")

    async def fake_run_scanner(repo, ref, files, diff=None):
        return [
            Finding(
                id="F1",
                category=Category.VULNERABILITY,
                severity=Severity.CRITICAL,
                title="SQL injection",
                file_path="app/db.py",
                start_line=12,
                end_line=12,
                evidence='cur.execute("SELECT * FROM u WHERE id=" + uid)',
                explanation="String-built SQL.",
                rule_id="bandit:B608",
                cwe="CWE-89",
                suggested_fix="Use parameters.",
            )
        ]

    monkeypatch.setattr(agent, "_run_scanner", fake_run_scanner)
    from services.scanner_agent.main import app

    return app


def client_for(app) -> A2AAgentClient:
    c = A2AAgentClient("scanner-agent", "http://scanner-agent:8000", call_timeout_s=10)
    c._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://scanner-agent:8000")
    return c


async def test_scan_files_round_trip(scanner_app):
    c = client_for(scanner_app)
    out = await c.call(
        "scan_files",
        ScanFilesInput(scan_id="s1", repo="o/r", ref="main", files=["app/db.py"]),
        ScanOutput,
        scan_id="s1",
    )
    assert out.findings[0].cwe == "CWE-89"
    assert out.findings[0].start_line == 12  # still an int: JSON text part, not a data part


async def test_unknown_skill_is_rejected_without_retry(scanner_app):
    c = client_for(scanner_app)
    with pytest.raises(AgentCallError) as err:
        await c.call(
            "delete_repo",
            ScanFilesInput(scan_id="s1", repo="o/r", ref="main", files=["a.py"]),
            ScanOutput,
            scan_id="s1",
        )
    assert err.value.retryable is False
```

`httpx.ASGITransport` routes requests straight into the FastAPI app in memory, so the test exercises the real JSON-RPC routes, request handler, executor and client without Docker. (If you have already added the auth middleware from Skill 3, configure the test to send a valid internal token.)

### 4.8 Checkpoint walk-through

With all five agents built on this template and the stack running in Compose:

1. `POST http://localhost:8000/scans` with a repository and ref.
2. Watch `docker compose logs -f`: you see `a2a scanner-agent.scan_files ok`, then validator, report and report-validator lines, all with the same `scan_id`.
3. The orchestrator's graph contains no direct imports of agent logic, only A2A calls.
4. Run the stop/pause drill from Skill 1 §4.8; Skill 3 automates it.

---

## Hands-on exercises

### Exercise 1 (warm-up): read real cards

**Goal:** run the `hello_server.py` lab and fetch its card with PowerShell. Identify the interface URL, protocol binding, protocol version and skills.

**You're done when** you can explain why a client uses the interface URL from the card instead of the URL it fetched the card from.

<details><summary>Solution sketch</summary>

`Invoke-RestMethod http://127.0.0.1:9999/.well-known/agent-card.json | ConvertTo-Json -Depth 6`. The card is the agent's own statement of where its endpoint lives and which bindings it speaks; the endpoint can be on a different path, host or protocol (gRPC on another port) than the card. Proxies and gateways can also serve cards for agents behind them.
</details>

### Exercise 2: states by hand

**Goal:** change `UpperExecutor` so that input containing the word `fail` ends in `FAILED` and empty input ends in `REJECTED`. Print the final state in the client.

**You're done when** the client prints `TASK_STATE_FAILED`, `TASK_STATE_REJECTED` and `TASK_STATE_COMPLETED` for the three inputs.

<details><summary>Solution sketch</summary>

Before `start_work()`: `if not text.strip(): await updater.reject(); return`. After `start_work()`: `if "fail" in text: await updater.failed(updater.new_agent_message([Part(text="asked to fail")])); return`. Rejection before work starts tells the client that retrying is pointless.
</details>

### Exercise 3: streaming

**Goal:** make the hello agent emit three progress status messages (`updater.update_status(TaskState.TASK_STATE_WORKING, message=...)` with `asyncio.sleep(1)` between them) and switch the client to `ClientConfig(streaming=True)`. Print every event type as it arrives.

**You're done when** the client prints a `task` event, several `status_update` events, an `artifact_update` and a final completed status, about one second apart.

<details><summary>Solution sketch</summary>

In the client loop, check `event.HasField("status_update")` and print `TaskState.Name(event.status_update.status.state)`; check `artifact_update` and print `get_artifact_text(event.artifact_update.artifact)`. Streaming requires `capabilities.streaming=True` on the card, otherwise the client falls back to a blocking call.
</details>

### Exercise 4: JSON over text parts versus data parts

**Goal:** send `{"start_line": 12}` once as a `Part(text=..., media_type="application/json")` and once as a data part (`a2a.helpers.new_data_part({...})`). Echo it back and print the Python type of `start_line` on the client.

**You're done when** you have observed `int` for the text part and `float` for the data part, and can explain why CodeGuardian chose text parts.

<details><summary>Solution sketch</summary>

Data parts are `google.protobuf.Value`, which stores all numbers as doubles. Text parts carry the exact JSON produced by Pydantic, so `model_validate_json` reconstructs identical models and fingerprints stay stable.
</details>

### Exercise 5 (project): the scanner as an A2A service

**Goal:** implement `services/scanner_agent/agent.py`, `a2a_server.py` and `main.py` from Level 4 and run it on port 8201.

**You're done when** the card lists `scan_files` and `scan_diff`, the in-process contract test passes, and a call with an unknown skill ends in `REJECTED` without a retry.

<details><summary>Solution sketch</summary>

Follow sections 4.2–4.4 and 4.7. Run `pytest tests/test_scanner_a2a.py -q`. If the test hangs, check that the executor always reaches a terminal state (every branch calls `complete`, `failed` or `reject`).
</details>

### Exercise 6 (project): the failure-handling client

**Goal:** implement `A2AAgentClient` and write tests that prove: (a) one timeout then success returns the result after 2 attempts; (b) two timeouts raise `AgentCallError`; (c) a rejected task makes exactly 1 attempt; (d) an artifact that is not valid `ScanOutput` raises without retry.

**Hints:** monkeypatch `_call_once` with a fake that counts calls and raises or returns according to a script; use a small `call_timeout_s` and patch `asyncio.sleep` to return immediately.

**You're done when** all four tests pass in under a second.

<details><summary>Solution sketch</summary>

```python
async def test_timeout_then_success(monkeypatch):
    c = A2AAgentClient("x", "http://x", call_timeout_s=0.2)
    calls = {"n": 0}

    async def fake(skill, payload, out, scan_id):
        calls["n"] += 1
        if calls["n"] == 1:
            await asyncio.sleep(1)  # exceeds the 0.2 s budget
        return ScanOutput(findings=[], files_scanned=1)

    monkeypatch.setattr(c, "_call_once", fake)
    monkeypatch.setattr(
        "services.orchestrator.a2a_client.asyncio.sleep", _instant_sleep_after_first
    )  # or patch random backoff
    ...
```
Simplest: patch `random.random` to return 0 and keep the 1 s backoff, or factor the backoff into an injectable `sleep` parameter. Assert `calls["n"] == 2` for (a) and (b), `== 1` for (c) and (d).
</details>

### Exercise 7 (project): all five agents and the checkpoint

**Goal:** wrap the validator, report, report-validator and pr-gate agents with the same template (skills from the `a2a-agent-service` skill table), switch every graph node to A2A, and run a full scan in Compose.

**You're done when** a scan request travels orchestrator → scanner → validator → report → report-validator using A2A only, the logs of all five services contain the same `scan_id`, and `docker compose stop validator-agent` makes the scan end in `fail` after exactly two attempts.

<details><summary>Solution sketch</summary>

Each agent gets its own `HANDLERS` table and artifact name. The pr-gate agent's `publish_result` must be idempotent (key = `scan_id` + `head_sha`) because the client may retry it. Grep the orchestrator for imports of `agent.py` logic functions: there should be none, only model imports.
</details>

---

## Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ImportError: cannot import name 'A2AStarletteApplication'` (or `TextPart`) | Code written for SDK 0.2/0.3, SDK 1.x installed | Use route factories and `Part(text=...)`; read the SDK migration guide |
| Client fails with connection error to `localhost` even though the card loaded | The card advertises a URL the caller cannot reach | Set `A2A_PUBLIC_URL` per environment |
| `404` on `/.well-known/agent.json` | Old path | Use `/.well-known/agent-card.json` |
| `InvalidAgentResponseError` on the server | Executor mixed a `Message` with task events, or sent a status update before the `Task` | Enqueue the `Task` first; use only the task-lifecycle pattern |
| Request hangs until timeout | Executor returned without a terminal state (an exception path skipped `failed()`) | Wrap the body in `try/except` and always end in `complete`, `failed` or `reject` |
| `start_line` arrives as `12.0` | Data part (Protobuf `Value`) | Send JSON as a text part with `application/json` |
| `AttributeError` or "assignment not allowed" on a task object | 1.x types are Protobuf messages, not Pydantic | Build new messages, use `CopyFrom`, `HasField`, `MessageToDict` |
| Retries happen on bad input | Client retries `REJECTED` or validation errors | Mark them non-retryable |
| Orchestrator approves when an agent is down | A failure path returns `[]` findings | Raise `AgentCallError`; route to `fail`; test it |
| Duplicate PR reviews after a retry | `publish_result` not idempotent | Idempotency key `scan_id + head_sha`; check before writing |
| `scan_id` missing in agent logs | Metadata not read or `scan_id_var` not set | Read message metadata; set and reset the context variable in `execute()` |
| 401 from agents after adding auth | Missing or wrong token audience (Skill 3) | Check `aud` and the caller allow-list |

---

## Self-check quiz

1. In one sentence each, what do MCP and A2A standardise?
2. Where is an agent card published, and what are three things it contains?
3. Does declaring `securitySchemes` on a card protect the agent?
4. List the four terminal task states. Which one should never be retried by CodeGuardian?
5. What is the difference between a message and an artifact?
6. Why does CodeGuardian send findings as a JSON text part rather than a data part?
7. How does the scanner executor know which skill to run?
8. Why is `A2A_PUBLIC_URL` different in Compose and on Windows?
9. Name the two event patterns an SDK 1.x executor may use.
10. Why exactly one retry, not three?
11. Why must the client never return an empty findings list on failure?
12. When does a retry become dangerous, and how do you make it safe?
13. Which component is the durable source of truth for a scan's progress: the agent's task store or the orchestrator's checkpointer?

<details><summary>Answers</summary>

1. MCP standardises how an agent (or LLM app) calls tools and data sources; A2A standardises how agents discover each other, delegate tasks and exchange results.
2. At `<base-url>/.well-known/agent-card.json`. It contains name/description/version, interface URLs with protocol bindings, skills, capabilities (streaming, push notifications), default input/output modes and security schemes.
3. No. It only tells clients how to authenticate. The server must validate tokens itself.
4. COMPLETED, FAILED, CANCELED, REJECTED. REJECTED should not be retried (the same input will be rejected again). Completed needs no retry; canceled usually means the orchestrator itself gave up.
5. A message is a turn of communication (request or status text) with a role; an artifact is a task's output deliverable, named and composed of parts.
6. Protobuf `Value` stores numbers as doubles (12 → 12.0); a JSON text part preserves exactly what Pydantic serialised, so validation and fingerprints are stable.
7. From the `skill` key in the message metadata, looked up in an explicit `HANDLERS` table. Unknown skills are rejected.
8. The card must advertise a URL reachable by the caller. Inside Compose the caller resolves `scanner-agent:8000`; on Windows it uses `localhost:8201`.
9. Message-only (exactly one `Message`) or task lifecycle (a `Task` first, then status/artifact updates until a terminal state).
10. More retries hide outages, multiply LLM cost and threaten the 5-minute gate latency; one retry covers transient blips. The project rule is retry once, then fail closed.
11. An empty list is indistinguishable from "no findings" and would lead the gate to APPROVE. Failure must be explicit so the graph routes to `fail` → BLOCK.
12. When the call has side effects (publishing a check run or review). Use an idempotency key and check-before-write on the agent side.
13. The orchestrator's LangGraph checkpointer. Agent task stores are in-memory and per-request.
</details>

---

## Interview / design-review questions

**Q1. Why not just call each agent with a plain REST endpoint (`POST /scan`) instead of A2A?**

<details><summary>Model answer</summary>

For five agents owned by one team, plain REST would work. A2A pays off through standardisation: a uniform task lifecycle (no per-agent invention of "still running", errors and cancellation), discovery through cards (the orchestrator can verify skills and versions at startup), standard streaming and push-notification options for long work, and interoperability. The project explicitly needs that last point: the report validator can be swapped for a Foundry-hosted agent exposed over A2A (Phase 11) without changing the orchestrator's calling code. The cost is an extra SDK dependency that changes quickly, which we contain by keeping agent logic pure and the A2A layer thin, pinning versions, and contract-testing in-process.
</details>

**Q2. The scanner sometimes takes 8 minutes on large repositories. How do you change the interaction without breaking the gate's guarantees?**

<details><summary>Model answer</summary>

Options: (1) switch that call to streaming so the read timeout applies between progress events, keeping an overall `asyncio.timeout`; (2) use `return_immediately` plus polling `GetTask`, which needs a shared task store if the agent has several replicas; (3) fan out: split files into groups and send several smaller tasks (the Phase 8 fan-out with a reducer), which also parallelises. Whatever the choice, the global `SCAN_TIMEOUT_SECONDS` remains the hard limit, the gate still fails closed on timeout, and the orchestrator cancels outstanding tasks when it gives up so agents stop spending tokens. For PR mode, scanning only changed files plus neighbours keeps latency under the 5-minute target.
</details>

**Q3. How do you prevent a compromised or misbehaving agent from making the gate approve a vulnerable PR?**

<details><summary>Model answer</summary>

Defence in depth: the gate decision is deterministic code over validated `Finding`s, not text from any agent; artifacts are schema-validated and failures are fail closed; the static analysers produce evidence independently of the LLM, and the report validator checks paths, lines and counts mechanically; service-to-service auth ensures only the orchestrator can call agents and agents only accept the orchestrator's identity (Skill 3), so an attacker cannot inject results by calling another agent directly; and the GitHub write path is isolated in github-mcp. Branch protection treats the CodeGuardian check as one required control, not the only one. Monitoring the block rate and periodic human sampling of approved PRs catch drift.
</details>

**Q4. You need to deploy a new version of the `Finding` model with a new required field. How do you roll it out across five A2A services without downtime?**

<details><summary>Model answer</summary>

Never introduce a required field in one step. First release: add it as optional with a default, deploy consumers that tolerate it, then producers that populate it. Second release, once every service is on the new version: make it required if needed. Bump card versions, have the orchestrator check minimum versions at startup, and keep contract tests that serialise with the old model and parse with the new one (and vice versa). Because the orchestrator validates artifacts, a mismatch shows up as a fail-closed scan, not a silent approval, which is the safe failure mode, but it is still an outage to avoid with this expand/contract sequence.
</details>

**Q5. When would you use push notifications in CodeGuardian, and what new risks would they bring?**

<details><summary>Model answer</summary>

Only if the orchestrator could not stay connected, for example if scans became very long or the orchestrator became a scale-to-zero function. Push notifications make the agent call a webhook on the orchestrator, which adds an inbound endpoint that must authenticate the agent (signed notifications or tokens), handle duplicates and out-of-order delivery, and be reachable from the agent's network. That is the same set of problems as GitHub webhooks in Phase 10. For the current design, blocking or streaming calls are simpler and safer.
</details>

**Q6. The SDK you depend on just shipped a breaking 2.0. How do you protect the project?**

<details><summary>Model answer</summary>

Pin exact versions in every service's `requirements.txt` and upgrade deliberately. Keep the A2A surface small: one `a2a_server.py` per agent with a shared pattern and one `a2a_client.py` in the orchestrator, so an upgrade touches a few files. In-process contract tests (SDK client against SDK server through `ASGITransport`) catch breakage in CI. Upgrade all services together, or use the SDK's compatibility mode for the old protocol version during a transition. Record the versions in the design note, as the project document requires for preview features.
</details>

---

## Glossary

| Term | Meaning |
|---|---|
| A2A | Agent2Agent protocol: open standard for agent discovery, task delegation and result exchange |
| Agent Card | JSON metadata describing an agent: identity, interfaces, skills, capabilities, security; served at `/.well-known/agent-card.json` |
| Skill | A capability advertised on the card (id, name, description, tags, examples, modes) |
| Interface / protocol binding | An endpoint URL plus wire format: `JSONRPC`, `HTTP+JSON` or `GRPC` |
| Message | One communication turn with a role (user or agent) and parts |
| Part | A content unit: text, raw bytes, URL or structured data, with optional media type and metadata |
| Task | Server-side stateful unit of work with id, context id, status, history and artifacts |
| Task state | SUBMITTED, WORKING, INPUT_REQUIRED, AUTH_REQUIRED, COMPLETED, FAILED, CANCELED, REJECTED |
| Terminal state | A final state: COMPLETED, FAILED, CANCELED or REJECTED |
| Artifact | A named output of a task, made of parts |
| Context id | Groups related tasks and messages; CodeGuardian uses `scan_id` |
| AgentExecutor | SDK class you implement with `execute()` and `cancel()` |
| EventQueue | Queue to which the executor publishes task, status and artifact events |
| TaskUpdater | SDK helper that builds and enqueues status and artifact events |
| DefaultRequestHandler | SDK component implementing the protocol methods on top of an executor and a task store |
| Task store | Persistence for tasks (`InMemoryTaskStore` or database-backed) |
| SSE | Server-Sent Events: one-way HTTP streaming used for `SendStreamingMessage` |
| Push notification | Server-initiated webhook call carrying task updates |
| Fail closed | On any error or uncertainty, block rather than approve |

---

## Further reading

- A2A protocol site and specification: https://a2a-protocol.org/
- A2A Python SDK (source, samples, migration guides): https://github.com/a2aproject/a2a-python
- A2A Python SDK API reference: https://a2a-protocol.org/latest/sdk/python/api/
- A2A samples repository: https://github.com/a2aproject/a2a-samples
- `a2a-sdk` on PyPI (check the current version): https://pypi.org/project/a2a-sdk/
- JSON-RPC 2.0 specification: https://www.jsonrpc.org/specification
- Foundry Agent Service, connecting to an A2A endpoint: https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/agent-to-agent
- httpx timeouts: https://www.python-httpx.org/advanced/timeouts/
- Python `asyncio.timeout`: https://docs.python.org/3/library/asyncio-task.html#timeouts

---

## Next step

Your agents talk A2A, but anyone on the network can call them and you cannot yet see one request across all hops. Next: **[Phase 9 · Skill 3: Service-to-service auth and distributed tracing](phase9_skill3_service_auth_and_tracing.md)**.
