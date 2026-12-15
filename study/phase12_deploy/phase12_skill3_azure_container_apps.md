# Phase 12 · Skill 3: Azure Container Apps (ACA)

| | |
|---|---|
| **Used in CodeGuardian** | Phase 12: all nine services run as Container Apps in the environment `cae-codeguardian` (created in Phase 1 by `infra/provision.sh`, logs to `law-codeguardian`). Only `orchestrator` has **external** ingress; the five agents and three MCP servers have **internal** ingress. Every app uses the user-assigned identity `id-codeguard` for Azure access and for pulling from `acrcodeguard<suffix>`. Secrets `webhook-secret` and `github-private-key` come from Key Vault `kv-codeguard<suffix>` as secret references. Script: `infra/deploy_apps.sh` (you will build this). |
| **Prerequisites** | [Phase 12 · Skill 1 · Production Dockerfiles](phase12_skill1_production_dockerfiles.md), [Phase 12 · Skill 2 · Azure Container Registry](phase12_skill2_azure_container_registry.md), [Phase 1 · Skill 3 · Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [Phase 9 · Skill 2 · A2A protocol](../phase09_a2a_services/phase9_skill2_a2a_protocol.md), [Phase 9 · Skill 3 · Service auth and tracing](../phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md), [Phase 10 · Skill 1 · Webhooks and HMAC](../phase10_pr_gate/phase10_skill1_webhooks_and_hmac.md), [00 · Resources setup §6–§8, §10](../00_resources_setup.md) |
| **Estimated study time** | 7 to 9 hours |

**Learning objectives.** By the end of this chapter you can:

1. Explain environments, apps, revisions and replicas, and how ACA relates to Kubernetes without making you manage it.
2. Configure ingress: external vs internal, target port, FQDNs, and how apps call each other inside one environment.
3. Use revisions in single and multiple revision mode, split traffic, and roll back.
4. Configure scale rules (HTTP concurrency, min/max replicas), and reason about scale to zero and cold starts.
5. Wire secrets from Key Vault with secret references, environment variables with `secretref:`, a user-assigned managed identity, and registry identity.
6. Configure liveness, readiness and startup probes, volumes, and graceful shutdown.
7. Read logs with `az containerapp logs show` and KQL in Log Analytics.
8. Know when to use Container Apps **jobs** and what Dapr offers.
9. Deploy all CodeGuardian services with a script and point the GitHub webhook at the orchestrator.

---

## 1. Why this skill exists

You have nine images in a registry. Something has to run them: start containers, restart them when they crash, give the orchestrator an HTTPS address GitHub can call, keep the agents private, scale out when twenty PRs arrive at once, scale in afterwards, roll out a new version without downtime, and collect the logs. You could do this with Kubernetes (AKS), but then you also own the cluster: node pools, upgrades, ingress controllers, certificate managers. For a system of nine small HTTP services, that is a lot of machinery.

**Azure Container Apps** is a serverless container platform built on Kubernetes, KEDA (event-driven autoscaling), Envoy (ingress) and optionally Dapr. You describe *what* to run (image, CPU/memory, ingress, scale rules, secrets, identity), and Azure runs it. You never see a node.

Analogy: AKS is renting an empty warehouse and hiring staff; Container Apps is a serviced office. You bring your desks (containers), choose which doors open to the street (external ingress) and which only to the corridor (internal ingress), and the building handles power, security guards and cleaning.

```
                         Internet (GitHub webhooks, scan API)
                                        │ HTTPS 443
                    ┌───────────────────▼───────────────────────────────────────────────────┐
                    │ Container Apps environment: cae-codeguardian  (logs -> law-codeguardian)│
                    │                                                                         │
                    │  orchestrator  (EXTERNAL ingress, min 1 / max 5, HTTP scale rule)        │
                    │     │ A2A over internal ingress (Entra ID tokens, scan_id)               │
                    │     ├──▶ scanner-agent ──┐                                               │
                    │     ├──▶ validator-agent │  MCP (streamable HTTP, internal)              │
                    │     ├──▶ report-agent    ├──▶ repo-mcp     (/work EmptyDir)              │
                    │     ├──▶ report-validator-agent ──▶ Foundry project (HTTPS, Entra ID)    │
                    │     └──▶ pr-gate-agent ──┴──▶ analysis-mcp, github-mcp ──▶ GitHub API    │
                    │                                                                         │
                    │  every app: user-assigned identity id-codeguard (AcrPull, KV Secrets    │
                    │  User, OpenAI User, Search, Cosmos, Blob roles)                          │
                    └─────────────────────────────────────────────────────────────────────────┘
                         ▲ image pulls via id-codeguard              ▲ secretrefs via id-codeguard
                    acrcodeguard<suffix>.azurecr.io            kv-codeguard<suffix> (webhook-secret,
                                                                                github-private-key)
```

The design matches the capstone's Rule 9: *"All agents have internal ingress; only the orchestrator is external."*

---

## 2. Level 1 · Foundations (beginner)

### 2.1 The vocabulary

**Environment.** A secure boundary around a group of apps: shared virtual network, shared log destination, shared internal DNS domain. Apps in the same environment can call each other over internal ingress. Phase 1 created `cae-codeguardian` connected to `law-codeguardian`. Environments use **workload profiles**; the default *Consumption* profile is serverless pay-per-use, while *Dedicated* profiles give you reserved hardware. CodeGuardian uses Consumption.

**Container app.** One deployable service: one or more containers (usually one, plus optional sidecars), ingress settings, scale rules, secrets, identity, registry settings. You create nine.

**Revision.** An immutable snapshot of an app's *template* (image, env vars, CPU/memory, scale rules, probes, volumes). Changing anything in the template creates a **new revision**. Changing *app-level* settings (ingress, secrets values, registry credentials, traffic weights) does not.

**Replica.** A running instance of a revision. A revision scales between `min-replicas` and `max-replicas`.

```
app: orchestrator
 ├─ revision orchestrator--a1b2c3d   (image :a1b2c3d)  traffic 100%   replicas: 2
 └─ revision orchestrator--9f8e7d6   (image :9f8e7d6)  traffic 0%     replicas: 0 (inactive)
```

### 2.2 Install the CLI extension and look around

```powershell
az extension add --name containerapp --upgrade
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights

$RG = "rg-codeguardian-dev"; $CAE = "cae-codeguardian"
az containerapp env show -g $RG -n $CAE --query "{domain:properties.defaultDomain, staticIp:properties.staticIp}" -o table
```

Expected:

```
Domain                                    StaticIp
----------------------------------------  -------------
happyriver-1a2b3c4d.centralindia.azurecontainerapps.io  20.x.x.x
```

That **default domain** is the suffix of every app's FQDN.

### 2.3 Your first app: a public hello world

```powershell
az containerapp create -g $RG -n hello --environment $CAE `
  --image mcr.microsoft.com/k8se/quickstart:latest `
  --target-port 80 --ingress external --min-replicas 0 --max-replicas 1 `
  --query properties.configuration.ingress.fqdn -o tsv
```

Open the printed FQDN in a browser: `https://hello.happyriver-....azurecontainerapps.io`. TLS is automatic. Now delete it: `az containerapp delete -g $RG -n hello --yes`.

What you configured:

- **`--target-port`**: the port your container listens on (CodeGuardian: **8000**). Ingress listens on 443 (and 80, redirecting to 443 unless insecure is allowed) and forwards to the target port.
- **`--ingress external`**: reachable from the internet. **`internal`**: reachable only from inside the environment (and its VNet, if any). No `--ingress`: no HTTP endpoint at all (fine for background workers).
- **`--min-replicas 0`**: scale to zero when idle.

### 2.4 Internal ingress and service discovery

An app with internal ingress gets an FQDN with `.internal.` in it:

```
https://scanner-agent.internal.happyriver-1a2b3c4d.centralindia.azurecontainerapps.io
```

Other apps **in the same environment** can call it by that FQDN, or simply by the **app name** (`http://scanner-agent`), which the environment's DNS resolves. Calls go through the environment's ingress, which forwards to port 8000 on a replica of the active revision(s).

So, in Azure, the CodeGuardian URL settings change from localhost ports to app names:

| Key | Local (`.env.example`) | Azure |
|---|---|---|
| `REPO_MCP_URL` | `http://localhost:8101/mcp` | `https://repo-mcp.internal.<defaultDomain>/mcp` |
| `ANALYSIS_MCP_URL` | `http://localhost:8102/mcp` | `https://analysis-mcp.internal.<defaultDomain>/mcp` |
| `GITHUB_MCP_URL` | `http://localhost:8103/mcp` | `https://github-mcp.internal.<defaultDomain>/mcp` |
| `SCANNER_A2A_URL` | `http://localhost:8201` | `https://scanner-agent.internal.<defaultDomain>` |
| `VALIDATOR_A2A_URL` | `http://localhost:8202` | `https://validator-agent.internal.<defaultDomain>` |
| `REPORT_A2A_URL` | `http://localhost:8203` | `https://report-agent.internal.<defaultDomain>` |
| `REPORT_VALIDATOR_A2A_URL` | `http://localhost:8204` | `https://report-validator-agent.internal.<defaultDomain>` |
| `PRGATE_A2A_URL` | `http://localhost:8205` | `https://pr-gate-agent.internal.<defaultDomain>` |

Using the full internal FQDN with HTTPS avoids surprises with HTTP-to-HTTPS redirects (ingress redirects plain HTTP unless the app allows insecure connections, and many HTTP clients do not follow redirects for POST). The short form `http://<app-name>` also works within an environment; if you use it, test that your A2A and MCP clients get a 200, not a 301.

**A2A agent cards** must advertise the URL other agents should use. If your Phase 9 card builds its URL from `localhost`, make it configurable (for example a `PUBLIC_BASE_URL` env var set to the internal FQDN).

### 2.5 Environment variables and secrets

Environment variables are set on the **template** (per revision):

```powershell
--env-vars AOAI_ENDPOINT=https://aoai-codeguard4821.openai.azure.com/ CHAT_DEPLOYMENT=chat
```

**Secrets** are stored at **app level** (`--secrets name=value`) and exposed to containers either as environment variables using `secretref:<secret-name>` or as files through a secret volume. Never put a literal secret in `--env-vars`: env vars are visible in the template to anyone with read access to the app, in deployment history and in many logs.

The best kind of secret value is a **Key Vault reference**: ACA stores only a pointer and fetches the value with a managed identity.

```powershell
--secrets "webhook-secret=keyvaultref:https://kv-codeguard4821.vault.azure.net/secrets/webhook-secret,identityref:$IDENTITY_ID"
--env-vars WEBHOOK_SECRET=secretref:webhook-secret
```

The identity in `identityref:` needs **Key Vault Secrets User** on the vault (Phase 1 assigned it to `id-codeguard`). If the secret URI has no version, ACA uses the latest version and refreshes periodically; to pick up a rotation immediately, restart the revision.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Managed identity in apps

There are two identity jobs for each app:

1. **Registry pulls**: `--registry-server <acr>.azurecr.io --registry-identity <identity-resource-id>`. The platform uses that identity's AcrPull role to pull images. No password.
2. **Application code**: `--user-assigned <identity-resource-id>` attaches the identity to the app, so code can request tokens for Azure OpenAI, Search, Cosmos, Blob, Key Vault and Foundry.

For code, `DefaultAzureCredential` tries `ManagedIdentityCredential`. With a **user-assigned** identity it must know *which* identity, so set its **client id**:

```powershell
$CLIENT_ID = az identity show -g $RG -n id-codeguard --query clientId -o tsv
--env-vars AZURE_CLIENT_ID=$CLIENT_ID
```

`azure-identity` reads `AZURE_CLIENT_ID` automatically for managed identity. This is not a secret (it is an identifier). Without it, token requests fail with errors like *"ManagedIdentityCredential authentication unavailable"* or pick the wrong identity.

CodeGuardian uses **one shared** identity for simplicity (as provisioned). Section 4.1 discusses splitting it for least privilege.

### 3.2 Revisions: single vs multiple mode

**Single revision mode** (default): a new revision receives 100% of traffic once it is ready (provisioned and passing probes), then the old one is deactivated. Simple zero-downtime rollouts. If the new revision never becomes healthy, the old one keeps serving.

**Multiple revision mode**: several revisions can be active and you control traffic weights. This enables **blue/green** and **canary** deployments:

```powershell
az containerapp revision set-mode -g $RG -n orchestrator --mode multiple
az containerapp revision list -g $RG -n orchestrator --query "[].{name:name, active:properties.active, traffic:properties.trafficWeight, image:properties.template.containers[0].image}" -o table

# canary: 90% old, 10% new
az containerapp ingress traffic set -g $RG -n orchestrator `
  --revision-weight orchestrator--a1b2c3d=90 orchestrator--b2c3d4e=10

# promote
az containerapp ingress traffic set -g $RG -n orchestrator --revision-weight orchestrator--b2c3d4e=100
az containerapp revision deactivate -g $RG -n orchestrator --revision orchestrator--a1b2c3d
```

**Labels** give a revision a stable extra URL (`orchestrator---green.<domain>`) for testing before shifting traffic: `az containerapp revision label add -g $RG -n orchestrator --label green --revision orchestrator--b2c3d4e`.

Revision names default to `<app>--<random>`. Set a readable suffix with the commit: `--revision-suffix a1b2c3d` (lowercase, must be unique per app).

For CodeGuardian: keep **single** mode for internal services (simple), consider **multiple** for the orchestrator if you want a canary for gate changes. Note that canaries on a PR gate split *PRs*, not users; a bad canary still blocks or approves real PRs, so test with the 10-PR set on a labelled revision first.

### 3.3 Scale rules

ACA scales replicas with KEDA rules. The simplest and most relevant is **HTTP concurrency**: target N concurrent requests per replica.

```powershell
--min-replicas 1 --max-replicas 5 `
--scale-rule-name http-scale --scale-rule-type http --scale-rule-http-concurrency 20
```

Other rule types: Azure Service Bus queue length, Storage queue, CPU/memory, cron, and any KEDA scaler. If you set no rule, the default is an HTTP rule.

**Scale to zero** (`--min-replicas 0`) costs nothing while idle, but the first request after idle waits for a **cold start**: schedule a replica, pull the image (cached after first pull per node, not guaranteed), start Python, import libraries, pass the startup probe. For CodeGuardian images that is typically seconds to tens of seconds; analysis-mcp is the slowest.

Decision table for CodeGuardian:

| App | min | max | Why |
|---|---|---|---|
| orchestrator | **1** | 5 | GitHub expects a webhook response quickly (it times out after about 10 s); background PR runs must not be killed by scale-in |
| scanner-agent, validator-agent | 0 (dev) / 1 (demo) | 5 | Heavy LLM work, scale out with concurrent scans |
| report-agent, report-validator-agent, pr-gate-agent | 0 / 1 | 3 | Light |
| repo-mcp, analysis-mcp | 0 / 1 | 5 | analysis-mcp CPU-heavy (semgrep) |
| github-mcp | 0 / 1 | 3 | Light |

If internal apps scale to zero, the orchestrator's A2A timeouts must allow for a cold start, or the first scan after idle may fail closed. For the demo, set min 1 everywhere and scale back to 0 afterwards.

**CPU and memory.** Consumption supports fixed CPU/memory pairs (for example 0.25 vCPU/0.5 Gi, 0.5/1 Gi, 1/2 Gi, 2/4 Gi). Start with `--cpu 0.5 --memory 1.0Gi` for agents and `--cpu 1.0 --memory 2.0Gi` for analysis-mcp.

### 3.4 Health probes

ACA supports three probe types per container (HTTP, TCP):

| Probe | Question | On failure |
|---|---|---|
| **Startup** | Has the app finished starting? Other probes wait until it succeeds. | Restart after threshold |
| **Liveness** | Is the process still healthy? | Restart the container |
| **Readiness** | Should it receive traffic now? | Remove from load balancing (no restart) |

The CLI's create command does not expose every probe field, so configure probes with **YAML**. Export, edit, apply:

```powershell
az containerapp show -g $RG -n orchestrator -o yaml > orchestrator.yaml
# edit the probes section (below), then:
az containerapp update -g $RG -n orchestrator --yaml orchestrator.yaml
```

```yaml
properties:
  template:
    containers:
      - name: orchestrator
        image: acrcodeguard4821.azurecr.io/orchestrator:a1b2c3d
        probes:
          - type: Startup
            httpGet: { path: /health, port: 8000 }
            periodSeconds: 5
            failureThreshold: 24          # up to ~2 minutes to start
          - type: Liveness
            httpGet: { path: /health, port: 8000 }
            periodSeconds: 15
            failureThreshold: 3
          - type: Readiness
            httpGet: { path: /health, port: 8000 }
            periodSeconds: 10
            failureThreshold: 3
```

Keep `/health` cheap: no calls to Azure OpenAI or Cosmos. A liveness probe that depends on a downstream service turns a downstream outage into a restart storm. (Remember: the Dockerfile `HEALTHCHECK` is ignored here.)

### 3.5 Volumes

Container filesystems are ephemeral. ACA supports volume types:

- **EmptyDir**: scratch space shared by containers in a replica, deleted when the replica stops. Use for repo-mcp's `/work` and for `/tmp`.
- **Secret**: mounts app secrets as files (one file per secret). Useful for multi-line secrets like a PEM key.
- **Azure Files**: persistent shared storage (not needed here).

```yaml
properties:
  template:
    volumes:
      - name: work
        storageType: EmptyDir
    containers:
      - name: repo-mcp
        volumeMounts:
          - volumeName: work
            mountPath: /work
```

### 3.6 Logs

ACA sends **console logs** (your stdout/stderr, here the JSON lines from `common/logging.py`) and **system logs** (pulls, probe failures, scaling events, crashes) to the environment's Log Analytics workspace.

Live tail from the CLI:

```powershell
az containerapp logs show -g $RG -n orchestrator --follow --tail 50          # console
az containerapp logs show -g $RG -n orchestrator --type system --tail 50     # platform events
```

Query in Log Analytics (portal → `law-codeguardian` → Logs). With the classic log destination, tables are `ContainerAppConsoleLogs_CL` and `ContainerAppSystemLogs_CL` (environments configured with Azure Monitor diagnostic settings use `ContainerAppConsoleLogs` / `ContainerAppSystemLogs` without `_CL` and slightly different column names):

```kusto
ContainerAppConsoleLogs_CL
| where ContainerAppName_s == "orchestrator"
| extend j = parse_json(Log_s)
| where tostring(j.scan_id) == "pr-7-a1b2c3d"
| project TimeGenerated, level = tostring(j.level), msg = tostring(j.msg), RevisionName_s
| order by TimeGenerated asc
```

Because every service logs JSON with `scan_id`, you can follow one PR across all apps by dropping the `ContainerAppName_s` filter. Traces (OpenTelemetry to App Insights) come in Phase 13.

Ingestion takes a minute or two; `az containerapp logs show` is faster for live debugging.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Least privilege across nine apps

The shared `id-codeguard` identity has every data role (OpenAI, Search, Cosmos, Blob, Key Vault, AcrPull). If analysis-mcp, which processes attacker-controlled code, were compromised, the attacker could use that identity to read Key Vault secrets or write to Cosmos. Improvements, in order of value:

1. **Do not attach the identity for code** to apps that do not need Azure access: analysis-mcp and repo-mcp need **no** Azure data roles. Give them only `--registry-identity` for pulls (which requires the identity to be assigned to the app; if you want zero code-reachable identity, create a separate **pull-only** identity with AcrPull and nothing else).
2. **Secrets only where needed**: `webhook-secret` only on the orchestrator; `github-private-key` only on github-mcp (Rule 9: GitHub writes go through github-mcp only).
3. **Split identities** per role (for example `id-cg-pull` (AcrPull), `id-cg-agents` (OpenAI, Search, Cosmos, Blob), `id-cg-github` (Key Vault Secrets User on the GitHub secret only)). Key Vault RBAC can be scoped to a single secret.

For the capstone, at minimum do steps 1 and 2 and document step 3.

### 4.2 Who can call internal apps?

Internal ingress means "only from inside the environment". It does **not** mean "only from the orchestrator": any app in the environment can call any other. Phase 9 added the second layer: **Entra ID tokens** with the right audience, validated by each agent, and only the orchestrator's identity is allowed. Keep both layers. Also consider **IP restrictions** on the external orchestrator (GitHub publishes its webhook source IP ranges via its meta API) as a defence-in-depth extra, remembering that the HMAC signature check is the real authentication.

### 4.3 Long-running work and scale-in

The orchestrator returns `202` to GitHub quickly and runs the PR graph in the background. Scale-in or a new revision sends `SIGTERM` to the replica; after the termination grace period it is killed, together with any in-flight background run. Mitigations:

- `min-replicas 1` and a modest max for the orchestrator, so scale-in is rare;
- set `terminationGracePeriodSeconds` in the template (default 30 s; can be raised) and let uvicorn shut down gracefully;
- rely on the **LangGraph checkpointer** (Phase 8) so a run can resume after a restart, and a **watchdog** that fails closed any check run still `in_progress` past `SCAN_TIMEOUT_SECONDS` (the PLAN troubleshooting row "PR check never completes");
- for truly long work, move scans to a queue and a **Container Apps job** (4.6).

### 4.4 Rollouts and rollback

In single revision mode a bad image that fails probes never receives traffic: the rollout stalls and the old revision continues. A bad image that **passes** probes but misbehaves (for example approves everything) is the dangerous case. Rollback options:

```powershell
# 1. Redeploy the previous known-good tag (works in any mode)
az containerapp update -g $RG -n orchestrator --image "$ACR.azurecr.io/orchestrator:9f8e7d6"

# 2. Multiple revision mode: shift traffic back instantly (old revision must still be active)
az containerapp ingress traffic set -g $RG -n orchestrator --revision-weight orchestrator--9f8e7d6=100
```

Option 2 is faster (no new revision), which is why some teams keep the previous revision active for a while after each deploy. Skill 4 automates both.

### 4.5 Failure modes

| Symptom | Likely cause | Fix |
|---|---|---|
| Revision `Provisioning failed`, system log "unauthorized" pulling image | AcrPull missing, propagation delay, or no `--registry-identity` | Check role; wait ~5 min; set registry identity |
| Revision fails, "secret ... keyvaultref ... forbidden" | Identity lacks Key Vault Secrets User, or wrong `identityref` | Assign role on the vault; correct identity resource id |
| Container restarts repeatedly | Startup too slow for probes, crash on import, missing env var | `--type system` logs; startup probe; check `get_settings()` errors |
| `DefaultAzureCredential` fails in app | `AZURE_CLIENT_ID` not set for user-assigned MI | Set it to the identity's client id |
| 404 from internal call | Wrong FQDN/domain, or app has no ingress | `az containerapp show --query properties.configuration.ingress` |
| 301 on internal POST | Plain HTTP redirected to HTTPS | Use `https://<app>.internal.<domain>` |
| AOAI 404 | Model name instead of deployment name | `CHAT_DEPLOYMENT=chat` |
| GitHub shows webhook timeouts | Orchestrator cold start or slow synchronous work | min 1 replica; return 202 before doing work |
| Webhook 401 | Secret mismatch, or body re-serialised before HMAC | Same value in GitHub App and Key Vault; hash raw body |
| Logs missing | Buffering, or querying the wrong table | `PYTHONUNBUFFERED=1`; check `_CL` vs non-`_CL` tables |

### 4.6 Jobs

A **Container Apps job** runs a container to completion instead of serving requests. Triggers: **manual**, **scheduled** (cron) or **event-driven** (KEDA scalers such as a queue). Examples that fit CodeGuardian:

- a nightly full-repository scan of `main` (scheduled job calling the orchestrator API, or running the graph directly);
- the RAG re-ingestion (`rag/ingest.py`) when knowledge documents change (manual job);
- a watchdog that fails closed stale check runs (scheduled every 5 minutes).

```powershell
az containerapp job create -g $RG -n nightly-scan --environment $CAE `
  --trigger-type Schedule --cron-expression "0 2 * * *" `
  --image "$ACR.azurecr.io/orchestrator:$TAG" --registry-server "$ACR.azurecr.io" `
  --registry-identity $IDENTITY_ID --mi-user-assigned $IDENTITY_ID `
  --replica-timeout 1800 --replica-retry-limit 0 `
  --command "python" --args "-m" "services.orchestrator.jobs.nightly_scan"
```

(Check `az containerapp job create --help` for the identity flag names in your CLI version.)

### 4.7 Dapr (overview, not required)

ACA can inject **Dapr** sidecars: building blocks for service invocation (with mTLS and retries), pub/sub, state stores, bindings and secrets, enabled per app (`--enable-dapr --dapr-app-id orchestrator --dapr-app-port 8000`). It would give you retries and mTLS between services and a queue abstraction for scans. CodeGuardian does not need it: A2A over internal ingress with Entra ID tokens already covers service calls, and the design stays portable to Docker Compose. Mention it in your design note as an option for queue-based scaling.

### 4.8 Cost

Consumption billing is per **vCPU-second**, per **GiB-second** and per **request**, with a monthly free grant per subscription (documented at the time of writing as 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests; check the pricing page). Replicas that are running but idle (because of `min-replicas`) are billed at a lower **idle** rate. Rough planning for CodeGuardian at demo settings (min 1 for all nine apps, 0.5 vCPU/1 GiB, analysis-mcp 1 vCPU/2 GiB) is mostly idle-rate cost; scale internal apps to 0 between sessions to cut it. Log Analytics ingestion is billed separately per GB; JSON logs without code snippets keep it small.

After the demo: `az containerapp update -g $RG -n <app> --min-replicas 0` for every app, or delete the apps (images stay in ACR), and keep the budget alert from Phase 1 active.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** `infra/deploy_apps.sh` deploys or updates all nine apps from the images built by `infra/build_images.sh` (Skill 2). Skill 4 replaces it with Bicep and GitHub Actions, but the script is the clearest way to learn every setting.

### 5.1 Before you deploy

1. **Key Vault secrets exist** (from Phase 10, `00_resources_setup.md` §6):

```powershell
$KV = "kv-codeguard4821"
az keyvault secret show --vault-name $KV -n webhook-secret --query id -o tsv
az keyvault secret show --vault-name $KV -n github-private-key --query id -o tsv
```

If missing, add them (Key Vault Secrets Officer role needed). Use a file for the PEM so it never sits in shell history:

```powershell
az keyvault secret set --vault-name $KV -n webhook-secret --value "<the-webhook-secret-from-the-GitHub-App>"
az keyvault secret set --vault-name $KV -n github-private-key --file "C:\keys\codeguardian-app.private-key.pem"
```

2. **Roles applied** for `id-codeguard`: AcrPull, Key Vault Secrets User, Cognitive Services OpenAI User, Search Index Data Contributor, Storage Blob Data Contributor, Cosmos DB Built-in Data Contributor (all from `infra/provision.sh`), plus **Foundry User** on the Foundry project for report-validator-agent (Phase 11, Skill 1).

3. **Images built** and `infra/.images.env` written.

### 5.2 Which settings go to which app

| App | Ingress | Env vars (besides common) | Secrets |
|---|---|---|---|
| orchestrator | **external** | all `*_A2A_URL`, `REPO_MCP_URL`, `GITHUB_MCP_URL`, `COSMOS_*`, `BLOB_*`, budgets | `webhook-secret` |
| scanner-agent | internal | `REPO_MCP_URL`, `ANALYSIS_MCP_URL`, `SEARCH_*`, `AOAI_*` | none |
| validator-agent | internal | `REPO_MCP_URL`, `AOAI_*`, `COSMOS_*`, `SEARCH_*` | none |
| report-agent | internal | `BLOB_*`, `AOAI_*` | none |
| report-validator-agent | internal | `REPO_MCP_URL`, `AOAI_*`, `FOUNDRY_PROJECT_ENDPOINT`, `FOUNDRY_AGENT_ID` | none |
| pr-gate-agent | internal | `GITHUB_MCP_URL`, `COSMOS_*`, `AOAI_*` | none |
| repo-mcp | internal | `WORK_DIR=/work` (+ EmptyDir) | none (clones public seeded repo, or gets a token from github-mcp design) |
| analysis-mcp | internal | `SCAN_TIMEOUT_SECONDS` | none; **no Azure identity for code** |
| github-mcp | internal | `GITHUB_APP_ID` | `github-private-key` |

"Common" env vars for every app: `AZURE_CLIENT_ID`, `LOG_LEVEL`, `MAX_FILES`, `MAX_TOKENS_PER_FILE`, `SCAN_TIMEOUT_SECONDS`, `MAX_REPORT_REBUILDS`, and later `APPLICATIONINSIGHTS_CONNECTION_STRING` (Phase 13; it is an ingestion string, but treat it as a secret reference to keep it out of templates).

The GitHub App private key: `common/config.py` has `github_private_key: SecretStr`, so the simplest wiring is `GITHUB_PRIVATE_KEY=secretref:github-private-key`. If your Phase 10 code reads a file via `GITHUB_PRIVATE_KEY_PATH` instead, mount a **Secret volume** and set `GITHUB_PRIVATE_KEY_PATH=/mnt/secrets/github-private-key` (YAML: a volume with `storageType: Secret` mounted at `/mnt/secrets`). Either way the key never appears in an env var value or image.

### 5.3 `infra/deploy_apps.sh`

```bash
#!/usr/bin/env bash
# infra/deploy_apps.sh - create or update all CodeGuardian Container Apps.
# Usage (Git Bash, repo root):  bash infra/deploy_apps.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/.deploy.env"          # RG, ACR, CAE, IDENTITY_ID, AOAI_ENDPOINT, ... (no secrets)
source "$HERE/.images.env"          # orchestrator=<acr>/orchestrator@sha256:..., ..., TAG=...

KV_NAME="kv-codeguard${SUF}"
KV_URI="https://${KV_NAME}.vault.azure.net"
CLIENT_ID="$(az identity show --ids "$IDENTITY_ID" --query clientId -o tsv)"
DOMAIN="$(az containerapp env show -g "$RG" -n "$CAE" --query properties.defaultDomain -o tsv)"
int() { echo "https://$1.internal.${DOMAIN}"; }

COMMON_ENV=(
  "AZURE_CLIENT_ID=$CLIENT_ID" "LOG_LEVEL=INFO"
  "AOAI_ENDPOINT=$AOAI_ENDPOINT" "AOAI_API_VERSION=2024-10-21"
  "CHAT_DEPLOYMENT=$CHAT_DEPLOYMENT" "EMBED_DEPLOYMENT=$EMBED_DEPLOYMENT"
  "SEARCH_ENDPOINT=$SEARCH_ENDPOINT" "SEARCH_INDEX=$SEARCH_INDEX"
  "COSMOS_ENDPOINT=$COSMOS_ENDPOINT" "COSMOS_DB=$COSMOS_DB"
  "BLOB_ACCOUNT_URL=$BLOB_ACCOUNT_URL" "REPORT_CONTAINER=$REPORT_CONTAINER"
  "KEYVAULT_URL=$KEYVAULT_URL"
  "REPO_MCP_URL=$(int repo-mcp)/mcp" "ANALYSIS_MCP_URL=$(int analysis-mcp)/mcp" "GITHUB_MCP_URL=$(int github-mcp)/mcp"
  "SCANNER_A2A_URL=$(int scanner-agent)" "VALIDATOR_A2A_URL=$(int validator-agent)"
  "REPORT_A2A_URL=$(int report-agent)" "REPORT_VALIDATOR_A2A_URL=$(int report-validator-agent)"
  "PRGATE_A2A_URL=$(int pr-gate-agent)"
  "MAX_FILES=200" "MAX_TOKENS_PER_FILE=6000" "SCAN_TIMEOUT_SECONDS=600" "MAX_REPORT_REBUILDS=2"
)

# deploy <name> <ingress> <min> <max> <cpu> <mem> <code_identity:yes|no> <secrets|-> [EXTRA_ENV=...]
#   <secrets> is one --secrets value list (space separated "name=keyvaultref:...,identityref:..."), or "-"
deploy() {
  local name=$1 ingress=$2 min=$3 max=$4 cpu=$5 mem=$6 code_id=$7 secrets=$8; shift 8
  local image; image="$(grep "^$name=" "$HERE/.images.env" | cut -d= -f2-)"
  local env=("${COMMON_ENV[@]}" "$@")                       # ONE env list per call
  local id_args=(--registry-server "$ACR.azurecr.io" --registry-identity "$IDENTITY_ID")
  [[ $code_id == yes ]] && id_args+=(--user-assigned "$IDENTITY_ID")
  if az containerapp show -g "$RG" -n "$name" -o none 2>/dev/null; then
    echo "==> update $name -> $image"
    if [[ $secrets != - ]]; then                             # secrets have their own command on update
      # shellcheck disable=SC2086
      az containerapp secret set -g "$RG" -n "$name" --secrets $secrets -o none
    fi
    az containerapp update -g "$RG" -n "$name" --image "$image" --revision-suffix "$TAG" \
      --min-replicas "$min" --max-replicas "$max" --set-env-vars "${env[@]}" -o none
  else
    echo "==> create $name ($ingress)"
    local sec_args=(); [[ $secrets != - ]] && read -r -a sec_args <<< "--secrets $secrets"
    az containerapp create -g "$RG" -n "$name" --environment "$CAE" --image "$image" \
      "${id_args[@]}" --target-port 8000 --ingress "$ingress" \
      --min-replicas "$min" --max-replicas "$max" --cpu "$cpu" --memory "$mem" \
      --scale-rule-name http-scale --scale-rule-type http --scale-rule-http-concurrency 20 \
      --revision-suffix "$TAG" "${sec_args[@]}" --env-vars "${env[@]}" -o none
  fi
}

GH_SECRET="github-private-key=keyvaultref:${KV_URI}/secrets/github-private-key,identityref:${IDENTITY_ID}"
WH_SECRET="webhook-secret=keyvaultref:${KV_URI}/secrets/webhook-secret,identityref:${IDENTITY_ID}"

# MCP servers first (agents depend on them), then agents, then the orchestrator.
deploy repo-mcp      internal 1 5 0.5 1.0Gi no  - WORK_DIR=/work
deploy analysis-mcp  internal 1 5 1.0 2.0Gi no  -
deploy github-mcp    internal 1 3 0.5 1.0Gi yes "$GH_SECRET" \
  "GITHUB_APP_ID=${GITHUB_APP_ID:?set GITHUB_APP_ID}" "GITHUB_PRIVATE_KEY=secretref:github-private-key"
deploy scanner-agent          internal 1 5 0.5 1.0Gi yes -
deploy validator-agent        internal 1 5 0.5 1.0Gi yes -
deploy report-agent           internal 1 3 0.5 1.0Gi yes -
deploy report-validator-agent internal 1 3 0.5 1.0Gi yes - \
  "FOUNDRY_PROJECT_ENDPOINT=${FOUNDRY_PROJECT_ENDPOINT:-}" "FOUNDRY_AGENT_ID=${FOUNDRY_AGENT_ID:-}"
deploy pr-gate-agent          internal 1 3 0.5 1.0Gi yes -
deploy orchestrator  external 1 5 0.5 1.0Gi yes "$WH_SECRET" "WEBHOOK_SECRET=secretref:webhook-secret"

FQDN="$(az containerapp show -g "$RG" -n orchestrator --query properties.configuration.ingress.fqdn -o tsv)"
echo "Orchestrator: https://$FQDN   (webhook: https://$FQDN/webhooks/github)"
```

Notes and caveats (the CLI has quirks worth knowing):

- The helper builds **one** env-var list per app (common + extras), because passing `--env-vars` twice is not reliable across CLI versions. Verify with `az containerapp show -g $RG -n <app> --query "properties.template.containers[0].env[].name"`.
- **Secrets on update**: `az containerapp update` does not take `--secrets`, so the helper uses `az containerapp secret set` for existing apps and `--secrets` only on create. A secret must exist before an env var references it.
- `--registry-identity` requires the identity to be assigned to the app; for apps where `code_id=no`, the CLI assigns the identity for registry use. If you want analysis-mcp to have **no** code-reachable Azure identity, create a separate pull-only identity (section 4.1) and use it here.
- **Probes and volumes** need the YAML step (3.4, 3.5): after the first create, export each app's YAML, add probes (and the `/work` EmptyDir for repo-mcp, plus `terminationGracePeriodSeconds` for the orchestrator), and apply with `az containerapp update --yaml`. Commit those YAML files under `infra/apps/` so they are repeatable. Skill 4's Bicep puts all of this in one template.
- Deploying by **digest** (`image@sha256:...`) gives the strongest guarantee; the revision suffix carries the commit for readability.

### 5.4 Verify the deployment

```powershell
$FQDN = az containerapp show -g $RG -n orchestrator --query properties.configuration.ingress.fqdn -o tsv
curl.exe -s "https://$FQDN/health"                         # {"status":"ok"}

# Internal apps must NOT be reachable from your laptop:
$SCAN = az containerapp show -g $RG -n scanner-agent --query properties.configuration.ingress.fqdn -o tsv
curl.exe -s -m 10 "https://$SCAN/health"                    # fails (no public DNS/route)

az containerapp list -g $RG --query "[].{name:name, ingress:properties.configuration.ingress.external, fqdn:properties.configuration.ingress.fqdn, rev:properties.latestRevisionName}" -o table
az containerapp logs show -g $RG -n orchestrator --tail 20
```

Then run a full scan through the API (`POST /scans`) and follow its `scan_id` in Log Analytics with the KQL from 3.6. Every hop should appear with the same `scan_id`.

### 5.5 Point the GitHub webhook at the orchestrator

During Phase 10 you used a smee.io channel to forward webhooks to your laptop. Now switch to Azure:

1. GitHub → **Settings → Developer settings → GitHub Apps → your CodeGuardian app → General**.
2. **Webhook URL**: `https://<orchestrator-fqdn>/webhooks/github`.
3. **Webhook secret**: unchanged; it must equal the Key Vault secret `webhook-secret`. If you rotate it, update both, then restart the orchestrator revision so the secret reference refreshes:

```powershell
$REV = az containerapp show -g $RG -n orchestrator --query properties.latestRevisionName -o tsv
az containerapp revision restart -g $RG -n orchestrator --revision $REV
```

4. Save. In **Advanced → Recent Deliveries**, use **Redeliver** on an old `pull_request` event: expect HTTP **202** quickly (or 200, depending on your handler).
5. Open a test PR in the seeded repository with the SQL injection change. Expect the check run **CodeGuardian AI** to go *in progress* then *failure*, and a `REQUEST_CHANGES` review. Open a docs-only PR: expect *success* and `APPROVE`.
6. Confirm in Log Analytics that the webhook delivery id and the `scan_id` appear in the orchestrator, pr-gate-agent and github-mcp logs.

If you get 401s, check that the secret matches exactly (no trailing newline from a file) and that the handler hashes the raw body (Phase 10).

### 5.6 Checkpoint (Phase 12 exit, deployment part)

- [ ] Nine apps running; only `orchestrator` has external ingress (`az containerapp list` shows `external: true` once).
- [ ] `GET https://<orchestrator-fqdn>/health` returns ok; internal apps unreachable from the internet.
- [ ] No literal secrets in any app template (`az containerapp show ... -o yaml` shows only `secretRef` and `keyVaultUrl`).
- [ ] A real PR triggers the deployed system and the check and review appear on GitHub.
- [ ] Logs for that PR are visible in Log Analytics with one `scan_id`.
- [ ] Probes configured; repo-mcp has an EmptyDir at `/work`.
- [ ] Scale settings documented; plan for scaling to 0 after the demo.

---

## 6. Hands-on exercises

**Exercise 1 (warm-up): external vs internal.** Deploy the quickstart image twice, once external and once internal. Call both from your laptop, then call the internal one from the external app's console (`az containerapp exec -g $RG -n <external-app> --command sh` then `wget -qO- https://<internal-fqdn>`; the quickstart image may need `curl`/`wget` available).
*You're done when* you can show the internal app is reachable only from inside the environment. Delete both apps afterwards.

<details><summary>Hint</summary>

The internal FQDN contains `.internal.`; public DNS does not resolve it to a reachable endpoint.
</details>

**Exercise 2 (warm-up): revisions.** Change an env var on a test app and list revisions. Then change the ingress target port and list again.
*You're done when* you can explain why the first created a new revision and the second did not.

<details><summary>Solution sketch</summary>

Env vars are template (revision-scoped) settings; ingress is app-level configuration.
</details>

**Exercise 3: Key Vault reference.** Create a test secret in Key Vault, reference it from a test app with `keyvaultref:`/`identityref:`, expose it as an env var, and print its **length** (not value) from the container.
*You're done when* the length matches, and `az containerapp show -o yaml` shows a `keyVaultUrl`, not the value.

<details><summary>Hint</summary>

If the revision fails with a forbidden error, the identity lacks Key Vault Secrets User on that vault, or the `identityref` is the wrong resource id.
</details>

**Exercise 4: cold start.** Set an internal agent to `--min-replicas 0`, wait until it scales to zero (`az containerapp replica list`), then time the first scan.
*You're done when* you have the cold-start latency and a decision about min replicas and A2A timeouts.

<details><summary>Solution sketch</summary>

Compare first-call vs warm-call latency. If the first call exceeds your A2A timeout, either raise the timeout for the first attempt, keep min 1, or pre-warm with a health call before scans.
</details>

**Exercise 5: canary.** Put the orchestrator in multiple revision mode, deploy a new tag, label it `green`, run the 10-PR test set against the label URL, then shift 100% traffic and deactivate the old revision.
*You're done when* you have run a full canary cycle and know the rollback command by heart.

<details><summary>Hint</summary>

GitHub webhooks go to the main FQDN, so test the green revision through the scan API on its label URL, not via webhooks.
</details>

**Exercise 6: KQL across services.** Write a query that lists, for one `scan_id`, the first and last log time per app and the total duration.
*You're done when* the query returns one row per app.

<details><summary>Solution sketch</summary>

```kusto
ContainerAppConsoleLogs_CL
| extend j = parse_json(Log_s)
| where tostring(j.scan_id) == "<id>"
| summarize first=min(TimeGenerated), last=max(TimeGenerated) by ContainerAppName_s
| extend duration = last - first
```
</details>

**Exercise 7 (project-level).** Implement `infra/deploy_apps.sh` plus the YAML probe/volume files and pass the checkpoint in 5.6.
*You're done when* every box is ticked and you have screenshots of the blocked and approved PRs from the deployed system.

<details><summary>Solution sketch</summary>

Order: KV secrets → roles check → MCP servers → agents → orchestrator → probes/volumes YAML → health and isolation checks → webhook URL switch → two test PRs → logs.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `containerapp` command not found / missing flags | Old CLI extension | `az extension add --name containerapp --upgrade` |
| Image pull unauthorized | AcrPull missing or `--registry-identity` not set | Assign role; set registry identity; wait for propagation |
| Revision stuck "Activating" then failed | Probe failing or crash at startup | `az containerapp logs show --type system`; console logs; probe paths and port 8000 |
| Key Vault reference fails | Missing Key Vault Secrets User or wrong identity | Role on vault; `identityref:` = identity **resource id** |
| `ManagedIdentityCredential` errors in code | `AZURE_CLIENT_ID` missing | Set identity client id env var |
| Agents cannot reach each other | Localhost URLs left in env, wrong domain | Use internal FQDNs from the env's default domain |
| 301/308 on internal calls | HTTP redirected to HTTPS | Use `https://` internal FQDNs |
| A2A works locally, 401 in Azure | Token audience/app id differs in Azure | Configure audiences per environment (Phase 9) |
| Webhook 401 | Secret mismatch / trailing newline / body not raw | Re-set secret, restart revision, check HMAC code |
| Webhook timeouts in GitHub | Cold start or synchronous work | min 1 orchestrator replica; return 202 fast |
| PR check stuck in progress | Replica killed mid-run | min replicas, grace period, checkpointer resume, watchdog job |
| New secret value not picked up | Secret refs refresh periodically | Restart the revision |
| `az containerapp update --secrets` rejected | Secrets are set with a separate command | `az containerapp secret set` |
| Logs table not found | `_CL` vs non-`_CL` naming | Check both table names |
| Costs higher than expected | min replicas everywhere, large CPU | Scale to 0 after demos; right-size CPU/memory |

---

## 8. Self-check quiz

1. What is the difference between an environment, an app, a revision and a replica?
2. Which settings create a new revision, and which do not?
3. How does one app call another internal app in the same environment?
4. Why is the orchestrator external and everything else internal? Is internal ingress enough on its own?
5. How do you reference a Key Vault secret from an app, and which role does the identity need?
6. Why set `AZURE_CLIENT_ID`?
7. What do `--registry-identity` and `--user-assigned` each do?
8. What is the trade-off of `--min-replicas 0`?
9. Name the three probe types and what each failure does.
10. Why must `/health` not call Azure OpenAI?
11. How do you roll back a bad orchestrator release?
12. Where do console logs go, and how do you follow one PR across services?
13. When would you use a Container Apps job?
14. Why give analysis-mcp no Azure identity for code?

<details><summary>Answers</summary>

1. Environment: shared boundary (network, logs, DNS). App: one service definition. Revision: immutable snapshot of the app template. Replica: running instance of a revision.
2. Template changes (image, env vars, CPU/memory, scale, probes, volumes) create revisions; app-level config (ingress, secrets, registries, traffic) does not.
3. Through internal ingress: `https://<app>.internal.<defaultDomain>` (or `http://<app>` by name).
4. Only the orchestrator receives webhooks and API calls (Rule 9). Internal ingress still allows any app in the environment to call; Entra ID token validation restricts callers to the orchestrator.
5. `--secrets "name=keyvaultref:<secret-uri>,identityref:<identity-resource-id>"` and `--env-vars VAR=secretref:name`; Key Vault Secrets User.
6. So `DefaultAzureCredential` picks the right user-assigned managed identity.
7. Registry identity: used by the platform to pull images. User-assigned: attaches the identity for application code tokens.
8. No cost when idle, but cold starts on the first request (latency, possible timeouts).
9. Startup (restart if never starts), liveness (restart), readiness (stop sending traffic).
10. A downstream outage would make the probe fail and cause restart loops; health should reflect the process, not dependencies.
11. Redeploy the previous commit tag, or in multiple revision mode shift traffic back to the previous active revision.
12. To the environment's Log Analytics workspace (`ContainerAppConsoleLogs_CL` or equivalent); query by `scan_id` across apps.
13. Run-to-completion work: scheduled scans, re-ingestion, watchdogs, queue-driven batch scans.
14. It processes attacker-controlled code; if compromised, it must not be able to obtain tokens for Key Vault, Cosmos or OpenAI.
</details>

---

## 9. Interview / design-review questions

**Q1. Why Container Apps and not AKS or App Service for CodeGuardian?**
<details><summary>Model answer</summary>

Nine small HTTP microservices with internal-only networking, scale to zero, revisions and managed identity: that is ACA's sweet spot. AKS adds cluster operations (upgrades, node pools, ingress controllers) without a feature we need. App Service is fine for a few web apps but has a weaker story for many internal microservices, event-driven scale and sidecars. If we later need custom networking policies, GPUs or operators, AKS becomes worth it.
</details>

**Q2. How do you guarantee the PR gate fails closed when the platform kills a replica mid-run?**
<details><summary>Model answer</summary>

Graceful shutdown with a grace period, minimum replicas for the orchestrator, checkpointed LangGraph runs that can resume, and an independent watchdog (scheduled job) that marks any check run older than the scan timeout as failure. Branch protection requires the check, so a missing or stuck check never allows a merge.
</details>

**Q3. Walk through a secret rotation for the webhook secret with zero downtime.**
<details><summary>Model answer</summary>

GitHub Apps have one webhook secret, so true overlap needs the handler to accept two secrets for a short window (current and next) by validating against either. Steps: add `webhook-secret-next` in Key Vault and reference it; deploy the handler accepting both; change the secret in GitHub; move the new value to `webhook-secret`; remove the old one and restart revisions. Without dual-secret support, accept a few failed deliveries and use GitHub's redeliver.
</details>

**Q4. How would you restrict which services can call `github-mcp`?**
<details><summary>Model answer</summary>

Internal ingress limits it to the environment. Add Entra ID authentication: github-mcp validates bearer tokens with its own audience and an allow-list of caller identities (pr-gate-agent and orchestrator only), which requires separate identities per service. Optionally use Container Apps' built-in authentication on ingress for the token check. Also, only github-mcp holds the GitHub App key.
</details>

**Q5. Your analysis-mcp app hits CPU limits during big scans. Options?**
<details><summary>Model answer</summary>

Scale out (lower HTTP concurrency target per replica so KEDA adds replicas sooner), scale up the CPU/memory pair, cap per-scan work (MAX_FILES, tool timeouts), or move heavy scans to event-driven jobs with a queue so each scan gets its own replica. Watch cost and Azure OpenAI rate limits, because more parallel scans also mean more parallel LLM calls downstream.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Container Apps environment** | Boundary for a group of apps: network, logs, DNS domain |
| **Workload profile** | Compute type of an environment (Consumption or Dedicated) |
| **Container app** | One service with ingress, scale, secrets, identity |
| **Revision** | Immutable snapshot of an app's template |
| **Replica** | Running instance of a revision |
| **Single / multiple revision mode** | One active revision vs several with traffic weights |
| **Ingress (external/internal)** | HTTP entry point from internet vs environment only |
| **Target port** | Container port ingress forwards to (8000) |
| **FQDN** | Fully qualified domain name of an app |
| **KEDA** | Kubernetes event-driven autoscaler behind ACA scale rules |
| **Scale to zero / cold start** | No replicas when idle / delay starting the first one |
| **Secret reference** | `secretref:` env var pointing at an app secret |
| **Key Vault reference** | App secret whose value is fetched from Key Vault via identity |
| **Registry identity** | Managed identity used for image pulls |
| **Probe** | Startup, liveness or readiness health check |
| **EmptyDir** | Ephemeral volume per replica |
| **Container Apps job** | Run-to-completion workload (manual, scheduled, event) |
| **Dapr** | Optional sidecar runtime for service invocation, pub/sub, state |

---

## 11. Further reading (official)

- Azure Container Apps documentation: https://learn.microsoft.com/azure/container-apps/
- Environments: https://learn.microsoft.com/azure/container-apps/environment
- Ingress overview: https://learn.microsoft.com/azure/container-apps/ingress-overview
- Communicate between container apps: https://learn.microsoft.com/azure/container-apps/connect-apps
- Revisions: https://learn.microsoft.com/azure/container-apps/revisions
- Traffic splitting: https://learn.microsoft.com/azure/container-apps/traffic-splitting
- Scaling: https://learn.microsoft.com/azure/container-apps/scale-app
- Manage secrets (incl. Key Vault references): https://learn.microsoft.com/azure/container-apps/manage-secrets
- Managed identities: https://learn.microsoft.com/azure/container-apps/managed-identity
- Pull images with managed identity: https://learn.microsoft.com/azure/container-apps/managed-identity-image-pull
- Health probes: https://learn.microsoft.com/azure/container-apps/health-probes
- Storage mounts (volumes): https://learn.microsoft.com/azure/container-apps/storage-mounts
- Log monitoring: https://learn.microsoft.com/azure/container-apps/log-monitoring
- Jobs: https://learn.microsoft.com/azure/container-apps/jobs
- Dapr integration: https://learn.microsoft.com/azure/container-apps/dapr-overview
- Billing: https://learn.microsoft.com/azure/container-apps/billing
- `az containerapp` reference: https://learn.microsoft.com/cli/azure/containerapp
- GitHub webhooks: https://docs.github.com/webhooks

---

## 12. Next step

Continue with **[Phase 12 · Skill 4: Infrastructure as Code (Bicep) and CI/CD](phase12_skill4_iac_bicep_and_cicd.md)** to turn `provision.sh` and `deploy_apps.sh` into reviewed Bicep templates and a GitHub Actions pipeline with OIDC.
