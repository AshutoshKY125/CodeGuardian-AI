# Phase 2 · Skill 1: Python Project Setup for a Multi-Service Codebase

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 2 (the skeleton: `common/`, `pyproject.toml`, `requirements*.txt`, `.env.example`, `.venv`) and then *every* later phase. Every MCP server (`mcp_servers/repo_mcp/`, `mcp_servers/analysis_mcp/`, `mcp_servers/github_mcp/`), every agent service (`services/orchestrator/`, `services/scanner_agent/` …), `rag/`, `evaluation/evaluate.py` and every Dockerfile (Phase 12) relies on the import layout you set up here. |
| **Prerequisites** | Python installed (3.11 or newer; you have 3.14 locally), a terminal (PowerShell or Git Bash), Phase 1 finished (`infra/provision.sh` ran and `infra/smoke_test.py` printed `CodeGuardian OK`). No earlier study guide is required. This is the first skill of Phase 2. |
| **Estimated study time** | 6 to 8 hours (reading 3 h, exercises 3 to 5 h) |
| **You will be able to** | explain what an interpreter, a virtual environment and a package are; create and activate a venv on Windows; choose between `requirements.txt` and `pyproject.toml`; explain exactly how `from common.models import Finding` finds its file; lay out a monorepo with many services and one shared package; read and write modern type hints (`X \| None`, `from __future__ import annotations`); use `StrEnum`, `pathlib`, dataclasses; read configuration from environment variables and a `.env` file safely. |

---

## 1. Why this skill exists

CodeGuardian is not one program. By Phase 12 it is roughly **nine programs**: an orchestrator, five agent services, and three MCP servers, each running in its own container. They all need to agree on what a "finding" is, how configuration is read, and how logs look. If each service had its own copy of the `Finding` class, the copies would drift apart within a week. One agent would add a field, another would reject it, and the bug would surface during your demo.

So the project uses one repository (a *monorepo*) with one shared package, `common/`, that every service imports. That design is simple, but it only works if you understand three things very precisely:

1. **Which Python runs your code**, and which libraries that Python can see (interpreters and virtual environments).
2. **How Python finds `common`** when a file says `from common.models import Finding` (the import system and `sys.path`).
3. **Where settings come from** (environment variables, `.env`, Key Vault in production).

Most "it works on my machine" problems in Python projects are one of those three. Here is a mental model to keep in mind for the whole chapter:

```
             ┌──────────────────────────────── your laptop ───────────────────────────────┐
             │                                                                            │
             │  System Python 3.14  (C:\...\Python314\python.exe)                         │
             │        │  "python -m venv .venv" copies/links the interpreter               │
             │        ▼                                                                   │
             │  .venv\  ── its own site-packages\ (pydantic, langgraph, azure-identity…)  │
             │        │                                                                   │
             │        │  you run:  python -m pytest      (from the repo root)             │
             │        ▼                                                                   │
             │  sys.path = [ repo root, ...stdlib..., .venv\Lib\site-packages ]           │
             │        │                                                                   │
             │        ├─ "import common"  → finds  <repo root>\common\__init__.py         │
             │        └─ "import pydantic"→ finds  .venv\Lib\site-packages\pydantic\      │
             │                                                                            │
             │  Settings: OS environment variables  >  .env file  >  defaults in code     │
             └────────────────────────────────────────────────────────────────────────────┘
```

The analogy: the **interpreter** is a kitchen, the **virtual environment** is a pantry stocked only for this recipe, **packages** are labelled shelves inside the pantry, and **`sys.path`** is the list of rooms the cook searches, in order, when the recipe says "get `common.models`". If the cook starts in the wrong room (you ran the script from the wrong folder), the shelf is not found, even though it exists.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 The interpreter and its version

Python source code (`.py` files) is executed by a program called the **interpreter**. On Windows you usually have one or more of these:

- `python.exe` installed from python.org (for example `C:\Users\<you>\AppData\Local\Programs\Python\Python314\python.exe`),
- the **Python launcher** `py.exe`, which lets you pick a version,
- the Microsoft Store stub `python.exe`, which opens the Store if Python is not installed. It is a common source of confusion.

Find out what you have:

```powershell
python --version          # e.g. Python 3.14.x
py --list                 # all versions the launcher knows about (e.g. -V:3.14 *, -V:3.11)
Get-Command python | Select-Object Source   # which python.exe PowerShell will run
python -c "import sys; print(sys.executable); print(sys.version)"
```

Expected output of the last line (your paths will differ):

```
C:\Users\you\AppData\Local\Programs\Python\Python314\python.exe
3.14.x (tags/v3.14.x:...) [MSC v.19xx 64 bit (AMD64)]
```

**Why the version matters in this project.** You develop on 3.14, but the containers in Phase 12 use `python:3.11-slim` (CLAUDE.md, "Dockerfiles"). `pyproject.toml` therefore says `requires-python = ">=3.11"`, and Ruff is configured with `target-version = "py311"`. The rule is: **write code that runs on 3.11**. Features that only exist in 3.12+ (for example the `type X = ...` alias statement, or PEP 695 generics `def f[T](x: T)`) will run on your laptop and crash in the container with a `SyntaxError`. Section 4.4 shows how to test against 3.11 locally.

### 2.2 Virtual environments (venv)

If you `pip install` packages into the system Python, every project on your machine shares them. Project A needs `pydantic 1.x`, project B needs `pydantic 2.x`, and one of them breaks. A **virtual environment** is a folder containing a lightweight copy of (or link to) the interpreter plus its own private `site-packages` directory. Installing into it does not affect anything else.

Create and activate one in the repo root (this is exactly the command in CLAUDE.md):

```powershell
cd C:\Users\Administrator\Desktop\Trainings\capstone_demo
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell refuses with *"running scripts is disabled on this system"*, allow locally created scripts for your user once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

In Git Bash the activation script is different:

```bash
source .venv/Scripts/activate
```

After activation your prompt starts with `(.venv)`, and `python` now means `.venv\Scripts\python.exe`. Prove it:

```powershell
python -c "import sys; print(sys.prefix); print(sys.base_prefix)"
```

Expected: `sys.prefix` ends in `\.venv`; `sys.base_prefix` points to the real installation. When they differ, you are inside a venv. That is the most reliable test.

Things to know about venvs:

- A venv is **disposable**. If it gets into a strange state, delete the folder (`Remove-Item -Recurse -Force .venv`) and recreate it. Never edit files inside it.
- A venv is **not portable**. Do not copy it to another machine or into a Docker image; the paths inside are absolute. That is why `.venv/` is in `.gitignore`.
- You do not *have* to activate. `.\.venv\Scripts\python.exe -m pytest` uses the venv explicitly. This is handy in scripts and CI.
- To create a venv with a specific version: `py -3.11 -m venv .venv311`.

### 2.3 pip: installing packages

`pip` installs packages from the Python Package Index (PyPI). Always run it as `python -m pip`, so it is guaranteed to install into the interpreter you think it does:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m pip show pydantic          # version + location
python -m pip list                   # everything installed
python -m pip freeze > freeze.txt    # exact versions, for pinning (do not commit blindly)
```

`pip show <pkg>` is a habit to build now. Throughout these guides you will see notes such as *"this API is version-sensitive; check with `pip show langgraph`"*. Fast-moving libraries (LangChain, LangGraph, MCP, A2A, Microsoft Agent Framework, Azure AI SDKs) rename things between minor versions.

### 2.4 Modules and packages

- A **module** is a single `.py` file. `common/models.py` is the module `common.models`.
- A **package** is a directory of modules. `common/` is the package `common`. A directory with an `__init__.py` file is a *regular package*; Python runs `__init__.py` the first time the package is imported.

Here is the real `common/__init__.py`:

```python
"""Shared package for CodeGuardian AI services."""

from common.models import Category, Finding, Severity, fingerprint

__all__ = ["Category", "Finding", "Severity", "fingerprint"]
```

It does two things. It **re-exports** the most-used names, so both `from common.models import Finding` and `from common import Finding` work. And `__all__` declares the public API, which is what `from common import *` would import and what linters treat as intentionally exported. (Avoid `import *` in real code. It hides where names come from.)

A directory *without* `__init__.py` can still be imported in Python 3 as a **namespace package**, but namespace packages behave differently (they can be split across several folders, and tools such as pytest and setuptools treat them differently). In this project, every package directory has an `__init__.py`: `mcp_servers/`, `mcp_servers/analysis_mcp/normalisers/`, `services/scanner_agent/`, and so on. Keep it that way. When you create a new folder that will hold Python code, create an empty `__init__.py` in it immediately.

### 2.5 Absolute imports

There are two import styles:

```python
from common.models import Finding  # absolute: full path from a top-level package
from .models import Finding  # relative: "the models module next to me"
```

This project uses **absolute imports everywhere**. They are unambiguous when you read them, they work the same from tests, scripts and services, and they keep working when a file moves inside its package. Relative imports also only work inside a package that was itself imported as a package, which trips beginners up (see Section 2.6).

### 2.6 The import system and why you run from the repo root

When Python executes `import common`, it searches the directories in the list `sys.path`, **in order**, and uses the first match. `sys.path` is built like this:

1. **The first entry depends on how you started Python:**
   - `python some/dir/script.py` puts `some/dir/` (the *script's* folder) first.
   - `python -m package.module` puts the **current working directory** first.
   - `python -c "..."` or the interactive prompt puts the current directory first (as `''`).
2. The `PYTHONPATH` environment variable, if set.
3. The standard library.
4. `site-packages` of the active interpreter or venv (where pip installed things).

Let's see it break and then fix it. Imagine you later write `services/orchestrator/main.py` that starts with `from common.config import get_settings`.

```powershell
# From the repo root:
python services\orchestrator\main.py
# ModuleNotFoundError: No module named 'common'
```

Why? Python put `services\orchestrator\` first on `sys.path`, not the repo root. There is no `common` folder in `services\orchestrator\`, so the import fails. The fix is to run it **as a module, from the repo root**:

```powershell
python -m services.orchestrator.main
```

Now the current directory (the repo root) is first on `sys.path`, `common/` is right there, and `services.orchestrator.main` is found through `services/__init__.py` → `services/orchestrator/__init__.py` → `main.py`. You will use the same pattern for uvicorn: `uvicorn services.orchestrator.main:app --port 8000`, run from the root.

You can print the search path at any time:

```powershell
python -c "import sys, pprint; pprint.pprint(sys.path)"
```

**How do the tests find `common`?** The tests run `from common.models import Finding`, and pytest is started from the root. pytest's default import mode (`prepend`) looks at each test file, walks *up* the directory tree while it finds `__init__.py` files, and inserts the first directory *without* one into `sys.path`. Because `tests/__init__.py` exists, `tests/` is a package, so pytest inserts the parent, which is the repo root. That is why `pytest -q` works with no extra configuration. (An alternative is `pythonpath = ["."]` under `[tool.pytest.ini_options]`, which adds the root explicitly. Both approaches are fine. The project currently relies on the `tests/__init__.py` behaviour.)

**Rule for the whole project:** *open your terminal in the repo root, and start things with `python -m ...`, `pytest`, or `uvicorn package.module:app`.* Three scripts are written to be run by path from the root (`python infra/smoke_test.py`, `python evaluation/evaluate.py`, `python docs/diagram/build_diagram.py`). They work because they do not import `common`, or because they add the root themselves (shown later).

### 2.7 Type hints in one page

Type hints are annotations that say what types a variable, parameter or return value should have. Python does **not** enforce them at runtime. They are for readers, editors and type checkers (mypy, Pyright), and for libraries that read them on purpose, like **Pydantic**, which turns them into runtime validation. That last point is why type hints matter so much in this project.

```python
def count_blocking(findings: list[Finding], threshold: int = 2) -> int: ...


rule_id: str | None = None  # "a str or None"; the modern spelling of Optional[str]
by_file: dict[str, list[Finding]] = {}
pair: tuple[int, int] = (42, 47)  # fixed length: start_line, end_line
```

Key facts:

- Since Python 3.9 you write built-in generics directly: `list[int]`, `dict[str, int]`. You no longer need `typing.List`.
- Since Python 3.10 you write unions with `|`: `str | None` instead of `Optional[str]` / `Union[str, None]`. Ruff's `UP` rules (selected in `pyproject.toml`) rewrite the old spellings automatically.
- `str | None` does **not** mean "optional argument". It means "the value may be `None`". Whether you *must* supply it depends on whether it has a default: `rule_id: str | None = None` is optional; `rule_id: str | None` (no default) is required but may be `None`.

**`from __future__ import annotations`.** Every module in `common/` starts with this line. It makes Python store *all* annotations in the module as strings and evaluate them lazily, only when something asks for them. Two practical benefits:

1. **Forward references.** In `common/models.py`, the model validator is declared as `def _line_range(self) -> Finding:` *inside* the `Finding` class body, before the name `Finding` exists. Without the future import you would have to write `-> "Finding"` in quotes.
2. **Cheaper imports.** Annotations are not evaluated at import time.

Pydantic understands this mode and resolves the string annotations when it builds the model. (Python 3.14 introduces *deferred evaluation of annotations* by default, PEP 649/749, so the future import matters less there. But your containers run 3.11, so keep the import.)

### 2.8 Enums and `StrEnum`

An **enum** is a fixed set of named constants. The `Finding` schema has two of them:

```python
from enum import StrEnum


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"
```

Why an enum and not plain strings? With plain strings, `"High"`, `"high"`, `"HIGH"` and `"hihg"` are all "valid", and the gate policy (`severity in {"critical", "major"}`) silently fails open on a typo. With an enum there are exactly four legal values, and your editor autocompletes them.

`StrEnum` (Python 3.11+) members *are* strings, so they compare equal to strings and print as their value:

```python
>>> Severity.CRITICAL == "critical"
True
>>> str(Severity.CRITICAL), f"{Severity.CRITICAL}"
('critical', 'critical')
>>> Severity("major")
<Severity.MAJOR: 'major'>
>>> Severity("high")
ValueError: 'high' is not a valid Severity
```

The project document (section 4.2) and the `finding-schema` skill file show the older pattern, `class Severity(str, Enum)`. It behaves almost the same, with one trap: since Python 3.11, `str()` and f-strings on a `(str, Enum)` member return the *qualified name*:

```python
>>> from enum import Enum
>>> class Old(str, Enum):
...     X = "x"
>>> str(Old.X), f"{Old.X}"
('Old.X', 'Old.X')      # surprise: not 'x'
```

That would put `Severity.CRITICAL` instead of `critical` into a report template or a GitHub check-run title. `common/models.py` uses `StrEnum` to avoid exactly that. Both forms serialise to `"critical"` in JSON through Pydantic, so they are wire-compatible.

Enums can also carry behaviour. `Severity.rank` is a property used for sorting (higher means more severe):

```python
>>> sorted([Severity.MINOR, Severity.CRITICAL, Severity.INFO], key=lambda s: s.rank, reverse=True)
[<Severity.CRITICAL: 'critical'>, <Severity.MINOR: 'minor'>, <Severity.INFO: 'info'>]
```

### 2.9 `pathlib`: paths as objects

Use `pathlib.Path` instead of string concatenation and `os.path`:

```python
from pathlib import Path, PurePosixPath

root = Path(__file__).resolve().parent.parent  # folder two levels up from this file
report = root / "reports_out" / "scan-123.json"  # "/" joins paths, OS-correct
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text('{"ok": true}', encoding="utf-8")
print(report.exists(), report.suffix, report.stem)  # True .json scan-123
for py in (root / "common").glob("*.py"):
    print(py.name)
```

Two classes matter for CodeGuardian:

- `Path` is the *concrete* path for the machine you are on (`WindowsPath` on your laptop, `PosixPath` in the Linux container). It can touch the disk.
- `PurePosixPath` is a *pure* path that always uses `/` and never touches the disk. `Finding.file_path` is validated with `PurePosixPath` because finding paths are **repository-relative POSIX strings** (`app/db/users.py`), no matter which OS produced them. A scan run on Windows must produce the same path string as a scan run in Linux. Otherwise fingerprints (Phase 7) would differ and every finding would look "new".

`infra/smoke_test.py` shows a nice idiom: `Path(__file__).with_name(".deploy.env")` means "the file `.deploy.env` in the same folder as this script", independent of the current directory.

**Path safety preview (Phase 3).** `repo-mcp` must reject `../../etc/passwd`. The robust pattern is to resolve and then check containment:

```python
WORK = Path("/work").resolve()


def safe_path(rel: str) -> Path:
    p = (WORK / rel).resolve()
    if not p.is_relative_to(WORK):  # Python 3.9+
        raise ValueError(f"path escapes sandbox: {rel!r}")
    return p
```

`resolve()` collapses `..` and follows symlinks, so tricks like `a/../../x` and symlinks pointing outside are caught. You will build and test this properly in Phase 3.

### 2.10 Dataclasses (and a preview of Pydantic)

A **dataclass** generates `__init__`, `__repr__` and `__eq__` from annotated fields:

```python
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FileGroup:
    directory: str
    files: list[str] = field(default_factory=list)


g = FileGroup("app/db", ["app/db/users.py"])
print(g)  # FileGroup(directory='app/db', files=['app/db/users.py'])
FileGroup(directory=123)  # no error! type hints are not enforced
```

That last line is the key difference. **Dataclasses trust you; Pydantic checks you.** Use a dataclass for internal values that your own code builds (a file group inside the scanner). Use a Pydantic `BaseModel` at every **trust boundary**, meaning any place data arrives from outside your function: LLM output, A2A messages, MCP tool results, HTTP requests, Cosmos documents, environment variables. In CodeGuardian, findings cross a boundary at almost every step, so `Finding` is a Pydantic model. Skill 2 is entirely about Pydantic.

| | `@dataclass` | Pydantic `BaseModel` |
|---|---|---|
| Validates types at runtime | No | Yes (and coerces, e.g. `"5"` → `5` in lax mode) |
| Parses JSON | No (you call `json.loads` and build it) | `Model.model_validate_json(...)` |
| Emits JSON Schema | No | `Model.model_json_schema()` |
| Speed of creation | Fastest | Fast (Rust core), but validation costs something |
| Use in CodeGuardian | Internal helpers | `Finding`, `Settings`, API bodies, LLM structured output |

### 2.11 Environment variables and `.env`

Configuration that changes between environments (laptop, Docker Compose, Azure) must not be hard-coded. The Twelve-Factor convention, which this project follows, is: **configuration lives in environment variables**.

Reading one directly:

```python
import os

endpoint = os.environ["AOAI_ENDPOINT"]  # KeyError if missing: good for required values
deployment = os.environ.get("CHAT_DEPLOYMENT", "chat")  # default if missing
```

Setting one for the current PowerShell session, and in bash:

```powershell
$env:CHAT_DEPLOYMENT = "chat"
Remove-Item Env:CHAT_DEPLOYMENT
```

```bash
export CHAT_DEPLOYMENT=chat
CHAT_DEPLOYMENT=chat python -m pytest   # just for one command
```

Typing twenty variables in every new terminal is tedious, so local development uses a **`.env` file**: plain `KEY=value` lines in the repo root that a loader reads at startup. The project's rules:

- `.env.example` is **committed**. It lists every key (Appendix B of the project document) with placeholders and no secrets.
- `.env` is **never committed**. `.gitignore` contains `.env`, `.env.*` and the exception `!.env.example`.
- Every `*_KEY`, `*_CONNECTION_STRING` and `*_TOKEN` in `.env` is **optional**. Leave it blank and the code uses Microsoft Entra ID through `DefaultAzureCredential` (your `az login` locally, managed identity in Azure). In Azure the values never come from a file. Container Apps injects them from Key Vault with `secretref:`.

To create your local file:

```powershell
Copy-Item .env.example .env
notepad .env
```

The project does not call `os.environ` all over the code. It reads everything once through a typed `Settings` class in `common/config.py`, built with `pydantic-settings`. Skill 2 covers it in depth. For now, know that `get_settings().chat_deployment` is the one way to read the chat deployment name.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 `requirements.txt` vs `pyproject.toml`

You will see both files in this repo, and they do different jobs.

**`requirements.txt`** is a list of things to install, read by `pip install -r`. It is about the **environment**: what to put in this venv or this container. It can contain version ranges (`pydantic>=2.9`) or exact pins (`pydantic==2.11.3`), and it can include other files (`-r requirements.txt`).

The project has two:

```text
# requirements.txt  (runtime: what services need)
pydantic>=2.9
pydantic-settings>=2.6
fastapi>=0.115
...
mcp>=1.2
azure-identity>=1.19
...

# requirements-dev.txt  (development: runtime + tools)
-r requirements.txt
pytest>=8.3
pytest-asyncio>=0.24
ruff>=0.8
pre-commit>=4.0
```

The split matters for containers. A production image installs `requirements.txt` only. Test runners and linters do not belong in the image, because every extra package is extra attack surface and extra megabytes.

**`pyproject.toml`** is the standard (PEP 518/621) configuration file for a Python **project**. It holds project metadata (`[project]`) and configuration for tools (`[tool.pytest...]`, `[tool.ruff...]`). It *can* also declare dependencies (`dependencies = [...]` under `[project]`) and make the project installable with `pip install -e .`.

The project's real `pyproject.toml`:

```toml
[project]
name = "codeguardian-ai"
version = "0.1.0"
description = "Agentic code review, vulnerability scanning and PR security gate on Azure"
requires-python = ">=3.11"

[tool.setuptools.packages.find]
include = ["common*", "mcp_servers*", "rag*", "services*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
asyncio_default_fixture_loop_scope = "function"

[tool.ruff]
line-length = 110
target-version = "py311"
extend-exclude = ["evaluation/seeded_repo", "docs"]  # seeded_repo is deliberately vulnerable

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "S"]  # S = bandit rules: we follow our own advice
ignore = ["S101"]                          # assert is fine in tests

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S"]
```

Line by line:

- **`[project]`**: name, version, description, and `requires-python = ">=3.11"`. pip refuses to install the project on an older Python. It documents the contract with the 3.11 containers.
- **`[tool.setuptools.packages.find]`**: *if* someone runs `pip install -e .`, setuptools packages these four top-level packages and nothing else. `tests`, `evaluation`, `infra` and `docs` stay out of any built distribution. There is no `[build-system]` table, so pip falls back to setuptools' legacy backend. That is fine for an application that is never published to PyPI. If you want editable installs to be explicit, add:

  ```toml
  [build-system]
  requires = ["setuptools>=69"]
  build-backend = "setuptools.build_meta"
  ```

- **`[tool.pytest.ini_options]`**: tests live in `tests/`, output is quiet (`-q`), and pytest-asyncio gives each async fixture its own event loop (Skill 3).
- **`[tool.ruff]` and `[tool.ruff.lint]`**: lint and format configuration (Skill 4). Note `target-version = "py311"`. Ruff uses it to decide which modernisations are safe (`UP` rules) and to flag syntax that does not exist on 3.11.

**Which should declare the dependencies?** There are three common layouts:

| Option | How | Good for | Cost |
|---|---|---|---|
| A. requirements files only (this project today) | `requirements.txt` + `requirements-dev.txt`, metadata/tools in `pyproject.toml` | Applications deployed as containers; simplest mental model | Two places to look; ranges unless you pin |
| B. `pyproject.toml` dependencies + optional extras | `dependencies = [...]`, `[project.optional-dependencies] dev = [...]`, `pip install -e ".[dev]"` | Libraries; one source of truth | Editable install needed; per-service images harder |
| C. Lock file tooling (pip-tools `pip-compile`, uv, Poetry) | Ranges in `.in`/`pyproject.toml`, exact pins + hashes generated in a lock file | Reproducible production builds | One more tool to learn |

The project uses A now and will **pin exact versions once the stack is validated** (the comment at the top of `requirements.txt` says so). CLAUDE.md's Dockerfile convention says "pinned requirements", and Phase 12 requires it. A container built today with `langgraph>=0.2` and one built next month may get different major versions. For fast-moving agent libraries that is a real outage risk. A practical path:

```powershell
# after everything works locally:
python -m pip freeze | Out-File -Encoding utf8 requirements.lock.txt
# or, with pip-tools:  pip-compile requirements.txt -o requirements.lock.txt --generate-hashes
```

Then the Dockerfiles install from the lock file.

### 3.2 A monorepo with many services and one shared package (Appendix A)

The project document's Appendix A and CLAUDE.md define this layout. Here it is annotated with what exists after Phase 2 (✓) and what you will build later (→ phase):

```
capstone_demo/
├── CLAUDE.md, PLAN.md, SUMMARY.md     ✓ rules, plan, requirements
├── pyproject.toml                     ✓ project metadata + pytest/ruff config
├── requirements.txt / -dev.txt        ✓ dependencies
├── .env.example                       ✓ every config key, no secrets (.env is gitignored)
├── .gitignore, .pre-commit-config.yaml✓ hygiene (Skill 4)
├── docker-compose.yml                 → Phase 9  (all services locally)
├── common/                            ✓ THE shared package
│   ├── __init__.py                    ✓ re-exports Finding, Category, Severity, fingerprint
│   ├── models.py                      ✓ Finding schema (Skill 2)
│   ├── config.py                      ✓ Settings (Appendix B keys)
│   └── logging.py                     ✓ JSON logs + scan_id + secret masking
├── mcp_servers/
│   ├── repo_mcp/        server.py, Dockerfile           → Phase 3
│   ├── analysis_mcp/    server.py, normalisers/, Dockerfile → Phase 3
│   └── github_mcp/      server.py, Dockerfile           → Phase 3/10
├── rag/                 data/, ingest.py, retrieve.py   → Phase 4
├── services/
│   ├── orchestrator/    main.py, graph.py, webhook.py   → Phases 8, 10
│   ├── scanner_agent/   agent.py, a2a_server.py         → Phases 5, 9
│   ├── validator_agent/                                 → Phases 6A, 9
│   ├── report_agent/    templates/                      → Phases 6, 9
│   ├── report_validator_agent/                          → Phases 6B, 11A
│   └── pr_gate_agent/   policy.py                       → Phases 10, 11B
├── evaluation/          seeded_repo/, ground_truth.csv, evaluate.py → Phases 5, 13
├── infra/               provision.sh ✓, smoke_test.py ✓, deploy script → Phase 12
├── tests/               test_models.py ✓, test_common.py ✓, fixtures/ ✓
└── docs/                architecture.png ✓, diagram/ ✓
```

Design reasons worth being able to explain:

1. **One folder per deployable service.** Each will get its own Dockerfile and its own Container App. That makes "what is in this image?" easy to answer.
2. **Shared code lives in exactly one place, `common/`.** Services import from it. They never import from *each other*. If `scanner_agent` imported `services.validator_agent.something`, the two services could no longer be deployed independently. If two services need the same code, move it to `common/`.
3. **Contracts are shared, implementations are not.** `common/` holds the `Finding` schema, configuration and logging, which are the things that *must* be identical everywhere. Each agent's prompts, tools and logic stay in its own folder.
4. **Tests are central** (`tests/`), so `pytest` from the root runs everything. Later you may add markers to run only unit tests (Skill 3).
5. **`evaluation/seeded_repo/` is deliberately vulnerable code** and is excluded from Ruff (`extend-exclude`) and from secret scanning rules. You never import it, and you never execute it.

**How shared code gets into containers (Phase 12 preview).** The project document's example builds `az acr build ... ./services/orchestrator`. With that build context the Docker daemon only sees `services/orchestrator/`, so `common/` is *missing* from the image and the service dies with `ModuleNotFoundError: No module named 'common'`. Build from the **repo root** and point at the service's Dockerfile instead:

```powershell
az acr build -r $env:ACR -t orchestrator:$(git rev-parse --short HEAD) -f services/orchestrator/Dockerfile .
```

with a Dockerfile that copies both the shared package and the service, preserving the package structure:

```dockerfile
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common/ ./common/
COPY services/__init__.py ./services/__init__.py
COPY services/orchestrator/ ./services/orchestrator/
RUN useradd -m appuser && chown -R appuser /app
USER appuser
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "services.orchestrator.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

`WORKDIR /app` plus `uvicorn services.orchestrator.main:app` is the same "run from the root as a module" rule as on your laptop. Add a `.dockerignore` at the root containing `.venv`, `.env`, `.git`, `evaluation/seeded_repo` and so on, so the build context stays small and secret-free.

### 3.3 Type hints you will meet in this project

Beyond the basics, these appear constantly in LangGraph, FastAPI and Pydantic code:

```python
from collections.abc import Callable, Iterable, Sequence, Mapping, AsyncIterator
from typing import Annotated, Any, Literal, TypedDict, Protocol, TypeVar

Mode = Literal["full", "pr"]  # exactly one of these strings


class ScanState(TypedDict, total=False):  # dict with known keys (LangGraph state, Phase 8)
    scan_id: str
    mode: Mode
    candidate_findings: list[Finding]


class RepoReader(Protocol):  # "anything with this method" (structural typing)
    def read_lines(self, path: str, start: int, end: int) -> str: ...


def first_blocking(findings: Iterable[Finding]) -> Finding | None: ...


Handler = Callable[[dict[str, Any]], dict[str, Any]]
```

- **`Literal`**: a tiny inline enum for parameters. Good for `mode`, not for persisted schemas (use an enum there).
- **`TypedDict`**: a typed dictionary. LangGraph state is commonly a `TypedDict`, often with `Annotated[list[Finding], operator.add]` to declare a *reducer* (how parallel results merge). You will meet this in Phase 8.
- **`Annotated[T, metadata]`**: attaches extra information to a type without changing it. Pydantic uses it for constraints (`Annotated[int, Field(ge=1)]`), FastAPI for dependencies, LangGraph for reducers.
- **`Protocol`**: lets you type "anything that has `read_lines`", which is excellent for swapping a real MCP client for a fake in tests (Skill 3).
- Accept general types (`Iterable`, `Sequence`, `Mapping`) and return concrete types (`list`, `dict`).

A static type checker is optional for the capstone. Ruff does not type-check. If you want one, `pip install mypy` and run `mypy common` from the root, or use Pylance (Pyright) in VS Code, which highlights type errors as you type.

### 3.4 `__name__ == "__main__"` and entry points

Every script in this project ends like `infra/smoke_test.py`:

```python
def main() -> int:
    ...
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

When a file is *run*, its `__name__` is `"__main__"`. When it is *imported*, `__name__` is its module name and the block does not run. That lets tests import `main` (or helpers) without triggering side effects such as API calls. Returning an int and passing it to `sys.exit` gives a proper process exit code, so `0` means success and anything else means failure. CI systems and shell scripts rely on this.

Notice also that `smoke_test.py` imports `azure.identity` and `openai` *inside* `main()`. That is a deliberate lazy import: the module can be imported (and `load_state` tested) even on a machine without those packages.

### 3.5 Making scripts robust to the working directory

For a script that must import `common` but is run by path (for example `python evaluation/evaluate.py`), you have two choices:

```python
# Option 1 (preferred): document "run with python -m evaluation.evaluate from the repo root"
# (requires evaluation/__init__.py)

# Option 2: add the repo root to sys.path at the top of the script
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
from common.models import Finding  # noqa: E402  (import not at top of file, intentionally)
```

Option 2 is a pragmatic hack that is acceptable for a handful of CLI scripts. Never use it inside library code such as `common/` or the services.

### 3.6 Reading configuration: the project pattern

Here is the core of `common/config.py` (Skill 2 covers it field by field):

```python
from functools import lru_cache
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    aoai_endpoint: str = ""
    chat_deployment: str = "chat"
    aoai_api_key: SecretStr | None = None  # optional, local dev only
    ...
    max_files: int = 200
    scan_timeout_seconds: int = 600


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

Three ideas from this chapter meet here:

- **Field name → environment variable.** `aoai_endpoint` is filled from `AOAI_ENDPOINT` (matching is case-insensitive by default).
- **Types are enforced.** `MAX_FILES=abc` in `.env` fails at startup with a clear error, instead of crashing deep inside the scanner.
- **`env_file=".env"` is relative to the current working directory.** Yet another reason to start everything from the repo root. If you start a service from `services/orchestrator/`, your `.env` is silently not found and every endpoint is `""`.

`@lru_cache` makes `get_settings()` build the object once per process and return the same instance after that. It is cheap to call anywhere, and the `.env` file is read once. In tests, either construct `Settings(...)` directly (as `tests/test_common.py` does) or call `get_settings.cache_clear()` after changing environment variables.

### 3.7 Credentials locally: keys vs Entra ID

Your `.env` can contain optional keys (`AOAI_API_KEY`, `SEARCH_API_KEY`, `COSMOS_KEY`, `STORAGE_CONNECTION_STRING`, `GITHUB_TOKEN` …). The preferred path is to leave them **blank** and authenticate with your Azure CLI login:

```python
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AzureOpenAI
from common.config import get_settings

s = get_settings()
key = s.aoai_api_key.get_secret_value() if s.aoai_api_key else ""
if key:  # local dev with a key
    client = AzureOpenAI(azure_endpoint=s.aoai_endpoint, api_key=key, api_version=s.aoai_api_version)
else:  # Entra ID: az login locally, managed identity in Azure
    token = get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
    )
    client = AzureOpenAI(
        azure_endpoint=s.aoai_endpoint, azure_ad_token_provider=token, api_version=s.aoai_api_version
    )
```

Notice the truthiness check. A line like `AOAI_API_KEY=` in `.env` (blank) produces `SecretStr('')`, not `None`, and an empty `SecretStr` is falsy, so blank behaves like "not set". Skill 2 explains this in detail. You do not need to write this code in each service: the repository already has **`common/azure_clients.py`**, which provides `openai_client()`, `search_client()`, `cosmos_client()`, `blob_service_client()` and `github_private_key()` following exactly this rule. **`study/00_resources_setup.md`** tells you where each endpoint and optional key comes from. `DefaultAzureCredential` tries several sources in order: environment variables, workload identity, managed identity, then developer tools such as the Azure CLI. So the same code runs on your laptop (`az login`) and in Container Apps (managed identity) without changes. That is the whole point.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Reproducible environments

A senior engineer asks: *"If I rebuild this image in three months, will I get the same bytes?"* With `>=` ranges, no. Production hygiene:

- **Pin everything that ships**, including transitive dependencies (a lock file), and ideally with hashes (`--require-hashes`) so a compromised mirror cannot swap a package.
- **Pin the base image** at least to a minor version (`python:3.11-slim`), and for high assurance, by digest.
- **Upgrade deliberately**: a scheduled dependency bump (Dependabot or Renovate on GitHub), with the test suite as the gate.
- **Record the versions** of the agent libraries in the design note (Phase 11 asks for this explicitly: *"record the versions used"*).

### 4.2 Supply-chain security for Python

Your project *is* a security scanner. Reviewers will look at its own hygiene.

- Run `pip-audit` (the same tool `analysis-mcp` runs on scanned repos) on your own requirements: `pip install pip-audit; pip-audit -r requirements.txt`.
- Install only from PyPI, watch for typosquats (`pydanticc`, `langchian`), and never `pip install` a package name you saw in scanned code or in LLM output without checking it.
- Never run `pip install` inside the analysis container *on the scanned repository's requirements*. Installing a package can execute its `setup.py`, which is code execution of untrusted content and violates rule 4 in CLAUDE.md. `pip-audit` can audit a requirements file without installing it (check its `--no-deps`/`--disable-pip` options for your version).
- Images run as non-root (`appuser`) with no compilers or dev tools in the final stage.

### 4.3 Import-time side effects and startup failures

Code at module top level runs on import. In a multi-service codebase that causes subtle failures:

- A module that creates an Azure client at import time (`client = CosmosClient(...)` at top level) makes *every test that imports it* try to reach Azure. Create clients in functions, or lazily, and cache them.
- `get_settings()` with `@lru_cache` is lazy; `settings = Settings()` at module level in `common/config.py` would read `.env` at import time and freeze the values before tests could patch the environment.
- **Circular imports**: if `common/models.py` imported `common/config.py` and vice versa, one of them would see a half-initialised module. Keep `common` modules independent, and keep the dependency direction strictly `services → common`, never the reverse.

Fail fast on *missing required* configuration at service startup, not on the first request. A small check in each service's startup (FastAPI lifespan) prevents a container that "starts healthy" but fails every scan:

```python
def require(settings, *names: str) -> None:
    missing = [n for n in names if not getattr(settings, n)]
    if missing:
        raise RuntimeError(f"missing required settings: {', '.join(n.upper() for n in missing)}")


# in services/orchestrator/main.py (you will build this):
# require(get_settings(), "aoai_endpoint", "cosmos_endpoint", "search_endpoint")
```

This is fail-closed thinking applied to configuration. It is better for a container to refuse to start (Container Apps shows the revision as failed) than to approve PRs with a broken scanner.

### 4.4 Testing against the container's Python version

You develop on 3.14; containers run 3.11. Three cheap safety nets:

1. Ruff with `target-version = "py311"` catches many syntax incompatibilities at lint time.
2. A second venv: `py -3.11 -m venv .venv311; .\.venv311\Scripts\python.exe -m pip install -r requirements-dev.txt; .\.venv311\Scripts\python.exe -m pytest`. (Install 3.11 from python.org if `py --list` does not show it.)
3. Run the tests inside the real image: `docker run --rm -v ${PWD}:/app -w /app python:3.11-slim sh -c "pip install -q -r requirements-dev.txt && python -m pytest"`.

Also watch for **wheel availability**. A brand-new Python (3.14) sometimes lacks prebuilt wheels for packages with C/Rust extensions, so pip tries to compile from source and fails with a compiler error. If that happens locally, the 3.11 venv is the escape hatch.

### 4.5 Configuration as a security surface

- **Secrets never in defaults.** Every secret field in `Settings` defaults to `None`. There is never a "temporary" real key in code.
- **Secrets typed as `SecretStr`.** `repr(settings)` and logs show `**********`. The test `test_settings_from_env` asserts this.
- **`extra="ignore"`**: unknown keys in `.env` or the environment do not crash startup. That is useful because the OS environment contains hundreds of unrelated variables. The cost is that a *typo* (`CHAT_DEPLOYMNET=...`) is silently ignored and the default is used. A startup log line listing the non-secret effective settings helps catch that.
- **Production precedence.** In Container Apps there is no `.env` file. Values come from the app's environment variables, and secrets from `secretref:` to Key Vault-backed secrets. Because OS environment variables win over `.env` in pydantic-settings, a stray `.env` accidentally baked into an image would be *overridden* by the platform's variables. Still, keep `.env` out of images with `.dockerignore`.

### 4.6 Observability starts in the skeleton

`common/logging.py` is part of the skeleton because every service must log in the same shape: one JSON object per line, with `scan_id` from a `ContextVar`, and secrets masked *before* writing:

```python
from common.logging import setup_logging, get_logger, scan_id_var

setup_logging("INFO")
log = get_logger("demo")
token = scan_id_var.set("scan-123")
log.info("calling scanner with api_key=abcd1234zz")
scan_id_var.reset(token)
```

Output (one line, formatted here for reading):

```json
{"ts": "2026-12-14T10:00:00", "level": "INFO", "logger": "demo",
 "msg": "calling scanner with api_key=abcd****", "scan_id": "scan-123"}
```

`ContextVar` is the right tool here (not a global), because FastAPI handles many requests concurrently on one event loop, and each request's `scan_id` must not leak into another's logs. Log Analytics (Phase 12) and App Insights (Phase 13) can then filter every hop of one scan with `scan_id == "scan-123"`.

---

## 5. Level 4 · Applying it in CodeGuardian

Phase 2's checkpoint is: *"`pytest` passes and `Finding` validates a sample JSON."* The skeleton already exists in the repo. This section walks you through reproducing and understanding it, then preparing it for the phases ahead. Do every step yourself, even where the file already exists. Typing it is how you learn it.

### Step 1: Fresh environment from zero

```powershell
cd C:\Users\Administrator\Desktop\Trainings\capstone_demo
Remove-Item -Recurse -Force .venv -ErrorAction SilentlyContinue
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m pip show pydantic pydantic-settings pytest ruff | Select-String "Name|Version"
```

### Step 2: Confirm imports resolve from the root

```powershell
python -c "import common, sys; print(common.__file__); print(common.Finding)"
python -c "from common.config import get_settings; s = get_settings(); print(s.chat_deployment, s.max_files)"
```

Expected: a path ending in `common\__init__.py`, `<class 'common.models.Finding'>`, then `chat 200` (or whatever your `.env` says).

Now run the second command from another folder (`cd common; python -c "..."`) and notice that `.env` is no longer found (values fall back to defaults) and `import common` fails. Come back to the root afterwards. You have just reproduced the most common bug of the project on purpose.

### Step 3: Create your `.env`

```powershell
Copy-Item .env.example .env
```

Fill in the endpoints written by `infra/provision.sh` into `infra/.deploy.env` (endpoints only, no secrets). [`study/00_resources_setup.md`](../00_resources_setup.md) lists where every value comes from. Leave every `*_KEY`, `*_CONNECTION_STRING` and `*_TOKEN` blank, and make sure `az login` is current. Verify that git ignores the file:

```powershell
git check-ignore -v .env          # prints the .gitignore rule that matches
git status --short                # .env must NOT appear
```

### Step 4: Run the checkpoint

```powershell
pytest
python -c "import json; from common.models import Finding; from tests.test_models import SAMPLE; print(Finding.model_validate_json(json.dumps(SAMPLE)).title)"
```

Expected: `20 passed` (the count grows as you add tests) and `SQL injection through string-formatted query`.

### Step 5: Add a package the right way (you will build this)

Every new folder of Python code gets an `__init__.py`. For example, when you start Phase 3:

```powershell
New-Item -ItemType File mcp_servers\repo_mcp\server.py
# mcp_servers\repo_mcp\__init__.py already exists; if you add a subfolder:
New-Item -ItemType Directory mcp_servers\repo_mcp\tools
New-Item -ItemType File mcp_servers\repo_mcp\tools\__init__.py
```

and you run the server as a module from the root:

```powershell
python -m mcp_servers.repo_mcp.server
```

### Step 6: A tiny shared helper, written the project way (you will build this)

The Report Generator (Phase 6) must assign IDs `CG-0001`, `CG-0002`… in a stable order: severity, then path, then line (finding-schema skill). Ordering is needed by more than one service (report agent, evaluation), so it belongs in `common/`. A sketch that exercises this chapter's ideas (type hints, enums, absolute imports, pure functions):

```python
# common/ordering.py   (you will build this)
from __future__ import annotations

from collections.abc import Iterable

from common.models import Finding


def report_order(findings: Iterable[Finding]) -> list[Finding]:
    """Most severe first, then by path and line, so report IDs are stable across runs."""
    return sorted(findings, key=lambda f: (-f.severity.rank, f.file_path, f.start_line, f.end_line))


def assign_ids(findings: Iterable[Finding]) -> list[Finding]:
    ordered = report_order(findings)
    return [f.model_copy(update={"id": f"CG-{i:04d}"}) for i, f in enumerate(ordered, start=1)]
```

`model_copy(update=...)` returns a new object rather than mutating the input, a habit that matters when the same findings list lives in LangGraph state. Add a test in `tests/test_ordering.py` (Skill 3 shows how).

### Step 7: Know your entry points

Write down, in your own notes, how each kind of component will be started. All commands run from the repo root:

| Component | Command |
|---|---|
| Tests | `pytest` |
| Lint / format | `ruff check .` / `ruff format .` |
| An MCP server | `python -m mcp_servers.repo_mcp.server` |
| An agent service | `uvicorn services.scanner_agent.a2a_server:app --port 8201` |
| Orchestrator | `uvicorn services.orchestrator.main:app --port 8000` |
| Evaluation | `python evaluation/evaluate.py` (or `python -m evaluation.evaluate`) |
| Diagram | `python docs/diagram/build_diagram.py` |
| Azure smoke test | `python infra/smoke_test.py` |
| Provisioning | `bash infra/provision.sh` (Git Bash) |

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Who is running my code?

**Goal:** Prove which interpreter and which `site-packages` you are using, with and without the venv.
**Hints:** `sys.executable`, `sys.prefix`, `sys.base_prefix`, `deactivate`.
**You're done when** you can show one output where `sys.prefix != sys.base_prefix` (venv active) and one where they are equal, and you can explain the difference.

<details><summary>Solution sketch</summary>

```powershell
.\.venv\Scripts\Activate.ps1
python -c "import sys; print(sys.executable, sys.prefix != sys.base_prefix)"   # ...\.venv\Scripts\python.exe True
deactivate
python -c "import sys; print(sys.executable, sys.prefix != sys.base_prefix)"   # ...\Python314\python.exe False
```
</details>

### Exercise 2: Break and fix an import

**Goal:** Create `services/scanner_agent/hello.py` containing `from common.models import Severity; print(list(Severity))`. Run it in a way that fails, then in a way that works.
**Hints:** script path vs `-m`; print `sys.path[0]` in both cases.
**You're done when** you can explain *why* `python services\scanner_agent\hello.py` fails and `python -m services.scanner_agent.hello` works. Delete the file afterwards.

<details><summary>Solution sketch</summary>

With a path, `sys.path[0]` is `...\services\scanner_agent`, which has no `common` folder, so you get `ModuleNotFoundError`. With `-m` from the root, `sys.path[0]` is the root (`''` or the cwd), so `common` is found. Running with a path from the root would work only if you set `$env:PYTHONPATH = "."`, a workaround, not the convention.
</details>

### Exercise 3: StrEnum vs (str, Enum)

**Goal:** Show the behavioural difference between the two enum styles in f-strings, `==` and JSON (through Pydantic).
**Hints:** Build a tiny `BaseModel` with a field of each enum type and call `model_dump_json()`.
**You're done when** you have a 10-line script whose output shows: f-string differs, `==` with a string is `True` for both, and JSON is identical for both.

<details><summary>Solution</summary>

```python
from enum import Enum, StrEnum
from pydantic import BaseModel


class A(str, Enum):
    X = "x"


class B(StrEnum):
    X = "x"


class M(BaseModel):
    a: A
    b: B


print(f"{A.X}", f"{B.X}")  # A.X x
print(A.X == "x", B.X == "x")  # True True
print(M(a="x", b="x").model_dump_json())  # {"a":"x","b":"x"}
```
</details>

### Exercise 4: Path normalisation by hand

**Goal:** Write `to_repo_path(p: str) -> str` that converts backslashes to `/`, rejects absolute paths, drive letters and `..`, and returns a clean POSIX path. Compare your result with `Finding._repo_relative` in `common/models.py`.
**Hints:** `PurePosixPath(...).parts`, `.is_absolute()`, a regex for `^[A-Za-z]:`.
**You're done when** `app\\db\\users.py` → `app/db/users.py`, and `/etc/passwd`, `C:/x.py`, `../a.py`, `a/../../b.py` all raise `ValueError`.

<details><summary>Solution</summary>

```python
import re
from pathlib import PurePosixPath


def to_repo_path(p: str) -> str:
    p = p.replace("\\", "/")
    pp = PurePosixPath(p)
    if not p or pp.is_absolute() or re.match(r"^[A-Za-z]:", p) or ".." in pp.parts:
        raise ValueError(f"not repo-relative: {p!r}")
    return str(pp)
```
It is the same logic as the model validator. `str(PurePosixPath("a//b/./c.py"))` also collapses `//` and `.` segments, giving `a/b/c.py`.
</details>

### Exercise 5: Settings precedence experiment

**Goal:** Demonstrate that an OS environment variable overrides `.env`, and that `.env` overrides the default.
**Hints:** Put `CHAT_DEPLOYMENT=from-dotenv` in `.env`; set `$env:CHAT_DEPLOYMENT="from-env"`; construct `Settings()` (not `get_settings()`, which is cached).
**You're done when** you have observed all three values (`chat`, `from-dotenv`, `from-env`) by changing only the environment and the file. Restore your `.env` afterwards.

<details><summary>Solution sketch</summary>

```powershell
python -c "from common.config import Settings; print(Settings(_env_file=None).chat_deployment)"   # chat (default)
# add CHAT_DEPLOYMENT=from-dotenv to .env
python -c "from common.config import Settings; print(Settings().chat_deployment)"                 # from-dotenv
$env:CHAT_DEPLOYMENT = "from-env"
python -c "from common.config import Settings; print(Settings().chat_deployment)"                 # from-env
Remove-Item Env:CHAT_DEPLOYMENT
```
</details>

### Exercise 6: Test on Python 3.11

**Goal:** Run the test suite on Python 3.11 locally, either with a second venv or inside `python:3.11-slim`.
**Hints:** Section 4.4.
**You're done when** `pytest` passes on 3.11 and you have added one line to your notes about how to repeat it.

### Exercise 7 (project-level): `common/ordering.py` plus a startup check

**Goal:** Implement `common/ordering.py` from Step 6, and a `require_settings(settings, *names)` helper (put it in `common/config.py` only if you own that change; otherwise in a new `common/startup.py`) that raises a clear error listing missing settings as upper-case env names.
**You're done when** `report_order` sorts critical → info and then by path and line; `assign_ids` produces `CG-0001…` without mutating inputs; `require_settings(Settings(_env_file=None), "aoai_endpoint")` raises `RuntimeError` mentioning `AOAI_ENDPOINT`; tests for both pass; `ruff check .` is clean.

<details><summary>Solution sketch</summary>

Use the code from Step 6 and Section 4.3. Tests:

```python
from common.models import Finding
from common.ordering import assign_ids
from tests.test_models import SAMPLE


def test_ids_are_stable_and_ordered():
    minor = Finding(**{**SAMPLE, "severity": "minor", "file_path": "a.py"})
    crit = Finding(**SAMPLE)
    out = assign_ids([minor, crit])
    assert [f.id for f in out] == ["CG-0001", "CG-0002"]
    assert out[0].severity == "critical"
    assert minor.id == SAMPLE["id"]  # input not mutated
```
</details>

### Exercise 8 (stretch): Dockerfile build context

**Goal:** Write a throwaway Dockerfile for a "hello" service under `services/scanner_agent/` that imports `common`. Build it once with the service folder as context (watch it fail) and once from the root with `-f`.
**You're done when** you can explain in two sentences why the root build context is required, and you have a `.dockerignore` that excludes `.venv`, `.env`, `.git` and `evaluation/seeded_repo`.

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ModuleNotFoundError: No module named 'common'` | Script run by path, or terminal not in the repo root | `cd` to the root; use `python -m package.module` or `pytest` from the root |
| `ModuleNotFoundError: No module named 'pydantic'` although you installed it | pip installed into a different interpreter, or venv not active | `python -m pip install ...`; check `sys.executable`; activate `.venv` |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | PowerShell execution policy | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| Typing `python` opens the Microsoft Store | Windows "App execution alias" stub | Settings → Apps → Advanced app settings → App execution aliases → turn off python.exe/python3.exe; or use `py` |
| All endpoints are empty strings at runtime | `.env` not found because the cwd is not the root; or the file is named `.env.txt` | Run from the root; in Explorer enable file extensions; `Get-ChildItem -Force .env*` |
| `SyntaxError` only in the container | Used 3.12+ syntax (`type X = ...`, `def f[T]`) | Keep 3.11-compatible code; run tests on 3.11 (Section 4.4) |
| `ImportError: cannot import name 'X' from partially initialized module` | Circular import | Move shared code down into `common/`; never import services from `common` |
| `ImportError: attempted relative import with no known parent package` | `from .x import y` in a file run as a script | Use absolute imports and run with `-m` |
| f-string prints `Severity.CRITICAL` instead of `critical` | `(str, Enum)` on Python 3.11+ | Use `StrEnum`, or `.value` |
| pip tries to compile a package and fails with "Microsoft Visual C++ required" | No wheel for your Python version (common on very new Pythons) | Use a 3.11/3.12 venv; upgrade pip; check the package's supported versions |
| `bash: $'\r': command not found` running `infra/provision.sh` | Windows CRLF line endings in a bash script | Convert to LF (VS Code status bar "CRLF" → "LF"); add `*.sh text eol=lf` to `.gitattributes` (Skill 4) |
| Container: `ModuleNotFoundError: common` | Docker build context was the service folder | Build from the root with `-f services/<svc>/Dockerfile .` |

---

## 8. Self-check quiz

1. What is the difference between `sys.prefix` and `sys.base_prefix`, and what does it tell you?
2. Why should you use `python -m pip` rather than `pip`?
3. You run `python services/orchestrator/main.py` from the repo root and get `No module named 'common'`. Why exactly?
4. What does `tests/__init__.py` have to do with pytest being able to import `common`?
5. What does `__all__` in `common/__init__.py` do?
6. Is `rule_id: str | None` (no default) an optional field in Pydantic?
7. What problem does `from __future__ import annotations` solve in `common/models.py`?
8. Why does the project use `StrEnum` instead of `(str, Enum)`?
9. Why is `Finding.file_path` validated with `PurePosixPath` and not `Path`?
10. Name two reasons to keep `requirements-dev.txt` separate from `requirements.txt`.
11. Which wins in `common/config.py`: an OS environment variable or the same key in `.env`?
12. Why is `get_settings()` wrapped in `@lru_cache`, and what must tests do because of it?
13. Why must services never import from each other?

<details><summary>Answers</summary>

1. `sys.prefix` is the active environment; `sys.base_prefix` is the underlying installation. If they differ, a virtual environment is active.
2. It guarantees pip installs into the interpreter that `python` refers to (the active venv), not some other pip on `PATH`.
3. Running by path puts the *script's directory* (`services/orchestrator/`) first on `sys.path`, not the cwd, and there is no `common` package there.
4. With `tests/__init__.py`, `tests` is a package; pytest's default `prepend` import mode inserts the first ancestor directory without `__init__.py` (the repo root) into `sys.path`.
5. It declares the package's public names (what `from common import *` exports, and what linters treat as intentional re-exports).
6. No. It is required (no default) but may be `None`. It is optional only with `= None`.
7. Annotations become lazily evaluated strings, so `-> Finding` can be used inside the `Finding` class before the class exists, and annotations cost nothing at import.
8. On 3.11+, `str()`/format of a `(str, Enum)` member gives `Severity.CRITICAL`; `StrEnum` gives `critical`. That matters in reports, logs and check-run titles.
9. Finding paths are OS-independent repository-relative strings; `PurePosixPath` always uses `/` and never touches the local disk. That keeps fingerprints identical across Windows and Linux.
10. Production images stay smaller and have less attack surface; dev tools (pytest, ruff, pre-commit) are not needed at runtime and may have their own vulnerabilities.
11. The OS environment variable (init arguments > environment variables > `.env` > defaults).
12. To build settings once per process. Tests that change the environment must construct `Settings(...)` directly or call `get_settings.cache_clear()`.
13. Each service must be independently deployable as its own image; cross-imports couple them and drag code into the wrong image. Shared code belongs in `common/`.
</details>

---

## 9. Interview / design-review questions

**Q1. Why a monorepo with a shared `common` package rather than a separate pip-installable library for the schema?**

<details><summary>Model answer</summary>

For a single team and a small number of services that release together, a monorepo makes a schema change atomic: one commit updates `Finding`, all producers and consumers, and their tests, and CI checks them together. A separate package adds versioning and publishing overhead and creates "service A on schema 1.3, service B on 1.4" skew. The cost of a monorepo is that every image must include `common/` (root build context) and services can redeploy unnecessarily. We mitigate the skew risk anyway by only adding optional fields with defaults (finding-schema rule), so a mixed rollout during deployment stays compatible. If the schema were consumed by other teams, I would publish it as a versioned package.
</details>

**Q2. How do you guarantee that the container runs the same dependency versions you tested?**

<details><summary>Model answer</summary>

Generate a lock file with exact pins for all transitive dependencies (pip-compile or uv), ideally with hashes, install from it in the Dockerfile with `--require-hashes`, pin the base image tag (or digest), and run the test suite inside the built image in CI. Tag images with the git commit SHA (Phase 12) so a running revision maps back to the exact source and lock file. Upgrades go through a PR with tests, never `>=` drift at build time.
</details>

**Q3. A colleague proposes reading `os.environ` directly wherever a value is needed. What is your response?**

<details><summary>Model answer</summary>

Centralise configuration in one typed `Settings` object. You get type conversion and validation at startup (fail fast, not mid-scan), a single list of all keys that matches `.env.example` and Appendix B, `SecretStr` masking in logs and reprs, easy overriding in tests, and documentation by code. Scattered `os.environ` calls hide which keys exist, produce string-typed bugs (`"0"` is truthy), and make secrets easy to log by accident.
</details>

**Q4. What can go wrong at import time in a service, and how do you design against it?**

<details><summary>Model answer</summary>

Network clients created at module level make imports slow, make tests touch real Azure, and crash on missing configuration with confusing tracebacks. Circular imports produce partially initialised modules. Settings read at import freeze values before tests patch them. The design: no I/O at import; create clients lazily in functions or a FastAPI lifespan; cache them; one-directional dependencies (`services → common`); and an explicit startup validation of required configuration that fails the revision rather than the first request.
</details>

**Q5. You develop on Python 3.14 but deploy on 3.11. What is your strategy?**

<details><summary>Model answer</summary>

Treat 3.11 as the contract: `requires-python >=3.11`, Ruff `target-version = "py311"`, and avoid 3.12+ syntax and stdlib APIs. Run the test suite on 3.11, either in CI with a version matrix or locally in the `python:3.11-slim` image, because the image is what ships. Watch for differences such as wheel availability for native extensions and annotation semantics (3.14's deferred annotations). Long term, upgrade the container Python deliberately when all dependencies support it, rather than letting the laptop drive it.
</details>

**Q6. Why are the credential fields optional and blank by default, and what is the production path?**

<details><summary>Model answer</summary>

Keys are a local-development convenience only. The default and production path is Entra ID: `DefaultAzureCredential` uses `az login` locally and the user-assigned managed identity in Container Apps, with RBAC roles granted in Phase 1. There is no secret to leak, rotate or commit. The few true secrets (webhook secret, GitHub App private key) live in Key Vault and reach the app as Container Apps `secretref:` environment variables. Code must treat a blank key (`SecretStr('')`) the same as no key and fall back to Entra ID.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| Interpreter | The program (`python.exe`) that executes Python code |
| Python launcher (`py`) | Windows tool that selects an installed Python version (`py -3.11`) |
| Virtual environment (venv) | An isolated folder with its own interpreter link and `site-packages` |
| `site-packages` | Directory where pip installs third-party packages for an interpreter |
| PyPI | The Python Package Index, the default source for `pip install` |
| Module | A single `.py` file, importable by dotted name |
| Package | A directory of modules; a *regular* package has `__init__.py` |
| Namespace package | A package directory without `__init__.py` (avoid in this project) |
| `sys.path` | Ordered list of directories Python searches on import |
| Absolute import | Import by full dotted path from a top-level package (`common.models`) |
| `-m` flag | Run a module by dotted name; puts the cwd first on `sys.path` |
| `pyproject.toml` | Standard project metadata and tool configuration file |
| Lock file | Exact, fully resolved dependency versions (often with hashes) |
| Monorepo | One repository holding several deployable services plus shared code |
| Type hint | Annotation describing expected types; enforced only by tools like Pydantic |
| `StrEnum` | Enum whose members are `str` and format as their value (3.11+) |
| `pathlib` | Object-oriented filesystem paths (`Path`, `PurePosixPath`) |
| Dataclass | Class with generated `__init__`/`__repr__`/`__eq__`; no validation |
| Environment variable | Key-value setting provided by the OS/process environment |
| `.env` file | Local file of `KEY=value` lines loaded at startup; never committed |
| `DefaultAzureCredential` | Azure SDK credential chain: env, managed identity, Azure CLI, and more |
| Build context | The directory sent to Docker during `docker build` / `az acr build` |

---

## 11. Further reading (official documentation)

- Python tutorial, Modules and Packages: https://docs.python.org/3/tutorial/modules.html
- The import system (reference): https://docs.python.org/3/reference/import.html
- `venv`, creation of virtual environments: https://docs.python.org/3/library/venv.html
- `typing` module: https://docs.python.org/3/library/typing.html
- `enum` (including `StrEnum`): https://docs.python.org/3/library/enum.html
- `pathlib`: https://docs.python.org/3/library/pathlib.html
- `dataclasses`: https://docs.python.org/3/library/dataclasses.html
- Using Python on Windows (launcher, store alias): https://docs.python.org/3/using/windows.html
- Python Packaging User Guide, writing `pyproject.toml`: https://packaging.python.org/en/latest/guides/writing-pyproject-toml/
- pip user guide (requirements files): https://pip.pypa.io/en/stable/user_guide/
- pytest, how pytest imports test modules: https://docs.pytest.org/en/stable/explanation/pythonpath.html
- Azure Identity client library for Python (`DefaultAzureCredential`): https://learn.microsoft.com/python/api/overview/azure/identity-readme
- pydantic-settings: https://docs.pydantic.dev/latest/concepts/pydantic_settings/

---

## 12. Next step

Continue with **[Phase 2 · Skill 2: Pydantic v2](phase2_skill2_pydantic.md)**, where you take `common/models.py` and `common/config.py` apart line by line and learn why one strict, shared schema is the backbone of a multi-agent system.
