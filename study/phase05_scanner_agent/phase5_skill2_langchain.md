# Phase 5 · Skill 2: LangChain from Zero

> **Where this skill is used in CodeGuardian**
> - **Phase 4:** the `security_knowledge_search` tool (`rag/retrieve.py`)
> - **Phase 5:** the Scanner Agent's model, prompts, structured output and tools (`services/scanner_agent/llm.py`, `services/scanner_agent/agent.py`)
> - **Phase 6:** the Code Validator and Report Validator judges (`services/validator_agent/agent.py`, `services/report_validator_agent/judge.py`)
> - **Phase 8:** LangGraph nodes call these same runnables; LangGraph is built on LangChain's Runnable interface
>
> **Prerequisites:** [Phase 5 · Skill 1: LLMs and prompt engineering](phase5_skill1_llm_and_prompt_engineering.md) (roles, structured outputs, tool calling on the wire). Async Python (`async`/`await`) at a basic level. The Phase 3 MCP guide (`study/phase03_*`) for what the MCP servers expose.
>
> **Estimated study time:** 8 to 10 hours, plus 3 hours for the exercises.
>
> **Learning objectives.** By the end you can:
> 1. Create an `AzureChatOpenAI` model with a deployment name, API version and either Entra ID or a key.
> 2. Use messages and prompt templates, and avoid the curly-brace trap.
> 3. Compose Runnables with `|` and use `invoke`, `batch`, `stream` and their async forms.
> 4. Get typed results with `with_structured_output`, including lists through a wrapper model.
> 5. Define tools, bind them to a model, and write a tool-calling loop with limits.
> 6. Use LangChain's agent constructor, and know when a hand-written loop is better.
> 7. Add retries, fallbacks, callbacks for token accounting, tracing and caching.
> 8. Load MCP tools into LangChain.

> **Version warning (read this).** LangChain moves fast. This chapter targets the **LangChain 1.x** line (`langchain`, `langchain-core`, `langchain-openai`) and `langchain-mcp-adapters` as available in late 2026. Several names changed between 0.x and 1.x (most notably the agent constructor). After installing, run `pip show langchain langchain-core langchain-openai langgraph langchain-mcp-adapters` and compare with the API reference for your versions. Every version-sensitive snippet below is marked **(version-sensitive)**.

---

## 1. Why this skill exists

In Skill 1 you called Azure OpenAI with the raw `openai` SDK. That works, but every component of CodeGuardian would repeat the same plumbing: authentication, message formatting, JSON parsing into Pydantic, tool-call loops, retries, token accounting, tracing. LangChain is a library of **standard interfaces** for that plumbing:

```
   prompt template ──►  chat model  ──►  parser / structured output  ──►  your Pydantic object
        │                   │                     │
        └────────── all are "Runnables": same invoke / batch / stream / ainvoke API ──────────┘
                            │
                   tools (MCP, RAG, Python functions) bound to the model
                            │
                   agent loop (model ⇄ tools) with limits
```

The analogy: LangChain is to LLM calls what an HTTP client library is to sockets. You could write everything with sockets; you rarely should. And like an HTTP library, it hides details that you must still understand when things go wrong, which is why Skill 1 came first.

The key idea is the **Runnable**: any component that takes an input and returns an output, with a uniform API. Prompts, models, parsers, tools, retrievers and whole agents are Runnables, so they compose like Unix pipes.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Install

From the project root, in your venv:

```powershell
pip install "langchain>=1.0" "langchain-openai>=1.0" langchain-core langchain-mcp-adapters azure-identity tiktoken
pip show langchain langchain-core langchain-openai langchain-mcp-adapters
```

Add the versions you get to `requirements.txt` with `==` pins once the scanner works (CLAUDE.md: "Check the current docs and pin versions").

### 2.2 Your first chat model: `AzureChatOpenAI`

```python
# lc_hello.py
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from langchain_openai import AzureChatOpenAI

from common.config import get_settings

s = get_settings()
llm = AzureChatOpenAI(
    azure_endpoint=s.aoai_endpoint,  # https://<aoai-name>.openai.azure.com/
    azure_deployment=s.chat_deployment,  # "chat": the DEPLOYMENT name
    api_version=s.aoai_api_version,  # e.g. 2024-10-21
    azure_ad_token_provider=get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
    ),
    temperature=0,
    max_retries=3,
    timeout=60,
)

reply = llm.invoke("In one sentence, why is pickle.loads on request data dangerous?")
print(type(reply).__name__)
print(reply.content)
print(reply.usage_metadata)
```

Expected output, roughly:

```
AIMessage
Because unpickling attacker-controlled bytes can execute arbitrary code during deserialisation.
{'input_tokens': 22, 'output_tokens': 17, 'total_tokens': 39, ...}
```

What each parameter means:

| Parameter | Meaning |
|---|---|
| `azure_endpoint` | Your resource endpoint. Can also come from the `AZURE_OPENAI_ENDPOINT` env var. |
| `azure_deployment` | The deployment name you created in Phase 1 (`chat`). Never the model name. |
| `api_version` | The Azure OpenAI REST API version. Features such as structured outputs need a recent one. |
| `azure_ad_token_provider` | A callable returning an Entra ID token. Used instead of a key. |
| `api_key` | Alternative to the token provider, for local development only. |
| `temperature` | 0 for CodeGuardian. Omit for reasoning models that reject it. |
| `max_retries` | Retries inside the OpenAI SDK, including 429 with `retry-after`. |
| `timeout` | Seconds per request. |

**Keys vs Entra ID.** Production uses managed identity, so `DefaultAzureCredential` picks up the user-assigned identity in Container Apps (set `AZURE_CLIENT_ID` to its client id). Locally it uses your `az login`. If you cannot get a role assignment, the project allows an optional `AOAI_API_KEY` in your **local, gitignored** `.env`. Write one factory that handles both, so no other file cares:

```python
# services/scanner_agent/llm.py  (you will build this)
from __future__ import annotations

from functools import lru_cache

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from langchain_openai import AzureChatOpenAI

from common.config import get_settings

_SCOPE = "https://cognitiveservices.azure.com/.default"


def _secret(value) -> str | None:
    """Accept str, pydantic SecretStr or None; blank means 'not set'."""
    if value is None:
        return None
    raw = value.get_secret_value() if hasattr(value, "get_secret_value") else str(value)
    return raw or None


@lru_cache
def get_chat_model(temperature: float | None = 0, max_tokens: int = 4096) -> AzureChatOpenAI:
    s = get_settings()
    kwargs = dict(
        azure_endpoint=s.aoai_endpoint,
        azure_deployment=s.chat_deployment,
        api_version=s.aoai_api_version,
        max_retries=3,
        timeout=120,
        max_tokens=max_tokens,
    )
    if temperature is not None:
        kwargs["temperature"] = temperature
    api_key = _secret(getattr(s, "aoai_api_key", None))  # optional local-dev field
    if api_key:
        kwargs["api_key"] = api_key
    else:
        kwargs["azure_ad_token_provider"] = get_bearer_token_provider(DefaultAzureCredential(), _SCOPE)
    return AzureChatOpenAI(**kwargs)
```

The `getattr(..., None)` keeps this working whether or not `AOAI_API_KEY` has been added to `common/config.py` yet. Never log `kwargs`.

> **(version-sensitive)** Newer `langchain-openai` releases may also accept the Azure OpenAI "v1" endpoint (`.../openai/v1/`) through `ChatOpenAI` with a `base_url`. The `AzureChatOpenAI` + `api_version` form above remains supported; use whichever your installed version documents.

### 2.3 Messages

LangChain represents chat messages as classes:

```python
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

msgs = [
    SystemMessage("You are a terse Python security reviewer."),
    HumanMessage("Is yaml.load(data) safe?"),
]
reply = llm.invoke(msgs)  # AIMessage
msgs.append(reply)
msgs.append(HumanMessage("And yaml.safe_load?"))
print(llm.invoke(msgs).content)
```

You can also pass `("system", "...")` tuples or `{"role": "user", "content": "..."}` dicts; LangChain converts them. An `AIMessage` has `.content` (text), `.tool_calls` (a list of `{"name", "args", "id"}` dicts), `.usage_metadata` and `.response_metadata` (which includes `finish_reason` and the model name).

### 2.4 Prompt templates

A template is a Runnable that turns a dict of variables into messages:

```python
from langchain_core.prompts import ChatPromptTemplate

prompt = ChatPromptTemplate.from_messages(
    [
        ("system", "You review {language} code. Answer in one sentence."),
        ("human", "Is this safe?\n{code}"),
    ]
)
value = prompt.invoke({"language": "Python", "code": "eval(user_input)"})
print(value.to_messages())
```

Output:

```
[SystemMessage(content='You review Python code. Answer in one sentence.', ...),
 HumanMessage(content='Is this safe?\neval(user_input)', ...)]
```

**The curly-brace trap.** Templates use `{name}` for variables (f-string style). Any literal `{` in your text must be doubled: `{{`. CodeGuardian's system prompt contains `{"findings": [...]}` and repository code is full of braces (dicts, f-strings). Two safe rules:

1. Load the system prompt from a file and **escape it** (`text.replace("{", "{{").replace("}", "}}")`) before putting it in a template, or pass it as a `SystemMessage` object instead of a template string.
2. **Never put repository content into the template string.** Pass it as a variable value: values are inserted literally and are not parsed as templates.

```python
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.messages import SystemMessage

system_text = open("services/scanner_agent/prompts/scanner_v1.md", encoding="utf-8").read()
scan_prompt = ChatPromptTemplate.from_messages(
    [
        SystemMessage(system_text),  # a message object is not parsed for {variables}
        ("human", "{user_message}"),  # code goes in as a value
    ]
)
```

### 2.5 Runnables and LCEL: the `|` operator

LCEL (LangChain Expression Language) is the `|` operator between Runnables. `a | b` is a new Runnable that feeds `a`'s output into `b`:

```python
from langchain_core.output_parsers import StrOutputParser

chain = prompt | llm | StrOutputParser()
print(chain.invoke({"language": "Python", "code": "subprocess.run(cmd, shell=True)"}))
```

Every Runnable has the same methods:

| Method | What it does |
|---|---|
| `invoke(x)` | One input, one output |
| `batch([x1, x2, ...], config={"max_concurrency": 4})` | Many inputs in parallel (threads), outputs in order |
| `stream(x)` | Yields output chunks as they are produced |
| `ainvoke`, `abatch`, `astream` | Async versions for `asyncio` code |

```python
answers = chain.batch(
    [{"language": "Python", "code": c} for c in ["eval(x)", "json.loads(x)", "os.system(x)"]],
    config={"max_concurrency": 2},
)
for chunk in chain.stream({"language": "Python", "code": "pickle.loads(x)"}):
    print(chunk, end="", flush=True)
```

Plain Python functions become Runnables with `RunnableLambda`, and dicts of Runnables run in parallel with `RunnableParallel`:

```python
from langchain_core.runnables import RunnableLambda, RunnableParallel, RunnablePassthrough

shout = RunnableLambda(lambda s: s.upper())
both = RunnableParallel(original=RunnablePassthrough(), loud=shout)
print(both.invoke("hi"))  # {'original': 'hi', 'loud': 'HI'}
```

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Output parsers vs `with_structured_output`

**Output parsers** post-process text: `StrOutputParser` (text), `JsonOutputParser` (parse JSON from text), `PydanticOutputParser` (parse into a model, and generate "format instructions" to paste into your prompt). They rely on the model *following instructions*, so they fail when the model adds prose or misses a field.

**`with_structured_output(Model)`** uses the provider's native mechanism (structured outputs or function calling), so the *service* constrains the output. It returns a Runnable that outputs an instance of your model:

```python
from pydantic import BaseModel, Field


class Triage(BaseModel):
    is_dangerous: bool
    cwe: str | None = Field(description="CWE id like CWE-502, or null")
    reason: str


triage = llm.with_structured_output(Triage)
t = triage.invoke("Assess: data = pickle.loads(request.body)")
print(t)  # Triage(is_dangerous=True, cwe='CWE-502', reason='...')
```

Use `with_structured_output` for anything your code consumes. Use output parsers only for models that lack native support.

Options **(version-sensitive)**:

| Option | Values | Notes |
|---|---|---|
| `method` | `"json_schema"` (structured outputs), `"function_calling"`, `"json_mode"` | Recent `langchain-openai` defaults to `json_schema` for OpenAI/Azure models. If your API version or model does not support it, use `function_calling`. |
| `strict` | `True`/`False`/`None` | Enforce strict schema adherence. Strict mode needs every field required (nullable instead of defaulted). |
| `include_raw` | `True` | Returns `{"raw": AIMessage, "parsed": Model or None, "parsing_error": Exception or None}` instead of raising. Lets you log token usage and handle errors yourself. |

**Lists need a wrapper.** The project document writes `llm.with_structured_output(list[Finding])`. That does not work: the schema's top level must be an object, and `with_structured_output` expects a model class, TypedDict or JSON-schema dict. Wrap the list:

```python
from common.models import Finding


class FindingList(BaseModel):
    findings: list[Finding]


structured = llm.with_structured_output(FindingList, method="function_calling")
```

For CodeGuardian, prefer the LLM-facing model from Skill 1 (`LLMFindingList`, every field required, no `id`/`confidence`/`validated`) with strict structured outputs, and convert to `Finding` in code. `Finding` itself has defaulted fields (`confidence=0.0`, `validated=False`, `rule_id=None`) that strict mode rejects or that you do not want the model to set.

### 3.2 Handling structured-output failures

Even with native support, three things can go wrong: the model refuses, output is truncated (`finish_reason == "length"`), or the parsed data fails Pydantic validators. Use `include_raw=True` to see which:

```python
from services.scanner_agent.schemas import LLMFindingList

structured = llm.with_structured_output(LLMFindingList, method="json_schema", include_raw=True)
out = structured.invoke(messages)
raw, parsed, err = out["raw"], out["parsed"], out["parsing_error"]
finish = raw.response_metadata.get("finish_reason")
if err or parsed is None:
    raise RuntimeError(f"structured output failed: finish_reason={finish} error={err!r}")
tokens = raw.usage_metadata  # log these
```

### 3.3 Tools

A **tool** is a function plus a schema the model can read. The simplest way is the `@tool` decorator; the docstring becomes the description and type hints become the argument schema:

```python
from langchain_core.tools import tool


@tool
def severity_for_cwe(cwe: str) -> str:
    """Return CodeGuardian's default severity for a CWE id such as 'CWE-89'."""
    critical = {"CWE-89", "CWE-78", "CWE-798", "CWE-502"}
    return "critical" if cwe in critical else "major"


print(severity_for_cwe.name, severity_for_cwe.args)  # severity_for_cwe {'cwe': {...}}
print(severity_for_cwe.invoke({"cwe": "CWE-89"}))  # critical
```

For richer argument descriptions, use a Pydantic `args_schema`, or `StructuredTool.from_function`:

```python
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field


class KnowledgeQuery(BaseModel):
    query: str = Field(description="What to look up, e.g. 'safe SQL queries in Python'")
    language: str = Field(default="python")
    k: int = Field(default=5, ge=1, le=8)


def _search(query: str, language: str = "python", k: int = 5) -> str:
    from rag.retrieve import retrieve  # Phase 4

    hits = retrieve(query, language=language, k=k)
    return "\n\n".join(f"[{h['source']}] {h['content']}" for h in hits)


security_knowledge_search = StructuredTool.from_function(
    func=_search,
    name="security_knowledge_search",
    description="Search OWASP, CWE and secure-coding guidance. Returns passages with [source] tags.",
    args_schema=KnowledgeQuery,
)
```

(Adapt `_search` to the return type of your Phase 4 `retrieve`.)

### 3.4 Binding tools and the tool-calling loop

`bind_tools` attaches tool schemas to every call. The model then replies either with text or with `tool_calls`:

```python
llm_with_tools = llm.bind_tools([security_knowledge_search, severity_for_cwe])
ai = llm_with_tools.invoke("What CWE is SQL injection and how do I fix it in Python?")
print(ai.tool_calls)
# [{'name': 'security_knowledge_search', 'args': {'query': 'SQL injection Python fix', ...}, 'id': 'call_abc', 'type': 'tool_call'}]
```

The loop that executes calls and feeds results back, with the limits CodeGuardian needs:

```python
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage


def run_tool_loop(llm, tools, system: str, user: str, max_rounds: int = 6, max_tool_calls: int = 12):
    by_name = {t.name: t for t in tools}
    bound = llm.bind_tools(tools)
    messages = [SystemMessage(system), HumanMessage(user)]
    calls = 0
    for _ in range(max_rounds):
        ai = bound.invoke(messages)
        messages.append(ai)
        if not ai.tool_calls:
            return ai, messages
        for tc in ai.tool_calls:
            calls += 1
            if calls > max_tool_calls:
                content = '{"error": "tool-call budget exhausted; answer with what you have"}'
            elif tc["name"] not in by_name:
                content = f'{{"error": "unknown tool {tc["name"]}"}}'
            else:
                try:
                    content = str(by_name[tc["name"]].invoke(tc["args"]))
                except Exception as exc:  # a tool error becomes data for the model, not a crash
                    content = f'{{"error": "{type(exc).__name__}"}}'
            messages.append(ToolMessage(content=content, tool_call_id=tc["id"]))
    raise TimeoutError("tool loop did not finish within max_rounds")
```

Points to notice: every `tool_call_id` gets a `ToolMessage`; errors are returned to the model as data (so it can adapt) but the loop still has hard caps; exceeding the round cap raises, which the caller turns into a fail-closed outcome. `tool_choice` on `bind_tools` can force a specific tool (`tool_choice="security_knowledge_search"`) or forbid tools (`"none"`), which is useful for the final "answer now" call.

### 3.5 Agents

An **agent** is the loop above, packaged. In LangChain 1.x the recommended constructor is `create_agent` in `langchain.agents`, which builds a LangGraph graph under the hood **(version-sensitive)**:

```python
from langchain.agents import create_agent

from services.scanner_agent.schemas import LLMFindingList

agent = create_agent(
    model=llm,
    tools=[security_knowledge_search],
    system_prompt=system_text,
    response_format=LLMFindingList,  # final answer as a structured object
)
result = agent.invoke(
    {"messages": [{"role": "user", "content": user_message}]},
    config={"recursion_limit": 12},  # hard cap on graph steps (model + tool turns)
)
findings = result["structured_response"].findings
```

Before LangChain 1.0 the equivalent was `langgraph.prebuilt.create_react_agent(model, tools, prompt=..., response_format=...)`. It still exists in many installs but is deprecated in favour of `create_agent`. If `from langchain.agents import create_agent` fails, check `pip show langchain`: you are on 0.x. LangChain 1.x also offers **middleware** for agents (for example limits on model calls or tool calls, and human-in-the-loop); check the agents documentation for the names in your version.

**Agent or hand-written pipeline?** For CodeGuardian's scanner, the steps are known in advance: inventory, rank, run analysers, analyse top files, merge. Most steps do not need the model to *choose* anything. Skill 3 therefore builds a **deterministic pipeline in Python** that calls the LLM with structured output per file, and allows a small, capped tool loop only where the model genuinely benefits from choosing (for example, looking up knowledge or reading a related file). Deterministic orchestration is cheaper, testable and easier to budget. Reach for a free-running agent when the task is open-ended.

### 3.6 Retries and fallbacks

Two layers of retry:

1. **SDK level** (`max_retries` on `AzureChatOpenAI`): retries connection errors, 429 and 5xx, honouring `retry-after`.
2. **Runnable level** (`.with_retry`): retries any exception type you choose, for example a Pydantic `ValidationError` from structured output:

```python
from pydantic import ValidationError

robust = structured.with_retry(
    retry_if_exception_type=(ValidationError,),
    stop_after_attempt=2,
    wait_exponential_jitter=True,
)
```

**Fallbacks** switch to another Runnable on failure:

```python
strict_chain = llm.with_structured_output(LLMFindingList, method="json_schema")
loose_chain = llm.with_structured_output(LLMFindingList, method="function_calling")
chain = strict_chain.with_fallbacks([loose_chain])
```

Be careful with fallbacks to a *different model*: findings quality changes silently. If you fall back, record it in the run metadata so evaluation can see it. And never make the fallback "return an empty list": an empty result looks like "no findings", which in PR mode means approval. That is fail-open. A failed analysis must surface as an error or as "file not analysed".

### 3.7 Async

The scanner analyses many files and calls MCP servers over HTTP, so it should be async. Every Runnable has `ainvoke`, `abatch`, `astream`:

```python
import asyncio


async def analyse_all(chain, inputs: list[dict], concurrency: int = 4):
    sem = asyncio.Semaphore(concurrency)

    async def one(x):
        async with sem:
            return await chain.ainvoke(x)

    return await asyncio.gather(*(one(x) for x in inputs), return_exceptions=True)
```

`return_exceptions=True` keeps one failed file from cancelling the rest; you then inspect each result. Concurrency is your main lever against 429s: start at 4, lower it if you see throttling.

> **(version-sensitive)** For async calls with Entra ID, `AzureChatOpenAI` also accepts `azure_ad_async_token_provider` (built from `azure.identity.aio.DefaultAzureCredential`). Recent versions can use the sync provider for async calls; if you see warnings about blocking calls in the event loop, provide the async one.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Callbacks and token accounting

Callbacks are hooks LangChain calls at events (`on_chat_model_start`, `on_llm_end`, `on_tool_start`, `on_tool_end`, `on_chain_error`, ...). Pass them per call with `config={"callbacks": [...]}`, so they apply to that run and its children.

The simplest way to total tokens **(version-sensitive, langchain-core ≥ 0.3.49)**:

```python
from langchain_core.callbacks import get_usage_metadata_callback

with get_usage_metadata_callback() as cb:
    chain.invoke(...)
    chain.invoke(...)
print(cb.usage_metadata)  # {'<model-name>': {'input_tokens': ..., 'output_tokens': ..., 'total_tokens': ...}}
```

A custom handler that logs each model call with the `scan_id` correlation id from `common/logging.py`:

```python
import time
from langchain_core.callbacks import BaseCallbackHandler

from common.logging import get_logger

log = get_logger("llm")


class LLMLogHandler(BaseCallbackHandler):
    def __init__(self, prompt_version: str):
        self.prompt_version = prompt_version
        self._t0: dict = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._t0[run_id] = time.perf_counter()

    def on_llm_end(self, response, *, run_id, **kwargs):
        ms = int((time.perf_counter() - self._t0.pop(run_id, time.perf_counter())) * 1000)
        gen = response.generations[0][0]
        usage = getattr(gen.message, "usage_metadata", None) or {}
        finish = gen.generation_info.get("finish_reason") if gen.generation_info else None
        log.info(
            "llm_call prompt=%s ms=%d in=%s out=%s finish=%s",
            self.prompt_version,
            ms,
            usage.get("input_tokens"),
            usage.get("output_tokens"),
            finish,
        )
```

It logs numbers, not prompt content, so repository code and secrets stay out of the logs.

### 4.2 Tracing

Tracing records the tree of runs (chain → model → tool) with timings and inputs/outputs. Options:

- **OpenTelemetry to Azure Monitor / Application Insights** (Phase 13): `azure-monitor-opentelemetry` plus a LangChain instrumentation. Microsoft's `langchain-azure-ai` package provides an OpenTelemetry tracer for LangChain and LangGraph that follows the GenAI semantic conventions and integrates with Foundry tracing **(version-sensitive; check its docs for the class name)**.
- **LangSmith**, LangChain's hosted tracing service, enabled with `LANGSMITH_TRACING=true` and an API key. It is a third-party SaaS: traces include prompts, which include repository code. Do not send customer code there without approval; for CodeGuardian, prefer Azure-native tracing.

Whatever the backend, attach `run_name`, `tags` and `metadata` so traces are searchable:

```python
chain.invoke(
    x,
    config={
        "run_name": "scan_file",
        "tags": ["scanner", "scanner_v1"],
        "metadata": {"scan_id": scan_id, "file_path": path},
    },
)
```

### 4.3 Caching

LangChain has a global LLM cache keyed on the prompt and model parameters:

```python
from langchain_core.caches import InMemoryCache
from langchain_core.globals import set_llm_cache

set_llm_cache(InMemoryCache())
```

`langchain_community.cache.SQLiteCache` persists to disk. This helps during development (re-running evaluation without paying twice), but for production CodeGuardian should cache **at the application level**: key on `(prompt_version, deployment, model_version, file_sha256, rag_settings)` and store `LLMFindingList` JSON. That key is explicit, survives prompt-template refactors, and lets `get_file_hash` from `repo-mcp` decide whether to call the model at all. Never cache error results.

### 4.4 Testing LangChain code without calling Azure

- Inject the model: functions take `llm` as a parameter (or call `get_chat_model()` which tests patch).
- For plain text, `langchain_core.language_models.fake_chat_models.GenericFakeChatModel(messages=iter([...]))` returns scripted `AIMessage`s, including ones with `tool_calls`. Use it to test your tool loop's limits and error handling.
- For structured output, the simplest test seam is to wrap "call the model and get `LLMFindingList`" in your own small function and replace that function in tests with one that returns fixed objects. That tests your pre- and post-processing, which is where most bugs are.
- Keep a small number of "live" tests marked `@pytest.mark.live` that run against Azure on demand.

### 4.5 Failure modes specific to LangChain

| Failure | Cause |
|---|---|
| `KeyError: 'Input to ChatPromptTemplate is missing variables {...}'` | Literal braces in a template string |
| `NotImplementedError` from `with_structured_output` | Model class or method without support; switch `method` |
| Schema error from the API mentioning `required` or `additionalProperties` | Defaulted fields under strict mode |
| Tool loop raises about missing tool responses | Not every `tool_call_id` got a `ToolMessage` |
| Event loop blocked / slow async | Sync tools or sync token provider called from async code |
| Import errors after upgrade | API moved between 0.x and 1.x (`create_react_agent` → `create_agent`; some classes moved to `langchain-classic`) |

### 4.6 Security considerations

- **Tools are capabilities.** Bind only what a component needs. The scanner gets read-only repo and analysis tools plus knowledge search. It never gets `github-mcp`.
- **Tool output is untrusted input** to the next model call. Wrap file content in the untrusted-data tags from Skill 1 even when it arrives through a tool.
- **Don't log `messages`.** They contain code. Log counts and metadata.
- **Avoid `eval`-style tools** (Python REPL tools, shell tools). The project rule is "never execute scanned code".

---

## 5. Level 4 · Applying it in CodeGuardian

Here are the LangChain pieces the Scanner Agent needs. Skill 3 assembles them into `services/scanner_agent/agent.py`.

### 5.1 Files you will create in this phase

```
services/scanner_agent/
    __init__.py
    llm.py            # get_chat_model()                     (section 2.2)
    schemas.py        # LLMFinding, LLMFindingList           (Skill 1, section 5.4)
    prompts.py        # load_system_prompt, build_user_message (Skill 1, section 5.3)
    prompts/scanner_v1.md
    tools.py          # MCP + RAG tools                      (this section)
    analyse.py        # per-file LLM analysis chain          (this section)
    agent.py          # planning loop                        (Skill 3)
```

### 5.2 Loading MCP tools (version-sensitive)

`langchain-mcp-adapters` turns MCP tools into LangChain tools. In current versions, `MultiServerMCPClient` is created with a dict of server connections, and `get_tools()` opens a session per call:

```python
# services/scanner_agent/tools.py  (you will build this)
from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from common.config import get_settings


def mcp_client() -> MultiServerMCPClient:
    s = get_settings()
    return MultiServerMCPClient(
        {
            "repo": {"url": s.repo_mcp_url, "transport": "streamable_http"},
            "analysis": {"url": s.analysis_mcp_url, "transport": "streamable_http"},
        }
    )


async def load_mcp_tools() -> dict[str, BaseTool]:
    tools = await mcp_client().get_tools()
    return {t.name: t for t in tools}


def as_json(result: Any) -> Any:
    """Normalise an MCP tool result to Python data.

    Depending on the adapter version, a tool returns a str, a list of content blocks
    ({"type": "text", "text": ...}), or a (content, artifact) tuple.
    """
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, list):
        texts = [b.get("text", "") if isinstance(b, dict) else getattr(b, "text", str(b)) for b in result]
        result = "".join(texts)
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return result
    return result


async def call(tools: dict[str, BaseTool], name: str, **args) -> Any:
    out = as_json(await tools[name].ainvoke(args))
    if isinstance(out, dict) and "error" in out:  # repo-mcp/analysis-mcp return structured errors
        raise RuntimeError(f"{name} failed: {out['error']}")
    return out
```

Older adapter versions (before 0.1) required `async with MultiServerMCPClient(...) as client:`; the current API does not. If authentication between services is added in Phase 9, connections accept `headers` (for example a bearer token). Check the adapter README for your version.

You will mostly call these tools **directly from Python** (deterministic steps), not through the model. That is the point of having them as standard tools: the same `read_file` serves the planning code, the Code Validator's evidence check, and the Report Validator.

### 5.3 The per-file analysis chain

```python
# services/scanner_agent/analyse.py  (you will build this)
from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from services.scanner_agent.llm import get_chat_model
from services.scanner_agent.prompts import PROMPT_VERSION, build_user_message, load_system_prompt
from services.scanner_agent.schemas import LLMFindingList


class AnalysisError(RuntimeError):
    """The LLM could not analyse a file (refusal, truncation, invalid output)."""


def build_file_analyser(llm=None) -> Runnable:
    llm = llm or get_chat_model()
    return llm.with_structured_output(LLMFindingList, method="json_schema", include_raw=True)


async def analyse_file(
    analyser: Runnable,
    *,
    path: str,
    numbered_code: str,
    tool_hits: str,
    knowledge: str,
    scan_id: str,
    callbacks=None,
) -> tuple[LLMFindingList, dict]:
    messages = [
        SystemMessage(load_system_prompt()),
        HumanMessage(build_user_message(path, numbered_code, tool_hits, knowledge)),
    ]
    out = await analyser.ainvoke(
        messages,
        config={
            "run_name": "scan_file",
            "tags": ["scanner", PROMPT_VERSION],
            "metadata": {"scan_id": scan_id, "file_path": path},
            "callbacks": callbacks or [],
        },
    )
    raw, parsed, err = out["raw"], out["parsed"], out["parsing_error"]
    finish = raw.response_metadata.get("finish_reason")
    if err is not None or parsed is None or finish not in (None, "stop"):
        raise AnalysisError(
            f"{path}: finish_reason={finish} parsing_error={type(err).__name__ if err else None}"
        )
    return parsed, (raw.usage_metadata or {})
```

The knowledge argument comes from RAG (Phase 4). The scanner queries it deterministically per file, using hints from static analysis and the file's risk tags, rather than leaving it to the model to remember to call the tool:

```python
from rag.retrieve import retrieve  # Phase 4: retrieve(query, language, k)


def knowledge_for(path: str, risk_tags: list[str], tool_rule_ids: list[str], k: int = 5) -> str:
    query = f"Python secure coding: {' '.join(risk_tags)} {' '.join(tool_rule_ids)} {path}"
    hits = retrieve(query, language="python", k=k)
    return "\n\n".join(f"[source: {h['source']}; cwe: {h.get('cwe_id')}] {h['content']}" for h in hits)
```

Deterministic retrieval makes RAG on/off and top-k 3 vs 6 **easy to switch** for the evaluation experiments (`evaluate-scanner` skill): pass `k=0` to disable.

### 5.4 Optional: a capped agent for deeper analysis

For the riskiest files you can let the model call `read_file` on related files and `security_knowledge_search` itself, using `create_agent` with `response_format=LLMFindingList` and a small `recursion_limit` (for example 10). Give it only read-only tools, wrap tool output as untrusted data, and count its tool calls against the scan budget. Start without this; add it only if evaluation shows missed cross-file issues.

### 5.5 Running it once by hand

With repo-mcp and analysis-mcp running locally (Phase 3) and the seeded repository available to repo-mcp:

```powershell
python -c "import asyncio; from services.scanner_agent.tools import load_mcp_tools; print(sorted(asyncio.run(load_mcp_tools())))"
```

Expected: `['clone_repo', 'get_file_hash', 'list_files', 'read_file', 'run_bandit', 'run_dependency_audit', 'run_linter', 'run_secret_scan', 'run_semgrep', 'search_code']`.

Then a single-file analysis:

```python
# scratch_analyse.py
import asyncio
from services.scanner_agent.analyse import analyse_file, build_file_analyser
from services.scanner_agent.tools import call, load_mcp_tools


async def main():
    tools = await load_mcp_tools()
    text = await call(tools, "read_file", repo="seeded_repo", path="app/db/users.py", start=1, end=200)
    parsed, usage = await analyse_file(
        build_file_analyser(),
        path="app/db/users.py",
        numbered_code=text,
        tool_hits="",
        knowledge="",
        scan_id="dev-1",
    )
    for f in parsed.findings:
        print(f.severity, f.file_path, f.start_line, f.title)
    print(usage)


asyncio.run(main())
```

Adjust the `read_file` argument names and the `repo` value to the signature you implemented in Phase 3 (`read_file(repo, path, start, end)` per the `mcp-server` skill).

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Hello, AzureChatOpenAI

**Goal:** implement `services/scanner_agent/llm.py` and call it from a script that prints the reply and `usage_metadata`.

**You're done when** it works with `az login` and no key, and also with a key in your local `.env` (if you have one), without code changes.

<details><summary>Solution</summary>

Section 2.2 is the solution. Test the key path by setting `AOAI_API_KEY` in `.env` (never commit), and the Entra path by blanking it. If `getattr(s, "aoai_api_key")` is always `None`, the field has not been added to `Settings` yet; add it (as `SecretStr | None = None`) only if you own that change.
</details>

### Exercise 2: Templates and the brace trap

**Goal:** build a `ChatPromptTemplate` with the system prompt from `scanner_v1.md` as a template string (not a `SystemMessage`), observe the error, then fix it two ways.

**You're done when** you can explain the error and both fixes.

<details><summary>Solution</summary>

The error is a missing-variable error for `"findings"` (the template parser sees `{"findings": ...}` as a variable). Fix 1: `SystemMessage(text)`. Fix 2: `text.replace("{", "{{").replace("}", "}}")`. And confirm that putting code containing braces into a *variable value* causes no error.
</details>

### Exercise 3: LCEL batch and stream

**Goal:** build `prompt | llm | StrOutputParser()` that explains a one-line snippet, run it with `batch` over 6 snippets with `max_concurrency=2`, and with `stream` on one.

**You're done when** batch output order matches input order and streaming prints incrementally.

<details><summary>Hint</summary>

Time the batch with `time.perf_counter()` at concurrency 1 and 3 to see the speed-up, and watch for 429s at higher concurrency.
</details>

### Exercise 4: Structured lists through a wrapper

**Goal:** call `llm.with_structured_output(list[Finding])` and record what happens. Then use `LLMFindingList` with `include_raw=True` on a three-issue snippet, convert each to `Finding` with a temporary id, and print the token usage.

**You're done when** you have three valid `Finding` objects and can explain why the bare list failed.

<details><summary>Solution sketch</summary>

The bare list either raises (unsupported schema type) or produces an invalid schema, depending on the version. Conversion: `Finding(id=f"tmp-{i}", **lf.model_dump())`. If a `Finding` validator fails (for example a CWE without the `CWE-` prefix), that is the safety net working: decide whether to drop the field (`cwe=None`) or the finding, and log it.
</details>

### Exercise 5: Tool loop with limits

**Goal:** implement `run_tool_loop` (section 3.4) and test it with `GenericFakeChatModel` scripted to request a tool forever.

**You're done when** a unit test proves the loop stops with `TimeoutError` after `max_rounds`, and another proves the budget error message is returned once `max_tool_calls` is exceeded.

<details><summary>Solution sketch</summary>

```python
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


def looping_model():
    msg = AIMessage(
        content="", tool_calls=[{"name": "severity_for_cwe", "args": {"cwe": "CWE-89"}, "id": "c1"}]
    )
    return GenericFakeChatModel(messages=iter([msg] * 20))
```
`GenericFakeChatModel` may not implement `bind_tools` in your version; if not, subclass it and add `def bind_tools(self, tools, **kw): return self`.
</details>

### Exercise 6: Load MCP tools and call `read_file` directly

**Goal:** implement `tools.py`, list the tools, and call `read_file` and `run_bandit` from Python without any LLM.

**You're done when** `run_bandit` returns JSON that validates as `list[Finding]` with `TypeAdapter(list[Finding]).validate_python(...)`.

<details><summary>Hint</summary>

If `as_json` returns a string that is not JSON, print it: you are probably seeing an error message or the adapter's content-block format. Adjust `as_json` to your adapter version.
</details>

### Exercise 7 (project level): Per-file analyser with accounting

**Goal:** implement `analyse.py` and `LLMLogHandler`, and run the analyser on the five largest files of the seeded repo with `asyncio.gather` and a semaphore of 3.

**You're done when** each file logs one JSON line with `scan_id`, prompt version, tokens and latency; one failing file (simulate by setting `max_tokens=50`) produces an `AnalysisError` that does not stop the others.

<details><summary>Solution sketch</summary>

Use `setup_logging()` and set `scan_id_var` from `common.logging` at the start. Pass `callbacks=[LLMLogHandler(PROMPT_VERSION)]`. With `max_tokens=50`, `finish_reason` is `length` and your check raises `AnalysisError`; `gather(..., return_exceptions=True)` returns it in the results list.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ImportError: cannot import name 'create_agent'` | LangChain 0.x installed | Upgrade, or use `langgraph.prebuilt.create_react_agent` and note the version |
| 404 `DeploymentNotFound` | `azure_deployment` set to the model name | Use `chat` |
| `ClientAuthenticationError` from azure-identity | Not logged in, wrong tenant, or no role | `az login --tenant <tenant-id>`; assign `Cognitive Services OpenAI User` |
| Missing-variable error in a prompt | Literal braces in a template | Use `SystemMessage`, or escape `{{ }}` |
| `with_structured_output` schema rejected | Defaulted/optional fields with strict mode | LLM-facing model with required nullable fields, or `method="function_calling"` |
| `parsed` is `None` with `include_raw=True` | Refusal, truncation or validation error | Inspect `parsing_error` and `finish_reason` |
| Tool never called | Vague tool description, or `tool_choice="none"` | Improve the docstring; check binding |
| MCP tool returns odd content | Adapter returns content blocks or tuples | Normalise with `as_json` |
| 429 storms during batch | Concurrency too high | Semaphore of 2 to 4; rely on `max_retries` |
| Empty findings after an exception | A fallback returned `[]` | Never fall back to empty; raise or mark "not analysed" |

---

## 8. Self-check quiz

1. Which `AzureChatOpenAI` parameter takes the value `chat`?
2. Name two ways to authenticate `AzureChatOpenAI` and which one production uses.
3. What does `prompt | llm | parser` produce, and what interface does it have?
4. What is the difference between `batch` and calling `invoke` in a loop?
5. Why can a literal `{` in a system prompt break a `ChatPromptTemplate`?
6. Why do output parsers fail more often than `with_structured_output`?
7. Why does `with_structured_output(list[Finding])` not work, and what is the fix?
8. What does `include_raw=True` give you?
9. In a tool loop, what must you append for every tool call?
10. What does `recursion_limit` limit in a LangChain 1.x agent?
11. Why should a fallback never return an empty list in CodeGuardian?
12. Where should token usage be logged, and what should not be logged?
13. Why prefer an application-level cache keyed on file hash over the global LLM cache in production?
14. Which MCP servers should the scanner's tools come from, and which must it never have?

<details><summary>Answers</summary>

1. `azure_deployment`.
2. `azure_ad_token_provider` with `DefaultAzureCredential` (production, via managed identity) or `api_key` (local only).
3. A new Runnable (a sequence) with `invoke/batch/stream/ainvoke/abatch/astream`.
4. `batch` runs inputs concurrently (bounded by `max_concurrency`) and returns ordered results.
5. Template strings treat `{name}` as variables; a literal brace is parsed as a variable placeholder.
6. They rely on the model following text instructions; native structured output is enforced by the service.
7. The top level must be an object (and the method expects a model/TypedDict/schema). Wrap: `class FindingList(BaseModel): findings: list[Finding]` (or the LLM-facing `LLMFindingList`).
8. The raw `AIMessage` (usage, finish reason), the parsed object or `None`, and the parsing error instead of an exception.
9. A `ToolMessage` with the matching `tool_call_id`.
10. The number of graph steps (model and tool turns) before the run is stopped with an error.
11. Empty findings look like a clean result, which approves PRs: fail open. Failures must surface.
12. In structured logs/traces with `scan_id`, prompt version, tokens, latency, finish reason; not prompts or code.
13. It is explicit about every factor that changes the answer (prompt version, model, RAG settings, file content), survives refactors, and skips the call entirely for unchanged files.
14. repo-mcp and analysis-mcp (plus the RAG tool). Never github-mcp.
</details>

---

## 9. Interview / design-review questions

**Q1. "Why use LangChain at all instead of the OpenAI SDK directly?"**

<details><summary>Model answer</summary>

For standard interfaces that the rest of the stack relies on: Runnables compose and trace uniformly, `with_structured_output` hides provider differences, MCP tools load through an adapter, and LangGraph (Phase 8) builds on the same abstractions. Callbacks give one place for token accounting and tracing. The cost is an extra dependency that changes quickly, so the team pins versions, keeps a thin factory (`get_chat_model`) and keeps business logic in plain Python so a library change touches few files.
</details>

**Q2. "Should the scanner be a ReAct agent with all tools, or a fixed pipeline?"**

<details><summary>Model answer</summary>

A fixed pipeline for the main path: inventory, ranking, static analysis and retrieval are deterministic and cheap, and the steps are known. The LLM is called per file with structured output. A free agent would spend tokens deciding what code already knows, would be harder to budget and test, and would give injected content more room to steer tool use. A small, capped agent can be added for deep analysis of top-risk files if evaluation shows a recall gain worth the cost.
</details>

**Q3. "How do you make structured output robust?"**

<details><summary>Model answer</summary>

Use native structured outputs with an LLM-facing schema that is strict-compatible; validate again into the domain model; use `include_raw` to log usage and detect refusals and truncation; retry a bounded number of times on validation errors; fall back from `json_schema` to `function_calling` if the deployment lacks support (recording that it happened); and never convert a failure into an empty result.
</details>

**Q4. "How would you test the scanner chain in CI without Azure?"**

<details><summary>Model answer</summary>

Inject the model. Unit-test prompt building, MCP result normalisation, conversion to `Finding`, merging and budgets with fixed `LLMFindingList` fixtures. Test the tool loop with a scripted fake chat model. Keep a few live tests behind a marker for manual or nightly runs, and the evaluation harness for quality.
</details>

**Q5. "You're getting 429s at peak. What do you change?"**

<details><summary>Model answer</summary>

Lower concurrency (the semaphore), keep SDK retries with backoff that honours `retry-after`, reduce tokens per request (focused ranges, fewer RAG passages), cache unchanged files, and spread load across time in PR mode. At the platform level, request more TPM quota or use a provisioned or global deployment. Record throttling metrics so the dashboard shows it.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| Runnable | LangChain's universal interface: `invoke`, `batch`, `stream` and async forms |
| LCEL | LangChain Expression Language: composing Runnables with `|` |
| Chat model | A Runnable that takes messages and returns an `AIMessage` |
| Prompt template | A Runnable that formats variables into messages |
| Output parser | Post-processes model text into data |
| `with_structured_output` | Returns a Runnable that yields instances of a schema using native provider support |
| Tool | A callable with a name, description and argument schema the model can request |
| `bind_tools` | Attaches tool schemas to model calls |
| `ToolMessage` | Message carrying a tool result back to the model, linked by `tool_call_id` |
| Agent | A loop in which the model chooses tools until it produces a final answer |
| `create_agent` | LangChain 1.x agent constructor (built on LangGraph) |
| Callback | Hook invoked on run events, used for logging, tokens and tracing |
| `recursion_limit` | Maximum graph steps for an agent run |
| MCP adapter | `langchain-mcp-adapters`: converts MCP tools to LangChain tools |

---

## 11. Further reading (official documentation)

- LangChain Python documentation: https://docs.langchain.com/oss/python/langchain/overview
- LangChain agents (`create_agent`): https://docs.langchain.com/oss/python/langchain/agents
- LangChain structured output: https://docs.langchain.com/oss/python/langchain/structured-output
- LangChain Python API reference: https://reference.langchain.com/python/
- `langchain-openai` Azure integration: https://docs.langchain.com/oss/python/integrations/chat/azure_chat_openai
- `langchain-mcp-adapters`: https://github.com/langchain-ai/langchain-mcp-adapters
- LangGraph documentation: https://docs.langchain.com/oss/python/langgraph/overview
- Azure Identity client library for Python: https://learn.microsoft.com/python/api/overview/azure/identity-readme
- Azure OpenAI with Microsoft Entra ID (keyless): https://learn.microsoft.com/azure/ai-foundry/openai/how-to/managed-identity

(LangChain's documentation moved to `docs.langchain.com` with the 1.0 release. If a link has moved, start from https://docs.langchain.com and search for the page title.)

---

## 12. Next step

Continue with [Phase 5 · Skill 3: Agent design and planning loops](phase5_skill3_agent_design_and_planning_loops.md), where these pieces become the complete Scanner Agent and you record the Phase 5 baseline.
