# Phase 13 · Skill 1: Observability with OpenTelemetry and Azure Monitor

> **v1.1 note (16 Dec 2026):** CodeGuardian now exports telemetry over OTLP to Prometheus, Tempo and Grafana instead of Azure Monitor. Levels 1 to 3 below still apply. **Level 4 (section 5) is superseded** by [v1.1 Phase 13 · OpenTelemetry, Prometheus, Tempo and Grafana](../v11_monitoring/phase13_skill1_otel_prometheus_tempo_grafana.md), which matches the code.

> **Where this skill is used in CodeGuardian**
> - **Phase 13** (main use): telemetry in every service, custom metrics, the workbook, alerts.
> - **Phase 9** (first contact): one correlation id (`scan_id`) and one trace across all A2A hops.
> - **Phase 12**: logs show up in Log Analytics after deployment to Azure Container Apps.
> - **Phase 14**: the "A2A trace" and "cost and metrics dashboard" parts of the demo.
>
> **Files involved:** `common/logging.py` (exists), `common/config.py` (exists), `common/telemetry.py` (*you will build this*), `services/*/main.py`, `services/orchestrator/graph.py`, `services/validator_agent/agent.py`, `mcp_servers/*/server.py`, `infra/observability.sh` (*you will build this*).
>
> **Prerequisites:** [Phase 2 · Python project setup](../phase02_project_skeleton/phase2_skill1_python_project_setup.md), [Phase 7 · FastAPI](../phase07_memory/phase7_skill3_fastapi.md), [Phase 8 · Async Python](../phase08_langgraph/phase8_skill3_async_python.md), [Phase 9 · Service auth and distributed tracing](../phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md), [Phase 12 · Azure Container Apps](../phase12_deploy/phase12_skill3_azure_container_apps.md).
>
> **Estimated study time:** 8 to 10 hours (about 4 hours reading and examples, and 4 to 6 hours instrumenting CodeGuardian and building the workbook).
>
> **Learning objectives.** By the end you can:
> 1. Explain logs, metrics and traces, and choose the right signal for a question.
> 2. Read and extend `common/logging.py`, and explain how `scan_id` travels through async code.
> 3. Describe the OpenTelemetry model: resource, tracer provider, span, attribute, context propagation, meter, instrument, exporter, sampler.
> 4. Turn on the Azure Monitor OpenTelemetry distro in a FastAPI service, with automatic FastAPI and httpx instrumentation.
> 5. Add custom spans and metrics for scan duration, tokens, tool calls, findings by severity and gate decisions.
> 6. Write KQL against `requests`, `dependencies`, `traces` and `customMetrics`, and build the Phase 13 workbook and alerts.
> 7. Control telemetry cost with sampling and cardinality discipline.

---

## 1. Why this skill exists

Picture CodeGuardian running in Azure. A developer opens a PR, and twelve minutes later the check run still says *in progress*. Where is the time going? The request went through the orchestrator, then over A2A to the scanner, which called `repo-mcp` and `analysis-mcp` over MCP, made eight Azure OpenAI calls, queried Azure AI Search, and handed off to the validator, the report agent, the Foundry-hosted report validator and the PR gate. That is about ten processes on several replicas. Without telemetry, your only tool is `print`, and a `print` in a container you cannot reach is worth nothing.

**Observability** is the property of a system that lets you answer new questions about its behaviour from the outside, using the data it emits, without shipping new code. Monitoring checks the questions you already know to ask ("is CPU above 80%?"). Observability is what you need for the ones you didn't ("why did scan `a1b2` take 11 minutes when the median is 90 seconds?").

An agentic system needs this more than an ordinary web app does, for three reasons:

1. **Non-determinism.** The same input can give a different tool-call sequence. You need a record of what the agent actually did.
2. **Cost is a runtime property.** Tokens are money. If you don't measure tokens per scan, you can't enforce a budget or notice a prompt change that doubled the bill.
3. **Quality drifts silently.** A validator that suddenly rejects 70% of findings, or a gate that blocks every PR, still returns HTTP 200. Only business metrics show it.

An analogy: a hospital patient. **Logs** are the nurse's notes, time-stamped sentences about events ("10:42 patient complained of pain"). **Metrics** are the bedside monitor, numbers sampled over time (heart rate, blood pressure) that are cheap to store and easy to alert on. **Traces** are the patient's journey through the hospital (admission, then radiology, then surgery, then recovery), with how long each department took and which one caused the delay. You need all three, and you need them to share the same **patient id**. In CodeGuardian that id is `scan_id`.

```
                     one PR webhook  =  one trace  =  one scan_id
 ┌──────────────┐  A2A  ┌──────────────┐  MCP  ┌─────────────┐
 │ orchestrator │──────▶│ scanner-agent│──────▶│ analysis-mcp│   ← spans (timing + causality)
 │  (requests)  │       │ (requests)   │       │ (requests)  │
 └──────┬───────┘       └──────┬───────┘       └─────────────┘
        │ logs (traces table)  │ AOAI call (dependencies)
        ▼                      ▼
   ┌───────────────────────────────────────────────┐
   │ Application Insights / Log Analytics workspace│ ← KQL, workbook, alerts
   │ requests · dependencies · traces · customMetrics
   └───────────────────────────────────────────────┘
        ▲ metrics: scans, duration, tokens, findings, gate decisions
```

---

## 2. Level 1 · Foundations (beginner)

### 2.1 The three signals

| Signal | What it is | Good for | Cost profile | CodeGuardian example |
|---|---|---|---|---|
| **Log** | A time-stamped record of one event, ideally structured (JSON) | "What exactly happened?" and error details | Grows with traffic and verbosity; the most expensive at scale | `{"msg": "report rejected: count mismatch", "scan_id": "a1b2"}` |
| **Metric** | A number aggregated over time, with a few dimensions | Dashboards, SLOs, alerts, trends | Cheap and fixed-size: 1 or 1 million events cost the same per time series | `codeguardian.scan.duration` histogram, by `mode` |
| **Trace** | A tree of **spans**, each a timed operation with attributes, linked by a trace id | Latency breakdown, causality across services | Grows with traffic; tamed by sampling | Orchestrator → scanner → analysis-mcp → `run_bandit` |

A good rule of thumb: **alert on metrics, investigate with traces, explain with logs.**

### 2.2 Unstructured vs structured logs

An unstructured log is a sentence for a human:

```
2026-12-14 10:42:01 INFO Scan a1b2 finished with 3 findings in 92.4s
```

To count scans over 60 seconds, you'd have to parse that text with a regular expression. A **structured** log is a record with fields:

```json
{"ts": "2026-12-14T10:42:01", "level": "INFO", "logger": "codeguardian.orchestrator",
 "msg": "scan finished", "scan_id": "a1b2", "findings": 3, "duration_s": 92.4}
```

Now a query engine can filter on `duration_s > 60` directly. CodeGuardian already does this. Here is `common/logging.py` as it exists in the repo:

```python
scan_id_var: ContextVar[str | None] = ContextVar("scan_id", default=None)

# Mask obvious secrets before anything is written to logs.
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|token)(\s*[=:]\s*)(['\"]?)([^\s'\"]{4})[^\s'\"]*"),
    re.compile(r"\b(ghp_|github_pat_|sk-)([A-Za-z0-9_]{4})[A-Za-z0-9_]+"),
]


def mask_secrets(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(r"\1\2\3\4****", text)
    return _SECRET_PATTERNS[1].sub(r"\1\2****", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": mask_secrets(record.getMessage()),
            "scan_id": scan_id_var.get(),
        }
        if record.exc_info:
            payload["exc"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
```

Read it line by line:

- **`scan_id_var` is a `ContextVar`**, not a global. In async code, many scans run concurrently in one process. A global would be overwritten by whichever scan ran last. A `ContextVar` gives each asyncio task its own value: when a task is created, it copies the current context, so `scan_id_var.set("a1b2")` in one request handler is invisible to another. That is why the formatter can read `scan_id_var.get()` without being passed the id.
- **`mask_secrets` runs on every message and on every traceback.** Rule 5 in CLAUDE.md says no secrets in logs. The first pattern keeps the first 4 characters after `api_key=`, `token:` and similar, then writes `****`. The second catches GitHub tokens (`ghp_`, `github_pat_`) and `sk-` style keys. Masking is a safety net, not a licence to log secrets. The best defence is never passing a secret to a logger at all.
- **`setup_logging` replaces all root handlers** (`root.handlers[:] = [handler]`). That is deliberate: it stops duplicate lines when uvicorn or a library has already attached a handler. Remember it, because in Level 4 it interacts with the OpenTelemetry log handler, and getting the order wrong silently drops your logs from Application Insights.

Try it in a scratch folder (from the repo root, with the venv active):

```powershell
python -c "from common.logging import setup_logging, get_logger, scan_id_var; setup_logging(); scan_id_var.set('a1b2'); get_logger('codeguardian.demo').info('token=ghp_abcdefghijklmnop scan started')"
```

Expected output (one line):

```json
{"ts": "2026-12-14T10:42:01", "level": "INFO", "logger": "codeguardian.demo", "msg": "token=ghp_**** scan started", "scan_id": "a1b2"}
```

The first pattern matched `token=`, kept the first four characters of the value (`ghp_`) and replaced the rest with `****`. Now try strings the patterns *don't* know:

```powershell
python -c "from common.logging import mask_secrets; print(mask_secrets('Authorization: Bearer eyJhbGciOi.eyJzdWIi.sig')); print(mask_secrets('AccountName=st;AccountKey=abcdEFGH1234=='))"
```

Both come back **unmasked**: a bearer token and an Azure Storage `AccountKey` don't match either pattern. This is the fundamental limit of regex masking. It only catches the formats you thought of. Exercise 2 asks you to close these two gaps. Treat masking as defence in depth, and never log secrets on purpose.

### 2.3 ContextVar in async code: a runnable demonstration

```python
# scratch/ctx_demo.py
import asyncio
from contextvars import ContextVar

scan_id_var: ContextVar[str | None] = ContextVar("scan_id", default=None)


async def work(name: str) -> None:
    scan_id_var.set(name)
    await asyncio.sleep(0.01)  # other tasks run here
    print(name, "sees", scan_id_var.get())


async def main() -> None:
    await asyncio.gather(work("scan-A"), work("scan-B"), work("scan-C"))
    print("main sees", scan_id_var.get())


asyncio.run(main())
```

Output:

```
scan-A sees scan-A
scan-B sees scan-B
scan-C sees scan-C
main sees None
```

Each `gather` child runs in its own copied context. A plain global would have printed `scan-C` three times.

### 2.4 What a trace looks like

A **trace** is identified by a 128-bit **trace id**. It contains **spans**. Each span has:

- a **span id** (64-bit) and a **parent span id** (empty for the root span)
- a **name** (`POST /scans`, `scan_files`, `chat gpt-4.1`)
- a **kind**: `SERVER` (handles an incoming request), `CLIENT` (makes an outgoing call), `INTERNAL` (in-process work), `PRODUCER` or `CONSUMER` (messaging)
- **start and end times**
- **attributes**: key-value pairs such as `http.response.status_code=200` or `codeguardian.scan_id=a1b2`
- **status**: `UNSET`, `OK` or `ERROR`
- **events**: time-stamped annotations inside the span (exceptions are recorded as events)

```
trace 4bf92f3577b34da6a3ce929d0e0e4736
└─ POST /webhooks/github            SERVER  orchestrator      2m41s
   ├─ graph.scan                    INTERNAL orchestrator     1m50s
   │  └─ POST scanner-agent         CLIENT   orchestrator     1m49s
   │     └─ POST /  (A2A)           SERVER   scanner-agent    1m49s
   │        ├─ POST analysis-mcp    CLIENT   scanner-agent      38s
   │        │  └─ tools/call run_bandit  SERVER analysis-mcp    37s
   │        └─ chat gpt-4.1  ×6     CLIENT   scanner-agent    1m05s
   ├─ graph.validate_findings ...
   └─ graph.decide_pr               INTERNAL orchestrator      12ms
```

The tree tells you immediately that `run_bandit` and the LLM calls are where the time goes, and that the gate decision itself is trivial.

### 2.5 Metrics: instruments

OpenTelemetry has a small set of metric **instruments**. Choose by the question:

| Instrument | Use when | Example |
|---|---|---|
| **Counter** | A value that only goes up; you care about the rate or total | scans started, tokens used, findings reported |
| **UpDownCounter** | A value that goes up and down | scans currently in progress |
| **Histogram** | A distribution of measurements; you want averages and percentiles | scan duration, tokens per LLM call |
| **Gauge** (sync or observable) | The current value of something sampled | queue length, Cosmos RU remaining |

Each recorded value can carry **attributes** (dimensions), such as `{"severity": "critical", "category": "vulnerability"}`. Each unique combination of attribute values is a separate **time series**. Keep the number of distinct values small. Never put `scan_id` on a metric: it would create one time series per scan, which is called **cardinality explosion**. Put `scan_id` on spans and logs instead.

### 2.6 First OpenTelemetry program (console output, no Azure)

Install into a scratch venv (`pip install opentelemetry-sdk`), then:

```python
# scratch/otel_hello.py
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "hello"}))
provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
trace.set_tracer_provider(provider)

tracer = trace.get_tracer("demo")

with tracer.start_as_current_span("scan") as scan:
    scan.set_attribute("codeguardian.files", 12)
    with tracer.start_as_current_span("run_bandit") as child:
        child.set_attribute("codeguardian.tool", "bandit")
```

The console shows two JSON blobs. `run_bandit` is printed first, because spans are exported when they **end**, and the child ends first. Check that both have the same `trace_id` and that `run_bandit`'s `parent_id` equals `scan`'s `span_id`. That parent link is all a trace is.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 The OpenTelemetry architecture

OpenTelemetry (OTel) is a vendor-neutral CNCF standard. It separates the **API**, which your code and libraries call, from the **SDK**, which decides what happens to the data, and from **exporters**, which ship it somewhere.

```
 your code / libraries                     SDK (configured once at startup)
 ─────────────────────                     ──────────────────────────────────────────
 trace.get_tracer(...)  ──▶  TracerProvider ─▶ SpanProcessors ─▶ Sampler ─▶ SpanExporter ─▶ Azure Monitor
 metrics.get_meter(...) ──▶  MeterProvider  ─▶ MetricReader (periodic)   ─▶ MetricExporter ─▶ Azure Monitor
 logging.getLogger(...) ──▶  LoggerProvider ─▶ LogRecordProcessor        ─▶ LogExporter    ─▶ Azure Monitor
                               ▲
                        Resource: service.name, service.namespace, service.version, cloud.*, ...
```

Key ideas:

- **The API is a no-op until an SDK is installed.** Libraries such as the httpx instrumentation call the API. If you never configure a provider, nothing is recorded and nothing breaks. That is why libraries can ship instrumentation safely.
- **Resource** describes *who* is emitting the telemetry. `service.name` becomes the **cloud role name** in Application Insights, the box label on the Application Map. If two services share an App Insights resource and both use the default name, the map collapses them into one node. Microsoft's docs say this explicitly: set cloud role names when several services send telemetry to the same resource.
- **SpanProcessor** gets `on_start` and `on_end` callbacks for every span. `BatchSpanProcessor` buffers and exports in the background (production). `SimpleSpanProcessor` exports synchronously (tests and demos). You can write your own, for example to stamp `scan_id` on every span.
- **Sampler** decides at span start whether to record a trace. More in Level 3.
- **MetricReader** collects aggregated metrics on a timer (for example every 60 seconds) and pushes them to the exporter.
- **Exporter** converts to a wire format: OTLP (the OTel standard protocol), console, or Azure Monitor's ingestion format.

### 3.2 Context propagation

Inside one process, the "current span" lives in an OTel **Context**, which is itself built on Python `contextvars`. That's why `start_as_current_span` nests correctly inside async code.

Across processes, the context has to travel in the request. OTel uses the **W3C Trace Context** standard: an HTTP header

```
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
             │  └──────── trace id (32 hex) ────────┘ └ parent span ┘ └ flags (01 = sampled)
             version
```

and optionally `tracestate`. A **propagator** injects the header on outgoing calls and extracts it on incoming requests. The default propagators are `tracecontext` and `baggage`. **Baggage** is a second header (`baggage: scan_id=a1b2`) that carries arbitrary key-value pairs downstream. It is useful for business ids, but it is sent in clear text to every downstream service, so never put secrets or personal data in it, and never trust inbound baggage from the public internet.

Who injects and extracts? **Instrumentation libraries**:

- `opentelemetry-instrumentation-httpx`: wraps `httpx.Client` and `httpx.AsyncClient`, creates a `CLIENT` span per request, and injects `traceparent`. The A2A Python SDK and the MCP Python SDK both use httpx, so A2A and MCP calls are covered.
- `opentelemetry-instrumentation-fastapi`: wraps your FastAPI app, extracts `traceparent`, and creates a `SERVER` span per request.

So the trace crosses orchestrator → scanner → analysis-mcp without you writing any propagation code, as long as **both sides are instrumented**. If one hop is missing instrumentation, the trace splits into two disconnected traces at that point. This is the most common "my trace is broken" cause.

Manual propagation, for cases with no instrumentation library (for example, putting the context into an A2A message's metadata, or into a queue message):

```python
from opentelemetry.propagate import inject, extract
from opentelemetry import trace

carrier: dict[str, str] = {}
inject(carrier)  # carrier == {"traceparent": "00-...-01"}
# ... send carrier along with your message ...

ctx = extract(carrier)  # on the receiving side
with trace.get_tracer("x").start_as_current_span("handle", context=ctx):
    ...
```

### 3.3 Metrics API in practice

```python
from opentelemetry import metrics

meter = metrics.get_meter("codeguardian")  # one meter per library/component

scans = meter.create_counter(
    "codeguardian.scans", unit="{scan}", description="Scans finished, by mode and outcome"
)
scan_duration = meter.create_histogram(
    "codeguardian.scan.duration", unit="s", description="End-to-end scan time"
)
in_progress = meter.create_up_down_counter("codeguardian.scans.active", unit="{scan}")

in_progress.add(1, {"mode": "pr"})
# ... do the scan ...
scans.add(1, {"mode": "pr", "decision": "BLOCK"})
scan_duration.record(92.4, {"mode": "pr"})
in_progress.add(-1, {"mode": "pr"})
```

Naming conventions from the OTel spec: lowercase, dot-separated namespaces (`codeguardian.scan.duration`), units in UCUM (`s`, `ms`, `By`, or `{token}` for a counted thing in curly braces). Create instruments **once** at module import time and reuse them. Creating them inside a hot loop is wasteful.

### 3.4 The Azure Monitor OpenTelemetry distro

Application Insights is the Azure Monitor feature for application telemetry. A modern **workspace-based** App Insights resource stores its data in a Log Analytics workspace (here `law-codeguardian`, created by `infra/provision.sh`).

You *could* wire up the TracerProvider, MeterProvider, LoggerProvider and Azure Monitor exporters yourself. Microsoft ships a **distro**, a pre-configured bundle that does it in one call.

> **Version-sensitive: which package?** As of late 2026 there are two Microsoft Python distros:
> - **`azure-monitor-opentelemetry`** with `from azure.monitor.opentelemetry import configure_azure_monitor`. This is the long-standing Azure Monitor OpenTelemetry Distro. This guide uses it (verified against 1.8.12, released November 2026, which supports Python 3.10 to 3.14).
> - **`microsoft-opentelemetry`** with `from microsoft.opentelemetry import use_microsoft_opentelemetry` (called with `enable_azure_monitor=True`). This is the newer Microsoft OpenTelemetry Distro, which Microsoft Learn now recommends for *new* apps. Apps already on `azure-monitor-opentelemetry` need no action.
>
> Microsoft's docs say: **don't initialise both in one process.** Pick one per service. The concepts in this guide (resource, spans, metrics, sampling, KQL) are identical. Run `pip show azure-monitor-opentelemetry` and read the package's PyPI page before you copy parameters.

Install:

```powershell
pip install azure-monitor-opentelemetry
pip show azure-monitor-opentelemetry   # note the version in your design note
```

Install **only the distro** and let pip choose the matching `opentelemetry-sdk` and instrumentation versions. If you also pin or upgrade `opentelemetry-sdk` separately, you can end up with incompatible pairs. While writing this guide, installing the latest SDK first and the distro second gave `ImportError: cannot import name 'LogData' from 'opentelemetry.sdk._logs'`. A fresh venv with only the distro fixed it.

Minimal use:

```python
import logging
from azure.monitor.opentelemetry import configure_azure_monitor

configure_azure_monitor(logger_name="codeguardian")  # reads APPLICATIONINSIGHTS_CONNECTION_STRING
logging.getLogger("codeguardian.demo").warning("hello from CodeGuardian")
```

What `configure_azure_monitor` does:

1. Reads the **connection string** from the `connection_string=` argument or from `APPLICATIONINSIGHTS_CONNECTION_STRING`.
2. Creates and globally registers a TracerProvider, MeterProvider and LoggerProvider with Azure Monitor exporters.
3. Attaches an OTel logging handler to the logger named by `logger_name` (root if not given), so `logging` records become rows in the `traces` table.
4. Turns on bundled **instrumentations**: in 1.8.x that covers `azure_sdk`, `django`, `fastapi`, `flask`, `httpx`, `psycopg2`, `requests`, `urllib` and `urllib3`. Older versions did not bundle httpx. If yours doesn't, install `opentelemetry-instrumentation-httpx` and call `HTTPXClientInstrumentor().instrument()`.
5. Enables Live Metrics and performance counters by default.

The keyword arguments you'll use (all verified in the 1.8.12 docstring):

| Keyword | Purpose |
|---|---|
| `connection_string` | Explicit connection string. Prefer the environment variable. |
| `credential` | A `TokenCredential` for **Entra ID authenticated ingestion**, for example `ManagedIdentityCredential(client_id=...)` |
| `logger_name` | Collect only this logger's tree, which keeps the SDK's own chatter out |
| `resource` | An OTel `Resource` with `service.name` and friends |
| `instrumentation_options` | `{"flask": {"enabled": False}}` and so on |
| `span_processors`, `log_record_processors`, `metric_readers`, `views` | Plug in your own pipeline pieces |
| `sampling_ratio` / `traces_per_second` | Fixed-percentage or rate-limited sampling (see Level 3) |
| `enable_live_metrics`, `enable_performance_counters` | Feature toggles |
| `disable_offline_storage`, `storage_directory` | Local retry buffer for failed exports |
| `enable_trace_based_sampling_for_logs` | Drop logs that belong to unsampled traces (default `False`) |

**Where the connection string comes from.** It's on the App Insights resource's *Overview* page. It contains an instrumentation key and an ingestion endpoint. It's not an admin credential: it only allows *sending* telemetry. But anyone who has it can flood your resource with junk and run up the bill. So keep it out of git (`.env` locally, a Key Vault secret plus `secretref:` in Container Apps), and in production turn on **Entra ID authenticated ingestion**: give the managed identity the **Monitoring Metrics Publisher** role on the App Insights resource, pass `credential=`, and then disable local (key-based) authentication on the resource, so the string alone can no longer write data.

### 3.5 Where telemetry lands: the tables

Each OTel signal maps to an App Insights table. The classic names, which you use in the App Insights *Logs* blade, are in the first column. The same data appears in the Log Analytics workspace under the `App*` names.

| OTel signal | App Insights table | Workspace table | Key columns |
|---|---|---|---|
| `SERVER` span (incoming HTTP) | `requests` | `AppRequests` | `name`, `duration` (ms), `resultCode`, `success`, `operation_Id`, `cloud_RoleName`, `customDimensions` |
| `CLIENT` / `INTERNAL` span | `dependencies` | `AppDependencies` | `target`, `type` (`HTTP`, `InProc`, ...), `name`, `duration`, `success`, `customDimensions` |
| Log record | `traces` | `AppTraces` | `message`, `severityLevel` (0 to 4), `customDimensions` |
| Exception (span event or `logger.exception`) | `exceptions` | `AppExceptions` | `type`, `outerMessage`, `details` |
| Custom metric | `customMetrics` | `AppMetrics` | `name`, `value`, `valueCount`, `valueSum`, `valueMin`, `valueMax`, `customDimensions` |

Two naming traps:

- The App Insights **`traces` table holds *logs*,** not OTel traces. OTel traces are spread across `requests` and `dependencies`, joined by `operation_Id` (the trace id) and `operation_ParentId`.
- **Span attributes** and **log `extra` fields** go into the `customDimensions` dynamic column. Read them in KQL with `tostring(customDimensions["codeguardian.scan_id"])`.

### 3.6 Auto-instrumenting FastAPI and httpx

With the distro configured *before* the FastAPI app object is created, every request is traced automatically. If you configure telemetry after the app object exists, or use another framework, instrument explicitly:

```python
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

app = FastAPI()
FastAPIInstrumentor.instrument_app(app, excluded_urls="health")  # don't trace probes
HTTPXClientInstrumentor().instrument()
```

Exclude `/health`. Container Apps probes it every few seconds, and those traces are pure noise and cost. The environment-variable equivalent is `OTEL_PYTHON_FASTAPI_EXCLUDED_URLS=health`.

**MCP servers built on FastMCP** expose a Starlette app, not a FastAPI app, so the FastAPI instrumentor doesn't see them. Either mount the MCP app inside a FastAPI app (which also gives you `/health` for free), or wrap it in the generic ASGI middleware:

```python
from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

app = OpenTelemetryMiddleware(mcp.streamable_http_app())  # version-sensitive: check your mcp SDK
```

### 3.7 Custom spans

Auto-instrumentation shows HTTP hops. It doesn't know that a hop *means* "validate findings". Add `INTERNAL` spans around the units of work you want to see:

```python
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer("codeguardian.validator")


async def validate(findings):
    with tracer.start_as_current_span("validate_findings") as span:
        span.set_attribute("codeguardian.findings.in", len(findings))
        try:
            kept = await _do_validate(findings)
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
        span.set_attribute("codeguardian.findings.kept", len(kept))
        return kept
```

`start_as_current_span` used as a context manager already records exceptions and sets the `ERROR` status when an exception escapes. The explicit version above is there so you can see what happens. Attribute values must be primitive types (str, bool, int, float) or homogeneous lists of them. A dict or a Pydantic model is not allowed, so serialise first, or better, don't attach large payloads at all.

### 3.8 Structured logs into Application Insights with custom dimensions

The OTel logging handler copies non-standard `LogRecord` attributes into `customDimensions`. So pass data via `extra=`:

```python
log.info("gate decided", extra={"decision": "BLOCK", "blocking_findings": 2})
```

To get `scan_id` on **every** log record without remembering `extra=`, add a `logging.Filter` that copies it from the ContextVar onto the record:

```python
class ScanIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.scan_id = scan_id_var.get()
        return True
```

Logs inside an active span automatically get `operation_Id` (the trace id), so in KQL you can jump from a log line to its whole trace.

### 3.9 GenAI semantic conventions

**Semantic conventions** are agreed attribute names, so every tool understands `http.response.status_code` the same way. OTel has GenAI conventions for LLM calls, tool executions and agents. Using them means the Foundry tracing UI, App Insights' agent views and third-party tools can interpret your spans.

> **Version-sensitive.** The GenAI conventions are still in **Development** (not stable) status and have moved to their own repository, `open-telemetry/semantic-conventions-genai`. Names have changed before: `gen_ai.system` was replaced by `gen_ai.provider.name`, and the token attributes were renamed from `prompt_tokens`/`completion_tokens` to `input_tokens`/`output_tokens`. Check the repository before you rely on a name.

The attributes most useful to CodeGuardian, as currently documented:

| Attribute / metric | Meaning | Example |
|---|---|---|
| `gen_ai.operation.name` | Kind of operation | `chat`, `embeddings`, `execute_tool`, `invoke_agent` |
| `gen_ai.provider.name` | Model provider | `azure.ai.openai` |
| `gen_ai.request.model` | Model or deployment requested | `chat` (our deployment name) |
| `gen_ai.response.model` | Model that actually answered | `gpt-4.1-2025-04-14` |
| `gen_ai.request.temperature` | Sampling temperature | `0` |
| `gen_ai.usage.input_tokens` / `gen_ai.usage.output_tokens` | Token usage | `3120` / `640` |
| `gen_ai.response.finish_reasons` | Why generation stopped | `["stop"]` |
| `gen_ai.tool.name` | Tool executed | `run_bandit` |
| `gen_ai.agent.name` | Agent name | `scanner-agent` |
| metric `gen_ai.client.token.usage` | Histogram of tokens, with `gen_ai.token.type` = `input` or `output` | |
| metric `gen_ai.client.operation.duration` | Histogram of LLM call latency (s) | |

Span names follow `{gen_ai.operation.name} {gen_ai.request.model}`, so `chat chat` for our deployment named `chat` (it looks odd but follows the convention), and `execute_tool run_bandit`.

Instrumentation packages exist that emit these automatically. Examples are `opentelemetry-instrumentation-openai-v2` for the `openai` client, and the Azure AI / LangChain tracers in `langchain-azure-ai`. Their maturity varies, and some capture **prompt and completion content** if you set a flag. For CodeGuardian, **leave content capture off**: prompts contain repository source code, and that must not be copied into a telemetry store with a different retention period and access list. In Level 4 you'll emit the few attributes you need yourself, which avoids depending on a beta package.

### 3.10 KQL from zero

KQL (Kusto Query Language) is a **pipeline** language. Start with a table and pipe it through operators, top to bottom:

```kusto
requests                                   // 1. source table
| where timestamp > ago(1h)                // 2. filter rows
| where cloud_RoleName == "orchestrator"
| project timestamp, name, duration, resultCode, success   // 3. choose columns
| order by duration desc                   // 4. sort
| take 20                                  // 5. limit
```

The operators you need for 90% of the work:

| Operator | Purpose | Example |
|---|---|---|
| `where` | Filter | `where success == false` |
| `project` | Select or rename columns | `project scan=tostring(customDimensions["codeguardian.scan_id"])` |
| `extend` | Add computed columns | `extend secs = duration / 1000.0` |
| `summarize` | Group and aggregate | `summarize count(), avg(duration) by cloud_RoleName` |
| `bin()` | Bucket time | `summarize count() by bin(timestamp, 1d)` |
| `percentile()` | Percentiles | `summarize percentile(duration, 95)` |
| `countif()`, `sumif()` | Conditional aggregates | `countif(resultCode startswith "5")` |
| `join` | Combine tables | `requests \| join kind=inner dependencies on operation_Id` |
| `union` | Stack tables | `union requests, dependencies` |
| `render` | Chart | `render timechart` |
| `let` | Variables or inline tables | `let window = 7d;` |
| `todynamic`, `tostring`, `toreal` | Convert dynamic fields | `toreal(customDimensions["tokens"])` |

Useful starter queries:

```kusto
// Slowest operations per service in the last 24 h
requests
| where timestamp > ago(24h)
| summarize p50=percentile(duration,50), p95=percentile(duration,95), n=count()
    by cloud_RoleName, name
| order by p95 desc

// Which downstream calls fail? (AOAI 429s, Search, MCP)
dependencies
| where timestamp > ago(24h) and success == false
| summarize failures=count() by cloud_RoleName, target, resultCode
| order by failures desc

// Error logs with their scan id
traces
| where timestamp > ago(24h) and severityLevel >= 3
| project timestamp, cloud_RoleName, message, scan_id=tostring(customDimensions["scan_id"]), operation_Id
```

Before writing your first query, check whether data is flowing at all. Run `requests | take 5`. If it's empty after 5 minutes of traffic, the problem is configuration, not your query.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Sampling: what it is, and why your counts are still right

At 5 PRs a minute with 30 spans per scan, you emit 150 spans a minute. That's fine. A busy team running a full scan on every push might emit 100 times more. **Sampling** keeps a fraction of *traces* (not individual spans) to control cost.

- **Head sampling** decides at the root span, based on the trace id, and the decision propagates via the `traceparent` flags (`-01` sampled, `-00` not). All services then keep or drop the same trace, so you never get half a trace. The `ParentBased` sampler is what makes downstream services respect the upstream decision.
- **Fixed-percentage** (`sampling_ratio=0.25`) keeps about 25% of traces. Application Insights records the sample rate on each item (`itemCount`), and its built-in experiences scale counts back up.
- **Rate-limited** (`traces_per_second=5.0`) keeps at most about N traces per second. The 1.8.x distro documents this as its **default (5 traces per second)**, so in a low-traffic project you'll usually keep everything. When traffic spikes, the cap protects the bill.
- **Metrics are never sampled.** This is a key design consequence: compute business KPIs such as scans per day, block rate and tokens per scan from **metrics**, not by counting sampled `requests` rows. Sampled tables need `sum(itemCount)` instead of `count()`.
- **Logs** are not sampled by default in the Python distro. `enable_trace_based_sampling_for_logs=True` drops logs belonging to unsampled traces.

Sampling can also be set via the environment: `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG`. The Microsoft distros document sampler names `microsoft.fixed_percentage` and `microsoft.rate_limited` for this (version-sensitive).

For CodeGuardian's volume, keep 100% of traces in dev and a rate limit in prod. A gate system's traces are also an audit aid, so don't sample PR-mode traces too aggressively.

### 4.2 Cardinality and cost

Application Insights and Log Analytics bill mainly by **GB ingested** (and then by retention beyond the included period). The big cost drivers are:

1. **Verbose logs.** `DEBUG` in production, logging whole prompts or file contents, or logging inside per-line loops. Ship `INFO` and above, and log *events*, not *data*.
2. **High-cardinality metric dimensions.** `scan_id`, `file_path`, `pr_number` or user ids as metric attributes. Each unique value is a time series. Allowed CodeGuardian dimensions: `mode` (scan or pr), `decision` (3 values), `severity` (4), `category` (4), `agent` (6), `tool` (about 10), `outcome` (ok or error). That's small and bounded.
3. **Health-probe traces.** Exclude `/health`.
4. **Large span attributes.** Never attach code snippets or LLM outputs to spans.

Practical guard rails: set a **daily cap** on the workspace while learning, check *Usage and estimated costs* in App Insights weekly, and set the Phase 13 budget alert (Skill 3 covers it).

### 4.3 Failure modes of the telemetry pipeline itself

| Failure | Effect | Mitigation |
|---|---|---|
| Ingestion endpoint unreachable | Exporter retries; spans buffered and, by default, written to local offline storage for retry | Fine for brief outages. Never block the request path on telemetry. |
| Process exits before export | Last batch lost (common in short CLI jobs such as `evaluate.py`) | Call `trace.get_tracer_provider().force_flush()` and the meter provider's `force_flush()` before exit |
| Two distros, or a distro plus a manual provider | Duplicate or missing telemetry, warnings about overriding the global provider | Configure exactly once, in one function, guarded by a flag |
| `setup_logging()` called after the distro | Root handlers replaced, so the OTel log handler is removed and logs never reach App Insights | Call `setup_logging()` **first**, or use `logger_name="codeguardian"` so the handler sits on a named logger that `setup_logging` doesn't touch |
| Uvicorn with `--workers N` or `--reload` | Telemetry configured in the parent process, not in workers | Configure inside the app module (imported by each worker), not in a launcher script |
| Windows: "Could not set secure permissions on storage folder" | Offline retry storage disabled (harmless locally) | Ignore in dev, or pass `disable_offline_storage=True` |

**Telemetry must never fail a scan.** Wrap custom metric recording in code that cannot raise in normal use (OTel API calls are designed not to raise), and never make the gate decision depend on telemetry.

### 4.4 Security of telemetry

Telemetry is a data store with its own readers, so treat it under the same rules as everything else:

- **No secrets, no source code, no prompts** in logs or span attributes. `mask_secrets` is the net, and discipline is the real control.
- **Untrusted text.** Finding titles and file paths come from repositories. When you put them in a log message and later render it in a workbook, it's just text, which is fine. But never build KQL from untrusted input in tooling (KQL injection), and never auto-act on log content.
- **Access control.** Grant *Monitoring Reader* or *Log Analytics Reader* to people who need dashboards. Workspace data includes PR numbers and repository names.
- **Retention.** Keep the default (30 to 90 days) unless your audit policy says otherwise. Gate decisions and overrides belong in **Cosmos** (the system of record). Telemetry is not an audit log.
- **Entra ID ingestion** (Section 3.4) stops anyone who obtains the connection string from writing data.

### 4.5 Testing your instrumentation

You can unit-test that the right spans and metrics are emitted, without Azure, using the SDK's in-memory exporters:

```python
# tests/test_telemetry.py  (sketch)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader


def test_decide_pr_emits_gate_metric(monkeypatch):
    exporter = InMemorySpanExporter()
    tp = TracerProvider()
    tp.add_span_processor(SimpleSpanProcessor(exporter))
    reader = InMemoryMetricReader()
    mp = MeterProvider(metric_readers=[reader])
    # Inject the providers into your module instead of using the globals.
    # Global providers can only be set once per process, which makes tests order-dependent.
    ...
    names = [s.name for s in exporter.get_finished_spans()]
    assert "decide_pr" in names
    data = reader.get_metrics_data()
    # walk data.resource_metrics -> scope_metrics -> metrics; find codeguardian.gate.decisions
```

The design lesson: **write telemetry helpers that accept a tracer or meter** (or fetch them lazily from the provider), so tests can inject in-memory versions. `trace.set_tracer_provider` can be called only once per process.

### 4.6 Alerting philosophy

Alert on **symptoms users feel**, with a clear action, not on every error:

| Alert | Signal | Why it matters | First action |
|---|---|---|---|
| Gate fail-closed rate > 20% over 30 min | `codeguardian.gate.decisions{reason=fail_closed}` | PRs are blocked by *our* failures, not by their code | Check `exceptions` and dependency failures |
| p95 PR gate latency > 5 min | `codeguardian.scan.duration{mode=pr}` | Breaks the success criterion | Look at the slowest traces |
| AOAI 429s > 10 in 15 min | `dependencies` where `resultCode == 429` | Quota exhaustion, which leads to timeouts and then fail-closed | Lower fan-out, raise capacity |
| Tokens per day > budget × 0.8 | `codeguardian.llm.tokens` | Cost runaway (a loop, a huge repository) | Inspect the top scans by tokens |
| No scans for 24 h on a weekday | `codeguardian.scans` | The webhook is broken (for example, a 401 after secret rotation) | Check GitHub App delivery logs |

Alerts route to an **action group** (email, Teams webhook, and so on). Start with email.

---

## 5. Level 4 · Applying it in CodeGuardian

This section is the Phase 13 build. Phases 1 to 12 come first. Where code doesn't exist yet, it's marked **you will build this**.

### 5.1 Step 1: create Application Insights (workspace-based)

`infra/provision.sh` created the Log Analytics workspace `law-codeguardian` but not App Insights. Add a small script, **infra/observability.sh** (*you will build this*), in the same idempotent style:

```bash
#!/usr/bin/env bash
# Phase 13 - Application Insights (workspace-based), Entra ingestion role, action group.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; source "$HERE/.deploy.env"
APPI="appi-codeguardian"; LAW="law-codeguardian"; AG="ag-codeguardian"
ALERT_EMAIL="${ALERT_EMAIL:?set ALERT_EMAIL=you@example.com}"

LAW_RID=$(az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query id -o tsv)
az monitor app-insights component show -g "$RG" --app "$APPI" -o none 2>/dev/null || \
  az monitor app-insights component create -g "$RG" --app "$APPI" -l "$LOC" \
    --workspace "$LAW_RID" --application-type web -o none

APPI_RID=$(az monitor app-insights component show -g "$RG" --app "$APPI" --query id -o tsv)
MI_PRINCIPAL=$(az identity show -g "$RG" -n id-codeguard --query principalId -o tsv)
az role assignment create --assignee-object-id "$MI_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role "Monitoring Metrics Publisher" --scope "$APPI_RID" -o none 2>/dev/null || true

az monitor action-group create -g "$RG" -n "$AG" --short-name cgalerts \
  --action email owner "$ALERT_EMAIL" -o none

# Store the connection string in Key Vault (never in .deploy.env, which only holds endpoints).
CONN=$(az monitor app-insights component show -g "$RG" --app "$APPI" --query connectionString -o tsv)
KV_NAME=$(echo "$KEYVAULT_URL" | sed -E 's#https://([^.]+)\..*#\1#')
az keyvault secret set --vault-name "$KV_NAME" -n appinsights-connection-string --value "$CONN" -o none
echo "APPI_RID=$APPI_RID" >> "$HERE/.deploy.env"
```

PowerShell equivalent for the one value you need locally:

```powershell
$conn = az monitor app-insights component show -g rg-codeguardian-dev --app appi-codeguardian --query connectionString -o tsv
# Paste into .env as APPLICATIONINSIGHTS_CONNECTION_STRING=... (never commit .env)
```

> `az monitor app-insights` lives in the `application-insights` CLI extension, which the CLI installs on first use. Check `az monitor app-insights component create -h` against your CLI version.

Then add the key to `.env.example`, blank, next to the other optional keys:

```
# Observability (blank = telemetry printed to console / disabled)
APPLICATIONINSIGHTS_CONNECTION_STRING=
```

In Container Apps, pass it as a secret reference, following the same pattern as `webhook-secret`:

```bash
az containerapp secret set -g "$RG" -n orchestrator \
  --secrets appinsights-cs=keyvaultref:${KEYVAULT_URL}secrets/appinsights-connection-string,identityref:$IDENTITY_ID
az containerapp update -g "$RG" -n orchestrator \
  --set-env-vars APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appinsights-cs OTEL_SERVICE_NAME=orchestrator
```

Repeat for each app with its own `OTEL_SERVICE_NAME`: `scanner-agent`, `validator-agent`, `report-agent`, `report-validator-agent`, `pr-gate-agent`, `repo-mcp`, `analysis-mcp`, `github-mcp`.

### 5.2 Step 2: `common/telemetry.py`, one bootstrap for every service (*you will build this*)

The design goals: configure once; work with no connection string (console output in dev, so nothing crashes); stamp `scan_id` on every span; use Entra ID ingestion in Azure; and expose pre-created instruments so services don't each invent metric names.

```python
"""Telemetry bootstrap shared by every CodeGuardian service.

Call order in each service's main.py:
    setup_logging(settings.log_level)     # common/logging.py - replaces root handlers
    setup_telemetry("scanner-agent")      # then attach OTel on top
"""

from __future__ import annotations

import logging
import os

from opentelemetry import metrics, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor

from common.logging import scan_id_var

_configured = False
log = logging.getLogger("codeguardian.telemetry")


class ScanIdSpanProcessor(SpanProcessor):
    """Copy the current scan_id (from common.logging's ContextVar) onto every span."""

    def on_start(self, span, parent_context=None) -> None:
        scan_id = scan_id_var.get()
        if scan_id:
            span.set_attribute("codeguardian.scan_id", scan_id)


def setup_telemetry(service_name: str) -> None:
    global _configured
    if _configured:
        return
    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", service_name),
            "service.namespace": "codeguardian",
            "service.version": os.getenv("APP_VERSION", "dev"),  # set to the git SHA at deploy
        }
    )
    if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        from azure.monitor.opentelemetry import configure_azure_monitor

        credential = None
        if os.getenv("AZURE_CLIENT_ID"):  # set in Container Apps for the user-assigned identity
            from azure.identity import ManagedIdentityCredential

            credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
        configure_azure_monitor(
            resource=resource,
            logger_name="codeguardian",  # name all loggers codeguardian.<service>.<module>
            span_processors=[ScanIdSpanProcessor()],
            credential=credential,
        )
    else:
        # Local dev without App Insights: spans to the console, metrics every 60 s.
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import ConsoleMetricExporter, PeriodicExportingMetricReader
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

        tp = TracerProvider(resource=resource)
        tp.add_span_processor(ScanIdSpanProcessor())
        if os.getenv("OTEL_CONSOLE", "0") == "1":  # opt in; console spans are noisy
            tp.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(tp)
        reader = PeriodicExportingMetricReader(ConsoleMetricExporter(), export_interval_millis=60_000)
        metrics.set_meter_provider(
            MeterProvider(
                resource=resource, metric_readers=[reader] if os.getenv("OTEL_CONSOLE") == "1" else []
            )
        )
    _configured = True
    log.info("telemetry configured", extra={"service": service_name})


# ---- shared instruments (created lazily from the global meter) -----------------------------
_meter = metrics.get_meter("codeguardian")

SCANS = _meter.create_counter(
    "codeguardian.scans", unit="{scan}", description="Finished scans by mode and decision"
)
SCAN_DURATION = _meter.create_histogram(
    "codeguardian.scan.duration", unit="s", description="End-to-end scan duration"
)
TOKENS = _meter.create_counter(
    "codeguardian.llm.tokens", unit="{token}", description="LLM tokens by agent and type (input/output)"
)
TOOL_CALLS = _meter.create_counter(
    "codeguardian.tool.calls", unit="{call}", description="MCP tool calls by tool and outcome"
)
FINDINGS = _meter.create_counter(
    "codeguardian.findings", unit="{finding}", description="Findings by stage, severity and category"
)
GATE_DECISIONS = _meter.create_counter(
    "codeguardian.gate.decisions", unit="{decision}", description="PR gate decisions by decision and reason"
)
VALIDATOR_REVIEWED = _meter.create_counter(
    "codeguardian.validator.reviewed",
    unit="{finding}",
    description="Findings reviewed by the Code Validator, by verdict",
)
```

Why create the instruments at module import time, before `setup_telemetry` runs? `metrics.get_meter` returns a **proxy** meter while no provider is set, and the proxy forwards to the real provider once one is registered. Python OTel supports this. If you prefer to be explicit, wrap the instruments in a function that is called after setup.

> I tested this module (console branch and Azure branch, with a dummy connection string) against `azure-monitor-opentelemetry` 1.8.12 and `opentelemetry-sdk` 1.45.x. Re-check against the versions you install.

**Logger naming.** Because `logger_name="codeguardian"`, only loggers named `codeguardian` or `codeguardian.*` reach App Insights. Use `get_logger("codeguardian.scanner.agent")` and not `get_logger(__name__)`, which would give `services.scanner_agent.agent`. Those records would still be printed by `JsonFormatter` to stdout, which Container Apps sends to Log Analytics (`ContainerAppConsoleLogs_CL`), but they would not appear in the App Insights `traces` table correlated with spans. And because `setup_logging()` only replaces the **root** logger's handlers, it doesn't remove the OTel handler on the `codeguardian` logger, whatever order you call them in. That's the robust choice.

Improve `JsonFormatter` too, so stdout logs can be correlated with traces. This is a small change to `common/logging.py` (do it when you reach Phase 13):

```python
from opentelemetry import trace as _trace

# inside JsonFormatter.format, after building payload:
ctx = _trace.get_current_span().get_span_context()
if ctx.is_valid:
    payload["trace_id"] = format(ctx.trace_id, "032x")
    payload["span_id"] = format(ctx.span_id, "016x")
```

### 5.3 Step 3: wire it into each FastAPI service

Every service's `main.py` (orchestrator, five agents, three MCP servers) starts the same way:

```python
# services/scanner_agent/main.py  (you will build this; shape shared by all services)
from fastapi import FastAPI
from common.config import get_settings
from common.logging import setup_logging, get_logger
from common.telemetry import setup_telemetry

settings = get_settings()
setup_logging(settings.log_level)
setup_telemetry("scanner-agent")  # BEFORE FastAPI() so auto-instrumentation hooks in

app = FastAPI(title="scanner-agent")
log = get_logger("codeguardian.scanner")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
```

Set `OTEL_PYTHON_FASTAPI_EXCLUDED_URLS=health` in each container's env vars.

**Getting `scan_id` into the ContextVar on each hop.** The orchestrator creates `scan_id`. Each A2A request carries it in the task metadata (see the a2a-agent-service skill, step 4). At the top of each agent's task handler:

```python
token = scan_id_var.set(task_metadata["scan_id"])
try:
    result = await agent.run(payload)
finally:
    scan_id_var.reset(token)  # don't leak into the next task on this worker
```

Because the `ScanIdSpanProcessor` runs at span start, every span created inside the handler (custom spans, httpx client spans to MCP, Azure SDK spans to Search) carries `codeguardian.scan_id`. The trace id ties the hops together structurally, and `scan_id` lets you find the trace from the business side ("show me scan a1b2").

Optionally put `scan_id` in **baggage** at the orchestrator, so MCP servers (which don't receive A2A metadata) can read it too. Baggage only flows internally here: the orchestrator is the only public ingress, and GitHub doesn't send baggage. Even so, **don't trust baggage at the orchestrator's public edge.** The orchestrator always creates `scan_id` itself.

### 5.4 Step 4: custom spans and metrics where the business events happen

Map each Phase 13 requirement ("record scan duration, tokens used, tool calls, findings by severity and gate decisions") to one place in the code:

| Requirement | Where | Instrument | Attributes (bounded!) |
|---|---|---|---|
| Scan duration | `services/orchestrator/graph.py`, around the graph invocation | `SCAN_DURATION.record(s)` | `mode` |
| Scans finished | same place | `SCANS.add(1)` | `mode`, `decision` |
| Tokens used | an LLM callback in each LangChain agent | `TOKENS.add(n)` | `agent`, `gen_ai.token.type`, `gen_ai.request.model` |
| Tool calls | the MCP client wrapper used by agents | `TOOL_CALLS.add(1)` | `tool`, `outcome` |
| Findings by severity | after `scan` and after `validate_findings` | `FINDINGS.add(n)` | `stage`, `severity`, `category` |
| Validator rejection rate | `services/validator_agent/agent.py` | `VALIDATOR_REVIEWED.add(1)` | `verdict` (`confirmed`, `rejected`) |
| Gate decisions | `services/pr_gate_agent/` after `decide()` | `GATE_DECISIONS.add(1)` | `decision`, `reason` |

**Orchestrator: duration, scans and gate decisions.**

```python
# services/orchestrator/graph.py  (excerpt, you will build this)
import time
from opentelemetry import trace
from common.telemetry import SCANS, SCAN_DURATION
from common.logging import scan_id_var, get_logger

tracer = trace.get_tracer("codeguardian.orchestrator")
log = get_logger("codeguardian.orchestrator")


async def run_scan(state: dict, mode: str) -> dict:
    scan_id_var.set(state["scan_id"])
    start = time.perf_counter()
    decision = "BLOCK"  # fail closed: assume the worst until proven otherwise
    with tracer.start_as_current_span("scan.run") as span:
        span.set_attribute("codeguardian.mode", mode)
        try:
            final = await graph.ainvoke(state, config={"configurable": {"thread_id": state["scan_id"]}})
            decision = final.get("decision", "BLOCK")
            return final
        finally:
            elapsed = time.perf_counter() - start
            span.set_attribute("codeguardian.decision", decision)
            SCAN_DURATION.record(elapsed, {"mode": mode})
            SCANS.add(1, {"mode": mode, "decision": decision})
            log.info("scan finished", extra={"decision": decision, "duration_s": round(elapsed, 1)})
```

LangGraph nodes are a natural place for spans. A tiny decorator keeps the node code clean:

```python
import functools


def traced_node(name: str):
    def wrap(fn):
        @functools.wraps(fn)
        async def inner(state):
            with tracer.start_as_current_span(f"graph.{name}"):
                return await fn(state)

        return inner

    return wrap


@traced_node("validate_report")
async def validate_report(state): ...
```

**PR gate: decision and reason.** The gate is pure code (`services/pr_gate_agent/policy.py`). Keep the policy function free of telemetry, so it stays trivially testable, and record the metric in the caller:

```python
decision = decide(findings, scan_ok=scan_ok, report_ok=report_ok)
reason = (
    "fail_closed"
    if not (scan_ok and report_ok)
    else "blocking_finding"
    if decision == Decision.BLOCK
    else "warnings"
    if decision == Decision.APPROVE_WITH_WARNINGS
    else "clean"
)
GATE_DECISIONS.add(1, {"decision": decision.value, "reason": reason})
```

**Tokens: a LangChain callback.** LangChain chat models attach `usage_metadata` (`input_tokens`, `output_tokens`, `total_tokens`) to the `AIMessage` they return. A callback handler sees every LLM call, including calls hidden inside `with_structured_output`:

```python
# common/llm_telemetry.py  (you will build this)
from langchain_core.callbacks import BaseCallbackHandler
from opentelemetry import trace
from common.telemetry import TOKENS


class TokenMeter(BaseCallbackHandler):
    """Records gen_ai token usage per agent. Version-sensitive: check usage_metadata in your langchain-core."""

    def __init__(self, agent: str, deployment: str) -> None:
        self.agent, self.deployment = agent, deployment
        self.input_tokens = self.output_tokens = 0  # per-scan totals, used by the budget (Skill 3)

    def on_llm_end(self, response, **kwargs) -> None:
        for gens in response.generations:
            for gen in gens:
                usage = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                i, o = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
                self.input_tokens += i
                self.output_tokens += o
                base = {"agent": self.agent, "gen_ai.request.model": self.deployment}
                TOKENS.add(i, base | {"gen_ai.token.type": "input"})
                TOKENS.add(o, base | {"gen_ai.token.type": "output"})
                span = trace.get_current_span()
                span.set_attribute("gen_ai.usage.input_tokens", i)
                span.set_attribute("gen_ai.usage.output_tokens", o)


# usage inside the scanner:
meter_cb = TokenMeter(agent="scanner", deployment=settings.chat_deployment)
result = await structured_llm.ainvoke(messages, config={"callbacks": [meter_cb]})
```

Recent `langchain-core` versions also offer a ready-made `get_usage_metadata_callback()` context manager. Check whether yours has it (`pip show langchain-core`). The custom handler above works either way and also feeds the per-scan token budget in Skill 3.

**Tool calls.** Wrap the function that calls an MCP tool:

```python
async def call_tool(session, name: str, args: dict):
    with tracer.start_as_current_span(f"execute_tool {name}") as span:
        span.set_attribute("gen_ai.operation.name", "execute_tool")
        span.set_attribute("gen_ai.tool.name", name)
        try:
            result = await session.call_tool(name, args)
            outcome = "error" if getattr(result, "isError", False) else "ok"
            return result
        except Exception:
            outcome = "error"
            raise
        finally:
            TOOL_CALLS.add(1, {"tool": name, "outcome": outcome})
```

**Validator rejection rate.** In the Code Validator, after each verdict:

```python
VALIDATOR_REVIEWED.add(1, {"verdict": "confirmed" if finding.validated else "rejected"})
```

**Findings by severity.**

```python
from collections import Counter

for (sev, cat), n in Counter((f.severity.value, f.category.value) for f in findings).items():
    FINDINGS.add(n, {"stage": "validated", "severity": sev, "category": cat})
```

Notice that none of these attributes is a free-text field from the repository. Severity and category are enums from `common/models.py`, and `tool` comes from a fixed list of MCP tool names. This keeps cardinality bounded **and** means no attacker-controlled string becomes a metric dimension.

### 5.5 Step 5: verify the A2A trace (Phase 9 checkpoint, revisited)

Run `docker compose up --build` locally with `APPLICATIONINSIGHTS_CONNECTION_STRING` set in `.env`, then start a scan:

```powershell
$r = Invoke-RestMethod -Method Post http://localhost:8000/scans -ContentType application/json `
     -Body '{"repo_url":"https://github.com/<you>/<seeded-repo>","branch":"main"}'
$r.scan_id
```

After 2 to 5 minutes (ingestion delay), in App Insights → **Transaction search**, search for the `scan_id` value, open the request, and view the end-to-end transaction. Or use KQL:

```kusto
let sid = "<scan_id>";
union requests, dependencies
| where timestamp > ago(1h)
| where tostring(customDimensions["codeguardian.scan_id"]) == sid
| project timestamp, itemType, cloud_RoleName, name, duration, success, operation_Id, id, operation_ParentId
| order by timestamp asc
```

You're done when every row has the **same `operation_Id`** and you see each service's `cloud_RoleName`. The **Application Map** should show orchestrator → five agents → three MCP servers → Azure OpenAI, Search and Cosmos as separate nodes.

### 5.6 Step 6: KQL for the Phase 13 workbook

All KPI queries read `customMetrics`, which is **not sampled**. The distro exports pre-aggregated rows, so aggregate with `sum(valueSum)` and `sum(valueCount)`, never `count()`.

```kusto
// 1. Scans per day, by mode
customMetrics
| where timestamp > ago(30d) and name == "codeguardian.scans"
| extend mode = tostring(customDimensions["mode"])
| summarize scans = sum(valueSum) by bin(timestamp, 1d), mode
| render columnchart
```

```kusto
// 2. Average and p95-ish duration (histogram: valueSum/valueCount = mean per export interval)
customMetrics
| where timestamp > ago(7d) and name == "codeguardian.scan.duration"
| extend mode = tostring(customDimensions["mode"])
| summarize avg_s = sum(valueSum) / sum(valueCount), max_s = max(valueMax) by bin(timestamp, 1d), mode
| render timechart
```

For true percentiles, use the span durations (sampled, but percentiles survive uniform sampling well):

```kusto
dependencies
| where timestamp > ago(7d) and name == "scan.run"
| extend mode = tostring(customDimensions["codeguardian.mode"])
| summarize p50 = percentile(duration, 50) / 1000, p95 = percentile(duration, 95) / 1000 by mode
```

```kusto
// 3. Block rate (PR mode), and how much of it is fail-closed
customMetrics
| where timestamp > ago(30d) and name == "codeguardian.gate.decisions"
| extend decision = tostring(customDimensions["decision"]), reason = tostring(customDimensions["reason"])
| summarize total = sum(valueSum),
            blocked = sumif(valueSum, decision == "BLOCK"),
            fail_closed = sumif(valueSum, reason == "fail_closed")
| extend block_rate = round(100.0 * blocked / total, 1), fail_closed_rate = round(100.0 * fail_closed / total, 1)
```

```kusto
// 4. Validator rejection rate per day
customMetrics
| where timestamp > ago(30d) and name == "codeguardian.validator.reviewed"
| extend verdict = tostring(customDimensions["verdict"])
| summarize reviewed = sum(valueSum), rejected = sumif(valueSum, verdict == "rejected") by bin(timestamp, 1d)
| extend rejection_rate = round(100.0 * rejected / reviewed, 1)
| project timestamp, rejection_rate
| render timechart
```

```kusto
// 5. Token cost per scan. Prices are DATA, not code. Update them from the Azure pricing page.
let price_per_1k = datatable(token_type:string, usd:real)
    ["input", 0.002, "output", 0.008];          // <-- placeholders: use your model's real price
let tokens = customMetrics
    | where timestamp > ago(30d) and name == "codeguardian.llm.tokens"
    | extend token_type = tostring(customDimensions["gen_ai.token.type"])
    | summarize tokens = sum(valueSum) by bin(timestamp, 1d), token_type
    | lookup price_per_1k on token_type
    | summarize usd = sum(tokens / 1000.0 * usd), tokens = sum(tokens) by timestamp;
let scans = customMetrics
    | where timestamp > ago(30d) and name == "codeguardian.scans"
    | summarize scans = sum(valueSum) by bin(timestamp, 1d);
tokens | join kind=inner scans on timestamp
| project timestamp, tokens_per_scan = tokens / scans, usd_per_scan = round(usd / scans, 4)
| render timechart
```

```kusto
// 6. Tool calls and their error rate
customMetrics
| where timestamp > ago(7d) and name == "codeguardian.tool.calls"
| extend tool = tostring(customDimensions["tool"]), outcome = tostring(customDimensions["outcome"])
| summarize calls = sum(valueSum), errors = sumif(valueSum, outcome == "error") by tool
| extend error_pct = round(100.0 * errors / calls, 1)
| order by calls desc
```

> The exact dimension keys in `customDimensions` mirror your attribute names. If a query returns nothing, run `customMetrics | where name startswith "codeguardian" | take 10` and look at the real keys first.

### 5.7 Step 7: build the workbook

1. Portal → your App Insights resource → **Workbooks** → **+ New**.
2. **Add → Add parameters**: a *Time range* parameter named `TimeRange` (default: last 7 days).
3. For each KPI, **Add → Add query**: paste a query from 5.6, replace `ago(30d)` with `{TimeRange}` (the workbook substitutes it), and choose the visualisation (tiles for the rates, time charts for trends).
4. Add a **text** step at the top explaining each tile and the target (for example "Gate p95 < 5 min").
5. **Save** as *CodeGuardian Operations*, in resource group `rg-codeguardian-dev`.
6. Make it reproducible: **Edit → Advanced editor → ARM template**, and save the JSON as `infra/workbook.json`, so the dashboard is deployed by script like everything else (azure-deploy skill: "do not click-ops anything you cannot reproduce"). Before committing it, make sure the template contains no connection strings.

Layout suggestion: a row of four tiles (scans today, block rate, fail-closed rate, USD per scan), then two time charts (duration by mode, tokens per scan), then a table (tool calls and errors), then a "slowest scans" grid from `dependencies` with the `scan_id` column, so the demo can click through to a trace.

### 5.8 Step 8: alerts

A log-search alert on gate fail-closed rate, created with the CLI (*you will build this* in `infra/observability.sh`):

```bash
AG_ID=$(az monitor action-group show -g "$RG" -n ag-codeguardian --query id -o tsv)
az monitor scheduled-query create -g "$RG" -n "cg-fail-closed-rate" \
  --scopes "$APPI_RID" --severity 2 \
  --evaluation-frequency 15m --window-size 30m \
  --condition "count 'FailClosed' > 3" \
  --condition-query FailClosed="customMetrics | where name == 'codeguardian.gate.decisions' | where tostring(customDimensions['reason']) == 'fail_closed' | summarize n = sum(valueSum) by bin(timestamp, 5m) | where n > 0" \
  --action-groups "$AG_ID" \
  --description "PRs are being blocked because CodeGuardian itself is failing"
```

> **Version-sensitive:** the `--condition` mini-language of `az monitor scheduled-query create` (placeholders defined with `--condition-query`) has changed across CLI versions. Run `az monitor scheduled-query create -h` and copy the shape of its examples. If it fights you, create the alert in the portal (*Alerts → Create → Custom log search*) and export the template.

Add at least the latency alert (p95 PR duration over 300 s) and an AOAI 429 alert from the table in 4.6.

### 5.9 Step 9: the demo view (Phase 14)

For the six-minute "A2A trace + dashboard" slot of the demo: open a blocked PR's `scan_id` in Transaction search and walk the tree (webhook → scan → validator → report → Foundry validator → gate), then switch to the workbook and point out block rate, rejection rate and USD per scan. Rehearse with real data from the 10-PR test set (Skill 2), so the charts aren't empty.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): ContextVar isolation
**Goal:** prove that `scan_id_var` doesn't leak between concurrent tasks *and* between sequential requests on the same worker.
**Hints:** use the demo in 2.3, then call `scan_id_var.set()` inside a coroutine without `reset`, and run a second coroutine *sequentially* with `await` (not `gather`).
**You're done when** you can explain why sequential `await` in the same task *does* see the leaked value, and why `token = set(...)` / `reset(token)` fixes it.

<details><summary>Solution sketch</summary>

`await coro()` runs the coroutine in the **current** task's context, so `set` inside it changes the caller's context, which then leaks to the next call. `asyncio.gather` and `create_task` copy the context into a new task, which isolates them. FastAPI runs each request in its own task, so a leak would only happen within one request. Still, the `set`/`reset` pattern in the A2A handler is the correct habit, because some servers reuse tasks.
</details>

### Exercise 2: close two masking gaps
**Goal:** make `mask_secrets` hide `Authorization: Bearer <token>` values and Azure connection-string keys (`AccountKey=...`, `SharedAccessKey=...`), which it currently lets through (see 2.2).
**Hints:** write the failing tests first, in `tests/test_common.py` style. Add two patterns to `_SECRET_PATTERNS` and apply them in `mask_secrets`. Connection-string values end at `;`, so exclude `;` from the value character class.
**You're done when** the new tests pass, the existing tests still pass, and no more than 4 characters of each secret remain visible.

<details><summary>Solution sketch</summary>

```python
_BEARER = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._~+/=-]{4})[A-Za-z0-9._~+/=-]*")
_CONN_KEY = re.compile(r"(?i)\b(AccountKey|SharedAccessKey|InstrumentationKey)=([^;\s]{4})[^;\s]*")


def mask_secrets(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(r"\1\2\3\4****", text)
    text = _SECRET_PATTERNS[1].sub(r"\1\2****", text)
    text = _BEARER.sub(r"\1\2****", text)
    return _CONN_KEY.sub(r"\1=\2****", text)
```
Tests: assert that `"1234567890" not in mask_secrets("AccountKey=abcd1234567890==")` and that `"eyJzdWIi" not in mask_secrets("Bearer eyJhbGciOi.eyJzdWIi.sig")`.
</details>

### Exercise 3: console tracing of a fake scan
**Goal:** without Azure, emit a trace `scan.run → scan_files → execute_tool run_bandit` plus the `codeguardian.scans` and `codeguardian.scan.duration` metrics, and see them on the console.
**Hints:** `OTEL_CONSOLE=1`, `setup_telemetry("demo")`, then the `force_flush()` calls before exit.
**You're done when** all three spans share a `trace_id`, each has `codeguardian.scan_id`, and the metric output shows your histogram's `sum` and `count`.

<details><summary>Solution sketch</summary>

```python
import asyncio, os, time

os.environ["OTEL_CONSOLE"] = "1"
from common.logging import scan_id_var
from common.telemetry import setup_telemetry

setup_telemetry("demo")
from opentelemetry import trace, metrics
from common.telemetry import SCANS, SCAN_DURATION

tracer = trace.get_tracer("demo")
scan_id_var.set("demo-001")
t0 = time.perf_counter()
with tracer.start_as_current_span("scan.run"):
    with tracer.start_as_current_span("scan_files"):
        with tracer.start_as_current_span("execute_tool run_bandit"):
            time.sleep(0.1)
SCAN_DURATION.record(time.perf_counter() - t0, {"mode": "scan"})
SCANS.add(1, {"mode": "scan", "decision": "APPROVE"})
trace.get_tracer_provider().force_flush()
metrics.get_meter_provider().force_flush()
```
</details>

### Exercise 4: first data in Application Insights
**Goal:** create `appi-codeguardian`, put the connection string in `.env`, run one FastAPI service locally, hit an endpoint 10 times, and find the requests in KQL.
**Hints:** wait 2 to 5 minutes. Query `requests | where cloud_RoleName == "scanner-agent" | take 10`.
**You're done when** you see 10 requests with your `cloud_RoleName`, and `/health` is **absent** because you excluded it.

<details><summary>Solution sketch</summary>

If `cloud_RoleName` shows the App Insights resource name or `unknown_service`, the `service.name` resource attribute is missing: check `OTEL_SERVICE_NAME` or the `Resource` you passed. If `/health` appears, `OTEL_PYTHON_FASTAPI_EXCLUDED_URLS` wasn't set **before** instrumentation ran.
</details>

### Exercise 5: one trace across two services
**Goal:** run the orchestrator and the scanner agent locally (Compose), call the scanner from the orchestrator with httpx, and confirm a single `operation_Id`.
**Hints:** both services need the distro configured. Use the KQL in 5.5.
**You're done when** the scanner's `requests` row has `operation_ParentId` equal to the `id` of the orchestrator's `dependencies` row.

<details><summary>Solution sketch</summary>

If you see two different `operation_Id`s, one side isn't instrumented. Check that the client uses `httpx` after instrumentation was enabled (a client created before `configure_azure_monitor` may not be patched; create clients after setup), and that the server app was created after setup.
</details>

### Exercise 6: token metering
**Goal:** add `TokenMeter` to the scanner, run a scan on the seeded repo, and compute tokens per scan in KQL.
**Hints:** check the `AIMessage.usage_metadata` of one call in a REPL first.
**You're done when** the workbook's "tokens per scan" tile is within 5% of the sum of `usage_metadata` printed by a debug run.

<details><summary>Solution sketch</summary>

Common pitfalls: counting both the raw message and the parsed output (double counting) with `include_raw=True`; missing calls made by tools that use their own LLM client (pass the callback to them too); and the metric export interval (60 s), which means the last scan's tokens appear up to a minute late.
</details>

### Exercise 7 (project level): Phase 13 workbook plus two alerts
**Goal:** deliver `infra/observability.sh` and `infra/workbook.json`, with tiles for scans per day, average duration, block rate, validator rejection rate and token cost per scan, plus fail-closed-rate and latency alerts.
**You're done when** a fresh resource group can be brought to the same state by script, the workbook shows data from the 10-PR test run, and a forced failure (stop the scanner container) fires the fail-closed alert email within 30 minutes.

<details><summary>Solution sketch</summary>

Deploy the workbook with `az deployment group create -g $RG --template-file infra/workbook.json --parameters workbookSourceId=$APPI_RID`. The exported ARM template already declares a `workbookSourceId` parameter in most exports; check yours. Test the alert by stopping `scanner-agent` (`az containerapp update --min-replicas 0 --max-replicas 0`, or stop it locally) and opening PRs. The orchestrator retries once, then fails closed, and the reason dimension becomes `fail_closed`.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Nothing in App Insights after 10 min | Connection string not set in *this* process; or configured after the app started handling requests | Print `bool(os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"))` at startup; call `setup_telemetry` before `FastAPI()` |
| Requests appear but logs don't | `setup_logging()` wiped the OTel handler on root, or the logger isn't under `logger_name` | Use `logger_name="codeguardian"` and name loggers `codeguardian.*` |
| Every service shows as one node on the Application Map | `service.name` not set; all use the default | Set `OTEL_SERVICE_NAME` per container, or pass `resource=` |
| Trace splits into two at the MCP hop | FastMCP Starlette app not instrumented | Mount in FastAPI or wrap with `OpenTelemetryMiddleware` |
| `ImportError: cannot import name 'LogData'` | Mismatched `opentelemetry-sdk` and distro versions | Fresh venv; install only the distro; pin what pip resolves |
| Duplicate spans or "Overriding of current TracerProvider is not allowed" | Two setups (both distros, or distro plus manual) | One `setup_telemetry`, guarded by `_configured` |
| `customMetrics` counts look 60 times too high or low | Used `count()` instead of `sum(valueSum)` on pre-aggregated rows | Aggregate `valueSum` and `valueCount` |
| KPI numbers lower than reality | Counting sampled `requests` rows | Compute KPIs from metrics, or use `sum(itemCount)` |
| Ingestion bill spikes | DEBUG logs, `/health` traces, `scan_id` as a metric dimension | INFO level, exclude health, bounded dimensions, daily cap |
| 403 from ingestion after disabling local auth | Identity lacks *Monitoring Metrics Publisher*, or no `credential=` | Assign the role on the App Insights resource; pass `ManagedIdentityCredential` |
| Windows warning "Could not set secure permissions on storage folder" | Offline retry storage can't secure its temp folder | Harmless locally; `disable_offline_storage=True` |
| Short-lived scripts send nothing | Process exits before the batch export | `force_flush()` on the tracer and meter providers |

---

## 8. Self-check quiz

1. Which signal would you alert on for "PR gate latency over 5 minutes", and why not logs?
2. Why is `scan_id_var` a `ContextVar` rather than a module-level global?
3. What is the App Insights `traces` table, and where do OTel spans actually go?
4. What header carries trace context between services, and what are its four parts?
5. Name the two instrumentation libraries that make the A2A trace continuous, and which side each covers.
6. Why must `scan_id` never be a metric attribute?
7. What does `logger_name="codeguardian"` change, and how does it protect you from `setup_logging()`?
8. Why are business KPIs computed from `customMetrics` rather than counting `requests` rows?
9. What's the difference between head sampling at a fixed ratio and rate-limited sampling?
10. Which OTel attribute names (GenAI conventions) hold input and output token counts, and what is the status of these conventions?
11. Why should token *prices* live in the KQL query (or a lookup table) rather than in service code?
12. What role does an identity need to send telemetry with Entra ID authentication?
13. What is the cloud role name derived from?

<details><summary>Answers</summary>

1. A **metric** (the `codeguardian.scan.duration` histogram, or span durations): it's cheap, unsampled (metrics), aggregated and designed for thresholds. Log-based alerts are slower and costlier.
2. Concurrent async tasks each need their own value. A global is shared across all in-flight scans and would mislabel logs.
3. It holds **log records**. Spans go to `requests` (SERVER) and `dependencies` (CLIENT/INTERNAL), joined by `operation_Id`.
4. `traceparent`: version, trace id, parent span id and trace flags (sampled bit).
5. `opentelemetry-instrumentation-httpx` (client side: injects headers on A2A/MCP calls) and `opentelemetry-instrumentation-fastapi` (server side: extracts and creates SERVER spans).
6. Each unique value creates a new time series (cardinality explosion), which drives cost and slows queries. Put it on spans and logs.
7. Only that logger tree is exported to App Insights, which keeps SDK noise out. The handler sits on the `codeguardian` logger, which `setup_logging()` doesn't touch because it only replaces root handlers.
8. Metrics are never sampled, so counts are exact. `requests` may be sampled.
9. Fixed ratio keeps about X% of traces regardless of volume. Rate-limited keeps at most N traces per second, so cost is capped during spikes while everything is kept at low volume.
10. `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens`. The conventions are in Development status (not stable) and have been renamed before, so verify them.
11. Prices change and differ per model and region. Putting them in code means redeploying to fix a dashboard, and historical data would be priced with whatever the code said at the time.
12. **Monitoring Metrics Publisher** on the Application Insights resource.
13. `service.namespace` plus `service.name` resource attributes (falling back to `service.name`), for example from `OTEL_SERVICE_NAME`.
</details>

---

## 9. Interview and design-review questions

**Q1. "Your gate blocked 40% of PRs yesterday, versus 8% normally. Walk me through the investigation."**

<details><summary>Model answer</summary>

First split the block rate by `reason`. If `fail_closed` dominates, it's an availability problem: check `exceptions` and failed `dependencies` (AOAI 429s, a down agent, Foundry errors), correlate with deploys (`service.version`), and look at sample traces. If `blocking_finding` dominates, it's a quality or behaviour change: compare `codeguardian.findings{stage=validated}` by severity before and after, check the validator rejection rate (did the validator stop rejecting?), check whether a prompt or model version changed, and pull a few blocked PRs' reports. Then confirm with the evaluation harness (Skill 2) on the seeded repo. A precision drop there confirms a regression. The key design point is that the metrics carry `decision`, `reason`, `severity` and `verdict` dimensions, so this triage takes minutes.
</details>

**Q2. "Why not just log everything as JSON and compute metrics from logs?"**

<details><summary>Model answer</summary>

You can (log-based metrics), but logs scale cost with event volume and verbosity, may be sampled or dropped, and arrive with more delay. Pre-aggregated metrics have bounded size, exact counts, and are the natural input for alerts. Logs stay for detail and forensics. The three signals are complementary, and correlation ids (trace id, `scan_id`) join them.
</details>

**Q3. "How do you guarantee a single trace across orchestrator, five agents and three MCP servers, including the Foundry-hosted validator?"**

<details><summary>Model answer</summary>

W3C trace context propagated by instrumented clients (httpx) and servers (FastAPI/ASGI) on every hop we own, with `ParentBased` sampling so all hops honour the root decision. For hops we don't fully own (Foundry Agent Service), we propagate what the platform supports (Foundry has its own tracing into App Insights when connected to the same resource), and we also put `scan_id` in the request metadata and as a span attribute. So even if a platform hop starts a new trace, we can join on `scan_id`. We verify continuity with a KQL check in CI or the demo (all rows of a scan share one `operation_Id`).
</details>

**Q4. "Should we capture prompts and completions in traces? The Foundry UI looks great with them."**

<details><summary>Model answer</summary>

Not by default. Prompts contain customer source code (sensitive data sent to a store with different access and retention), possibly secrets the scanner found (Gitleaks hits), and attacker-controlled text. If we need them for debugging, enable content capture only in a dev environment, with short retention and restricted access, or store redacted prompts in a dedicated, access-controlled container keyed by `scan_id`. Token counts, finish reasons, model versions and latency give 90% of the operational value without the content.
</details>

**Q5. "Telemetry ingestion is down for an hour. What happens to CodeGuardian?"**

<details><summary>Model answer</summary>

Nothing functional: exporters run on background threads with bounded queues and offline retry storage, and no business logic depends on telemetry. The gate decision is computed from findings in-process, and the audit trail (decisions, overrides) lives in Cosmos, not in App Insights. We lose or delay observability data, and buffered telemetry may be retried later. That's an explicit design principle: observability is fail-open, the gate is fail-closed.
</details>

**Q6. "How would you measure cost per scan accurately, including non-LLM costs?"**

<details><summary>Model answer</summary>

LLM cost: tokens by type × price (a lookup table in KQL, versioned with the date). Per-call usage comes from `usage_metadata`. Non-LLM costs: AI Search and Cosmos are mostly fixed or RU-based (Cosmos returns the request charge per operation, which you can record as a metric), and Container Apps cost depends on vCPU-seconds (estimate from scan duration × replicas). For the capstone, tokens dominate the marginal cost. Cross-check monthly against Azure Cost Management for the resource group (budget alert in Skill 3).
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Observability** | Ability to answer new questions about a system from the telemetry it emits |
| **Structured log** | A log record with named fields (JSON), queryable without parsing text |
| **Correlation id** | A business id carried across components (`scan_id`) to join their telemetry |
| **ContextVar** | Python per-task context storage; the basis of `scan_id_var` and OTel's current span |
| **Trace / span** | A trace is a tree of spans; a span is one timed operation with attributes and status |
| **Span kind** | SERVER, CLIENT, INTERNAL, PRODUCER or CONSUMER; decides the App Insights table |
| **Attribute** | A key-value pair on a span, metric point or log |
| **Resource** | Attributes describing the emitter (`service.name` and so on) |
| **TracerProvider / MeterProvider / LoggerProvider** | SDK objects that create tracers, meters and loggers and own the export pipeline |
| **Instrument** | A metric recorder: Counter, UpDownCounter, Histogram, Gauge |
| **Exporter** | Sends telemetry to a backend (Azure Monitor, OTLP, console) |
| **Propagator** | Injects and extracts context into carriers such as HTTP headers |
| **W3C Trace Context** | Standard `traceparent` / `tracestate` headers |
| **Baggage** | Key-value pairs propagated alongside the trace context |
| **Sampling** | Keeping a subset of traces to control cost (head, fixed-ratio, rate-limited) |
| **Cardinality** | The number of unique attribute-value combinations (time series) of a metric |
| **Distro** | A pre-configured OTel bundle (here `azure-monitor-opentelemetry`) |
| **Connection string** | App Insights ingestion address plus key; not an admin credential, but still kept out of git |
| **Cloud role name** | Service label on the Application Map, from `service.name` |
| **KQL** | Kusto Query Language, the pipeline query language of Azure Monitor |
| **Workbook** | An Azure Monitor interactive report made of parameterised queries and visuals |
| **Action group** | Alert notification targets (email, webhook and so on) |
| **GenAI semantic conventions** | OTel attribute names for LLM, tool and agent telemetry (`gen_ai.*`) |

---

## 11. Further reading (official documentation)

- OpenTelemetry Python: https://opentelemetry.io/docs/languages/python/
- OpenTelemetry concepts (signals, context propagation, sampling): https://opentelemetry.io/docs/concepts/
- W3C Trace Context specification: https://www.w3.org/TR/trace-context/
- OpenTelemetry GenAI semantic conventions repository: https://github.com/open-telemetry/semantic-conventions-genai
- Enable OpenTelemetry in Application Insights (Microsoft Learn): https://learn.microsoft.com/azure/azure-monitor/app/opentelemetry-enable
- Configure OpenTelemetry in Application Insights (connection string, cloud role, sampling): https://learn.microsoft.com/azure/azure-monitor/app/opentelemetry-configuration
- `azure-monitor-opentelemetry` on PyPI: https://pypi.org/project/azure-monitor-opentelemetry/
- Azure SDK for Python, monitor packages: https://github.com/Azure/azure-sdk-for-python/tree/main/sdk/monitor
- Kusto Query Language overview: https://learn.microsoft.com/kusto/query/
- Azure Monitor Workbooks overview: https://learn.microsoft.com/azure/azure-monitor/visualize/workbooks-overview
- Log search alerts: https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-types
- Python `contextvars`: https://docs.python.org/3/library/contextvars.html
- Python `logging` HOWTO: https://docs.python.org/3/howto/logging.html

---

## 12. Next step

Telemetry tells you how the system *behaves*. It doesn't tell you whether the findings are *right*. Continue with **[Phase 13 · Skill 2: LLM and agent evaluation](phase13_skill2_llm_evaluation.md)**, where you build `evaluation/evaluate.py` and measure precision, recall and F1 against ground truth.
