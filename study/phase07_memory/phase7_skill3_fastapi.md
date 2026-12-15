# Phase 7 · Skill 3: FastAPI

| | |
|---|---|
| **Where this is used in CodeGuardian** | Phase 7: the feedback API (`services/orchestrator/feedback.py`, `services/orchestrator/deps.py`) and a preview of `POST /scans` / `GET /scans/{id}` in `services/orchestrator/main.py` (you will build these). Phase 8: the scans API runs the LangGraph graph. Phase 9: every agent is a FastAPI + A2A service with `/health`. Phase 10: `POST /webhooks/github` in `services/orchestrator/webhook.py`. Phase 12: uvicorn on port 8000 in each container |
| **Prerequisites** | [Pydantic](../phase02_project_skeleton/phase2_skill2_pydantic.md), [pytest](../phase02_project_skeleton/phase2_skill3_pytest.md), [Agent memory design](phase7_skill1_agent_memory_design.md), [Azure Cosmos DB](phase7_skill2_azure_cosmos_db.md). Basic HTTP (methods, status codes, headers, JSON) |
| **Estimated study time** | 6–8 hours |

**Learning objectives.** By the end of this guide you can:

1. Explain what ASGI is and how uvicorn, Starlette and FastAPI fit together.
2. Write path operations with path, query, header and body parameters validated by Pydantic, and response models with the right status codes.
3. Use dependency injection for settings, clients and authentication, and override dependencies in tests.
4. Structure an app with routers, a lifespan handler, middleware (request ids), error handling and background tasks.
5. Choose between `async def` and `def` endpoints correctly.
6. Test with `TestClient` and build CodeGuardian's feedback API and the preview scans API.

---

## 1. Why this skill exists

Up to Phase 6, CodeGuardian's parts were Python functions you called from scripts and tests. From Phase 7 on, other things need to talk to the system over the network:

- a **developer** marks a finding as a false positive (Phase 7 feedback API);
- a **CI job or a person** starts a full scan and polls for the result (`POST /scans`, `GET /scans/{id}`, Phase 8);
- **GitHub** delivers PR webhooks (Phase 10);
- **other agents** call each other over A2A, which runs over HTTP (Phase 9);
- **Azure Container Apps** probes `/health` to decide whether a container is alive (Phase 12).

All of that needs an HTTP API. FastAPI is the most common Python choice for new APIs because it uses **type hints** for validation, serialisation, documentation and dependency injection all at once. You already know Pydantic, so FastAPI will feel natural.

A mental model: **a restaurant.**

```
   Client (curl, browser, GitHub)
        |  HTTP request: POST /repos/acme/shop/findings/3f2a.../feedback  {"decision": "...", ...}
        v
   uvicorn  (the front door: accepts TCP connections, speaks HTTP, hands requests over via ASGI)
        |
   Starlette (the floor staff: routing, middleware, request/response objects)
        |
   FastAPI  (the head waiter: reads the order (validates path/query/body with Pydantic),
        |    fetches what the kitchen needs (dependencies: settings, store, current user),
        |    calls your function, turns the return value into JSON with the response model)
        v
   Your path operation function (the kitchen): add_feedback(...)
```

---

## 2. Level 1 · Foundations (beginner)

### 2.1 ASGI, uvicorn and installation

**WSGI** (used by Flask and classic Django) is the old Python standard interface between web servers and apps. It is synchronous: one request per thread. **ASGI** (Asynchronous Server Gateway Interface) is its async successor. An ASGI app is an `async` callable that receives events (`http.request`, `websocket.connect`, `lifespan.startup`) and sends responses. **uvicorn** is an ASGI server. **Starlette** is an ASGI toolkit. **FastAPI** builds on Starlette and adds Pydantic validation, dependency injection and OpenAPI.

`requirements.txt` already lists `fastapi>=0.115`, `uvicorn[standard]>=0.32` and `httpx>=0.27` (the test client uses httpx). Install them into your venv:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip show fastapi uvicorn | Select-String "Name|Version"
```

> **Version note.** Examples were tested with FastAPI 0.168 and Starlette 1.x. Older Starlette versions also supported `@app.on_event("startup")`. That has been deprecated for a long time, so use the `lifespan` handler shown below.

### 2.2 Hello, FastAPI

Create `scratch/hello_api.py` (outside the repo or in a scratch folder):

```python
from fastapi import FastAPI

app = FastAPI(title="Hello")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/greet/{name}")
def greet(name: str, shout: bool = False) -> dict[str, str]:
    msg = f"hello {name}"
    return {"message": msg.upper() if shout else msg}
```

Run it:

```powershell
uvicorn hello_api:app --reload --port 8000
```

`hello_api:app` means "the `app` object in module `hello_api`". `--reload` restarts on code changes (development only). In a second terminal:

```powershell
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod "http://localhost:8000/greet/ada?shout=true"
curl.exe -s -i "http://localhost:8000/greet/ada?shout=maybe"
```

Expected output:

```
status
------
ok

message
-------
HELLO ADA

HTTP/1.1 422 Unprocessable Content
...
{"detail":[{"type":"bool_parsing","loc":["query","shout"],"msg":"Input should be a valid boolean, unable to interpret input","input":"maybe"}]}
```

(Use `curl.exe`, not `curl`, in Windows PowerShell 5.1, where `curl` is an alias for `Invoke-WebRequest`.)

You did not write any validation code. FastAPI read the type hint `shout: bool` and rejected `maybe` with a **422** and a precise error location. Older versions print the reason phrase as "Unprocessable Entity". The status code is the same.

### 2.3 Free documentation

Open `http://localhost:8000/docs` (Swagger UI) and `http://localhost:8000/redoc`. The raw schema is at `/openapi.json`. Every route, parameter and model appears automatically. You can try requests from the browser. In production, consider disabling the interactive docs for external services (`FastAPI(docs_url=None, redoc_url=None)`) or protecting them.

### 2.4 Path, query and body parameters

FastAPI decides where a parameter comes from by these rules:

| Declared as | Comes from |
|---|---|
| A name that appears in the path, `/{name}` | **Path** |
| A simple type (`str`, `int`, `bool`, …) not in the path | **Query string** |
| A Pydantic model | **JSON body** |
| `Header()`, `Cookie()`, `Depends()` | Header, cookie, dependency |

```python
from pydantic import BaseModel, Field


class FeedbackIn(BaseModel):
    decision: str
    reason: str = Field(min_length=10)


@app.post("/repos/{owner}/{name}/feedback")
def add(owner: str, name: str, body: FeedbackIn, dry_run: bool = False) -> dict:
    return {"repo": f"{owner}/{name}", "decision": body.decision, "dry_run": dry_run}
```

```powershell
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/repos/acme/shop/feedback?dry_run=true" -ContentType "application/json" -Body '{"decision":"fixed","reason":"patched in PR 12"}'
```

Expected:

```
repo      decision dry_run
----      -------- -------
acme/shop fixed       True
```

### 2.5 Status codes and response models

Use the right status code. Clients and monitoring depend on it.

| Code | Meaning | CodeGuardian example |
|---|---|---|
| 200 OK | Success with a body | `GET /scans/{id}` |
| 201 Created | A new resource was created | `POST .../feedback` |
| 202 Accepted | Accepted for asynchronous processing | `POST /scans` (scan runs in the background) |
| 204 No Content | Success, no body | — |
| 400 Bad Request | Semantically invalid request | — |
| 401 Unauthorized | Not authenticated | No user identity |
| 403 Forbidden | Authenticated but not allowed | Non-reviewer tries to suppress |
| 404 Not Found | Unknown resource | Unknown scan id or fingerprint |
| 409 Conflict | State conflict | Resume a scan that is not waiting for review |
| 422 Unprocessable | Validation failed (FastAPI default) | Bad JSON shape |
| 500 / 503 | Server error / dependency down | Cosmos unavailable |

```python
from fastapi import status


class FeedbackOut(BaseModel):
    id: str
    decision: str


@app.post("/feedback", status_code=status.HTTP_201_CREATED, response_model=FeedbackOut)
def create(body: FeedbackIn) -> dict:
    return {"id": "fb-1", "decision": body.decision, "internal_note": "never sent"}
```

The **response model** filters the output: `internal_note` is dropped because `FeedbackOut` does not declare it. It also documents the response in OpenAPI and validates it. You can use the return annotation instead of `response_model=` when the function returns the model itself (`def create(...) -> FeedbackOut`).

### 2.6 Raising HTTP errors

```python
from fastapi import HTTPException


@app.get("/scans/{scan_id}")
def get_scan(scan_id: str) -> dict:
    if scan_id != "scan-1":
        raise HTTPException(status_code=404, detail="scan not found")
    return {"id": scan_id, "status": "completed"}
```

`HTTPException` stops the function and returns `{"detail": "scan not found"}` with status 404.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Validation details: `Path`, `Query`, `Annotated`

Modern FastAPI style uses `Annotated` to attach metadata without changing the default value:

```python
from typing import Annotated

from fastapi import Path, Query

Slug = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$")]
Fingerprint = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]


@app.get("/repos/{owner}/{name}/findings")
def list_findings(
    owner: Slug,
    name: Slug,
    severity: Annotated[list[str] | None, Query()] = None,  # ?severity=critical&severity=major
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    return {"repo": f"{owner}/{name}", "severity": severity, "limit": limit}
```

Validating **path segments** with a strict pattern is a security habit: a fingerprint must be 64 hex characters, so anything else is rejected with 422 before your code runs. That stops odd inputs from reaching Cosmos or logs.

### 3.2 Request and response models in depth

Pydantic does the heavy lifting. Useful patterns:

```python
from datetime import datetime
from enum import StrEnum
from typing import Literal


class Decision(StrEnum):
    FALSE_POSITIVE = "false_positive"
    ACCEPTED_RISK = "accepted_risk"
    FIXED = "fixed"


class FeedbackIn(BaseModel):
    decision: Decision  # enum: other values -> 422
    reason: str = Field(min_length=10, max_length=2000)  # bounded size
    expires_at: datetime | None = None  # ISO 8601 string -> datetime


class ScanRequest(BaseModel):
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", examples=["acme/shop"])
    ref: str = Field(default="main", max_length=200)
    mode: Literal["full", "pr"] = "full"
```

Notice what is **not** in `FeedbackIn`: there is no `user` field. The user comes from authentication (3.4), never from the body.

Bound every string. An unbounded `reason: str` lets a client send 50 MB of text that you would store and render.

### 3.3 Dependency injection

A **dependency** is a function whose result FastAPI computes and passes to your endpoint. Dependencies can depend on other dependencies. FastAPI resolves the tree per request and caches each dependency's result within that request.

```python
from fastapi import Depends

from common.config import Settings, get_settings

SettingsDep = Annotated[Settings, Depends(get_settings)]


@app.get("/limits")
def limits(settings: SettingsDep) -> dict:
    return {"max_files": settings.max_files, "timeout": settings.scan_timeout_seconds}
```

Why bother, when you could call `get_settings()` directly? Because dependencies can be **overridden in tests**:

```python
app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, max_files=5)
```

Common dependency kinds in CodeGuardian:

| Dependency | Returns | Lifetime |
|---|---|---|
| `get_settings` | `Settings` | Cached process-wide by `@lru_cache` |
| `get_store` | `MemoryStore` from `request.app.state` | Created once in lifespan |
| `get_current_user` | Caller's identity (str) | Per request |
| `require_reviewer` | Raises 403 unless the user is a reviewer | Per request |

**Dependencies with `yield`** run code after the response, for example to close a per-request resource:

```python
def get_db_session():
    session = open_session()
    try:
        yield session
    finally:
        session.close()
```

### 3.4 Authentication as a dependency

FastAPI has helpers (`OAuth2PasswordBearer`, `HTTPBearer`, `APIKeyHeader`), but *validating* tokens is up to you. On Azure Container Apps, the simplest secure path is the platform's built-in **authentication** ("Easy Auth"). You enable Microsoft Entra ID sign-in on the container app, the platform validates the token **before** the request reaches your container, and it injects headers such as `X-MS-CLIENT-PRINCIPAL-NAME` (the user's name or email) and `X-MS-CLIENT-PRINCIPAL` (base64 JSON claims).

Those headers are trustworthy **only** when every request goes through Easy Auth. If the container can be reached any other way, an attacker can simply send the header. That is why CodeGuardian makes the mode explicit and defaults to the safe one:

```python
def get_current_user(
    settings: SettingsDep,
    principal: Annotated[str | None, Header(alias="X-MS-CLIENT-PRINCIPAL-NAME")] = None,
    dev_user: Annotated[str | None, Header(alias="X-Dev-User")] = None,
) -> str:
    user = principal if settings.auth_mode == "easyauth" else dev_user
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    return user.lower()
```

Locally you set `AUTH_MODE=dev` in `.env` and send `X-Dev-User: you@contoso.com`. In Azure, `AUTH_MODE` stays at its default, `easyauth`. Phase 9 covers validating Entra ID bearer tokens yourself for service-to-service calls.

### 3.5 Routers: splitting the app

```python
# services/orchestrator/feedback.py
from fastapi import APIRouter

router = APIRouter(prefix="/repos/{owner}/{name}", tags=["feedback"])


@router.get("/feedback")
def list_feedback(owner: str, name: str) -> list[dict]: ...


# services/orchestrator/main.py
from services.orchestrator.feedback import router as feedback_router

app.include_router(feedback_router)
```

The router's `prefix` is prepended to every route, and `tags` groups the routes in `/docs`. Path parameters in the prefix (`{owner}`, `{name}`) are available to every route in the router.

### 3.6 Lifespan: create clients once

Expensive objects (the Cosmos client, the compiled LangGraph graph, HTTP clients) should be created **once at startup** and closed at shutdown. The `lifespan` async context manager does this:

```python
from contextlib import asynccontextmanager

import httpx


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=30)  # startup
    yield  # the app serves requests here
    await app.state.http.aclose()  # shutdown


app = FastAPI(lifespan=lifespan)
```

Store shared objects on `app.state` and read them in a dependency through `request.app.state`.

### 3.7 Middleware: request ids

Middleware wraps every request. A **request id** lets you tie a client's error report to your logs:

```python
import uuid

from fastapi import Request


@app.middleware("http")
async def request_id(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response
```

In CodeGuardian the *business* correlation id is the `scan_id`, which `common/logging.py` puts into every log line through the `scan_id_var` context variable. The request id is useful for requests that are not tied to a scan (feedback writes, health checks). Phase 13 replaces both with OpenTelemetry trace ids that propagate across services.

### 3.8 Error handling

Beyond `HTTPException`, you can register handlers for your own exceptions, so domain code does not need to know about HTTP:

```python
class ScanNotFound(Exception):
    pass


@app.exception_handler(ScanNotFound)
async def scan_not_found(_request: Request, exc: ScanNotFound):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=404, content={"detail": f"scan {exc} not found"})
```

Rules for error responses in a security tool:

- **Never leak internals.** No stack traces, connection strings or Cosmos error bodies in responses. Log them (masked) and return a short message.
- **An unhandled exception becomes a 500.** Starlette logs it. Do not swallow errors to turn them into 200s.
- **Validation errors are 422** with details about *which field*. That is safe and helpful, as long as you do not echo secrets the client sent.

### 3.9 Background tasks

`POST /scans` must return quickly (a scan takes minutes). `BackgroundTasks` runs a function **after** the response has been sent, in the same process:

```python
from fastapi import BackgroundTasks


@app.post("/scans", status_code=202)
def create_scan(req: ScanRequest, background: BackgroundTasks) -> dict:
    scan_id = f"scan-{uuid.uuid4().hex[:12]}"
    background.add_task(run_scan, scan_id, req)  # plain functions run in a thread pool
    return {"scan_id": scan_id, "status_url": f"/scans/{scan_id}"}
```

Know its limits. Background tasks live in the web process: if the container restarts mid-scan, the task is gone. CodeGuardian compensates with the LangGraph **checkpointer** (state survives, and the run can be resumed) and by recording status in Cosmos `runs`. A production system with heavy load would put a **queue** in between (Azure Service Bus or Storage Queues) and run workers separately. Mention that trade-off in your design note.

### 3.10 `async def` versus `def`

This is the most misunderstood FastAPI topic.

| You write | FastAPI runs it | Use when |
|---|---|---|
| `async def endpoint()` | On the event loop, directly | Everything inside is non-blocking (`await httpx...`, `await` async SDKs) |
| `def endpoint()` | In a thread pool (`anyio` worker threads) | You call **blocking** code: the sync Cosmos SDK, `requests`, file IO, CPU work |

The rule: **never call blocking code inside `async def`**. It freezes the event loop, so every other request waits. CodeGuardian's Phase 7 store uses the sync Cosmos client, so the feedback endpoints are plain `def`. The thread pool has a limited size (40 threads by default), which is plenty here. [Async Python](../phase08_langgraph/phase8_skill3_async_python.md) explains the event loop in depth.

### 3.11 Testing with `TestClient`

`TestClient` (built on httpx) calls your app in-process, with no server and no network:

```python
from fastapi.testclient import TestClient

from hello_api import app


def test_greet():
    with TestClient(app) as client:  # "with" runs lifespan startup and shutdown
        r = client.get("/greet/ada", params={"shout": True})
    assert r.status_code == 200
    assert r.json() == {"message": "HELLO ADA"}
```

Use the `with` form whenever your app has a lifespan, otherwise startup code does not run. For async tests, `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")` does the same from `async def` tests. Note that `ASGITransport` does not run lifespan by itself.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Security checklist for the orchestrator API

| Concern | CodeGuardian practice |
|---|---|
| Authentication | Easy Auth in Azure (`AUTH_MODE=easyauth`, the default). `dev` mode only locally. |
| Authorisation | Reviewer allow-list for suppressing decisions. Checked in code, tested. |
| Input validation | Strict path patterns, enums, bounded strings, `Literal` modes |
| Identity source | From auth headers or tokens, never from the body |
| Webhooks (Phase 10) | Read the **raw body**, verify `X-Hub-Signature-256` with `hmac.compare_digest` *before* parsing JSON |
| Error leakage | Generic messages, details only in masked logs |
| Docs exposure | Disable `/docs` on external ingress or protect it |
| CORS | Do not enable it unless a browser front end needs it. If you do, list exact origins, never `*` with credentials. |
| Rate limiting | Container Apps does not rate-limit for you. Add API Management or a front door if exposed broadly. |
| Request size | Bound bodies (Pydantic limits, and a proxy limit). Webhook payloads can be large, so accept them but cap them. |
| Ingress | Only the orchestrator is external. Agents are internal (CLAUDE.md rule 9). |

### 4.2 Health endpoints

Container Apps supports **liveness**, **readiness** and **startup** probes. A good split:

- `/health` (liveness): returns 200 if the process is running. **Do not** call Cosmos here. If Cosmos has a blip, you do not want every container restarted.
- `/ready` (readiness, optional): checks that dependencies are reachable (for example a cheap Cosmos read). If it fails, the platform stops sending traffic but does not restart the container.

Every Dockerfile in this project has a `HEALTHCHECK` against `/health` (CLAUDE.md conventions).

### 4.3 Performance

- **Workers.** `uvicorn --workers N` runs N processes. In Container Apps, prefer 1 worker per container and scale replicas (1 to 5, Phase 12), because it is simpler and fits the platform.
- **Thread pool.** Sync endpoints share the anyio thread pool. Long blocking calls (a 5-minute scan!) must not run in a request thread. Use background tasks or a queue.
- **Serialisation.** Returning Pydantic models is fast in Pydantic v2. Avoid returning huge lists. Paginate (`limit`, continuation token).
- **Client reuse.** One Cosmos client, one `httpx.AsyncClient`, created in lifespan.

### 4.4 Failure modes

| Failure | Behaviour you want |
|---|---|
| Cosmos down during a feedback write | 503 with a short message. Nothing claimed as saved. |
| Background scan crashes | The run is recorded as `failed` with an error, and the PR is blocked (fail closed). Never left `running` forever. |
| Container restarts mid-scan | The checkpointer has the state. A recovery job (or the next request) can resume. `runs` shows `running` with an old `updated_at`, so detect stale runs and fail them closed. |
| Client sends a huge body | Rejected by validation or a size limit, not stored |

### 4.5 Observability

- JSON logs through `common/logging.py` (`setup_logging()` in lifespan), including `scan_id` and masked secrets.
- The request id header echoed back.
- Phase 13: OpenTelemetry auto-instrumentation for FastAPI exports request spans to Application Insights (`APPLICATIONINSIGHTS_CONNECTION_STRING`).
- Metrics worth emitting: feedback writes by decision, 4xx/5xx rates, scan creation rate.

### 4.6 Testing strategy

- **Unit-test endpoints** with `TestClient` and dependency overrides (fake store, test settings). No Azure needed.
- **Test every status code path:** 201, 401, 403, 404 and 422 for feedback. 202 and 404 for scans.
- **Contract test** the OpenAPI schema if other teams consume it (snapshot `/openapi.json`).
- **Do not test FastAPI itself.** You do not need to test that `int` parsing works. Test your rules.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** Tested with FastAPI 0.168 and pytest against the repo's `common/` package plus the Phase 7 memory code from the previous two guides.

### 5.1 New configuration keys

Add two fields to `Settings` in `common/config.py`, and the matching lines to `.env.example`:

```python
    # Phase 7: feedback API
    auth_mode: str = "easyauth"  # fail closed; set AUTH_MODE=dev in your local .env only
    feedback_reviewers: str = ""  # comma-separated emails allowed to suppress findings
```

```dotenv
# --- Feedback API (Phase 7)
AUTH_MODE=dev
FEEDBACK_REVIEWERS=you@contoso.com
```

In `.env.example`, put `AUTH_MODE=easyauth` as the committed default and write `dev` only in your own `.env`.

### 5.2 Dependencies: `services/orchestrator/deps.py`

```python
"""FastAPI dependencies: settings, the memory store and the caller's identity."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from common.config import Settings, get_settings
from common.storage import MemoryStore


def get_store(request: Request) -> MemoryStore:
    return request.app.state.store  # created once in the lifespan handler


SettingsDep = Annotated[Settings, Depends(get_settings)]
StoreDep = Annotated[MemoryStore, Depends(get_store)]


def get_current_user(
    settings: SettingsDep,
    principal: Annotated[str | None, Header(alias="X-MS-CLIENT-PRINCIPAL-NAME")] = None,
    dev_user: Annotated[str | None, Header(alias="X-Dev-User")] = None,
) -> str:
    """Who is calling?

    In Azure, Container Apps authentication (Easy Auth) signs the user in and injects
    X-MS-CLIENT-PRINCIPAL-NAME. Trust that header ONLY when auth_mode == "easyauth" and the
    app cannot be reached except through Easy Auth. Locally, auth_mode == "dev" accepts X-Dev-User.
    """
    user = principal if settings.auth_mode == "easyauth" else dev_user
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    return user.lower()


UserDep = Annotated[str, Depends(get_current_user)]


def reviewers(settings: Settings) -> set[str]:
    return {u.strip().lower() for u in settings.feedback_reviewers.split(",") if u.strip()}
```

### 5.3 The feedback API: `services/orchestrator/feedback.py`

```python
"""Feedback API: developers record decisions about findings (Phase 7)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from pydantic import BaseModel, Field

from common.logging import get_logger
from common.memory import FeedbackDecision, FeedbackRecord
from services.orchestrator.deps import SettingsDep, StoreDep, UserDep, reviewers

log = get_logger(__name__)
router = APIRouter(prefix="/repos/{owner}/{name}", tags=["feedback"])

Slug = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$")]
Fingerprint = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]
MAX_ACCEPTED_RISK = timedelta(days=180)


class FeedbackIn(BaseModel):
    decision: FeedbackDecision
    reason: str = Field(min_length=10, max_length=2000)
    expires_at: datetime | None = None


@router.post(
    "/findings/{fingerprint}/feedback", status_code=status.HTTP_201_CREATED, response_model=FeedbackRecord
)
def add_feedback(
    owner: Slug,
    name: Slug,
    fingerprint: Fingerprint,
    body: FeedbackIn,
    user: UserDep,
    store: StoreDep,
    settings: SettingsDep,
) -> FeedbackRecord:
    repo = f"{owner}/{name}".lower()
    if not store.finding_exists(repo, fingerprint):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown finding for this repository")

    suppressing = body.decision in {FeedbackDecision.FALSE_POSITIVE, FeedbackDecision.ACCEPTED_RISK}
    if suppressing and user not in reviewers(settings):
        # Anyone may say "fixed"; only named reviewers may hide a finding.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only security reviewers may suppress findings")

    now = datetime.now(UTC)
    expires = body.expires_at
    if body.decision is FeedbackDecision.ACCEPTED_RISK:
        expires = min(expires or now + MAX_ACCEPTED_RISK, now + MAX_ACCEPTED_RISK)  # always expires

    record = FeedbackRecord(
        id=str(uuid.uuid4()),
        repo=repo,
        fingerprint=fingerprint,
        decision=body.decision,
        reason=body.reason,
        user=user,
        created_at=now,
        expires_at=expires,
    )
    store.add_feedback(record)
    log.info("feedback %s on %s by %s", record.decision, fingerprint[:12], user)
    return record


@router.get("/feedback", response_model=list[FeedbackRecord])
def list_feedback(owner: Slug, name: Slug, store: StoreDep, user: UserDep) -> list[FeedbackRecord]:
    return store.list_feedback(f"{owner}/{name}".lower())
```

How each memory-design rule from Skill 1 is enforced:

| Rule | Where |
|---|---|
| The user comes from auth, not the body | `user: UserDep`. `FeedbackIn` has no user field. |
| Only reviewers may suppress | The 403 branch |
| No pre-suppression of unknown fingerprints | `finding_exists` → 404 |
| Accepted risk always expires (max 180 days) | The `min(...)` cap |
| Append-only | `store.add_feedback` → `create_item` |
| A reason is required | `Field(min_length=10)` on both the input and the record |
| Audit log | `log.info` with a fingerprint prefix, not the code snippet |

Two more design notes. The endpoints are `def`, not `async def`, because the store uses the sync Cosmos SDK (see 3.10). And `repo` is lowercased so that it matches the partition key value stored by the scanner.

### 5.4 The app and the preview scans API: `services/orchestrator/main.py`

In Phase 7 the scan runner is a **placeholder that fails closed**. Phase 8 replaces `run_scan` with the LangGraph graph (see [LangGraph advanced](../phase08_langgraph/phase8_skill2_langgraph_advanced.md)).

```python
"""Orchestrator HTTP API (Phase 7 preview; Phase 8 plugs the LangGraph graph in)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field

from common.config import get_settings
from common.logging import get_logger, scan_id_var, setup_logging
from common.storage import CosmosMemoryStore, InMemoryMemoryStore
from services.orchestrator.deps import StoreDep
from services.orchestrator.feedback import router as feedback_router

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    if not hasattr(app.state, "store"):  # tests inject a fake before startup
        if settings.cosmos_endpoint:
            from common.azure_clients import cosmos_client

            app.state.store = CosmosMemoryStore(cosmos_client(settings), settings.cosmos_db)
        else:
            log.warning("COSMOS_ENDPOINT not set: using in-memory store (data is lost on restart)")
            app.state.store = InMemoryMemoryStore()
    yield
    # nothing to close for the sync Cosmos client; close async clients here


app = FastAPI(title="CodeGuardian Orchestrator", version="0.7.0", lifespan=lifespan)
app.include_router(feedback_router)


@app.middleware("http")
async def request_id(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class ScanRequest(BaseModel):
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", examples=["acme/shop"])
    ref: str = Field(default="main", max_length=200)
    mode: Literal["full", "pr"] = "full"


class ScanAccepted(BaseModel):
    scan_id: str
    status: str
    status_url: str


def run_scan(store, run: dict) -> None:
    """Placeholder until Phase 8: the LangGraph graph replaces this body."""
    token = scan_id_var.set(run["id"])
    try:
        run.update(
            status="failed",
            error="graph not implemented yet (Phase 8)",
            finished_at=datetime.now(UTC).isoformat(),
        )
        store.save_run(run)
    finally:
        scan_id_var.reset(token)


@app.post("/scans", status_code=status.HTTP_202_ACCEPTED, response_model=ScanAccepted)
def create_scan(req: ScanRequest, background: BackgroundTasks, store: StoreDep) -> ScanAccepted:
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
    background.add_task(run_scan, store, dict(run))
    return ScanAccepted(scan_id=scan_id, status="queued", status_url=f"/scans/{scan_id}")


@app.get("/scans/{scan_id}")
def get_scan(scan_id: str, store: StoreDep) -> dict:
    run = store.get_run(scan_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "scan not found")
    return {k: v for k, v in run.items() if not k.startswith("_")}  # hide Cosmos system fields
```

Points to notice:

- **The `run` document is saved before the response.** A client that immediately calls `GET /scans/{id}` always finds it.
- **The placeholder marks the run `failed`.** Even an unfinished feature fails closed.
- **`scan_id_var`** puts the scan id into every log line written during the background task.
- **System fields** (`_rid`, `_etag`, …) are stripped from responses.
- `POST /scans` has no authentication yet. Add `user: UserDep` before deploying. In Phase 10, PR scans are started by the verified webhook instead.

Run it locally (with `AUTH_MODE=dev` in `.env`):

```powershell
uvicorn services.orchestrator.main:app --reload --port 8000
```

```powershell
$scan = Invoke-RestMethod -Method Post -Uri http://localhost:8000/scans -ContentType "application/json" -Body '{"repo":"acme/shop"}'
$scan
Invoke-RestMethod "http://localhost:8000$($scan.status_url)"
```

Expected output (ids will differ):

```
scan_id           status status_url
-------           ------ ----------
scan-3be0c1a9d2f4 queued /scans/scan-3be0c1a9d2f4

id         : scan-3be0c1a9d2f4
repo       : acme/shop
ref        : main
mode       : full
type       : run
status     : failed
created_at : 2026-12-14T09:00:00.123456+00:00
error      : graph not implemented yet (Phase 8)
finished_at: 2026-12-14T09:00:00.130001+00:00
```

### 5.5 Tests: `tests/test_feedback_api.py`

```python
import pytest
from fastapi.testclient import TestClient

from common.config import Settings, get_settings
from common.models import Finding
from common.storage import InMemoryMemoryStore
from services.orchestrator.main import app
from services.orchestrator.memory import remember_scan

REPO = "acme/shop"


@pytest.fixture
def setup():
    store = InMemoryMemoryStore()
    f = Finding(
        id="CG-0001",
        category="vulnerability",
        severity="critical",
        title="SQLi",
        file_path="app/db.py",
        start_line=3,
        end_line=3,
        evidence="cur.execute(q % uid)",
        explanation="x",
        rule_id="bandit:B608",
        suggested_fix="params",
    )
    remember_scan(store, REPO, "scan-1", [f])
    settings = Settings(_env_file=None, auth_mode="dev", feedback_reviewers="alice@contoso.com")
    app.state.store = store
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, store, f
    app.dependency_overrides.clear()
    del app.state.store


def url(f):
    return f"/repos/acme/shop/findings/{f.fingerprint}/feedback"


def test_reviewer_can_mark_false_positive(setup):
    client, store, f = setup
    r = client.post(
        url(f),
        json={"decision": "false_positive", "reason": "constant input, not user data"},
        headers={"X-Dev-User": "Alice@contoso.com"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"] == "alice@contoso.com" and body["decision"] == "false_positive"
    assert store.list_feedback(REPO)[0].fingerprint == f.fingerprint


def test_non_reviewer_cannot_suppress(setup):
    client, _, f = setup
    r = client.post(
        url(f),
        json={"decision": "false_positive", "reason": "trust me, it's fine"},
        headers={"X-Dev-User": "mallory@contoso.com"},
    )
    assert r.status_code == 403


def test_anyone_can_mark_fixed(setup):
    client, _, f = setup
    r = client.post(
        url(f),
        json={"decision": "fixed", "reason": "parameterised in PR #12"},
        headers={"X-Dev-User": "bob@contoso.com"},
    )
    assert r.status_code == 201


def test_unauthenticated_is_401_and_bad_input_is_422(setup):
    client, _, f = setup
    assert client.post(url(f), json={"decision": "fixed", "reason": "long enough"}).status_code == 401
    r = client.post(url(f), json={"decision": "ignore", "reason": "x"}, headers={"X-Dev-User": "bob@x.com"})
    assert r.status_code == 422


def test_unknown_fingerprint_is_404(setup):
    client, _, _ = setup
    r = client.post(
        "/repos/acme/shop/findings/" + "0" * 64 + "/feedback",
        json={"decision": "fixed", "reason": "long enough"},
        headers={"X-Dev-User": "bob@x.com"},
    )
    assert r.status_code == 404


def test_accepted_risk_always_expires(setup):
    client, _, f = setup
    r = client.post(
        url(f),
        json={"decision": "accepted_risk", "reason": "internal tool, behind VPN"},
        headers={"X-Dev-User": "alice@contoso.com"},
    )
    assert r.json()["expires_at"] is not None


def test_scan_lifecycle_and_request_id(setup):
    client, _, _ = setup
    r = client.post("/scans", json={"repo": "acme/shop"}, headers={"X-Request-ID": "req-1"})
    assert r.status_code == 202 and r.headers["X-Request-ID"] == "req-1"
    scan_id = r.json()["scan_id"]
    got = client.get(f"/scans/{scan_id}").json()
    assert got["status"] == "failed"  # placeholder runner fails closed until Phase 8
    assert client.get("/scans/nope").status_code == 404
    assert client.get("/health").json() == {"status": "ok"}
```

Notice how the fixture works. It sets `app.state.store` *before* `TestClient` starts the lifespan, and the lifespan respects an existing store. It overrides `get_settings`, and the overrides are cleaned up after the test. `BackgroundTasks` run synchronously before `TestClient` returns the response, which is why the test can check `status == "failed"` straight away.

Expected result: `pytest -q tests/test_feedback_api.py` prints `7 passed`.

### 5.6 Phase 7 checkpoint using the API

1. Run a full scan (Phase 8 makes `POST /scans` real. Until then, call `remember_scan` from a script with the scanner's output).
2. Find a fingerprint in `findings` (Data Explorer), or add a `GET /repos/{owner}/{name}/findings` endpoint (Exercise 4).
3. As a reviewer:

```powershell
$fp = "<64-hex fingerprint>"
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/repos/acme/shop/findings/$fp/feedback" -Headers @{ "X-Dev-User" = "you@contoso.com" } -ContentType "application/json" -Body '{"decision":"false_positive","reason":"Table name comes from a constant enum"}'
```

4. Scan again. The finding moves to the *Suppressed findings* appendix.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Explore validation
**Goal:** see what FastAPI validates for free.
Using `hello_api.py`, add `POST /echo` with a model `{name: str (1–20 chars), age: int (0–150)}`. Send five bad requests (missing field, wrong type, too long, negative, extra field) and read the 422 bodies.
**You're done when** you can explain the `loc` field in each error.

<details><summary>Solution notes</summary>

`loc` is a path to the problem, such as `["body", "age"]`. Extra fields are ignored by default. Add `model_config = ConfigDict(extra="forbid")` to reject them, which is a good idea for security-sensitive inputs.
</details>

### Exercise 2: Dependency overrides
**Goal:** master test-time injection.
Write a `/limits` endpoint that depends on `get_settings`. In a test, override it to return `Settings(_env_file=None, max_files=3)` and assert the response.
**You're done when** the test passes without a `.env` file present.

<details><summary>Solution</summary>

```python
def test_limits():
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, max_files=3)
    try:
        with TestClient(app) as c:
            assert c.get("/limits").json()["max_files"] == 3
    finally:
        app.dependency_overrides.clear()
```
</details>

### Exercise 3: A reviewer dependency
**Goal:** refactor authorisation into a reusable dependency.
Create `require_reviewer(user: UserDep, settings: SettingsDep) -> str` that raises 403 for non-reviewers. Use it on a new `DELETE`-free admin endpoint `GET /repos/{owner}/{name}/suppressions` that lists only suppressing feedback.
**You're done when** tests cover 200 for a reviewer, 403 for a developer and 401 for anonymous.

<details><summary>Hint</summary>

`ReviewerDep = Annotated[str, Depends(require_reviewer)]`. Dependencies are cached per request, so `get_current_user` runs once even if two dependencies use it.
</details>

### Exercise 4: List findings with filters and pagination
**Goal:** build a realistic read endpoint.
Add `GET /repos/{owner}/{name}/findings?status=open&severity=critical&limit=50` that returns `{"items": [...], "count": n}` from the store. Add a store method `list_findings(repo, status, severities, limit)` to the Protocol, the fake and the Cosmos store (parameterised query, `TOP`).
**You're done when** tests pass with the fake and the endpoint shows in `/docs` with the right parameter types.

<details><summary>Solution sketch</summary>

In Cosmos, use `SELECT TOP @limit c.fingerprint, c.severity, c.file_path, c.finding.title FROM c WHERE c.repo=@repo AND c.status=@status AND ARRAY_CONTAINS(@sev, c.severity)`, with `partition_key=repo`. Validate `limit` with `Query(ge=1, le=500)` and `severity` with `list[Severity]`.
</details>

### Exercise 5: Error mapping
**Goal:** never leak internals.
Make `add_feedback` return **503** with `{"detail": "memory store unavailable"}` when the store raises any `CosmosHttpResponseError` with status ≥ 500. Use an exception handler, not a `try` in every endpoint.
**You're done when** a test with a fake store that raises gives 503 and the response body does not contain the exception text.

<details><summary>Hint</summary>

Define `class StoreUnavailable(Exception)` in `common/storage.py`, raise it from `CosmosMemoryStore` when it catches server errors, and register `@app.exception_handler(StoreUnavailable)`. The fake can raise `StoreUnavailable` directly. Keep the Azure exception types out of the API layer.
</details>

### Exercise 6: Async client test
**Goal:** test with `httpx.AsyncClient` and `ASGITransport`.
Rewrite one feedback test as `async def` using `pytest-asyncio` (already in `requirements-dev.txt`, decorate with `@pytest.mark.asyncio`).
**You're done when** it passes. Explain why you still need to set `app.state.store` yourself.

<details><summary>Answer</summary>

`ASGITransport` does not run the lifespan, so nothing creates the store. Setting it in the fixture (or using an `asgi-lifespan` helper) fixes that.
</details>

### Exercise 7 (project): Ship the Phase 7 API
**Goal:** add `deps.py`, `feedback.py`, `main.py` and `tests/test_feedback_api.py` to the repo, plus the new config keys.
**You're done when** `pytest -q` and `ruff check .` pass, and `uvicorn services.orchestrator.main:app` serves `/docs` showing the feedback and scans routes.

<details><summary>Checklist</summary>

`AUTH_MODE` defaults to `easyauth` in code and `.env.example`. Your `.env` (not committed) sets `dev`. `FEEDBACK_REVIEWERS` lists you. No secrets in tests. `services/orchestrator/__init__.py` exists (it does).
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Error loading ASGI app. Could not import module "main"` | Wrong import path or working directory | Run from the repo root: `uvicorn services.orchestrator.main:app` |
| Every request waits for one slow request | Blocking call inside `async def` | Make the endpoint `def`, or use async libraries, or `await asyncio.to_thread(...)` |
| `app.state` has no attribute `store` in tests | `TestClient` used without `with`, so lifespan did not run, or the store was not injected | Use `with TestClient(app) as c:` or set `app.state.store` in the fixture |
| Test settings leak between tests | `dependency_overrides` not cleared | Clear in fixture teardown |
| 422 on a body that "looks right" | Sent form data or no `Content-Type: application/json` | Use `json=` in tests and `-ContentType "application/json"` in PowerShell |
| 401 locally with `X-Dev-User` set | `AUTH_MODE` is `easyauth` (the default) | Set `AUTH_MODE=dev` in your local `.env`. Restart uvicorn. `get_settings` is cached. |
| Settings changes ignored | `get_settings` is `@lru_cache`d | Restart the process, or call `get_settings.cache_clear()` in tests |
| `curl` in PowerShell behaves oddly | `curl` is an alias for `Invoke-WebRequest` in PowerShell 5.1 | Use `curl.exe` or `Invoke-RestMethod` |
| Background task "never ran" in production | Process restarted, or the task raised and the error was only logged | Record status in `runs`, fail closed on crash, rely on the checkpointer, consider a queue |
| Response includes `_rid`, `_etag` | Returned the raw Cosmos document | Use a response model or strip underscore keys |
| `RuntimeError: ... event loop is closed` in async tests | Mixing `TestClient` and async fixtures badly | Use one style per test: sync `TestClient`, or `httpx.AsyncClient` + `ASGITransport` |

---

## 8. Self-check quiz

1. What do uvicorn, Starlette and FastAPI each do?
2. How does FastAPI decide whether a parameter comes from the path, the query or the body?
3. Which status code does `POST /scans` return, and why?
4. What does a `response_model` do besides documentation?
5. What is the risk of trusting `X-MS-CLIENT-PRINCIPAL-NAME`, and how does CodeGuardian handle it?
6. Why does `FeedbackIn` have no `user` field?
7. When do you write `def` instead of `async def`?
8. What is the lifespan handler for?
9. How do you replace the settings in a test?
10. Why must `TestClient` be used in a `with` block for this app?
11. What are the limitations of `BackgroundTasks`?
12. Why should `/health` not call Cosmos?
13. Name three status codes the feedback endpoint can return besides 201.

<details><summary>Answers</summary>

1. uvicorn is the ASGI server (network and HTTP). Starlette is the ASGI toolkit (routing, middleware, requests and responses). FastAPI adds Pydantic validation, dependency injection and OpenAPI.
2. Names in the path template come from the path. Simple types not in the path come from the query. Pydantic models come from the body. `Header`, `Cookie` and `Depends` are explicit.
3. 202 Accepted. The scan runs asynchronously, and the client polls `status_url`.
4. It filters the output to declared fields (no leaks) and validates and serialises it.
5. Anyone who can reach the container directly can forge it. CodeGuardian trusts it only in `easyauth` mode (the default), when ingress goes through Easy Auth. `dev` mode is for local use only.
6. Identity must come from authentication. A body field can name anyone.
7. When the endpoint calls blocking code (sync Cosmos SDK, file IO, `requests`). FastAPI runs it in a thread pool.
8. Creating shared clients (Cosmos, httpx, the compiled graph) once at startup and closing them at shutdown.
9. `app.dependency_overrides[get_settings] = lambda: Settings(...)`, and clear it afterwards.
10. Without `with`, the lifespan does not run, so logging and the store are not set up.
11. They run in the web process after the response. They are lost on restart, have no retries and no queueing, and long tasks occupy the thread pool.
12. A dependency blip would make the platform restart healthy containers. Use a separate readiness check for dependencies.
13. 401 (unauthenticated), 403 (not a reviewer for a suppressing decision), 404 (unknown fingerprint), 422 (invalid input). Also 503 if you implement Exercise 5.
</details>

---

## 9. Interview / design-review questions

**Q1. "Why return 202 from `POST /scans` instead of waiting for the scan to finish?"**
<details><summary>Model answer</summary>

Scans take minutes. Holding an HTTP connection that long hits client, proxy and ingress timeouts (Container Apps ingress has request timeouts), wastes a worker, and loses the result if the connection drops. The asynchronous request-reply pattern (202 + `status_url` + polling, or a callback/webhook) is standard for long operations. The scan state lives in the checkpointer and in `runs`, so the client can poll from anywhere and the server can restart safely.
</details>

**Q2. "Walk me through how you'd authenticate the feedback API in Azure."**
<details><summary>Model answer</summary>

Enable Container Apps built-in authentication with a Microsoft Entra ID app registration and "require authentication". The platform validates the token or session and injects `X-MS-CLIENT-PRINCIPAL-*` headers. The orchestrator is the only externally reachable app, so all traffic passes through Easy Auth, which makes the headers trustworthy. The code trusts them only when `AUTH_MODE=easyauth`. Authorisation is separate: a reviewer allow-list today, and an Entra security group or app role tomorrow (check the `roles` claim decoded from `X-MS-CLIENT-PRINCIPAL`). For machine clients such as CI, use client-credential tokens with an app role. I would test the 401 and 403 paths in unit tests and do a smoke test after deployment.
</details>

**Q3. "Your sync endpoint calls Cosmos. Isn't that slow in an async framework?"**
<details><summary>Model answer</summary>

FastAPI runs `def` endpoints in a thread pool, so the event loop is not blocked. Each request occupies a thread while it waits on IO. For our load (a few requests per minute plus polling) that is fine. If load grew, I would switch to the async Cosmos client with `async def` endpoints to serve many concurrent requests with fewer threads. That is a contained change behind the `MemoryStore` protocol. The mistake to avoid is calling the *sync* client from an `async def` endpoint, which blocks everything.
</details>

**Q4. "How do you make sure a crash in the background scan doesn't leave a PR un-gated?"**
<details><summary>Model answer</summary>

Several layers. The runner wraps the graph call in `try/except` and records `failed` + BLOCK on any exception. The graph itself routes errors and budget overruns to the `fail` node. If the process dies outright, the `runs` document stays `running` with an old `updated_at`. A periodic sweeper (or the next webhook) marks stale runs failed and sets the check run to failure. And because branch protection requires the *CodeGuardian AI* check to succeed, a check that never completes also blocks the merge. Silence is never an approval.
</details>

**Q5. "How would you version this API?"**
<details><summary>Model answer</summary>

Keep changes additive (new optional fields, new endpoints) so existing clients keep working. Pydantic defaults make this easy. For breaking changes, mount a new router under `/v2` and keep `/v1` for a deprecation period, with the OpenAPI schema published per version. Internally, the domain models (`Finding`, `FeedbackRecord`) should not be the public contract one-to-one. Use dedicated request and response models, so storage changes do not break clients.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **ASGI** | Asynchronous Server Gateway Interface, the standard between async Python servers and apps |
| **uvicorn** | ASGI server used to run FastAPI apps |
| **Starlette** | ASGI toolkit FastAPI is built on |
| **Path operation** | A function bound to an HTTP method + path (`@app.get("/x")`) |
| **Path / query / body parameter** | Input from the URL path, the query string, or the JSON body |
| **Response model** | Pydantic model that shapes, validates and documents the response |
| **Dependency (Depends)** | A function whose result FastAPI injects. Overridable in tests. |
| **Router (APIRouter)** | A group of routes with a shared prefix and tags |
| **Lifespan** | Startup/shutdown hook (async context manager) for shared resources |
| **Middleware** | Code wrapping every request and response |
| **BackgroundTasks** | Work run after the response, in-process |
| **TestClient** | In-process HTTP client for tests (httpx-based) |
| **OpenAPI** | Machine-readable API description served at `/openapi.json` |
| **Easy Auth** | Container Apps / App Service built-in authentication |
| **202 Accepted** | "Received, processing asynchronously" |

---

## 11. Further reading (official documentation)

- FastAPI tutorial (start here): https://fastapi.tiangolo.com/tutorial/
- Dependencies: https://fastapi.tiangolo.com/tutorial/dependencies/
- Bigger applications and routers: https://fastapi.tiangolo.com/tutorial/bigger-applications/
- Lifespan events: https://fastapi.tiangolo.com/advanced/events/
- Background tasks: https://fastapi.tiangolo.com/tutorial/background-tasks/
- Testing: https://fastapi.tiangolo.com/tutorial/testing/
- Concurrency and async/await: https://fastapi.tiangolo.com/async/
- Uvicorn: https://www.uvicorn.org/
- Starlette: https://www.starlette.io/
- Container Apps authentication: https://learn.microsoft.com/azure/container-apps/authentication
- Container Apps health probes: https://learn.microsoft.com/azure/container-apps/health-probes

---

## 12. Next step

Phase 7 is complete when its checkpoint passes. Continue with **[Phase 8 · Skill 1: LangGraph fundamentals](../phase08_langgraph/phase8_skill1_langgraph_fundamentals.md)**, where `run_scan` becomes a real graph.
