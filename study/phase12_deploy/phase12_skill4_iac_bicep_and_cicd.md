# Phase 12 · Skill 4: Infrastructure as Code (Bicep) and CI/CD (GitHub Actions)

| | |
|---|---|
| **Used in CodeGuardian** | Phase 12 ("one deploy script or Bicep") and the PLAN definition of done (*"All services deployed to Azure Container Apps from ACR by one script"*). You convert `infra/provision.sh` + `infra/deploy_apps.sh` into `infra/bicep/main.bicep` with modules in `infra/bicep/modules/`, parameter files `infra/bicep/main.dev.bicepparam` and `main.test.bicepparam`, and GitHub Actions workflows `.github/workflows/ci.yml` and `.github/workflows/deploy.yml` that authenticate to Azure with OIDC (no secrets). |
| **Prerequisites** | [Phase 12 · Skill 1](phase12_skill1_production_dockerfiles.md), [Skill 2](phase12_skill2_azure_container_registry.md), [Skill 3](phase12_skill3_azure_container_apps.md), [Phase 1 · Skill 1 · Azure fundamentals and CLI](../phase01_azure_foundation/phase1_skill1_azure_fundamentals_and_cli.md), [Phase 1 · Skill 3 · Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [Phase 2 · Skill 3 · pytest](../phase02_project_skeleton/phase2_skill3_pytest.md), [Phase 2 · Skill 4 · Code quality, Git and pre-commit](../phase02_project_skeleton/phase2_skill4_code_quality_git_precommit.md) |
| **Estimated study time** | 9 to 12 hours |

**Learning objectives.** By the end of this chapter you can:

1. Explain why infrastructure as code (IaC) matters: repeatability, review, drift detection, disaster recovery.
2. Compare ARM templates, Bicep and Terraform and choose deliberately.
3. Write Bicep from zero: resources, parameters, variables, outputs, modules, `existing` resources, loops, conditions, and role assignments with deterministic `guid()` names.
4. Preview changes with `what-if` and deploy with `az deployment group create`.
5. Convert `infra/provision.sh` into a modular `main.bicep`, and deploy CodeGuardian's Container Apps from Bicep with a commit-tagged image.
6. Use environment parameter files (`dev`, `test`).
7. Write GitHub Actions workflows from zero, authenticate to Azure with **OIDC federated credentials**, and build a test → build → scan → deploy pipeline with environments, approvals and rollback.

---

## 1. Why this skill exists

So far you have built CodeGuardian's Azure footprint with a Bash script (`provision.sh`) and a deploy script (`deploy_apps.sh`). Scripts are a big step up from clicking in the portal, but they have limits:

- **Imperative, not declarative.** A script says *how* ("create this, then that, `|| true` if it exists"). Re-running it is safe only because you wrote careful `show || create` guards. If someone changes a setting in the portal, the script does not notice.
- **Hard to review.** A reviewer reading a diff of 200 lines of Bash cannot easily see "this change opens the search service to the internet".
- **No preview.** You find out what a script does by running it.

**Infrastructure as code** describes the *desired state* in files that live in Git. A deployment engine compares desired state with actual state and makes the minimum changes. You get:

| Benefit | What it means for CodeGuardian |
|---|---|
| **Repeatability** | A fresh resource group (`rg-codeguardian-test`) is one command away; the capstone requires "repeatable in a new resource group". |
| **Review** | Infra changes go through PRs; reviewers see `ingress: external: true` change in a diff. |
| **Preview** | `what-if` shows creates, modifies and deletes before anything happens. |
| **Drift detection** | Re-running `what-if` reveals portal edits that diverged from Git. |
| **Disaster recovery** | Lost the resource group? Redeploy from Git (data restore is separate). |
| **Documentation** | The templates *are* the architecture inventory. |

Analogy: a script is a recipe ("chop, fry, add salt"); IaC is a photo of the finished dish plus a chef who looks at your current plate and adds exactly what is missing.

**CI/CD** (continuous integration / continuous delivery) is the other half: every change is tested, built, scanned and deployed by a pipeline, not by a laptop. With **OIDC**, the pipeline gets short-lived Azure tokens without storing any secret in GitHub.

```
 PR opened ─▶ ci.yml: ruff + pytest + bicep build/lint + what-if (read-only)
                │ merge to main
                ▼
 deploy.yml:  test ─▶ build 9 images (az acr build, tag = commit) ─▶ Trivy scan
                     ─▶ deploy infra+apps to DEV (Bicep, imageTag=commit) ─▶ smoke test
                     ─▶ [approval] ─▶ deploy to TEST ─▶ smoke test
 rollback:    workflow_dispatch(imageTag=<previous commit>) ─▶ redeploy apps
 auth:        GitHub OIDC token ─▶ Entra ID federated credential ─▶ Azure access token (minutes)
```

---

## 2. Level 1 · Foundations (beginner)

### 2.1 ARM, Bicep, Terraform

| | ARM templates (JSON) | **Bicep** | Terraform (HCL) |
|---|---|---|---|
| What it is | Azure Resource Manager's native template format | A Microsoft DSL that **compiles to ARM JSON** | HashiCorp's multi-cloud IaC tool |
| Syntax | verbose JSON | concise, typed, IDE support | concise HCL |
| State | none (Azure is the state) | none (Azure is the state) | **state file** you must store and lock |
| Day-0 support for new Azure features | yes | yes (same API versions as ARM) | via provider updates (often fast, sometimes later) |
| Multi-cloud | no | no | yes |
| Preview | what-if | what-if | `terraform plan` |
| Learning curve for Azure-only team | high (JSON) | low | medium |

CodeGuardian is Azure-only, the team is learning, and the capstone mentions "az scripts or Bicep", so this chapter uses **Bicep**. Terraform is an excellent choice for multi-cloud organisations; the concepts (desired state, plan, modules) transfer directly.

### 2.2 Install the tools

```powershell
az bicep install          # or: az bicep upgrade
az bicep version
```

Install the **Bicep extension for VS Code**: syntax highlighting, completion of resource types and API versions, inline validation and a visualiser. It is the single biggest productivity boost.

### 2.3 Your first Bicep file

A storage account in a test resource group (cheap, and deleted at the end):

```bicep
// hello.bicep
@description('Short lowercase suffix for globally unique names')
param suffix string = uniqueString(resourceGroup().id)

param location string = resourceGroup().location

var storageName = 'sthello${take(suffix, 8)}'

resource st 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

output blobEndpoint string = st.properties.primaryEndpoints.blob
```

Anatomy:

- **`param`**: an input, with type, optional default and decorators (`@description`, `@allowed`, `@minLength`, `@secure()`).
- **`var`**: a computed value. `uniqueString(resourceGroup().id)` returns a deterministic 13-character hash: same resource group, same value, every time. That is how Bicep gets "random-looking but stable" suffixes.
- **`resource <symbolic-name> '<type>@<api-version>'`**: a resource. The symbolic name (`st`) is used inside the file; `name:` is the Azure name.
- **References** like `st.properties.primaryEndpoints.blob` create implicit dependencies: Bicep orders deployments automatically.
- **`output`**: values returned after deployment.

Deploy it:

```powershell
az group create -n rg-bicep-hello -l centralindia
az deployment group what-if -g rg-bicep-hello -f hello.bicep        # preview
az deployment group create -g rg-bicep-hello -f hello.bicep --query properties.outputs
az deployment group create -g rg-bicep-hello -f hello.bicep         # run again: no changes
az group delete -n rg-bicep-hello --yes --no-wait
```

The second `create` does nothing to the storage account: deployments are **idempotent**. That is the property your Bash script had to emulate by hand.

### 2.4 What-if, explained

`what-if` compares the template with what exists and prints symbols:

```
Resource changes: 1 to create, 1 to modify, 0 to delete.
  + Microsoft.Storage/storageAccounts/sthello1a2b3c4d
  ~ Microsoft.KeyVault/vaults/kv-codeguard4821
    ~ properties.enableSoftDelete: false => true
  = Microsoft.App/managedEnvironments/cae-codeguardian   (no change)
  * Microsoft.Web/...   (ignore)
```

`+` create, `~` modify, `-` delete, `=` no change, `*` ignore, `!` deploy (cannot predict). Some properties appear as changes even when nothing changes ("noise"), usually read-only or defaulted properties. Learn to recognise noise, but never ignore a `-` or a change to networking, identity or access.

### 2.5 Deployment scopes and modes

Bicep deploys at a **scope**: resource group (default), subscription (to create resource groups, policies, budgets), management group or tenant. CodeGuardian deploys at **resource-group scope**; you create the group once with `az group create`.

ARM deployments run in **incremental** mode by default: resources in the template are created or updated; resources in the group but not in the template are **left alone**. *Complete* mode deletes anything not in the template: dangerous in a shared group, and not what you want while some resources (Foundry, App Insights) are still created by hand. Newer **deployment stacks** offer managed deletion with deny settings; worth reading about later.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Parameters, types and parameter files

```bicep
@allowed(['dev', 'test'])
param env string

@minLength(3)
param suffix string

@secure()
param someSecret string = ''      // @secure() hides the value in logs and deployment history
```

Parameter values come from a **`.bicepparam`** file (typed, checked against the template):

```bicep
// main.dev.bicepparam
using './main.bicep'
param env = 'dev'
param suffix = '4821'
param chatCapacity = 30
```

```powershell
az deployment group create -g rg-codeguardian-dev -f infra/bicep/main.bicep -p infra/bicep/main.dev.bicepparam
```

Never put secret values in parameter files that live in Git. CodeGuardian's secrets are **not** Bicep parameters at all: they live in Key Vault, and templates only reference their URIs.

### 3.2 Modules

A **module** is another Bicep file called from the main file. It keeps templates small and reusable:

```bicep
module registry 'modules/registry.bicep' = {
  name: 'registry'                         // deployment name (shows in the portal)
  params: { name: 'acrcodeguard${suffix}', location: location }
}

output acrLoginServer string = registry.outputs.loginServer
```

Modules have their own params and outputs. The main file wires them together, like functions.

### 3.3 Existing resources

Use `existing` to **reference** a resource you do not manage in this template (or that another module created), for example to read its properties or scope a role assignment to it:

```bicep
resource kv 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: 'kv-codeguard${suffix}'
}
var webhookSecretUri = '${kv.properties.vaultUri}secrets/webhook-secret'
```

`existing` never creates or changes the resource.

### 3.4 Loops and conditions

```bicep
var containers = ['findings', 'feedback', 'runs']

resource cosmosContainers 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for c in containers: {
  parent: cosmosDb
  name: c
  properties: {
    resource: { id: c, partitionKey: { paths: ['/repo'], kind: 'Hash' } }
  }
}]

param deployApps bool = false
module apps 'modules/apps.bicep' = if (deployApps) { ... }
```

Loops also work over arrays of objects, which is how CodeGuardian deploys nine Container Apps from one module (section 5.4).

### 3.5 Role assignments with `guid()`

A role assignment is a resource of type `Microsoft.Authorization/roleAssignments`. Its **name must be a GUID**, and it must be **deterministic**: if the name changes between deployments, ARM tries to create a duplicate assignment and fails with `RoleAssignmentExists`. Build the name with `guid()` from stable inputs:

```bicep
var acrPullRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identity.id, acrPullRoleId)     // same inputs -> same GUID, every deployment
  scope: acr                                         // assign on the registry, not the RG
  properties: {
    roleDefinitionId: acrPullRoleId
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'                // avoids replication-delay errors for new identities
  }
}
```

Use role definition **ids**, not names (names can be renamed, as the Foundry roles just were). The ids used in CodeGuardian:

| Role | Definition id |
|---|---|
| AcrPull | `7f951dda-4ed3-4680-a7ca-43fe172d538d` |
| Key Vault Secrets User | `4633458b-17de-408a-b874-0445c86b69e6` |
| Key Vault Secrets Officer | `b86a8fe4-44ce-4948-aee5-eccb2c155cd7` |
| Cognitive Services OpenAI User | `5e0bd9bd-7b93-4f28-af87-19fc36ad61bd` |
| Search Index Data Contributor | `8ebe5a00-799e-43f5-93ac-243d3dce84a7` |
| Search Service Contributor | `7ca78c08-252a-4471-8644-bb5ff32d4ba0` |
| Storage Blob Data Contributor | `ba92f5b4-2d11-453d-a403-e96b0029c9fe` |
| Foundry User (formerly Azure AI User) | `53ca6127-db72-4b80-b1b0-d745d6d5456d` |

Verify any id with `az role definition list --name "<role name>" --query "[].name" -o tsv`. Cosmos DB data-plane roles are different: they use `Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments` with the built-in data contributor definition `00000000-0000-0000-0000-000000000002` (the same id `provision.sh` uses).

**Who may deploy role assignments?** Creating role assignments requires `Microsoft.Authorization/roleAssignments/write`, which **Contributor does not have**. The deploying identity needs Owner, User Access Administrator or **Role Based Access Control Administrator** (preferably with a condition limiting which roles it can assign). This matters for the pipeline identity in section 3.8.

### 3.6 Linting, building and decompiling

```powershell
az bicep build -f infra/bicep/main.bicep            # compile to ARM JSON; errors and warnings
az bicep lint -f infra/bicep/main.bicep             # linter rules (configurable in bicepconfig.json)
az bicep decompile -f some-arm-template.json        # ARM JSON -> Bicep (a starting point, needs cleanup)
```

Useful linter rules to keep at "error": `no-hardcoded-env-urls`, `secure-parameter-default`, `outputs-should-not-contain-secrets`, `use-recent-api-versions` (as a warning).

You can also export the current state of a resource group as a starting point (`az group export` → ARM JSON → decompile). It produces verbose, noisy code; hand-written modules are easier to maintain.

### 3.7 GitHub Actions from zero

A **workflow** is a YAML file in `.github/workflows/`. It has **triggers** (`on:`), **jobs** (run on **runners**, in parallel unless `needs:` orders them) and **steps** (shell commands or reusable **actions**).

```yaml
# .github/workflows/hello.yml
name: hello
on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:            # manual "Run workflow" button
jobs:
  greet:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Say hello
        run: echo "commit ${{ github.sha }} on ${{ github.ref_name }}"
```

Key concepts:

- **Contexts** `${{ github.sha }}`, `${{ secrets.X }}`, `${{ vars.X }}` (non-secret configuration variables), `${{ needs.<job>.outputs.<name> }}`.
- **`permissions:`** sets what the job's `GITHUB_TOKEN` can do. Default to least privilege (`contents: read`) and add only what you need (`id-token: write` for OIDC).
- **Environments** (`environment: dev`) group protection rules (required reviewers, wait timers, branch restrictions) and environment-scoped variables/secrets. A job that targets a protected environment pauses until approved.
- **Concurrency** (`concurrency: deploy-dev`) prevents two deployments to the same environment at once.
- **Pin actions** to a major version (`@v4`) at minimum; security-sensitive organisations pin to a full commit SHA.

### 3.8 OIDC: Azure login without secrets

The old way stored a service principal **client secret** in GitHub secrets. It expires, leaks, and has to be rotated. The modern way is **workload identity federation (OIDC)**:

1. GitHub issues the job a short-lived **OIDC token** signed by `https://token.actions.githubusercontent.com`, with a **subject** like `repo:<owner>/<repo>:environment:dev`.
2. In Entra ID, an app registration (or a user-assigned managed identity) has a **federated credential** that trusts tokens with exactly that issuer, subject and audience (`api://AzureADTokenExchange`).
3. `azure/login` exchanges the GitHub token for an Azure access token. Nothing secret is stored anywhere.

Set it up (PowerShell; replace `<owner>/<repo>`):

```powershell
$REPO = "<owner>/<repo>"
$SUB = az account show --query id -o tsv
$TENANT = az account show --query tenantId -o tsv

$APP_ID = az ad app create --display-name "gh-codeguardian-deploy" --query appId -o tsv
az ad sp create --id $APP_ID | Out-Null

# One federated credential per GitHub environment (subject must match EXACTLY)
foreach ($envName in "dev", "test") {
  $fc = @{
    name      = "gh-env-$envName"
    issuer    = "https://token.actions.githubusercontent.com"
    subject   = "repo:${REPO}:environment:$envName"
    audiences = @("api://AzureADTokenExchange")
  } | ConvertTo-Json
  $fc | Out-File -Encoding utf8 fc.json
  az ad app federated-credential create --id $APP_ID --parameters fc.json
}
# Optional: for PR what-if jobs (no environment), a pull_request subject:
#   subject = "repo:${REPO}:pull_request"
Remove-Item fc.json

# Roles: deploy resources + create role assignments, scoped to each resource group
$SP_OID = az ad sp show --id $APP_ID --query id -o tsv
foreach ($rg in "rg-codeguardian-dev", "rg-codeguardian-test") {
  $RG_ID = az group show -n $rg --query id -o tsv
  az role assignment create --assignee-object-id $SP_OID --assignee-principal-type ServicePrincipal --role Contributor --scope $RG_ID
  az role assignment create --assignee-object-id $SP_OID --assignee-principal-type ServicePrincipal `
    --role "Role Based Access Control Administrator" --scope $RG_ID
}
"AZURE_CLIENT_ID=$APP_ID  AZURE_TENANT_ID=$TENANT  AZURE_SUBSCRIPTION_ID=$SUB"
```

In GitHub: **Settings → Environments** → create `dev` and `test` (add **required reviewers** to `test`). Under **Settings → Secrets and variables → Actions → Variables**, add `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`. These are identifiers, not secrets; storing them as *variables* is fine (some teams store them as secrets anyway to reduce noise).

In a workflow:

```yaml
permissions:
  id-token: write      # allow requesting the OIDC token
  contents: read
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: dev   # subject becomes repo:<owner>/<repo>:environment:dev
    steps:
      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
      - run: az account show --query name -o tsv
```

If login fails with *"No matching federated identity record found for presented assertion subject"*, the subject in the error message shows exactly what GitHub sent; compare it character by character with the federated credential (environment name case, `pull_request` vs `ref:refs/heads/main`).

Hardening the role: `Role Based Access Control Administrator` can be restricted with a **condition** so the pipeline can only assign the specific roles your templates use (AcrPull, Key Vault Secrets User, and so on), not Owner. Configure that condition in the portal's role-assignment wizard ("Constrain roles"). Alternatively, keep role assignments out of the pipeline's template and create them once by hand; then Contributor is enough.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Drift and how to handle it

Drift is any difference between Git and Azure: a scale rule edited in the portal during an incident, a firewall rule added by hand. Practices:

- Run `what-if` on a schedule (nightly workflow) and alert if it shows changes on `main`.
- Treat the portal as read-only for anything managed by Bicep; emergency changes are followed by a PR that codifies them.
- Resource locks (`CanNotDelete`) on the resource group for prod-like environments.

### 4.2 Secrets in IaC

- **Never** put secret values in templates, parameter files or pipeline logs. Use `@secure()` for any parameter that must carry a secret, and never output it.
- Key Vault secret **values** (`webhook-secret`, `github-private-key`) are set out of band (by a person, `az keyvault secret set`), not by the pipeline. Templates reference secret **URIs** only.
- `listKeys()` (for example the Log Analytics shared key the Container Apps environment needs) is acceptable inside a template because the value goes straight into another resource and is not output. Prefer identity-based options when the resource supports them.

### 4.3 Ordering problems and the chicken-and-egg of apps and images

Container Apps need an image that exists in ACR; ACR is created by the same template; images are built after the registry exists. Solve it with **two phases**:

1. **Infra deployment** (`deployApps=false`): identity, registry, data services, Key Vault, environment, roles.
2. **Build images** with `az acr build` (tag = commit).
3. **App deployment** (`deployApps=true imageTag=<commit>`): the nine Container Apps.

Also watch for:

- **Role propagation**: a Container App created seconds after its AcrPull assignment may fail to pull. Assign roles in phase 1, so they have minutes to propagate before phase 3.
- **Azure OpenAI deployments** on the same account can conflict when created in parallel. Make the second depend on the first (`dependsOn`) or use `@batchSize(1)` in a loop.
- **Soft-deleted Key Vaults and Cognitive Services accounts**: deleting and recreating with the same name fails until you purge or recover. Plan names and cleanup accordingly.

### 4.4 Pipeline security

- **OIDC only**, no stored cloud credentials.
- **Least privilege per job**: the CI job on PRs (untrusted code from forks) must not get deploy credentials. Use separate federated credentials and, for PR what-if, a **Reader**-only identity.
- **Protected environments** with required reviewers for anything beyond dev.
- **Pin actions** and review third-party actions; a compromised action runs with your token.
- **Don't echo secrets**; GitHub masks registered secrets, but values derived from them are not masked automatically.
- **Supply chain**: the pipeline builds from the exact commit, scans images, records digests and SBOMs.

### 4.5 Rollback strategies

| Strategy | How | Speed | Notes |
|---|---|---|---|
| Redeploy previous tag | Run the deploy with `imageTag=<previous commit>` | minutes | Works in any revision mode; images must still exist (locked tags, purge `--keep`) |
| Traffic shift | `az containerapp ingress traffic set --revision-weight <prev>=100` | seconds | Multiple revision mode; previous revision kept active |
| Git revert | Revert the commit, pipeline redeploys | slowest | Keeps Git and Azure in sync; do it after an emergency rollback |

Infra changes (Bicep) roll back by deploying the previous template version, but **not everything is reversible** (deleted data, changed SKUs, purge-protected vaults). That is why `what-if` review matters more for infra than for app images.

### 4.6 Testing IaC

- `az bicep build` and `lint` on every PR.
- `what-if` on every PR against dev (read-only identity), output posted to the job summary.
- Deploy to an **ephemeral** resource group nightly and tear it down (catches "only works because the resource already exists" bugs).
- After deploy: smoke tests (`/health`, one scan API call) gate promotion.

### 4.7 Cost of CI/CD

GitHub-hosted runner minutes (free allowance for public repos, quota for private), ACR Tasks build minutes, and the Azure resources of each environment. A second environment (`test`) roughly doubles the fixed cost of the data services (AI Search Basic, Cosmos, Azure OpenAI capacity does not cost when idle on Standard pay-per-token). For the capstone, `test` can be created for the demo of repeatability and deleted afterwards.

---

## 5. Level 4 · Applying it in CodeGuardian

> **You will build this.** The structure below mirrors `infra/provision.sh` resource by resource, then adds the Container Apps from Skill 3. Copy it into `infra/bicep/`, then fix API versions with the VS Code Bicep extension (it suggests the latest versions; the ones shown are known-good versions at the time of writing).

### 5.1 Layout

```
infra/
  provision.sh, smoke_test.py         # existing (keep for reference)
  build_images.sh, deploy_apps.sh     # Skills 2 and 3
  bicep/
    bicepconfig.json
    main.bicep
    main.dev.bicepparam
    main.test.bicepparam
    modules/
      monitoring.bicep      # Log Analytics (+ App Insights)
      identity.bicep        # user-assigned identity id-codeguard
      registry.bicep        # ACR + AcrPull
      keyvault.bicep        # Key Vault (RBAC) + Secrets User / Officer
      openai.bicep          # Azure OpenAI + chat/embed deployments + OpenAI User
      search.bicep          # AI Search (aadOrApiKey) + roles
      cosmos.bicep          # Cosmos account, db, containers, data-plane role
      storage.bicep         # Storage + reports container + Blob role
      cae.bicep             # Container Apps environment
      containerapp.bicep    # ONE app (used in a loop)
```

### 5.2 `main.bicep`

```bicep
// infra/bicep/main.bicep
targetScope = 'resourceGroup'

@allowed(['dev', 'test'])
param env string

@description('Name suffix. To adopt resources created by provision.sh, use the SUF value from infra/.deploy.env.')
@minLength(3)
param suffix string

param location string = resourceGroup().location

@description('Object id of a developer to receive data-plane roles for local work (dev only). Empty = none.')
param developerObjectId string = ''

param chatModel object = { name: 'gpt-4.1', version: '2025-04-14', capacity: 30 }
param embedModel object = { name: 'text-embedding-3-large', version: '1', capacity: 30 }

@description('Deploy the Container Apps (phase 3). Requires images tagged imageTag in the registry.')
param deployApps bool = false
param imageTag string = ''

param githubAppId string = ''
param foundryProjectEndpoint string = ''
param foundryAgentId string = ''

var names = {
  law: 'law-codeguardian'
  cae: 'cae-codeguardian'
  identity: 'id-codeguard'
  acr: 'acrcodeguard${suffix}'
  aoai: 'aoai-codeguard${suffix}'
  search: 'srch-codeguard${suffix}'
  cosmos: 'cosmos-codeguard${suffix}'
  storage: 'stcodeguard${suffix}'
  kv: 'kv-codeguard${suffix}'
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: { name: names.law, location: location }
}

module identity 'modules/identity.bicep' = {
  name: 'identity'
  params: { name: names.identity, location: location }
}

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: { name: names.acr, location: location, pullPrincipalId: identity.outputs.principalId }
}

module keyvault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    name: names.kv
    location: location
    readerPrincipalId: identity.outputs.principalId
    officerPrincipalId: developerObjectId
  }
}

module openai 'modules/openai.bicep' = {
  name: 'openai'
  params: {
    name: names.aoai
    location: location
    chatModel: chatModel
    embedModel: embedModel
    userPrincipalIds: empty(developerObjectId) ? [identity.outputs.principalId] : [identity.outputs.principalId, developerObjectId]
  }
}

module search 'modules/search.bicep' = {
  name: 'search'
  params: {
    name: names.search
    location: location
    principalIds: empty(developerObjectId) ? [identity.outputs.principalId] : [identity.outputs.principalId, developerObjectId]
  }
}

module cosmos 'modules/cosmos.bicep' = {
  name: 'cosmos'
  params: {
    name: names.cosmos
    location: location
    databaseName: 'codeguardian'
    principalIds: empty(developerObjectId) ? [identity.outputs.principalId] : [identity.outputs.principalId, developerObjectId]
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    name: names.storage
    location: location
    containerName: 'reports'
    principalIds: empty(developerObjectId) ? [identity.outputs.principalId] : [identity.outputs.principalId, developerObjectId]
  }
}

module cae 'modules/cae.bicep' = {
  name: 'cae'
  params: { name: names.cae, location: location, logAnalyticsName: names.law }
  dependsOn: [monitoring]
}

// ---------------- phase 3: Container Apps ----------------
var domain = cae.outputs.defaultDomain
var internal = {
  repoMcp: 'https://repo-mcp.internal.${domain}/mcp'
  analysisMcp: 'https://analysis-mcp.internal.${domain}/mcp'
  githubMcp: 'https://github-mcp.internal.${domain}/mcp'
}
var commonEnv = [
  { name: 'AZURE_CLIENT_ID', value: identity.outputs.clientId }
  { name: 'LOG_LEVEL', value: 'INFO' }
  { name: 'AOAI_ENDPOINT', value: openai.outputs.endpoint }
  { name: 'AOAI_API_VERSION', value: '2024-10-21' }
  { name: 'CHAT_DEPLOYMENT', value: 'chat' }
  { name: 'EMBED_DEPLOYMENT', value: 'embed' }
  { name: 'SEARCH_ENDPOINT', value: search.outputs.endpoint }
  { name: 'SEARCH_INDEX', value: 'security-knowledge' }
  { name: 'COSMOS_ENDPOINT', value: cosmos.outputs.endpoint }
  { name: 'COSMOS_DB', value: 'codeguardian' }
  { name: 'BLOB_ACCOUNT_URL', value: storage.outputs.blobEndpoint }
  { name: 'REPORT_CONTAINER', value: 'reports' }
  { name: 'KEYVAULT_URL', value: keyvault.outputs.uri }
  { name: 'REPO_MCP_URL', value: internal.repoMcp }
  { name: 'ANALYSIS_MCP_URL', value: internal.analysisMcp }
  { name: 'GITHUB_MCP_URL', value: internal.githubMcp }
  { name: 'SCANNER_A2A_URL', value: 'https://scanner-agent.internal.${domain}' }
  { name: 'VALIDATOR_A2A_URL', value: 'https://validator-agent.internal.${domain}' }
  { name: 'REPORT_A2A_URL', value: 'https://report-agent.internal.${domain}' }
  { name: 'REPORT_VALIDATOR_A2A_URL', value: 'https://report-validator-agent.internal.${domain}' }
  { name: 'PRGATE_A2A_URL', value: 'https://pr-gate-agent.internal.${domain}' }
  { name: 'MAX_FILES', value: '200' }
  { name: 'MAX_TOKENS_PER_FILE', value: '6000' }
  { name: 'SCAN_TIMEOUT_SECONDS', value: '600' }
  { name: 'MAX_REPORT_REBUILDS', value: '2' }
]

var minReplicas = env == 'dev' ? 0 : 1
var apps = [
  { name: 'orchestrator', external: true, min: 1, max: 5, cpu: '0.5', memory: '1Gi', codeIdentity: true
    secrets: [{ name: 'webhook-secret', keyVaultUrl: '${keyvault.outputs.uri}secrets/webhook-secret' }]
    env: [{ name: 'WEBHOOK_SECRET', secretRef: 'webhook-secret' }], workDir: false }
  { name: 'scanner-agent', external: false, min: minReplicas, max: 5, cpu: '0.5', memory: '1Gi', codeIdentity: true, secrets: [], env: [], workDir: false }
  { name: 'validator-agent', external: false, min: minReplicas, max: 5, cpu: '0.5', memory: '1Gi', codeIdentity: true, secrets: [], env: [], workDir: false }
  { name: 'report-agent', external: false, min: minReplicas, max: 3, cpu: '0.5', memory: '1Gi', codeIdentity: true, secrets: [], env: [], workDir: false }
  { name: 'report-validator-agent', external: false, min: minReplicas, max: 3, cpu: '0.5', memory: '1Gi', codeIdentity: true, secrets: []
    env: [
      { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
      { name: 'FOUNDRY_AGENT_ID', value: foundryAgentId }
    ], workDir: false }
  { name: 'pr-gate-agent', external: false, min: minReplicas, max: 3, cpu: '0.5', memory: '1Gi', codeIdentity: true, secrets: [], env: [], workDir: false }
  { name: 'repo-mcp', external: false, min: minReplicas, max: 5, cpu: '0.5', memory: '1Gi', codeIdentity: false, secrets: []
    env: [{ name: 'WORK_DIR', value: '/work' }], workDir: true }
  { name: 'analysis-mcp', external: false, min: minReplicas, max: 5, cpu: '1.0', memory: '2Gi', codeIdentity: false, secrets: [], env: [], workDir: false }
  { name: 'github-mcp', external: false, min: minReplicas, max: 3, cpu: '0.5', memory: '1Gi', codeIdentity: true
    secrets: [{ name: 'github-private-key', keyVaultUrl: '${keyvault.outputs.uri}secrets/github-private-key' }]
    env: [
      { name: 'GITHUB_APP_ID', value: githubAppId }
      { name: 'GITHUB_PRIVATE_KEY', secretRef: 'github-private-key' }
    ], workDir: false }
]

module containerApps 'modules/containerapp.bicep' = [for a in apps: if (deployApps) {
  name: 'app-${a.name}'
  params: {
    name: a.name
    location: location
    environmentId: cae.outputs.id
    image: '${registry.outputs.loginServer}/${a.name}:${imageTag}'
    registryServer: registry.outputs.loginServer
    identityId: identity.outputs.id
    attachIdentityForCode: a.codeIdentity
    external: a.external
    minReplicas: a.min
    maxReplicas: a.max
    cpu: a.cpu
    memory: a.memory
    secrets: a.secrets
    env: concat(commonEnv, a.env)
    revisionSuffix: imageTag
    mountWorkDir: a.workDir
  }
}]

output acrName string = names.acr
output acrLoginServer string = registry.outputs.loginServer
output orchestratorFqdn string = deployApps ? 'orchestrator.${domain}' : ''
```

Things to notice:

- **Names are the same as `provision.sh`** (`acrcodeguard<suffix>`, `kv-codeguard<suffix>`, `id-codeguard`, `cae-codeguardian`, `law-codeguardian`), so passing `suffix=<SUF from .deploy.env>` makes Bicep **adopt** the resources you already have. Run `what-if` first and read every `~` carefully: Bicep will set properties to what the template says.
- **Phase separation** via `deployApps`, and the image tag is a parameter. The pipeline passes the commit.
- **Secrets are URIs**, never values. Key Vault secret values stay out of Git and out of the pipeline.
- **Least privilege**: `repo-mcp` and `analysis-mcp` set `codeIdentity: false` (Skill 3, 4.1). They still pull images with the registry identity.
- `orchestratorFqdn` is predictable for external apps (`<app>.<defaultDomain>`); the module also outputs the real FQDN if you prefer to reference it.

> The `apps` array uses compact objects with commas on some lines. Recent Bicep versions accept commas between properties; if yours rejects the mix of commas and newlines, put each property on its own line (or upgrade with `az bicep upgrade`).

> The `if` inside a `for` (`[for a in apps: if (deployApps) {...}]`) is valid Bicep: a filtered loop. When `deployApps` is false, no apps are deployed.

### 5.3 Two representative modules

**Registry with AcrPull** (`modules/registry.bicep`):

```bicep
param name string
param location string
param pullPrincipalId string

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: name
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

var acrPull = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, pullPrincipalId, acrPull)
  scope: acr
  properties: { roleDefinitionId: acrPull, principalId: pullPrincipalId, principalType: 'ServicePrincipal' }
}

output id string = acr.id
output loginServer string = acr.properties.loginServer
```

**Cosmos DB with containers and the data-plane role** (`modules/cosmos.bicep`):

```bicep
param name string
param location string
param databaseName string
param principalIds array

resource account 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: name
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    locations: [{ locationName: location, failoverPriority: 0 }]
    disableLocalAuth: false          // set true once nothing uses keys (COSMOS_KEY blank everywhere)
    consistencyPolicy: { defaultConsistencyLevel: 'Session' }
  }
}

resource db 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-05-15' = {
  parent: account
  name: databaseName
  properties: { resource: { id: databaseName } }
}

resource containers 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-05-15' = [for c in ['findings', 'feedback', 'runs']: {
  parent: db
  name: c
  properties: { resource: { id: c, partitionKey: { paths: ['/repo'], kind: 'Hash' } } }
}]

// Built-in Data Contributor (data plane), same id provision.sh uses
var dataContributor = '${account.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
resource dataRoles 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [for p in principalIds: {
  parent: account
  name: guid(account.id, p, dataContributor)
  properties: { roleDefinitionId: dataContributor, principalId: p, scope: account.id }
}]

output endpoint string = account.properties.documentEndpoint
```

The other data modules follow the same shape: resource, child resources, role assignments with `guid()`, outputs of endpoints. Translate them one-for-one from `provision.sh`:

| `provision.sh` command | Bicep resource |
|---|---|
| `az monitor log-analytics workspace create` | `Microsoft.OperationalInsights/workspaces@2022-10-01` |
| `az containerapp env create --logs-workspace-id ...` | `Microsoft.App/managedEnvironments@2024-03-01` with `appLogsConfiguration` (`customerId`, `sharedKey: law.listKeys().primarySharedKey`) |
| `az acr create --sku Basic --admin-enabled false` | `Microsoft.ContainerRegistry/registries@2023-07-01` |
| `az cognitiveservices account create --kind OpenAI` | `Microsoft.CognitiveServices/accounts@2024-10-01` (`kind: 'OpenAI'`, `properties.customSubDomainName`) |
| `... deployment create --deployment-name chat/embed` | `Microsoft.CognitiveServices/accounts/deployments@2024-10-01` (`sku: { name: 'Standard', capacity }`, `properties.model`), embed `dependsOn` chat |
| `az search service create --auth-options aadOrApiKey` | `Microsoft.Search/searchServices@2023-11-01` with `authOptions.aadOrApiKey.aadAuthFailureMode: 'http401WithBearerChallenge'` |
| `az cosmosdb create` + database + containers | as above |
| `az storage account create` + container | `Microsoft.Storage/storageAccounts@2023-01-01` + `blobServices/containers` |
| `az keyvault create --enable-rbac-authorization` | `Microsoft.KeyVault/vaults@2023-07-01` with `enableRbacAuthorization: true` |
| `az identity create` | `Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31` |
| `az role assignment create` | `Microsoft.Authorization/roleAssignments@2022-04-01` with `guid()` |
| `az cosmosdb sql role assignment create` | `Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments` |
| writing `.deploy.env` | `output` values (`az deployment group show --query properties.outputs`) |

### 5.4 The Container App module

```bicep
// infra/bicep/modules/containerapp.bicep
param name string
param location string
param environmentId string
param image string
param registryServer string
param identityId string
param attachIdentityForCode bool = true
param external bool = false
param minReplicas int = 0
param maxReplicas int = 3
param cpu string = '0.5'
param memory string = '1Gi'
param secrets array = []          // [{ name, keyVaultUrl }]
param env array = []              // [{ name, value } | { name, secretRef }]
param revisionSuffix string = ''
param mountWorkDir bool = false

var probes = [
  { type: 'Startup', httpGet: { path: '/health', port: 8000 }, periodSeconds: 5, failureThreshold: 24 }
  { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15, failureThreshold: 3 }
  { type: 'Readiness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 10, failureThreshold: 3 }
]

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: name
  location: location
  // The identity is always attached so the platform can pull from ACR with it.
  // attachIdentityForCode=false means we do NOT give the code AZURE_CLIENT_ID; for a hard
  // guarantee, use a separate pull-only identity for those apps (see Skill 3, 4.1).
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: external, targetPort: 8000, transport: 'auto', allowInsecure: false }
      registries: [{ server: registryServer, identity: identityId }]
      secrets: [for s in secrets: { name: s.name, keyVaultUrl: s.keyVaultUrl, identity: identityId }]
    }
    template: {
      revisionSuffix: empty(revisionSuffix) ? null : revisionSuffix
      containers: [
        {
          name: name
          image: image
          resources: { cpu: json(cpu), memory: memory }
          env: attachIdentityForCode ? env : filter(env, e => e.name != 'AZURE_CLIENT_ID')
          probes: probes
          volumeMounts: mountWorkDir ? [{ volumeName: 'work', mountPath: '/work' }] : []
        }
      ]
      volumes: mountWorkDir ? [{ name: 'work', storageType: 'EmptyDir' }] : []
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        rules: [{ name: 'http-scale', http: { metadata: { concurrentRequests: '20' } } }]
      }
    }
  }
}

output fqdn string = app.properties.configuration.ingress.fqdn
```

Notes: `json(cpu)` turns `'0.5'` into a number (CPU is a decimal in the API). `filter()` with a lambda requires a recent Bicep version (`az bicep upgrade`). For a graceful-shutdown setting (`terminationGracePeriodSeconds`) check that your chosen API version supports it before adding it to `template`.

### 5.5 Parameter files

```bicep
// infra/bicep/main.dev.bicepparam
using './main.bicep'
param env = 'dev'
param suffix = '4821'                       // SUF from infra/.deploy.env, to adopt existing resources
param developerObjectId = '<your-entra-object-id>'   // az ad signed-in-user show --query id -o tsv
param githubAppId = '<github-app-id>'       // an id, not a secret
param foundryProjectEndpoint = 'https://<foundry>.services.ai.azure.com/api/projects/codeguardian'
param foundryAgentId = 'report-validator:1'
```

```bicep
// infra/bicep/main.test.bicepparam
using './main.bicep'
param env = 'test'
param suffix = 'tst7319'                    // a new, empty RG proves repeatability
param chatModel = { name: 'gpt-4.1', version: '2025-04-14', capacity: 10 }
param githubAppId = '<github-app-id-of-a-test-app-or-same>'
```

The `test` file is your proof of the capstone requirement *"repeatable in a new resource group"*.

### 5.6 Deploy by hand once

```powershell
az group create -n rg-codeguardian-test -l centralindia
az bicep build -f infra/bicep/main.bicep

# Phase 1: infrastructure
az deployment group what-if -g rg-codeguardian-test -f infra/bicep/main.bicep -p infra/bicep/main.test.bicepparam
az deployment group create  -g rg-codeguardian-test -f infra/bicep/main.bicep -p infra/bicep/main.test.bicepparam

# Phase 2: secrets (by a human) and images
$KV = "kv-codeguardtst7319"
az keyvault secret set --vault-name $KV -n webhook-secret --value "<webhook-secret>"
az keyvault secret set --vault-name $KV -n github-private-key --file "C:\keys\codeguardian-app.private-key.pem"
# build images into acrcodeguardtst7319 (adapt infra/build_images.sh to read ACR from the outputs)

# Phase 3: apps
$TAG = git rev-parse --short=7 HEAD
az deployment group create -g rg-codeguardian-test -f infra/bicep/main.bicep -p infra/bicep/main.test.bicepparam `
  -p deployApps=true imageTag=$TAG
```

You need Key Vault Secrets Officer on the new vault to set secrets (`developerObjectId` grants it in the template, or assign it manually).

### 5.7 `ci.yml`: checks on every PR

```yaml
# .github/workflows/ci.yml
name: ci
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  python:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11", cache: pip }
      - run: pip install -r requirements-dev.txt
      - run: ruff check . && ruff format --check .
      - run: pytest -q
  secrets-scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: gitleaks/gitleaks-action@v2
        env: { GITHUB_TOKEN: "${{ secrets.GITHUB_TOKEN }}" }
  bicep:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: az bicep install && az bicep build -f infra/bicep/main.bicep && az bicep lint -f infra/bicep/main.bicep
```

Notes: `.gitleaks.toml` should allow-list `evaluation/seeded_repo/` (fake secrets on purpose), matching the pre-commit config's exclusions. The gitleaks action may require a license key for organisation accounts; check its README, or run the gitleaks binary directly. A PR `what-if` job is a valuable addition: give it a separate federated credential with subject `repo:<owner>/<repo>:pull_request` bound to a **Reader** identity, and never run deploy steps for PRs from forks.

### 5.8 `deploy.yml`: test → build → scan → deploy

```yaml
# .github/workflows/deploy.yml
name: deploy
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      imageTag:
        description: "Existing image tag to (re)deploy, e.g. a previous commit for rollback. Empty = build this commit."
        required: false
        default: ""
      target:
        description: "Environment"
        type: choice
        options: [dev, test]
        default: dev

permissions:
  id-token: write
  contents: read

env:
  GITLEAKS_SHA256: ${{ vars.GITLEAKS_SHA256 }}     # public checksum stored as a repo variable

jobs:
  test:
    if: ${{ inputs.imageTag == '' }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11", cache: pip }
      - run: pip install -r requirements-dev.txt && pytest -q

  build:
    needs: test
    if: ${{ inputs.imageTag == '' }}
    runs-on: ubuntu-latest
    environment: dev                       # uses the dev federated credential + dev variables
    outputs:
      tag: ${{ steps.tag.outputs.tag }}
    steps:
      - uses: actions/checkout@v4
      - id: tag
        run: echo "tag=$(git rev-parse --short=7 HEAD)" >> "$GITHUB_OUTPUT"
      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
      - name: Build all images in ACR
        env: { ACR: "${{ vars.ACR_NAME }}", TAG: "${{ steps.tag.outputs.tag }}" }
        run: |
          set -euo pipefail
          while IFS='=' read -r svc df; do
            extra=()
            [[ "$svc" == analysis-mcp ]] && extra=(--build-arg "GITLEAKS_SHA256=$GITLEAKS_SHA256")
            az acr build -r "$ACR" -t "$svc:$TAG" -f "$df" --build-arg "GIT_SHA=$GITHUB_SHA" "${extra[@]}" --no-logs -o none .
            echo "built $svc:$TAG"
          done <<'EOF'
          orchestrator=services/orchestrator/Dockerfile
          scanner-agent=services/scanner_agent/Dockerfile
          validator-agent=services/validator_agent/Dockerfile
          report-agent=services/report_agent/Dockerfile
          report-validator-agent=services/report_validator_agent/Dockerfile
          pr-gate-agent=services/pr_gate_agent/Dockerfile
          repo-mcp=mcp_servers/repo_mcp/Dockerfile
          analysis-mcp=mcp_servers/analysis_mcp/Dockerfile
          github-mcp=mcp_servers/github_mcp/Dockerfile
          EOF
      - name: Scan images with Trivy
        env: { ACR: "${{ vars.ACR_NAME }}", TAG: "${{ steps.tag.outputs.tag }}" }
        run: |
          set -euo pipefail
          az acr login -n "$ACR"
          curl -sfL https://raw.githubusercontent.com/aquasecurity/trivy/main/contrib/install.sh | sh -s -- -b /usr/local/bin
          for svc in orchestrator scanner-agent validator-agent report-agent report-validator-agent pr-gate-agent repo-mcp analysis-mcp github-mcp; do
            trivy image --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 "$ACR.azurecr.io/$svc:$TAG"
            trivy image --format cyclonedx --output "sbom-$svc.cdx.json" "$ACR.azurecr.io/$svc:$TAG"
          done
      - uses: actions/upload-artifact@v4
        with: { name: "sbom-${{ steps.tag.outputs.tag }}", path: "sbom-*.cdx.json" }

  deploy-dev:
    needs: build
    if: ${{ always() && (needs.build.result == 'success' || (inputs.imageTag != '' && inputs.target == 'dev')) }}
    runs-on: ubuntu-latest
    environment: dev
    concurrency: deploy-dev
    steps:
      - uses: actions/checkout@v4
      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
      - name: Deploy infra and apps (Bicep)
        env:
          TAG: ${{ inputs.imageTag != '' && inputs.imageTag || needs.build.outputs.tag }}
        run: |
          az deployment group create -g "${{ vars.RESOURCE_GROUP }}" \
            -f infra/bicep/main.bicep -p infra/bicep/main.dev.bicepparam \
            -p deployApps=true imageTag="$TAG" -o none
      - name: Smoke test
        run: |
          FQDN=$(az containerapp show -g "${{ vars.RESOURCE_GROUP }}" -n orchestrator --query properties.configuration.ingress.fqdn -o tsv)
          for i in $(seq 1 20); do
            curl -fsS "https://$FQDN/health" && exit 0
            sleep 15
          done
          echo "orchestrator not healthy" >&2; exit 1

  deploy-test:
    needs: [build, deploy-dev]
    if: ${{ always() && needs.deploy-dev.result == 'success' && (inputs.imageTag == '' || inputs.target == 'test') }}
    runs-on: ubuntu-latest
    environment: test                      # REQUIRED REVIEWERS configured on this environment
    concurrency: deploy-test
    steps:
      - uses: actions/checkout@v4
      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
      - name: Deploy to test
        env:
          TAG: ${{ inputs.imageTag != '' && inputs.imageTag || needs.build.outputs.tag }}
        run: |
          az deployment group create -g "${{ vars.RESOURCE_GROUP }}" \
            -f infra/bicep/main.bicep -p infra/bicep/main.test.bicepparam \
            -p deployApps=true imageTag="$TAG" -o none
```

How it fits together:

- **Variables per environment**: in GitHub, set `RESOURCE_GROUP` and `ACR_NAME` as *environment* variables for `dev` and `test` (different values), and `AZURE_*` ids and `GITLEAKS_SHA256` as repository variables.
- **Images are built once** (in the dev registry) in this simple version. For a real promotion model, either share one registry across environments or import the exact digest into the test registry (`az acr import --source <dev-acr>.azurecr.io/orchestrator@sha256:... --image orchestrator:<tag>`), so test runs byte-identical images. Note it as a known simplification.
- **Approvals**: the `deploy-test` job waits for a required reviewer because its environment is protected.
- **Rollback**: run the workflow manually with `imageTag=<previous commit>` and the target environment. `test` and `build` are skipped, and Bicep redeploys every app at the old tag (which must still exist: lock release tags and keep `--keep` in the purge task). For seconds-fast rollback of a single app, use the traffic-shift command from Skill 3.
- **Trivy installation** uses the official install script; for stricter supply-chain hygiene, pin a version and verify its checksum, or use the official Trivy action pinned to a SHA.
- The `if:` conditions with `always()` let deploy jobs run when `build` was skipped for a rollback. GitHub Actions expression logic is easy to get wrong; test both paths (normal push and manual rollback) before relying on them.

### 5.9 Checkpoint for this skill (and the Phase 12 exit)

- [ ] `az bicep build` and `lint` are clean; `what-if` against `rg-codeguardian-dev` shows only expected changes (adoption of existing resources).
- [ ] A fresh `rg-codeguardian-test` is deployed end to end from Bicep (infra, secrets by hand, images, apps).
- [ ] GitHub Actions logs in to Azure with OIDC; no Azure secret exists in the repository settings.
- [ ] Pushing to `main` runs tests, builds nine images tagged with the commit, scans them, deploys to dev, smoke-tests, and waits for approval before test.
- [ ] A manual rollback to a previous tag works.
- [ ] A real PR triggers the deployed system (Skill 3 checkpoint) after a pipeline deploy.

---

## 6. Hands-on exercises

**Exercise 1 (warm-up): idempotency.** Deploy `hello.bicep` twice and compare `what-if` output before the second run. Then change `minimumTlsVersion` in the portal to `TLS1_0` and run `what-if` again.
*You're done when* you can show "no change" for the second deployment and the drift detected after the portal edit.

<details><summary>Hint</summary>

`what-if` shows `~ properties.minimumTlsVersion: "TLS1_0" => "TLS1_2"`. That is drift detection.
</details>

**Exercise 2 (warm-up): deterministic role assignment names.** Write a role assignment with `name: guid(resourceGroup().id, 'x')`, deploy, then change it to `newGuid()`-style randomness (for example add `utcNow()` as a parameter default) and redeploy.
*You're done when* you have seen the `RoleAssignmentExists` error and explained why `guid()` with stable inputs avoids it.

<details><summary>Solution sketch</summary>

A different name for the same principal/role/scope triple is a second assignment of an existing permission, which ARM rejects. Stable `guid(scope, principal, role)` gives the same name every time.
</details>

**Exercise 3: adopt existing resources.** Write `modules/registry.bicep` and deploy only that module (a tiny main) into `rg-codeguardian-dev` with the existing name. Run `what-if` first.
*You're done when* the registry is managed by Bicep with no unexpected modifications, and the AcrPull assignment from `provision.sh` is either matched or explained.

<details><summary>Hint</summary>

`provision.sh` created the AcrPull assignment with a random GUID name. Your template's `guid()` name differs, so ARM reports `RoleAssignmentExists`. Options: delete the old assignment before deploying, or reference it as `existing`. This is a classic migration wrinkle worth writing down.
</details>

**Exercise 4: loops.** Turn the nine-app list into a `for` loop over the module, deploy with `deployApps=true` to the test RG.
*You're done when* `az containerapp list -g rg-codeguardian-test -o table` shows nine apps and only the orchestrator is external.

<details><summary>Hint</summary>

Use `az deployment group show -g ... -n app-orchestrator --query properties.outputs` to read a module's outputs.
</details>

**Exercise 5: OIDC login.** Configure the federated credential for `environment:dev` and a workflow that only runs `az account show`.
*You're done when* the workflow succeeds without any Azure secret in GitHub, and a run with a wrong environment name fails with a subject mismatch you can explain.

<details><summary>Solution sketch</summary>

The error contains the presented subject, for example `repo:you/codeguardian-ai:environment:Dev`. Subjects are case-sensitive and must match the federated credential exactly.
</details>

**Exercise 6: approval gate and rollback.** Protect the `test` environment with yourself as reviewer. Push a commit, approve the deployment, then roll back via `workflow_dispatch` to the previous tag.
*You're done when* the Container Apps' active revisions show the previous commit as suffix after rollback.

<details><summary>Hint</summary>

`az containerapp revision list -g <rg> -n orchestrator --query "[?properties.active].name" -o tsv` shows `orchestrator--<tag>`.
</details>

**Exercise 7 (project-level).** Complete `infra/bicep/` (all modules), both parameter files, `ci.yml` and `deploy.yml`, and pass the checkpoint in 5.9.
*You're done when* every box is ticked and your design note records the Bicep/API versions and the simplifications you chose.

<details><summary>Solution sketch</summary>

Order: monitoring/identity/registry → keyvault → data modules → cae → what-if against dev (adopt) → test RG deployment → containerapp module + loop → OIDC → ci.yml → deploy.yml → rollback drill.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `RoleAssignmentExists` | Same principal/role/scope with a different assignment name | Stable `guid()` inputs; remove assignments created by scripts with random names |
| `AuthorizationFailed ... roleAssignments/write` | Deployer has Contributor only | RBAC Administrator (constrained) or Owner on the RG; or keep roles out of the pipeline |
| `PrincipalNotFound` on role assignment | New identity not replicated yet | `principalType: 'ServicePrincipal'` on the assignment |
| Container App fails to pull right after deploy | AcrPull assigned in the same deployment seconds earlier | Two-phase deploy (roles in phase 1) |
| `Another operation is in progress` on OpenAI deployments | Parallel deployments on one account | `dependsOn` between deployments / `@batchSize(1)` |
| Key Vault name `already exists` / `soft-deleted` | Vault was deleted but not purged | Recover or purge, or choose a new suffix |
| `what-if` shows many `~` on unchanged resources | Read-only/defaulted properties (noise) | Learn the noise; focus on security-relevant diffs |
| Template expects image that does not exist | `deployApps=true` before building | Build first; pass the right `imageTag` |
| OIDC: `No matching federated identity record found` | Subject mismatch (environment/ref/case) | Copy the subject from the error into a federated credential |
| OIDC: `ACTIONS_ID_TOKEN_REQUEST_URL` missing | `permissions: id-token: write` not set | Add it at workflow or job level |
| Secrets appear in logs | Echoed values or `--debug` output | Never echo; secrets only in Key Vault; `@secure()` params |
| Deploy job skipped during rollback | `needs` + `if` logic | Use `always()` and explicit result checks; test both paths |
| `filter()` / lambda not recognised | Old Bicep CLI | `az bicep upgrade` |

---

## 8. Self-check quiz

1. Name four benefits of IaC over manual or scripted provisioning.
2. What is the relationship between Bicep and ARM?
3. What does `what-if` show, and what do `+`, `~`, `-` mean?
4. What is the difference between incremental and complete mode?
5. Why must role assignment names be deterministic, and how does `guid()` help?
6. Why use role definition ids instead of names?
7. Which permission does Contributor lack for deploying role assignments?
8. How do you reference a Key Vault secret from a Container App in Bicep without putting the value in the template?
9. Why does CodeGuardian deploy in phases (infra → images → apps)?
10. How does OIDC federation avoid storing secrets in GitHub?
11. What does the OIDC subject look like for a job using the `dev` environment?
12. How do GitHub environments implement approvals?
13. Describe two rollback methods and their speed.
14. Why must PR workflows from forks never get deploy credentials?

<details><summary>Answers</summary>

1. Repeatability, review in PRs, preview with what-if, drift detection, disaster recovery, documentation.
2. Bicep is a DSL that compiles to ARM JSON; ARM executes it. Same API versions and features.
3. A diff between the template and Azure: create, modify, delete (plus no change, ignore, cannot predict).
4. Incremental leaves resources not in the template alone; complete deletes them.
5. A changed name for the same assignment triggers a duplicate and `RoleAssignmentExists`. `guid(scope, principal, role)` yields the same GUID every time.
6. Names can change (as the Foundry roles did); ids are stable.
7. `Microsoft.Authorization/roleAssignments/write`.
8. App secret with `keyVaultUrl` + `identity`, and an env var with `secretRef`.
9. Apps need images, images need the registry, and role assignments need time to propagate before pulls.
10. GitHub issues a signed short-lived token; Entra ID trusts it via a federated credential matching issuer, subject and audience, and returns an Azure token. Nothing long-lived is stored.
11. `repo:<owner>/<repo>:environment:dev`.
12. Protection rules (required reviewers, wait timers, branch restrictions) on the environment; jobs targeting it pause until approved.
13. Redeploy a previous tag (minutes, any mode) or shift traffic to the previous revision (seconds, multiple revision mode). Git revert afterwards keeps Git and Azure consistent.
14. Fork PRs run untrusted code; with deploy credentials an attacker could change infrastructure or exfiltrate data.
</details>

---

## 9. Interview / design-review questions

**Q1. Bicep or Terraform for CodeGuardian, and would your answer change for a larger company?**
<details><summary>Model answer</summary>

Bicep: Azure-only, no state file to secure and lock, day-zero API support, simple for a learning team, and `what-if` gives a plan. A larger organisation with multiple clouds, an existing Terraform platform team and module registry would reasonably choose Terraform, accepting state management (remote backend with locking) for consistency across clouds. The concepts and review practices are the same.
</details>

**Q2. How do you migrate resources created by scripts into Bicep without downtime?**
<details><summary>Model answer</summary>

Use the same names in the template so ARM adopts them; write modules to match current configuration; run `what-if` and iterate until it shows only intended changes; handle special cases such as role assignments created with random names (delete and let Bicep recreate, accepting a brief window, or reference them as existing); deploy in a maintenance window first for data services; then make the pipeline the only path for changes.
</details>

**Q3. What privileges should the deployment identity have, and how do you limit them?**
<details><summary>Model answer</summary>

Contributor on the target resource groups only (not the subscription), plus Role Based Access Control Administrator constrained to the specific roles the templates assign. Separate identities per environment, federated only to protected environments and the main branch. A Reader identity for PR what-if. No secrets: OIDC. Audit with activity logs.
</details>

**Q4. How do you promote the same image from dev to test?**
<details><summary>Model answer</summary>

Build once, identify by digest, and promote the digest: either one shared registry referenced by both environments, or `az acr import` of the exact digest into the next registry. Deploy by digest or immutable tag. Never rebuild for the next environment, because a rebuild can produce different bytes (new base image, new dependency resolution).
</details>

**Q5. A bad orchestrator release approved a PR it should have blocked. Walk through your response with this pipeline.**
<details><summary>Model answer</summary>

Immediately roll back (traffic shift or redeploy previous tag), confirm the gate blocks the test PR again, and re-run the gate on PRs merged during the window (or revert them). Then a blameless review: why did the 10-PR decision test not catch it in the pipeline? Add the missing case to the test set and make the PR-decision suite a required stage before deploy. Branch protection and the human review remain the backstop.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **IaC** | Infrastructure as code: desired state of infrastructure in version-controlled files |
| **ARM** | Azure Resource Manager, Azure's deployment and management layer (JSON templates) |
| **Bicep** | Azure DSL compiling to ARM templates |
| **Terraform** | Multi-cloud IaC tool with its own state file |
| **Desired state / idempotency** | Deploying the same template repeatedly converges to the same result |
| **what-if** | Preview of changes a deployment would make |
| **Drift** | Difference between declared and actual infrastructure |
| **Module** | Reusable Bicep file with params and outputs |
| **`existing`** | Reference to a resource not created by this template |
| **`guid()`** | Deterministic GUID from inputs; used for role assignment names |
| **`.bicepparam`** | Typed parameter file bound to a template with `using` |
| **Incremental / complete mode** | Leave vs delete resources not in the template |
| **CI/CD** | Continuous integration (test/build each change) and delivery/deployment |
| **Workflow / job / step / runner** | GitHub Actions building blocks |
| **Environment (GitHub)** | Deployment target with protection rules and scoped variables |
| **OIDC / workload identity federation** | Exchanging a GitHub-signed token for an Azure token without secrets |
| **Federated credential** | Entra ID trust entry: issuer + subject + audience |
| **Rollback** | Returning to a previous known-good version |

---

## 11. Further reading (official)

- Bicep documentation: https://learn.microsoft.com/azure/azure-resource-manager/bicep/
- Bicep file structure and syntax: https://learn.microsoft.com/azure/azure-resource-manager/bicep/file
- Parameters and `.bicepparam` files: https://learn.microsoft.com/azure/azure-resource-manager/bicep/parameter-files
- Modules: https://learn.microsoft.com/azure/azure-resource-manager/bicep/modules
- Loops: https://learn.microsoft.com/azure/azure-resource-manager/bicep/loops
- Existing resources: https://learn.microsoft.com/azure/azure-resource-manager/bicep/existing-resource
- Role assignments in Bicep: https://learn.microsoft.com/azure/role-based-access-control/role-assignments-template
- What-if: https://learn.microsoft.com/azure/azure-resource-manager/templates/deploy-what-if
- Bicep linter: https://learn.microsoft.com/azure/azure-resource-manager/bicep/linter
- Resource type reference (API versions and properties): https://learn.microsoft.com/azure/templates/
- Azure built-in roles: https://learn.microsoft.com/azure/role-based-access-control/built-in-roles
- GitHub Actions documentation: https://docs.github.com/actions
- Using environments for deployment: https://docs.github.com/actions/deployment/targeting-different-environments/using-environments-for-deployment
- OIDC in GitHub Actions (Azure): https://docs.github.com/actions/deployment/security-hardening-your-deployments/configuring-openid-connect-in-azure
- Connect GitHub Actions to Azure (Microsoft Learn): https://learn.microsoft.com/azure/developer/github/connect-from-azure
- `azure/login` action: https://github.com/Azure/login
- Terraform on Azure (for comparison): https://learn.microsoft.com/azure/developer/terraform/

---

## 12. Next step

Phase 12 is done when a real PR triggers the system deployed by your pipeline and its logs appear in Log Analytics. Continue with **[Phase 13 · Skill 1: Observability with OpenTelemetry](../phase13_observability_eval_security/phase13_skill1_observability_opentelemetry.md)** to add traces, metrics and a dashboard to the deployed system.
