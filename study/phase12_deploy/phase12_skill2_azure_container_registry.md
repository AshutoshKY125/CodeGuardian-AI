# Phase 12 · Skill 2: Azure Container Registry (ACR)

| | |
|---|---|
| **Used in CodeGuardian** | Phase 1 created the registry `acrcodeguard<suffix>` (Basic SKU, admin user disabled) in `infra/provision.sh`. Phase 12 builds all nine images into it with `az acr build`, tagged with the Git commit, and Container Apps pulls them with the managed identity `id-codeguard` (role **AcrPull**). Scripts: `infra/build_images.sh` (you will build this) and the CI pipeline in Skill 4. |
| **Prerequisites** | [Phase 12 · Skill 1 · Production Dockerfiles](phase12_skill1_production_dockerfiles.md), [Phase 1 · Skill 1 · Azure fundamentals and CLI](../phase01_azure_foundation/phase1_skill1_azure_fundamentals_and_cli.md), [Phase 1 · Skill 3 · Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [00 · Resources setup §8](../00_resources_setup.md) |
| **Estimated study time** | 4 to 5 hours |

**Learning objectives.** By the end of this chapter you can:

1. Explain registries, repositories, tags, manifests and digests, and why production deploys should reference something immutable.
2. Choose an ACR SKU and know which features each one unlocks.
3. Build images in the cloud with `az acr build` (ACR Tasks), without a local Docker daemon, from the repository root.
4. Tag images with the Git commit id and trace any running container back to its source.
5. Pull images from Container Apps with a managed identity and the **AcrPull** role, and explain why the admin user stays disabled.
6. Clean up old images with `acr purge` and retention policies, and understand geo-replication at an overview level.
7. Turn on vulnerability scanning with Microsoft Defender for Containers.
8. Script builds for all CodeGuardian services.

---

## 1. Why this skill exists

Your images exist on your laptop. Azure Container Apps cannot reach your laptop. You need a place in Azure that stores images, controls who can push and pull them, sits close to where they run, and can tell you when an image has a newly published vulnerability. That place is a **container registry**, and Azure's is **Azure Container Registry (ACR)**.

A registry is to images what a Git host is to source code: a versioned, access-controlled store with names and history. The analogy goes further:

| Git | Container registry |
|---|---|
| repository (`codeguardian`) | repository (`orchestrator`) |
| branch name (`main`) moves | **tag** (`latest`, `v1`) can move |
| commit SHA never changes | **digest** (`sha256:...`) never changes |
| push / pull with credentials | push / pull with Entra ID tokens |

```
 developer / CI                        ACR: acrcodeguard4821.azurecr.io                        Container Apps
 ┌──────────────┐  az acr build   ┌───────────────────────────────────────────────┐  AcrPull  ┌──────────────────┐
 │ git checkout │ ──(context)──▶  │ ACR Task builds the Dockerfile in Azure        │ ◀──────── │ orchestrator      │
 │ commit a1b2c │                 │ repos: orchestrator, scanner-agent, ...        │  via MI   │ scanner-agent ... │
 └──────────────┘                 │ tags:  a1b2c3d → digest sha256:9f...           │ id-codeguard └──────────────┘
                                  │ Defender scans every pushed image              │
                                  └───────────────────────────────────────────────┘
```

Three capstone requirements land here: *"Build and push images with ACR Tasks (az acr build), tag with the Git commit id"*, *"Image pull fails → AcrPull missing, or --registry-identity not set"* (azure-deploy skill troubleshooting), and *"container images scanned"* (Phase 13 security review).

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Names: registry, repository, tag, digest

A full image reference looks like this:

```
acrcodeguard4821.azurecr.io/orchestrator:a1b2c3d
└──────── registry ───────┘ └ repository ┘ └ tag ┘

acrcodeguard4821.azurecr.io/orchestrator@sha256:9f86d081884c7d65...
                                         └──────── digest ────────┘
```

- **Registry**: the server, `<name>.azurecr.io`. The name is globally unique, 5–50 alphanumeric characters (no dashes), which is why Phase 1 uses `acrcodeguard<suffix>`.
- **Repository**: a named collection of related images, one per service (`orchestrator`, `scanner-agent`, `analysis-mcp`, ...). Repositories can contain slashes (`codeguardian/orchestrator`) for grouping; ACR creates them on first push.
- **Manifest**: a JSON document listing an image's config and layers. Its SHA-256 hash is the **digest**.
- **Tag**: a human-friendly pointer to a manifest. Tags are **mutable**: pushing `orchestrator:latest` again moves the pointer.
- **Digest**: the content address. It can never point to anything else. If the bytes change, the digest changes.

**Rule for production: deploy something immutable.** Either reference digests, or use tags that you never reuse (the Git commit id) and optionally lock them. Never deploy `:latest`: you cannot tell what is running, rollbacks are guesswork, and two replicas started minutes apart can run different code.

### 2.2 SKUs

| Feature | Basic | Standard | Premium |
|---|---|---|---|
| Included storage | ~10 GiB | ~100 GiB | ~500 GiB |
| Throughput / concurrent operations | lowest | medium | highest |
| ACR Tasks (`az acr build`) | yes | yes | yes |
| Entra ID auth, RBAC, managed identity pulls | yes | yes | yes |
| Geo-replication | no | no | **yes** |
| Private endpoints / network rules | no | no | **yes** |
| Retention policy for untagged manifests | no | no | **yes** (preview at time of writing) |
| Content trust / customer-managed keys | no | no | **yes** |

(Storage numbers are the documented included amounts; extra storage is billed. Check the pricing page for current values.)

CodeGuardian uses **Basic**: nine small-to-medium images, one region, public endpoint with Entra ID auth. Upgrade to Premium only when you need private networking or geo-replication. SKU changes are in-place (`az acr update --sku Premium`).

### 2.3 Look at what Phase 1 created

```powershell
# Load names written by infra/provision.sh (Git Bash: source infra/.deploy.env)
Get-Content infra/.deploy.env | Where-Object { $_ -match '^\w+=' } | ForEach-Object {
  $k, $v = $_ -split '=', 2; Set-Item -Path "env:$k" -Value $v }
$ACR = $env:ACR; $RG = $env:RG

az acr show -n $ACR -g $RG --query "{name:name, loginServer:loginServer, sku:sku.name, admin:adminUserEnabled}" -o table
```

Expected:

```
Name              LoginServer                      Sku    Admin
----------------  -------------------------------  -----  -------
acrcodeguard4821  acrcodeguard4821.azurecr.io      Basic  False
```

`Admin False` is deliberate (section 3.4).

### 2.4 Push your first image the classic way (with local Docker)

```powershell
az acr login -n $ACR                           # Entra ID token -> docker credential (valid ~3 hours)
docker pull hello-world
docker tag hello-world "$ACR.azurecr.io/samples/hello-world:v1"
docker push "$ACR.azurecr.io/samples/hello-world:v1"
az acr repository list -n $ACR -o table
az acr repository show-tags -n $ACR --repository samples/hello-world -o table
```

`az acr login` exchanges your Azure CLI sign-in for a short-lived registry token and hands it to Docker. You need the **AcrPush** role (or Contributor/Owner on the registry) to push. Because you created the registry, you already have Owner rights through the resource group.

Clean up: `az acr repository delete -n $ACR --repository samples/hello-world --yes`.

### 2.5 Build in the cloud: `az acr build`

`az acr build` uploads your **build context** to ACR, runs the Docker build on an ACR Tasks agent in Azure, and pushes the result. No Docker Desktop needed, and the build runs on `linux/amd64` by default, which matches Container Apps.

```powershell
# From the REPOSITORY ROOT (the Dockerfiles need common/ in the context; see Skill 1, 5.1)
$TAG = git rev-parse --short HEAD
az acr build -r $ACR -t "orchestrator:$TAG" -f services/orchestrator/Dockerfile .
```

What you see:

1. `Packing source code into tar to upload...`: the context is filtered by `.dockerignore`, so keep that file current (it decides upload size and what can reach the image).
2. `Queued a build with ID: ca1` and streamed build logs.
3. A summary with the pushed image and its **digest**:

```
- image:
    registry: acrcodeguard4821.azurecr.io
    repository: orchestrator
    tag: a1b2c3d
    digest: sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08
```

Note the difference from the short example in the azure-deploy skill (`az acr build ... ./services/orchestrator`): that uses the service folder as context, which cannot see `common/`. Always pass `-f <dockerfile>` and `.`.

Build arguments work the same as with Docker:

```powershell
az acr build -r $ACR -t "analysis-mcp:$TAG" -f mcp_servers/analysis_mcp/Dockerfile `
  --build-arg GITLEAKS_SHA256=<sha256-from-the-gitleaks-checksums-file> .
```

> **Availability note.** ACR Tasks has, at times, been restricted on some subscription types (for example free-credit or trial subscriptions). If `az acr build` returns an error saying tasks are not available for your subscription, build locally with Docker and `docker push` after `az acr login`. The rest of this chapter is unchanged.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Tagging strategy

CodeGuardian uses **one immutable tag per commit**:

| Tag | Example | Purpose |
|---|---|---|
| short commit SHA | `orchestrator:a1b2c3d` | **The deploy tag.** Traceable: `git show a1b2c3d` is the exact source. Never reused. |
| optional release | `orchestrator:v1.0.0` | Human-friendly marker for the demo build. Points to the same digest. |
| never | `orchestrator:latest` | Not used for deployments. |

Rules that keep this honest:

- **Build only clean commits.** If `git status --porcelain` is not empty, the tag would lie (the image contains uncommitted changes). The build script refuses (section 5.2).
- **Same tag for all nine services in one release.** One commit → nine images with the same tag. Deploying "release a1b2c3d" means every service at `a1b2c3d`. This makes the system state easy to describe and to roll back.
- **Record digests.** After the build, look up each image's digest and store it with the release (CI artifact or deployment log). Container Apps also records which image each revision runs.

Add OCI labels for even better traceability (Docker build args → labels):

```dockerfile
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.revision=$GIT_SHA \
      org.opencontainers.image.source="https://github.com/<you>/codeguardian-ai"
```

```powershell
az acr build -r $ACR -t "orchestrator:$TAG" --build-arg GIT_SHA=$(git rev-parse HEAD) -f services/orchestrator/Dockerfile .
```

### 3.2 Inspecting the registry

```powershell
az acr repository list -n $ACR -o table
az acr repository show-tags -n $ACR --repository orchestrator --orderby time_desc --top 5 -o table
az acr manifest list-metadata -r $ACR -n orchestrator `
  --query "[].{digest:digest, tags:tags, created:createdTime}" -o table
az acr task list-runs -r $ACR --top 5 -o table      # recent cloud builds and their status
az acr task logs -r $ACR --run-id ca1               # logs of one build
```

To get the digest for a tag (useful in scripts):

```powershell
$DIGEST = az acr repository show -n $ACR --image "orchestrator:$TAG" --query digest -o tsv
"$ACR.azurecr.io/orchestrator@$DIGEST"
```

### 3.3 Locking tags

Make a released tag immutable so nobody can overwrite it:

```powershell
az acr repository update -n $ACR --image "orchestrator:$TAG" --write-enabled false
```

Now pushing a different image with the same tag fails, and deletes are refused unless you unlock (`--write-enabled true`) first. This is a cheap safeguard for the demo release.

### 3.4 Authentication options and why the admin user stays off

| Method | How it works | Use |
|---|---|---|
| **Individual Entra ID** | `az acr login`; your user token | Developers pushing/pulling manually |
| **Managed identity + RBAC** | The Azure service gets a token for its identity; role **AcrPull** on the registry | **Container Apps pulling images (CodeGuardian)** |
| **Service principal / workload identity federation** | An app registration with AcrPush; in GitHub Actions via OIDC (Skill 4) | CI pipelines |
| Repository-scoped tokens | Tokens with scope maps limited to repositories | External systems that need narrow access |
| **Admin user** | One username + two passwords for the whole registry, full push/pull | **Disabled** |

The **admin user** is a shared, long-lived credential with push **and** pull rights on every repository. It cannot be scoped, it is not tied to a person or workload in audit logs, and anyone who copies the password (into a script, a pipeline variable, a chat message) can push a malicious image that your apps will then run. It exists for quick demos and legacy tools. Phase 1 created the registry with `--admin-enabled false`; keep it that way and verify:

```powershell
az acr show -n $ACR --query adminUserEnabled     # false
```

The managed-identity path, which Phase 1 already prepared:

```bash
# from infra/provision.sh
assign "$MI_PRINCIPAL" ServicePrincipal "AcrPull" "$ACR_SCOPE"
```

and every Container App is created with `--registry-server $ACR.azurecr.io --registry-identity $IDENTITY_ID` (Skill 3). The app's platform uses `id-codeguard` to get a pull token. No password exists anywhere.

**Roles summary**

| Role | Can | Give it to |
|---|---|---|
| AcrPull | pull images | `id-codeguard` (runtime) |
| AcrPush | pull + push | the CI identity (if it pushes with Docker) |
| Contributor on the registry / RG | manage registry, **run ACR Tasks** (`az acr build`) | the CI identity that runs `az acr build`; you |
| AcrDelete | delete images | a cleanup automation, if separate |

Running `az acr build` requires permission to schedule a task run on the registry (`Microsoft.ContainerRegistry/registries/scheduleRun/action`), which Contributor includes. AcrPush alone is not enough for `az acr build`. Newer registries may also offer ABAC-based repository permissions with different role names; if your registry is in that mode, follow the role names the portal shows.

### 3.5 ACR Tasks beyond `az acr build`

`az acr build` is a *quick task*. ACR Tasks can also:

- **run multi-step tasks** from a YAML file (`az acr run -f acr-task.yaml .`): build several images, run tests in containers, push;
- **trigger automatically** on Git commits or on **base image updates** (`az acr task create ... --base-image-trigger-enabled true`), rebuilding your images when `python:3.11-slim-bookworm` is patched;
- **run on a schedule** (cron), for example nightly purges.

For CodeGuardian, GitHub Actions (Skill 4) is the main CI system and calls `az acr build`. Base-image-triggered rebuilds are a nice Phase 13 hardening idea: they keep OS patches flowing even when nobody commits.

### 3.6 Platforms

Container Apps runs `linux/amd64`. `az acr build` defaults to `--platform linux/amd64`; you can pass `--platform linux/arm64` for ARM targets. If you build locally on an ARM machine and push, the app fails with `exec format error`. Building in ACR avoids the problem.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Retention and purge

Every commit pushes nine images. Ten commits a day for a month is 2,700 manifests. Old images cost storage, slow down listing, and, worst of all, keep **vulnerable** images available to deploy. You need a lifecycle policy.

**`acr purge`** runs inside an ACR Task and deletes tags (and optionally untagged manifests) older than a given age, matching a filter:

```bash
# Git Bash. Dry run first: shows what would be deleted.
PURGE_CMD="acr purge --filter 'orchestrator:.*' --filter 'scanner-agent:.*' --ago 30d --keep 10 --untagged --dry-run"
az acr run --registry "$ACR" --cmd "$PURGE_CMD" /dev/null
```

- `--filter 'repo:regex'` selects tags (repeatable).
- `--ago 30d` deletes tags last updated more than 30 days ago.
- `--keep 10` always keeps the 10 most recent tags per repository.
- `--untagged` also deletes manifests that no longer have tags.
- **Locked** tags (`--write-enabled false`) are not deleted, which protects released versions.

Remove `--dry-run` to execute. Schedule it as a task:

```bash
az acr task create --name nightly-purge -r "$ACR" \
  --cmd "acr purge --filter '.*:.*' --ago 30d --keep 10 --untagged" \
  --schedule "0 2 * * *" --context /dev/null
```

The filter `'.*:.*'` matches every repository. Before scheduling a broad purge, make sure **every image currently deployed** is within `--keep` or locked, or a scale-out after the purge will fail to pull. (`/dev/null` as context means "no source upload needed"; in PowerShell pass the same string literally.)

**Retention policy** (Premium only, preview at the time of writing) automatically deletes **untagged** manifests after N days: `az acr config retention update -r $ACR --status enabled --days 7 --type UntaggedManifests`. It does not touch tagged images. On Basic, use `acr purge --untagged`.

### 4.2 Vulnerability scanning with Defender for Containers

Microsoft **Defender for Containers** (part of Defender for Cloud) scans images pushed to ACR, re-scans recently pulled images as new CVEs are published, and shows findings per image digest under *Defender for Cloud → Recommendations* (for example "Container registry images should have vulnerability findings resolved"). It also provides runtime protections for some compute types.

Enable it at subscription scope (this is a **paid** plan per protected resource; confirm with whoever owns the subscription):

```powershell
az security pricing create -n Containers --tier standard
az security pricing show -n Containers --query pricingTier
```

Results take some time to appear after a push. Query them in the portal, or with Azure Resource Graph for automation. How CodeGuardian uses scanning:

- **Before push (CI)**: Trivy with `--exit-code 1` on HIGH/CRITICAL fixed vulnerabilities (Skill 1). Fast feedback, blocks bad builds.
- **After push (registry)**: Defender keeps watching. New CVE in an image you already deployed → recommendation → rebuild with an updated base digest and redeploy.

If Defender is too expensive for the capstone budget, document that and rely on Trivy in CI plus a scheduled re-scan of deployed digests. Be explicit in the design note.

### 4.3 Geo-replication (overview)

Premium registries can be **geo-replicated**: one registry name, replicas in several regions. Pulls are served from the nearest replica (faster, no cross-region egress), and pushes replicate automatically. Use it when the same images run in several regions or you need registry resilience to a regional outage. Commands for orientation:

```powershell
az acr update -n $ACR --sku Premium
az acr replication create -r $ACR -l westeurope
az acr replication list -r $ACR -o table
```

CodeGuardian runs in one region on Basic, so this is not needed. Mention it in your design note as the path to multi-region.

### 4.4 Network security (overview)

By default the registry endpoint is public, protected by Entra ID authentication. Premium adds **private endpoints** (registry reachable only from your VNet) and **firewall rules**. If you lock the registry to a VNet, Container Apps must be in a VNet-integrated environment that can resolve the private endpoint, and **ACR Tasks** need either a dedicated agent pool in the VNet or the "trusted services" exception. For the capstone, public + Entra ID + no admin user is appropriate. Record it as an accepted risk with the mitigation path.

### 4.5 Failure modes

| Failure | Symptom | Cause / fix |
|---|---|---|
| Container App cannot pull | Revision fails with `ImagePullBackOff` / unauthorized | AcrPull not assigned to `id-codeguard`, role not yet propagated (~5 min), or the app was created without `--registry-identity` |
| `az acr build` 403 | `AuthorizationFailed ... scheduleRun/action` | Identity has AcrPush only; give Contributor on the registry (or RG) |
| Build can't find `common/` | `COPY failed` | Context is not the repo root; use `-f ... .` |
| Upload is slow / huge | Large context | `.dockerignore` (`.venv`, `.git`, `evaluation/`) |
| Wrong image runs | Mutable tag reused | Commit-SHA tags, tag locking, or digests |
| Deployment fails after purge | Deployed tag deleted | `--keep`, lock released tags, purge only after checking active revisions |
| `exec format error` | ARM image | Build in ACR (amd64) |
| `az acr login` fails on a machine without Docker | Needs Docker daemon | `az acr login --expose-token` for tooling that takes a token, or use `az acr build` |

### 4.6 Observability and audit

Enable **diagnostic settings** on the registry to send `ContainerRegistryLoginEvents` and `ContainerRegistryRepositoryEvents` to `law-codeguardian`. Then you can answer "who pushed this image, and when?" with KQL:

```kusto
ContainerRegistryRepositoryEvents
| where OperationName == "Push" and Repository == "orchestrator"
| project TimeGenerated, Repository, Tag, Digest, Identity, CallerIpAddress
| order by TimeGenerated desc
```

```powershell
$ACR_ID = az acr show -n $ACR --query id -o tsv
$LAW_ID = az monitor log-analytics workspace show -g $RG -n law-codeguardian --query id -o tsv
az monitor diagnostic-settings create -n acr-to-law --resource $ACR_ID --workspace $LAW_ID `
  --logs '[{"category":"ContainerRegistryRepositoryEvents","enabled":true},{"category":"ContainerRegistryLoginEvents","enabled":true}]'
```

### 4.7 Cost

- **SKU daily rate** (Basic is the cheapest) including its storage allowance; extra storage is billed per GiB.
- **ACR Tasks** build minutes (billed per second of build time). analysis-mcp is the longest build; layer caching in ACR Tasks is limited across runs, so keep Dockerfiles cache-friendly anyway and avoid rebuilding unchanged services when you iterate locally.
- **Egress**: pulls from Container Apps in the same region are not charged as internet egress.
- **Defender for Containers**: separate plan.

Purging old images keeps you inside the included storage.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** A build script for all nine images, the pull permissions check, a purge policy, and scanning. Skill 3 then deploys the images; Skill 4 moves the script into GitHub Actions.

### 5.1 Service → image map

Keep one source of truth for names. Container App names (Skill 3) equal repository names:

| Container App / repository | Dockerfile | Ingress |
|---|---|---|
| `orchestrator` | `services/orchestrator/Dockerfile` | external |
| `scanner-agent` | `services/scanner_agent/Dockerfile` | internal |
| `validator-agent` | `services/validator_agent/Dockerfile` | internal |
| `report-agent` | `services/report_agent/Dockerfile` | internal |
| `report-validator-agent` | `services/report_validator_agent/Dockerfile` | internal |
| `pr-gate-agent` | `services/pr_gate_agent/Dockerfile` | internal |
| `repo-mcp` | `mcp_servers/repo_mcp/Dockerfile` | internal |
| `analysis-mcp` | `mcp_servers/analysis_mcp/Dockerfile` | internal |
| `github-mcp` | `mcp_servers/github_mcp/Dockerfile` | internal |

### 5.2 `infra/build_images.sh`

The project's infra scripts are Bash (`infra/provision.sh`), so this one is too. Run it from Git Bash.

```bash
#!/usr/bin/env bash
# infra/build_images.sh - build all CodeGuardian images in ACR, tagged with the Git commit.
# Usage (Git Bash, repo root):  bash infra/build_images.sh            # all services
#                               bash infra/build_images.sh orchestrator analysis-mcp
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
source "$HERE/.deploy.env"                     # ACR, RG, ... (no secrets)
cd "$ROOT"

# 1. Refuse to build a dirty tree: the tag must describe the exact source.
if [[ -n "$(git status --porcelain)" ]]; then
  echo "Working tree not clean; commit or stash first." >&2; exit 1
fi
TAG="$(git rev-parse --short=7 HEAD)"
FULL_SHA="$(git rev-parse HEAD)"

# 2. Public checksum for the gitleaks binary (not a secret). Must match GITLEAKS_VERSION in the Dockerfile.
GITLEAKS_SHA256="${GITLEAKS_SHA256:?set GITLEAKS_SHA256 (see Phase 12 Skill 1, 5.4)}"

declare -A DOCKERFILE=(
  [orchestrator]=services/orchestrator/Dockerfile
  [scanner-agent]=services/scanner_agent/Dockerfile
  [validator-agent]=services/validator_agent/Dockerfile
  [report-agent]=services/report_agent/Dockerfile
  [report-validator-agent]=services/report_validator_agent/Dockerfile
  [pr-gate-agent]=services/pr_gate_agent/Dockerfile
  [repo-mcp]=mcp_servers/repo_mcp/Dockerfile
  [analysis-mcp]=mcp_servers/analysis_mcp/Dockerfile
  [github-mcp]=mcp_servers/github_mcp/Dockerfile
)
SERVICES=("$@"); [[ ${#SERVICES[@]} -eq 0 ]] && SERVICES=("${!DOCKERFILE[@]}")

: > "$HERE/.images.env"                        # name=digest-reference, consumed by deploy
for svc in "${SERVICES[@]}"; do
  df="${DOCKERFILE[$svc]:?unknown service $svc}"
  args=(--registry "$ACR" --image "$svc:$TAG" --file "$df" --build-arg "GIT_SHA=$FULL_SHA")
  [[ "$svc" == analysis-mcp ]] && args+=(--build-arg "GITLEAKS_SHA256=$GITLEAKS_SHA256")
  echo "==> building $svc:$TAG"
  az acr build "${args[@]}" --no-logs -o none . \
    || { echo "build failed for $svc (see: az acr task list-runs -r $ACR)" >&2; exit 1; }
  digest="$(az acr repository show -n "$ACR" --image "$svc:$TAG" --query digest -o tsv)"
  echo "$svc=$ACR.azurecr.io/$svc@$digest" | tee -a "$HERE/.images.env"
done
echo "TAG=$TAG" >> "$HERE/.images.env"
echo "Done. Image references written to infra/.images.env"
```

Notes:

- `--no-logs` keeps output short; drop it while debugging a Dockerfile.
- The script writes **digest references** to `infra/.images.env` (gitignore it, like `.deploy.env`). Skill 3's deploy script can deploy by digest (strongest) or by tag.
- Builds run one after the other. ACR Tasks can run several in parallel (`&` and `wait`), but Basic has lower concurrency limits; sequential is simpler and predictable.
- Bash 4+ is needed for associative arrays; Git for Windows ships a recent Bash.

Run it:

```bash
export GITLEAKS_SHA256=<sha256-from-checksums-file>
bash infra/build_images.sh
```

Expected tail:

```
==> building orchestrator:a1b2c3d
orchestrator=acrcodeguard4821.azurecr.io/orchestrator@sha256:9f86d0...
...
Done. Image references written to infra/.images.env
```

### 5.3 Verify the runtime identity can pull

Phase 1 assigned AcrPull. Verify instead of assuming:

```powershell
$MI_PRINCIPAL = az identity show -g $RG -n id-codeguard --query principalId -o tsv
$ACR_ID = az acr show -n $ACR --query id -o tsv
az role assignment list --assignee $MI_PRINCIPAL --scope $ACR_ID --query "[].roleDefinitionName" -o tsv
# AcrPull
```

If it is missing (for example you created the registry by hand), assign it:

```powershell
az role assignment create --assignee-object-id $MI_PRINCIPAL --assignee-principal-type ServicePrincipal `
  --role AcrPull --scope $ACR_ID
```

Then wait about five minutes before deploying.

### 5.4 Scan before you deploy

Trivy can scan images directly in ACR, using your Azure login through the Docker credential:

```powershell
az acr login -n $ACR
trivy image --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$ACR.azurecr.io/orchestrator:$TAG"
trivy image --format cyclonedx --output "sbom-orchestrator-$TAG.cdx.json" "$ACR.azurecr.io/orchestrator:$TAG"
```

In CI (Skill 4) this runs for every image after the build and before the deploy job. Enable Defender for Containers (4.2) if your budget allows, and screenshot its recommendations page for the Phase 13 security review.

### 5.5 Lock the demo release and schedule a purge

```powershell
foreach ($svc in "orchestrator","scanner-agent","validator-agent","report-agent","report-validator-agent","pr-gate-agent","repo-mcp","analysis-mcp","github-mcp") {
  az acr repository update -n $ACR --image "${svc}:$TAG" --write-enabled false -o none
}
```

```bash
# Git Bash: nightly purge keeping the 10 newest tags per repo; locked demo tags survive
az acr task create --name nightly-purge -r "$ACR" \
  --cmd "acr purge --filter '.*:.*' --ago 14d --keep 10 --untagged" \
  --schedule "0 2 * * *" --context /dev/null
```

### 5.6 Checkpoint for this skill

- [ ] `adminUserEnabled` is `false`.
- [ ] `id-codeguard` has AcrPull on the registry.
- [ ] `bash infra/build_images.sh` builds all nine images tagged with the commit and writes digests.
- [ ] `az acr manifest list-metadata` shows each repository with the commit tag.
- [ ] Trivy passes on all nine images; SBOMs saved.
- [ ] Purge task created (dry run checked first); demo release tags locked.

---

## 6. Hands-on exercises

**Exercise 1 (warm-up): tag vs digest.** Push `samples/demo:v1`, note the digest, change the image, push `v1` again, and note the new digest. Pull by the old digest.
*You're done when* you can show that the tag moved and the old digest still resolves (until purged).

<details><summary>Solution sketch</summary>

`az acr repository show -n $ACR --image samples/demo:v1 --query digest` before and after. `docker pull $ACR.azurecr.io/samples/demo@<old-digest>` still works. This is why production references digests or never-reused tags.
</details>

**Exercise 2 (warm-up): cloud build without Docker.** Quit Docker Desktop and build the orchestrator with `az acr build` from the repo root. Then deliberately use `./services/orchestrator` as the context.
*You're done when* the first succeeds, the second fails on `common/`, and you can explain why.

<details><summary>Hint</summary>

The context is the only directory the builder can read. `-f` picks the Dockerfile; `.` picks the context.
</details>

**Exercise 3: admin user audit.** Temporarily enable the admin user in a **throwaway** registry (not the project one), show the credentials, and list three risks. Disable it again.
*You're done when* you have the list and the throwaway registry's admin user is disabled (or the registry deleted).

<details><summary>Solution sketch</summary>

Risks: shared credential with push rights to all repos; no per-identity audit; long-lived passwords end up in scripts and pipelines; rotation breaks every consumer at once.
</details>

**Exercise 4: least-privilege CI identity.** Create a test service principal or use a user-assigned identity with only AcrPush. Try `az acr build`. Then add Contributor scoped to the registry and retry.
*You're done when* you can name the permission `az acr build` needs that AcrPush lacks.

<details><summary>Hint</summary>

The error mentions `Microsoft.ContainerRegistry/registries/scheduleRun/action`.
</details>

**Exercise 5: purge dry run.** Push five tags of a sample repository, then run `acr purge` with `--keep 2 --ago 0d --dry-run`, lock one tag, and run again.
*You're done when* the dry-run output lists exactly the tags you expected, excluding the locked one.

<details><summary>Solution sketch</summary>

`az acr run --registry $ACR --cmd "acr purge --filter 'samples/demo:.*' --ago 0d --keep 2 --dry-run" /dev/null`.
</details>

**Exercise 6: audit query.** Enable diagnostic settings and run the KQL query from 4.6 after a build.
*You're done when* you can see the push event with the identity that pushed it.

<details><summary>Hint</summary>

Allow a few minutes for logs to arrive in Log Analytics.
</details>

**Exercise 7 (project-level).** Implement `infra/build_images.sh` and pass the checklist in 5.6.
*You're done when* all boxes are ticked.

<details><summary>Solution sketch</summary>

Order: verify AcrPull → `.dockerignore` → build one service → script all nine → digests file → Trivy/SBOM → lock and purge.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `unauthorized: authentication required` on `docker push` | Not logged in or token expired (~3 h) | `az acr login -n $ACR` |
| `denied: requested access to the resource is denied` | No AcrPush/Contributor | Assign the role; wait a few minutes |
| Container App revision stuck, image pull error | AcrPull missing or `--registry-identity` not set | Assign AcrPull to `id-codeguard`; set registry identity on the app |
| `az acr build` `AuthorizationFailed` | Identity lacks `scheduleRun/action` | Contributor on registry/RG |
| `COPY failed ... common` in ACR build | Wrong context | `-f services/<svc>/Dockerfile .` from repo root |
| Upload takes minutes | Big context | Fix `.dockerignore` |
| Registry name rejected | Dashes or too short/long | 5–50 alphanumerics only |
| `exec format error` | Wrong platform | Build in ACR or `--platform linux/amd64` |
| Purge removed a running image | No keep/lock | `--keep`, lock released tags, check active revisions first |
| ACR Tasks "not available for this subscription" | Subscription type restriction | Build locally and `docker push` |
| Defender shows nothing | Plan not enabled or scan pending | `az security pricing create -n Containers --tier standard`; wait after push |

---

## 8. Self-check quiz

1. What is the difference between a tag and a digest?
2. Why does CodeGuardian tag images with the Git commit, and why refuse dirty trees?
3. Which SKU does CodeGuardian use, and name two features that need Premium.
4. What does `az acr build` do, and why must the context be the repo root?
5. Why is the admin user disabled?
6. Which role does `id-codeguard` need on the registry?
7. Which permission does `az acr build` need that AcrPush does not give?
8. What does `acr purge --keep 10 --untagged` do?
9. How do you protect a release tag from being overwritten or purged?
10. What does Defender for Containers add on top of Trivy in CI?
11. When would you use geo-replication?
12. How do you find out who pushed a given image?

<details><summary>Answers</summary>

1. A tag is a mutable name pointing to a manifest; a digest is the immutable content hash of the manifest.
2. Traceability from running container to exact source, and non-reusable tags. A dirty tree would produce an image whose content does not match the commit.
3. Basic. Premium: geo-replication, private endpoints/firewall, retention policy for untagged manifests, content trust, customer-managed keys.
4. Uploads the context, builds the Dockerfile on an ACR Tasks agent (amd64), pushes the image. The Dockerfiles copy `common/`, which must be inside the context.
5. It is a shared, unscoped, long-lived credential with push rights, poorly audited and easy to leak.
6. AcrPull.
7. `Microsoft.ContainerRegistry/registries/scheduleRun/action` (included in Contributor).
8. Deletes matching tags older than the `--ago` age except the 10 most recent per repository, plus manifests with no tags.
9. `az acr repository update --write-enabled false` (tag locking); also keep it within `--keep`.
10. Continuous scanning of images in the registry against newly published CVEs, with central recommendations, after the image was built and deployed.
11. Multi-region deployments or registry resilience to a regional outage (Premium only).
12. Registry diagnostic logs (`ContainerRegistryRepositoryEvents`) in Log Analytics, which include the identity.
</details>

---

## 9. Interview / design-review questions

**Q1. Should production deployments reference tags or digests?**
<details><summary>Model answer</summary>

Digests are the strongest guarantee: what you tested is what runs. Commit-SHA tags that are never reused (and locked for releases) are a pragmatic middle ground that humans can read. In CodeGuardian the build script records digests, and the deploy can use either; the release record keeps both. Never `latest`.
</details>

**Q2. How would you design registry access for dev, CI and runtime?**
<details><summary>Model answer</summary>

Developers: personal Entra ID with AcrPush on a dev registry if needed. CI: a workload identity federated with GitHub OIDC (no secrets), with Contributor scoped to the registry to run ACR Tasks. Runtime: the user-assigned managed identity with AcrPull only. Admin user disabled. Audit logs to Log Analytics. Separate registries for dev and prod if the organisation needs promotion gates.
</details>

**Q3. A critical CVE is announced in the Python base image. Walk through your response.**
<details><summary>Model answer</summary>

Use SBOMs or Defender to list affected images and which revisions run them. Update the base image digest in the Dockerfiles, rebuild all nine images (one commit, one tag), scan, deploy, verify, then purge or lock-and-retire the vulnerable tags. Longer term: base-image-triggered ACR Tasks or Dependabot digest updates so this is routine.
</details>

**Q4. Why build in ACR instead of on the CI runner with Docker?**
<details><summary>Model answer</summary>

No Docker daemon or privileged runner needed, consistent amd64 builds close to the registry (fast push), registry-side logs of every build, and no registry credentials on the runner beyond an Azure login. Trade-offs: less control over build caching and BuildKit features (attestations), build-minute cost, and possible subscription restrictions. Either is acceptable if images are reproducible and scanned.
</details>

**Q5. How do you stop the registry from growing forever without breaking rollbacks?**
<details><summary>Model answer</summary>

A scheduled `acr purge` with an age threshold and `--keep N`, `--untagged` to remove dangling manifests, tag locking for releases you may need to roll back to, and a pre-purge check that active Container App revisions are not affected. Retention policy on Premium for untagged manifests.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **ACR** | Azure Container Registry, Azure's managed OCI registry |
| **Login server** | `<name>.azurecr.io` |
| **Repository** | Collection of image versions under one name |
| **Manifest** | JSON describing an image's config and layers |
| **Digest** | SHA-256 of a manifest; immutable identifier |
| **Tag** | Mutable name pointing to a manifest |
| **ACR Tasks** | Cloud build and automation in ACR (`az acr build`, `az acr run`, scheduled tasks) |
| **AcrPull / AcrPush** | Built-in roles for pulling / pushing images |
| **Admin user** | Registry-wide username/password; disabled in CodeGuardian |
| **Tag locking** | `--write-enabled false`: tag cannot be overwritten or deleted |
| **acr purge** | ACR Task command that deletes old tags and untagged manifests |
| **Retention policy** | Premium feature that deletes untagged manifests after N days |
| **Geo-replication** | Premium feature: one registry replicated to several regions |
| **Defender for Containers** | Defender for Cloud plan that scans registry images and more |

---

## 11. Further reading (official)

- Azure Container Registry documentation: https://learn.microsoft.com/azure/container-registry/
- SKUs and features: https://learn.microsoft.com/azure/container-registry/container-registry-skus
- Quick build with ACR Tasks: https://learn.microsoft.com/azure/container-registry/container-registry-tutorial-quick-task
- Authentication options: https://learn.microsoft.com/azure/container-registry/container-registry-authentication
- Roles and permissions: https://learn.microsoft.com/azure/container-registry/container-registry-roles
- Image tagging best practices: https://learn.microsoft.com/azure/container-registry/container-registry-image-tag-version
- Lock images: https://learn.microsoft.com/azure/container-registry/container-registry-image-lock
- Auto-purge with `acr purge`: https://learn.microsoft.com/azure/container-registry/container-registry-auto-purge
- Geo-replication: https://learn.microsoft.com/azure/container-registry/container-registry-geo-replication
- Defender for Containers: https://learn.microsoft.com/azure/defender-for-cloud/defender-for-containers-introduction
- `az acr` CLI reference: https://learn.microsoft.com/cli/azure/acr

---

## 12. Next step

Continue with **[Phase 12 · Skill 3: Azure Container Apps](phase12_skill3_azure_container_apps.md)** to deploy these images, wire managed identity and Key Vault secrets, and point the GitHub webhook at the orchestrator.
