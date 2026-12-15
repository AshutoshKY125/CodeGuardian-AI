# Phase 9 · Skill 1: Docker and Docker Compose

> **Where this skill is used in CodeGuardian**
> - **Phase 9** (this phase): one `Dockerfile` per agent service (`services/orchestrator/Dockerfile`, `services/scanner_agent/Dockerfile`, `services/validator_agent/Dockerfile`, `services/report_agent/Dockerfile`, `services/report_validator_agent/Dockerfile`, `services/pr_gate_agent/Dockerfile`) and per MCP server (`mcp_servers/repo_mcp/Dockerfile`, `mcp_servers/analysis_mcp/Dockerfile`, `mcp_servers/github_mcp/Dockerfile`), plus the root `docker-compose.yml` that runs the whole stack on your laptop.
> - **Phase 10**: the orchestrator container receives GitHub webhooks forwarded from smee.io.
> - **Phase 12**: the same images are built with `az acr build` and run on Azure Container Apps. Image hardening is covered in [Phase 12 · Skill 1: Production Dockerfiles](../phase12_deploy/phase12_skill1_production_dockerfiles.md).
>
> **Prerequisites:** [Phase 7 · Skill 3: FastAPI](../phase07_memory/phase7_skill3_fastapi.md) (every service is a FastAPI app), [Phase 3 · Skill 1: Model Context Protocol](../phase03_mcp_servers/phase3_skill1_model_context_protocol.md) (the MCP servers you will containerise), [Phase 2 · Skill 1: Python project setup](../phase02_project_skeleton/phase2_skill1_python_project_setup.md) (requirements files, packages).
>
> **Estimated study time:** 8–10 hours (3 h reading and Level 1–2 labs, 2 h Level 3, 3–5 h building the CodeGuardian compose stack).
>
> **Learning objectives.** By the end you can:
> 1. Explain images, containers, layers and the build cache, and why containers exist.
> 2. Write a correct Dockerfile using `FROM`, `WORKDIR`, `COPY`, `RUN`, `ENV`, `USER`, `EXPOSE`, `HEALTHCHECK`, `CMD` and `ENTRYPOINT`, and know which ones affect run time and which only affect build time.
> 3. Control the build context with `.dockerignore` so that `.env`, `.pem` files and `.venv` never enter an image.
> 4. Run, inspect and debug containers from PowerShell: ports, logs, `exec`, environment variables, env files and volumes.
> 5. Explain Docker networking and why `http://scanner-agent:8000` works inside Compose but `localhost:8201` does not.
> 6. Write a multi-service `docker-compose.yml` with builds, ports, env files, health-gated `depends_on`, networks and profiles.
> 7. Run all nine CodeGuardian services locally with one command.

---

## Why this skill exists

Until Phase 8, CodeGuardian was one Python process. The orchestrator imported the scanner, called `await scanner.run(...)` and got a list of `Finding` objects back. Phase 9 splits that process into **nine independent services**: an orchestrator, five agents and three MCP servers. Each must:

- run with its own dependencies (the `analysis-mcp` needs Semgrep, Bandit, pip-audit and Gitleaks; the report agent needs a PDF library; the orchestrator needs LangGraph),
- start, stop and fail independently, so you can test "stop one agent and confirm fail closed",
- run identically on your Windows laptop, a colleague's Mac and Azure Container Apps (Linux).

Python virtual environments solve only the first problem, and only partly: a venv does not package the operating system libraries, the Python interpreter itself, the Gitleaks binary or the start command. "Works on my machine" usually means "my machine has a library yours lacks".

A **container** packages everything the process needs (a minimal Linux userland, the Python interpreter, the pip packages, your code, the start command) into one artefact called an **image**. Any machine with a container runtime can run that image and get the same result.

### Mental model: shipping containers

Before standard shipping containers, every port loaded cargo differently. After standardisation, a crane does not care whether the box holds bananas or laptops; it only needs the box to be the standard shape. Docker images are the standard box. Docker Desktop, Azure Container Apps and Kubernetes are the cranes.

```
            BUILD TIME                                 RUN TIME
 ┌──────────────────────────┐   docker build   ┌──────────────────┐   docker run   ┌──────────────────────┐
 │ Dockerfile               │ ───────────────▶ │ IMAGE            │ ─────────────▶ │ CONTAINER            │
 │ + build context (files)  │                  │ read-only layers │                │ image layers         │
 └──────────────────────────┘                  │ + metadata (CMD, │                │ + thin writable layer│
                                               │   ENV, USER...)  │                │ + a running process  │
                                               └──────────────────┘                └──────────────────────┘
                                                  ▲  push / pull                      many containers can
                                                  │  (registry: Docker Hub, ACR)      run from one image
```

Keep this split in mind: **an image is a template (like a class), a container is a running instance (like an object)**. You can run ten scanner-agent containers from one scanner-agent image.

### Containers are not virtual machines

A virtual machine emulates hardware and boots a whole guest kernel. A container is an ordinary Linux process that the kernel isolates with **namespaces** (it sees its own filesystem, process list, network interfaces and hostname) and limits with **cgroups** (CPU and memory caps). All containers share the host kernel, which is why they start in about a second rather than a minute.

On Windows there is no Linux kernel, so Docker Desktop runs a small Linux VM through **WSL 2** and your Linux containers run inside it. You rarely notice this, but it explains three Windows-specific quirks you will meet later: file sharing between `C:\` and containers is slower than native, line endings matter (`CRLF` in a shell script breaks it inside Linux), and `localhost` inside a container is not your Windows `localhost`.

---

## Level 1 · Foundations (beginner)

### 1.1 Check your installation

Open PowerShell and run:

```powershell
docker version
docker compose version
docker run --rm hello-world
```

Expected output: `docker version` prints a **Client** and a **Server** section (if Server is missing, Docker Desktop is not running). `docker compose version` prints something like `Docker Compose version v2.x`. `hello-world` prints "Hello from Docker!" and exits.

Note that the command is `docker compose` (with a space, Compose v2, built into the Docker CLI). The old `docker-compose` (hyphenated, Python-based v1) is retired; ignore tutorials that use it.

What just happened when you ran `hello-world`:
1. The client asked the Docker Engine (the server, inside WSL 2) to run the image `hello-world`.
2. The engine did not have it locally, so it **pulled** it from Docker Hub, the default registry.
3. It created a container from the image, ran its command, streamed the output to you and, because of `--rm`, deleted the container when it exited.

### 1.2 Images, tags and registries

An image name has the form `registry/repository:tag`:

| Example | Registry | Repository | Tag |
|---|---|---|---|
| `python:3.11-slim` | Docker Hub (implicit) | `library/python` | `3.11-slim` |
| `acrcodeguard4821.azurecr.io/scanner-agent:a1b2c3d` | your ACR | `scanner-agent` | `a1b2c3d` (a git commit) |
| `jaegertracing/jaeger:2.23.0` | Docker Hub | `jaegertracing/jaeger` | `2.23.0` |

A **tag is a movable label**, not a version guarantee. `python:3.11-slim` today and next month point to different images because the Python team publishes patch releases and Debian security fixes. `latest` is just a tag that happens to be the default; it does not mean "newest" and you should never deploy it. For reproducibility you can pin by **digest** (`python:3.11-slim@sha256:...`), which is immutable. Phase 12 covers when to do that.

```powershell
docker pull python:3.11-slim
docker images                       # list local images
docker image inspect python:3.11-slim --format "{{.Os}}/{{.Architecture}} {{.Size}}"
```

### 1.3 Your first container, interactively

```powershell
docker run --rm -it python:3.11-slim python -c "import sys, platform; print(sys.version); print(platform.system())"
```

Expected output: a `3.11.x` version string and `Linux`. You are on Windows, but the process ran on Linux.

Now open a shell inside a container:

```powershell
docker run --rm -it python:3.11-slim bash
# inside the container:
whoami          # root   (the default user; we will fix this)
cat /etc/os-release | head -2
pip list
exit
```

`-i` keeps stdin open and `-t` allocates a terminal, so you get an interactive prompt. `--rm` removes the container on exit.

### 1.4 Containers are disposable

Run this twice:

```powershell
docker run --name scratch1 python:3.11-slim bash -c "echo hello > /tmp/note.txt; cat /tmp/note.txt"
docker run --rm python:3.11-slim cat /tmp/note.txt
```

The second command fails with `No such file or directory`. Each container gets its **own writable layer** on top of the read-only image. Writes go into that layer and vanish when the container is removed. They are never written back into the image. This is a feature: every start is a clean start. Data that must survive goes into a **volume** (section 1.9) or, in CodeGuardian, into Cosmos DB and Blob Storage.

Clean up the named container:

```powershell
docker ps -a          # -a shows stopped containers too
docker rm scratch1
```

### 1.5 Your first Dockerfile

Create a scratch folder (outside the CodeGuardian repo) called `docker-lab` with two files.

`app.py`:

```python
from fastapi import FastAPI

app = FastAPI()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/hello/{name}")
def hello(name: str) -> dict[str, str]:
    return {"message": f"hello {name}"}
```

`requirements.txt`:

```text
fastapi==0.115.6
uvicorn==0.34.0
```

`Dockerfile` (no extension):

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
```

Build and run:

```powershell
cd docker-lab
docker build -t hello-api:dev .
docker run --rm -p 8080:8000 hello-api:dev
```

In a second PowerShell window:

```powershell
Invoke-RestMethod http://localhost:8080/health
Invoke-RestMethod http://localhost:8080/hello/ada
```

Expected output: `status : ok` and `message : hello ada`. Press `Ctrl+C` in the first window to stop.

Two things in that `docker run` deserve attention:

- `-p 8080:8000` means **host port 8080 → container port 8000**. The left number is on your Windows machine, the right number is inside the container. Read it as "publish".
- `--host 0.0.0.0` in the `CMD`. Uvicorn's default is `127.0.0.1`, which inside a container means "only the container itself". The published port forwards traffic to the container's network interface, not its loopback, so a server bound to `127.0.0.1` is unreachable from outside. **This is the single most common beginner bug.** The same applies to MCP servers built with FastMCP, whose default host is also `127.0.0.1`.

### 1.6 Dockerfile instructions, one by one

| Instruction | When it runs | What it does |
|---|---|---|
| `FROM image:tag` | build | Starts from a base image. Every Dockerfile begins with it. |
| `WORKDIR /app` | build, and sets run-time default | Creates `/app` if needed and makes it the current directory for later instructions and for the running process. |
| `COPY src dest` | build | Copies files from the **build context** into the image. |
| `RUN command` | build | Runs a command (in a temporary container) and saves the filesystem changes as a new layer. |
| `ENV KEY=value` | build and run | Sets an environment variable in the image; the running container inherits it. |
| `ARG NAME=default` | build only | A build-time variable (`docker build --build-arg NAME=x`). Not present at run time. Never use it for secrets: it is recorded in the image history. |
| `USER name` | build and run | Later `RUN` steps and the running process use this user. |
| `EXPOSE 8000` | metadata only | Documents the port the app listens on. It does **not** publish anything; `-p` or Compose `ports:` does. |
| `HEALTHCHECK CMD ...` | run | Docker runs the command periodically; exit code 0 = healthy, non-zero = unhealthy. |
| `CMD [...]` | run | The default command. Replaced by any arguments after the image name in `docker run`. |
| `ENTRYPOINT [...]` | run | The fixed executable; `CMD` (or `docker run` arguments) become its arguments. |

#### CMD versus ENTRYPOINT

```dockerfile
# Variant A
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
```

`docker run hello-api:dev` runs uvicorn. `docker run hello-api:dev python -c "print(1)"` replaces the whole command and runs Python instead. That flexibility is useful for debugging.

```dockerfile
# Variant B
ENTRYPOINT ["uvicorn", "app:app", "--host", "0.0.0.0"]
CMD ["--port", "8000"]
```

`docker run hello-api:dev --port 9000` runs `uvicorn app:app --host 0.0.0.0 --port 9000`. The entrypoint is fixed and the `CMD` supplies default arguments. Use `ENTRYPOINT` when the image is "a tool" (for example a Gitleaks wrapper) and `CMD` when it is "an app with a default command". CodeGuardian services use `CMD`.

#### Exec form versus shell form

```dockerfile
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]   # exec form (JSON array)
CMD uvicorn app:app --host 0.0.0.0 --port 8000                     # shell form
```

The shell form runs `/bin/sh -c "uvicorn ..."`, so **`sh` becomes process 1 (PID 1)** and uvicorn is its child. When Docker or Container Apps stops the container it sends `SIGTERM` to PID 1. `sh` does not forward it, uvicorn never hears it, and after a grace period (10 seconds by default) the process is killed with `SIGKILL`: no graceful shutdown, in-flight A2A tasks are cut off. **Always use the exec form** for `CMD` and `ENTRYPOINT`.

### 1.7 Layers and the build cache

Each `RUN`, `COPY` and `ADD` creates a **layer**: a tarball of the filesystem changes. Layers are content-addressed and shared. Ten images built `FROM python:3.11-slim` store the Python base layers once.

When you rebuild, Docker walks the Dockerfile top to bottom. For each instruction it checks whether it already has a layer built from **the same parent layer plus the same instruction plus (for `COPY`) the same file contents**. If yes, it reuses it ("CACHED"). The first instruction that differs invalidates the cache for **every instruction after it**.

That is why the lab Dockerfile copies `requirements.txt` and installs packages **before** copying `app.py`:

```
FROM python:3.11-slim          ← cached
WORKDIR /app                   ← cached
COPY requirements.txt .        ← cached (file unchanged)
RUN pip install ...            ← cached  (the slow step: 30–90 s saved)
COPY app.py .                  ← rebuilt (you edited app.py)
CMD [...]                      ← rebuilt (cheap metadata)
```

Edit `app.py`, rebuild and watch the output: the `pip install` step says `CACHED`. Now try the wrong order (copy everything first, then `pip install`) and edit `app.py` again: every edit reinstalls all packages. Ordering Dockerfile steps from "changes rarely" to "changes often" is the most important build-speed habit.

You can view the layers of an image:

```powershell
docker history hello-api:dev
```

A consequence worth remembering early: **deleting a file in a later layer does not remove it from the image.** If a `COPY . .` brought in `.env`, a later `RUN rm .env` hides it from the final filesystem but the earlier layer still contains it, and anyone with the image can extract it. The only fix is never to copy it in, which is what `.dockerignore` is for.

### 1.8 The build context and `.dockerignore`

The final `.` in `docker build -t hello-api:dev .` is the **build context**: the directory whose contents the CLI sends to the build engine. `COPY` can only read files inside the context. If the context is your repository root, the CLI may send hundreds of megabytes (`.venv`, `.git`, cached files) before the build starts, and anything in it can end up in an image through a careless `COPY . .`.

A `.dockerignore` file in the **root of the context** excludes paths, with syntax similar to `.gitignore`:

```text
# docker-lab/.dockerignore
.venv/
__pycache__/
*.pyc
.git/
.env
.env.*
*.pem
```

Test what gets sent: BuildKit prints `transferring context: 2.1kB` near the top of the build output. If that number is in megabytes for a tiny app, your ignore file is wrong.

### 1.9 Running and debugging containers

These are the commands you will type most often. Run the lab image in the background (`-d`, detached) with a name:

```powershell
docker run -d --name hello -p 8080:8000 hello-api:dev
docker ps                                   # running containers, ports, status
docker logs hello                           # stdout/stderr so far
docker logs -f --tail 20 hello              # follow the last 20 lines (Ctrl+C stops following, not the container)
docker exec -it hello bash                  # a shell INSIDE the running container
docker exec hello python -c "import fastapi; print(fastapi.__version__)"
docker inspect hello --format "{{.State.Status}} {{.NetworkSettings.IPAddress}}"
docker stats --no-stream                    # CPU / memory per container
docker stop hello                           # SIGTERM, then SIGKILL after 10 s
docker start hello                          # same container, same writable layer
docker rm -f hello                          # force-remove (stop + remove)
```

`docker logs` only shows what the process writes to **stdout and stderr**. That is why `common/logging.py` uses a `StreamHandler` and why the Dockerfiles set `PYTHONUNBUFFERED=1`: without it, Python buffers stdout when it is not a terminal, and logs appear late or are lost when the container crashes.

#### Environment variables and env files

```powershell
docker run --rm -e LOG_LEVEL=DEBUG -e MAX_FILES=5 hello-api:dev python -c "import os; print(os.environ['LOG_LEVEL'], os.environ['MAX_FILES'])"
```

Or from a file (one `KEY=value` per line, no quotes needed, no `export`):

```powershell
docker run --rm --env-file .env hello-api:dev python -c "import os; print(sorted(k for k in os.environ if k.startswith('MAX_')))"
```

`common/config.py` reads environment variables first and the `.env` file second (`pydantic-settings`), so the same `Settings` class works on your laptop and in a container. Inside the container there is no `.env` file (it is excluded from the image), so the environment variables are the only source. That is exactly what you want.

Be aware that environment variables are visible to anyone who can run `docker inspect` on the container, and to every process in it. They are acceptable for local development values; production secrets come from Key Vault through Container Apps secret references (Phase 12).

#### Volumes and bind mounts

There are two ways to give a container persistent or shared files:

```powershell
# Named volume: Docker manages the storage; survives container removal
docker volume create lab-data
docker run --rm -v lab-data:/data python:3.11-slim bash -c "echo kept > /data/x.txt"
docker run --rm -v lab-data:/data python:3.11-slim cat /data/x.txt      # prints: kept

# Bind mount: a host folder appears inside the container (PowerShell: ${PWD} is the current folder)
docker run --rm -v "${PWD}:/src:ro" python:3.11-slim ls /src
```

The `:ro` suffix mounts read-only. CodeGuardian uses a **named volume** called `work` for the `/work` sandbox where `repo-mcp` clones repositories and `analysis-mcp` scans them. It must not be a bind mount of your Windows filesystem: scanned code is untrusted, and you do not want a malicious repository's files landing in `C:\Users\...` (CLAUDE.md rule 4). Named volumes also perform much better than bind mounts on Windows.

---

## Level 2 · Working knowledge (intermediate)

### 2.1 A realistic Python service Dockerfile

This is the CodeGuardian pattern from CLAUDE.md and the `a2a-agent-service` skill, annotated line by line:

```dockerfile
FROM python:3.11-slim

# 1. Python behaviour inside containers
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 2. Dependencies first (cache-friendly)
COPY requirements.txt .
RUN pip install -r requirements.txt

# 3. Then code
COPY . .

# 4. Non-root user
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- `PYTHONDONTWRITEBYTECODE=1` stops Python writing `.pyc` files into the container's writable layer.
- `PYTHONUNBUFFERED=1` makes logs appear immediately in `docker logs`.
- `PIP_NO_CACHE_DIR=1` keeps pip's download cache out of the layer (smaller images).
- `useradd` plus `USER appuser`: the process no longer runs as root. If an attacker exploits the service, they are an unprivileged user inside the container, which limits what they can do to the container filesystem and makes a container escape harder. Azure Container Apps and many Kubernetes policies expect this.
- The `HEALTHCHECK` uses Python because `python:3.11-slim` has no `curl`. `urlopen` raises an exception for connection errors and non-2xx responses, which also produces a non-zero exit code.

### 2.2 The CodeGuardian packaging problem: the shared `common/` package

Every service imports `from common.models import Finding`. If you build with the service folder as the context (`docker build services/scanner_agent`), `common/` is outside the context and `COPY ../../common` is not allowed. There are three common solutions:

| Option | How | Trade-off |
|---|---|---|
| **Repo root as context**, Dockerfile in the service folder | `docker build -f services/scanner_agent/Dockerfile .` and `COPY common/ common/` | Simple and matches the repo layout. Needs a good root `.dockerignore`. **CodeGuardian uses this.** |
| Install the project as a package | `COPY pyproject.toml common/ ...` then `pip install .` | Clean imports, but every service image contains every package listed in `pyproject.toml` (`common*`, `services*` ...). |
| Publish `common` as a wheel to a private feed | `pip install codeguardian-common==0.3.1` | Best for many teams and repos; overkill for a capstone. |

With the repo root as context, keep the package structure intact inside the image so that imports work the same as on your laptop:

```
/app/common/...                       ← COPY common/ common/
/app/services/__init__.py             ← COPY services/__init__.py services/
/app/services/scanner_agent/...       ← COPY services/scanner_agent/ services/scanner_agent/
```

and start the app with the module path `services.scanner_agent.main:app`. The skill file's short form `uvicorn main:app` assumes the service folder is the working directory; using the full module path lets the same command work in the container and on your laptop (`uvicorn services.scanner_agent.main:app --port 8201`). Either is fine as long as you are consistent.

### 2.3 Build arguments, targets and platforms

```powershell
docker build -f services/scanner_agent/Dockerfile -t codeguardian/scanner-agent:dev .
docker build --build-arg PYTHON_VERSION=3.11 ...          # only if the Dockerfile declares ARG PYTHON_VERSION
docker build --platform linux/amd64 ...                    # force x86-64 (Azure Container Apps runs amd64)
docker build --no-cache ...                                # ignore the cache (e.g. to pick up base-image security fixes)
```

Multi-stage builds (several `FROM` lines, copying only the results into a small final stage) are the main technique for smaller and safer images. They are covered in Phase 12; you do not need them to get the stack running.

### 2.4 Docker networking

When you run containers with `docker run` and no options, they join the **default bridge network**. Containers on it can reach each other by IP address only, and IPs change on restart. Useless for service-to-service calls.

A **user-defined bridge network** adds an embedded DNS server: every container is reachable by its **container name** (and any aliases).

```powershell
docker network create labnet
docker run -d --name api --network labnet hello-api:dev
docker run --rm --network labnet python:3.11-slim python -c "import urllib.request; print(urllib.request.urlopen('http://api:8000/health').read())"
```

Expected output: `b'{"status":"ok"}'`. Note that the client used **`api:8000`**: the container name and the **container port**. It did not need `-p`. Published ports exist only for traffic coming from the host.

The `localhost` trap, drawn out:

```
 Windows host
 ┌──────────────────────────────────────────────────────────────────────┐
 │ browser / PowerShell ──▶ localhost:8201 ──(published port)──┐        │
 │                                                             │        │
 │  WSL 2 VM / Docker network "codeguardian"                   ▼        │
 │  ┌──────────────────────┐   http://scanner-agent:8000  ┌───────────┐ │
 │  │ orchestrator         │ ───────────────────────────▶ │ scanner-  │ │
 │  │ "localhost" = ITSELF │                              │ agent :8000│ │
 │  └──────────────────────┘                              └───────────┘ │
 └──────────────────────────────────────────────────────────────────────┘
```

Inside the orchestrator container, `localhost:8201` means "port 8201 of the orchestrator container", where nothing listens. That is why `.env.example` uses `http://localhost:8201` (correct when you run services directly on Windows) while Compose overrides it with `http://scanner-agent:8000` (correct inside the Compose network).

If a container needs to reach something running on your Windows host (for example a service you are debugging in VS Code), use the special name `host.docker.internal`, which Docker Desktop resolves to the host.

### 2.5 Docker Compose fundamentals

Typing nine `docker run` commands with the right networks, env vars, volumes and ports is error-prone. **Docker Compose** describes the whole application in one YAML file and manages it as a unit.

A minimal two-service file:

```yaml
# compose-lab/docker-compose.yml
name: lab

services:
  api:
    build: .                    # build from ./Dockerfile
    ports:
      - "127.0.0.1:8080:8000"   # bind on the host's loopback only
    environment:
      LOG_LEVEL: DEBUG
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"]
      interval: 5s
      timeout: 3s
      retries: 5
      start_period: 5s

  client:
    image: python:3.11-slim
    command: ["python", "-c", "import urllib.request; print(urllib.request.urlopen('http://api:8000/hello/compose').read())"]
    depends_on:
      api:
        condition: service_healthy
```

```powershell
docker compose up --build          # build, create network, start in dependency order, stream logs
```

Expected output: logs from both, ending with the client printing `b'{"message":"hello compose"}'` and exiting with code 0.

What Compose did for you:

1. Created a network called `lab_default`, so `api` is resolvable by service name.
2. Built the `api` image.
3. Started `api`, waited until its healthcheck passed, then started `client`.

Key Compose commands:

```powershell
docker compose up -d --build        # detached
docker compose ps                   # status and health of each service
docker compose logs -f api          # follow one service's logs
docker compose exec api bash        # shell in a running service
docker compose restart api
docker compose stop api             # stop one service (keep it)
docker compose up -d api            # start it again (rebuilds only if you add --build)
docker compose down                 # stop and remove containers and the network
docker compose down -v              # ...and named volumes (deletes data!)
docker compose config               # print the fully resolved file (great for debugging variables)
```

### 2.6 Compose keys you need

**`build`** can be a path or an object:

```yaml
build:
  context: .                                    # repo root
  dockerfile: services/scanner_agent/Dockerfile # relative to the context
```

**`image`** names the built image (or names an image to pull if there is no `build`).

**`ports`** use the same `host:container` order as `docker run -p`. Prefix with `127.0.0.1:` to avoid exposing the port to your local network.

**`environment`** and **`env_file`**:

```yaml
env_file:
  - .env                    # every KEY=value line becomes an env var in the container
environment:
  SCANNER_A2A_URL: http://scanner-agent:8000    # overrides the same key from env_file
```

The precedence matters: values in `environment:` win over values from `env_file:`. CodeGuardian relies on this to load your `.env` (endpoints, optional keys) and then override the service URLs for the container network.

Do not confuse `env_file:` (variables for the container) with the `.env` file that Compose itself reads from the project directory for **variable interpolation** in the YAML (`${TAG:-dev}`). Compose automatically reads `.env` in the project folder for `${...}` substitution. Same file, two uses.

**`depends_on`** controls start order. The short form (`depends_on: [api]`) only waits for the container to be **created**, not for the app inside to be ready. The long form with `condition: service_healthy` waits for the healthcheck to pass, which is what you want for "the orchestrator should not start before the agents answer `/health`".

**`healthcheck`** in Compose overrides the image's `HEALTHCHECK`. `start_period` is a grace period during which failures do not count.

**`networks`** defines named networks. Every service joins `default` unless you say otherwise.

**`volumes`** at the top level declares named volumes; at service level it mounts them.

**`profiles`** marks services that only start when their profile is requested:

```yaml
jaeger:
  image: jaegertracing/jaeger:2.23.0
  profiles: ["observability"]
```

```powershell
docker compose up -d                                   # jaeger not started
docker compose --profile observability up -d           # jaeger started too
```

**`x-` extension fields and YAML anchors** remove repetition. Any top-level key starting with `x-` is ignored by Compose, so you can define a block once and reuse it:

```yaml
x-service-defaults: &service-defaults
  env_file: [.env]
  restart: unless-stopped

services:
  a:
    <<: *service-defaults
    build: ./a
```

### 2.7 Rebuild loops and live reload

The edit → rebuild → restart loop for one service:

```powershell
docker compose up -d --build scanner-agent      # rebuild and recreate only this service
docker compose logs -f scanner-agent
```

Compose also has a `develop.watch` feature (`docker compose watch`) that syncs files into the container or rebuilds on change. It is convenient but optional; for this project the explicit rebuild is clearer.

A useful alternative while developing one agent: run the rest of the stack in Compose and the agent you are editing directly on Windows with `uvicorn --reload`, and point the orchestrator at `http://host.docker.internal:8201`.

---

## Level 3 · Production depth (advanced)

### 3.1 Security of images and containers

Senior engineers review a Dockerfile for these issues before anything else:

1. **Secrets in layers.** Never `COPY .env`, never `ARG GITHUB_TOKEN`, never `RUN echo $SECRET > file`. Build arguments and every layer are visible with `docker history` and by extracting the image. CodeGuardian images contain zero secrets; secrets arrive at run time (`env_file` locally, Key Vault secret references in Azure). Gitleaks in pre-commit catches secrets in git; a good `.dockerignore` keeps them out of the build context.
2. **Running as root.** Add a non-root user. Also avoid `chmod 777`.
3. **Unpinned dependencies.** `pip install fastapi` gets whatever is newest at build time, so two builds of the same commit can differ. Pin exact versions in each service's `requirements.txt` (`fastapi==0.115.6`), or use a lock file with hashes (Phase 12).
4. **Large attack surface.** Every package in the image is something that can have a CVE. `slim` bases are a good default; multi-stage builds remove compilers and build tools from the final image (Phase 12).
5. **Untrusted code execution.** `analysis-mcp` runs scanners over untrusted repositories. It must never execute the scanned code (no `pip install -r` of the scanned repo's requirements, no `python setup.py`), and in Compose it mounts the `work` volume **read-only**.

### 3.2 Resource limits and failure behaviour

Containers without limits can consume all of the WSL 2 VM's memory; one runaway Semgrep process then slows every service. Compose supports limits:

```yaml
analysis-mcp:
  deploy:
    resources:
      limits:
        cpus: "2.0"
        memory: 2g
```

When a container exceeds its memory limit the kernel kills it (exit code **137** = 128 + SIGKILL 9, often shown as `OOMKilled: true` in `docker inspect`). Know these exit codes:

| Exit code | Meaning |
|---|---|
| 0 | clean exit |
| 1 | the app raised an error (look at logs) |
| 125 | `docker run` itself failed (bad option) |
| 126 / 127 | command not executable / not found (typo in `CMD`, CRLF line endings in a script) |
| 137 | killed with SIGKILL (OOM, or `docker stop` timeout) |
| 143 | terminated by SIGTERM (normal stop) |

**Restart policies** (`restart: unless-stopped`) make Compose restart crashed containers. Be careful while running failure-injection tests: if you `docker compose stop scanner-agent` the policy does not restart it (you stopped it deliberately), but if you `docker kill` it, `unless-stopped` and `always` can bring it back and confuse your test. For the Phase 9 fail-closed test use `docker compose stop` or `docker compose pause`.

### 3.3 Graceful shutdown

When Compose or Container Apps stops a container it sends `SIGTERM` and waits (`stop_grace_period`, default 10 s) before `SIGKILL`. Uvicorn handles `SIGTERM` by refusing new connections and waiting for in-flight requests, as long as it is PID 1 (exec form). FastAPI lifespan handlers run on shutdown, which is where you close the httpx clients and the Cosmos client. A scanner task in progress when the container stops will be cut off; the orchestrator's timeout → retry → fail-closed logic (Skill 2) is what makes that safe.

### 3.4 Health: liveness versus readiness

A `/health` endpoint that always returns 200 tells you the process is alive (**liveness**). It does not tell you that the agent can do useful work (**readiness**): the MCP server it needs might be down. Two pragmatic rules for CodeGuardian:

- Keep `/health` cheap and dependency-free. If it calls Azure OpenAI, a short AOAI outage makes every container "unhealthy", Compose and Container Apps restart them in a loop, and you have turned a dependency hiccup into a full outage.
- Do dependency checks in the request path, with timeouts, and fail closed there.

Container Apps has separate liveness, readiness and startup probes (Phase 12). Locally, one `/health` is enough.

### 3.5 Performance on Windows

- Keep the repository inside the Windows filesystem if you edit it with Windows tools; just do not bind-mount it into containers for hot paths. Builds send the context once, which is fine.
- If builds are slow, check the context size first (`.dockerignore`), then the layer order.
- Give Docker Desktop enough memory (Settings → Resources, or `.wslconfig`). Nine Python services plus Semgrep need around 4–6 GB.
- BuildKit (the default builder) builds independent stages in parallel and supports cache mounts (`RUN --mount=type=cache,target=/root/.cache/pip pip install ...`), which make dependency installation fast without bloating layers.

### 3.6 Testing containers

- **Build in CI** on every PR: `docker build` failures are cheap to catch early.
- **Smoke test**: start the stack with `docker compose up -d --wait` (waits until all services with healthchecks are healthy and returns non-zero if one fails) and hit the orchestrator's `/health`.
- **Scan the images** for known CVEs (Docker Scout, Trivy, or Defender for Cloud on ACR in Azure; Phase 12–13).
- **Lint the Dockerfile** with Hadolint if you want automated reviews of the issues in 3.1.

### 3.7 Cost

Locally, containers are free but compete for RAM and CPU. In Azure Container Apps, each running replica costs money per vCPU-second and GiB-second. Small images start faster, which matters when apps scale from zero. A 1.5 GB image with build tools and test data costs real time on every cold start.

---

## Level 4 · Applying it in CodeGuardian

In this section you build the container layer of Phase 9. The A2A code inside each service comes from [Skill 2](phase9_skill2_a2a_protocol.md); here you only need each service to expose a FastAPI `app` with `GET /health`.

### 4.1 The port scheme

`.env.example` defines the local ports:

| Service | Folder | Host port | Container port | URL inside Compose |
|---|---|---|---|---|
| orchestrator | `services/orchestrator/` | 8000 | 8000 | `http://orchestrator:8000` |
| repo-mcp | `mcp_servers/repo_mcp/` | 8101 | 8000 | `http://repo-mcp:8000/mcp` |
| analysis-mcp | `mcp_servers/analysis_mcp/` | 8102 | 8000 | `http://analysis-mcp:8000/mcp` |
| github-mcp | `mcp_servers/github_mcp/` | 8103 | 8000 | `http://github-mcp:8000/mcp` |
| scanner-agent | `services/scanner_agent/` | 8201 | 8000 | `http://scanner-agent:8000` |
| validator-agent | `services/validator_agent/` | 8202 | 8000 | `http://validator-agent:8000` |
| report-agent | `services/report_agent/` | 8203 | 8000 | `http://report-agent:8000` |
| report-validator-agent | `services/report_validator_agent/` | 8204 | 8000 | `http://report-validator-agent:8000` |
| pr-gate-agent | `services/pr_gate_agent/` | 8205 | 8000 | `http://pr-gate-agent:8000` |

Every container listens on **8000** (the CLAUDE.md Dockerfile convention, and the `--target-port 8000` used in Phase 12). The distinct host ports let you run any subset directly on Windows, or publish them from Compose for debugging, without collisions.

### 4.2 The root `.dockerignore` (you will build this)

Because every image is built with the repository root as context, one root `.dockerignore` protects all of them. Create `.dockerignore` in the repository root:

```text
# --- never send secrets to the build engine ---
.env
.env.*
!.env.example
*.pem
*.key
infra/.deploy.env

# --- local tooling and caches ---
.venv/
.git/
.github/
__pycache__/
*.py[cod]
.pytest_cache/
.ruff_cache/
.mypy_cache/
.vscode/
.idea/

# --- not needed in any image ---
docs/
study/
tests/
evaluation/
*.docx
reports_out/
/work/
```

`evaluation/seeded_repo` is deliberately vulnerable code; it has no business in a runtime image. `tests/` are run in CI, not in containers.

### 4.3 One Dockerfile per agent service (you will build this)

`services/scanner_agent/Dockerfile`:

```dockerfile
# Build from the repository root:
#   docker build -f services/scanner_agent/Dockerfile -t codeguardian/scanner-agent:dev .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first so code edits do not reinstall packages
COPY services/scanner_agent/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# Shared package, then this service only (keep the package layout)
COPY common/ common/
COPY services/__init__.py services/__init__.py
COPY services/scanner_agent/ services/scanner_agent/

RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"

CMD ["uvicorn", "services.scanner_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

`services/scanner_agent/requirements.txt` holds the **pinned** dependencies for this service only. Start from the root `requirements.txt`, keep only what the scanner imports, and pin what you have tested (`pip freeze` in your venv shows the exact versions; `pip show a2a-sdk` for one package). An illustrative shape (check the versions you actually install):

```text
# services/scanner_agent/requirements.txt  (versions illustrative: pin what you tested)
pydantic==2.10.4
pydantic-settings==2.7.1
fastapi==0.115.6
uvicorn[standard]==0.34.0
httpx==0.28.1
a2a-sdk[http-server]==1.4.1
langchain-openai==0.3.0
langchain-mcp-adapters==0.1.0
azure-identity==1.19.0
azure-search-documents==11.5.2
opentelemetry-instrumentation-fastapi==0.50b0
opentelemetry-instrumentation-httpx==0.50b0
opentelemetry-exporter-otlp==1.29.0
```

The other four agents and the orchestrator use the same Dockerfile with three substitutions: the requirements path, the service folder and the module in `CMD`. For example, `services/pr_gate_agent/Dockerfile` copies `services/pr_gate_agent/` and runs `services.pr_gate_agent.main:app`. The orchestrator's `CMD` is `services.orchestrator.main:app`.

Before writing nine near-identical files you may be tempted to write one parametrised Dockerfile with `ARG SERVICE`. It works, but CLAUDE.md and the project document ask for one Dockerfile per service because services diverge over time (the report agent needs PDF fonts, the analysis MCP needs scanner binaries). Keep them separate; they are short.

### 4.4 MCP server Dockerfiles (you will build this)

The MCP servers follow the same pattern. Two differences matter.

**Bind to `0.0.0.0`.** FastMCP's streamable HTTP server defaults to `127.0.0.1:8000`. Inside a container that makes it unreachable. In each `server.py`, read host and port from the environment:

```python
# mcp_servers/repo_mcp/server.py (excerpt; version-sensitive: check `pip show mcp`)
import os

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

mcp = FastMCP(
    "repo-mcp",
    host=os.getenv("MCP_HOST", "127.0.0.1"),
    port=int(os.getenv("MCP_PORT", "8101")),
)


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


# ... @mcp.tool() definitions from Phase 3 ...

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
```

> **Version note.** The `host`/`port` constructor settings and `custom_route` exist in recent releases of the official `mcp` package's FastMCP. If your version differs, check the MCP Python SDK README for how to set the bind address and add a plain HTTP route (or mount the MCP app into a FastAPI app that has its own `/health`).

The Dockerfile sets `ENV MCP_HOST=0.0.0.0 MCP_PORT=8000` and runs `CMD ["python", "-m", "mcp_servers.repo_mcp.server"]`.

**The analysis image bundles the scanners.** Semgrep, Bandit, pip-audit and Ruff are pip packages and go in `mcp_servers/analysis_mcp/requirements.txt`. Gitleaks is a Go binary: download a pinned release in the Dockerfile and verify its checksum. Phase 12 shows that hardened version; for local work a pinned `RUN` step that downloads the official release archive for `linux_x64`, checks the published SHA-256 and extracts it to `/usr/local/bin` is enough.

`repo-mcp` and `analysis-mcp` both need `/work`. Create it in the image and give it to `appuser`:

```dockerfile
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /work && chown -R appuser /app /work
USER appuser
```

Use the **same UID** (10001) in both images so files cloned by `repo-mcp` are readable by `analysis-mcp` on the shared volume.

### 4.5 The `docker-compose.yml` (you will build this)

Create `docker-compose.yml` in the repository root:

```yaml
# docker-compose.yml: run the whole CodeGuardian stack locally
#   docker compose up --build
#   docker compose --profile observability up --build     (adds Jaeger for traces)
name: codeguardian

x-python-service: &python-service
  env_file:
    - .env                       # your local endpoints and optional keys (gitignored)
  restart: unless-stopped
  networks: [codeguardian]
  healthcheck:
    test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"]
    interval: 10s
    timeout: 3s
    retries: 5
    start_period: 20s

# Service URLs as seen from INSIDE the Compose network.
# These override the localhost:81xx / 82xx values from .env.
x-internal-urls: &internal-urls
  REPO_MCP_URL: http://repo-mcp:8000/mcp
  ANALYSIS_MCP_URL: http://analysis-mcp:8000/mcp
  GITHUB_MCP_URL: http://github-mcp:8000/mcp
  SCANNER_A2A_URL: http://scanner-agent:8000
  VALIDATOR_A2A_URL: http://validator-agent:8000
  REPORT_A2A_URL: http://report-agent:8000
  REPORT_VALIDATOR_A2A_URL: http://report-validator-agent:8000
  PRGATE_A2A_URL: http://pr-gate-agent:8000
  OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4317

services:
  # ---------------------------------------------------------------- MCP servers
  repo-mcp:
    <<: *python-service
    build:
      context: .
      dockerfile: mcp_servers/repo_mcp/Dockerfile
    image: codeguardian/repo-mcp:${TAG:-dev}
    ports: ["127.0.0.1:8101:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: repo-mcp
    volumes:
      - work:/work                       # read-write: clones land here

  analysis-mcp:
    <<: *python-service
    build:
      context: .
      dockerfile: mcp_servers/analysis_mcp/Dockerfile
    image: codeguardian/analysis-mcp:${TAG:-dev}
    ports: ["127.0.0.1:8102:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: analysis-mcp
    volumes:
      - work:/work:ro                    # read-only: scanners never modify the repo
    deploy:
      resources:
        limits: {cpus: "2.0", memory: 2g}

  github-mcp:
    <<: *python-service
    build:
      context: .
      dockerfile: mcp_servers/github_mcp/Dockerfile
    image: codeguardian/github-mcp:${TAG:-dev}
    ports: ["127.0.0.1:8103:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: github-mcp
      GITHUB_PRIVATE_KEY_PATH: /run/secrets/github_app_key
    secrets:
      - github_app_key

  # ---------------------------------------------------------------- A2A agents
  scanner-agent:
    <<: *python-service
    build:
      context: .
      dockerfile: services/scanner_agent/Dockerfile
    image: codeguardian/scanner-agent:${TAG:-dev}
    ports: ["127.0.0.1:8201:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: scanner-agent
      A2A_PUBLIC_URL: http://scanner-agent:8000
    depends_on:
      repo-mcp: {condition: service_healthy}
      analysis-mcp: {condition: service_healthy}

  validator-agent:
    <<: *python-service
    build:
      context: .
      dockerfile: services/validator_agent/Dockerfile
    image: codeguardian/validator-agent:${TAG:-dev}
    ports: ["127.0.0.1:8202:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: validator-agent
      A2A_PUBLIC_URL: http://validator-agent:8000
    depends_on:
      repo-mcp: {condition: service_healthy}

  report-agent:
    <<: *python-service
    build:
      context: .
      dockerfile: services/report_agent/Dockerfile
    image: codeguardian/report-agent:${TAG:-dev}
    ports: ["127.0.0.1:8203:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: report-agent
      A2A_PUBLIC_URL: http://report-agent:8000

  report-validator-agent:
    <<: *python-service
    build:
      context: .
      dockerfile: services/report_validator_agent/Dockerfile
    image: codeguardian/report-validator-agent:${TAG:-dev}
    ports: ["127.0.0.1:8204:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: report-validator-agent
      A2A_PUBLIC_URL: http://report-validator-agent:8000
    depends_on:
      repo-mcp: {condition: service_healthy}

  pr-gate-agent:
    <<: *python-service
    build:
      context: .
      dockerfile: services/pr_gate_agent/Dockerfile
    image: codeguardian/pr-gate-agent:${TAG:-dev}
    ports: ["127.0.0.1:8205:8000"]
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: pr-gate-agent
      A2A_PUBLIC_URL: http://pr-gate-agent:8000
    depends_on:
      github-mcp: {condition: service_healthy}

  # ---------------------------------------------------------------- entry point
  orchestrator:
    <<: *python-service
    build:
      context: .
      dockerfile: services/orchestrator/Dockerfile
    image: codeguardian/orchestrator:${TAG:-dev}
    ports: ["127.0.0.1:8000:8000"]       # the only service you call from outside
    environment:
      <<: *internal-urls
      OTEL_SERVICE_NAME: orchestrator
    depends_on:
      scanner-agent: {condition: service_healthy}
      validator-agent: {condition: service_healthy}
      report-agent: {condition: service_healthy}
      report-validator-agent: {condition: service_healthy}
      pr-gate-agent: {condition: service_healthy}
      github-mcp: {condition: service_healthy}

  # ---------------------------------------------------------------- optional tracing UI
  jaeger:
    image: jaegertracing/jaeger:2.23.0     # pin the tag you tested
    profiles: ["observability"]
    networks: [codeguardian]
    ports:
      - "127.0.0.1:16686:16686"           # Jaeger UI
      - "127.0.0.1:4317:4317"             # OTLP gRPC (for services running on the host)

networks:
  codeguardian: {}

volumes:
  work: {}

secrets:
  github_app_key:
    file: ${GITHUB_PRIVATE_KEY_PATH:?set GITHUB_PRIVATE_KEY_PATH in .env}
```

Walk through the design decisions:

1. **`x-python-service` and `x-internal-urls`** hold the shared settings once. `<<: *python-service` merges the block into each service. Note that when a service defines its own `environment:` mapping that starts with `<<: *internal-urls`, the anchor's keys and the service-specific keys are merged.
2. **`env_file: .env` then `environment:`**: your `.env` supplies endpoints (`AOAI_ENDPOINT`, `SEARCH_ENDPOINT`, `COSMOS_ENDPOINT` ...), budgets and optional keys; `environment:` overrides the service URLs for the container network.
3. **Ports bound to `127.0.0.1`**: publishing all nine ports is handy for debugging (MCP Inspector against `localhost:8101`, a direct A2A call to `localhost:8201`), but binding to loopback means nobody on your Wi-Fi can call your agents. In Azure only the orchestrator has external ingress (CLAUDE.md rule 9); the closest local equivalent is to remove the `ports:` lines of every service except the orchestrator once things work.
4. **`depends_on` with `service_healthy`** starts MCP servers first, then agents, then the orchestrator, each only once its dependencies answer `/health`.
5. **The `work` volume** is shared: read-write in `repo-mcp`, read-only in `analysis-mcp`.
6. **The GitHub App private key** is mounted as a Compose **secret**: a file that appears at `/run/secrets/github_app_key` in the `github-mcp` container only. It is never in the image, never in an environment variable and never in other containers. `${GITHUB_PRIVATE_KEY_PATH:?...}` makes Compose fail with a clear message if the variable is missing. Until you create the GitHub App in Phase 10, comment out the `secrets:` blocks (or point the variable at an empty dummy file outside the repo).
7. **`A2A_PUBLIC_URL`** tells each agent which URL to advertise in its agent card. Skill 2 explains why the card must contain a URL that the **caller** can reach.
8. **Jaeger in a profile**: tracing (Skill 3) is optional at first, so it only starts with `--profile observability`. Without Jaeger, the OTLP exporter logs connection warnings; Skill 3 shows how to switch the exporter off.

### 4.6 Azure credentials inside containers

On Windows, `DefaultAzureCredential` finds your `az login` session through `AzureCliCredential`, which shells out to the `az` executable. **Containers have no `az` and no access to your login cache**, so inside Compose the CLI credential fails. You have three options for local Compose runs:

| Option | How | Verdict |
|---|---|---|
| **Use the optional keys in `.env`** | Fill `AOAI_API_KEY`, `SEARCH_API_KEY`, `COSMOS_KEY`, `STORAGE_CONNECTION_STRING` in your local `.env`; `common/azure_clients.py` uses a key when one is set | Simplest for local Compose. Keys stay in your gitignored `.env` and in container env vars on your machine only. |
| Run the service on Windows instead | Stop that one service in Compose and run `uvicorn ... --port 82xx` on the host where `az login` works | Best for the service you are debugging. |
| Service principal environment variables | `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` (picked up by `EnvironmentCredential`) | Works, but creates another long-lived secret to protect. Avoid for this project. |

Do **not** mount your `%USERPROFILE%\.azure` folder into containers: it exposes your personal refresh tokens to every process in them, including the one scanning untrusted code. In Azure Container Apps the problem disappears: the containers use the managed identity `id-codeguard` and no keys at all.

### 4.7 Bring the stack up

```powershell
# one-time
Copy-Item .env.example .env          # if you have not already; fill in endpoints and optional keys

# build and start everything, wait until all healthchecks pass
docker compose up -d --build --wait
docker compose ps
```

Expected `docker compose ps` output: nine services with `STATUS` like `Up 40 seconds (healthy)`.

Smoke test from PowerShell:

```powershell
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod http://localhost:8201/.well-known/agent-card.json | Select-Object name, version
```

Then from inside the network (this proves service DNS works):

```powershell
docker compose exec orchestrator python -c "import urllib.request; print(urllib.request.urlopen('http://scanner-agent:8000/health').read())"
```

Start a full scan through the orchestrator API you built in Phase 8 (`POST /scans`) and follow all logs, filtered on one `scan_id`:

```powershell
docker compose logs -f --no-log-prefix | Select-String '"scan_id": "<your-scan-id>"'
```

Because `common/logging.py` writes one JSON object per line with `scan_id`, a single filter follows the scan through every container. Skill 3 adds traces on top.

### 4.8 The failure-injection drill (preview)

The Phase 9 checkpoint requires: stop one agent and confirm timeout → retry once → fail closed. The container side is:

```powershell
docker compose stop validator-agent        # connection refused: fast failure path
# ... start a scan, observe the orchestrator log: attempt 1 failed, attempt 2 failed, routed to fail ...
docker compose start validator-agent

docker compose pause validator-agent       # process frozen: connections hang -> TIMEOUT path
# ... start a scan, observe the timeout ...
docker compose unpause validator-agent
```

`stop` and `pause` exercise two different failure modes (refused connection versus hang). Skill 2 implements the client logic and Skill 3 turns the drill into an automated test.

---

## Hands-on exercises

### Exercise 1 (warm-up): read an image

**Goal:** pull `python:3.11-slim` and answer: which OS is it based on, which user does it run as by default, what is its default `CMD`, and how many layers does it have?

**Hints:** `docker image inspect`, `docker history`, `docker run --rm python:3.11-slim cat /etc/os-release`.

**You're done when** you can state all four answers and explain why "root by default" is a problem for CodeGuardian.

<details><summary>Solution sketch</summary>

```powershell
docker run --rm python:3.11-slim cat /etc/os-release        # Debian (bookworm or trixie depending on the date)
docker image inspect python:3.11-slim --format "{{.Config.User}} | {{.Config.Cmd}}"   # empty user = root | [python3]
docker history python:3.11-slim                              # count rows with non-zero size
```
An empty `User` means root. If a CodeGuardian service running as root is compromised (for example through a malicious repository parsed by a scanner), the attacker can modify anything in the container and has more kernel attack surface. Hence `USER appuser`.
</details>

### Exercise 2: cache-friendly Dockerfile

**Goal:** in your `docker-lab`, write the Dockerfile in the wrong order (`COPY . .` before `pip install`), time two rebuilds after editing `app.py`, then fix the order and time again.

**Hints:** `Measure-Command { docker build -t hello-api:dev . }`.

**You're done when** the fixed version rebuilds in a few seconds and the build output shows `CACHED` for the `pip install` step.

<details><summary>Solution sketch</summary>

The wrong order invalidates the cache at `COPY . .` on every code change, so `pip install` reruns. Moving `COPY requirements.txt .` and `RUN pip install` above `COPY app.py .` keeps the install layer cached until `requirements.txt` changes.
</details>

### Exercise 3: prove `.dockerignore` works

**Goal:** create a fake `.env` containing `AOAI_API_KEY=<not-a-real-key>` and a dummy `test.pem` in `docker-lab`, add `COPY . .` to the Dockerfile, and show that neither file is in the image.

**Hints:** `docker run --rm hello-api:dev ls -la /app`.

**You're done when** the listing shows no `.env` and no `.pem`, and removing the `.dockerignore` lines makes them appear (then put the lines back).

<details><summary>Solution sketch</summary>

With `.env` and `*.pem` in `.dockerignore` they are never sent in the build context, so `COPY . .` cannot copy them. Without the ignore file, they appear in `/app` and in a layer that `docker save` would expose, even if a later `RUN rm` deletes them.
</details>

### Exercise 4: networking by name

**Goal:** run two containers on a user-defined network: your `hello-api` named `api` and a client that calls `http://api:8000/health`. Then show that the same call with `http://localhost:8000` fails from the client.

**You're done when** you can explain both outcomes in one sentence each.

<details><summary>Solution sketch</summary>

```powershell
docker network create labnet
docker run -d --name api --network labnet hello-api:dev
docker run --rm --network labnet python:3.11-slim python -c "import urllib.request;print(urllib.request.urlopen('http://api:8000/health').read())"
docker run --rm --network labnet python:3.11-slim python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health').read())"   # ConnectionRefusedError
```
The embedded DNS of a user-defined network resolves `api` to the API container. `localhost` in the client container is the client itself, where nothing listens on 8000.
</details>

### Exercise 5: health-gated start order

**Goal:** write a Compose file where `client` must not start until `api` is healthy. Make `api` slow to start (`command: ["sh", "-c", "sleep 15 && uvicorn app:app --host 0.0.0.0 --port 8000"]`) and confirm `client` waits.

**You're done when** `docker compose up` shows `api` turning healthy before `client` starts, and switching to short-form `depends_on: [api]` makes `client` fail with a connection error.

<details><summary>Solution sketch</summary>

Use the healthcheck and `depends_on: {api: {condition: service_healthy}}` from section 2.5, with `start_period: 20s` so the 15-second sleep is not counted as failures. With the short form, Compose starts `client` as soon as the `api` container exists, before uvicorn listens.
</details>

### Exercise 6 (project): containerise the scanner agent

**Goal:** write `services/scanner_agent/Dockerfile` and `services/scanner_agent/requirements.txt` as in section 4.3, build it from the repo root and run it alone.

**Hints:** `docker build -f services/scanner_agent/Dockerfile -t codeguardian/scanner-agent:dev .` then `docker run --rm -p 127.0.0.1:8201:8000 --env-file .env codeguardian/scanner-agent:dev`.

**You're done when** `Invoke-RestMethod http://localhost:8201/health` returns `ok`, `docker exec <id> whoami` prints `appuser`, `docker exec <id> ls -a /app` shows no `.env`, `.venv` or `tests`, and `docker inspect` shows the container as `healthy`.

<details><summary>Solution sketch</summary>

If the container exits immediately, run `docker logs <id>`. Typical causes: `ModuleNotFoundError: common` (you did not copy `common/` or used the wrong module path in `CMD`), `ModuleNotFoundError: services` (missing `services/__init__.py` copy) or a missing package in the service's `requirements.txt`.
</details>

### Exercise 7 (project): the full stack

**Goal:** write the root `.dockerignore` and `docker-compose.yml` from Level 4 and start all nine services.

**You're done when** `docker compose up -d --build --wait` returns exit code 0, `docker compose ps` shows nine healthy services, the orchestrator can reach `http://scanner-agent:8000/health` from inside the network, and a `POST /scans` request produces JSON log lines with the same `scan_id` in at least four containers.

<details><summary>Solution sketch</summary>

Build incrementally: start with the three MCP servers (`docker compose up -d --build repo-mcp analysis-mcp github-mcp`), then add agents one by one. `docker compose config` shows the merged environment for each service and quickly reveals a wrong URL override. If `github-mcp` fails because of the secret file, temporarily comment out its `secrets:` until Phase 10.
</details>

### Exercise 8 (stretch): stop versus pause

**Goal:** with the stack running, compare how the orchestrator's HTTP call to the validator fails when the validator is stopped versus paused.

**You're done when** you can show one log line with a connection error (stop) and one with a timeout (pause), and explain why the timeout case takes longer.

<details><summary>Solution sketch</summary>

A stopped container has no process and no IP, so the TCP connection is refused (or the name fails to resolve) almost instantly. A paused container still holds its IP and the kernel accepts the TCP handshake into the listen backlog, but the frozen process never answers, so the client waits until its read timeout. Your client must handle both (Skill 2).
</details>

---

## Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `curl localhost:8201` gives "connection reset" or "empty reply", container is running | App bound to `127.0.0.1` inside the container | Start uvicorn / FastMCP with host `0.0.0.0` |
| Orchestrator log: `ConnectError ... localhost:8201` | Using host URLs inside Compose | Override `*_A2A_URL` / `*_MCP_URL` with service names in `environment:` |
| `ModuleNotFoundError: No module named 'common'` | Build context is the service folder, or `common/` not copied | Build from repo root with `-f`; `COPY common/ common/` |
| Build takes minutes and context is hundreds of MB | No or wrong `.dockerignore` (`.venv`, `.git` sent) | Add the root `.dockerignore`; check "transferring context" size |
| `pip install` reruns on every code change | `COPY . .` before `RUN pip install` | Copy `requirements.txt` first, then install, then copy code |
| Container `unhealthy` but app works from host | Healthcheck uses `curl` (not in slim) or wrong port | Use the Python `urllib` healthcheck against port 8000 |
| Container exits with code 127, `exec format error` or `/bin/sh^M` | Shell script with Windows CRLF line endings, or wrong architecture | Save scripts with LF (`.gitattributes`: `*.sh text eol=lf`); build `--platform linux/amd64` |
| Exit code 137 under load | Out of memory | Raise Docker Desktop memory, add limits, reduce Semgrep parallelism |
| `DefaultAzureCredential failed ... AzureCliCredential` inside a container | No `az` in the container | Use optional keys in `.env` locally, or run that service on the host |
| `docker compose up` fails: `required variable GITHUB_PRIVATE_KEY_PATH is missing` | `${VAR:?}` guard on the secret file | Set the path in `.env` or comment out the secret until Phase 10 |
| Logs appear late or not at all | Python output buffering | `ENV PYTHONUNBUFFERED=1` |
| Container ignores `docker stop` for 10 s then dies | Shell-form `CMD`, so `sh` is PID 1 and swallows SIGTERM | Use exec-form JSON array |
| `port is already allocated` | Something on Windows already uses the port (often a local uvicorn you forgot) | Stop it, or change the host side of the mapping |
| Changes to code not visible after `docker compose up` | Image not rebuilt | `docker compose up -d --build <service>` |

---

## Self-check quiz

1. What is the difference between an image and a container?
2. Does `EXPOSE 8000` make a port reachable from your Windows browser? What does?
3. Why does the Dockerfile copy `requirements.txt` and run `pip install` before copying the code?
4. A teammate adds `RUN rm .env` after `COPY . .`. Is the secret gone from the image?
5. Why must CodeGuardian services use the exec form of `CMD`?
6. Inside the orchestrator container, what does `http://localhost:8201` point to?
7. What does `depends_on` without a condition wait for?
8. In Compose, if `.env` (via `env_file`) and `environment:` both set `SCANNER_A2A_URL`, which wins?
9. Why is the `work` volume mounted read-only in `analysis-mcp`?
10. Why does `DefaultAzureCredential` work on your laptop but not inside a Compose container?
11. What do exit codes 137 and 143 mean?
12. Why are host ports bound to `127.0.0.1` in the CodeGuardian Compose file?
13. What is a Compose profile and why is Jaeger in one?

<details><summary>Answers</summary>

1. An image is an immutable, layered template (filesystem plus metadata such as `CMD`, `ENV`, `USER`); a container is a running (or stopped) instance of an image with its own writable layer and process.
2. No. `EXPOSE` is documentation. Publishing with `docker run -p host:container` or Compose `ports:` makes it reachable from the host.
3. To use the layer cache: dependency installation is slow and changes rarely; code changes often. Copying code first would invalidate the install layer on every edit.
4. No. The file remains in the earlier layer created by `COPY` and can be extracted. The only fix is to never copy it in (`.dockerignore`).
5. With the shell form, `/bin/sh` is PID 1 and does not forward `SIGTERM`, so uvicorn never shuts down gracefully and is killed after the grace period.
6. The orchestrator container itself, where nothing listens on 8201. Other containers are reached by service name, for example `http://scanner-agent:8000`.
7. Only for the dependency's container to be created/started, not for the app to be ready. Use `condition: service_healthy` to wait for the healthcheck.
8. `environment:` wins.
9. Scanners must never modify the untrusted repository, and a compromised scanner process should not be able to tamper with the files other agents will read (least privilege).
10. On the laptop it uses `AzureCliCredential`, which calls the `az` executable and your login cache. Containers have neither.
11. 137 = killed by SIGKILL (often OOM, or a stop timeout). 143 = terminated by SIGTERM (normal graceful stop).
12. So the services are not reachable from other machines on your network. Only the orchestrator would be public in Azure; locally you keep everything on loopback.
13. A profile groups optional services that start only when the profile is activated (`--profile observability`). Jaeger is useful for tracing but not needed for every run.
</details>

---

## Interview / design-review questions

**Q1. Your team proposes one shared Dockerfile with `ARG SERVICE` for all nine services. What are the pros and cons, and what do you decide for CodeGuardian?**

<details><summary>Model answer</summary>

Pros: one place to fix base-image or hardening changes, guaranteed consistency, less copy-paste. Cons: services diverge (analysis-mcp needs scanner binaries, report-agent may need fonts or a PDF engine), conditional logic creeps into the Dockerfile, every service's image may end up with the union of dependencies, and the build arg makes it less obvious what is in a given image. For CodeGuardian the project rules say one Dockerfile per service; I would keep separate files but extract the shared conventions into a documented template and a CI check (for example Hadolint plus a script that asserts every Dockerfile has `USER`, `HEALTHCHECK` and exec-form `CMD`). If the team grows, a shared base image (`codeguardian/python-base`) with the common hardening is a good middle ground.
</details>

**Q2. How do you make sure no secret ever ends up in a CodeGuardian image, and how would you detect it if one did?**

<details><summary>Model answer</summary>

Prevention: secrets are never build inputs (no `ARG`/`ENV` secrets, no `COPY` of `.env` or `.pem`), the root `.dockerignore` excludes secret files, pre-commit Gitleaks blocks them from git, and runtime secrets come from Key Vault secret references (Azure) or Compose secrets/`env_file` (local). Detection: run a secret scanner over the built image filesystem in CI (Gitleaks or Trivy can scan an exported image), inspect `docker history --no-trunc` for suspicious `ARG`/`ENV`, and enable registry scanning in ACR/Defender. If a secret did ship, rotate it immediately; deleting the image tag is not enough because pulled copies and layers may exist elsewhere.
</details>

**Q3. Why is a `/health` endpoint that checks Azure OpenAI a bad idea for the container healthcheck?**

<details><summary>Model answer</summary>

The container healthcheck decides restarts and routing. Coupling it to an external dependency turns a dependency outage (AOAI throttling or a brief regional issue) into restarts of every container, which loses in-flight work and can create a restart storm, while the restarted containers still cannot reach AOAI. Liveness should test only the process itself. Dependency failures should be handled in the request path with timeouts and fail-closed behaviour, and possibly surfaced through a separate readiness probe that removes the replica from load balancing without restarting it.
</details>

**Q4. The analysis-mcp container runs third-party scanners over untrusted repositories. What container-level controls do you add?**

<details><summary>Model answer</summary>

Non-root user with a fixed UID; read-only mount of the repository volume; no secrets in its environment (it needs none); resource limits (CPU, memory, and per-scan timeouts in code) so a pathological file cannot starve the host; no execution of repository code (scanners only parse); minimal image (no compilers, no shell utilities it does not need); ideally a read-only root filesystem with a small writable `/tmp`; and network egress restricted to what the scanners need (pip-audit needs the vulnerability database, so egress cannot be fully closed, but it can be limited in Azure with network rules). In Compose you can add `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]` and `security_opt: ["no-new-privileges:true"]`.
</details>

**Q5. A developer says "Compose works, so Container Apps will work." What differs between the two that can break the system?**

<details><summary>Model answer</summary>

Service discovery (Compose DNS names versus Container Apps internal FQDNs or app names, and HTTPS with ingress on port 443 versus plain HTTP on 8000), ingress (Compose publishes ports; Container Apps has external versus internal ingress and a target port), identity (keys in `.env` locally versus managed identity, so RBAC gaps only appear in Azure), secrets (env file versus Key Vault secret references), volumes (a shared named volume versus Azure Files or per-replica ephemeral storage, which matters for the `/work` sharing between repo-mcp and analysis-mcp), scaling (one replica versus several, which breaks in-memory state such as a delivery-id dedup cache), CPU architecture (an ARM laptop building ARM images) and health probes (one Docker healthcheck versus liveness/readiness/startup probes). Each needs an explicit design decision in Phase 12.
</details>

**Q6. How would you make the local stack start faster and use less memory without changing the architecture?**

<details><summary>Model answer</summary>

Use BuildKit cache mounts for pip, order layers well, and build only the service you changed (`up --build <service>`). Share a base image layer across services so pulls and storage are deduplicated. Run only what the current task needs (profiles for PR-gate services versus full-scan services). Run uvicorn with one worker locally. Set memory limits so one service cannot balloon. Remove unused heavy dependencies from each service's requirements (only the scanner needs the RAG client, only the report agent needs PDF tooling).
</details>

---

## Glossary

| Term | Meaning |
|---|---|
| Image | Immutable, layered filesystem plus metadata; the template for containers |
| Container | A running (or stopped) instance of an image: an isolated process with a writable layer |
| Layer | The filesystem diff produced by one `RUN`/`COPY`/`ADD` instruction; content-addressed and shared |
| Build context | The set of files sent to the build engine; the only files `COPY` can read |
| `.dockerignore` | File in the context root listing paths to exclude from the context |
| Tag | Movable human-readable label for an image (`3.11-slim`, a git SHA) |
| Digest | Immutable content hash identifying an exact image (`@sha256:...`) |
| Registry | Server that stores images (Docker Hub, Azure Container Registry) |
| Exec form | JSON-array form of `CMD`/`ENTRYPOINT`; the process runs as PID 1 and receives signals |
| PID 1 | The first process in a container; receives stop signals |
| Bridge network | Virtual network for containers; user-defined bridges provide DNS by container/service name |
| Published port | A host port forwarded to a container port (`-p host:container`) |
| Named volume | Docker-managed persistent storage, mountable into containers |
| Bind mount | A host directory mounted into a container |
| Healthcheck | A command Docker runs periodically to mark a container healthy or unhealthy |
| Docker Compose | Tool and YAML format to define and run multi-container applications |
| Profile | Compose label that makes a service start only when requested |
| WSL 2 | Windows Subsystem for Linux; hosts the Linux VM where Docker Desktop runs containers |
| OOM kill | The kernel killing a process that exceeds its memory limit (exit code 137) |

---

## Further reading

- Docker documentation home: https://docs.docker.com/
- Dockerfile reference: https://docs.docker.com/reference/dockerfile/
- Build best practices: https://docs.docker.com/build/building/best-practices/
- Build context and `.dockerignore`: https://docs.docker.com/build/concepts/context/
- Docker networking overview: https://docs.docker.com/engine/network/
- Docker Compose documentation: https://docs.docker.com/compose/
- Compose file reference: https://docs.docker.com/reference/compose-file/
- Docker Desktop WSL 2 backend: https://docs.docker.com/desktop/features/wsl/
- Official Python image: https://hub.docker.com/_/python
- MCP Python SDK (FastMCP host/port and custom routes): https://github.com/modelcontextprotocol/python-sdk

---

## Next step

Your services now run as containers that can find each other by name. Next you make them talk a real agent protocol: **[Phase 9 · Skill 2: The A2A protocol](phase9_skill2_a2a_protocol.md)**.
