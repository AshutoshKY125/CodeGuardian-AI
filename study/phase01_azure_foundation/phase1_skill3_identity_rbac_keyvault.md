# Phase 1 · Skill 3: Identity, RBAC and Key Vault

| | |
|---|---|
| **Where this skill is used in CodeGuardian** | Phase 1: the managed identity `id-codeguard`, the role assignments and the Key Vault in [`infra/provision.sh`](../../infra/provision.sh). Phase 2: `get_credential()` and the key-or-Entra rule in [`common/azure_clients.py`](../../common/azure_clients.py), secret fields (`SecretStr`) in [`common/config.py`](../../common/config.py). Phase 9: Entra ID tokens between A2A services. Phase 10: the GitHub webhook secret and App private key in Key Vault. Phase 12: `--user-assigned`, `--registry-identity`, `secretref:` in Container Apps. Phase 13: auditing and hardening. |
| **Prerequisites** | [Skill 1: Azure fundamentals and CLI](phase1_skill1_azure_fundamentals_and_cli.md) (resource IDs, scopes) and [Skill 2: Azure OpenAI](phase1_skill2_azure_openai.md) (token provider). |
| **Estimated study time** | 7–9 hours |
| **Packages** | `azure-identity`, `azure-keyvault-secrets`. Check versions with `pip show azure-identity azure-keyvault-secrets`. |

**Learning objectives.** By the end of this guide you will be able to:

1. Explain authentication vs authorisation, and what an Entra ID access token contains (audience, object ID, tenant, expiry).
2. Distinguish users, groups, app registrations, service principals and managed identities (system-assigned vs user-assigned), and know which IDs (`principalId`, `clientId`, resource `id`) each command needs.
3. Read an Azure RBAC role definition, create and audit role assignments at the right scope, and separate control-plane from data-plane permissions, including Cosmos DB's own data-plane RBAC.
4. Explain exactly how `DefaultAzureCredential` picks an identity on your laptop and in Container Apps, and debug it when it picks the wrong one.
5. Use Key Vault (RBAC mode) to store, read, version and rotate secrets, and wire them into Container Apps as `secretref:` values.
6. Justify every role assigned in Phase 1 and design the "secretless" architecture CodeGuardian follows.

---

## 1. Why this skill exists

CodeGuardian is made of about ten services (an orchestrator, five agents, three MCP servers) that read and write five Azure data services (Azure OpenAI, AI Search, Cosmos DB, Blob Storage, Key Vault) and pull images from a registry. Each of those calls must answer two questions:

1. **Who are you?** That is **authentication** (AuthN).
2. **Are you allowed to do this, here?** That is **authorisation** (AuthZ).

The traditional answer is a password or API key per service, pasted into configuration. That gives you a dozen long-lived secrets that can leak through a commit, a log line, a crash dump or a container image, and when one leaks you can't tell who used it. CodeGuardian's rule 5 forbids this: *"No secrets in code, images, logs or commits. Use `DefaultAzureCredential` (managed identity) and Key Vault."* PLAN.md calls the principle **secretless**.

### Mental model: the conference badge

Think of a large conference centre.

- **Microsoft Entra ID** is the registration desk. It knows every attendee (identity) and issues **badges** (access tokens) after checking ID (authentication). A badge has your name, which hall it is valid for (**audience**), and an expiry time (about an hour).
- **Azure RBAC** is the list at each hall's door: "Badge holders in group *Speakers* may enter Hall C and use the podium." The rule is a **role** (*Speaker*) granted to a **principal** (you) at a **scope** (Hall C). Each door checks the badge and the list.
- A **managed identity** is a badge that Azure issues *to a machine*, automatically. The machine never holds a password; it asks the local Azure badge printer for a fresh badge whenever it needs one.
- **Key Vault** is the cloakroom safe for things that cannot be badges, like the GitHub webhook secret, which GitHub (not Entra) checks. Only badge holders with the right role can open it.

```
         ┌─────────────────────── Microsoft Entra ID (tenant) ───────────────────────┐
         │ users · groups · app registrations · service principals · managed ids     │
         └───────────────┬───────────────────────────────────────────────────────────┘
                         │ 1. "I am id-codeguard, give me a token for audience X"
                         ▼
┌──────────────────┐  2. access token (JWT, ~1h)   ┌──────────────────────────────────┐
│ Container App    │ ────────────────────────────▶ │ Azure OpenAI / Search / Cosmos / │
│ (orchestrator)   │  Authorization: Bearer eyJ…   │ Blob / Key Vault (data plane)    │
│ DefaultAzure-    │                               │ 3. checks RBAC: does this oid    │
│ Credential → MI  │ ◀──────────────────────────── │    hold a role with the needed   │
└──────────────────┘  4. 200 OK / 403 Forbidden    │    dataAction at this scope?     │
                                                   └──────────────────────────────────┘
```

No password appears anywhere in that picture. The only remaining secrets are those that external systems require (GitHub), and those live in Key Vault, fetched by identity.

---

## 2. Level 1 · Foundations (beginner)

### 2.1 Authentication vs authorisation

- **Authentication** proves identity: password + MFA for you, a certificate or federated token for an app, the platform itself for a managed identity. The result is a **token**.
- **Authorisation** decides what that identity may do: RBAC role assignments evaluated by the resource.

Errors tell you which step failed:

| HTTP status | Meaning | Typical CodeGuardian cause |
|---|---|---|
| **401 Unauthorized** | Authentication failed: no token, expired token, wrong audience, wrong tenant | Token for the wrong resource; Search without Entra auth enabled |
| **403 Forbidden** | Authenticated fine, but not allowed | Role missing, wrong scope, or not propagated yet |

Memorise this. It halves your debugging time.

### 2.2 Microsoft Entra ID and the tenant

Entra ID (formerly Azure Active Directory) is Microsoft's cloud identity service. Your **tenant** is your organisation's instance of it, with a tenant ID (a GUID) and a domain such as `contoso.onmicrosoft.com`. Every subscription trusts exactly one tenant: identities from that tenant can be granted roles on the subscription's resources.

```powershell
az account show --query "{tenant:tenantId, user:user.name, type:user.type}" -o table
az ad signed-in-user show --query "{name:displayName, objectId:id, upn:userPrincipalName}" -o table
```

The **object ID** (`id`, also called `oid` or `principalId`) is the identity's unique identifier in the tenant. Role assignments refer to principals by object ID. `provision.sh` captures yours as `ME`.

### 2.3 Tokens: look inside one

An Entra ID access token is a **JWT** (JSON Web Token): three base64url-encoded parts separated by dots, `header.payload.signature`. The payload is readable by anyone, and the signature stops anyone from changing it. Let's look at yours:

```powershell
$tok = az account get-access-token --resource https://vault.azure.net --query accessToken -o tsv
python -c "import sys,json,base64; p=sys.argv[1].split('.')[1]; p+='='*(-len(p)%4); c=json.loads(base64.urlsafe_b64decode(p)); print(json.dumps({k:c.get(k) for k in ['aud','iss','tid','oid','upn','exp','scp']}, indent=2))" $tok
Remove-Variable tok
```

Expected (values abbreviated):

```json
{
  "aud": "https://vault.azure.net",
  "iss": "https://sts.windows.net/<tenant-id>/",
  "tid": "<tenant-id>",
  "oid": "<your-object-id>",
  "upn": "you@contoso.com",
  "exp": 1765720000,
  "scp": "user_impersonation"
}
```

The fields that matter:

- `aud` (**audience**): which service the token is for. A token for `https://vault.azure.net` is rejected by Cosmos DB with a 401. Each Azure service has its own audience, requested as a **scope** ending in `/.default`:

  | Service | Scope requested by the SDK |
  |---|---|
  | Azure Resource Manager (control plane) | `https://management.azure.com/.default` |
  | Azure OpenAI / AI services | `https://cognitiveservices.azure.com/.default` |
  | Azure AI Search | `https://search.azure.com/.default` |
  | Cosmos DB | `https://<account>.documents.azure.com/.default` |
  | Storage (Blob) | `https://storage.azure.com/.default` |
  | Key Vault | `https://vault.azure.net/.default` |

  The Azure SDK clients choose the right scope for you. You only pass it explicitly for Azure OpenAI (`get_bearer_token_provider(..., "https://cognitiveservices.azure.com/.default")`), because the `openai` package is not an Azure SDK.
- `oid`: **who** this is. RBAC matches it against role assignments.
- `tid`: which tenant issued it. Signed into the wrong tenant? Wrong `tid`, and you get a 401.
- `exp`: Unix timestamp of expiry (around an hour after issue). Credentials refresh tokens automatically.

> A token is a bearer credential: anyone holding it can use it until it expires. Never paste real tokens into websites or chat, and never log them.

### 2.4 Security principals

A **security principal** is anything that can be granted access. There are four kinds:

| Principal | What it is | CodeGuardian example |
|---|---|---|
| **User** | A person | You (`ME` in `provision.sh`) |
| **Group** | A set of principals; assign roles to groups, not individuals, at scale | A "codeguardian-devs" group (production practice) |
| **Service principal** | The identity of an application *in one tenant*. Created from an **app registration** (the global app definition). Authenticates with a secret, a certificate or a federated credential. | A CI/CD pipeline deploying the project |
| **Managed identity** | A service principal that **Azure manages for you**: no secret you can see, credentials rotated automatically, usable only from Azure compute | `id-codeguard`, used by every Container App |

An **app registration** and its **service principal** are two objects. The registration (in *App registrations*) is the blueprint, with its client ID and credentials. The service principal (in *Enterprise applications*) is the instance in your tenant that receives role assignments. For managed identities, you only ever see the service principal side.

Don't confuse these with a **GitHub App** (Phase 10). That is GitHub's own identity system and has nothing to do with Entra ID. Its private key is one of the few secrets CodeGuardian must store in Key Vault.

### 2.5 Managed identities: system-assigned vs user-assigned

| | System-assigned | User-assigned |
|---|---|---|
| Created | By enabling it *on* a resource (`az containerapp identity assign --system-assigned`) | As its own resource (`az identity create`) |
| Lifecycle | Deleted with the resource | Independent; survives app deletion |
| Sharing | One resource only | Can be attached to many resources |
| Role assignments | Must be made *after* the app exists | Can be made **before** any app exists |
| Typical use | One app, one identity, simplest isolation | Shared identity for a group of apps; pre-granted roles; image pulls at creation time |

CodeGuardian uses one **user-assigned** identity, `id-codeguard`, for three practical reasons. First, roles are granted in Phase 1, long before the apps exist in Phase 12. Second, Container Apps can pull images from ACR using the identity *at creation time* (`--registry-identity`), which with a system-assigned identity is a chicken-and-egg problem because the identity doesn't exist until the app does. Third, it keeps the learning project simple. The trade-off (Level 3) is that all services share the same permissions. The original project document suggests that each agent can have "its own managed identity or scoped credentials". That's the production-grade option.

A user-assigned identity has **three identifiers**, and every beginner mixes them up:

```powershell
az identity show -g rg-codeguardian-dev -n id-codeguard --query "{principalId:principalId, clientId:clientId, id:id}" -o json
```

| Field | Is | Used for |
|---|---|---|
| `principalId` | Object ID of its service principal | **Role assignments** (`--assignee-object-id`; Cosmos `--principal-id`) |
| `clientId` | Application (client) ID | **Telling code which identity to use**: `AZURE_CLIENT_ID` env var / `managed_identity_client_id` |
| `id` | ARM resource ID `/subscriptions/.../userAssignedIdentities/id-codeguard` | **Attaching** it to an app: `--user-assigned`, `--registry-identity`, `identityref:` |

`provision.sh` captures `principalId` (as `MI_PRINCIPAL`) and `id` (as `MI_ID`, written to `.deploy.env` as `IDENTITY_ID`). You will need `clientId` in Phase 12. Get it with the command above.

How does code in a container get a token without a secret? Azure injects a local token endpoint into the compute environment (in Container Apps, the `IDENTITY_ENDPOINT` and `IDENTITY_HEADER` environment variables). The SDK calls it: "give me a token for `https://vault.azure.net` for client ID X". The platform verifies that the identity is attached to this app and returns a token. There's nothing to steal from the image or the configuration.

### 2.6 Azure RBAC in one sentence

> A **role assignment** grants a **security principal** a **role definition** at a **scope**.

- **Role definition**: a named list of permitted operations, for example *Key Vault Secrets User* = "read secret values".
- **Scope**: where it applies: management group, subscription, resource group or a single resource. Assignments **inherit downwards**: a role on a resource group applies to every resource in it.
- **Assignment**: the binding of the three.

```powershell
# Who has what on the Key Vault?
$kvId = az keyvault show -g rg-codeguardian-dev -n kv-codeguard4821 --query id -o tsv
az role assignment list --scope $kvId --query "[].{who:principalName, type:principalType, role:roleDefinitionName}" -o table
```

---

## 3. Level 2 · Working knowledge (intermediate)

### 3.1 Inside a role definition: actions vs dataActions

```powershell
az role definition list --name "Key Vault Secrets User" --query "[0].permissions[0]" -o json
```

Output (abridged):

```json
{
  "actions": [],
  "dataActions": [
    "Microsoft.KeyVault/vaults/secrets/getSecret/action",
    "Microsoft.KeyVault/vaults/secrets/readMetadata/action"
  ],
  "notActions": [],
  "notDataActions": []
}
```

- **`actions`**: control-plane operations through ARM (`Microsoft.KeyVault/vaults/write` = create or update the vault).
- **`dataActions`**: data-plane operations on the resource's own endpoint (`getSecret` = read a secret's value).
- `notActions` / `notDataActions`: exclusions.

Now compare *Owner*:

```powershell
az role definition list --name "Owner" --query "[0].permissions[0]" -o json
```

`"actions": ["*"]` and **no `dataActions`**. So an Owner can delete the vault but **cannot read a secret in it**, and Owner of the Azure OpenAI resource cannot call the model. This is the control-plane / data-plane split from Skill 1, and the reason `provision.sh` grants *you* data roles even though you are Owner.

| Plane | Endpoint | Example operations | Example roles |
|---|---|---|---|
| Control | `management.azure.com` | create vault, add deployment, set network rules, list keys | Owner, Contributor, Reader, *Search Service Contributor* |
| Data | resource endpoint | read secret, call chat, query index, write document, upload blob | *Key Vault Secrets User*, *Cognitive Services OpenAI User*, *Search Index Data Contributor*, *Storage Blob Data Contributor* |

A subtle trap: some control-plane permissions **reveal data-plane keys**. `Microsoft.CognitiveServices/accounts/listKeys/action` (in Contributor) returns the Azure OpenAI API key, and holding the key gives full data access. That is why "disable local (key) auth" is part of hardening (Level 3).

### 3.2 Creating and auditing assignments

```powershell
$mi = az identity show -g rg-codeguardian-dev -n id-codeguard --query principalId -o tsv
$aoaiId = az cognitiveservices account show -g rg-codeguardian-dev -n aoai-codeguard4821 --query id -o tsv

az role assignment create `
  --assignee-object-id $mi --assignee-principal-type ServicePrincipal `
  --role "Cognitive Services OpenAI User" --scope $aoaiId

# Everything the identity can do, anywhere in the subscription
az role assignment list --assignee $mi --all --query "[].{role:roleDefinitionName, scope:scope}" -o table
```

Use `--assignee-object-id` with `--assignee-principal-type` for new identities, which avoids a directory lookup that fails before replication (Skill 1, interview Q3). `--all` lists assignments at every scope, not just the subscription.

**Scope choice is a security decision.** `provision.sh` assigns at the **individual resource** scope (`$AOAI_SCOPE`, `$KV_SCOPE`, ...), not the resource group. If someone later adds a second Key Vault to the group, the identity gets nothing in it automatically. That's least privilege.

**Propagation.** New assignments usually take effect within a few minutes (occasionally up to about ten). Tokens issued before the assignment don't carry it in some services' caches, so a fresh process sometimes helps. `provision.sh` ends with a warning about this.

**To create role assignments** you need `Microsoft.Authorization/roleAssignments/write`, held by Owner, User Access Administrator and Role Based Access Control Administrator. Contributor does not have it.

### 3.3 Cosmos DB: a separate data-plane RBAC system

Cosmos DB for NoSQL has its **own** data-plane role system, separate from Azure RBAC. You cannot assign its data roles with `az role assignment create`, and they don't appear in the portal's *Access control (IAM)* blade.

```powershell
# built-in Cosmos data-plane role definitions
az cosmosdb sql role definition list -g rg-codeguardian-dev -a cosmos-codeguard4821 `
  --query "[].{name:roleName, id:name}" -o table
```

| Role | Definition ID (the GUID suffix) | Grants |
|---|---|---|
| Cosmos DB Built-in Data Reader | `00000000-0000-0000-0000-000000000001` | read items, run queries, read change feed |
| Cosmos DB Built-in Data Contributor | `00000000-0000-0000-0000-000000000002` | read **and** write items |

```powershell
az cosmosdb sql role assignment create -g rg-codeguardian-dev -a cosmos-codeguard4821 `
  --scope "/" --principal-id $mi --role-definition-id 00000000-0000-0000-0000-000000000002

az cosmosdb sql role assignment list -g rg-codeguardian-dev -a cosmos-codeguard4821 -o table
```

`--scope` here is **relative to the account**: `/` is the whole account, `/dbs/codeguardian` one database, `/dbs/codeguardian/colls/feedback` one container. (Remember Skill 1's Git Bash trap: run with `MSYS_NO_PATHCONV=1`, otherwise `/` becomes `C:/Program Files/Git/`.)

Two more Cosmos facts that confuse people:

- Cosmos **data-plane RBAC does not cover management operations** like creating databases and containers through the SDK. With Entra ID auth, create databases and containers through the control plane (`az cosmosdb sql container create`, as `provision.sh` does, or Bicep). Calling `create_container_if_not_exists` from Python with an Entra identity typically fails with 403.
- The portal's **Data Explorer** uses your identity too. If you can't see items there, you probably lack the data role (or the portal is using keys, depending on settings).

### 3.4 AI Search: RBAC must be switched on

Azure AI Search supports API keys and Entra ID. RBAC on the data plane is only honoured when the service's authentication options allow it. `provision.sh` sets `--auth-options aadOrApiKey`. The relevant roles:

| Role | Plane | Grants |
|---|---|---|
| Search Service Contributor | control + index *management* | create/update/delete indexes, indexers, data sources; manage the service |
| Search Index Data Contributor | data | upload, merge, delete documents; query |
| Search Index Data Reader | data | query only |

Phase 4's `rag/ingest.py` *creates the index* (needs Search Service Contributor) and *uploads documents* (needs Data Contributor). The runtime agents only *query* the knowledge index (Data Reader would suffice), but the semantic-memory index from section 4.5 of the design is written at runtime. Section 4.2 below discusses tightening this.

### 3.5 `DefaultAzureCredential`: how it picks an identity

`DefaultAzureCredential` is a **chain** of credential types tried in order. The first one that can produce a token wins. In `azure-identity` 1.2x for Python the order is:

```
1. EnvironmentCredential          AZURE_TENANT_ID + AZURE_CLIENT_ID + AZURE_CLIENT_SECRET (or certificate) set?
2. WorkloadIdentityCredential     Kubernetes workload identity env vars set?
3. ManagedIdentityCredential      Running on Azure compute with an identity endpoint?
4. SharedTokenCacheCredential     (Windows) cached Microsoft app sign-in
5. VisualStudioCodeCredential     signed in via VS Code Azure Resources extension
6. AzureCliCredential             `az login` session          ← your laptop, normally
7. AzurePowerShellCredential      `Connect-AzAccount` session
8. AzureDeveloperCliCredential    `azd auth login` session
9. Broker (WAM)                   Windows broker, if azure-identity-broker is installed
(InteractiveBrowserCredential is excluded by default)
```

> Version note: the order and membership of this chain have changed across `azure-identity` releases. Print the docstring of your installed version to see the authoritative list: `python -c "from azure.identity import DefaultAzureCredential as D; print(D.__doc__)"`.

What this means for CodeGuardian:

- **On your laptop**: steps 1–5 normally find nothing, so step 6 uses your `az login`. Your user has the data roles from `provision.sh`, so the code works with **no keys**.
- **In Container Apps**: step 3 finds the managed identity. With a **user-assigned** identity you must say *which* one by setting the environment variable `AZURE_CLIENT_ID=<clientId of id-codeguard>` on the app (or passing `managed_identity_client_id=`). Without it, token requests may fail or use the wrong identity.
- **The same code** works in both places. That is the point of the chain, and why [`common/azure_clients.py`](../../common/azure_clients.py) has one `get_credential()`:

  ```python
  @lru_cache
  def get_credential():
      from azure.identity import DefaultAzureCredential

      return DefaultAzureCredential()
  ```

  `@lru_cache` makes it a process-wide singleton, so the token cache is shared and you don't re-probe the chain for every client.

**When it picks the wrong identity.** The classic surprise: an old `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` / `AZURE_TENANT_ID` left in your Windows environment from another project. Step 1 wins, and you are suddenly a service principal without CodeGuardian's roles, getting 403s. Check:

```powershell
Get-ChildItem Env: | Where-Object Name -like "AZURE_*"
```

**Debugging the chain.** Turn on `azure.identity` logging to see each credential being tried:

```python
import logging, sys
from azure.identity import DefaultAzureCredential

logging.basicConfig(stream=sys.stdout, level=logging.INFO)
logging.getLogger("azure.identity").setLevel(logging.DEBUG)

cred = DefaultAzureCredential()
tok = cred.get_token("https://vault.azure.net/.default")
print("got token, expires at", tok.expires_on)
```

You'll see lines such as `EnvironmentCredential.get_token failed: ...unavailable` followed by `DefaultAzureCredential acquired a token from AzureCliCredential`. When *nothing* works you get `ClientAuthenticationError` / `CredentialUnavailableError` listing every attempt. Read the whole message: each credential explains why it was skipped.

**Narrowing the chain.** In production, probing developer credentials is pointless and slow. Options:

```python
# exclude what you never want
DefaultAzureCredential(exclude_shared_token_cache_credential=True, exclude_visual_studio_code_credential=True)

# or be explicit in Azure
from azure.identity import ManagedIdentityCredential

cred = ManagedIdentityCredential(client_id="<clientId>")
```

Recent versions also honour an `AZURE_TOKEN_CREDENTIALS` environment variable (for example `dev` or `prod`, or a single credential name) to restrict the chain without code changes. Check that your installed version supports it before relying on it.

### 3.6 Key Vault fundamentals

Key Vault stores three kinds of objects: **secrets** (any string up to 25 KB: passwords, connection strings, a PEM file), **keys** (cryptographic keys that never leave the vault; you ask the vault to sign or encrypt) and **certificates**. CodeGuardian uses secrets only.

**Permission model.** A vault uses either legacy **access policies** (a per-vault list) or **Azure RBAC**. `provision.sh` creates it with `--enable-rbac-authorization true`, so the same `az role assignment` tooling, auditing and inheritance apply everywhere. Use RBAC for new vaults.

| Role | Can |
|---|---|
| Key Vault Secrets User | Read secret values (`getSecret`) |
| Key Vault Secrets Officer | Create, update, delete, read secrets |
| Key Vault Reader | Read metadata only (not values) |
| Key Vault Administrator | Everything on the data plane |

**Secrets have versions.** Setting a secret that exists creates a new version. Reading without a version returns the latest.

```powershell
$KV = "kv-codeguard4821"
# Generate a webhook secret without putting it in shell history or on screen
$secret = python -c "import secrets; print(secrets.token_hex(32))"
az keyvault secret set --vault-name $KV -n webhook-secret --value $secret -o none
Remove-Variable secret

# Store a PEM file directly from disk (no copy-paste)
az keyvault secret set --vault-name $KV -n github-private-key --file "C:\Users\<you>\secrets\codeguardian-app.private-key.pem" -o none

# Metadata, not values
az keyvault secret list --vault-name $KV --query "[].{name:name, enabled:attributes.enabled, updated:attributes.updated}" -o table
az keyvault secret list-versions --vault-name $KV -n webhook-secret -o table
```

Note the naming: Key Vault secret names allow only letters, digits and hyphens, so `WEBHOOK_SECRET` (the env var) is stored as `webhook-secret` (the secret). These exact names match the `azure-deploy` skill (`webhook-secret`, `github-private-key`).

Reading from Python:

```python
from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient

client = SecretClient(
    vault_url="https://kv-codeguard4821.vault.azure.net/", credential=DefaultAzureCredential()
)
s = client.get_secret("webhook-secret")
print(s.name, s.properties.version, s.properties.updated_on)  # never print s.value
```

**Soft delete and purge protection.** Deleted secrets (and vaults) are retained for 7–90 days (90 by default) and can be recovered (`az keyvault secret recover`). **Purge protection**, once enabled, prevents permanent deletion before the retention period ends, even by an admin. Turn it on for production vaults. Leave it off in a throwaway dev vault if you want to reuse names quickly (Skill 1, section 4.3).

### 3.7 Getting Key Vault secrets into Container Apps

How do the webhook secret and the GitHub key reach the orchestrator at runtime without appearing in configuration? Container Apps has **Key Vault references** (you will do this in Phase 12):

```bash
# 1. Declare app secrets that point at Key Vault, fetched by the managed identity
az containerapp secret set -g "$RG" -n orchestrator --secrets \
  "webhook-secret=keyvaultref:https://$KV.vault.azure.net/secrets/webhook-secret,identityref:$IDENTITY_ID" \
  "github-private-key=keyvaultref:https://$KV.vault.azure.net/secrets/github-private-key,identityref:$IDENTITY_ID"

# 2. Expose them as environment variables by reference
az containerapp update -g "$RG" -n orchestrator \
  --set-env-vars WEBHOOK_SECRET=secretref:webhook-secret GITHUB_PRIVATE_KEY=secretref:github-private-key
```

- `keyvaultref:<secret URI>` says where the value lives. Omit the version to follow the latest. Container Apps refreshes Key Vault references periodically (check the docs for the current interval). Restart the revision to pick up a rotated value immediately.
- `identityref:<identity resource id>` says which managed identity fetches it. That identity needs **Key Vault Secrets User**, granted in Phase 1.
- `secretref:<name>` injects the value as an env var at container start. [`common/config.py`](../../common/config.py) reads `WEBHOOK_SECRET` into a `SecretStr`, so it isn't printed by accident.
- The `azure-deploy` skill is explicit: *"Never pass a literal secret in `--env-vars`."* A literal ends up in the app's configuration, visible to anyone with read access to the app and in deployment logs.

(App Service and Functions use a different syntax, `@Microsoft.KeyVault(SecretUri=...)`. Don't mix them up when reading docs.)

### 3.8 Local development: keys as an optional shortcut

Locally, CodeGuardian's rule (from [`common/azure_clients.py`](../../common/azure_clients.py)'s docstring) is: *if a key or connection string is set in config, use it; otherwise use Entra ID through `DefaultAzureCredential`.* The optional fields in `common/config.py` (`AOAI_API_KEY`, `SEARCH_API_KEY`, `COSMOS_KEY`, `STORAGE_CONNECTION_STRING`, `GITHUB_TOKEN`, `WEBHOOK_SECRET`, `GITHUB_PRIVATE_KEY_PATH`, `APPLICATIONINSIGHTS_CONNECTION_STRING`) are all typed `SecretStr | None` or plain strings and default to empty. **Blank means Entra ID.** Prefer blank. If you do use a key, it lives only in your gitignored `.env`, and the `gitleaks` pre-commit hook in [`.pre-commit-config.yaml`](../../.pre-commit-config.yaml) is your safety net against committing one.

The GitHub secrets are different: GitHub doesn't accept Entra tokens, so `WEBHOOK_SECRET` and the App private key exist in every environment. Locally they come from `.env` and a `.pem` file *outside* the repository (`GITHUB_PRIVATE_KEY_PATH`). In Azure they come from Key Vault via `secretref:`. `github_private_key()` in `common/azure_clients.py` implements exactly that precedence.

---

## 4. Level 3 · Production depth (advanced)

### 4.1 The secretless architecture, as a threat model

Ask "what could leak, and what would it give an attacker?":

| Credential | Where it lives in CodeGuardian | If leaked |
|---|---|---|
| Managed identity token | Process memory only, about 1 hour lifetime | Short-lived; only from inside the app |
| Your `az login` tokens | `~/.azure` on your laptop | Your rights until refresh tokens are revoked; protect the laptop |
| Azure OpenAI / Search / Cosmos keys | Nowhere (blank in `.env`; ideally disabled) | Nothing, if local auth is disabled |
| Webhook secret | Key Vault → `secretref:` env var | Attacker can forge webhooks (triggers scans; cannot approve PRs, because the gate is policy-based and GitHub writes use the App) |
| GitHub App private key | Key Vault → `secretref:` | Attacker can act as the App on installed repos: **highest-value secret**; scope App permissions tightly (Phase 10) |
| ACR admin password | Disabled (`--admin-enabled false`) | n/a |

Principles that make this work:

1. **Prefer identities to secrets.** Every Azure-to-Azure call uses managed identity.
2. **Secrets that must exist live in one place** (Key Vault), fetched at runtime by identity, never baked into images or committed.
3. **Short lifetimes.** Tokens expire in about an hour; rotate the remaining secrets on a schedule.
4. **Mask everywhere.** `mask_secrets()` in [`common/logging.py`](../../common/logging.py) scrubs logs; reports mask Gitleaks matches.
5. **Detect leaks.** gitleaks in pre-commit and CI; Key Vault diagnostic logs.

### 4.2 Least privilege, reviewed honestly

`provision.sh` is pragmatic. A design review of its role list would note:

- **One identity for all services.** The webhook-facing orchestrator, which parses internet input, has the same rights as the report agent. A compromise of any service grants everything. **Production**: one user-assigned identity per service (or per trust tier), each with only the roles it needs. For example, only the orchestrator and report agent get Blob write; only the orchestrator reads the GitHub secrets from Key Vault; only `github-mcp` needs the GitHub App key.
- **Search Service Contributor on the runtime identity.** That lets a running agent delete or redefine indexes. Index creation is a deployment-time task. **Production**: grant Search Service Contributor to the ingestion pipeline identity (or you), and only *Index Data Reader* (knowledge index) plus *Data Contributor* (memory index, if used) to runtime.
- **Scope narrowing.** Cosmos Data Contributor at `/` covers every container. You could scope `feedback` writes to the service with the feedback API (`/dbs/codeguardian/colls/feedback`).
- **Humans.** In dev you hold the same data roles as the identity, which is convenient. In production, no standing human data access; use **Privileged Identity Management (PIM)** for just-in-time, time-bound elevation with approval and audit.
- **Read vs write split for Key Vault** is already right: you are Secrets *Officer*, the identity only Secrets *User*.

Azure RBAC also supports **conditions** (attribute-based access control on some data actions, for example limiting blob access by container name or tags) and **deny assignments** (mostly created by platform features). Know they exist. You won't need them in this project.

### 4.3 Disable local (key) authentication

Once everything works with Entra ID, turn keys off so a leaked key is worthless:

```powershell
$RG = "rg-codeguardian-dev"
# Azure OpenAI (generic property update works across CLI versions)
az resource update --ids (az cognitiveservices account show -g $RG -n aoai-codeguard4821 --query id -o tsv) --set properties.disableLocalAuth=true -o none
# Cosmos DB
az resource update --ids (az cosmosdb show -g $RG -n cosmos-codeguard4821 --query id -o tsv) --set properties.disableLocalAuth=true -o none
# Storage: block Shared Key (account keys and SAS signed with them)
az storage account update -g $RG -n stcodeguard4821 --allow-shared-key-access false -o none
# AI Search: Entra-only (check `az search service update -h` for your CLI version's flag)
az search service update -g $RG -n srch-codeguard4821 --disable-local-auth true -o none
```

Consequences to know before you do this: any `.env` key fallback stops working (that's the goal); some portal experiences that rely on keys need your identity to hold data roles; `az storage ... --auth-mode key` commands fail. Do it after Phase 12 is green, and enforce it with Azure Policy in a real organisation.

### 4.4 Failure modes and how to diagnose them

| Symptom | Likely cause | How to confirm |
|---|---|---|
| 403 immediately after `provision.sh` | Propagation | Retry after 5–10 min in a new process |
| 403 forever for you, works for MI | Your assignment failed (swallowed by `\|\| true`, or Git Bash mangled the scope) | `az role assignment list --assignee <you> --all -o table` |
| 403 in Container Apps, works locally | `AZURE_CLIENT_ID` not set; identity not attached; MI lacks the role | `az containerapp show ... --query identity`; check env vars; list MI assignments |
| 401 from Search with a token | Search still in `apiKeyOnly` mode | `az search service show ... --query authOptions` |
| 401 from Cosmos | Wrong audience (unlikely with the SDK) or wrong tenant | Decode token; check `tid` |
| 403 from Cosmos with Owner | Owner/Contributor are not Cosmos data roles | `az cosmosdb sql role assignment list ...` |
| 403 creating a Cosmos container from Python | Data-plane RBAC doesn't cover management operations | Create containers via CLI/Bicep |
| `CredentialUnavailableError` locally | Not logged in; CLI not on PATH for the process (e.g. a service account) | `az account show`; enable identity logging |
| Works, but as the wrong principal | Stale `AZURE_*` env vars | `Get-ChildItem Env:AZURE_*`; check `oid` in a decoded token |
| Image pull fails in ACA | No AcrPull, or `--registry-identity` missing | `az role assignment list --assignee <mi> --scope <acr-id>` |
| `secretref` env var empty / app fails to start | Identity lacks Secrets User, wrong secret URI, or `identityref` missing | `az containerapp show ... --query properties.configuration.secrets`; app system logs |

### 4.5 Auditing and observability

- **Activity Log** (subscription level) records control-plane writes, including role assignments. Answer "who granted this?" with `az monitor activity-log list --offset 7d --query "[?contains(operationName.value,'roleAssignments')]" -o table`.
- **Key Vault diagnostic settings** → Log Analytics (`law-codeguardian`): every `SecretGet` with caller identity and IP. Send them there in Phase 13 and alert on reads by unexpected principals.
- **Entra sign-in logs** include managed identity and service principal sign-ins (requires appropriate Entra licensing for some views).
- Never log tokens, secret values, or full request headers.

### 4.6 Testing identity-dependent code

- **Unit tests must not need Azure.** Inject a fake credential:

  ```python
  from azure.core.credentials import AccessToken
  import time


  class FakeCredential:
      def get_token(self, *scopes, **kwargs):
          return AccessToken("fake-token", int(time.time()) + 3600)
  ```

  Or patch `common.azure_clients.get_credential` with `unittest.mock.patch`. Remember to `get_credential.cache_clear()` between tests because of `lru_cache`.
- **Test fail-closed paths.** If Key Vault is unreachable at startup, the orchestrator must refuse to process webhooks (it cannot verify signatures), not fall back to "no secret configured → skip verification". Write that test in Phase 10.
- **An integration smoke test** (like `infra/smoke_test.py`) run after every deployment proves the identity has the roles it needs.

### 4.7 CI/CD identities

When you automate deployment (a GitHub Actions workflow running `az acr build` and `az containerapp update`), don't create a service principal with a client secret stored in GitHub. Use **workload identity federation** (OpenID Connect): Entra trusts tokens GitHub issues for a specific repository, branch or environment, and no secret exists at all. This extends the secretless principle to the pipeline. It's optional for this capstone but expected in production.

---

## 5. Level 4 · Applying it in CodeGuardian

### 5.1 The Phase 1 role list, and why each role is needed

From PLAN.md Phase 1 and `provision.sh`:

| Role | Scope | Granted to | Why CodeGuardian needs it | Used from phase |
|---|---|---|---|---|
| **Cognitive Services OpenAI User** | Azure OpenAI account | MI + you | Call the `chat` and `embed` deployments (data plane) without keys | 1 (smoke test), 4, 5, 6 |
| **Search Index Data Contributor** | AI Search service | MI + you | Upload knowledge chunks (ingest) and query them (retrieve); write the semantic-memory index | 4, 5, 6, 7 |
| **Search Service Contributor** | AI Search service | MI + you | Create/update the `security-knowledge` index definition with Entra auth (not in PLAN.md's list; added by the script; see 4.2 for tightening) | 4 |
| **Cosmos DB Built-in Data Contributor** (Cosmos RBAC, `...0002`) | Cosmos account `/` | MI + you | Read/write `findings`, `feedback`, `runs`; LangGraph checkpoints | 7, 8, 10 (override audit) |
| **Storage Blob Data Contributor** | Storage account | MI + you | Upload HTML/PDF/JSON reports to `reports`; read them back for links | 6, 8 |
| **Key Vault Secrets User** | Key Vault | MI + you | Read `webhook-secret` and `github-private-key` at runtime (via `secretref:`) | 10, 12 |
| **Key Vault Secrets Officer** | Key Vault | you only | Write and rotate those secrets | 10 |
| **AcrPull** | Container registry | MI only | Container Apps pull service images using the identity (`--registry-identity`) | 12 |

Two things are deliberately **absent**: no Owner/Contributor for the identity (it never manages resources), and no AcrPush for the identity (images are built by `az acr build` under *your* control-plane rights, or a CI identity later).

### 5.2 Verify the Phase 1 identity setup

Run these after `provision.sh` (Git Bash, with `MSYS_NO_PATHCONV=1`; or translate to PowerShell):

```bash
source infra/.deploy.env
MI_PRINCIPAL=$(az identity show -g "$RG" -n id-codeguard --query principalId -o tsv)
MI_CLIENT=$(az identity show -g "$RG" -n id-codeguard --query clientId -o tsv)
ME=$(az ad signed-in-user show --query id -o tsv)
COSMOS=$(echo "$COSMOS_ENDPOINT" | sed -E 's#https://([^.]+)\..*#\1#')

echo "--- managed identity (Azure RBAC)"
az role assignment list --assignee "$MI_PRINCIPAL" --all --query "sort_by([], &roleDefinitionName)[].{role:roleDefinitionName, scope:scope}" -o table
echo "--- you (Azure RBAC)"
az role assignment list --assignee "$ME" --all --query "[?contains(scope,'$RG')].{role:roleDefinitionName, scope:scope}" -o table
echo "--- Cosmos data-plane"
az cosmosdb sql role assignment list -g "$RG" -a "$COSMOS" --query "[].{principal:principalId, role:roleDefinitionId, scope:scope}" -o table
echo "--- Key Vault mode"
az keyvault show -g "$RG" -n "$(echo "$KEYVAULT_URL" | sed -E 's#https://([^.]+)\..*#\1#')" --query properties.enableRbacAuthorization
echo "MI clientId for Phase 12 (AZURE_CLIENT_ID): $MI_CLIENT"
```

**You're done when** the identity shows six Azure RBAC roles (OpenAI User, Search Index Data Contributor, Search Service Contributor, Blob Data Contributor, KV Secrets User, AcrPull), you show five (the same minus AcrPull, plus Secrets Officer), there are two Cosmos assignments with role ID ending `...0002` and scope `/`, and the vault prints `true`.

If any are missing, rerun `provision.sh` (it's idempotent) with `MSYS_NO_PATHCONV=1`, or run the individual `az role assignment create` without `2>/dev/null || true` to see the real error.

### 5.3 Prove the checkpoint "through the MI"

The Phase 1 checkpoint asks for a test call "through the MI or a Key Vault secret". `infra/smoke_test.py` proves it with *your* identity via `AzureCliCredential`. To exercise the **managed identity** itself you need compute it is attached to. A quick, cheap way is a throwaway Container Apps job or app in Phase 12. For Phase 1, proving your user path plus verifying the MI's assignments (5.2) is sufficient. A preview of the Phase 12 environment variables that make the same code run as the MI:

```bash
az containerapp create -g "$RG" -n orchestrator --environment "$CAE" \
  --image "$ACR.azurecr.io/orchestrator:$TAG" \
  --user-assigned "$IDENTITY_ID" --registry-identity "$IDENTITY_ID" --registry-server "$ACR.azurecr.io" \
  --env-vars AZURE_CLIENT_ID="$MI_CLIENT" AOAI_ENDPOINT="$AOAI_ENDPOINT" CHAT_DEPLOYMENT=chat ...
```

(You will build this in Phase 12. Check flag names against `az containerapp create -h` for your CLI version.)

### 5.4 Store the GitHub secrets (Phase 10 preview, you will do this then)

```powershell
$KV = "kv-codeguard4821"
$hex = python -c "import secrets; print(secrets.token_hex(32))"
az keyvault secret set --vault-name $KV -n webhook-secret --value $hex -o none
# paste the same $hex into the GitHub App's webhook secret field, then:
Remove-Variable hex
az keyvault secret set --vault-name $KV -n github-private-key --file "C:\Users\<you>\secrets\codeguardian-app.private-key.pem" -o none
```

Locally you keep using `.env` (`WEBHOOK_SECRET=...`, `GITHUB_PRIVATE_KEY_PATH=...`). In Azure, `secretref:` delivers them (section 3.7). Same code, different source, no secret in Git.

### 5.5 A helper to read secrets with identity (you will build this if needed)

Container Apps' `secretref:` covers runtime. For scripts (for example a rotation script or the evaluation harness) you may want a tiny helper. A sketch consistent with `common/azure_clients.py`:

```python
# common/azure_clients.py (addition, only if you need it)
def keyvault_secret(name: str, s: Settings | None = None) -> str:
    """Read a secret value from Key Vault using the shared credential. Never log the value."""
    from azure.keyvault.secrets import SecretClient

    s = s or get_settings()
    client = SecretClient(vault_url=_require(s.keyvault_url, "KEYVAULT_URL"), credential=get_credential())
    return client.get_secret(name).value or ""
```

And its fail-closed use at startup in the orchestrator (Phase 10):

```python
secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else ""
if not secret:
    raise RuntimeError("WEBHOOK_SECRET is not configured; refusing to accept webhooks (fail closed).")
```

### 5.6 Rotation runbook (Phase 13 hardening)

1. Generate a new webhook secret; `az keyvault secret set` (creates a new version).
2. Update the GitHub App's webhook secret to the same value.
3. Restart the orchestrator's active revision (`az containerapp revision restart ...`) so `secretref:` picks up the latest version.
4. Send a test delivery from GitHub's App settings; expect 2xx.
5. Disable the previous secret version: `az keyvault secret set-attributes --vault-name $KV -n webhook-secret --version <old> --enabled false`.

There is a brief window in steps 2–3 where deliveries signed with the new secret hit an orchestrator holding the old one. GitHub redelivery covers it. A zero-downtime variant accepts either of two secrets during rotation.

---

## 6. Hands-on exercises

### Exercise 1 (warm-up): Read your own token
**Goal:** get access tokens for `https://vault.azure.net` and `https://management.azure.com`, decode the payloads, and compare `aud`, `oid` and `exp`.
**You're done when** you can say which fields differ, which are the same, and why.

<details><summary>Solution sketch</summary>

Use the PowerShell + Python snippet from 2.3 twice with different `--resource`. `aud` differs, `oid` and `tid` are the same (same identity), `exp` is roughly an hour after issue.
</details>

### Exercise 2 (warm-up): Three IDs
**Goal:** print `principalId`, `clientId` and `id` of `id-codeguard`, and write next to each which command or setting uses it.
**You're done when** your answer matches the table in 2.5.

### Exercise 3: Owner can't read secrets
**Goal:** in a scratch resource group, create an RBAC-mode Key Vault. Without granting yourself any Key Vault data role, try `az keyvault secret set`. Observe the error. Then grant *Key Vault Secrets Officer* at the vault scope, wait, and retry.
**You're done when** you can explain the first failure in terms of `actions` vs `dataActions`.

<details><summary>Solution sketch</summary>

```powershell
az group create -n rg-learn-kv -l centralindia -o none
az keyvault create -g rg-learn-kv -n kv-learn<digits> --enable-rbac-authorization true -o none
az keyvault secret set --vault-name kv-learn<digits> -n test --value hello   # 403 Forbidden ... not authorized
$me = az ad signed-in-user show --query id -o tsv
$kv = az keyvault show -n kv-learn<digits> --query id -o tsv
az role assignment create --assignee-object-id $me --assignee-principal-type User --role "Key Vault Secrets Officer" --scope $kv -o none
# wait a few minutes, retry: succeeds
az group delete -n rg-learn-kv --yes --no-wait
```
Owner has `actions: ["*"]` but no `dataActions`, and setting a secret is a data action.
</details>

### Exercise 4: Watch the credential chain
**Goal:** run the logging snippet from 3.5 three times: (a) normally, (b) after `az logout`, (c) logged in but with `$env:AZURE_CLIENT_ID="00000000-0000-0000-0000-000000000000"; $env:AZURE_TENANT_ID="<your tenant>"; $env:AZURE_CLIENT_SECRET="not-a-real-secret"` set in that shell.
**You're done when** you can explain each outcome from the log lines, and you've removed the fake env vars (`Remove-Item Env:AZURE_CLIENT_SECRET` and the others).

<details><summary>What you should observe</summary>

(a) AzureCliCredential succeeds. (b) Every credential is unavailable, and you get an aggregated error. (c) EnvironmentCredential is selected first because the variables are present, then fails authentication with Entra. That shows how stale env vars hijack the chain.
</details>

### Exercise 5: Cosmos data-plane RBAC
**Goal:** write a Python script that upserts `{"id": "test-1", "repo": "demo/repo", "kind": "ping"}` into the `runs` container using `common.azure_clients.cosmos_client()` with **no** `COSMOS_KEY`, reads it back, and deletes it.
**You're done when** it works, and you can show (with `az cosmosdb sql role assignment list`) which assignment made it work.

<details><summary>Solution sketch</summary>

```python
from common.azure_clients import cosmos_client
from common.config import get_settings

s = get_settings()
c = cosmos_client(s).get_database_client(s.cosmos_db).get_container_client("runs")
c.upsert_item({"id": "test-1", "repo": "demo/repo", "kind": "ping"})
print(c.read_item("test-1", partition_key="demo/repo"))
c.delete_item("test-1", partition_key="demo/repo")
```
If you get 403 *Request blocked by Auth ... does not have required RBAC permissions*, your `...0002` assignment is missing (check the Git Bash `--scope "/"` trap).
</details>

### Exercise 6: Secret round-trip with masking
**Goal:** store a test secret `demo-secret` in your vault with the CLI, read it in Python through `DefaultAzureCredential`, log a message containing it through `common.logging.setup_logging()` + `logging.info(f"token={value}")`, and confirm the log output is masked. Then delete the secret.
**You're done when** the JSON log line shows `token=` followed by the first four characters and `****`.

### Exercise 7 (project-level): Identity audit report
**Goal:** write `scratch/identity_audit.sh` (outside the repo, or in a scratch branch) that prints a pass/fail line for each expected role from the table in 5.1, for both the MI and you, including the Cosmos data-plane role, and exits non-zero if anything is missing.
**You're done when** it passes on your environment and fails if you temporarily delete one assignment.

<details><summary>Solution sketch</summary>

```bash
#!/usr/bin/env bash
set -euo pipefail
export MSYS_NO_PATHCONV=1
source infra/.deploy.env
MI=$(az identity show -g "$RG" -n id-codeguard --query principalId -o tsv)
fail=0
check() { # principal role
  if az role assignment list --assignee "$1" --all --query "[?roleDefinitionName=='$2'] | length(@)" -o tsv | grep -qv '^0$'; then
    echo "PASS $2"; else echo "FAIL $2"; fail=1; fi
}
for r in "Cognitive Services OpenAI User" "Search Index Data Contributor" "Storage Blob Data Contributor" "Key Vault Secrets User" "AcrPull"; do
  check "$MI" "$r"
done
exit $fail
```
Extend it for your user and for the Cosmos assignment (`az cosmosdb sql role assignment list ... --query "[?principalId=='$MI'] | length(@)"`).
</details>

### Exercise 8 (project-level, stretch): Design per-service identities
**Goal:** write a one-page table (for your design note, Phase 14) mapping each CodeGuardian service (orchestrator, scanner, validator, report, report-validator, pr-gate, repo-mcp, analysis-mcp, github-mcp) to the minimal Azure roles and Key Vault secrets it needs, with scopes.
**You're done when** no service has a role it doesn't use, and the GitHub App private key is readable by exactly one service.

<details><summary>Solution sketch (one reasonable answer)</summary>

Orchestrator: OpenAI User (if it calls the LLM), Cosmos Data Contributor (`runs`, checkpoints), Blob Data Contributor, KV Secrets User for `webhook-secret` only (vault-per-secret or secret-scoped assignment), AcrPull. Scanner and validator: OpenAI User, Search Index Data Reader, Cosmos Data Reader (`feedback`, `findings`). Report agent: OpenAI User, Blob Data Contributor. pr-gate: none or Cosmos (override records). github-mcp: KV Secrets User on `github-private-key` only. repo-mcp and analysis-mcp: AcrPull only (no Azure data access). Ingestion job: Search Service Contributor + Index Data Contributor. Every app: AcrPull. Note that Key Vault RBAC can be scoped to an individual secret (`<vault-id>/secrets/<name>`).
</details>

---

## 7. Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| 403 although you're Owner | Owner has no `dataActions` | Assign the data-plane role (e.g. Key Vault Secrets User) |
| `az role assignment create` → `AuthorizationFailed` | You're Contributor | Need Owner, User Access Administrator or RBAC Administrator |
| `Principal ... does not exist in the directory` | New identity not replicated to Graph | Use `--assignee-object-id` + `--assignee-principal-type`; retry |
| Role assigned, still 403 | Propagation delay; wrong scope; wrong principal (`clientId` used instead of `principalId`) | Wait; list assignments; check which ID you passed |
| Cosmos 403 "does not have required RBAC permissions" | Cosmos data RBAC not assigned (IAM roles don't count) | `az cosmosdb sql role assignment create ... --role-definition-id ...0002` |
| Cosmos 403 on `create_container_if_not_exists` | Data-plane RBAC excludes management ops | Create containers with CLI/Bicep |
| Search 401/403 with token | Search not in `aadOrApiKey`/Entra mode; missing Index Data role | `az search service update --auth-options aadOrApiKey ...`; assign roles |
| `DefaultAzureCredential failed to retrieve a token` locally | Not logged in, wrong tenant | `az login --tenant <id>`; `az account show` |
| Works locally, 403 in ACA | `AZURE_CLIENT_ID` missing for user-assigned MI; identity not attached | Set the env var to the MI's `clientId`; `--user-assigned` |
| Suddenly authenticated as a different principal | Stale `AZURE_CLIENT_ID/SECRET/TENANT_ID` env vars | Remove them; restart the shell |
| `VaultAlreadyExists` after deleting the RG | Soft-deleted vault holds the name | `az keyvault purge` (if allowed) or a new suffix |
| `secretref` value not updated after rotation | Container Apps caches KV references | Restart the revision |
| Secret visible in `az containerapp show` output | A literal was passed in `--env-vars` | Use `keyvaultref:` + `secretref:`; rotate the exposed secret |
| Secret committed to Git | `.env` added or key pasted into code | Rotate it **first**, then remove from history; keep gitleaks pre-commit enabled |

---

## 8. Self-check quiz

1. What is the difference between a 401 and a 403?
2. What does the `aud` claim of a token mean, and what happens if it's wrong?
3. Name the four kinds of security principal.
4. Give two reasons CodeGuardian uses a user-assigned rather than system-assigned identity.
5. Which identifier of a managed identity do you use for (a) role assignments, (b) `AZURE_CLIENT_ID`, (c) `--registry-identity`?
6. What are the three parts of a role assignment?
7. Why can't an Owner read a Key Vault secret by default?
8. How is Cosmos DB data-plane RBAC different from Azure RBAC? Name the built-in role IDs.
9. In what order does `DefaultAzureCredential` try `ManagedIdentityCredential` and `AzureCliCredential`, and why does that order make sense?
10. What do `keyvaultref:`, `identityref:` and `secretref:` each do in Container Apps?
11. Why does `provision.sh` give *you* Key Vault Secrets Officer but the identity only Secrets User?
12. Which two CodeGuardian secrets can't be replaced by managed identity, and why?
13. What does disabling local auth on Azure OpenAI protect against?

<details><summary>Answers</summary>

1. 401: authentication failed (no, invalid or wrong-audience token). 403: authenticated but not authorised.
2. The service the token is intended for. A token with the wrong audience is rejected (401).
3. User, group, service principal, managed identity.
4. Roles can be granted before the apps exist (Phase 1 vs Phase 12); ACR pulls can use the identity at app creation; one identity is shared across many apps.
5. (a) `principalId`, (b) `clientId`, (c) the resource `id`.
6. Security principal, role definition, scope.
7. Owner's permissions are `actions` (control plane); reading a secret is a `dataAction`.
8. Cosmos has its own role definitions and assignments managed with `az cosmosdb sql role ...`, scoped relative to the account, not visible in IAM. Reader `...0001`, Contributor `...0002`.
9. Managed identity (step 3) before Azure CLI (step 6). In Azure the platform identity should win; on a laptop there is no MI, so it falls through to developer credentials.
10. `keyvaultref:` points an app secret at a Key Vault secret URI; `identityref:` names the managed identity used to fetch it; `secretref:` maps an app secret into an environment variable.
11. Separation of duties: humans write and rotate secrets, workloads only read them.
12. The GitHub webhook secret and the GitHub App private key, because GitHub doesn't accept Entra ID tokens.
13. A leaked API key: with local auth disabled, keys don't work at all, so only Entra-authenticated identities with RBAC roles can call the model.
</details>

---

## 9. Interview / design-review questions

**Q1. Explain what happens, end to end, when the scanner agent in Container Apps calls Azure OpenAI with `DefaultAzureCredential`.**
<details><summary>Model answer</summary>

The SDK's token provider asks `DefaultAzureCredential` for a token with scope `https://cognitiveservices.azure.com/.default`. The chain skips the environment and workload credentials, then `ManagedIdentityCredential` sees `IDENTITY_ENDPOINT`/`IDENTITY_HEADER` and calls the local identity endpoint with `AZURE_CLIENT_ID` to choose the user-assigned identity. The platform verifies the identity is attached to the app and returns a JWT (audience cognitiveservices, `oid` = the MI's principal ID) from Entra ID, which the credential caches until near expiry. The `openai` client sends it as a Bearer token to `https://<aoai>.openai.azure.com/openai/deployments/chat/...`. Azure OpenAI validates the signature, issuer, tenant and audience, then checks RBAC: does that `oid` hold a role with the `.../deployments/chat/completions/action` data action at this account's scope? *Cognitive Services OpenAI User* does, so the request runs. No secret was involved at any point.
</details>

**Q2. A teammate proposes giving the managed identity Contributor on the resource group "to stop the 403s". What do you say?**
<details><summary>Model answer</summary>

No, for two reasons. First, it won't fix the 403s: Contributor is a control-plane role with no `dataActions`, so it doesn't grant calling the model, reading secrets or writing Cosmos items. Second, it's a large privilege escalation: Contributor can list keys (so effectively full data access through keys), delete resources and change network rules. A compromised service that parses webhooks and untrusted code would then control the whole environment. The fix is to identify the exact data-plane role and scope missing (decode the error, list assignments) and grant only that.
</details>

**Q3. How would you rotate the GitHub webhook secret with no failed deliveries?**
<details><summary>Model answer</summary>

Support two valid secrets during rotation. Store `webhook-secret` (current) and `webhook-secret-next` in Key Vault and have the handler compute HMAC with each, accepting if either matches with `hmac.compare_digest`. Deploy that, set the new value as `next`, switch GitHub to the new value, verify deliveries, then promote `next` to current, remove the old one and restart. Throughout, verification still happens over the raw body before parsing, and a missing secret fails closed. Log which secret matched (not the value) to know when the old one is no longer in use.
</details>

**Q4. Why is Cosmos DB's data-plane RBAC separate, and what operational problems does that create?**
<details><summary>Model answer</summary>

Cosmos implemented fine-grained data-plane authorisation (down to database or container scope, with custom role definitions of data actions) in its own control system. Operationally: assignments are invisible in the IAM blade and in `az role assignment list`, so audits must query `az cosmosdb sql role assignment list` separately; Bicep and Terraform use different resource types (`sqlRoleAssignments`); the data RBAC doesn't cover management operations, so containers must be created through ARM; and teams often "fix" Cosmos 403s by enabling keys. Mitigations: include Cosmos in the identity audit script, manage assignments as code, and disable local auth once RBAC works.
</details>

**Q5. One shared managed identity or one per service, for the production version of CodeGuardian?**
<details><summary>Model answer</summary>

One per service, or at least one per trust tier. The orchestrator is internet-facing and handles webhooks; agents process untrusted repository content; `github-mcp` holds write power over repositories. With a shared identity, a compromise of the most exposed service grants the union of all permissions, including reading the GitHub App private key. Per-service identities let you grant only what each needs, scope Key Vault access to individual secrets, and see in logs exactly which service accessed what. Costs: more role assignments to manage (do it in Bicep) and slightly more complex deployment. The capstone uses one shared identity for simplicity, and the design note should say so and describe the production split.
</details>

**Q6. Locally, the project allows API keys in `.env`. Doesn't that violate the secretless principle?**
<details><summary>Model answer</summary>

It's a documented, bounded exception: keys are optional, blank by default (blank means Entra ID), only in a gitignored file, typed as `SecretStr` so they aren't printed, and guarded by gitleaks in pre-commit. Production never uses them (managed identity plus Key Vault), and the final hardening step disables local auth on the services, which makes any such key useless. The preferred local path is `az login`, which already works because `provision.sh` grants your user the same data roles. If an organisation can't accept even that, remove the key fields and enforce `disableLocalAuth` from day one.
</details>

---

## 10. Glossary

| Term | Meaning |
|---|---|
| **Microsoft Entra ID** | Microsoft's cloud identity service (formerly Azure AD). |
| **Tenant** | An organisation's Entra ID instance. |
| **Authentication / authorisation** | Proving identity / deciding permissions. |
| **Access token (JWT)** | Short-lived signed claims (`aud`, `oid`, `tid`, `exp`) presented as `Bearer`. |
| **Audience / scope** | The service a token is for; requested as `<resource>/.default`. |
| **Security principal** | User, group, service principal or managed identity. |
| **App registration** | Global definition of an application in Entra ID (client ID, credentials). |
| **Service principal** | An application's identity in a tenant; receives role assignments. |
| **Managed identity** | An Azure-managed service principal with no visible credentials. |
| **System-assigned / user-assigned** | MI tied to one resource's lifecycle / standalone MI attachable to many. |
| **principalId / clientId / resource id** | Object ID (RBAC) / application ID (selecting the identity in code) / ARM ID (attaching). |
| **Azure RBAC** | Authorisation via role assignments of role definitions at scopes. |
| **Role definition** | A set of `actions`/`dataActions` (and exclusions). |
| **Scope** | Management group, subscription, resource group or resource; inherited downwards. |
| **Control plane / data plane** | ARM management operations / operations on the resource's own endpoint. |
| **Cosmos DB data-plane RBAC** | Cosmos's separate role system for item-level operations. |
| **DefaultAzureCredential** | A chain of credentials that works locally and in Azure. |
| **Key Vault** | Managed store for secrets, keys and certificates. |
| **RBAC permission model** | Key Vault authorisation via Azure RBAC instead of access policies. |
| **Soft delete / purge protection** | Recoverable deletion / prevention of permanent deletion during retention. |
| **Key Vault reference (ACA)** | `keyvaultref:` + `identityref:` app secret, exposed via `secretref:`. |
| **Local auth** | Key-based authentication; disable it to force Entra ID. |
| **PIM** | Privileged Identity Management: just-in-time elevation. |
| **Workload identity federation** | Trusting external OIDC tokens (e.g. GitHub Actions) instead of secrets. |
| **Secretless** | Architecture principle: identities instead of secrets wherever possible. |

---

## 11. Further reading (official documentation)

- Microsoft Entra ID fundamentals: https://learn.microsoft.com/entra/fundamentals/whatis
- Application and service principal objects: https://learn.microsoft.com/entra/identity-platform/app-objects-and-service-principals
- Managed identities overview: https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/overview
- Azure RBAC overview: https://learn.microsoft.com/azure/role-based-access-control/overview
- Azure built-in roles: https://learn.microsoft.com/azure/role-based-access-control/built-in-roles
- Assign roles with Azure CLI: https://learn.microsoft.com/azure/role-based-access-control/role-assignments-cli
- Troubleshoot Azure RBAC: https://learn.microsoft.com/azure/role-based-access-control/troubleshooting
- Azure Identity client library for Python: https://learn.microsoft.com/python/api/overview/azure/identity-readme
- Credential chains in the Azure Identity library for Python: https://learn.microsoft.com/azure/developer/python/sdk/authentication/credential-chains
- Cosmos DB data-plane role-based access control: https://learn.microsoft.com/azure/cosmos-db/nosql/security/how-to-grant-data-plane-role-based-access
- AI Search: connect using roles: https://learn.microsoft.com/azure/search/search-security-rbac
- Key Vault overview: https://learn.microsoft.com/azure/key-vault/general/overview
- Key Vault RBAC guide: https://learn.microsoft.com/azure/key-vault/general/rbac-guide
- Key Vault secrets client library for Python: https://learn.microsoft.com/python/api/overview/azure/keyvault-secrets-readme
- Manage secrets in Azure Container Apps: https://learn.microsoft.com/azure/container-apps/manage-secrets
- Managed identities in Azure Container Apps: https://learn.microsoft.com/azure/container-apps/managed-identity
- Workload identity federation: https://learn.microsoft.com/entra/workload-id/workload-identity-federation

---

## 12. Next step

Continue with **[Phase 1 · Skill 4: Azure data and platform services](phase1_skill4_azure_data_and_platform_services.md)**, a tour of every other resource Phase 1 created (Log Analytics, Container Apps environment, ACR, AI Search, Cosmos DB, Storage), ending with a full "verify everything" checklist.
