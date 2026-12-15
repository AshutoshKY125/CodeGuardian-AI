# Phase 1 · Skill 1: Azure Fundamentals and the Azure CLI

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 1 (everything in [`infra/provision.sh`](../../infra/provision.sh)), Phase 4 (creating the search index), Phase 7 (Cosmos containers), Phase 12 (`az acr build`, `az containerapp create/update`), Phase 13 (budgets, Log Analytics queries), Phase 14 (clean-up). Every later phase assumes you can read and write `az` commands fluently. |
| **Prerequisites** | None beyond a working PC. Read [`../00_resources_setup.md`](../00_resources_setup.md) once to see what you will create. You need an Azure subscription where you are Owner (or Contributor + User Access Administrator). |
| **Estimated study time** | 6–8 hours (3 hours reading, 3–5 hours doing the exercises against a real subscription) |
| **Tools** | Azure CLI 2.6x or newer (`az version`), Git Bash (ships with Git for Windows), PowerShell 5.1 or 7.x |

**Learning objectives.** By the end of this guide you will be able to:

1. Explain tenant, subscription, resource group, region, resource, resource provider and Azure Resource Manager (ARM), and draw how they nest.
2. Read any Azure resource ID and say what it points to.
3. Sign in with the Azure CLI, choose the right subscription, and prove which identity you are using.
4. Shape CLI output with `--query` (JMESPath) and `-o json|tsv|table|none`, and capture values into shell variables.
5. Write idempotent provisioning scripts using the `show || create` pattern and `set -euo pipefail`, and know what that pattern hides.
6. Name, tag, budget and clean up resources the way a production team would.
7. Explain, line by line, what `infra/provision.sh` does, and spot its three real-world traps on Windows.

---

## 1. Why this skill exists

Before cloud computing, a team that wanted to run CodeGuardian would have needed to buy servers, rack them, install a database, set up a GPU box for the language model, configure a firewall and hire someone to patch it all. The **cloud** replaces that with renting. You ask a provider for "a database", "a container registry" or "a GPT model endpoint", and a few minutes later you receive a URL plus a bill that grows with use.

**Microsoft Azure** is one of those providers. It offers hundreds of services. CodeGuardian uses about a dozen of them. The question this guide answers is: *how do you ask Azure for things in a way that is repeatable, auditable, cheap and safe?*

You can click through the Azure **portal** (https://portal.azure.com), and while learning you should. But clicks are not repeatable. If you need to rebuild your environment in a fresh resource group (the project requires that: *"Do not click-ops anything you cannot reproduce"* in the `azure-deploy` skill), you need a script. The **Azure CLI** (`az`) is the command-line tool that lets you script every portal action.

### A mental model: the office building

Think of Azure as a huge office building run by a property company.

- The **tenant** is your company's account with the property company. It holds your employee directory (who works for you) and is identified by a GUID. In Azure, the directory is **Microsoft Entra ID** (formerly Azure Active Directory).
- A **subscription** is a lease contract. It has a bill, spending limits (quotas) and a set of people allowed to use it. One tenant can hold many subscriptions (for example *dev*, *prod*, *sandbox*).
- A **resource group** is a room you rent under that lease. You put related furniture in the same room so you can move, lock or throw it all out at once.
- A **resource** is a piece of furniture: a Key Vault, a Cosmos DB account, a container registry.
- A **region** is which city the building is in (`centralindia`, `eastus2`, `swedencentral`). Data lives where you put it, and latency depends on distance.
- **Azure Resource Manager (ARM)** is the building's front desk. Every request to create, change or delete anything, whether it comes from the portal, the CLI, PowerShell, Terraform or Bicep, goes through this one desk. ARM checks who you are, checks you are allowed, logs the request and passes it to the right department.
- A **resource provider** is a department behind the front desk: `Microsoft.Storage` handles storage accounts, `Microsoft.DocumentDB` handles Cosmos DB, `Microsoft.App` handles Container Apps. A department has to be "registered" (opened for business) for your subscription before you can order from it.

```
                         Microsoft Entra ID tenant  (identities: users, apps, managed identities)
                                      │
                     ┌────────────────┴───────────────┐
              (optional) Management groups      (policy + RBAC inheritance)
                                      │
            ┌─────────────────────────┼──────────────────────────┐
     Subscription "dev"        Subscription "prod"        Subscription "sandbox"
     (billing + quota)
            │
     ┌──────┴──────────────────────────────┐
  Resource group rg-codeguardian-dev    Resource group rg-other
     │
     ├── aoai-codeguard4821      (Microsoft.CognitiveServices/accounts)
     ├── srch-codeguard4821      (Microsoft.Search/searchServices)
     ├── cosmos-codeguard4821    (Microsoft.DocumentDB/databaseAccounts)
     ├── stcodeguard4821         (Microsoft.Storage/storageAccounts)
     ├── kv-codeguard4821        (Microsoft.KeyVault/vaults)
     ├── acrcodeguard4821        (Microsoft.ContainerRegistry/registries)
     ├── law-codeguardian        (Microsoft.OperationalInsights/workspaces)
     ├── cae-codeguardian        (Microsoft.App/managedEnvironments)
     └── id-codeguard            (Microsoft.ManagedIdentity/userAssignedIdentities)
```

And the request path for every management operation:

```
 portal ─┐
 az CLI ─┼──HTTPS──▶  Azure Resource Manager  ──▶ resource provider ──▶ the resource
 Bicep ──┤           (management.azure.com)        (Microsoft.Search)     (srch-codeguard4821)
 SDKs ───┘            • authenticates you (Entra ID token)
                      • authorises you (RBAC)
                      • applies Azure Policy
                      • writes the Activity Log
```

Hold on to one subtle point from this picture, because it explains many confusing errors later. ARM handles the **control plane**: creating, configuring and deleting resources. Once a resource exists, *using* it (reading a secret, writing a Cosmos document, calling the model) goes **directly to the resource's own endpoint**, such as `https://kv-codeguard4821.vault.azure.net`. That is the **data plane**. Having permission on one plane does not give you permission on the other. Skill 3 ([Identity, RBAC and Key Vault](phase1_skill3_identity_rbac_keyvault.md)) covers this in depth.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Installing and checking the CLI

On Windows the Azure CLI is installed with the MSI from Microsoft Learn ("Install the Azure CLI on Windows"), or with winget:

```powershell
winget install --exact --id Microsoft.AzureCLI
```

Close and reopen the terminal, then check:

```powershell
az version
```

Expected output (your numbers will differ):

```json
{
  "azure-cli": "2.7x.0",
  "azure-cli-core": "2.7x.0",
  "azure-cli-telemetry": "1.1.0",
  "extensions": {}
}
```

Keep it current with `az upgrade`. Several commands that CodeGuardian uses (`az containerapp`, `az search`, `az cosmosdb sql role ...`) have changed options over time, so an old CLI is a common cause of "unrecognized arguments" errors.

The CLI works the same in PowerShell and Git Bash. Its commands follow one grammar:

```
az  <group> [<subgroup> ...]  <command>  [--parameters]
az  storage   account           create     -g rg-codeguardian-dev -n stcodeguard4821
```

To discover commands, use `--help` at any level, or `az find`:

```powershell
az storage --help              # list subgroups of "storage"
az storage account create -h   # every parameter, with examples
az find "create cosmos container"   # AI-assisted search of examples
```

### 2.2 Signing in and choosing a subscription

```powershell
az login
```

A browser window opens. After you sign in, recent CLI versions show a numbered list of subscriptions and ask which to use as the default. If your account belongs to several tenants, pin the tenant:

```powershell
az login --tenant <your-tenant-id-or-domain>
```

On a machine without a browser (a remote server, Cloud Shell is different because it is already signed in), use the device code flow:

```powershell
az login --use-device-code
```

Now prove who and where you are. This is the single most useful habit in this guide: **before you create or delete anything, run `az account show`.**

```powershell
az account show -o table
az account list -o table
az account set --subscription "<subscription name or id>"
```

`az account show` prints the subscription id, its name, the tenant id and your user name. If it is not the subscription you meant, fix it with `az account set` before going further.

Where does the CLI keep your login? In `~/.azure` (on Windows `C:\Users\<you>\.azure`). That folder holds tokens. Treat it like a password: never copy it into a container image or a repository.

### 2.3 Your first resource group

```powershell
az group create --name rg-learn-azcli --location centralindia
```

Output (trimmed):

```json
{
  "id": "/subscriptions/11111111-2222-3333-4444-555555555555/resourceGroups/rg-learn-azcli",
  "location": "centralindia",
  "name": "rg-learn-azcli",
  "properties": { "provisioningState": "Succeeded" },
  "tags": null,
  "type": "Microsoft.Resources/resourceGroups"
}
```

Run the same command again. It succeeds again and returns the same group. That is your first contact with **idempotency**: running the operation twice leaves the system in the same state as running it once. Most `create` commands in Azure map to an HTTP `PUT` on ARM, and a `PUT` of the same definition is idempotent by design. We will see where this breaks down in Level 2.

Delete it when done:

```powershell
az group delete --name rg-learn-azcli --yes --no-wait
```

`--yes` skips the confirmation prompt and `--no-wait` returns immediately while Azure deletes in the background. Deleting a resource group deletes **everything inside it**. That is why grouping by lifecycle matters: everything for CodeGuardian dev lives in `rg-codeguardian-dev`, so Phase 14 clean-up is one command.

### 2.4 Anatomy of a resource ID

Every resource has a globally unique ID that looks like a path:

```
/subscriptions/{subscriptionId}
  /resourceGroups/{resourceGroupName}
    /providers/{providerNamespace}/{resourceType}/{resourceName}
      [/{childType}/{childName} ...]
```

Two real examples from CodeGuardian:

```
/subscriptions/1111.../resourceGroups/rg-codeguardian-dev/providers/Microsoft.KeyVault/vaults/kv-codeguard4821
/subscriptions/1111.../resourceGroups/rg-codeguardian-dev/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-codeguard
```

Resource IDs matter because **role assignments use them as scopes** ("this identity may read secrets *in this vault*") and because many commands accept `--ids` instead of `-g` and `-n`. In `provision.sh` the helper `scope()` exists only to look up these IDs.

### 2.5 Regions, and why the region choice matters for CodeGuardian

A region is a set of datacenters in one geography. Choosing one affects:

1. **Which services and models exist there.** Not every region offers every Azure OpenAI model or deployment type. This is the most important constraint for CodeGuardian. Check with `az cognitiveservices model list -l <region> -o table` (Skill 2 explains this).
2. **Latency.** Put all resources in the same region so the orchestrator, Cosmos DB and Search talk over short distances.
3. **Data residency.** Some organisations must keep code and findings in a specific country.
4. **Price.** Prices differ by region.

```powershell
az account list-locations --query "[].name" -o tsv
```

The project default is `centralindia` (the `LOC` default in `provision.sh`). If your models are not offered there, pick one region that offers both your chat and embedding models and use it for *everything*.

### 2.6 Resource providers

Before a subscription can create a resource type for the first time, its resource provider must be registered. Many are registered automatically on first use, but brand-new subscriptions often fail on `Microsoft.App` (Container Apps) or `Microsoft.OperationalInsights`. Check and register them up front:

```powershell
$providers = "Microsoft.App","Microsoft.OperationalInsights","Microsoft.ContainerRegistry",
             "Microsoft.CognitiveServices","Microsoft.Search","Microsoft.DocumentDB",
             "Microsoft.Storage","Microsoft.KeyVault","Microsoft.ManagedIdentity"
foreach ($p in $providers) {
  az provider register --namespace $p --wait
  az provider show --namespace $p --query "{ns:namespace, state:registrationState}" -o tsv
}
```

Expected: each line ends with `Registered`. The error message you get when you skip this step mentions `MissingSubscriptionRegistration`.

### 2.7 Output formats

Every command accepts `-o` / `--output`:

| Format | What you get | Use it for |
|---|---|---|
| `json` (default) | full JSON | reading everything, piping to tools |
| `jsonc` | coloured JSON | humans at a terminal |
| `table` | aligned columns of top-level scalar fields | humans; quick overviews |
| `tsv` | tab-separated values, no quotes, no headers | **capturing values in scripts** |
| `yaml` / `yamlc` | YAML | humans who prefer YAML |
| `none` | nothing (errors still print) | scripts where you only care about success; avoids leaking values into logs |

Try:

```powershell
az group list -o table
az group list -o tsv
az group list -o none; echo "exit code: $LASTEXITCODE"
```

`-o none` deserves a special mention. `provision.sh` uses it on almost every line. It keeps the script's log readable and, more importantly, stops it from printing things like connection strings or keys that some create commands return in their JSON.

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 JMESPath and `--query`

`--query` takes a **JMESPath** expression and applies it to the JSON result *on your machine*, before formatting. It is the CLI's built-in `jq`. You need about ten patterns to cover almost every real script.

Start with a list of resources in a group:

```powershell
az resource list -g rg-codeguardian-dev -o json
```

returns a JSON **array** of objects, each with `name`, `type`, `location`, `id`, `tags` and more. Now shape it:

| Goal | Query | Notes |
|---|---|---|
| One field of a single object | `--query id` | `az keyvault show ... --query id -o tsv` |
| Nested field | `--query properties.provisioningState` | dot walks into objects |
| All names from a list | `--query "[].name"` | `[]` projects over every element |
| Several fields, renamed | `--query "[].{name:name, type:type}"` | a *multi-select hash*; perfect with `-o table` |
| Filter | `--query "[?type=='Microsoft.KeyVault/vaults'].name"` | string literals use single quotes |
| Filter with a function | `--query "[?contains(name,'codeguard')].name"` | `contains`, `starts_with`, `ends_with` |
| Count | `--query "length(@)"` | `@` is the current node |
| Sort | `--query "sort_by(@,&name)[].name"` | `&name` is an expression reference |
| First element | `--query "[0].name"` | indexes start at 0 |
| Boolean literal | ``--query "[?enabled==`true`].name"`` | JSON literals use backticks |

Real examples you will use in CodeGuardian:

```powershell
# What's in my resource group, as a table?
az resource list -g rg-codeguardian-dev --query "[].{name:name, type:type, location:location}" -o table

# The Azure OpenAI endpoint (data-plane URL)
az cognitiveservices account show -g rg-codeguardian-dev -n aoai-codeguard4821 --query properties.endpoint -o tsv

# Deployments and their models
az cognitiveservices account deployment list -g rg-codeguardian-dev -n aoai-codeguard4821 `
  --query "[].{deployment:name, model:properties.model.name, version:properties.model.version, capacity:sku.capacity}" -o table

# Every role assignment for the managed identity (Skill 3)
az role assignment list --assignee <principal-id> --all --query "[].{role:roleDefinitionName, scope:scope}" -o table
```

**How do you know the field names?** Run the command once with `-o json`, look at the shape, then write the query. There is no shortcut, and it takes ten seconds.

**Quoting traps.** JMESPath uses single quotes for strings and backticks for JSON literals. In Bash, wrap the whole query in double quotes and you are fine (backticks inside double quotes in Bash start command substitution, so use single quotes around queries that contain backticks: `--query '[?enabled==`true`].name'`). In PowerShell, the backtick is the escape character, so wrap queries containing backticks in **single** quotes and double up the inner single quotes: `--query '[?enabled==`true`].name'` works in PowerShell because single-quoted strings are literal. When in doubt, test the query interactively first.

### 3.2 Capturing values into variables

The pattern you will write a hundred times: `--query <field> -o tsv` inside command substitution.

Bash:

```bash
KV_ID=$(az keyvault show -g "$RG" -n "$KV" --query id -o tsv)
echo "$KV_ID"
```

PowerShell:

```powershell
$KvId = az keyvault show -g $RG -n $KV --query id -o tsv
$KvId
```

Use `tsv`, not `json`. With `-o json` you would get `"…"` with literal quote characters in your variable, and the next command would fail with a confusing "resource not found".

For several values at once in Bash, ask for a tab-separated row and `read` it:

```bash
read -r ENDPOINT SKU < <(az search service show -g "$RG" -n "$SRCH" --query "[endpoint, sku.name]" -o tsv)
```

(Search's `show` output varies by version; if `endpoint` is empty, build it from the name: `https://$SRCH.search.windows.net`. `provision.sh` takes that approach for every endpoint.)

### 3.3 Global arguments worth knowing

| Argument | Effect |
|---|---|
| `--subscription <id>` | Run this one command against another subscription without changing the default |
| `-g`, `--resource-group` | Resource group |
| `--debug` | Prints every HTTP request and response; the best way to see what ARM actually received |
| `--verbose` | Less than `--debug`; shows timings |
| `--only-show-errors` | Suppress warnings (for example preview notices) |
| `--no-wait` | Start a long operation and return; pair with `az <thing> wait --created` |

And persistent defaults, so you stop typing `-g` everywhere while experimenting:

```powershell
az config set defaults.group=rg-codeguardian-dev defaults.location=centralindia
az config get defaults
az config unset defaults.group     # undo
```

Don't rely on defaults in committed scripts. `provision.sh` passes `-g "$RG"` explicitly every time, so it behaves the same on every machine.

### 3.4 Extensions

Some command groups ship as **extensions** that install on demand. `az containerapp` is the one CodeGuardian needs. Install or upgrade it explicitly so scripts do not stop at an interactive prompt:

```powershell
az extension add --name containerapp --upgrade
az extension list -o table
```

### 3.5 Naming

Names in Azure have three kinds of rules: **character rules** per resource type, **scope of uniqueness** (resource group, or *global* because the name becomes a DNS label), and your **team's convention**. The Microsoft Cloud Adoption Framework (CAF) recommends `<type-abbreviation>-<workload>-<env>-<region>-<instance>`, for example `kv-codeguard-dev-cin-001`. CodeGuardian uses a simpler version: `<abbrev>codeguard<suffix>`.

| Resource | Rules (summary; check Microsoft Learn's "naming rules and restrictions" page) | Unique across | CodeGuardian name |
|---|---|---|---|
| Resource group | 1–90 chars, letters, digits, `-_.()` | subscription | `rg-codeguardian-dev` |
| Storage account | 3–24, **lowercase letters and digits only** | all of Azure | `stcodeguard$SUF` |
| Container registry | 5–50, **letters and digits only** | all of Azure | `acrcodeguard$SUF` |
| Key Vault | 3–24, letters, digits, hyphens; starts with a letter | all of Azure | `kv-codeguard$SUF` |
| AI Search | 2–60, lowercase letters, digits, hyphens | all of Azure | `srch-codeguard$SUF` |
| Cosmos DB account | 3–44, lowercase letters, digits, hyphens | all of Azure | `cosmos-codeguard$SUF` |
| Azure OpenAI custom subdomain | lowercase letters, digits, hyphens | all of Azure | `aoai-codeguard$SUF` |
| Log Analytics, Container Apps env, managed identity | flexible | resource group | `law-codeguardian`, `cae-codeguardian`, `id-codeguard` |

This is why `provision.sh` appends a random suffix: someone else in the world may already own `stcodeguard`. It is also why the storage and registry names have no hyphens.

### 3.6 Tags

Tags are key–value labels on resources and resource groups. They do nothing functionally, but cost reports, policies and clean-up scripts depend on them. A sensible minimum set for this project:

```powershell
az group update -n rg-codeguardian-dev --set tags.project=codeguardian tags.env=dev tags.owner=<your-alias>
```

Tags on a resource group are **not** inherited by the resources inside it (Azure Policy can enforce inheritance). To merge a tag onto an existing resource without wiping its other tags:

```powershell
$id = az keyvault show -g rg-codeguardian-dev -n kv-codeguard4821 --query id -o tsv
az tag update --resource-id $id --operation Merge --tags project=codeguardian env=dev
```

Then cost analysis can be grouped by `project`, and you can find everything with:

```powershell
az resource list --tag project=codeguardian -o table
```

### 3.7 Idempotency, for real

A provisioning script will be run many times: the first run fails half-way because of a quota, you fix it and rerun; next week you add a resource and rerun. Each run must converge on the same end state without duplicating or damaging anything. Three techniques give you that.

**(a) Rely on PUT semantics.** `az group create`, `az identity create`, `az storage account create` and `az monitor log-analytics workspace create` send a `PUT` with the full desired definition. Running them twice is fine. Note the subtlety, though: a `PUT` *replaces* the configuration with what you sent. If someone changed a setting in the portal, rerunning `create` with different parameters may revert it, and some properties cannot be changed after creation (the command then fails).

**(b) `show || create`.** For resources where a second `create` fails, is slow, or would reset settings, check first:

```bash
az keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null || \
  az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true -o none
```

Read it as: "show the vault quietly; if that fails (it does not exist), create it." `2>/dev/null` hides the expected "not found" error. The PowerShell version uses the exit code:

```powershell
az keyvault show -g $RG -n $KV -o none 2>$null
if ($LASTEXITCODE -ne 0) {
  az keyvault create -g $RG -n $KV -l $LOC --enable-rbac-authorization true -o none
}
```

**(c) `|| true`.** For commands that fail when the thing already exists (`az role assignment create` returns a conflict, `az cosmosdb sql container create` may complain), append `|| true` so the script carries on.

Here is what senior engineers worry about with (b) and (c): **they cannot tell "already exists" from "failed for another reason".** `show` fails both when the vault does not exist and when you lack permission or typed the wrong subscription. `|| true` swallows *every* error: a typo in a role name, a missing permission, a mangled path. Your script prints a cheerful "Done" and the problem shows up an hour later as a 403 in Python. The defence is the verification step at the end (Skill 4 has a full checklist) and, for anything long-lived, moving to a declarative tool. **Bicep** (Azure's own infrastructure-as-code language) and Terraform describe the desired end state and let ARM compute the difference, with `az deployment group what-if` to preview changes. The `azure-deploy` skill allows "az scripts or Bicep". The CLI script is the right choice while you are learning because you see every step.

### 3.8 Long-running operations

Creating Cosmos DB or a Container Apps environment can take 5–10 minutes. The CLI waits by default, which is what a script wants. If you start several in parallel with `--no-wait`, wait for them explicitly:

```bash
az cosmosdb create -g "$RG" -n "$COSMOS" --no-wait
# ... other work ...
az cosmosdb wait -g "$RG" -n "$COSMOS" --created
```

Not every command group implements `wait`. Check with `-h`.

### 3.9 Talking to ARM directly: `az rest` and `az resource`

When a dedicated command lacks an option you need, you can still reach the REST API with your CLI login:

```powershell
az rest --method get --url "https://management.azure.com/subscriptions/{subscriptionId}/resourcegroups?api-version=2021-04-01" --query "value[].name" -o tsv
```

`az rest` replaces `{subscriptionId}` with your current subscription and attaches your token automatically. `az resource show --ids <id>` and `az resource update --ids <id> --set properties.x=y` are the generic equivalents for any resource type. You will rarely need them, but they turn "the CLI cannot do X" into "I can do X".

### 3.10 Bash scripting for Azure: the essentials

`provision.sh` is a Bash script. You run it in Git Bash on Windows, in WSL, or in Azure Cloud Shell. Here is every Bash feature it uses, from first principles.

**The shebang and strict mode.**

```bash
#!/usr/bin/env bash
set -euo pipefail
```

The first line says "run me with whichever `bash` is on the PATH". The second turns on three safety switches:

- `-e` (**errexit**): exit immediately when a command fails (non-zero exit status). Without it, Bash keeps going after errors, which in a provisioning script means creating things that depend on a resource that does not exist. Exceptions you must know: a failing command does *not* exit the script when it is part of an `if` condition, a `while` condition, or the left side of `||` or `&&`. That is exactly why `show ... || create ...` works under `set -e`.
- `-u` (**nounset**): using an unset variable is an error. A typo like `$RG_NAME` instead of `$RG` stops the script instead of silently running `az group delete -n ""`.
- `-o pipefail`: a pipeline (`a | b`) fails if *any* stage fails, not just the last. Without it, `az ... | grep x` reports success even when `az` failed.

Try it:

```bash
bash -c 'set -e; false; echo "you will not see this"'; echo "exit=$?"
bash -c 'set -e; false || echo "handled"; echo "still running"'
bash -c 'set -u; echo "$NOT_SET"'          # error: NOT_SET: unbound variable
bash -c 'set -o pipefail; false | true'; echo "exit=$?"   # exit=1
```

**Defaults with parameter expansion.**

```bash
RG="${RG:-rg-codeguardian-dev}"
```

"Use the existing value of `RG` if it is set and non-empty, otherwise `rg-codeguardian-dev`." This lets the caller override any setting from outside: `LOC=swedencentral bash infra/provision.sh`. It is also safe under `set -u`.

**Prefix/suffix stripping.**

```bash
P="abc-123:ServicePrincipal"
echo "${P%%:*}"    # abc-123            (remove the longest ':*' from the end)
echo "${P##*:}"    # ServicePrincipal   (remove the longest '*:' from the start)
```

**Functions.**

```bash
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
log "Creating things"
```

`$*` is all arguments joined by spaces, and `\033[1;34m` is an ANSI escape for bold blue text.

**Heredocs** write multi-line text to a file:

```bash
cat > out.env <<EOF
RG=$RG
EOF
```

Variables are expanded inside `<<EOF`. Use `<<'EOF'` (quoted) to stop expansion.

**Quoting.** Always write `"$VAR"`, not `$VAR`. Unquoted variables are split on spaces and glob-expanded. Every variable in `provision.sh` is quoted.

### 3.11 PowerShell equivalents

You will mostly run `provision.sh` from Git Bash, but you need to translate between shells when experimenting in PowerShell.

| Bash | PowerShell |
|---|---|
| `RG=rg-codeguardian-dev` | `$RG = "rg-codeguardian-dev"` |
| `RG="${RG:-default}"` | `if (-not $RG) { $RG = "default" }` |
| `X=$(az ... -o tsv)` | `$X = az ... -o tsv` |
| `cmd 2>/dev/null \|\| other` | `cmd 2>$null; if ($LASTEXITCODE -ne 0) { other }` |
| `\` line continuation | `` ` `` (backtick) at end of line |
| `set -e` | No direct equivalent for native commands in 5.1; check `$LASTEXITCODE` after each `az` call. In PowerShell 7.3+: `$PSNativeCommandUseErrorActionPreference = $true; $ErrorActionPreference = 'Stop'` |
| `export LOC=swedencentral` | `$env:LOC = "swedencentral"` |
| `for c in a b c; do ...; done` | `foreach ($c in "a","b","c") { ... }` |

A small helper makes PowerShell scripts fail fast like `set -e`:

```powershell
function Invoke-Az {
  az @args
  if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed with exit code $LASTEXITCODE" }
}
Invoke-Az group create -n rg-learn-azcli -l centralindia -o none
```

---

## 4. Level 3 · Production depth (advanced)

### 4.1 Quotas and limits

A subscription has **quotas**: per-region limits on vCPUs, Cosmos accounts, Search services and, most importantly for us, **Azure OpenAI tokens-per-minute per model per region**. Hitting a quota at creation time gives errors like `InsufficientQuota` or `QuotaExceeded`. Hitting it at runtime gives HTTP 429. The PLAN.md risk table lists "AOAI 429 or quota limits" first for a reason.

```powershell
# Azure OpenAI quota usage in a region (Skill 2 explains the numbers)
az cognitiveservices usage list -l centralindia -o table
```

Quota increases are requested in the portal (for Azure OpenAI: the Foundry portal's Quota page). Request early; approvals can take days.

### 4.2 Cost management and budgets

Cloud cost surprises come from three places: **always-on** resources (AI Search Basic and Cosmos DB provisioned throughput bill every hour whether you use them or not), **usage** (tokens sent to Azure OpenAI, log ingestion into Log Analytics), and **forgotten** resources (an environment from a demo three months ago). CodeGuardian dev touches all three.

Rough orders of magnitude while idle (always check the Azure pricing calculator for your region and date, because prices change): AI Search Basic is the largest fixed cost (tens of US dollars per month), Cosmos DB with three containers at the default dedicated throughput is next, ACR Basic and Key Vault are small, and Container Apps on the Consumption plan costs nearly nothing while scaled to zero. Azure OpenAI Standard deployments are billed per token, not per hour, so they cost nothing while idle.

Tools:

- **Cost analysis** (portal → Cost Management → Cost analysis): filter by resource group or by the `project` tag, group by service. Look at it after the first week.
- **Budgets**: an amount per month for a scope with alert thresholds. A budget **does not stop spending**; it emails you. Set one on day one (also step 4 of the `azure-deploy` skill's checklist and §12 of [`00_resources_setup.md`](../00_resources_setup.md)). The portal flow is simplest: Cost Management → Budgets → Add, scope `rg-codeguardian-dev`, alerts at 50/80/100%. The CLI has `az consumption budget create`, but its notification options are limited and the command has changed between versions; use the portal unless you need automation.
- **Clean-up**: `az group delete -n rg-codeguardian-dev --yes` at the end of Phase 14. Between study sessions, you can scale Container Apps to zero and leave the rest.

### 4.3 Soft delete: why you cannot reuse a name after deleting

Key Vault and Azure AI services (including Azure OpenAI) keep deleted resources in a **soft-deleted** state for a retention period. While soft-deleted, the name is still taken, so rerunning `provision.sh` with the same suffix after deleting the resource group fails with "already exists" or "conflict".

```powershell
az keyvault list-deleted -o table
az keyvault purge -n kv-codeguard4821            # only if purge protection is OFF

az cognitiveservices account list-deleted -o table
az cognitiveservices account purge -g rg-codeguardian-dev -n aoai-codeguard4821 -l centralindia
```

Purging is permanent. In production you enable **purge protection** on Key Vault precisely so nobody (including an attacker with your credentials) can do this. In a dev sandbox you usually just pick a new suffix.

### 4.4 Guardrails: locks and policy

- A **resource lock** stops accidental deletion: `az lock create -n no-delete --lock-type CanNotDelete -g rg-codeguardian-prod`. Locks apply even to Owners, which is the point. Don't put one on your dev group unless you like confusing yourself during clean-up.
- **Azure Policy** enforces rules at ARM level (allowed regions, required tags, "storage accounts must disable public blob access"). In company subscriptions you may hit `RequestDisallowedByPolicy`. Read the policy name in the error and ask its owner; don't try to work around it.

### 4.5 Running Bash scripts on Windows: three traps

These three traps apply directly to `provision.sh` on your machine.

**Trap 1: Git Bash rewrites arguments that start with `/`.** Git Bash (MSYS2) assumes that any argument starting with `/` is a Unix path and converts it to a Windows path when it calls a Windows program. `az` on Windows is a Windows Python program, so its arguments are converted. You can see it yourself:

```bash
python -c "import sys; print(sys.argv[1:])" "/" "/repo" "/subscriptions/abc"
# ['C:/Program Files/Git/', 'C:/Program Files/Git/repo', 'C:/Program Files/Git/subscriptions/abc']
```

`provision.sh` passes three kinds of such arguments: `--partition-key-path /repo`, the Cosmos role scope `--scope "/"`, and every ARM resource ID used as `--scope "$AOAI_SCOPE"` (these start with `/subscriptions/`). All of them get mangled, and because those lines end in `|| true` the failures are **silently swallowed**. The fix is one environment variable that turns conversion off:

```bash
export MSYS_NO_PATHCONV=1
bash infra/provision.sh
```

WSL and Azure Cloud Shell do not have this problem.

**Trap 2: carriage returns.** On some Windows setups, values captured with `$(az ... -o tsv)` end with an invisible `\r`, which breaks the next command with "resource not found" even though the name looks right. Recent Azure CLI installers ship a Bash launcher that forces LF line endings, so you may never see this. If you do, update the CLI, or strip it: `X=$(az ... -o tsv | tr -d '\r')`.

**Trap 3: the suffix is only saved at the end.** `SUF="${SUF:-$RANDOM}"` picks a random number unless `SUF` is set, and the script writes it to `infra/.deploy.env` only in its **last** step. If the first run fails half-way, the second run picks a *new* random suffix and creates a second set of globally named resources. Choose the suffix yourself before the first run:

```bash
export SUF=4821      # your own few digits
```

### 4.6 Observability of your own scripts

- Run a failing command again with `--debug` and read the request URL, body and response. Nine times out of ten the answer is in the response body.
- Every ARM write is recorded in the **Activity Log** of the subscription (portal → Monitor → Activity log, or `az monitor activity-log list -g rg-codeguardian-dev --offset 1h -o table`). This is how you answer "who deleted the vault?".
- Never print secrets. Use `-o none` on commands whose output includes keys, and never `echo` a key "just to check".

### 4.7 Testing infrastructure code

You cannot unit-test `az` calls cheaply, but you can:

1. Lint the script: `shellcheck infra/provision.sh` (install shellcheck via your package manager) catches quoting bugs.
2. Run it twice in a row. The second run must succeed and change nothing. This is the **idempotency test**.
3. Run it into a brand-new resource group (`RG=rg-codeguardian-test SUF=9999 bash infra/provision.sh`), verify, then delete the group. This is the **reproducibility test** the `azure-deploy` skill demands.
4. Verify with read-only commands (Skill 4 ends with a full checklist).

---

## 5. Level 4 · Applying it in CodeGuardian

### 5.1 Before you run anything

1. `az account show -o table`. Is it the right subscription?
2. Are you Owner, or Contributor + User Access Administrator? The script creates **role assignments**, which plain Contributor cannot do. Check with `az role assignment list --assignee <your-upn> --all --query "[].roleDefinitionName" -o tsv`.
3. Register providers (section 2.6) and install the containerapp extension (section 3.4).
4. Check that your region offers the models: `az cognitiveservices model list -l centralindia --query "[?model.name=='gpt-4.1'].{name:model.name, version:model.version, skus:model.skus[].name}" -o json`. Skill 2 explains how to read this.
5. Set a budget (section 4.2).
6. Confirm with yourself that you are happy to create billable resources. AI Search Basic and Cosmos DB start billing immediately.

### 5.2 `infra/provision.sh`, line by line

Open [`infra/provision.sh`](../../infra/provision.sh) next to this guide.

```bash
#!/usr/bin/env bash
# Phase 1 - Azure foundation for CodeGuardian AI.
# Idempotent: re-running reuses the same suffix (stored in infra/.deploy.env).
...
set -euo pipefail
```

Strict mode, as explained in 3.10. The header comment shows the intended invocation: override `CHAT_MODEL` and `CHAT_MODEL_VERSION` from the environment.

```bash
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE="$HERE/.deploy.env"
[[ -f "$STATE" ]] && source "$STATE"
```

`$0` is the script's path as you typed it (`infra/provision.sh`). `dirname` strips the file name, `cd ... && pwd` turns it into an absolute path. Now `HERE` is the `infra` folder no matter which directory you ran the script from. `STATE` is `infra/.deploy.env`, the file this script writes at the end. If it already exists from an earlier run, `source` loads its `KEY=value` lines as shell variables, so `SUF`, `RG` and `LOC` from the previous run are reused. That is how the script stays idempotent across runs. `infra/.deploy.env` is in `.gitignore`. It contains only names and endpoints, but there is no reason to commit environment-specific values.

A subtle detail: `[[ -f "$STATE" ]] && source "$STATE"` would normally make `set -e` exit when the file does not exist (the test returns 1). It doesn't, because a failure on the left of `&&` is one of the `set -e` exceptions.

```bash
RG="${RG:-rg-codeguardian-dev}"
LOC="${LOC:-centralindia}"
SUF="${SUF:-$RANDOM}"
CHAT_MODEL="${CHAT_MODEL:-gpt-4.1}"
CHAT_MODEL_VERSION="${CHAT_MODEL_VERSION:-2025-04-14}"
EMBED_MODEL="${EMBED_MODEL:-text-embedding-3-large}"
EMBED_MODEL_VERSION="${EMBED_MODEL_VERSION:-1}"
CAPACITY="${CAPACITY:-30}"
```

All settings have defaults and can be overridden from the environment (or come from the sourced state file). `$RANDOM` is a Bash built-in that returns 0–32767; remember Trap 3 and set `SUF` yourself. `CAPACITY=30` means 30 capacity units for each model deployment, which for Standard deployments is 30,000 tokens per minute (Skill 2).

```bash
ACR="acrcodeguard$SUF"
LAW="law-codeguardian"
CAE="cae-codeguardian"
AOAI="aoai-codeguard$SUF"
SRCH="srch-codeguard$SUF"
COSMOS="cosmos-codeguard$SUF"
COSMOS_DB="codeguardian"
ST="stcodeguard$SUF"
REPORT_CONTAINER="reports"
KV="kv-codeguard$SUF"
ID="id-codeguard"
```

Names. The globally unique ones carry the suffix, and the ones unique only within the group don't (see the table in 3.5). `COSMOS_DB` and `REPORT_CONTAINER` are child names inside accounts, so they need no suffix and match the defaults in [`common/config.py`](../../common/config.py) (`cosmos_db = "codeguardian"`, `report_container = "reports"`).

```bash
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
log "Resource group $RG ($LOC), suffix $SUF"
az group create -n "$RG" -l "$LOC" -o none
```

A logging helper, then the resource group. `group create` is a PUT, safe to repeat.

```bash
log "Log Analytics + Container Apps environment"
az monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOC" -o none
LAW_ID=$(az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query customerId -o tsv)
LAW_KEY=$(az monitor log-analytics workspace get-shared-keys -g "$RG" -n "$LAW" --query primarySharedKey -o tsv)
az containerapp env show -g "$RG" -n "$CAE" -o none 2>/dev/null || \
  az containerapp env create -g "$RG" -n "$CAE" -l "$LOC" \
    --logs-workspace-id "$LAW_ID" --logs-workspace-key "$LAW_KEY" -o none
```

The workspace is created (PUT, safe to repeat). Then two values are captured: `customerId` (the workspace's GUID, which the Container Apps environment calls "workspace id"; it is *not* the ARM resource ID) and the primary shared key. The key is a secret. It lives only in a shell variable, is never printed, and is never written to the state file. The environment uses it to ship container logs to the workspace. Then the environment is created with `show || create`, because re-creating an environment is slow and can fail.

```bash
log "Container Registry"
az acr create -g "$RG" -n "$ACR" --sku Basic --admin-enabled false -o none
```

A Basic registry with the **admin user disabled**. The admin user is a shared username and password for the registry. CodeGuardian pulls images with the managed identity and the `AcrPull` role instead (Skill 3). This line relies on `create` being repeatable. If a future CLI version rejects a second create because "the name is already in use", wrap it in the `show || create` pattern.

```bash
log "Azure OpenAI + deployments (chat, embed)"
az cognitiveservices account show -g "$RG" -n "$AOAI" -o none 2>/dev/null || \
  az cognitiveservices account create -g "$RG" -n "$AOAI" --kind OpenAI --sku S0 \
    -l "$LOC" --custom-domain "$AOAI" --yes -o none
```

An Azure AI services account of kind `OpenAI`, pricing tier S0. `--custom-domain` gives it the subdomain `https://aoai-codeguard<SUF>.openai.azure.com/`. That custom subdomain is **required for Entra ID (token) authentication**, which is what the whole project uses. `--yes` accepts the service's terms prompt non-interactively.

```bash
az cognitiveservices account deployment show ... --deployment-name chat -o none 2>/dev/null || \
  az cognitiveservices account deployment create -g "$RG" -n "$AOAI" --deployment-name chat \
    --model-name "$CHAT_MODEL" --model-version "$CHAT_MODEL_VERSION" --model-format OpenAI \
    --sku-name Standard --sku-capacity "$CAPACITY" -o none
```

Two **deployments**, named `chat` and `embed`. The deployment name is what the code calls (`CHAT_DEPLOYMENT=chat`), regardless of which model sits behind it. Skill 2 is all about this. `--sku-name Standard` is the deployment type. If your region does not offer `Standard` for your model, the command fails and `set -e` stops the script. That is good: it is a real error. Try `--sku-name GlobalStandard` (Skill 2 explains the trade-off).

```bash
log "Azure AI Search (Entra ID auth enabled)"
az search service show -g "$RG" -n "$SRCH" -o none 2>/dev/null || \
  az search service create -g "$RG" -n "$SRCH" --sku basic -l "$LOC" \
    --auth-options aadOrApiKey --aad-auth-failure-mode http401WithBearerChallenge -o none
```

AI Search on the Basic tier. By default Search accepts only API keys. `--auth-options aadOrApiKey` turns on Entra ID (RBAC) authentication alongside keys, and `--aad-auth-failure-mode` controls what an unauthorised token gets back (a 401 with a challenge header). Without this, `DefaultAzureCredential` cannot talk to Search at all. Skill 4 covers Search.

```bash
log "Cosmos DB (NoSQL) + database + containers"
az cosmosdb show -g "$RG" -n "$COSMOS" -o none 2>/dev/null || \
  az cosmosdb create -g "$RG" -n "$COSMOS" --locations regionName="$LOC" -o none
az cosmosdb sql database create -g "$RG" -a "$COSMOS" -n "$COSMOS_DB" -o none 2>/dev/null || true
for c in findings feedback runs; do
  az cosmosdb sql container create -g "$RG" -a "$COSMOS" -d "$COSMOS_DB" -n "$c" \
    --partition-key-path /repo -o none 2>/dev/null || true
done
```

A Cosmos DB account (the default API is NoSQL, which the CLI calls `sql`), one database `codeguardian`, and three containers `findings`, `feedback` and `runs`, all **partitioned by `/repo`** (PLAN.md Phase 7: "pk = repo"). The `|| true` makes reruns safe. Watch Trap 1 here: `/repo` is exactly the kind of argument Git Bash rewrites. Also note cost. This account uses provisioned throughput, and each container gets its own default throughput (400 RU/s at the time of writing). Skill 4 discusses serverless and free-tier alternatives.

```bash
log "Storage account + reports container"
az storage account create -g "$RG" -n "$ST" -l "$LOC" --sku Standard_LRS \
  --allow-blob-public-access false --min-tls-version TLS1_2 -o none
az storage container create --account-name "$ST" -n "$REPORT_CONTAINER" --auth-mode login -o none || true
```

A general-purpose v2 storage account with locally redundant storage, **public blob access disabled** (reports must never be anonymously readable) and TLS 1.2 minimum. Then the `reports` blob container.

**Watch this line.** `--auth-mode login` means "call the *data plane* with my Entra identity". That needs the **Storage Blob Data Contributor** role, which the script only grants *further down*. Being Owner of the subscription is not enough, because Owner is a control-plane role (Skill 3). On a first run this line usually fails with a 403, `|| true` swallows it, and the `reports` container does not exist. Either rerun the script after about five minutes (the role exists by then) or create the container through the control plane, which needs no data role:

```bash
az storage container-rm create --storage-account "$ST" -g "$RG" -n reports -o none
```

```bash
log "Key Vault (RBAC) + user-assigned managed identity"
az keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null || \
  az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true -o none
az identity create -g "$RG" -n "$ID" -o none
MI_PRINCIPAL=$(az identity show -g "$RG" -n "$ID" --query principalId -o tsv)
MI_ID=$(az identity show -g "$RG" -n "$ID" --query id -o tsv)
```

A Key Vault using the **Azure RBAC** permission model (not legacy access policies), and the **user-assigned managed identity** `id-codeguard` that every Container App will use in Phase 12. Two values are captured: `principalId`, the identity's object ID in Entra ID (used for role assignments), and `id`, its ARM resource ID (used to attach it to Container Apps). Skill 3 explains why there are two IDs, plus a third, `clientId`.

```bash
log "Role assignments for the managed identity (and you, for local dev)"
ME=$(az ad signed-in-user show --query id -o tsv)
scope() { az resource show -g "$RG" -n "$1" --resource-type "$2" --query id -o tsv; }
AOAI_SCOPE=$(scope "$AOAI" Microsoft.CognitiveServices/accounts)
...
```

`ME` is your own object ID. `scope()` is a tiny function that returns the full resource ID of a named resource of a given type. These IDs become the scopes of the role assignments.

```bash
assign() { # principal type role scope
  az role assignment create --assignee-object-id "$1" --assignee-principal-type "$2" \
    --role "$3" --scope "$4" -o none 2>/dev/null || true
}
```

`--assignee-object-id` plus `--assignee-principal-type` avoids a Microsoft Graph lookup. That matters because a brand-new managed identity may not have replicated to Graph yet, and the lookup would fail. `|| true` tolerates "assignment already exists" on reruns, and also hides real errors (section 3.7).

```bash
for P in "$MI_PRINCIPAL:ServicePrincipal" "$ME:User"; do
  PID=${P%%:*}; PT=${P##*:}
  assign "$PID" "$PT" "Cognitive Services OpenAI User" "$AOAI_SCOPE"
  assign "$PID" "$PT" "Search Index Data Contributor" "$SRCH_SCOPE"
  assign "$PID" "$PT" "Search Service Contributor" "$SRCH_SCOPE"
  assign "$PID" "$PT" "Storage Blob Data Contributor" "$ST_SCOPE"
  assign "$PID" "$PT" "Key Vault Secrets User" "$KV_SCOPE"
  az cosmosdb sql role assignment create -g "$RG" -a "$COSMOS" --scope "/" \
    --principal-id "$PID" --role-definition-id 00000000-0000-0000-0000-000000000002 -o none 2>/dev/null || true
done
assign "$MI_PRINCIPAL" ServicePrincipal "AcrPull" "$ACR_SCOPE"
assign "$ME" User "Key Vault Secrets Officer" "$KV_SCOPE"
```

The loop runs twice: once for the managed identity (type `ServicePrincipal`, because a managed identity *is* a special service principal) and once for you (type `User`), so that your local `az login` session has the same data access as the deployed services. The `${P%%:*}` / `${P##*:}` expansions split `"id:type"` into its parts. Each role and why it is needed is the core of Skill 3. Note the Cosmos line: Cosmos DB has its **own** data-plane RBAC system with its own command and a GUID role ID (`...0002` is "Cosmos DB Built-in Data Contributor"), and `--scope "/"` means "the whole account". Then `AcrPull` only for the identity (you push images with `az acr build`, which uses your control-plane rights) and `Key Vault Secrets Officer` only for you, so you can *write* secrets that the identity can only *read*.

```bash
log "Writing $STATE (endpoints only - no secrets)"
cat > "$STATE" <<EOF
RG=$RG
...
AOAI_ENDPOINT=https://$AOAI.openai.azure.com/
...
EOF
```

The state file: names and data-plane endpoints only. Its keys deliberately match the configuration keys from Appendix B (`AOAI_ENDPOINT`, `CHAT_DEPLOYMENT`, `SEARCH_ENDPOINT`, `COSMOS_ENDPOINT`, ...) so that [`infra/smoke_test.py`](../../infra/smoke_test.py) can load it directly and you can copy the values into `.env`. `IDENTITY_ID`, `ACR` and `CAE` are for the Phase 12 deploy commands.

```bash
log "Done. Next: python infra/smoke_test.py   (role assignments can take ~5 min to apply)"
```

Role assignments are eventually consistent: Azure needs a few minutes before a new assignment shows up in tokens and caches. A 403 in the first five minutes is normal.

### 5.3 Running it

From the repository root in **Git Bash**:

```bash
az login                       # if needed
az account show -o table       # right subscription?
export MSYS_NO_PATHCONV=1      # Trap 1
export SUF=4821                # Trap 3: your own digits
export LOC=centralindia        # or a region that has your models
bash infra/provision.sh 2>&1 | tee provision.log
```

`tee` keeps a log file. The script uses `-o none` everywhere, so the log contains no keys, but read it before sharing it anyway.

Expected output: a sequence of blue `==>` lines ending with `==> Done. Next: python infra/smoke_test.py`. The full run typically takes 15–25 minutes, mostly Cosmos DB and the Container Apps environment.

Then:

```bash
cat infra/.deploy.env
bash infra/provision.sh        # the idempotency test: should finish quickly and change nothing
```

### 5.4 A PowerShell version of the core steps (for understanding, not required)

If you want to see the same ideas in PowerShell, here is a faithful port of the first part. It shows the `show || create` idiom, `$LASTEXITCODE`, and how to avoid the Git Bash traps entirely (PowerShell does not rewrite `/` arguments).

```powershell
# provision-core.ps1 - illustrative port of the start of infra/provision.sh
$ErrorActionPreference = "Stop"
$RG  = if ($env:RG)  { $env:RG }  else { "rg-codeguardian-dev" }
$LOC = if ($env:LOC) { $env:LOC } else { "centralindia" }
$SUF = if ($env:SUF) { $env:SUF } else { throw "Set `$env:SUF to your own digits first" }

function Invoke-Az { az @args; if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed" } }
function Test-Az  { az @args -o none 2>$null; return ($LASTEXITCODE -eq 0) }

$KV = "kv-codeguard$SUF"
Write-Host "==> Resource group $RG ($LOC)" -ForegroundColor Blue
Invoke-Az group create -n $RG -l $LOC -o none

Write-Host "==> Key Vault" -ForegroundColor Blue
if (-not (Test-Az keyvault show -g $RG -n $KV)) {
  Invoke-Az keyvault create -g $RG -n $KV -l $LOC --enable-rbac-authorization true -o none
}

Write-Host "==> Cosmos containers" -ForegroundColor Blue
foreach ($c in "findings","feedback","runs") {
  if (-not (Test-Az cosmosdb sql container show -g $RG -a "cosmos-codeguard$SUF" -d codeguardian -n $c)) {
    Invoke-Az cosmosdb sql container create -g $RG -a "cosmos-codeguard$SUF" -d codeguardian -n $c --partition-key-path /repo -o none
  }
}
```

Notice that this port checks existence *per container* with `show` instead of `|| true`, so a real failure in `create` throws instead of disappearing. That is a small upgrade over the Bash script and a good habit.

> On Windows PowerShell 5.1, redirecting a native command's stderr (`2>$null`) while `$ErrorActionPreference = "Stop"` can turn stderr output into a terminating error. If you see `NativeCommandError` from `Test-Az`, use PowerShell 7 (`pwsh`) or set `$ErrorActionPreference = "Continue"` inside `Test-Az`.

### 5.5 Tag and budget what you created

```powershell
az group update -n rg-codeguardian-dev --set tags.project=codeguardian tags.env=dev tags.owner=<your-alias>
az resource list -g rg-codeguardian-dev --query "[].id" -o tsv | ForEach-Object {
  az tag update --resource-id $_ --operation Merge --tags project=codeguardian env=dev -o none
}
```

Then create the budget in the portal (section 4.2).

### 5.6 What later phases expect from this skill

- **Phase 4** creates the search index with Python, but you will use `az search service show` and `--query` to verify it.
- **Phase 7** checks the Cosmos containers with `az cosmosdb sql container show ... --query resource.partitionKey`.
- **Phase 12** runs `az acr build` and `az containerapp create/update` with many flags. Reading `--help` and capturing FQDNs with `--query properties.configuration.ingress.fqdn -o tsv` are everyday tasks.
- **Phase 13** queries Log Analytics with `az monitor log-analytics query`.
- **Phase 14** deletes the resource group and purges soft-deleted resources.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Who am I?
**Goal:** print your user name, subscription name, subscription ID and tenant ID on one line.
**Hints:** `az account show`, a multi-select hash, `-o tsv` or `-o table`.
**You're done when** one command prints all four values and nothing else.

<details><summary>Solution</summary>

```powershell
az account show --query "{user:user.name, sub:name, id:id, tenant:tenantId}" -o table
```
</details>

### Exercise 2 (warm-up): A disposable group
**Goal:** create `rg-learn-<you>` with tags `project=learning` and `env=sandbox`, list all groups with that tag, then delete it without waiting.
**You're done when** `az group list --tag project=learning -o table` shows the group, and a later run shows nothing.

<details><summary>Solution</summary>

```powershell
az group create -n rg-learn-me -l centralindia --tags project=learning env=sandbox -o none
az group list --tag project=learning -o table
az group delete -n rg-learn-me --yes --no-wait
```
</details>

### Exercise 3: JMESPath drills
**Goal:** using `az account list-locations`, print (a) how many regions exist, (b) the names of the regions whose `name` contains `india`, sorted, (c) a table of `name` and `displayName` for regions in the `Asia Pacific` geography group.
**Hints:** run it once with `-o json` and look for the field that holds the geography group (it is nested under `metadata`).
**You're done when** all three queries run without errors and the outputs make sense.

<details><summary>Solution</summary>

```powershell
az account list-locations --query "length(@)"
az account list-locations --query "sort_by([?contains(name,'india')], &name)[].name" -o tsv
az account list-locations --query "[?metadata.geographyGroup=='Asia Pacific'].{name:name, display:displayName}" -o table
```
</details>

### Exercise 4: Prove the Git Bash trap
**Goal:** demonstrate MSYS path conversion and its fix without touching Azure.
**Hints:** use Python to print `sys.argv`.
**You're done when** you can show the converted and unconverted output side by side and explain which `provision.sh` lines would be affected.

<details><summary>Solution</summary>

```bash
python -c "import sys; print(sys.argv[1:])" / /repo
MSYS_NO_PATHCONV=1 python -c "import sys; print(sys.argv[1:])" / /repo
```
Affected lines: `--partition-key-path /repo`, the Cosmos `--scope "/"`, and every `assign ... "$X_SCOPE"` call (resource IDs begin with `/subscriptions/`).
</details>

### Exercise 5: An idempotent mini-script
**Goal:** write `learn.sh` (in your scratch folder, not the repo) that, with `set -euo pipefail`, creates a resource group, a Key Vault using `show || create`, and a user-assigned identity, then prints the vault ID. Run it twice.
**You're done when** the second run succeeds, creates nothing new, and `shellcheck learn.sh` reports no warnings (if you have shellcheck).

<details><summary>Solution sketch</summary>

```bash
#!/usr/bin/env bash
set -euo pipefail
RG="${RG:-rg-learn-me}"; LOC="${LOC:-centralindia}"; SUF="${SUF:?set SUF}"
KV="kv-learn$SUF"
az group create -n "$RG" -l "$LOC" -o none
az keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null || \
  az keyvault create -g "$RG" -n "$KV" -l "$LOC" --enable-rbac-authorization true -o none
az identity create -g "$RG" -n id-learn -o none
az keyvault show -g "$RG" -n "$KV" --query id -o tsv
```
`${SUF:?set SUF}` stops with an error message if `SUF` is unset, a stricter alternative to `$RANDOM`. Remember to delete the group and, because of soft delete, either purge the vault or use a new suffix next time.
</details>

### Exercise 6: Make an error visible
**Goal:** show that `|| true` hides real failures. Write a one-line role assignment with a deliberately misspelt role name (`"Key Vault Secret User"`) and `2>/dev/null || true`, then the same without the suppression.
**You're done when** you can explain why the first version "succeeds" and how you would detect the problem afterwards (`az role assignment list ...`).

<details><summary>Solution sketch</summary>

The first returns exit code 0 and prints nothing, because `|| true` replaced the failure with success. The second prints `Role 'Key Vault Secret User' doesn't exist`. Detect afterwards with:

```bash
az role assignment list --assignee-object-id "$ME" --scope "$KV_SCOPE" --query "[].roleDefinitionName" -o tsv
```
</details>

### Exercise 7 (project-level): Run Phase 1 provisioning
**Goal:** run `infra/provision.sh` end to end in Git Bash with `MSYS_NO_PATHCONV=1` and a fixed `SUF`, then run it a second time.
**You're done when** (a) `infra/.deploy.env` exists, (b) `az resource list -g rg-codeguardian-dev -o table` lists the nine resource types from the diagram in section 1, (c) the three Cosmos containers report partition key `/repo` (`az cosmosdb sql container show -g $RG -a $COSMOS -d codeguardian -n findings --query "resource.partitionKey.paths" -o tsv`), (d) the `reports` container exists (`az storage container-rm show --storage-account $ST -g $RG -n reports -o none`), and (e) the second run finishes without errors.

<details><summary>Hints if something fails</summary>

Re-run the failing command by hand without `-o none 2>/dev/null || true` and with `--debug`. The most common causes are an unregistered provider, a model that your region does not offer, a quota limit, or a name already taken (try a new `SUF`).
</details>

### Exercise 8 (project-level, stretch): Port provisioning to Bicep
**Goal:** write `infra/main.bicep` (in a branch, if you choose to keep it) that declares the storage account and `reports` container, and deploy it with `az deployment group create -g rg-codeguardian-dev -f infra/main.bicep`. Preview with `what-if` first.
**You're done when** `az deployment group what-if` shows "no change" for a storage account that already matches.

<details><summary>Solution sketch</summary>

```bicep
param location string = resourceGroup().location
param name string
resource st 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: name
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { allowBlobPublicAccess: false, minimumTlsVersion: 'TLS1_2' }
}
resource blob 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = { parent: st, name: 'default' }
resource reports 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = { parent: blob, name: 'reports' }
```
```powershell
az deployment group what-if -g rg-codeguardian-dev -f infra/main.bicep -p name=stcodeguard4821
```
API versions in Bicep change over time. Use the one your editor's Bicep extension suggests.
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Resources created in the wrong subscription | Default subscription was not the one you meant | `az account show` before every session; `az account set --subscription ...` |
| `MissingSubscriptionRegistration` | Resource provider not registered | `az provider register --namespace Microsoft.App --wait` (or the namespace in the error) |
| `'containerapp' is misspelled or not recognized` | Extension missing | `az extension add -n containerapp --upgrade` |
| `unrecognized arguments: --xyz` | CLI too old, or option renamed | `az upgrade`; check `-h` for the current name |
| `StorageAccountAlreadyTaken`, `VaultAlreadyExists`, `name not available` | Global name collision, or your own soft-deleted resource | New `SUF`; or `az keyvault list-deleted` / `az cognitiveservices account list-deleted` and purge |
| Second run of `provision.sh` created a second set of resources | First run failed before writing `.deploy.env`, new `$RANDOM` suffix | Always `export SUF=...` before the first run; delete the strays |
| Cosmos containers missing, role assignments missing, no error shown | Git Bash rewrote `/repo`, `/` and `/subscriptions/...`; `\|\| true` hid the failure | `export MSYS_NO_PATHCONV=1`, rerun |
| `reports` container missing after first run | `--auth-mode login` ran before you had Storage Blob Data Contributor | Rerun after 5 minutes, or `az storage container-rm create ...` |
| `ResourceNotFound` for a name that looks right | Trailing `\r` or quotes in a captured variable (`-o json` instead of `-o tsv`) | Use `-o tsv`; `\| tr -d '\r'`; update the CLI |
| `AuthorizationFailed ... Microsoft.Authorization/roleAssignments/write` | You are Contributor, not Owner / User Access Administrator | Ask for the role, or ask an admin to run the role section |
| `RequestDisallowedByPolicy` | Azure Policy in your organisation forbids the setting or region | Read the policy name in the error; pick a compliant option |
| `InsufficientQuota` on deployment create | Not enough TPM quota for that model/region/type | Lower `CAPACITY`, use another region, or request quota (Skill 2) |
| JMESPath returns `null` or nothing | Wrong field path or case (`Name` vs `name`) | Look at `-o json` output first; JMESPath is case-sensitive |
| PowerShell mangles a query with backticks | Backtick is PowerShell's escape character | Use single-quoted strings for the query |

---

## 8. Self-check quiz

1. Put these in order from largest to smallest container: resource group, tenant, resource, subscription.
2. What is the difference between the control plane and the data plane? Give a CodeGuardian example of each.
3. Why do storage account names have no hyphens in this project?
4. What does `az keyvault show ... -o none 2>/dev/null || az keyvault create ...` do, and what failure does it fail to distinguish?
5. What does `set -u` protect you from? Give a dangerous example.
6. Why does `[[ -f "$STATE" ]] && source "$STATE"` not stop a `set -e` script when the file is missing?
7. Which output format should you use when capturing a value into a variable, and why?
8. Write a query that prints the names of all Key Vaults in a resource group.
9. What does a budget do when you reach 100% of its amount?
10. Why can't you immediately re-create a Key Vault with the same name after deleting its resource group?
11. Name three lines of `provision.sh` affected by Git Bash path conversion.
12. What is a resource provider, and what error do you see if one is not registered?

<details><summary>Answers</summary>

1. Tenant → subscription → resource group → resource.
2. Control plane: managing resources through ARM (`management.azure.com`), e.g. `az keyvault create`. Data plane: using a resource through its own endpoint, e.g. reading a secret from `https://kv-codeguard4821.vault.azure.net`. Permissions are separate.
3. Storage account names may contain only lowercase letters and digits (and must be globally unique). ACR names allow letters and digits only.
4. It creates the vault only if `show` fails. But `show` also fails for wrong subscription, missing permission or a network error, so the script may then try (and fail) to create, or misreport.
5. Using an unset (e.g. misspelt) variable. Example: `az group delete -n "$RG_NAME" --yes` with a typo would otherwise run with an empty name. With `-u` the script stops.
6. A failing command on the left side of `&&` or `||` is one of the `set -e` exceptions.
7. `tsv`: no quotes, no headers, just the value. `json` would include quote characters.
8. `az resource list -g <rg> --resource-type Microsoft.KeyVault/vaults --query "[].name" -o tsv` (or `az keyvault list -g <rg> --query "[].name" -o tsv`).
9. It sends alerts (email, action groups). It does not stop resources or block spending.
10. Key Vault is soft-deleted and keeps its name for the retention period. Purge it (if purge protection is off) or use a new name.
11. `--partition-key-path /repo`, the Cosmos `--scope "/"`, and every `assign` with a `/subscriptions/...` scope.
12. The ARM "department" that implements a resource type (e.g. `Microsoft.App`). If it is not registered you get `MissingSubscriptionRegistration`.
</details>

---

## 9. Interview / design-review questions

**Q1. Your teammate wants to keep using `provision.sh` for production. What would you push back on, and what would you propose?**
<details><summary>Model answer</summary>

The script is fine for learning and dev, but for production I'd point out: (1) `|| true` and `2>/dev/null` hide real failures, so a missing role assignment shows up later as a runtime 403; (2) there is no drift detection, so portal changes are invisible; (3) state is a local file (`.deploy.env`), not shared; (4) there is no preview of changes. I'd propose Bicep (or Terraform) deployed by a pipeline with `what-if` on pull requests, a service principal or workload identity federation for the pipeline instead of a human login, environment parameters files for dev/test/prod, and a verification stage that asserts the expected role assignments exist. I would keep `az` scripts for one-off operations and diagnostics.
</details>

**Q2. Why put all of CodeGuardian dev in one resource group? When would you split it?**
<details><summary>Model answer</summary>

A resource group is a lifecycle and access boundary: delete it and everything goes, assign a role on it and everything inherits. For a single-team dev environment that is ideal. I'd split when lifecycles or owners differ: shared, long-lived resources (a central Log Analytics workspace, a shared ACR, the Azure OpenAI account with scarce quota) in a "platform" group owned by the platform team, and per-environment app groups that can be deleted freely. Prod would live in a separate subscription for billing, quota and blast-radius isolation.
</details>

**Q3. A role assignment command in your pipeline intermittently fails with "principal does not exist in the directory". Why, and how do you fix it?**
<details><summary>Model answer</summary>

The managed identity was just created and has not replicated to Microsoft Graph yet. When you pass `--assignee <id>`, the CLI looks the principal up in Graph to find its type, and that lookup fails. Fix: pass `--assignee-object-id` with `--assignee-principal-type ServicePrincipal`, which skips the lookup (this is what `provision.sh` does), and add a retry with backoff for the remaining replication window.
</details>

**Q4. How would you keep Azure costs for this project under control over a three-month course?**
<details><summary>Model answer</summary>

Budget with alerts on the resource group from day one; tags for cost analysis; a weekly look at cost by service. Choose cheaper SKUs for dev: Cosmos serverless or free tier instead of provisioned containers, Container Apps scaled to zero, ACR Basic. AI Search Basic is the main fixed cost, so delete and recreate it from the ingest script if there are long breaks, because the index can be rebuilt. Use Standard (pay-per-token) model deployments and keep `MAX_FILES`/`MAX_TOKENS_PER_FILE` budgets. Delete the group at the end and purge soft-deleted resources.
</details>

**Q5. What's the difference between `az ... create` being idempotent and the script being idempotent?**
<details><summary>Model answer</summary>

A single PUT-based create is idempotent: same definition, same result. A script is idempotent only if every step is, *and* its inputs are stable across runs. `provision.sh` makes inputs stable through the state file, but only once it has been written; a random suffix generated on each failed run breaks idempotency. Steps like role assignment creation are not idempotent on their own (they conflict), so the script wraps them. And a PUT with *different* parameters is not a no-op: it changes or reverts configuration. A truly idempotent script has fixed inputs, desired-state steps and a verification that the end state is correct.
</details>

**Q6. Why does the script assign roles to *you* as well as to the managed identity? Is that a security problem?**
<details><summary>Model answer</summary>

Locally, `DefaultAzureCredential` uses your `az login` identity, so you need the same data-plane roles to run the services on your laptop without keys. That is the price of the secretless approach in dev. It is acceptable in a dev subscription. In production, humans should not hold standing data-plane access. Use Privileged Identity Management for just-in-time elevation, and keep production data access to the workload identities. Note the asymmetry the script already has: you get Key Vault Secrets *Officer* (write), the identity only Secrets *User* (read).
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Tenant** | An instance of Microsoft Entra ID; your organisation's directory of identities. Identified by a tenant ID (GUID). |
| **Subscription** | A billing and quota container for resources, trusted by exactly one tenant. |
| **Management group** | An optional container above subscriptions for applying policy and RBAC to many subscriptions. |
| **Resource group** | A logical container for resources that share a lifecycle. |
| **Resource** | A single manageable item (vault, database account, registry). |
| **Region** | A geographic location containing one or more datacenters. |
| **ARM** | Azure Resource Manager, the single control-plane API for all resources. |
| **Resource provider** | The service behind ARM that implements a namespace of resource types (e.g. `Microsoft.Search`). |
| **Resource ID** | The full path-like identifier of a resource, used as an RBAC scope. |
| **Control plane / data plane** | Managing resources through ARM vs using a resource through its own endpoint. |
| **JMESPath** | The query language used by `--query`. |
| **Idempotent** | Safe to run repeatedly; the end state is the same as running once. |
| **Soft delete** | A retention state where a deleted resource can be recovered and its name stays reserved. |
| **Purge** | Permanently delete a soft-deleted resource. |
| **Quota** | A per-subscription, per-region limit on a resource or capacity. |
| **Budget** | A cost threshold that triggers alerts; it does not stop spending. |
| **Tag** | A key–value label on a resource or group, used for cost and governance. |
| **Bicep** | Azure's declarative infrastructure-as-code language, compiled to ARM templates. |
| **`set -euo pipefail`** | Bash strict mode: stop on errors, unset variables and failing pipeline stages. |
| **MSYS path conversion** | Git Bash's automatic rewriting of `/...` arguments to Windows paths. |

---

## 11. Further reading (official documentation)

- Azure fundamentals and resource hierarchy: https://learn.microsoft.com/azure/azure-resource-manager/management/overview
- Azure CLI documentation: https://learn.microsoft.com/cli/azure/
- Get started with Azure CLI: https://learn.microsoft.com/cli/azure/get-started-with-azure-cli
- Query Azure CLI output with JMESPath: https://learn.microsoft.com/cli/azure/query-azure-cli
- Output formats: https://learn.microsoft.com/cli/azure/format-output-azure-cli
- Tips for using the Azure CLI (quoting, shells): https://learn.microsoft.com/cli/azure/use-azure-cli-successfully
- Resource providers and types: https://learn.microsoft.com/azure/azure-resource-manager/management/resource-providers-and-types
- Naming rules and restrictions: https://learn.microsoft.com/azure/azure-resource-manager/management/resource-name-rules
- Cloud Adoption Framework naming and tagging: https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/resource-naming
- Cost Management and budgets: https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets
- Key Vault soft delete: https://learn.microsoft.com/azure/key-vault/general/soft-delete-overview
- Bicep documentation: https://learn.microsoft.com/azure/azure-resource-manager/bicep/
- JMESPath specification and tutorial: https://jmespath.org/
- GNU Bash manual (The Set Builtin): https://www.gnu.org/software/bash/manual/bash.html

---

## 12. Next step

Continue with **[Phase 1 · Skill 2: Azure OpenAI](phase1_skill2_azure_openai.md)**, where you will learn what the `chat` and `embed` deployments you just created actually are, and make your first model call with `infra/smoke_test.py`.
