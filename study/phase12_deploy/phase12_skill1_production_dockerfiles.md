# Phase 12 · Skill 1: Production Dockerfiles

| | |
|---|---|
| **Used in CodeGuardian** | Phase 12 (and the local Docker Compose run from Phase 9): one Dockerfile per service in `services/orchestrator/`, `services/scanner_agent/`, `services/validator_agent/`, `services/report_agent/`, `services/report_validator_agent/`, `services/pr_gate_agent/`, and per MCP server in `mcp_servers/repo_mcp/`, `mcp_servers/analysis_mcp/` (bundles semgrep, bandit, pip-audit, ruff and gitleaks), `mcp_servers/github_mcp/`. A root `.dockerignore`. Pinned lock files `services/<svc>/requirements.txt` generated from `requirements.in`. |
| **Prerequisites** | [Phase 9 · Skill 1 · Docker and Docker Compose](../phase09_a2a_services/phase9_skill1_docker_and_compose.md), [Phase 3 · Skill 2 · Static analysis tools](../phase03_mcp_servers/phase3_skill2_static_analysis_tools.md), [Phase 2 · Skill 1 · Python project setup](../phase02_project_skeleton/phase2_skill1_python_project_setup.md), [Phase 2 · Skill 4 · Code quality, Git and pre-commit](../phase02_project_skeleton/phase2_skill4_code_quality_git_precommit.md) |
| **Estimated study time** | 6 to 8 hours |

**Learning objectives.** By the end of this chapter you can:

1. Choose a base image (slim, alpine, distroless) for a Python service and justify the choice.
2. Write multi-stage Dockerfiles whose layer order maximises cache hits.
3. Pin every dependency, including transitive ones, with hashes (`pip-tools` or `uv`), and pin the base image by digest.
4. Run as a non-root user with a read-only root filesystem and writable temporary mounts only where needed.
5. Handle PID 1 and signals correctly, so containers stop gracefully and reap child processes.
6. Write a `HEALTHCHECK`, and know when the platform ignores it.
7. Keep secrets out of images, and demonstrate how they leak through `ARG`, `ENV`, copied files and image history.
8. Build the `analysis-mcp` image with semgrep, bandit, pip-audit, ruff and a checksum-verified gitleaks binary.
9. Scan images with Trivy (and understand Defender for Containers), and produce an SBOM.

---

## 1. Why this skill exists

In Phase 9 you wrote Dockerfiles that worked on your laptop. "Works" is the lowest bar. A production image is something you will run with a managed identity that can read Key Vault secrets, call Azure OpenAI and write to Cosmos DB, on the public internet (the orchestrator), processing **untrusted code** (every scanned repository). If the image is bloated, runs as root, has unpinned dependencies or contains a stray `.env`, every one of those becomes an incident waiting to happen.

Think of an image as a **sealed lunchbox** you hand to the cloud. The cloud will open it hundreds of times, on machines you never see, possibly months from now. You want:

- **only the food that's needed** (small image, small attack surface, fast pulls and cold starts);
- **exactly the same food every time** (pinned versions and hashes: reproducible builds);
- **no house keys taped inside the lid** (no secrets in any layer);
- **a lid the eater cannot replace** (non-root, read-only code);
- **a label that says what's inside** (SBOM, scan results).

```
   source + lock files                build stages                             final image (what ships)
 ┌──────────────────────┐   ┌───────────────────────────────┐        ┌──────────────────────────────────┐
 │ requirements.txt     │──▶│ builder: python:3.11-slim     │        │ runtime: python:3.11-slim@sha256  │
 │  (pinned + hashes)   │   │  pip install --require-hashes │──venv─▶│  /opt/venv  (deps only)           │
 │ common/, services/x/ │   │  into /opt/venv               │        │  /app (code, root-owned, r/o)     │
 │ .dockerignore        │   └───────────────────────────────┘        │  USER 10001, EXPOSE 8000          │
 └──────────────────────┘                                            │  HEALTHCHECK /health, exec CMD    │
                                                                     └──────────────────────────────────┘
```

The capstone's own rule list says it in one line: *"python:3.11-slim, pinned requirements, non-root appuser, port 8000, HEALTHCHECK"* (CLAUDE.md conventions) and *"No secrets in code, images, logs or commits"* (Rule 5). This chapter turns those words into habits.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Images, layers and the build cache, from first principles

A Docker **image** is an ordered stack of read-only **layers** plus metadata (environment variables, user, entrypoint, exposed ports). Each filesystem-changing instruction (`RUN`, `COPY`, `ADD`) creates a new layer containing *only the differences* from the layer below. A **container** is an image plus a thin writable layer on top.

The **build cache** works instruction by instruction from the top. For each instruction, Docker asks: "have I built this exact instruction, on top of this exact parent layer, with these exact input files before?" If yes, it reuses the layer. The first instruction whose inputs changed is rebuilt, **and so is everything after it**.

Try it. Create a scratch folder with `app.py`:

```python
# app.py
print("hello from the container")
```

and a deliberately badly ordered Dockerfile:

```dockerfile
# Dockerfile.bad
FROM python:3.11-slim
WORKDIR /app
COPY . .
RUN pip install requests==2.32.3
CMD ["python", "app.py"]
```

```powershell
docker build -f Dockerfile.bad -t demo:bad .
# edit app.py (change the message), then build again:
docker build -f Dockerfile.bad -t demo:bad .
```

On the second build you will see the `pip install` step run again, because `COPY . .` changed (you edited `app.py`) and everything after it is invalidated. Now the good order:

```dockerfile
# Dockerfile.good
FROM python:3.11-slim
WORKDIR /app
RUN pip install requests==2.32.3      # dependencies first (changes rarely)
COPY app.py .                         # code last (changes often)
CMD ["python", "app.py"]
```

Edit `app.py` and rebuild: the output shows `CACHED` for the `pip install` step. **Rule: order instructions from least to most frequently changing.** In real services, "dependencies" means copying the lock file and installing it before copying the source.

### 2.2 Choosing a base image

| Base | Size (approx., compressed) | libc | Pros | Cons | Verdict for CodeGuardian |
|---|---|---|---|---|---|
| `python:3.11` (full Debian) | ~350 MB+ | glibc | Has compilers and many libs | Large, many CVEs to patch | No |
| `python:3.11-slim` (Debian slim) | ~45–50 MB | glibc | Small, wheels "just work", `apt` available | Still a shell and package manager | **Yes (project standard)** |
| `python:3.11-alpine` | ~20 MB | **musl** | Smallest | Many wheels are built for glibc (manylinux), so packages compile from source or fail; subtle musl differences; semgrep is not a good fit | No |
| Distroless (`gcr.io/distroless/python3-debian12`) | small | glibc | No shell, no package manager: tiny attack surface | Python version tied to Debian's, debugging is harder, you can't `apt install` tools | Possible for pure-Python services later; not for analysis-mcp |

The project standard is `python:3.11-slim`, and it is a sound default: the wheels for `pydantic-core`, `uvicorn`'s `uvloop`, `cryptography` and semgrep are published for glibc (`manylinux`), so `pip install` downloads binaries instead of compiling.

Prefer an explicit Debian release tag (for example `python:3.11-slim-bookworm`) so the OS does not change underneath you when Docker Hub moves `slim` to a newer Debian. For full reproducibility, pin the **digest** (section 3.2).

### 2.3 Multi-stage builds

A **multi-stage build** uses several `FROM` lines. Earlier stages can contain build tools; the final stage copies only the results. Nothing from earlier stages ends up in the final image unless you `COPY --from=` it.

```dockerfile
FROM python:3.11-slim AS builder
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM python:3.11-slim AS runtime
COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY app.py /app/app.py
CMD ["python", "/app/app.py"]
```

Why a **virtual environment** in a container? It gives you a single directory (`/opt/venv`) containing exactly your dependencies, which you can copy between stages cleanly, and it keeps your packages separate from the system Python's packages. If a package needs a compiler (`gcc`), install it only in the builder stage.

### 2.4 Non-root user

By default a container runs as **root** (UID 0). Container isolation is good but not perfect, and many container escapes and file-tampering attacks start with "the process was root". Create a dedicated user with a fixed numeric UID and switch to it:

```dockerfile
RUN groupadd --system --gid 10001 appuser \
 && useradd --system --uid 10001 --gid appuser --no-create-home --shell /usr/sbin/nologin appuser
USER 10001:10001
```

Two details matter:

- Use a **numeric** `USER`. Some platforms verify "runs as non-root" by checking that the user is numeric and not 0.
- **Do not `chown` your code to the app user.** The illustrative Dockerfile in the capstone document does `chown -R appuser /app`. That lets a compromised process modify its own code. Leave `/app` owned by root (readable by everyone) and give the app user write access only to specific directories it needs (for example `/work` for repo-mcp clones).

Check it:

```powershell
docker run --rm demo:good id
# uid=10001(appuser) gid=10001(appuser) groups=10001(appuser)
```

### 2.5 The `.dockerignore` file

When you build, Docker sends the **build context** (the folder you name, usually `.`) to the builder. `.dockerignore` excludes files from it. This matters for three reasons: speed (no 500 MB `.venv` upload), cache stability (changing a test file should not invalidate the service image) and **security** (no `.env`, keys or Git history in the image).

CodeGuardian builds from the **repository root** (section 5.1 explains why), so the file lives at the root:

```gitignore
# .dockerignore  (repo root)
**/__pycache__/
**/*.pyc
.venv/
.venv-*/
.git/
.github/
.pytest_cache/
.ruff_cache/
.mypy_cache/

# secrets and local state: never in an image
.env
.env.*
!.env.example
**/*.pem
**/*.key
infra/.deploy.env
.checkpoints/

# not needed at runtime
tests/
docs/
study/
evaluation/          # includes seeded_repo: deliberately vulnerable code and FAKE secrets
*.docx
*.md
!README.md
```

`evaluation/seeded_repo/` deserves a special mention: it contains deliberately vulnerable code and fake secrets for the evaluation. If it slipped into an image, your own image scanner and gitleaks would flag the image, and you would ship attack examples to production. It is scanned **at runtime** by cloning a test repository, never baked in.

### 2.6 `HEALTHCHECK`

A `HEALTHCHECK` tells Docker how to test whether the container is healthy. `docker ps` then shows `(healthy)` or `(unhealthy)`, and Docker Compose can wait for health before starting dependants (`depends_on: condition: service_healthy`).

`python:3.11-slim` has no `curl`, and installing it just for a health check adds attack surface. Use Python itself:

```dockerfile
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
```

**Important:** Azure Container Apps **does not use** the Dockerfile `HEALTHCHECK`. It uses its own *liveness*, *readiness* and *startup* probes, configured on the app (Phase 12, Skill 3). Keep the `HEALTHCHECK` for Docker Compose and local debugging, and configure ACA probes to hit the same `/health` endpoint.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Pinning Python dependencies with hashes

`requirements.txt` in the repo root says `pydantic>=2.9`. That is fine for development but not for images: two builds a week apart can pull different versions, and a compromised release on PyPI would flow straight into production.

The production approach has two files per service:

- `requirements.in`: the **direct** dependencies you choose, with loose ranges (`fastapi>=0.115`).
- `requirements.txt`: the **lock file**: every direct and transitive package, pinned with `==`, with `--hash=sha256:...` lines. Generated, never hand-edited.

With **pip-tools**:

```powershell
pip install pip-tools
pip-compile --generate-hashes --strip-extras `
  --output-file services/orchestrator/requirements.txt services/orchestrator/requirements.in
```

With **uv** (a fast alternative from Astral, the makers of Ruff):

```powershell
uv pip compile --generate-hashes services/orchestrator/requirements.in -o services/orchestrator/requirements.txt
```

Then install in the image with:

```dockerfile
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
```

`--require-hashes` makes pip refuse any package whose file hash does not match, and refuse any package that is not pinned. A tampered or substituted wheel fails the build.

**Platform trap.** You develop on Windows with Python 3.14. The image is Linux with Python 3.11. A lock compiled on Windows can contain Windows-only packages (for example `colorama` via environment markers) or miss Linux-only ones, and hashes only cover the files pip saw. Compile the lock **inside the target platform**:

```powershell
docker run --rm -v "${PWD}:/src" -w /src python:3.11-slim-bookworm sh -c `
  "pip install -q pip-tools && pip-compile --generate-hashes --strip-extras -o services/orchestrator/requirements.txt services/orchestrator/requirements.in"
```

Commit both files. Renovate or Dependabot can open PRs to bump the lock regularly, so pinning does not mean "never patch".

**Shared code.** `common/` is not a PyPI package; it is copied into each image as source (section 5.2). Its dependencies (`pydantic`, `pydantic-settings`) must be listed in each service's `requirements.in`.

### 3.2 Pinning the base image by digest

Tags move: `python:3.11-slim-bookworm` is rebuilt when Debian or Python publishes patches. A **digest** is the content hash of one exact image and never changes.

```powershell
docker buildx imagetools inspect python:3.11-slim-bookworm
# Name:      docker.io/library/python:3.11-slim-bookworm
# MediaType: application/vnd.oci.image.index.v1+json
# Digest:    sha256:<64 hex chars>
```

```dockerfile
ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:<digest-from-above>
FROM ${PYTHON_IMAGE} AS builder
```

The trade-off: a pinned digest never receives security patches until you update it. Pin, **and** schedule updates (Dependabot's Docker ecosystem can bump digests), **and** scan images (section 4.4) so you know when an update is needed.

### 3.3 PID 1 and signal handling

The first process in a container is **PID 1**, and Linux treats PID 1 specially:

- it receives `SIGTERM` when the platform stops the container (Docker `docker stop`, ACA when scaling in or deploying a new revision), followed by `SIGKILL` after a grace period;
- the kernel does **not** apply default signal handlers to PID 1, so a process that does not explicitly handle `SIGTERM` ignores it and gets killed hard after the timeout;
- PID 1 must **reap zombie** child processes; most applications do not.

Two consequences for Dockerfiles:

1. **Use the exec form** of `CMD`/`ENTRYPOINT` (JSON array). The shell form `CMD uvicorn main:app` runs `/bin/sh -c "uvicorn ..."`, so the shell is PID 1 and does not forward `SIGTERM` to uvicorn. With the exec form, uvicorn is PID 1 and shuts down gracefully (finishes in-flight requests, runs FastAPI shutdown handlers).
2. **Use an init process** when the service spawns children. `analysis-mcp` runs semgrep, bandit, pip-audit, ruff and gitleaks as subprocesses. If one hangs or orphans a grandchild, zombies accumulate. `tini` is a tiny init that forwards signals and reaps zombies:

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends tini && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "uvicorn", "mcp_servers.analysis_mcp.server:app", "--host", "0.0.0.0", "--port", "8000"]
```

Locally `docker run --init` does the same thing, but Azure Container Apps has no `--init` flag, so put tini in the image.

See it yourself:

```powershell
docker run -d --name t1 demo:good sh -c "sleep 300"        # shell form: sh is PID 1
Measure-Command { docker stop t1 }                          # ~10 s: SIGTERM ignored, then SIGKILL
docker run -d --name t2 --init demo:good sleep 300          # tini forwards SIGTERM
Measure-Command { docker stop t2 }                          # well under 1 s
docker rm t1 t2
```

### 3.4 Python-specific environment settings

```dockerfile
ENV PYTHONDONTWRITEBYTECODE=1 \   # don't write .pyc files at runtime (read-only FS, cleaner)
    PYTHONUNBUFFERED=1 \          # flush stdout/stderr immediately so logs appear in ACA/Log Analytics
    PIP_NO_CACHE_DIR=1 \          # no pip cache in layers
    PIP_DISABLE_PIP_VERSION_CHECK=1
```

`PYTHONUNBUFFERED=1` is the one people forget. Without it, `common/logging.py`'s JSON lines can sit in a buffer, and `az containerapp logs show` looks empty while the app is busy.

### 3.5 Read-only root filesystem

A read-only root filesystem means even a compromised process cannot write to the image's files: no dropped binaries, no modified code, no persistence. Test locally:

```powershell
docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m -p 8000:8000 codeguardian/orchestrator:dev
```

Things that commonly break with `--read-only`, and fixes:

| Breaks | Why | Fix |
|---|---|---|
| Python writes `.pyc` | bytecode cache | `PYTHONDONTWRITEBYTECODE=1` (or precompile at build time) |
| Tools write to `$HOME` | semgrep, pip-audit caches | `ENV HOME=/tmp` (with `/tmp` as tmpfs) or tool-specific cache env vars |
| repo-mcp clones repos | needs a writable workspace | mount a writable volume at `/work` |
| `tempfile` | needs `/tmp` | tmpfs at `/tmp` |

On Azure Container Apps there is no direct equivalent of `--read-only` exposed today (check the current docs). You still get most of the benefit by keeping code **root-owned** and running as **UID 10001** (the process cannot modify `/app`), and by mounting **EmptyDir** volumes for the few writable paths. Keep the `--read-only` run in your local Compose file to prove the image tolerates it.

### 3.6 Image size: measure, then cut

```powershell
docker images codeguardian/*
docker history codeguardian/orchestrator:dev          # size per layer
```

For deeper analysis, the open-source `dive` tool shows wasted space per layer. Typical savings, in order of impact: multi-stage builds (no compilers in the final image), `--no-cache-dir`, `.dockerignore`, `apt-get install --no-install-recommends` plus `rm -rf /var/lib/apt/lists/*` **in the same `RUN`** (a later `RUN rm` does not shrink earlier layers), and not installing dev dependencies (pytest, ruff) into service images.

Smaller images pull faster, which directly shortens **cold starts** when Container Apps scales from zero.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 How secrets leak into images

Rule 5 says no secrets in images. Here is exactly how people break that rule without noticing. Run this demo with a **fake** value:

```dockerfile
# Dockerfile.leak  (DEMO ONLY, fake values)
FROM python:3.11-slim
ARG GITHUB_TOKEN
RUN echo "machine github.com password $GITHUB_TOKEN" > /root/.netrc && rm /root/.netrc
ENV WEBHOOK_SECRET=not-a-real-secret
COPY .env.demo /app/.env
RUN rm /app/.env
```

```powershell
"AOAI_API_KEY=fake-demo-key-123" | Out-File -Encoding ascii .env.demo
docker build -f Dockerfile.leak --build-arg GITHUB_TOKEN=ghp_FAKEFAKEFAKE -t leak:demo .
docker history --no-trunc leak:demo | Select-String FAKE        # build arg visible in RUN metadata
docker inspect leak:demo --format "{{json .Config.Env}}"        # ENV baked into config
docker save leak:demo -o leak.tar                               # the COPY layer still has .env
```

Findings:

- **`ARG` values used in `RUN`** are recorded in the image history metadata.
- **`ENV`** values are stored in the image config and visible to anyone who can pull the image.
- **`COPY` then `RUN rm`** does not remove anything: the file lives in the earlier layer forever. `docker save` and unpacking the tar shows it.

Delete the demo files afterwards. The rules that follow:

- Never pass secrets as `ARG` or set them with `ENV` in a Dockerfile.
- Never `COPY . .` without a `.dockerignore` that excludes `.env`, keys and `.pem` files.
- If a build genuinely needs a secret (a private package index), use a **BuildKit secret mount**, which is available only during that `RUN` and is not stored in any layer:

```dockerfile
# syntax=docker/dockerfile:1
RUN --mount=type=secret,id=pipconf,target=/etc/pip.conf pip install --require-hashes -r requirements.txt
```

```powershell
docker build --secret id=pipconf,src=$HOME\pip.conf -t svc:dev .
```

CodeGuardian needs no build-time secrets at all (public PyPI). Runtime secrets (`WEBHOOK_SECRET`, the GitHub App private key) come from **Key Vault through Container Apps secret references** and managed identity (Phase 12, Skill 3). Azure credentials come from **managed identity**, so there is nothing to inject.

### 4.2 Supply-chain hygiene beyond pinning

- **Verify downloaded binaries** with a checksum you obtained from the publisher (section 5.4 does this for gitleaks). `curl | sh` installers are not acceptable in production images.
- **Pin tool rule sets.** semgrep's `--config p/python` downloads rules from the Semgrep registry at **scan time**: network egress from the analysis container, and results that change when the registry changes. Vendor the rules you use into the image (`mcp_servers/analysis_mcp/rules/`) and run semgrep with `--config /opt/semgrep-rules --metrics off`. That makes scans reproducible, and evaluation numbers (Phase 13) comparable over time.
- **Know which tools need the network.** `pip-audit` queries a vulnerability database (PyPI's JSON API or OSV) at scan time. That is expected egress; document it. Gitleaks, bandit, ruff and semgrep with vendored rules need none.
- **Never execute scanned code** (Rule 4). Watch out for `pip-audit -r requirements.txt` on a scanned repository: by default it **resolves dependencies by installing them into a temporary virtual environment**, which can run the build scripts (`setup.py`) of packages named by an attacker. For scanned repositories, run it in a no-install mode (`--no-deps` with pinned requirements, plus `--disable-pip` in recent versions; check `pip-audit --help` for your version), and treat an unpinned file as "cannot audit, report as info" rather than resolving it.

### 4.3 SBOMs

A **Software Bill of Materials** lists every component in an image (OS packages and Python packages with versions). It answers the question "are we affected?" in minutes when the next big CVE lands.

```powershell
# With Trivy, from an image (CycloneDX JSON)
trivy image --format cyclonedx --output sbom-orchestrator.cdx.json codeguardian/orchestrator:dev

# With Docker BuildKit at build time (stored as an attestation when you push)
docker buildx build --sbom=true --provenance=mode=max -t <registry>/orchestrator:<tag> --push .
```

Cloud builds with `az acr build` (Skill 2) do not produce BuildKit attestations in the same way, so in CodeGuardian generate the SBOM with Trivy after the build, in CI, and keep it as a build artifact next to the image digest.

### 4.4 Scanning images

You scan *code* with CodeGuardian. You also need to scan the *images* that run CodeGuardian.

**Trivy** (open source, Aqua Security) scans OS packages and language dependencies, plus secrets and Dockerfile misconfigurations:

```powershell
# install: winget install AquaSecurity.Trivy   (or run the aquasec/trivy container)
trivy image --scanners vuln,secret --severity HIGH,CRITICAL --exit-code 1 codeguardian/orchestrator:dev
trivy config services/orchestrator/Dockerfile      # misconfigurations, e.g. running as root
```

`--exit-code 1` makes CI fail on HIGH/CRITICAL findings. Use `--ignore-unfixed` to avoid blocking on vulnerabilities with no available fix, and record accepted risks in a `.trivyignore` file with a comment and an expiry date.

**Microsoft Defender for Containers** scans images in Azure Container Registry automatically once enabled, and shows results in Defender for Cloud (Skill 2 covers enabling it). Use both: Trivy gives fast feedback in CI before push; Defender keeps watching images in the registry as new CVEs are published.

### 4.5 Failure modes that bite in production

| Failure | Root cause | Prevention |
|---|---|---|
| Container restarts every few minutes | Slow startup; platform probe kills it | Startup probe with enough time; small images; lazy-load heavy clients |
| Logs appear late or never | stdout buffering | `PYTHONUNBUFFERED=1` |
| Deploys drop in-flight requests | Shell-form CMD ignores SIGTERM | Exec form; graceful shutdown timeout |
| Zombie processes pile up in analysis-mcp | No init | `tini` |
| "Permission denied" writing `/work` | Non-root with root-owned dirs | Create `/work` owned by UID 10001, or mount a volume |
| Image works locally, fails in ACA with `exec format error` | Built on Apple Silicon / ARM | Build for `linux/amd64` (`az acr build` defaults to it) |
| A new build pulls a broken library release | Unpinned dependencies | Lock files with hashes |
| A semgrep upgrade changes evaluation results | Rules pulled from the registry at runtime | Vendored, versioned rules |

### 4.6 Testing images

- **Smoke test**: `docker run -d -p 8000:8000 img` then `curl http://localhost:8000/health` returns `{"status": "ok"}`.
- **Policy tests**: assert the image runs as non-root and has the tools you expect.

```powershell
docker run --rm --entrypoint id codeguardian/analysis-mcp:dev           # uid=10001
docker run --rm --entrypoint sh codeguardian/analysis-mcp:dev -c "semgrep --version && bandit --version && pip-audit --version && ruff --version && gitleaks version"
```

- **Container structure tests** (Google's `container-structure-test`) let you express these as YAML and run them in CI.
- **Read-only test**: run once with `--read-only` and the tmpfs mounts to prove the image tolerates it.

### 4.7 Cost

Images cost money in three places: registry storage (Skill 2: retention and purge), network transfer on pulls, and, mostly, **time**: bigger images mean slower CI and slower cold starts on Container Apps scale-out, which can push the PR gate towards its 5-minute budget. The analysis-mcp image is the heaviest (semgrep alone adds a few hundred MB). Keep it as its own image so the other eight services stay small.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** Nine images: six agent services and three MCP servers. They share one pattern. analysis-mcp extends it with the scanners.

### 5.1 Build context: the repository root

Every service imports `common` (`from common.models import Finding`). A Dockerfile can only `COPY` files inside its build context. If you build with the service folder as the context (`az acr build ... ./services/orchestrator`, as the azure-deploy skill's short example shows), `common/` is outside the context and the build fails.

So **build from the repository root** and point at the Dockerfile with `-f`:

```powershell
docker build -f services/orchestrator/Dockerfile -t codeguardian/orchestrator:dev .
# and in the cloud (Skill 2):
# az acr build -r $ACR -t orchestrator:$TAG -f services/orchestrator/Dockerfile .
```

The root `.dockerignore` from section 2.5 keeps that context small and secret-free.

### 5.2 The shared Dockerfile pattern (orchestrator example)

```dockerfile
# syntax=docker/dockerfile:1
# services/orchestrator/Dockerfile   (the syntax directive must be the very first line)
# Build from the repo root:  docker build -f services/orchestrator/Dockerfile -t codeguardian/orchestrator:dev .

ARG PYTHON_IMAGE=python:3.11-slim-bookworm
# For production, pin the digest:  ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:<digest>

############################ builder ############################
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
# Lock file first: this layer is cached until dependencies change.
COPY services/orchestrator/requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes -r /tmp/requirements.txt

############################ runtime ############################
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    HOME=/tmp
RUN groupadd --system --gid 10001 appuser \
 && useradd --system --uid 10001 --gid appuser --no-create-home --shell /usr/sbin/nologin appuser
WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
# Code last (changes most often). Owned by root: the app cannot modify itself.
COPY common/ /app/common/
COPY services/__init__.py /app/services/__init__.py
COPY services/orchestrator/ /app/services/orchestrator/

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]

# Exec form: uvicorn is PID 1 and receives SIGTERM directly.
CMD ["python", "-m", "uvicorn", "services.orchestrator.main:app", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-graceful-shutdown", "20"]
```

Notes on choices:

- `HOME=/tmp` keeps libraries that like to write caches (`~/.cache`, `~/.azure`) away from the read-only root.
- `--proxy-headers` because Container Apps' ingress terminates TLS and forwards requests; uvicorn then reports the original scheme and client IP. (By default uvicorn only trusts forwarding headers from `127.0.0.1`; set `--forwarded-allow-ips` deliberately if you rely on client IPs. The webhook does not.)
- `--timeout-graceful-shutdown 20` gives in-flight requests time to finish; keep it below the platform's termination grace period.
- No `chown`, no secrets, no `ARG` with sensitive values, no `.env`.

**For the other services**, copy this file and change three lines: the `requirements.txt` path, the `COPY services/<svc>/` line, and the uvicorn module path (`services.scanner_agent.main:app`, and so on). For the MCP servers, copy `mcp_servers/__init__.py` and `mcp_servers/<server>/` instead of the services lines. That is the whole pattern.

The MCP servers expose `/mcp` (streamable HTTP) and must also expose `/health`. If your Phase 3 `FastMCP` server is run as a standalone app, mount it inside a small FastAPI/Starlette app that adds `/health`, so the HEALTHCHECK and ACA probes work the same way for all nine images.

### 5.3 repo-mcp: a writable workspace

repo-mcp clones repositories into `/work` and refuses paths outside it (Rule 6). With a root-owned image and a non-root user, create the directory with the right owner:

```dockerfile
# in mcp_servers/repo_mcp/Dockerfile, runtime stage, before USER
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /work && chown 10001:10001 /work && chmod 0700 /work
ENV WORK_DIR=/work GIT_TERMINAL_PROMPT=0
```

`GIT_TERMINAL_PROMPT=0` stops git from hanging on a credential prompt when a clone URL needs authentication. In ACA, mount an **EmptyDir** volume at `/work` (Skill 3) so clones do not consume the container's ephemeral layer and are wiped on restart. Also make sure repo-mcp disables Git hooks and never runs repository-provided scripts (`git clone --no-checkout` then a controlled checkout, or `-c core.hooksPath=/dev/null`): hooks are code from the repository.

### 5.4 analysis-mcp: bundling the scanners

This image is the most security-sensitive: it processes attacker-controlled code with five tools. Goals: tools pinned and verified, isolated from the server's own dependencies, rules vendored, no network needed except for pip-audit's vulnerability lookups, non-root, init process.

First the tool lock file, separate from the server's lock:

```text
# mcp_servers/analysis_mcp/tools.in   (compile to tools.txt with --generate-hashes)
semgrep==<pinned version you tested in Phase 3>
bandit==<pinned>
pip-audit==<pinned>
ruff==<pinned, match .pre-commit-config.yaml's ruff where sensible>
```

Then the Dockerfile:

```dockerfile
# syntax=docker/dockerfile:1
# mcp_servers/analysis_mcp/Dockerfile
# Build from repo root:
#   docker build -f mcp_servers/analysis_mcp/Dockerfile --build-arg GITLEAKS_SHA256=<sha> -t codeguardian/analysis-mcp:dev .

ARG PYTHON_IMAGE=python:3.11-slim-bookworm

######## stage 1: server dependencies ########
FROM ${PYTHON_IMAGE} AS server-deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY mcp_servers/analysis_mcp/requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --require-hashes -r /tmp/requirements.txt

######## stage 2: scanner tools in their OWN venv ########
FROM ${PYTHON_IMAGE} AS tool-deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/tools
COPY mcp_servers/analysis_mcp/tools.txt /tmp/tools.txt
RUN /opt/tools/bin/pip install --require-hashes -r /tmp/tools.txt

######## stage 3: gitleaks binary, checksum-verified ########
FROM ${PYTHON_IMAGE} AS gitleaks
ARG GITLEAKS_VERSION=8.21.2
# sha256 of gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz, copied from the release's checksums file.
# No default on purpose: an empty value makes sha256sum fail and the build stop (fail closed).
ARG GITLEAKS_SHA256
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    curl -fsSL -o /tmp/gitleaks.tgz \
      "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz"; \
    echo "${GITLEAKS_SHA256}  /tmp/gitleaks.tgz" | sha256sum -c -; \
    tar -xzf /tmp/gitleaks.tgz -C /usr/local/bin gitleaks; \
    chmod 0755 /usr/local/bin/gitleaks; \
    /usr/local/bin/gitleaks version

######## stage 4: runtime ########
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp \
    PATH=/opt/venv/bin:$PATH \
    TOOLS_BIN=/opt/tools/bin \
    SEMGREP_RULES=/opt/semgrep-rules \
    SEMGREP_ENABLE_VERSION_CHECK=0
RUN apt-get update && apt-get install -y --no-install-recommends tini git \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 appuser \
 && useradd --system --uid 10001 --gid appuser --no-create-home --shell /usr/sbin/nologin appuser
WORKDIR /app
COPY --from=server-deps /opt/venv /opt/venv
COPY --from=tool-deps /opt/tools /opt/tools
COPY --from=gitleaks /usr/local/bin/gitleaks /usr/local/bin/gitleaks
COPY mcp_servers/analysis_mcp/rules/ /opt/semgrep-rules/
COPY common/ /app/common/
COPY mcp_servers/__init__.py /app/mcp_servers/__init__.py
COPY mcp_servers/analysis_mcp/ /app/mcp_servers/analysis_mcp/

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "uvicorn", "mcp_servers.analysis_mcp.server:app", "--host", "0.0.0.0", "--port", "8000"]
```

Getting the gitleaks checksum (Git Bash):

```bash
V=8.21.2
curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${V}/gitleaks_${V}_checksums.txt" | grep linux_x64
# <64-hex-sha256>  gitleaks_8.21.2_linux_x64.tar.gz
```

Store that value in your build script (it is not a secret; it is a public checksum) and pass it with `--build-arg GITLEAKS_SHA256=...`. Use the same gitleaks version as `.pre-commit-config.yaml` (`v8.21.2`) so developers and the scanner agree on what counts as a secret.

Design notes for the server code (`mcp_servers/analysis_mcp/`):

- Call tools by **absolute path** (`f"{os.environ['TOOLS_BIN']}/semgrep"`, `/usr/local/bin/gitleaks`), never through a shell (`subprocess.run([...], shell=False)`), with a timeout derived from `SCAN_TIMEOUT_SECONDS`, and with `cwd` set to the repository under `/work`.
- semgrep: `--config /opt/semgrep-rules --metrics off --json --timeout <n>`.
- gitleaks: scan a directory without Git history for the working tree (`gitleaks dir <path>` in recent v8 releases, or `gitleaks detect --no-git --source <path>` in older ones; check `gitleaks --help`), with `--report-format json` and `--redact` so secrets are masked in tool output before they reach a Finding (Rule 5: mask secrets in reports).
- pip-audit: no-install mode as described in 4.2.
- The normalisers (Phase 3) turn each tool's JSON into `Finding` objects.

### 5.5 Docker Compose for local verification

Phase 9 already has `docker-compose.yml`. Harden it to match production:

```yaml
# docker-compose.yml (excerpt)
x-hardening: &hardening
  read_only: true
  tmpfs: ["/tmp:rw,noexec,nosuid,size=128m"]
  security_opt: ["no-new-privileges:true"]
  cap_drop: ["ALL"]
  env_file: [.env]

services:
  orchestrator:
    build: { context: ., dockerfile: services/orchestrator/Dockerfile }
    <<: *hardening
    ports: ["8000:8000"]
    depends_on:
      scanner-agent: { condition: service_healthy }
  repo-mcp:
    build: { context: ., dockerfile: mcp_servers/repo_mcp/Dockerfile }
    <<: *hardening
    tmpfs: ["/tmp:rw,size=128m", "/work:rw,size=1g,uid=10001,gid=10001,mode=0700"]
  analysis-mcp:
    build:
      context: .
      dockerfile: mcp_servers/analysis_mcp/Dockerfile
      args: { GITLEAKS_SHA256: "${GITLEAKS_SHA256}" }
    <<: *hardening
```

`env_file: .env` is fine **locally** because `.env` is gitignored and never enters an image (it is injected at runtime). Note that the `.env` values only cover endpoints and, optionally, local keys; Azure auth inside the containers needs either a key in `.env` or a mounted Azure CLI login, which is one reason the deployed system uses managed identity instead.

### 5.6 A build-and-check script

```powershell
# scripts/build_local.ps1  (you will build this; keep it out of images)
$ErrorActionPreference = "Stop"
$services = @{
  "orchestrator"            = "services/orchestrator/Dockerfile"
  "scanner-agent"           = "services/scanner_agent/Dockerfile"
  "validator-agent"         = "services/validator_agent/Dockerfile"
  "report-agent"            = "services/report_agent/Dockerfile"
  "report-validator-agent"  = "services/report_validator_agent/Dockerfile"
  "pr-gate-agent"           = "services/pr_gate_agent/Dockerfile"
  "repo-mcp"                = "mcp_servers/repo_mcp/Dockerfile"
  "analysis-mcp"            = "mcp_servers/analysis_mcp/Dockerfile"
  "github-mcp"              = "mcp_servers/github_mcp/Dockerfile"
}
$gitleaksSha = "<sha256 from the gitleaks checksums file>"
foreach ($name in $services.Keys) {
  $args = @("build", "-f", $services[$name], "-t", "codeguardian/${name}:dev")
  if ($name -eq "analysis-mcp") { $args += @("--build-arg", "GITLEAKS_SHA256=$gitleaksSha") }
  docker @args .
  docker run --rm --entrypoint id "codeguardian/${name}:dev" | Select-String "uid=10001" | Out-Null
  if (-not $?) { throw "$name does not run as uid 10001" }
  trivy image --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "codeguardian/${name}:dev"
}
```

### 5.7 Checkpoint for this skill

- [ ] All nine images build from the repo root with locked, hashed dependencies.
- [ ] `docker run --rm --entrypoint id <img>` prints `uid=10001` for every image.
- [ ] Every container answers `GET /health` and shows `(healthy)` in `docker ps`.
- [ ] `docker compose up` works with `read_only: true`.
- [ ] analysis-mcp runs all five tools, and a build with a wrong `GITLEAKS_SHA256` fails.
- [ ] Trivy reports no unfixed HIGH/CRITICAL vulnerabilities and no secrets; SBOMs are generated.
- [ ] `docker history --no-trunc` shows no secrets for any image.

---

## 6. Hands-on exercises

**Exercise 1 (warm-up): cache order.** Using the `Dockerfile.bad` / `Dockerfile.good` pair, time a rebuild after editing `app.py` for each.
*You're done when* you can show the `CACHED` line for the install step in the good version and explain why the bad one reinstalls.

<details><summary>Solution sketch</summary>

`Measure-Command { docker build -f Dockerfile.good -t demo:good . }`. The bad version copies all source before installing, so any source change invalidates the install layer.
</details>

**Exercise 2 (warm-up): base image comparison.** Build the same tiny FastAPI app on `python:3.11-slim-bookworm` and `python:3.11-alpine` with `pydantic` and `uvicorn[standard]` pinned. Compare build time and final size, and note any compilation.
*You're done when* you have a 2-row table (size, build time, compiled packages) and a one-sentence conclusion.

<details><summary>Hint</summary>

On alpine, watch for "Building wheel for ..." lines: musl has fewer prebuilt wheels. That is the hidden cost of the smaller base.
</details>

**Exercise 3: the leak lab.** Do the demo in 4.1 with fake values and find the leaked value in all three places (history, config, layer tarball). Then rewrite the Dockerfile so none leak.
*You're done when* `docker history --no-trunc`, `docker inspect` and the unpacked layers contain no fake secret.

<details><summary>Solution sketch</summary>

Remove the `ARG`/`ENV`, exclude `.env*` via `.dockerignore`, and if a build secret is truly needed use `RUN --mount=type=secret`. Unpack with `tar -xf leak.tar` and search the layer tarballs with `tar -tvf`.
</details>

**Exercise 4: PID 1.** Run the orchestrator image with the shell-form `CMD` and then with exec form. Send a long request (`/slow` that sleeps 5 s) and stop the container mid-request.
*You're done when* you can show the exec-form container finishes the request and exits quickly, while the shell-form one takes the full timeout.

<details><summary>Hint</summary>

Add a temporary `/slow` endpoint locally only. Use `docker stop -t 15` and watch the logs for uvicorn's "Shutting down" message.
</details>

**Exercise 5: lock files.** Write `services/orchestrator/requirements.in`, compile it inside a `python:3.11-slim-bookworm` container with hashes, and build. Then change one hash in the lock by one character and build again.
*You're done when* the second build fails with a hash mismatch error, and you restored the file.

<details><summary>Solution sketch</summary>

pip reports `THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE`. That is the protection against substituted packages.
</details>

**Exercise 6: analysis-mcp image.** Build it, then run all five tools against `evaluation/seeded_repo` mounted read-only (`-v ${PWD}/evaluation/seeded_repo:/work/seeded:ro`).
*You're done when* each tool produces JSON output, gitleaks output is redacted, and the container did not need network access except for pip-audit.

<details><summary>Hint</summary>

Run once with `--network none`: every tool except pip-audit must still work. That proves the rules are vendored.
</details>

**Exercise 7 (project-level): all nine images.** Implement `scripts/build_local.ps1` and pass the checkpoint list in 5.7.
*You're done when* every box is ticked.

<details><summary>Solution sketch</summary>

Order: `.dockerignore` → lock files for each service → orchestrator Dockerfile → copy the pattern to the other five services and three servers → analysis-mcp extras → compose hardening → script → Trivy and SBOM.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `COPY failed: file not found ... common` | Build context is the service folder | Build from repo root with `-f services/<svc>/Dockerfile .` |
| Every code change reinstalls all packages | Source copied before dependency install | Copy lock file, install, then copy code |
| `ModuleNotFoundError: common` at runtime | `common/` not copied, or wrong `WORKDIR` | `COPY common/ /app/common/`, `WORKDIR /app` |
| `THESE PACKAGES DO NOT MATCH THE HASHES` | Lock compiled on another platform, or tampering | Compile the lock in the target image; investigate if unexpected |
| `Permission denied` on `/work` or caches | Non-root user, root-owned dirs | Create dirs owned by 10001; `HOME=/tmp`; tmpfs/volumes |
| Container slow to stop (~10 s+) | Shell-form CMD; no signal handling | Exec form; `tini` for subprocess-heavy services |
| Logs missing in `docker logs` / ACA | Output buffering | `PYTHONUNBUFFERED=1` |
| `(unhealthy)` though the app works | Health check hits wrong port/path, or `curl` missing | Python urllib check on `127.0.0.1:8000/health` |
| Image huge | No multi-stage, pip cache, apt lists kept, seeded repo copied | Multi-stage, `--no-cache-dir`, clean apt in same `RUN`, `.dockerignore` |
| `exec format error` in Azure | ARM image on AMD64 nodes | Build `linux/amd64` (default for `az acr build`) |
| gitleaks stage fails with checksum error | Wrong/empty `GITLEAKS_SHA256` or version mismatch | Copy the sha for the exact version and file name |
| semgrep tries to download rules | `--config p/...` registry config | Vendored rules + `--config /opt/semgrep-rules --metrics off` |
| Trivy flags secrets in image | `.env`, `.pem` or seeded repo in context | Fix `.dockerignore`, rebuild, **rotate** any real secret |

---

## 8. Self-check quiz

1. Why does instruction order matter for build speed?
2. Why is `python:3.11-slim` preferred over alpine for this project?
3. What does a multi-stage build remove from the final image?
4. Why should application code be owned by root even though the app runs as UID 10001?
5. What does `--require-hashes` protect against?
6. Why compile lock files inside a Linux Python 3.11 container?
7. What is special about PID 1, and how does the exec form help?
8. When do you need `tini`, and why can't you rely on `--init` in Container Apps?
9. Does Azure Container Apps use the Dockerfile `HEALTHCHECK`?
10. List three ways a secret can leak into an image.
11. Why vendor semgrep rules instead of using `p/python`?
12. Why must pip-audit not resolve a scanned repository's dependencies by installing them?
13. What is an SBOM used for?

<details><summary>Answers</summary>

1. The cache is reused until the first changed instruction; everything after it is rebuilt. Put rarely changing steps (dependencies) before frequently changing ones (code).
2. It uses glibc, so manylinux wheels install without compiling; alpine's musl often forces source builds or breaks native packages. It is also the project convention.
3. Everything not explicitly copied: compilers, pip caches, build tools, intermediate files.
4. So a compromised process cannot modify its own code or drop persistent changes.
5. Substituted or tampered packages and unpinned transitive dependencies.
6. Environment markers and available wheels differ by OS and Python version; a Windows/3.14 lock may include or miss packages and hashes for Linux/3.11.
7. The kernel applies no default signal handlers to PID 1 and it must reap zombies. With the exec form the app itself is PID 1 and handles SIGTERM, rather than a shell that ignores it.
8. When the process spawns children (analysis-mcp running scanners). ACA has no `--init` option, so the init must be in the image.
9. No. It uses its own liveness/readiness/startup probes; keep the HEALTHCHECK for Docker/Compose.
10. `ARG` used in `RUN` (history), `ENV` (config), files copied and later deleted (earlier layer). Also `.env` sent in the build context.
11. Reproducible results, no runtime network dependency on the registry, stable evaluation metrics.
12. Installing can execute package build scripts named by the attacker (Rule 4: never execute scanned code).
13. Knowing exactly which components and versions are in an image, so you can answer "are we affected?" quickly and feed vulnerability scanning.
</details>

---

## 9. Interview / design-review questions

**Q1. Walk me through how you would make an image build reproducible.**
<details><summary>Model answer</summary>

Pin the base image by digest; generate a lock file with hashes for all Python dependencies on the target platform and install with `--require-hashes`; pin and checksum-verify any downloaded binaries; vendor rule sets and data the tools need; avoid `apt-get upgrade` and unpinned `apt` versions where it matters (or accept OS patch drift deliberately and scan); build in CI from a clean checkout; record the resulting image digest and SBOM. Then schedule automated updates so reproducible does not mean stale.
</details>

**Q2. Why not put all the scanners into every agent image to simplify deployment?**
<details><summary>Model answer</summary>

Least privilege and blast radius: the analysis tools process attacker-controlled code, so they belong in one isolated container with minimal permissions and no Azure write roles. Bundling them everywhere would grow every image by hundreds of MB, slow cold starts, multiply the CVE surface, and let a tool exploit reach services that hold more privileges. One analysis-mcp image matches the architecture (agents reach tools only through MCP).
</details>

**Q3. Your image scan shows a critical CVE in a Debian package you do not use. Do you block the release?**
<details><summary>Model answer</summary>

Check exploitability and fix availability. If a fixed base image exists, update the digest and rebuild (usually the cheapest action). If no fix exists, document the accepted risk in `.trivyignore` with a justification and an expiry date, consider removing the package or moving to a distroless base, and keep Defender monitoring. Blocking on unfixable, unreachable CVEs trains people to ignore scanners; ignoring everything is worse. The policy should be explicit.
</details>

**Q6. How do you prove there are no secrets in your images?**
<details><summary>Model answer</summary>

Prevention: no secrets at build time (managed identity, Key Vault at runtime), `.dockerignore` excludes env and key files, no `ARG`/`ENV` secrets. Detection: Trivy's secret scanner and gitleaks on the source in CI, `docker history --no-trunc` checks, Defender for Containers in the registry. Response: if one is found, treat it as leaked: rotate it, rebuild, and purge the affected tags from the registry.
</details>

**Q4. A container takes 40 seconds to become ready and keeps getting restarted in Container Apps. What do you look at?**
<details><summary>Model answer</summary>

Image size and pull time (cold start), work done at import time (clients created eagerly, models loaded), and probe configuration: a startup probe with enough failure threshold, and liveness that does not start until startup succeeds. Make `/health` cheap (no downstream calls) and move dependency checks to readiness. Check `PYTHONUNBUFFERED` to actually see the startup logs.
</details>

**Q5. Why is the HEALTHCHECK implemented in Python instead of curl?**
<details><summary>Model answer</summary>

The slim base has no curl; adding it increases image size and attack surface for one feature. Python is already present. The check uses `127.0.0.1` and a short timeout so it cannot hang, and it returns a clean exit code.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Image / layer** | Read-only filesystem snapshots stacked into an image; each `RUN`/`COPY`/`ADD` adds a layer |
| **Build context** | The files sent to the builder; limited by `.dockerignore` |
| **Build cache** | Reuse of layers whose instruction and inputs are unchanged |
| **Multi-stage build** | Several `FROM` stages; only copied artifacts reach the final stage |
| **Digest** | Immutable content hash of an image (`@sha256:...`) |
| **Lock file** | Fully pinned dependency list, here with hashes |
| **`--require-hashes`** | pip mode that rejects unpinned or hash-mismatched packages |
| **PID 1** | First process in a container; special signal and reaping semantics |
| **tini** | Minimal init that forwards signals and reaps zombies |
| **Exec form** | JSON-array `CMD`/`ENTRYPOINT` that runs the program directly, without a shell |
| **Read-only root filesystem** | Image files cannot be modified at runtime; writable mounts only where needed |
| **HEALTHCHECK** | Docker's container health test (not used by ACA) |
| **SBOM** | Software Bill of Materials: list of components and versions |
| **Trivy** | Open-source scanner for vulnerabilities, secrets and misconfigurations |
| **BuildKit secret mount** | Build-time secret available to one `RUN` without being stored in a layer |

---

## 11. Further reading (official)

- Dockerfile reference: https://docs.docker.com/reference/dockerfile/
- Docker build best practices: https://docs.docker.com/build/building/best-practices/
- Multi-stage builds: https://docs.docker.com/build/building/multi-stage/
- Build secrets: https://docs.docker.com/build/building/secrets/
- `.dockerignore` and build context: https://docs.docker.com/build/concepts/context/
- SBOM attestations: https://docs.docker.com/build/metadata/attestations/sbom/
- Official Python image: https://hub.docker.com/_/python
- pip secure installs (hash-checking mode): https://pip.pypa.io/en/stable/topics/secure-installs/
- pip-tools: https://github.com/jazzband/pip-tools
- uv: https://docs.astral.sh/uv/
- tini: https://github.com/krallin/tini
- Trivy documentation: https://trivy.dev/
- Gitleaks: https://github.com/gitleaks/gitleaks
- Semgrep docs: https://semgrep.dev/docs/
- pip-audit: https://github.com/pypa/pip-audit
- Uvicorn deployment settings: https://www.uvicorn.org/deployment/

---

## 12. Next step

Continue with **[Phase 12 · Skill 2: Azure Container Registry](phase12_skill2_azure_container_registry.md)** to build these images in the cloud with `az acr build`, tag them with the Git commit and pull them with managed identity.
