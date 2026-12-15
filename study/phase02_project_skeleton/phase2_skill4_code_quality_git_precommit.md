# Phase 2 · Skill 4: Git, Secret Hygiene, Ruff and pre-commit

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 2: `.gitignore`, `.pre-commit-config.yaml`, `[tool.ruff]` in `pyproject.toml`, the first commits of the repository. Every later phase: every change is a branch, a commit and (from Phase 10) a pull request that your own `CodeGuardian AI` check gates. Phase 3: you run Gitleaks and Ruff *as scanners* inside `analysis-mcp`, the same tools you use here on your own code. Phase 10: branch protection on `main`. Phase 12: images tagged with the git commit (`git rev-parse --short HEAD`). Phase 14: the repository link is the first item of the submission checklist. |
| **Prerequisites** | [Skill 1: Python project setup](phase2_skill1_python_project_setup.md) (venv, `pyproject.toml`) and [Skill 3: pytest](phase2_skill3_pytest.md). Git for Windows installed (`git --version`), which also gives you Git Bash. A GitHub account. |
| **Estimated study time** | 7 to 9 hours |
| **You will be able to** | use Git confidently from `init` to pull requests; explain staging, commits, branches, merge vs rebase and remotes; write a correct `.gitignore`; explain why a secret committed once is compromised forever and what to do about it; run and configure Ruff (lint and format) including the security (`S`) rules; install, run and maintain pre-commit hooks including Gitleaks; write Conventional Commit messages; and describe the branch protection you will enable in Phase 10. |

---

## 1. Why this skill exists

CodeGuardian is a tool that tells other people their code has secrets in it, uses `pickle` on untrusted data, and builds SQL with string formatting. Reviewers will look at your repository with exactly that eye. The project document even says the pre-commit hooks exist "so the project follows its own rules". Four separate problems are solved in this chapter:

1. **History.** You will break things. Git lets you see what changed, when and why, and go back. With branches you can try a LangGraph refactor without endangering the working version.
2. **Collaboration and review.** Pull requests are the unit of review, and in this project they are also the unit the **PR gate** acts on. You cannot build or demo a PR gate without understanding PRs.
3. **Consistency.** Ruff enforces a single style and catches real bugs (unused variables, mutable defaults, `except` without `from`) and security smells (`shell=True`, `pickle.loads`, SQL by string formatting) before they reach review.
4. **Secrets.** A webhook secret or an Azure key committed once lives in history forever, in every clone and fork. Gitleaks in a pre-commit hook stops that *before* the commit exists.

The mental model is an **assembly line with quality gates**:

```
 edit files ──► git add (stage) ──► git commit ──────────────► git push ──► Pull Request ──► merge to main
                                       │                                      │
                          pre-commit hooks run HERE                CI + "CodeGuardian AI" check
                          ┌────────────────────────┐              + human review (branch protection)
                          │ whitespace / EOF / YAML │
                          │ large files, private key│
                          │ ruff --fix, ruff-format │
                          │ gitleaks (staged diff)  │
                          └────────────────────────┘
                          any hook fails → no commit is created
```

The cheapest place to catch a problem is on your own machine, seconds after you made it. Each gate further to the right is slower, more public, and more expensive to fix.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 One-time Git setup

```powershell
git --version
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"        # use your GitHub noreply address if you prefer
git config --global init.defaultBranch main
git config --global core.autocrlf true                   # Windows: CRLF in working tree, LF in the repo
git config --global pull.rebase false                    # explicit default for git pull (merge)
git config --list --show-origin                          # see where each setting comes from
```

`core.autocrlf true` is the usual Windows setting: Git stores LF line endings in the repository and converts to CRLF when checking out. Shell scripts are the exception. `infra/provision.sh` must have **LF** endings or bash fails with `$'\r': command not found`. Section 3.7 fixes this permanently with `.gitattributes`.

### 2.2 The three places your changes live

Git has three areas, and nearly every confusion comes from mixing them up:

```
  Working tree              Staging area (index)          Repository (.git)
  (files on disk)   git add  ─────────────────►  git commit  (permanent snapshots)
  you edit here    ───────►  "what the next     ─────────►   commit a1b2c3 ← main
                             commit will be"
        ◄──────── git restore <file> (discard edits)
                  git restore --staged <file> (unstage)
```

- The **working tree** is your files as they are on disk now.
- The **staging area** (also called the index) is a draft of the next commit. You choose exactly what goes in.
- A **commit** is a permanent, checksummed snapshot of the whole project plus a message, an author and a pointer to its parent commit(s). Its id is a SHA-1 hash like `a1b2c3d…`.

### 2.3 Your first commits

The repository already has `.git` (on a branch called `master`, with no commits yet). If you are starting fresh elsewhere, `git init` creates it. Rename the branch to `main`, which GitHub uses by default:

```powershell
cd C:\Users\Administrator\Desktop\Trainings\capstone_demo
git branch -m main          # works even before the first commit
git status
```

`git status` is the command you will run most. It shows the branch, what is staged, what is modified, and what is untracked. **Before your first commit, check what Git sees:**

```powershell
git status --short --untracked-files=all
git check-ignore -v .env .venv\ infra\.deploy.env     # confirms each is ignored, and by which rule
```

`.env`, `.venv/`, `.pytest_cache/` and `.ruff_cache/` must **not** appear in `git status`. If `.env` appears, stop and fix `.gitignore` first.

Stage and commit in small, meaningful steps:

```powershell
git add .gitignore .gitattributes .pre-commit-config.yaml pyproject.toml requirements.txt requirements-dev.txt .env.example
git commit -m "chore: project tooling and configuration"
git add common tests
git commit -m "feat(common): Finding schema, settings and JSON logging"
git add CLAUDE.md PLAN.md SUMMARY.md docs .claude study
git commit -m "docs: plan, rules, architecture diagram and study guides"
git log --oneline --graph
```

Useful inspection commands:

```powershell
git diff                    # working tree vs staging (what you have NOT staged)
git diff --staged           # staging vs last commit (what WILL be committed)
git log --oneline -10       # last 10 commits
git show HEAD               # the last commit, in full
git blame common/models.py  # who last changed each line, and in which commit
```

**Always look at `git diff --staged` before committing.** It is the single habit that most reliably prevents committing secrets, debug prints and unrelated changes.

`git add -p` (patch mode) lets you stage *parts* of a file. It is interactive and runs in a normal terminal, where it is very useful for splitting a messy change into clean commits.

### 2.4 `.gitignore`: what never enters the repository

The project's real `.gitignore`:

```gitignore
# Secrets and local config
.env
.env.*
!.env.example
infra/.deploy.env
*.pem
*.key

# Python
__pycache__/
*.py[cod]
.venv/
.pytest_cache/
.ruff_cache/
*.egg-info/
build/
dist/

# Runtime output
/work/
reports_out/
evaluation/results/*.json

# OS / editor
.DS_Store
Thumbs.db
.vscode/
.idea/
~$*.docx
```

Reading the patterns:

| Pattern | Meaning | Why it is here |
|---|---|---|
| `.env` | a file or folder named `.env` anywhere | your local secrets and endpoints |
| `.env.*` then `!.env.example` | ignore `.env.local`, `.env.prod`…, but **un-ignore** the template | `!` re-includes; order matters (the later rule wins) |
| `infra/.deploy.env` | that exact path | `provision.sh` writes resource names there. They are not secret, but they are environment-specific |
| `*.pem`, `*.key` | any file with these extensions | the GitHub App private key (`GITHUB_PRIVATE_KEY_PATH` points to one) |
| `__pycache__/`, `*.py[cod]` | bytecode | generated; `[cod]` matches `.pyc`, `.pyo`, `.pyd` |
| `.venv/` | the virtual environment | huge, machine-specific (Skill 1) |
| `/work/` | leading `/` anchors to the repo root | `repo-mcp`'s clone sandbox when run locally |
| `evaluation/results/*.json` | run outputs | regenerated by `evaluate.py` |
| `~$*.docx` | Word lock files | the project document open in Word |

Important facts:

- **`.gitignore` only affects untracked files.** If a file was already committed, adding it to `.gitignore` does nothing. You must also untrack it: `git rm --cached .env` (this keeps the file on disk). The secret is *still in history* (Section 2.8).
- A trailing `/` matches directories only; a leading `/` anchors to the directory containing the `.gitignore`; `**` matches any depth.
- `git check-ignore -v <path>` tells you which rule matched. `git status --ignored` lists ignored files.
- Consider adding `.coverage` and `htmlcov/` if you use pytest-cov (Skill 3), and a `.dockerignore` with similar content for Phase 9/12 builds.

### 2.5 Branches

A **branch** is a movable label pointing to a commit. `main` is just a branch. Creating one is instant and costs nothing:

```powershell
git switch -c feature/repo-mcp        # create and switch (older equivalent: git checkout -b)
# ... edit, add, commit ...
git switch main                        # go back
git branch -v                          # list branches with their last commit
git branch -d feature/repo-mcp         # delete after it has been merged
```

`HEAD` is the pointer to "where you are now", usually a branch. When you commit, the current branch moves forward to the new commit.

```
main:            A───B───C
                          \
feature/repo-mcp:          D───E      ← HEAD
```

A good rhythm for this project is **one branch per phase task**: `feat/repo-mcp-path-safety`, `feat/bandit-normaliser`, `fix/webhook-raw-body`, and so on. Keep `main` always passing `pytest`.

### 2.6 Merge vs rebase

When your branch is done, its commits must be combined with `main`. There are two ways.

**Merge** creates a new commit with two parents, preserving exactly what happened:

```powershell
git switch main
git merge feature/repo-mcp
```

```
main:  A───B───C───────M
                \     /
                 D───E
```

If `main` had not moved since you branched, Git just moves the label forward ("fast-forward"), and no merge commit is created.

**Rebase** replays your commits on top of the latest `main`, producing a straight line:

```powershell
git switch feature/repo-mcp
git rebase main
```

```
main:  A───B───C
                \
                 D'───E'     (new commits; same changes, new ids)
```

| | Merge | Rebase |
|---|---|---|
| History | True, possibly branchy | Linear, easier to read |
| Rewrites commits | No | Yes (new ids) |
| Safe on shared branches | Yes | **No**: never rebase commits others have pulled |
| Conflict handling | Once, in the merge commit | Per replayed commit |
| Typical use | Merging PRs into `main` | Updating your *private* feature branch with `main` before opening a PR |

The golden rule: **rebase only what you have not shared.** For this solo capstone, either style works. Many teams use "squash and merge" on GitHub PRs: all commits of the PR become one commit on `main`.

**Conflicts.** If both sides changed the same lines, Git stops and marks the file:

```
<<<<<<< HEAD
    max_files: int = 200
=======
    max_files: int = 300
>>>>>>> feature/limits
```

Edit the file to the correct final content, remove the markers, then `git add <file>` and `git commit` (merge) or `git rebase --continue` (rebase). `git merge --abort` / `git rebase --abort` take you back to before you started. After resolving, run `pytest` again. A conflict resolution that compiles can still be wrong.

### 2.7 Remotes, push, pull and pull requests

A **remote** is another copy of the repository, typically on GitHub. Create an empty **private** repository on GitHub (no README, so histories don't clash). Then:

```powershell
git remote add origin https://github.com/<you>/codeguardian-ai.git
git remote -v
git push -u origin main               # -u sets the upstream so later 'git push' needs no arguments
```

Authentication: Git for Windows includes Git Credential Manager, which opens a browser sign-in the first time. Alternatively install the GitHub CLI (`winget install GitHub.cli`) and run `gh auth login`. Never paste a personal access token into a remote URL (`https://<token>@github.com/...`), because it ends up in `.git/config` and your shell history.

Day-to-day:

```powershell
git fetch                          # download new commits; changes nothing locally
git pull                           # fetch + merge into the current branch
git push                           # upload your branch
git push -u origin feature/repo-mcp
```

A **pull request (PR)** asks to merge one branch into another on GitHub. It shows the diff, runs checks, collects review comments, and records the decision. With the GitHub CLI:

```powershell
gh pr create --base main --head feature/repo-mcp --title "feat(repo-mcp): sandboxed read tools" --body "Adds list/read/search with path-traversal protection. Tests: tests/test_repo_mcp_paths.py"
gh pr view --web
gh pr merge --squash --delete-branch
```

From Phase 10 onward, each PR triggers the GitHub webhook → orchestrator → scan → **`CodeGuardian AI`** check run. You will be your own first customer. For the Phase 10 checkpoint you deliberately open one PR that adds a SQL injection and one that only edits docs.

### 2.8 Why a secret in Git is forever

This is the most important section of the chapter. Suppose you commit `.env` with `AOAI_API_KEY=<a real key>`, notice, and delete it in the next commit. The key is **still there**:

```powershell
git log --all --oneline -- .env                  # the commit that added it is still in history
git show <commit>:.env                            # prints the key
```

Every clone, every fork, every CI cache, and GitHub's own storage hold that commit. Automated scrapers watch public GitHub pushes for credentials and can find them within minutes. Even a *private* repository is not safe: it may become public later, collaborators clone it, and backups exist.

Therefore the rule is:

> **If a secret was ever committed, and especially if it was ever pushed, treat it as compromised. Rotate it first. Clean history second (optional). Never the other way round.**

Rotation commands for the resources in this project. Run them in Git Bash; each one invalidates the old value:

```bash
# Azure OpenAI key (key1 or key2)
az cognitiveservices account keys regenerate -g "$RG" -n "$AOAI" --key-name key1
# Storage account key
az storage account keys renew -g "$RG" -n "$ST" --key key1
# Cosmos DB key
az cosmosdb keys regenerate -g "$RG" -n "$COSMOS" --key-kind primary
# AI Search admin key
az search admin-key renew -g "$RG" --service-name "$SRCH" --key-kind primary
# Webhook secret: generate a new one, update BOTH GitHub (webhook/App settings) and Key Vault
python -c "import secrets; print(secrets.token_hex(32))"
az keyvault secret set --vault-name "$KV" -n webhook-secret --value "<new-value>"
```

For GitHub credentials: revoke the personal access token in GitHub settings, or generate a new private key for the GitHub App and delete the old one. Then check the resource's logs (Azure activity logs, GitHub audit log) for use you don't recognise.

This is also why the project prefers **Entra ID over keys** (Skill 1, Section 3.7, and `common/azure_clients.py`). With managed identity and `az login` there is no long-lived key to leak. The only real secrets are the webhook secret and the GitHub App private key, and they live in Key Vault.

**Cleaning history** (after rotating) is possible with `git filter-repo` (a separate tool; `pip install git-filter-repo`) or the BFG Repo-Cleaner. It rewrites every commit id, requires a force-push, and every existing clone must be re-cloned. GitHub may also keep cached views of old commits; their documentation on removing sensitive data explains the extra steps. For a capstone repository caught early, it is often simpler to rotate, then delete and re-create the repository.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Ruff: one fast tool for linting and formatting

**Ruff** (by Astral, written in Rust) replaces a whole toolbox: flake8 and its plugins, isort, pyupgrade, much of Bandit, and Black (as `ruff format`). It checks the whole project in milliseconds.

```powershell
ruff --version
ruff check .                     # lint
ruff check . --fix               # lint and apply safe automatic fixes
ruff check . --statistics        # count per rule
ruff check common/models.py --output-format concise
ruff format .                    # reformat all files (like Black)
ruff format --check .            # CI mode: fail if anything would be reformatted
ruff format --diff .             # show what would change
ruff rule S608                   # explain a rule
```

**Linting** finds likely problems; **formatting** rewrites layout (quotes, line breaks, indentation) deterministically, so you never discuss style in review. They are separate commands. CLAUDE.md lists both: `ruff check . ; ruff format .`

### 3.2 The project's Ruff configuration, line by line

```toml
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

- **`line-length = 110`** is used by both the `E501` line-too-long rule and the formatter. It is wider than Black's 88, which suits long Azure SDK calls and type hints.
- **`target-version = "py311"`** is the container's Python (Skill 1). `UP` rules only suggest syntax that exists on 3.11, and Ruff can flag syntax newer than the target.
- **`extend-exclude`** adds to Ruff's default excludes (which already include `.venv`, `.git` and so on). `evaluation/seeded_repo` is *meant* to contain SQL injection and hard-coded secrets for evaluation; linting it would produce hundreds of intentional errors. `docs` contains the diagram generator, which is not product code.
- **`select`** chooses rule families:

| Code | Origin | Examples of what it catches |
|---|---|---|
| `E` | pycodestyle errors | `E501` long lines, `E711` comparison to `None` with `==` |
| `F` | Pyflakes | `F401` unused import, `F841` unused variable, `F821` undefined name |
| `I` | isort | import order and grouping (stdlib / third-party / first-party) |
| `B` | flake8-bugbear | `B006` mutable default argument, `B008` function call in default, `B904` `raise` without `from` inside `except` |
| `UP` | pyupgrade | `Optional[X]` → `X \| None`, old `%` formatting, `(str, Enum)` → `StrEnum` (`UP042`) |
| `S` | flake8-bandit | security smells (next section) |

- **`ignore = ["S101"]`**: `S101` flags `assert` because asserts are removed under `python -O`, so they must not be used for runtime checks in production code. The project ignores it globally. That is fine as long as you never use `assert` for validation in services; use `if ...: raise`. Tightening this to ignore `S101` only in `tests/**` is a reasonable improvement.
- **`per-file-ignores`: `"tests/**" = ["S"]`**: tests legitimately contain fake passwords (`"s3cr3t-value"`), SQL strings (`SAMPLE`'s evidence) and `/etc/passwd` paths. Bandit rules would flag all of them.

Ruff's `I` rules need to know which imports are first-party. Ruff detects `common`, `services` and so on from the project layout automatically. If imports get sorted strangely, set `[tool.ruff.lint.isort] known-first-party = ["common", "services", "mcp_servers", "rag"]`.

### 3.3 The `S` (Bandit) rules: following our own advice

`analysis-mcp` will run **Bandit** on scanned repositories in Phase 3. Ruff's `S` rules re-implement most of Bandit's checks, so the project applies the same standard to itself. Here is a deliberately bad file and Ruff's real output with this project's rule selection (Ruff 0.17):

```python
import pickle
import subprocess
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI

app = FastAPI()
PASSWORD = "hunter2"


def get_db():
    return 1


@app.get("/x")
def x(db=Depends(get_db), tags: list = []) -> Optional[str]:
    subprocess.run("ls " + str(db), shell=True)
    q = "SELECT * FROM t WHERE n = '%s'" % tags
    return pickle.loads(q.encode())


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0")
```

```
demo.py:9:12:  S105 Possible hardcoded password assigned to: "PASSWORD"
demo.py:17:10: B008 Do not perform function call `Depends` in parameter defaults; ...
demo.py:17:40: B006 Do not use mutable data structures for parameter defaults
demo.py:17:47: UP045 [*] Use `X | None` for type annotations
demo.py:18:5:  S602 `subprocess` call with `shell=True` identified, security issue
demo.py:19:9:  UP031 Use format specifiers instead of percent format
demo.py:19:9:  S608 Possible SQL injection vector through string-based query construction
demo.py:20:12: S301 `pickle` and modules that wrap it can be unsafe when used to deserialize untrusted data, ...
demo.py:24:27: S104 Possible binding to all interfaces
Found 9 errors.
```

(Rule codes and messages can change between Ruff versions. For example, the `Optional` rewrite was `UP007` in older versions and is `UP045` here. Run `ruff rule <code>` on your installed version.)

The `S` rules that matter most for CodeGuardian:

| Rule | Name | Where you'll meet it in this project |
|---|---|---|
| `S105`/`S106`/`S107` | hard-coded password (string, argument, default) | never write a real secret anywhere; fake values only in tests |
| `S104` | binding to all interfaces (`0.0.0.0`) | services *must* listen on `0.0.0.0` inside containers |
| `S108` | hard-coded temp file (`/tmp/...`) | use `tempfile`/`tmp_path`; `repo-mcp`'s `/work` is configured, not hard-coded |
| `S113` | HTTP request without timeout | every httpx/requests call to MCP/A2A/GitHub needs a timeout (rule 8: budgets) |
| `S301` | pickle | never unpickle anything; checkpoints use the library's serialiser |
| `S324` | insecure hash (md5, sha1) | fingerprints use SHA-256 |
| `S506` | unsafe YAML load | `yaml.safe_load` only |
| `S602`/`S603`/`S607` | subprocess with shell, without shell, partial path | `analysis-mcp` runs Bandit/Semgrep/Gitleaks via subprocess (see below) |
| `S608` | SQL by string construction | the classic seeded vulnerability |
| `S701` | Jinja2 with `autoescape=False` | report templates (Phase 6) must autoescape attacker-controlled evidence |

**Handling legitimate exceptions.** Some `S` findings are expected in this project:

- **`S104` in services.** Containers must bind `0.0.0.0` so the Container Apps ingress can reach them. Prefer setting the host in the Dockerfile `CMD` (`uvicorn ... --host 0.0.0.0`), which Ruff does not scan, over hard-coding it in Python. If it must be in code, read it from settings.
- **`S603`/`S607` in `analysis-mcp`.** Running scanners is the job. Do it safely, then suppress the rule *at that line* with a justification:

```python
import shutil
import subprocess

BANDIT = shutil.which("bandit") or "/usr/local/bin/bandit"


def run_bandit(target: str, timeout: int) -> str:
    # Arguments are a fixed list (no shell); target is a validated path under /work.
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell, validated path
        [BANDIT, "-r", "-f", "json", "-q", target],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.stdout
```

Rules for `noqa`: always name the specific code (`# noqa: S603`, never a bare `# noqa`), always give a reason, and suppress per line rather than per file wherever possible. A reviewer should be able to audit every suppression with `rg "noqa: S"`.

**`B008` and FastAPI.** FastAPI's dependency injection *requires* `Depends(...)` in defaults, which trips `B008`. Tell Ruff these calls are fine instead of sprinkling `noqa` everywhere:

```toml
[tool.ruff.lint.flake8-bugbear]
extend-immutable-calls = ["fastapi.Depends", "fastapi.Query", "fastapi.Header", "fastapi.Body"]
```

(Using `Annotated[Session, Depends(get_db)]` in type hints is the modern FastAPI style and avoids the issue altogether.)

### 3.4 The formatter

`ruff format` is a Black-compatible formatter. Things to know:

- It is **deterministic**: the same input gives the same output on every machine. Disagreements about style disappear.
- It respects `line-length = 110`.
- It does not fix lint errors, and `ruff check --fix` does not format. In pre-commit, the order is `ruff --fix` **then** `ruff-format`, because a lint fix can leave formatting to tidy.
- `# fmt: off` / `# fmt: on` disable formatting for a block (useful for hand-aligned tables of constants). Use them sparingly.
- Run `ruff format .` once on the whole project early. A single "format everything" commit keeps later diffs clean.

### 3.5 The pre-commit framework

**pre-commit** is a tool (installed by `requirements-dev.txt`) that manages Git hooks. A Git *hook* is a script Git runs at certain moments; the `pre-commit` hook runs before a commit is created, and if it fails, the commit is aborted. The pre-commit *framework* lets you declare hooks in YAML, downloads each one into an isolated environment, and runs them only on the files you are committing.

The project's `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v5.0.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
      - id: check-added-large-files
        args: ["--maxkb=1024"]
      - id: detect-private-key
        exclude: ^evaluation/seeded_repo/
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.8.4
    hooks:
      - id: ruff
        args: [--fix]
      - id: ruff-format
  - repo: https://github.com/gitleaks/gitleaks
    rev: v8.21.2
    hooks:
      - id: gitleaks
```

Structure: a list of `repos`. Each has a Git URL, a `rev` (a tag, which pins the hook version for reproducibility), and the `hooks` to use from it, by `id`, with optional `args`, `exclude`/`files` (regular expressions on paths), and so on.

The hooks, one by one:

| Hook | What it does | Why it is here |
|---|---|---|
| `trailing-whitespace` | strips trailing spaces (modifies files) | clean diffs |
| `end-of-file-fixer` | ensures files end with exactly one newline (modifies) | clean diffs, POSIX tools |
| `check-yaml` | parses YAML files | catches broken `docker-compose.yml`, workflow files, this config |
| `check-added-large-files --maxkb=1024` | rejects new files over 1 MB | stops accidental commits of model files, zips, reports, recordings. The project document `.docx` is about 300 KB, under the limit |
| `detect-private-key` | rejects files containing `BEGIN ... PRIVATE KEY` | the GitHub App `.pem` (also gitignored: defence in depth). Excluded for the seeded repo, which may contain a fake key on purpose |
| `ruff` (`--fix`) | lint and auto-fix | the config in `pyproject.toml` |
| `ruff-format` | format | consistent style |
| `gitleaks` | scans the **staged changes** for secrets with ~150+ built-in patterns plus entropy checks | the most important hook here |

Install and use it:

```powershell
pre-commit install                     # writes .git/hooks/pre-commit; once per clone
pre-commit run --all-files             # run every hook on every file (do this now, and after changing the config)
pre-commit run gitleaks --all-files    # one hook
git commit -m "..."                    # hooks now run automatically on staged files
```

The first run downloads and builds each hook environment. The Gitleaks hook is a Go program; pre-commit builds it from source, and recent pre-commit versions can download a Go toolchain automatically. If that step fails on your machine, install the binary (`winget install Gitleaks.Gitleaks`, or download a release) and use the system-binary hook variant that the gitleaks repository offers (check its `.pre-commit-hooks.yaml` for the hook ids at your `rev`).

**What happens when a hook modifies files.** `trailing-whitespace`, `end-of-file-fixer`, `ruff --fix` and `ruff-format` *change* files and then report "Failed". This is normal. The changes are in your working tree but not staged. Review them, `git add` them, and commit again:

```
trim trailing whitespace.................................................Passed
fix end of files.........................................................Failed
- hook id: end-of-file-fixer
- exit code: 1
- files were modified by this hook
Fixing common/ordering.py
ruff.....................................................................Passed
ruff-format..............................................................Passed
Detect hardcoded secrets.................................................Passed
```

**Updating hook versions.** `rev`s are pinned, so hooks never change silently. Update deliberately:

```powershell
pre-commit autoupdate                  # bumps each rev to the latest tag
git diff .pre-commit-config.yaml       # review what changed
pre-commit run --all-files             # re-run on everything
```

Keep the Ruff hook's `rev` close to the `ruff` version in your venv. The project currently pins `v0.8.4` in pre-commit while `requirements-dev.txt` allows `ruff>=0.8`, and the venv in this environment has a much newer Ruff. Different versions can disagree (new rules, renamed codes, formatter changes), so `ruff check .` passes in your terminal while the hook fails, or the reverse. After `pre-commit autoupdate`, pin the same version in `requirements-dev.txt`. Note also that newer `ruff-pre-commit` releases introduce a `ruff-check` hook id, keeping `ruff` as an alias. Check the README of the version you pin.

**Skipping hooks.** `git commit --no-verify` bypasses all hooks, and `SKIP=gitleaks git commit ...` (bash) or `$env:SKIP="gitleaks"` (PowerShell) skips one. Treat both as emergency tools. Never skip Gitleaks; if it flags something that is truly not a secret, allowlist it explicitly (Section 3.6) so the decision is recorded and reviewable.

### 3.6 Gitleaks: configuration and the seeded repository

Gitleaks will correctly flag the **fake** secrets you plant in `evaluation/seeded_repo/` (the project document requires at least 2 hard-coded secrets for evaluation). You need those committed, so the scanner under test has something to find. Give Gitleaks a config at the repo root (you will build this), `.gitleaks.toml`:

```toml
# .gitleaks.toml  (you will build this; check the config format for your gitleaks version)
title = "CodeGuardian gitleaks config"

[extend]
useDefault = true          # keep all built-in rules

[allowlist]
description = "Deliberately vulnerable evaluation repo with FAKE secrets"
paths = [
  '''^evaluation/seeded_repo/''',
]
```

Gitleaks' allowlist syntax has evolved; newer versions add a `[[allowlists]]` array form and keep the older `[allowlist]` table for compatibility. Run `gitleaks version` and check the configuration section of the gitleaks README for your version. For a single false positive in normal code, an inline `# gitleaks:allow` comment on that line is the narrowest exemption.

Rules for the seeded secrets:

- They must be **fake**, never a real (even revoked) credential.
- Prefer generic shapes (`DB_PASSWORD = "Sup3rS3cret!seed"`, `API_KEY = "sk_test_seed_0000..."`) over exact real-provider token formats. GitHub's **push protection** may block pushes containing strings that match real provider patterns, and its secret-scanning alerts would be noise.
- Record each one in `ground_truth.csv` (Phase 5/13) so recall can be measured.

You can also run Gitleaks manually over the whole history (useful once, before making a repository public):

```powershell
gitleaks git -v .            # scan all commits (gitleaks v8.19+ syntax; older: gitleaks detect)
gitleaks dir -v .            # scan files on disk regardless of git
```

### 3.7 `.gitattributes`: line endings done right

Add this file at the repo root (you will build this) to make line endings independent of each developer's `core.autocrlf`:

```gitattributes
* text=auto
*.sh   text eol=lf
*.py   text eol=lf
Dockerfile text eol=lf
*.ps1  text eol=crlf
*.png  binary
*.docx binary
```

After adding it, renormalise once: `git add --renormalize .` and commit. `infra/provision.sh` will then always check out with LF and run correctly in Git Bash and in Linux containers.

### 3.8 Conventional Commits

A commit message is documentation for your future self and for reviewers. The **Conventional Commits** convention gives messages a predictable shape:

```
<type>(<optional scope>): <short summary in imperative mood>

<optional body: what and why, wrapped at ~72 chars>

<optional footer: BREAKING CHANGE: ..., Refs: #12>
```

Types: `feat` (new capability), `fix` (bug fix), `docs`, `test`, `refactor` (no behaviour change), `perf`, `build` (dependencies, Docker), `ci`, `chore` (tooling, housekeeping). A `!` after the type/scope marks a breaking change.

Good examples for this project:

```
feat(repo-mcp): reject path traversal outside /work
fix(webhook): verify HMAC over raw body before JSON parsing
test(gate): add prompt-injection case that must still BLOCK
refactor(common)!: rename Finding.rule to rule_id

BREAKING CHANGE: stored findings need migration; fingerprints unchanged.
build(analysis-mcp): pin semgrep 1.x and bandit 1.x in image
docs: add LangGraph vs MAF comparison to design note
```

Bad examples: `update`, `fix stuff`, `wip`, `final final v2`. The summary says *what the commit does* when applied ("add", "reject", "fix"), not what you did ("added"). Small commits with clear messages make `git log`, `git blame` and your Phase 14 design note dramatically easier.

### 3.9 Branch protection (Phase 10 preview)

Branch protection, or the newer **rulesets**, in the GitHub repository settings enforces rules on `main` that no hook on a laptop can:

- **Require a pull request before merging** (no direct pushes to `main`), optionally with at least one approving review.
- **Require status checks to pass**: select **`CodeGuardian AI`** (the check run your PR gate creates; the `pr-gate-policy` skill says it is a required status check on `main`) and, if you add CI, your test workflow.
- **Require branches to be up to date** before merging, so checks ran against the latest `main`.
- **Block force pushes and deletions** of `main`.
- Optionally **require conversation resolution** and **signed commits**.

Client-side hooks are a convenience: anyone can skip them with `--no-verify`. Server-side protection is the *enforcement*. That is exactly the principle of the project, applied to your own repository: the gate decides, not goodwill. Also turn on GitHub **secret scanning** and **push protection** for the repository (available for public repositories and, depending on your plan, for private ones). They are a server-side second net behind Gitleaks.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Defence in depth for secrets

No single control is enough. Here are the layers in this project, from earliest to latest:

| Layer | Control | Catches |
|---|---|---|
| Design | Entra ID / managed identity instead of keys; Key Vault for the two real secrets | most secrets never exist on disk |
| Editor / habit | `git diff --staged` before every commit | the obvious |
| Ignore rules | `.gitignore` (`.env`, `*.pem`, `infra/.deploy.env`), `.dockerignore` | known secret files |
| Pre-commit | `detect-private-key`, Gitleaks on the staged diff | secrets typed into code or config |
| Lint | Ruff `S105`–`S107` | hard-coded passwords in Python |
| Server | GitHub push protection and secret scanning | anything that got past local hooks (e.g. `--no-verify`) |
| Runtime | `SecretStr`, `mask_secrets` in `common/logging.py`, report masking | leaks into logs and reports |
| Images | no `.env` in images; secrets as `secretref:` env vars; image scanning in Phase 13 | leaks into containers |
| Response | rotation runbook (Section 2.8) | the leak that happens anyway |

In a design review, being able to draw this table is worth more than any single tool.

### 4.2 Failure modes of the hooks themselves

- **Hooks not installed.** A fresh clone has no hooks until `pre-commit install` runs. Put it in the README's setup section and in your own setup notes.
- **Version drift.** Different Ruff versions in the hook and the venv give contradictory results (Section 3.5). Pin both to the same version.
- **Slow hooks get skipped.** If committing takes 30 seconds, people use `--no-verify`. Keep pre-commit fast: linters, formatters and secret scanning only. Run the full test suite in CI, not as a commit hook (optionally as a `pre-push` hook).
- **Allowlists rot.** A broad allowlist (`paths = ['''.*''']`) silently disables the scanner. Keep allowlists narrow, commented and reviewed.
- **Partial staging.** pre-commit stashes unstaged changes and checks only what is staged, which is correct but surprising. A file can pass the hook while its unstaged parts would fail.

### 4.3 Running the same checks in CI

Local hooks can be skipped, so the same checks must run on the server. A minimal GitHub Actions workflow (you will build this in Phase 12/13; check the action versions on their GitHub pages):

```yaml
# .github/workflows/ci.yml   (you will build this)
name: ci
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0          # full history so gitleaks can scan all PR commits
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: python -m pip install -r requirements-dev.txt
      - run: pre-commit run --all-files --show-diff-on-failure
      - run: pytest
```

Note `permissions: contents: read`, which is least privilege for the workflow token, the same principle as CLAUDE.md rule 9. Note also Python **3.11**, the container version, not your laptop's 3.14.

### 4.4 History as an engineering asset

- **Atomic commits**: one logical change per commit, with tests passing at every commit. This makes `git revert <sha>` a safe rollback and `git bisect` effective.
- **`git bisect`** binary-searches history for the commit that introduced a bug: `git bisect start; git bisect bad; git bisect good <old-sha>`, then mark each step until Git names the culprit. Combine it with `git bisect run pytest tests/test_gate_policy.py` to automate it.
- **Tags** mark releases and demo states: `git tag -a v1.0-demo -m "Phase 14 demo"` then `git push --tags`. Phase 12 tags *images* with the commit SHA; tagging the *repository* at the demo lets you reproduce exactly what was shown.
- **Never rewrite `main`'s history** once pushed (no force-push), except for an emergency secret purge, which comes *after* rotation and with everyone informed.

### 4.5 Linting as a security control, and its limits

The `S` rules are a cheap first line, but they are pattern-based. They flag `"SELECT ... %s" % x` but not every SQL injection reached through helper functions, and they produce false positives (`S608` on a logging string that merely contains `SELECT`). This is precisely the gap CodeGuardian fills: static tools produce *evidence*, and an LLM plus validators reason about reachability and mitigation. Expect reviewers to ask why you run Ruff `S` *and* Bandit *and* Semgrep. The answer: different rule sets and depth (Semgrep does taint-style matching), overlapping coverage, and different jobs (Ruff for your own code at commit time, the full analyser suite for scanned repositories inside the isolated container).

---

## 5. Level 4 · Applying it in CodeGuardian

### Step 1: First-commit safety check

```powershell
cd C:\Users\Administrator\Desktop\Trainings\capstone_demo
git branch -m main
git status --short --untracked-files=all
git check-ignore -v .env .venv infra\.deploy.env
```

Read the whole list. Nothing secret, generated or huge should be there. If the project document's Word file (`CodeGuardian_AI_Capstone_Project_Document 1.docx`) is something you are not allowed to publish, add it to `.gitignore` before the first commit, or keep the repository private.

### Step 2: Add `.gitattributes` and `.gitleaks.toml` (you will build these)

Create both files from Sections 3.6 and 3.7. Then:

```powershell
git add --renormalize .
```

### Step 3: Install and run the hooks

```powershell
.\.venv\Scripts\Activate.ps1
pre-commit install
pre-commit run --all-files
```

Fix whatever fails, re-stage, and run again until everything passes. Then align versions:

```powershell
ruff --version
pre-commit autoupdate
git diff .pre-commit-config.yaml
```

Pin `ruff==<same version>` in `requirements-dev.txt` once you've chosen.

### Step 4: Prove the secret gate works (do this once, deliberately)

```powershell
git switch -c test/gitleaks-proof
Set-Content -Path leak_test.py -Value 'GITHUB_TOKEN = "ghp_0123456789abcdefghijklmnopqrstuvwxyz"' -Encoding utf8
git add leak_test.py
git commit -m "test: this commit must be blocked"
```

Expected: the Gitleaks hook **fails** and no commit is created (`git log` shows no new commit). The token above is a made-up string in the GitHub token format. Clean up:

```powershell
git restore --staged leak_test.py
Remove-Item leak_test.py
git switch main
git branch -D test/gitleaks-proof
```

Screenshot the blocked commit; it is a nice artefact for the Phase 13/14 security story.

### Step 5: Make the first commits and push

Use the commit sequence from Section 2.3 with Conventional Commit messages, then create a **private** GitHub repository and push:

```powershell
git remote add origin https://github.com/<you>/codeguardian-ai.git
git push -u origin main
```

### Step 6: Adopt the per-phase branch workflow

For every phase task:

```powershell
git switch main; git pull
git switch -c feat/<phase-task>
# build, then:
pytest; ruff check .; ruff format --check .
git add -p                         # or explicit paths
git diff --staged
git commit -m "feat(scope): ..."
git push -u origin feat/<phase-task>
gh pr create --fill
```

Merge only when tests pass. Tick the PLAN.md checkpoint in the same PR that completes the phase (CLAUDE.md, "Definition of done").

### Step 7: Protect `main` (when you reach Phase 10)

In the repository settings, add a ruleset or branch protection for `main` as in Section 3.9, with **`CodeGuardian AI`** as a required status check. Enable secret scanning and push protection. Then the Phase 10 checkpoint demo (blocked SQLi PR, approved docs PR) shows real enforcement: the *Merge* button is disabled on the blocked PR.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Git in a sandbox

**Goal:** In a scratch folder outside the project, `git init`, make three commits, create a branch, make a conflicting change on both branches, and resolve the conflict with a merge.
**You're done when** `git log --oneline --graph --all` shows a merge commit, and you can explain each of the three areas (working tree, index, repository).

### Exercise 2: `.gitignore` detective work

**Goal:** For each of these paths, predict whether it is ignored by the project's `.gitignore`, then verify with `git check-ignore -v`: `.env`, `.env.local`, `.env.example`, `infra/.deploy.env`, `keys/app.pem`, `services/orchestrator/__pycache__/main.cpython-311.pyc`, `work/clone/a.py`, `mcp_servers/repo_mcp/work/x.py`, `evaluation/results/run1.json`.
**You're done when** all predictions are right, and you can explain why `/work/` does not ignore `mcp_servers/repo_mcp/work/x.py`.

<details><summary>Answer</summary>

Ignored: `.env`, `.env.local`, `infra/.deploy.env`, `keys/app.pem`, the `.pyc`, `work/clone/a.py`, `evaluation/results/run1.json`. Not ignored: `.env.example` (re-included by `!`) and `mcp_servers/repo_mcp/work/x.py`, because the leading `/` anchors `/work/` to the repository root.
</details>

### Exercise 3: Merge vs rebase

**Goal:** In the sandbox, create two feature branches from the same commit. Integrate one with `merge` and the other with `rebase` followed by a fast-forward merge. Compare the graphs.
**You're done when** you can explain why rebased commits have new ids, and why you must not rebase a branch someone else has pulled.

### Exercise 4: Ruff triage

**Goal:** Save the bad `demo.py` from Section 3.3 in a scratch folder and fix it until `ruff check --isolated --select E,F,I,B,UP,S --target-version py311 --line-length 110 demo.py` is clean, **without** any `noqa`, except possibly one justified suppression.
**Hints:** `Annotated[int, Depends(get_db)]`; `tags: list[str] | None = None`; parameterised SQL; `json` instead of `pickle`; bind host from config or the CLI.
**You're done when** Ruff is clean and every change is a real fix, not a silence.

<details><summary>Solution sketch</summary>

```python
import json
import os
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI

app = FastAPI()


def get_db() -> int:
    return 1


@app.get("/x")
def x(db: Annotated[int, Depends(get_db)], tags: list[str] | None = None) -> str | None:
    params = (",".join(tags or []),)
    query = "SELECT * FROM t WHERE n = ?"  # executed later with params, never formatted
    return json.dumps({"query": query, "params": params, "db": db})


if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"))
```
The subprocess call was removed because it was not needed. Where one is needed, use a fixed argv list with no shell and a line-level `# noqa: S603` with a reason.
</details>

### Exercise 5: pre-commit in action

**Goal:** Install the hooks, then commit a Python file with trailing whitespace, unsorted imports and no final newline.
**You're done when** you have seen the hooks modify the file and fail, re-staged the fixed file, and committed successfully on the second attempt. Explain why the first attempt "failed" even though the problems were fixed automatically.

### Exercise 6: Secret incident drill

**Goal:** In the sandbox repository, commit a *fake* `.env` with `AOAI_API_KEY=fake-key-for-drill`, then "remove" it in a second commit. Recover the value from history. Write a 6-line incident runbook for a *real* leak of each of: Azure OpenAI key, webhook secret, GitHub App private key.
**You're done when** you have recovered the fake value with `git show`, and your runbook says to rotate first, names the exact rotation step for each credential (Section 2.8), and includes "check logs for misuse".

### Exercise 7 (project-level): Hygiene baseline for CodeGuardian

**Goal:** In the real repository: add `.gitattributes` and `.gitleaks.toml`; align the Ruff version between pre-commit and `requirements-dev.txt`; add `extend-immutable-calls` for FastAPI; run `pre-commit run --all-files` until green; make the first commits with Conventional Commit messages; push to a private GitHub repository.
**You're done when** `pre-commit run --all-files` and `pytest` both pass on a fresh clone (clone it into a temporary folder and check), `.env` is not in the remote, and `git log --oneline` reads like a changelog.

### Exercise 8 (stretch): CI and branch protection

**Goal:** Add the CI workflow from Section 4.3, open a PR that breaks a test, and confirm that CI fails. Add a branch protection rule requiring the CI check, and confirm the Merge button is blocked.
**You're done when** you have a screenshot of a blocked PR caused by your own CI. (In Phase 10 you will add `CodeGuardian AI` as a second required check.)

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `.env` shows up in `git status` | Not in `.gitignore`, or named `.env.txt` | Fix the ignore rule; show file extensions in Explorer |
| Added a file to `.gitignore`, still tracked | `.gitignore` only affects untracked files | `git rm --cached <file>`; if it is a secret, **rotate** it |
| Pushed a secret | It is in history | Rotate immediately (Section 2.8); then optionally clean history; check logs |
| `bash: $'\r': command not found` | CRLF endings in `.sh` | `.gitattributes` `*.sh text eol=lf`; `git add --renormalize .` |
| `error: failed to push some refs` (rejected) | Remote has commits you don't have | `git pull` (or `git pull --rebase` on a private branch), resolve, push |
| Detached HEAD warning | Checked out a commit or tag directly | `git switch -c <new-branch>` to keep work, or `git switch main` |
| Conflict markers committed | Resolved incompletely | Search for `<<<<<<<`; `check-merge-conflict` hook from pre-commit-hooks prevents it |
| Hooks don't run on commit | `pre-commit install` not run in this clone | Run it; check `.git/hooks/pre-commit` exists |
| Hook "Failed – files were modified" | Fixer hooks changed files | Review, `git add`, commit again (normal behaviour) |
| `ruff check .` passes, hook fails (or vice versa) | Different Ruff versions | Pin the same version in pre-commit `rev` and `requirements-dev.txt` |
| Gitleaks hook fails to install | Building the Go hook failed | Install gitleaks with winget and use the system-binary hook variant; or retry with a newer pre-commit |
| Gitleaks blocks the seeded repo's fake secrets | Working as designed | Narrow path allowlist in `.gitleaks.toml` for `evaluation/seeded_repo/` |
| `B008` on every FastAPI endpoint | `Depends()` in defaults | `extend-immutable-calls`, or `Annotated[..., Depends(...)]` |
| `S104` on `uvicorn.run(host="0.0.0.0")` | Bandit rule on all-interfaces bind | Set host in Dockerfile `CMD` or from config; justify any `noqa` |
| Huge commit rejected by `check-added-large-files` | Committing reports, recordings, binaries | Keep them out of Git (Blob storage, release assets); add to `.gitignore` |
| Push asks for a password repeatedly | No credential helper / token | Git Credential Manager sign-in, or `gh auth login` |

---

## 8. Self-check quiz

1. What are the three areas of Git, and which commands move changes between them?
2. What does `git diff --staged` show, and why should you run it before every commit?
3. You add `.env` to `.gitignore`, but it was committed yesterday. Is it safe now?
4. What does `!.env.example` do, and why must it come after `.env.*`?
5. What is the difference between merge and rebase, and when must you not rebase?
6. A key was pushed to GitHub. What is the first thing you do?
7. Why does the project select Ruff's `S` rules, and why are they disabled for `tests/**`?
8. What does `S608` detect, and why is it relevant to CodeGuardian beyond style?
9. Why must a `noqa` always name a specific code and a reason?
10. Name the hooks in `.pre-commit-config.yaml` that *modify* files.
11. Why is it normal that a commit "fails" after a fixer hook ran?
12. What is the risk of different Ruff versions in pre-commit and the venv?
13. Why are client-side hooks not sufficient on their own, and what enforces the rules server-side?
14. Write a Conventional Commit message for adding HMAC verification to the webhook.

<details><summary>Answers</summary>

1. Working tree → (`git add`) → staging area → (`git commit`) → repository; `git restore --staged` unstages; `git restore` discards working-tree edits.
2. Exactly what the next commit will contain; it catches secrets, debug code and unrelated changes before they enter history.
3. No. It is still in history; untrack it with `git rm --cached .env`, and if it contained secrets, rotate them.
4. It re-includes `.env.example` after `.env.*` ignored it; later rules override earlier ones.
5. Merge joins histories with a merge commit (no rewriting); rebase replays commits onto a new base (new ids, linear history). Never rebase commits others have already pulled.
6. Rotate (revoke and regenerate) the key, then check for misuse; cleaning history comes after.
7. To apply to our own code the security standard we enforce on scanned code ("follow our own advice"); tests intentionally contain fake secrets, SQL strings and traversal paths.
8. SQL built by string formatting, a possible SQL injection, which is the core vulnerability class the product detects and the PR gate must block.
9. So suppressions are narrow and auditable; a bare `noqa` can hide unrelated future problems on that line.
10. `trailing-whitespace`, `end-of-file-fixer`, `ruff --fix`, `ruff-format`.
11. The hook changed files that are not yet staged; you must review and stage them, then commit again.
12. They may disagree on rules, codes or formatting, so local and hook results contradict each other; pin the same version.
13. Anyone can skip them (`--no-verify`) or forget to install them; branch protection/rulesets with required status checks (CI, `CodeGuardian AI`) and GitHub push protection enforce server-side.
14. `fix(webhook): verify X-Hub-Signature-256 over raw body before parsing` (or `feat(webhook): ...` if it is new functionality).
</details>

---

## 9. Interview / design-review questions

**Q1. Walk me through your secret-management strategy for this repository, end to end.**

<details><summary>Model answer</summary>

Avoid secrets by design (Entra ID with `DefaultAzureCredential`: `az login` locally, managed identity in Azure; `common/azure_clients.py` makes that the default path). The two unavoidable secrets, the webhook secret and the GitHub App key, live in Key Vault and reach Container Apps as `secretref:` env vars. Locally, optional keys are only in a gitignored `.env`. Preventive controls: `.gitignore`/`.dockerignore`, `detect-private-key` and Gitleaks pre-commit hooks, Ruff `S105`–`S107`, and GitHub push protection. Runtime controls: `SecretStr`, log masking, report masking. Response: a rotation runbook per credential, rotate first, then history cleanup, then log review. Each layer covers a failure of the previous one.
</details>

**Q2. Why both Ruff `S` rules and Bandit/Semgrep in `analysis-mcp`? Isn't that redundant?**

<details><summary>Model answer</summary>

They serve different subjects and moments. Ruff `S` is a fast, low-friction gate on *our* code at commit time. `analysis-mcp` runs the full toolset on *scanned* repositories in an isolated container, where depth matters more than speed: Semgrep's semantic patterns and taint-like rules, Bandit's full plugin set, pip-audit for dependencies, Gitleaks for secrets. Pattern-based tools all miss context (reachability, mitigation), which is why the LLM validator exists. Overlap is intentional defence in depth; precision is handled by normalisation, deduplication by fingerprint, and validation.
</details>

**Q3. A developer complains the pre-commit hooks slow them down and starts using `--no-verify`. What do you do?**

<details><summary>Model answer</summary>

Measure first (`pre-commit run --all-files --verbose` shows timings). Keep commit-time hooks to fast checks: format, lint, secret scan on the staged diff. Move tests to CI or a `pre-push` hook. Make sure environments are cached and versions pinned so hooks don't rebuild. Then rely on server-side enforcement: CI runs the same `pre-commit run --all-files` and branch protection requires it, so skipping locally only delays the failure. Secret scanning should never be skipped; offer narrow allowlists for real false positives instead.
</details>

**Q4. Merge commits, squash merges or rebase merges for `main`, and why?**

<details><summary>Model answer</summary>

For this project, squash merges of PRs: each PR becomes one atomic, revertable commit on `main` with a Conventional Commit title, so history reads as a changelog and maps one-to-one with gate decisions. Contributors can rebase their *private* branches to stay current. Merge commits preserve detailed history, which is useful for large, long-lived branches but noisier. The non-negotiables: no force-push to `main`, required checks, PRs only.
</details>

**Q5. How would you make sure this project's own PRs go through the CodeGuardian gate, and what could go wrong?**

<details><summary>Model answer</summary>

Install the GitHub App on the repository, point its webhook to the orchestrator, and require the `CodeGuardian AI` status check (plus CI) on `main` via branch protection or rulesets. Risks: a deadlock when the gate itself is broken (fail closed blocks everything), so keep an audited override path and admin bypass with logging; the seeded repo's deliberate vulnerabilities would be flagged in PRs that touch it, so exclude `evaluation/seeded_repo/` from PR-mode scans or treat it specially; and the check name must match exactly, or the required check never reports and PRs hang.
</details>

**Q6. Someone committed a real webhook secret three weeks ago in a private repository. Walk through the response.**

<details><summary>Model answer</summary>

Generate a new secret; update it in Key Vault and in the GitHub webhook/App configuration at the same time (otherwise webhooks fail with 401, which fails closed, so this is noisy but safe); restart or roll the orchestrator revision so it picks up the new secretref value. Review webhook delivery logs and orchestrator logs for forged requests since the commit date (a forged webhook could trigger scans, but cannot approve without passing the gate). Then decide whether to rewrite history (filter-repo, force-push, re-clone) given the repository's audience, and add the detection that failed: was Gitleaks installed? Was the hook skipped? Add CI scanning so it cannot recur silently.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| Repository | A project tracked by Git, including its full history (`.git`) |
| Working tree | The files on disk you edit |
| Staging area (index) | The draft of the next commit |
| Commit | An immutable snapshot with message, author and parent(s), identified by a hash |
| Branch | A movable pointer to a commit |
| `HEAD` | Pointer to the currently checked-out branch or commit |
| Merge | Combining histories, possibly with a merge commit |
| Fast-forward | Merge that only moves a branch pointer forward |
| Rebase | Replaying commits on a new base, creating new commits |
| Conflict | Overlapping changes that Git cannot combine automatically |
| Remote / `origin` | Another copy of the repository, usually on GitHub |
| Pull request (PR) | A request to merge a branch, with diff, checks and review |
| `.gitignore` | Patterns of untracked files Git should ignore |
| `.gitattributes` | Per-path settings such as line endings and binary handling |
| Secret rotation | Replacing a credential and invalidating the old one |
| Gitleaks | Secret scanner for Git history, staged changes or directories |
| Push protection | GitHub feature blocking pushes that contain detected secrets |
| Ruff | Fast Python linter and formatter |
| Lint rule | A check for a likely bug, smell or style issue (e.g. `S608`) |
| `noqa` | Inline comment suppressing specific lint rules on one line |
| Formatter | Tool that rewrites code layout deterministically |
| Git hook | Script Git runs at events such as pre-commit |
| pre-commit | Framework managing versioned, isolated Git hooks |
| `rev` | Pinned version (tag) of a pre-commit hook repository |
| Conventional Commits | Commit message convention `type(scope): summary` |
| Branch protection / rulesets | GitHub rules enforcing PRs, required checks and no force-push |
| Required status check | A check that must succeed before a PR can merge |

---

## 11. Further reading (official documentation)

- Pro Git book (free, official): https://git-scm.com/book/en/v2
- Git reference documentation: https://git-scm.com/docs
- `gitignore` documentation: https://git-scm.com/docs/gitignore
- `gitattributes` documentation: https://git-scm.com/docs/gitattributes
- GitHub Docs, about pull requests: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/about-pull-requests
- GitHub Docs, about protected branches: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches
- GitHub Docs, about rulesets: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets
- GitHub Docs, removing sensitive data from a repository: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository
- GitHub Docs, secret scanning and push protection: https://docs.github.com/en/code-security/secret-scanning
- GitHub CLI manual: https://cli.github.com/manual/
- Ruff documentation: https://docs.astral.sh/ruff/
- Ruff rules list: https://docs.astral.sh/ruff/rules/
- Ruff configuration: https://docs.astral.sh/ruff/configuration/
- pre-commit: https://pre-commit.com/
- pre-commit-hooks (the hook catalogue): https://github.com/pre-commit/pre-commit-hooks
- ruff-pre-commit: https://github.com/astral-sh/ruff-pre-commit
- Gitleaks: https://github.com/gitleaks/gitleaks
- Bandit documentation: https://bandit.readthedocs.io/en/latest/
- Conventional Commits specification: https://www.conventionalcommits.org/en/v1.0.0/
- Azure CLI reference (key regeneration commands): https://learn.microsoft.com/cli/azure/reference-index

---

## 12. Next step

Phase 2 is complete when `pytest` passes, `pre-commit run --all-files` is green, and your first commits are pushed. Tick the Phase 2 checkpoint in PLAN.md, then continue with **[Phase 3 · Skill 1: Model Context Protocol](../phase03_mcp_servers/phase3_skill1_model_context_protocol.md)**.
