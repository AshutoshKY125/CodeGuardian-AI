# Phase 9 · Skill 3: Service-to-Service Auth and Distributed Tracing

> **Where this skill is used in CodeGuardian**
> - **Phase 9** (this phase): `common/service_auth.py` (you will build it) validates inbound bearer tokens on every agent (`services/*_agent/main.py`) and attaches outbound tokens in the orchestrator's A2A client (`services/orchestrator/a2a_client.py`, `services/orchestrator/agents.py`). `common/tracing.py` (you will build it) adds OpenTelemetry to every FastAPI service and every httpx call. `common/logging.py` (exists) carries `scan_id` on every log line.
> - **Phase 10**: the override endpoint reuses the same JWT validation for human reviewers' Entra ID tokens.
> - **Phase 12**: managed identities, internal ingress and token audiences on Azure Container Apps.
> - **Phase 13**: traces flow into Application Insights, and dashboards are built on them. See [Phase 13 · Skill 1: Observability with OpenTelemetry](../phase13_observability_eval_security/phase13_skill1_observability_opentelemetry.md).
>
> **Prerequisites:** [Phase 9 · Skill 2: The A2A protocol](phase9_skill2_a2a_protocol.md), [Phase 9 · Skill 1: Docker and Compose](phase9_skill1_docker_and_compose.md), [Phase 1 · Skill 3: Identity, RBAC and Key Vault](../phase01_azure_foundation/phase1_skill3_identity_rbac_keyvault.md), [Phase 7 · Skill 3: FastAPI](../phase07_memory/phase7_skill3_fastapi.md).
>
> **Estimated study time:** 10–12 hours (4 h tokens and Entra ID, 3 h tracing, 3–5 h implementing and running the failure drill).
>
> **Learning objectives.** By the end you can:
> 1. Explain the OAuth 2.0 client-credentials flow and how managed identity removes the client secret.
> 2. Decode a JWT, explain its header, payload and signature, and name the claims that matter (`aud`, `iss`, `exp`, `nbf`, `roles`, `azp`/`appid`, `oid`, `tid`).
> 3. Validate Microsoft Entra ID tokens in FastAPI with JWKS, the right audience and issuer, and an allow-list of caller identities.
> 4. Implement a simpler signed internal token for local development and know its limits.
> 5. Explain why network restriction (internal ingress) and token validation are both needed.
> 6. Propagate `scan_id` and W3C trace context (`traceparent`) across services, and instrument FastAPI and httpx with OpenTelemetry.
> 7. Run and automate the failure-injection test: stop one agent and prove timeout → retry → fail closed.

---

## Why this skill exists

After Skill 2, the orchestrator calls five agents over A2A. Two problems remain.

**Problem 1: anyone who can reach an agent can use it.** The scanner agent spends Azure OpenAI tokens and reads repositories through `repo-mcp`. The pr-gate agent's `publish_result` skill posts reviews to GitHub. If any other process in the network can send it a task, an attacker who compromises one container (for example the analysis MCP server, which parses untrusted code) could ask the pr-gate agent to publish an approval. The project document requires: *authenticate agent-to-agent calls (for example Microsoft Entra ID tokens or signed internal tokens) and restrict ingress so that only the Orchestrator can call internal agents.*

**Problem 2: you cannot see a request across services.** A single PR scan now touches nine processes. When it takes four minutes, or fails, you need to answer: which hop was slow, which hop failed, and was the retry the one that succeeded? Logs from nine containers, interleaved, are not enough. The checkpoint requires that *the trace shows all hops with one correlation id*.

### Mental model: the office building

Think of CodeGuardian as an office building.

- **Network restriction** is the building's front door: only people inside the building can reach the offices (internal ingress). Necessary, but everyone inside can walk into any office.
- **Token authentication** is the badge reader on each office door: it checks who you are (signature, issuer), that the badge is for **this** office (audience), that it has not expired, and that your role allows entry (allowed callers).
- **Distributed tracing** is the visitor log that follows one visitor through every office with one visitor number: the `scan_id` and the trace id.

```
 GitHub / user                                  Container Apps environment (internal network)
      │ HTTPS                ┌────────────────────────────────────────────────────────────────┐
      ▼                      │                                                                │
 ┌──────────────┐ external   │   ┌───────────────┐  Bearer <token aud=scanner>             │
 │ orchestrator │ ingress ───┼──▶│ scanner-agent │  traceparent: 00-<trace>-<span>-01       │
 │  (MI: orch)  │            │   │ checks: sig,  │  X-Scan-Id: scan-42                       │
 └──────┬───────┘            │   │ iss, aud, exp,│                                           │
        │ get token for      │   │ caller == orch│                                           │
        │ api://scanner      │   └───────────────┘                                           │
        ▼                    │   ┌───────────────┐  a call from analysis-mcp has no valid    │
 Microsoft Entra ID          │   │ pr-gate-agent │  orchestrator token → 401                 │
 (issues signed JWT)         │   └───────────────┘                                           │
                             └────────────────────────────────────────────────────────────────┘
```

---

## Level 1 · Foundations (beginner)

### 1.1 Authentication versus authorisation

- **Authentication (authn):** who is calling? Proven by a credential: a password, a certificate, or a token signed by someone you trust.
- **Authorisation (authz):** is this caller allowed to do this? Decided by your code or policy: "only the orchestrator may call `scan_files`".

A valid token proves identity. It does **not** by itself mean "allowed". Many security incidents come from services that check "the token is valid" and forget "the token is for me and from someone I allow".

### 1.2 Tokens and bearer authentication

Service-to-service calls usually use **bearer tokens** in the `Authorization` HTTP header:

```
POST /a2a/jsonrpc HTTP/1.1
Host: scanner-agent:8000
Authorization: Bearer eyJhbGciOiJSUzI1NiIsImtpZCI6Ij...
```

"Bearer" means: whoever holds (bears) the token can use it, like cash. So tokens must be short-lived, sent only over trusted channels (HTTPS in Azure), never logged and scoped to one audience.

### 1.3 JWT: anatomy of a token

A **JSON Web Token** is three base64url-encoded parts separated by dots:

```
eyJhbGciOiJSUzI1NiIsImtpZCI6ImFiYzEyMyJ9 . eyJhdWQiOiJhcGk6Ly9zY2FubmVyIiwiaXNzIjoi... . Sx8n2mQ...
└──────────── header ─────────────────┘   └─────────────── payload (claims) ──────────┘   └ signature ┘
```

Decoded:

```json
// header
{"alg": "RS256", "kid": "abc123", "typ": "JWT"}

// payload (claims)
{
  "aud": "api://<scanner-app-client-id>",          // audience: who the token is FOR
  "iss": "https://login.microsoftonline.com/<tenant-id>/v2.0",  // issuer: who MINTED it
  "iat": 1765700000, "nbf": 1765700000, "exp": 1765703600,       // issued-at, not-before, expiry (Unix seconds)
  "azp": "<orchestrator-identity-client-id>",      // authorised party: the calling app (v2 tokens)
  "oid": "<object-id-of-the-caller>",              // object id of the caller's service principal
  "tid": "<tenant-id>",
  "roles": ["A2A.Invoke"],                          // app roles granted to the caller
  "sub": "<object-id-of-the-caller>"
}
```

- The **header** says how the token is signed (`alg`) and with which key (`kid`, key id).
- The **payload** holds **claims**. Anyone can read them: base64url is encoding, not encryption. Never put secrets in a JWT payload.
- The **signature** is computed over `header.payload` with the issuer's **private key** (RS256 = RSA with SHA-256). Anyone with the issuer's **public key** can verify that the token was minted by the issuer and not modified. Changing one character of the payload invalidates the signature.

Try it with PyJWT (`pip install pyjwt[crypto]`). First, a self-made token so you see each part:

```python
import time

import jwt  # PyJWT

secret = "lab-only-not-a-real-secret"  # placeholder for a lab
token = jwt.encode(
    {"aud": "scanner-agent", "iss": "lab", "exp": int(time.time()) + 300, "sub": "orchestrator"},
    secret,
    algorithm="HS256",
)
print(token)
print(jwt.get_unverified_header(token))  # {'alg': 'HS256', 'typ': 'JWT'}
print(jwt.decode(token, options={"verify_signature": False}))  # the claims, NOT verified (inspection only)
print(jwt.decode(token, secret, algorithms=["HS256"], audience="scanner-agent", issuer="lab"))  # verified
```

Expected output: the token string, the header, then the same claims twice. Now tamper with it:

```python
header, payload, sig = token.split(".")
forged = f"{header}.{payload[:-2]}AA.{sig}"
jwt.decode(forged, secret, algorithms=["HS256"], audience="scanner-agent", issuer="lab")
# raises jwt.exceptions.InvalidSignatureError (or DecodeError)
```

And with the wrong audience:

```python
jwt.decode(token, secret, algorithms=["HS256"], audience="pr-gate-agent", issuer="lab")
# raises jwt.exceptions.InvalidAudienceError
```

That is the whole idea: **verify the signature, then verify the claims.**

### 1.4 Symmetric versus asymmetric signing

| | HS256 (HMAC, symmetric) | RS256 / ES256 (asymmetric) |
|---|---|---|
| Keys | One shared secret signs **and** verifies | Private key signs; public key verifies |
| Who can mint tokens | Everyone who can verify | Only the private-key holder |
| Typical use | Simple internal tokens | Identity providers (Entra ID), anything with many verifiers |

The weakness of HS256 for CodeGuardian: if five agents verify with the shared secret, each of them can also **mint** tokens, so a compromised agent could impersonate the orchestrator. Entra ID uses RS256: Entra holds the private key, and your services only ever see public keys.

### 1.5 OAuth 2.0 client credentials

**OAuth 2.0** is the standard for getting access tokens. For service-to-service calls (no human present) the **client credentials grant** is used:

```
orchestrator                          Microsoft Entra ID                         scanner-agent
     │ POST /<tenant>/oauth2/v2.0/token        │                                         │
     │   grant_type=client_credentials         │                                         │
     │   client_id=<orchestrator app id>       │                                         │
     │   client_secret=<secret>  (or cert)     │                                         │
     │   scope=api://<scanner>/.default        │                                         │
     │────────────────────────────────────────▶│                                         │
     │◀──────── {"access_token": "eyJ...",      │                                         │
     │           "expires_in": 3599}            │                                         │
     │ POST /a2a/jsonrpc  Authorization: Bearer eyJ...                                    │
     │──────────────────────────────────────────────────────────────────────────────────▶│
     │                                         │      verify with Entra's public keys     │
```

The `scope` value `api://<scanner>/.default` means "a token for the scanner API, with whatever application permissions (app roles) have been granted to me". The resulting token's `aud` is the scanner, so it cannot be replayed against the pr-gate agent.

The weak point is the **client secret**: a long-lived password that must be stored, rotated and protected.

### 1.6 Managed identity: client credentials without a secret

A **managed identity** is an Entra ID identity that Azure attaches to a resource (a Container App, a VM). The platform gets tokens for it from a local endpoint inside the host, and no secret ever appears in your configuration. In Azure Container Apps the platform injects `IDENTITY_ENDPOINT` and `IDENTITY_HEADER` environment variables; the Azure Identity library uses them for you.

```python
from azure.identity import DefaultAzureCredential

credential = DefaultAzureCredential()  # in ACA: managed identity; on your laptop: az login
token = credential.get_token("api://<scanner-app-client-id>/.default")
print(token.expires_on)  # Unix time; the library caches and refreshes
```

You have used this already: `infra/smoke_test.py` calls Azure OpenAI with `DefaultAzureCredential` and the scope `https://cognitiveservices.azure.com/.default`. Calling your own agents works the same way; only the scope changes. CLAUDE.md rule 5 ("use `DefaultAzureCredential` (managed identity) and Key Vault") applies to service-to-service calls too.

### 1.7 Correlation ids and traces

A **correlation id** is an identifier you attach to all work done for one request. CodeGuardian's correlation id is the `scan_id`. `common/logging.py` already keeps it in a context variable and writes it on every log line:

```python
# common/logging.py (exists)
scan_id_var: ContextVar[str | None] = ContextVar("scan_id", default=None)
...
"scan_id": scan_id_var.get(),
```

A **trace** goes further. It records the request as a tree of **spans**. A span is one timed operation (an incoming HTTP request, an outgoing call, an LLM call) with a start time, a duration, a status, attributes and a parent:

```
trace 4bf92f3577b34da6a3ce929d0e0e4736   (one PR scan)
└─ orchestrator  POST /scans                                     0 ms ─────────────────────── 92 s
   ├─ orchestrator  POST scanner-agent/a2a/jsonrpc (client)      10 ms ─────────── 61 s
   │  └─ scanner-agent  POST /a2a/jsonrpc (server)               15 ms ────────── 60 s
   │     ├─ scanner-agent  POST analysis-mcp/mcp                     ─── 9 s
   │     └─ scanner-agent  POST <aoai>/chat/completions                  ──── 22 s
   ├─ orchestrator  POST validator-agent/a2a/jsonrpc (client)    61 s ──── ✗ timeout 20 s
   ├─ orchestrator  POST validator-agent/a2a/jsonrpc (client)    83 s ──── ✗ connection refused
   └─ orchestrator  graph node fail                              84 s ─ BLOCK (fail closed)
```

One look tells you where time went and that the retry also failed. Every span carries the same **trace id**; each has its own **span id** and its parent's span id.

### 1.8 W3C Trace Context: how the trace crosses the wire

For the scanner's span to know its parent lives in the orchestrator, the orchestrator sends a standard HTTP header defined by the **W3C Trace Context** recommendation:

```
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
             │  └──────────── trace-id ────────────┘ └── parent-id ──┘ └ flags (01 = sampled)
             version
```

and optionally `tracestate` (vendor-specific data). A companion standard, **W3C Baggage** (`baggage: scan_id=scan-42`), carries application key/value pairs alongside the trace. OpenTelemetry instrumentation reads and writes these headers automatically.

---

## Level 2 · Working knowledge (intermediate)

### 2.1 Entra ID setup for agent-to-agent auth

For each agent you register an **application** in Entra ID that represents the agent's API, define an **app role** callers need, and assign that role to the orchestrator's identity.

**Identities: one per caller.** In Phase 1 you created one user-assigned identity, `id-codeguard`, for data access. If every container uses that same identity, an agent cannot tell "the orchestrator called me" from "another agent called me", because the tokens are identical. For agent-to-agent authorisation, give the orchestrator its **own** identity (for example `id-codeguard-orch`) and only grant *that* identity the role on the agents. The project document asks for this: *give every agent its own managed identity or scoped credentials.*

Steps, using the Azure CLI (bash; PowerShell works the same with backtick line continuations). Treat names as examples:

```bash
# 1. An app registration representing the scanner agent's API
SCANNER_APP_ID=$(az ad app create --display-name codeguardian-scanner-agent \
  --query appId -o tsv)
az ad app update --id $SCANNER_APP_ID --identifier-uris "api://$SCANNER_APP_ID"
az ad sp create --id $SCANNER_APP_ID                    # service principal (enterprise app) for role assignments

# 2. An app role that callers must hold (application permission)
cat > role.json <<'EOF'
[{"allowedMemberTypes": ["Application"], "description": "Call the agent over A2A",
  "displayName": "A2A.Invoke", "isEnabled": true, "value": "A2A.Invoke",
  "id": "<new-guid>"}]
EOF
az ad app update --id $SCANNER_APP_ID --app-roles @role.json

# 3. Ask Entra for v2 access tokens for this API (see 2.3)
az ad app update --id $SCANNER_APP_ID --set api.requestedAccessTokenVersion=2

# 4. Assign the role to the orchestrator's managed identity (Microsoft Graph)
ORCH_SP_ID=$(az identity show -g rg-codeguardian-dev -n id-codeguard-orch --query principalId -o tsv)
SCANNER_SP_ID=$(az ad sp show --id $SCANNER_APP_ID --query id -o tsv)
az rest --method POST \
  --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$SCANNER_SP_ID/appRoleAssignedTo" \
  --body "{\"principalId\": \"$ORCH_SP_ID\", \"resourceId\": \"$SCANNER_SP_ID\", \"appRoleId\": \"<same-guid-as-role>\"}"
```

> Generate the role GUID with `[guid]::NewGuid()` in PowerShell or `uuidgen` in bash. Creating app registrations and assigning app roles needs Entra permissions (for example Application Developer plus the right to grant app roles, which often requires an admin). In a locked-down tenant, ask your administrator, or use the signed internal token mode (2.5) for the capstone and document the gap. CLI flags change occasionally; `az ad app update --help` shows the current options.

Repeat for the validator, report, report-validator and pr-gate agents. The pr-gate agent is the most sensitive (it can publish to GitHub), so double-check its assignment list contains only the orchestrator.

### 2.2 Getting tokens in the orchestrator

`DefaultAzureCredential` picks the managed identity in Azure. With a **user-assigned** identity, tell it which one with `managed_identity_client_id` (or the `AZURE_CLIENT_ID` environment variable):

```python
from azure.identity import DefaultAzureCredential

cred = DefaultAzureCredential(managed_identity_client_id="<id-codeguard-orch client id>")
tok = cred.get_token("api://<scanner-app-client-id>/.default")
```

Note: the scope uses the **resource's** App ID URI plus `/.default`. Asking for `/.default` returns all app roles assigned to the caller in the `roles` claim.

Caching: the Azure Identity managed identity credential caches tokens in memory and refreshes them before expiry; still, wrap it so you are not calling into the credential on every request, and so the refresh is explicit and testable (section 4.2).

### 2.3 Validating Entra ID tokens

A correct validator checks, in this order:

1. **Header**: `alg` is in an allow-list (`RS256`). Never accept `none`, never accept HS256 for Entra tokens (the classic "algorithm confusion" attack uses a public key as an HMAC secret).
2. **Signature**: fetch Entra's public keys from the tenant's **JWKS** endpoint, select the key whose `kid` matches the header, and verify.
3. **`iss`**: equals your tenant's issuer. For v2 tokens: `https://login.microsoftonline.com/<tenant-id>/v2.0`. For v1 tokens: `https://sts.windows.net/<tenant-id>/`.
4. **`aud`**: equals **this** service. For v2 tokens `aud` is the app's **client id** (GUID); for v1 tokens it is the **App ID URI** (`api://...`). Accept exactly those, nothing else.
5. **`exp` / `nbf`**: not expired and already valid, with a small clock-skew leeway (60 s).
6. **Authorisation**: `roles` contains `A2A.Invoke` **and** the caller (`azp` in v2, `appid` in v1, or `oid`) is in this service's allow-list.

The JWKS URL comes from the tenant's OpenID configuration document, `https://login.microsoftonline.com/<tenant-id>/v2.0/.well-known/openid-configuration` (field `jwks_uri`), which is typically `https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys`. Entra rotates signing keys, so cache the key set but re-fetch when you see an unknown `kid`. PyJWT's `PyJWKClient` does this:

```python
import jwt
from jwt import PyJWKClient

TENANT = "<tenant-id>"
jwks = PyJWKClient(f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys", cache_keys=True)


def validate(token: str, *, client_id: str, app_id_uri: str) -> dict:
    signing_key = jwks.get_signing_key_from_jwt(token)  # picks the key by `kid`
    return jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        audience=[client_id, app_id_uri],  # v2 or v1 audience
        issuer=[f"https://login.microsoftonline.com/{TENANT}/v2.0", f"https://sts.windows.net/{TENANT}/"],
        leeway=60,
        options={"require": ["exp", "iat", "aud", "iss"]},
    )
```

> **Version note.** Passing a list to `issuer` requires a recent PyJWT (2.9 or later accepts a sequence). With older versions, validate `iss` manually after decoding. Check with `pip show pyjwt`.

`PyJWKClient` fetches keys with a blocking HTTP request. In an async FastAPI service, call it through `asyncio.to_thread(...)` so a key refresh does not freeze the event loop.

**Why "token versions" matter:** which token version Entra issues depends on the **resource** (your agent's app registration), not the caller. Setting `requestedAccessTokenVersion=2` (step 3 above) makes it predictable. If you forget, tokens arrive as v1 with `aud = api://...` and `iss = https://sts.windows.net/...`, and a validator that only accepts the v2 forms returns 401 for every call. The PLAN risk table calls this out: *A2A failures in ACA: check internal FQDN, ingress mode and token audience.*

### 2.4 Plugging validation into FastAPI

Two placements are possible:

- **Dependency** (`Depends(require_caller)`) on each route: explicit and visible in `/docs`.
- **Middleware**: one check for every request, with an explicit list of public paths.

The A2A routes are mounted by the SDK (`add_a2a_routes_to_fastapi`), not declared by you, so a **middleware** is the reliable choice: it protects every route the SDK adds now or in a future version. The public paths are `/health` (for Docker and Container Apps probes) and `/.well-known/agent-card.json` (the card is public metadata by design). Everything else requires a token: **deny by default**.

### 2.5 Signed internal tokens: the simpler alternative

When Entra app registrations are not available (local Compose, a restricted tenant), a pragmatic alternative is an internal JWT signed by the orchestrator:

```python
import time
import uuid

import jwt


def mint_internal_token(secret: str, audience: str, ttl_s: int = 300) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "iss": "codeguardian-orchestrator",
            "sub": "orchestrator",
            "aud": audience,
            "iat": now,
            "nbf": now,
            "exp": now + ttl_s,
            "jti": str(uuid.uuid4()),
        },
        secret,
        algorithm="HS256",
    )
```

The agent verifies with the same secret, `algorithms=["HS256"]`, `audience="scanner-agent"` and `issuer="codeguardian-orchestrator"`.

Honest limits:

- **Symmetric**: every verifier can mint (1.4). Mitigation: a separate secret per agent (the orchestrator knows all five, each agent knows only its own), or switch to asymmetric signing (the orchestrator signs with a private key; agents hold only the public key; Exercise 6).
- **Rotation is manual**: you must change the secret everywhere at once, or support two keys during a rollover (a `kid` header selects the key).
- **No central revocation or audit** like Entra's sign-in logs.

For CodeGuardian: **shared mode for local Compose, Entra mode in Azure.** The secret lives in your `.env` locally and in Key Vault in Azure (CLAUDE.md rule 5), never in an image.

### 2.6 Network restriction

In Azure Container Apps, **ingress** controls who can reach an app:

| Ingress | Reachable from | CodeGuardian |
|---|---|---|
| External | the internet (and the environment) | orchestrator only (GitHub webhooks, scan API) |
| Internal | only apps in the same Container Apps environment (and the environment's VNet, if any) | all agents and MCP servers |
| Disabled | nobody | not used |

Internal ingress means the internet cannot reach the agents at all. It does **not** stop `analysis-mcp` (in the same environment) from calling `pr-gate-agent`. That is why token validation is still needed: network rules decide **where** calls can come from; tokens decide **who** is calling. Defence in depth needs both. Phase 12 configures ingress; Container Apps also offers IP restrictions and a built-in authentication feature ("Easy Auth") that can validate Entra tokens at the platform edge. In-code validation stays useful because it works identically locally and tests can cover it.

In Compose the closest equivalent is not publishing agent ports (or binding them to `127.0.0.1`, as in Skill 1).

### 2.7 OpenTelemetry in Python

**OpenTelemetry (OTel)** is the vendor-neutral standard for traces, metrics and logs. Its pieces:

- **API** (`opentelemetry-api`): what your code calls (`tracer.start_as_current_span(...)`).
- **SDK** (`opentelemetry-sdk`): the implementation: `TracerProvider`, samplers, span processors.
- **Exporters**: send spans somewhere. **OTLP** (`opentelemetry-exporter-otlp`) is the standard protocol, understood by Jaeger, the Azure Monitor/Application Insights pipeline (through the Azure Monitor distro), Grafana and others.
- **Instrumentations**: libraries that create spans automatically: `opentelemetry-instrumentation-fastapi` (server spans for each request; reads `traceparent`), `opentelemetry-instrumentation-httpx` (client spans for each outgoing request; writes `traceparent`).
- **Resource**: describes the process (`service.name=scanner-agent`). Set with the `OTEL_SERVICE_NAME` environment variable.

A minimal manually-instrumented example that prints spans to the console:

```python
# pip install opentelemetry-sdk
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "lab"}))
provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
trace.set_tracer_provider(provider)
tracer = trace.get_tracer("lab")

with tracer.start_as_current_span("scan") as parent:
    parent.set_attribute("codeguardian.scan_id", "scan-42")
    with tracer.start_as_current_span("call_scanner"):
        pass
```

Expected output: two JSON span records; `call_scanner` has `parent_id` equal to the `scan` span's id, and both share one `trace_id`.

**Sampling.** In production you might keep only a fraction of traces to control cost (`OTEL_TRACES_SAMPLER=parentbased_traceidratio`, `OTEL_TRACES_SAMPLER_ARG=0.2`). "Parent-based" means downstream services follow the decision made by the first service, so a trace is either complete or absent, never half-recorded. For CodeGuardian's volume (a few scans per hour) sample everything.

**Span status and exceptions.** Mark failed operations: `span.set_status(Status(StatusCode.ERROR, "timeout"))` and `span.record_exception(exc)`. The httpx and FastAPI instrumentations do this for HTTP errors; your A2A client should do it for task-level failures (a `REJECTED` task arrives in an HTTP 200 response).

### 2.8 Propagating `scan_id`

Trace ids are random. Humans and the Cosmos `runs` container think in `scan_id`. Carry both:

1. **On spans**: set `codeguardian.scan_id` on every server span and on the orchestrator's root span, so you can search traces by scan.
2. **In logs**: already done by `common/logging.py`. Add the current trace id to each log line too, so a log line links to its trace.
3. **Across the wire**: the A2A message metadata carries `scan_id` (Skill 2). Additionally send an `X-Scan-Id` HTTP header, so middleware can set `scan_id_var` **before** the body is parsed, covering auth failures and errors that happen before the executor runs. (W3C Baggage is the standards-based alternative; a plain header is simpler to read in logs.)

The header value is untrusted input: validate its format (for example `^[A-Za-z0-9._-]{1,100}$`) before putting it in logs, or an attacker could inject fake log lines.

---

## Level 3 · Production depth (advanced)

### 3.1 Token validation pitfalls senior reviewers look for

| Pitfall | Consequence | Correct practice |
|---|---|---|
| `jwt.decode(token, options={"verify_signature": False})` in production code | Anyone can forge tokens | Only for debugging, never in a request path |
| Accepting `alg` from the token header | Algorithm confusion (`none`, HS256 with a public key) | Fixed allow-list: `algorithms=["RS256"]` |
| Not checking `aud` | A token for any API in the tenant works on your agent | Exact audience match |
| Not checking `iss`/`tid` | Tokens from other tenants accepted (multi-tenant apps) | Exact issuer for your tenant |
| "Valid token = allowed" | Any app in the tenant with a token for you gets in | `roles` + caller allow-list |
| Logging the `Authorization` header | Token theft from logs | Never log it; `common/logging.py` masks `token=...` patterns but do not rely on that |
| Fetching JWKS on every request | Latency, throttling by Entra | Cache keys; refresh on unknown `kid` |
| Long-lived internal tokens | Stolen token usable for days | Five-minute expiry, minted per call or cached briefly |
| Comparing secrets with `==` | Timing side channel | Use library verification (`jwt.decode`) or `hmac.compare_digest` |
| Different behaviour per environment (auth "off" locally) | The production path is never tested | Always authenticate; switch *mode* (shared/entra), never disable |

The last row is a CodeGuardian rule in spirit: **fail closed**. If auth configuration is missing, the service must refuse to start (or refuse every request), never silently accept unauthenticated calls.

### 3.2 Failure modes of auth in a distributed system

- **Clock skew**: containers with a wrong clock reject valid tokens (`nbf` in the future). Use a 60-second leeway; Azure hosts are NTP-synced.
- **Entra outage or throttling** while fetching tokens: the orchestrator cannot call agents. Token caching (tokens last about an hour) rides out short blips. If token acquisition fails, the A2A call fails, and the scan **fails closed**. That is correct.
- **JWKS endpoint unreachable** from the agent: cached keys keep working; an unknown `kid` during an outage gives 401 → retry → fail closed.
- **Key rotation**: handled by `PyJWKClient` re-fetching on unknown `kid`.
- **Role assignment changes**: tokens issued before the change still carry the old `roles` until they expire (up to about an hour). Revocation is not instant; plan for it.

### 3.3 Tracing design for agents and LLMs

- Name spans by **operation**, not by data: `a2a scan_files`, not `scan of repo X`. High-cardinality names break trace backends.
- Put identifiers in **attributes**: `codeguardian.scan_id`, `codeguardian.repo`, `a2a.skill`, `a2a.task_state`, `codeguardian.findings.count`, `gen_ai.usage.input_tokens`. OpenTelemetry defines **GenAI semantic conventions** (`gen_ai.*` attributes) for LLM calls; they are still evolving, so follow the current spec version and pin it.
- **Never** put prompts, code snippets, tokens or secrets in span attributes by default. Prompts contain repository content (untrusted, possibly secret-bearing); CLAUDE.md rule 5 says no secrets in logs, and traces are logs. If you capture prompts for debugging, do it behind a flag, with masking, and short retention.
- Retries should be **separate child spans** with an `attempt` attribute, so the trace shows both attempts.
- Long-running spans are fine; but if a container is killed, unexported spans are lost. `BatchSpanProcessor` flushes periodically and on shutdown; graceful shutdown (exec-form `CMD`, Skill 1) matters here too.

### 3.4 Testing auth and tracing

- **Unit tests** for the validator with locally generated RSA keys: valid token accepted; wrong `aud`, wrong `iss`, expired, missing role, caller not allowed, `alg=none`, HS256-signed token → all rejected. You do not need Entra for these: generate a key pair with `cryptography`, sign tokens with PyJWT and feed the validator a static JWKS.
- **Middleware tests** with FastAPI's `TestClient`: `/health` and the card are public, the JSON-RPC route returns 401 without a token.
- **Tracing tests** with `InMemorySpanExporter` (in `opentelemetry.sdk.trace.export.in_memory_span_exporter`): make one call through two in-process apps and assert that the server span's parent is the client span and both carry `codeguardian.scan_id`.
- **Failure injection** (section 4.6): the end-to-end proof that the system fails closed.

### 3.5 Cost and data volume

Traces are stored and billed by volume (Application Insights ingests per GB). One CodeGuardian scan creates tens to a few hundred spans; that is cheap at capstone volume. Costs explode when instrumentation records large payloads or when health probes are traced every few seconds. Exclude `/health` from tracing (`excluded_urls`) and keep attributes small. Phase 13 covers sampling, retention and the budget alert.

---

## Level 4 · Applying it in CodeGuardian

### 4.1 New configuration (you will add these)

Add these optional keys to `common/config.py` and `.env.example` (blank or safe defaults; secrets stay blank in `.env.example`):

```python
# common/config.py: additions to Settings
from pydantic import SecretStr

# Service-to-service auth
a2a_auth_mode: str = "shared"  # "shared" (local) or "entra" (Azure). Never "off".
azure_tenant_id: str = ""
a2a_audience: str = ""  # inbound: this service's client id (v2 aud), e.g. GUID
a2a_app_id_uri: str = ""  # inbound: this service's App ID URI (v1 aud), e.g. api://<GUID>
a2a_allowed_callers: str = ""  # inbound: comma-separated client ids allowed to call (the orchestrator)
a2a_target_audiences: str = (
    ""  # outbound (orchestrator): "scanner-agent=api://<id>,validator-agent=api://<id>,..."
)
internal_token_secret: SecretStr | None = None  # shared mode only; from .env locally, Key Vault in Azure
orchestrator_client_id: str = ""  # client id of id-codeguard-orch (outbound, entra mode)

# Tracing
applicationinsights_connection_string: SecretStr | None = None
```

`OTEL_SERVICE_NAME` and `OTEL_EXPORTER_OTLP_ENDPOINT` are standard OpenTelemetry environment variables read by the SDK directly; Compose already sets them (Skill 1).

### 4.2 `common/service_auth.py` (you will build this)

```python
"""Service-to-service auth for CodeGuardian A2A calls.

Inbound: install_inbound_auth(app, service_name) -> deny-by-default middleware.
Outbound: outbound_auth(target_service) -> httpx.Auth that adds a bearer token and X-Scan-Id.
Modes: "entra" (Azure, managed identity + app roles) or "shared" (local, HS256 internal token).
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncGenerator

import httpx
import jwt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from common.config import get_settings
from common.logging import get_logger, scan_id_var

log = get_logger("service_auth")

PUBLIC_PATHS = {"/health", "/.well-known/agent-card.json"}
REQUIRED_ROLE = "A2A.Invoke"
INTERNAL_ISSUER = "codeguardian-orchestrator"
_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class AuthError(Exception):
    pass


# ----------------------------------------------------------------------------- inbound
class InboundValidator:
    def __init__(self, service_name: str) -> None:
        s = get_settings()
        self.service_name = service_name
        self.mode = s.a2a_auth_mode
        if self.mode == "entra":
            if not (s.azure_tenant_id and s.a2a_audience and s.a2a_allowed_callers):
                raise RuntimeError("entra auth mode needs AZURE_TENANT_ID, A2A_AUDIENCE, A2A_ALLOWED_CALLERS")
            tenant = s.azure_tenant_id
            self._jwks = jwt.PyJWKClient(
                f"https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys", cache_keys=True
            )
            self._audiences = [a for a in (s.a2a_audience, s.a2a_app_id_uri) if a]
            self._issuers = [
                f"https://login.microsoftonline.com/{tenant}/v2.0",
                f"https://sts.windows.net/{tenant}/",
            ]
            self._allowed = {c.strip() for c in s.a2a_allowed_callers.split(",") if c.strip()}
        elif self.mode == "shared":
            if s.internal_token_secret is None:
                raise RuntimeError("shared auth mode needs INTERNAL_TOKEN_SECRET")
            self._secret = s.internal_token_secret.get_secret_value()
        else:
            raise RuntimeError(f"unsupported A2A_AUTH_MODE {self.mode!r}")  # fail closed: no 'off'

    async def validate(self, authorization: str | None) -> dict:
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthError("missing bearer token")
        token = authorization.removeprefix("Bearer ").strip()
        try:
            if self.mode == "shared":
                return jwt.decode(
                    token,
                    self._secret,
                    algorithms=["HS256"],
                    audience=self.service_name,
                    issuer=INTERNAL_ISSUER,
                    leeway=30,
                    options={"require": ["exp", "aud", "iss"]},
                )
            key = await asyncio.to_thread(self._jwks.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=self._audiences,
                issuer=self._issuers,
                leeway=60,
                options={"require": ["exp", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(type(exc).__name__) from None
        caller = claims.get("azp") or claims.get("appid")
        if REQUIRED_ROLE not in claims.get("roles", []):
            raise AuthError("missing app role")
        if caller not in self._allowed:
            raise AuthError("caller not allowed")
        return claims


def install_inbound_auth(app: FastAPI, service_name: str) -> None:
    validator = InboundValidator(service_name)  # raises at startup if misconfigured

    @app.middleware("http")
    async def _auth(request: Request, call_next):
        raw_scan_id = request.headers.get("x-scan-id", "")
        token = scan_id_var.set(raw_scan_id if _SCAN_ID_RE.match(raw_scan_id) else None)
        try:
            if request.url.path not in PUBLIC_PATHS:
                try:
                    claims = await validator.validate(request.headers.get("authorization"))
                except AuthError as exc:
                    log.warning("401 %s %s: %s", request.method, request.url.path, exc)
                    return JSONResponse(
                        {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                    )
                request.state.caller = claims.get("azp") or claims.get("appid") or claims.get("sub")
            return await call_next(request)
        finally:
            scan_id_var.reset(token)


# ----------------------------------------------------------------------------- outbound
class _BearerAuth(httpx.Auth):
    """Adds Authorization and X-Scan-Id to every request sent by an A2A client."""

    def __init__(self, target_service: str) -> None:
        s = get_settings()
        self.target = target_service
        self.mode = s.a2a_auth_mode
        self._cached: tuple[str, float] | None = None
        if self.mode == "entra":
            from azure.identity.aio import DefaultAzureCredential

            audiences = dict(pair.split("=", 1) for pair in s.a2a_target_audiences.split(",") if "=" in pair)
            if target_service not in audiences:
                raise RuntimeError(f"no audience configured for {target_service}")
            self._scope = f"{audiences[target_service].rstrip('/')}/.default"
            self._cred = DefaultAzureCredential(managed_identity_client_id=s.orchestrator_client_id or None)
        elif self.mode == "shared":
            if s.internal_token_secret is None:
                raise RuntimeError("shared auth mode needs INTERNAL_TOKEN_SECRET")
            self._secret = s.internal_token_secret.get_secret_value()
        else:
            raise RuntimeError(f"unsupported A2A_AUTH_MODE {self.mode!r}")

    async def _token(self) -> str:
        now = time.time()
        if self._cached and self._cached[1] - 120 > now:  # refresh 2 minutes before expiry
            return self._cached[0]
        if self.mode == "entra":
            at = await self._cred.get_token(self._scope)
            self._cached = (at.token, float(at.expires_on))
        else:
            exp = int(now) + 300
            tok = jwt.encode(
                {
                    "iss": INTERNAL_ISSUER,
                    "sub": "orchestrator",
                    "aud": self.target,
                    "iat": int(now),
                    "nbf": int(now),
                    "exp": exp,
                    "jti": str(uuid.uuid4()),
                },
                self._secret,
                algorithm="HS256",
            )
            self._cached = (tok, float(exp))
        return self._cached[0]

    async def async_auth_flow(self, request: httpx.Request) -> AsyncGenerator[httpx.Request, httpx.Response]:
        request.headers["Authorization"] = f"Bearer {await self._token()}"
        scan_id = scan_id_var.get()
        if scan_id:
            request.headers["X-Scan-Id"] = scan_id
        yield request


def outbound_auth(target_service: str) -> httpx.Auth:
    return _BearerAuth(target_service)
```

Points to notice:

- **Deny by default**: only the two public paths skip validation; every route the A2A SDK adds is protected automatically.
- **Startup fails** if the mode is unknown or required settings are missing. A misconfigured agent never runs open.
- **The 401 body is generic**; the reason goes to the agent's log (with `scan_id`), not to the caller.
- The **caller allow-list** in Entra mode is the orchestrator's client id. A token from another identity, even with a valid signature and audience, gets 401.
- In shared mode the **audience is the target service name** (`scanner-agent`), so a token minted for the scanner cannot be replayed against the pr-gate agent.
- `X-Scan-Id` is validated with a strict regex before it touches logs.

Wire it into each agent's `main.py` and into the orchestrator's clients:

```python
# services/scanner_agent/main.py (add)
from common.service_auth import install_inbound_auth
from common.tracing import install_tracing

install_inbound_auth(app, "scanner-agent")
install_tracing(app, "scanner-agent")
```

`services/orchestrator/agents.py` from Skill 2 already passes `auth=outbound_auth(name)` to each `A2AAgentClient`, and the orchestrator must set `scan_id_var` at the start of each graph run (for example in the `prepare_repo` node or the API handler), so `X-Scan-Id` is added automatically. Agent card fetches carry the token too; that is harmless because the card path is public.

Local Compose configuration: put a random value in your `.env` (generate one with `python -c "import secrets; print(secrets.token_hex(32))"`):

```text
A2A_AUTH_MODE=shared
INTERNAL_TOKEN_SECRET=<random-hex-from-the-command-above>
```

Every service reads the same `.env`, which is fine locally. In Azure, switch to `A2A_AUTH_MODE=entra`, set `AZURE_TENANT_ID`, the audiences, the allow-list and `ORCHESTRATOR_CLIENT_ID` as plain env vars (they are not secrets), and drop `INTERNAL_TOKEN_SECRET` entirely.

### 4.3 `common/tracing.py` (you will build this)

```python
"""OpenTelemetry setup for CodeGuardian services (local OTLP; Azure Monitor in Phase 13)."""

from __future__ import annotations

import os

from fastapi import FastAPI, Request

from common.logging import get_logger, scan_id_var

log = get_logger("tracing")
_configured = False


def install_tracing(app: FastAPI, service_name: str) -> None:
    global _configured
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:
        log.info("tracing disabled (no OTEL_EXPORTER_OTLP_ENDPOINT)")
        return

    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if not _configured:
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # endpoint from env
        trace.set_tracer_provider(provider)
        HTTPXClientInstrumentor().instrument()  # client spans + traceparent on every httpx call
        _configured = True

    FastAPIInstrumentor.instrument_app(app, excluded_urls="health")  # server spans; reads traceparent

    @app.middleware("http")
    async def _scan_id_on_span(request: Request, call_next):
        scan_id = scan_id_var.get()
        if scan_id:
            trace.get_current_span().set_attribute("codeguardian.scan_id", scan_id)
        return await call_next(request)
```

> **Version note.** OpenTelemetry Python instrumentation packages are versioned as `0.xxbN` and must match the `opentelemetry-sdk` release they were built for. Install them together and pin all of them (`pip install opentelemetry-sdk opentelemetry-exporter-otlp opentelemetry-instrumentation-fastapi opentelemetry-instrumentation-httpx`, then `pip freeze | Select-String opentelemetry`). Middleware ordering between `FastAPIInstrumentor` and `@app.middleware` can differ between versions; if `codeguardian.scan_id` does not appear on server spans, set it inside the executor instead (`trace.get_current_span()` there is a child of the server span).

Add the trace id to every log line by extending `JsonFormatter` in `common/logging.py`:

```python
# in JsonFormatter.format(), after building payload (you will add this)
try:
    from opentelemetry import trace

    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        payload["trace_id"] = format(ctx.trace_id, "032x")
except ImportError:
    pass
```

Then add one explicit span per A2A attempt in the orchestrator client so retries are visible:

```python
# services/orchestrator/a2a_client.py, inside the attempt loop (you will add this)
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer("codeguardian.a2a")

with tracer.start_as_current_span(f"a2a {skill}") as span:
    span.set_attributes(
        {"a2a.agent": self.name, "a2a.skill": skill, "a2a.attempt": attempt, "codeguardian.scan_id": scan_id}
    )
    try:
        async with asyncio.timeout(budget):
            result = await self._call_once(skill, payload, output_model, scan_id)
    except Exception as exc:
        span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
        raise
```

The orchestrator should also open a root span per scan (`with tracer.start_as_current_span("scan") as root: root.set_attribute("codeguardian.scan_id", scan_id)`) around the graph run, so all agent calls share one trace.

### 4.4 See it in Jaeger

```powershell
docker compose --profile observability up -d --build --wait
Invoke-RestMethod -Method Post http://localhost:8000/scans -ContentType application/json -Body '{"repo": "<owner>/codeguardian-sandbox", "ref": "main"}'
Start-Process http://localhost:16686
```

In the Jaeger UI pick service `orchestrator`, find the trace, and expand it. You should see `a2a scan_files` → `POST` (httpx client) → `POST /a2a/jsonrpc` in `scanner-agent` → calls to `analysis-mcp` and Azure OpenAI, then the validator, report and report-validator hops. Search by tag `codeguardian.scan_id=<id>`. Screenshot this for the Phase 14 demo ("A2A trace").

### 4.5 Prove the auth works

From inside the Compose network, call the scanner with no token and with a token for the wrong audience:

```powershell
docker compose exec orchestrator python -c "import httpx; print(httpx.post('http://scanner-agent:8000/a2a/jsonrpc', json={}).status_code)"
# expected: 401

docker compose exec orchestrator python -c "import httpx; print(httpx.get('http://scanner-agent:8000/health').status_code)"
# expected: 200 (public)
```

And a unit test with a forged audience:

```python
# tests/test_service_auth.py (you will build this)
import time

import jwt
import pytest

from common.config import get_settings
from common.service_auth import AuthError, InboundValidator

SECRET = "test-only-secret"


@pytest.fixture(autouse=True)
def shared_mode(monkeypatch):
    monkeypatch.setenv("A2A_AUTH_MODE", "shared")
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def tok(aud: str, exp_delta: int = 300, iss: str = "codeguardian-orchestrator", key: str = SECRET) -> str:
    now = int(time.time())
    return jwt.encode({"iss": iss, "aud": aud, "iat": now, "exp": now + exp_delta}, key, algorithm="HS256")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token",
    [
        tok("pr-gate-agent"),  # wrong audience
        tok("scanner-agent", exp_delta=-600),  # expired
        tok("scanner-agent", iss="someone"),  # wrong issuer
        tok("scanner-agent", key="other"),  # wrong key
    ],
)
async def test_rejects_bad_tokens(token):
    with pytest.raises(AuthError):
        await InboundValidator("scanner-agent").validate(f"Bearer {token}")


@pytest.mark.asyncio
async def test_accepts_good_token():
    claims = await InboundValidator("scanner-agent").validate(f"Bearer {tok('scanner-agent')}")
    assert claims["aud"] == "scanner-agent"
```

For Entra mode, write the same tests with a locally generated RSA key pair and a patched `PyJWKClient` (Exercise 4).

### 4.6 The failure-injection test

The Phase 9 checkpoint: *stop one agent and confirm that the Orchestrator times out, retries once and then fails closed.*

**Manual drill** (set the per-call timeout low in `.env`, for example `A2A_CALL_TIMEOUT_SECONDS=20`):

```powershell
docker compose up -d --wait
docker compose stop validator-agent
$scan = Invoke-RestMethod -Method Post http://localhost:8000/scans -ContentType application/json -Body '{"repo": "<owner>/codeguardian-sandbox", "ref": "main"}'
# poll until finished
do { Start-Sleep 5; $s = Invoke-RestMethod "http://localhost:8000/scans/$($scan.scan_id)" } while ($s.status -in @("queued","running"))
$s | ConvertTo-Json -Depth 5
docker compose logs orchestrator | Select-String $scan.scan_id | Select-String "a2a validator-agent"
docker compose start validator-agent
```

Expected: the scan status is `failed` (and in PR mode the decision is BLOCK); the errors name `validator-agent`; the log has exactly two `attempt=` lines for the validator; Jaeger shows two failed `a2a validate_findings` spans. Repeat with `docker compose pause validator-agent` to exercise the timeout path instead of connection-refused.

**Automated version** (an integration test you run on demand, not in the unit-test suite):

```python
# tests/integration/test_fail_closed.py (you will build this)
import subprocess
import time

import httpx
import pytest

pytestmark = pytest.mark.integration  # register the marker in pyproject.toml; run with: pytest -m integration
BASE = "http://localhost:8000"


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], check=True)


@pytest.mark.parametrize("action,undo", [("stop", "start"), ("pause", "unpause")])
def test_stopped_agent_fails_closed(action, undo):
    compose(action, "validator-agent")
    try:
        r = httpx.post(
            f"{BASE}/scans", json={"repo": "<owner>/codeguardian-sandbox", "ref": "main"}, timeout=30
        )
        scan_id = r.json()["scan_id"]
        deadline = time.time() + 300
        while time.time() < deadline:
            status = httpx.get(f"{BASE}/scans/{scan_id}", timeout=10).json()
            if status["status"] not in ("queued", "running"):
                break
            time.sleep(5)
        assert status["status"] == "failed"
        assert any("validator-agent" in e for e in status["errors"])
        logs = subprocess.run(
            ["docker", "compose", "logs", "orchestrator"], capture_output=True, text=True
        ).stdout
        attempts = [
            ln for ln in logs.splitlines() if scan_id in ln and "validator-agent" in ln and "attempt=" in ln
        ]
        assert len(attempts) == 2, attempts  # exactly one retry
    finally:
        compose(undo, "validator-agent")
```

Adapt the field names (`status`, `errors`) to what your Phase 8 `GET /scans/{id}` returns. Note that this test only passes when the orchestrator **never** turns a failed call into an empty result.

---

## Hands-on exercises

### Exercise 1 (warm-up): decode a real Azure token

**Goal:** get a token for Azure Resource Manager and inspect its claims without verifying.

```powershell
$t = az account get-access-token --resource https://management.azure.com/ --query accessToken -o tsv
python -c "import jwt,sys; import json; print(json.dumps(jwt.decode(sys.argv[1], options={'verify_signature': False}), indent=2))" $t
```

**You're done when** you can point out `aud`, `iss`, `exp`, `tid`, `oid` and explain whether it is a v1 or v2 token and why it has `scp` (a user's delegated scopes) instead of `roles`. Do not paste the token anywhere.

<details><summary>Solution sketch</summary>

ARM tokens are typically v1 (`iss` = `https://sts.windows.net/<tenant>/`, `aud` = `https://management.azure.com/`). Tokens obtained by a user through the Azure CLI are delegated tokens with `scp`; application (client-credentials or managed identity) tokens carry `roles` instead. That is why the agent validator requires `roles`: a human's CLI token, even for the right audience, is not an orchestrator token.
</details>

### Exercise 2: break the validator on purpose

**Goal:** using the shared-mode tests in 4.5, add cases for a token without `exp`, a token with `alg: none`, and a token whose `aud` is a list containing both `scanner-agent` and `pr-gate-agent`. Decide which should pass.

**You're done when** the first two are rejected and you can argue about the third.

<details><summary>Solution sketch</summary>

`options={"require": ["exp", ...]}` rejects the missing `exp`; `algorithms=["HS256"]` rejects `none`. A multi-audience token passes PyJWT's audience check if any element matches. For CodeGuardian, the orchestrator mints one token per target, so you could add `if isinstance(claims["aud"], list): raise AuthError` to reject multi-audience internal tokens and narrow replay possibilities.
</details>

### Exercise 3: trace two in-process services

**Goal:** with `InMemorySpanExporter`, run a FastAPI app A that calls FastAPI app B through httpx (use `httpx.ASGITransport` or two uvicorn processes), and assert the parent/child relationship.

**You're done when** the test asserts that B's server span has A's client span as parent and both share a trace id.

<details><summary>Solution sketch</summary>

Configure a `TracerProvider` with `SimpleSpanProcessor(InMemorySpanExporter())`, instrument both apps and httpx, make the call, then `spans = exporter.get_finished_spans()`. Find the server span of B (`kind == SpanKind.SERVER`) and the client span (`kind == SpanKind.CLIENT`); assert `server.parent.span_id == client.context.span_id` and equal `trace_id`. Note: `ASGITransport` bypasses the network but the httpx instrumentation still injects `traceparent`.
</details>

### Exercise 4: Entra-mode tests without Entra

**Goal:** generate an RSA key pair with `cryptography`, sign tokens with RS256 and a `kid`, and test `InboundValidator` in `entra` mode by monkeypatching `PyJWKClient.get_signing_key_from_jwt` to return your public key.

**You're done when** tests prove: correct token accepted; wrong `aud`, wrong `iss`, missing `A2A.Invoke` role and a caller outside `A2A_ALLOWED_CALLERS` rejected; an HS256 token signed with the public key's PEM as secret rejected.

<details><summary>Solution sketch</summary>

```python
from cryptography.hazmat.primitives.asymmetric import rsa
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
tok = jwt.encode({...,"roles": ["A2A.Invoke"], "azp": "<orch-id>"}, key, algorithm="RS256", headers={"kid": "k1"})
class FakeKey: key = key.public_key()
monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", lambda self, t: FakeKey())
```
The algorithm-confusion case fails because `algorithms=["RS256"]` refuses HS256, and PyJWT refuses to use PEM public keys as HMAC secrets.
</details>

### Exercise 5 (project): auth on all agents

**Goal:** implement `common/service_auth.py`, install inbound auth on all five agents and outbound auth in the orchestrator, and run the stack in shared mode.

**You're done when** a full scan succeeds, a direct unauthenticated call to any agent's JSON-RPC route returns 401 from inside the network, `/health` and the card stay public, and a missing `INTERNAL_TOKEN_SECRET` makes services refuse to start.

<details><summary>Solution sketch</summary>

Remember the MCP servers: they are called by agents, not by the orchestrator, so they need their own decision. Minimum for the capstone: internal ingress only and no published ports. Better: the same middleware with the agents' identities on the allow-list. Document whichever you choose in the design note.
</details>

### Exercise 6 (project, stretch): asymmetric internal tokens

**Goal:** replace HS256 in shared mode with EdDSA or ES256: the orchestrator holds a private key (from `.env` locally, Key Vault in Azure), agents hold only the public key.

**You're done when** an agent cannot mint a token another agent accepts, and the tests from 4.5 still pass with the new algorithm.

<details><summary>Solution sketch</summary>

Generate a key with `cryptography` (`ed25519.Ed25519PrivateKey.generate()`), serialise to PEM, give agents only the public PEM, and use `algorithms=["EdDSA"]` on verify. Add a `kid` header so you can rotate keys by accepting two public keys for a while.
</details>

### Exercise 7 (project): the checkpoint

**Goal:** pass the Phase 9 checkpoint end to end.

**You're done when** (1) a scan travels orchestrator → scanner → validator → report → report-validator over A2A only, (2) Jaeger shows all hops in one trace searchable by `codeguardian.scan_id`, (3) every agent log line for that scan has the same `scan_id` and a `trace_id`, and (4) `tests/integration/test_fail_closed.py` passes for both `stop` and `pause`.

<details><summary>Solution sketch</summary>

If hops appear as separate traces, `traceparent` is not propagated: check that `HTTPXClientInstrumentor().instrument()` ran **before** the A2A clients created their `httpx.AsyncClient`, and that the agents' FastAPI apps are instrumented. If the fail-closed test sees three attempts, the card resolution or SDK has its own retry; make sure only your loop retries.
</details>

---

## Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every A2A call gets 401 in Azure | v1 tokens (`aud` = `api://...`, `iss` = `sts.windows.net`) but validator expects v2, or vice versa | Set `requestedAccessTokenVersion=2` or accept both forms explicitly |
| 401 "caller not allowed" | All services share `id-codeguard`, or allow-list holds the object id instead of the client id | Separate orchestrator identity; compare `azp`/`appid` to the client id |
| Token has no `roles` claim | App role not assigned to the orchestrator identity, or token cached from before the assignment | Assign via Graph `appRoleAssignedTo`; wait for the old token to expire |
| `AADSTS500011: resource principal not found` | Scope uses a wrong App ID URI or the service principal was not created | `az ad sp create --id <appId>`; check `identifierUris` |
| Local `az login` token rejected by an Entra-mode agent | User tokens carry `scp`, not `roles`, and are not on the allow-list | Use shared mode locally; Entra mode in Azure |
| `Signature verification failed` after some days | Key rotation, keys cached forever | Let `PyJWKClient` refetch on unknown `kid` |
| Agents reject tokens with `ImmatureSignatureError` | Clock skew | `leeway=60` |
| Traces appear as separate traces per service | `traceparent` not propagated (httpx not instrumented, or clients created before instrumentation) | Instrument httpx before creating clients |
| No spans in Jaeger | Wrong `OTEL_EXPORTER_OTLP_ENDPOINT` (`localhost` inside a container) or Jaeger not started | `http://jaeger:4317` in Compose; `--profile observability` |
| Hundreds of `/health` spans | Health probes traced | `excluded_urls="health"` |
| `scan_id` is `null` in agent logs before the executor runs | Header not sent or not read | Send `X-Scan-Id` from the outbound auth; set `scan_id_var` in middleware |
| Log injection via `X-Scan-Id` | Untrusted header written to logs | Validate with a strict regex |
| Fail-closed test passes with `stop` but hangs with `pause` | No overall `asyncio.timeout`, only connect timeout | Wrap each attempt in `asyncio.timeout(budget)` |

---

## Self-check quiz

1. What is the difference between authentication and authorisation, in one sentence each?
2. Name the three parts of a JWT. Which part is secret?
3. Which claim prevents a token minted for the scanner from being used on the pr-gate agent?
4. Why is HS256 weaker than RS256 for CodeGuardian's internal tokens?
5. What does managed identity remove from the client-credentials flow?
6. Why does CodeGuardian need a separate identity for the orchestrator?
7. In a v2 Entra access token, which claim identifies the calling application?
8. Why use middleware instead of per-route dependencies for agent auth?
9. Does internal ingress make token validation unnecessary? Why?
10. What is in a `traceparent` header?
11. What is a span, and how is a parent/child relationship represented?
12. Why must prompts and code snippets not go into span attributes by default?
13. Why test both `docker compose stop` and `docker compose pause` in the failure drill?
14. What must the service do if `A2A_AUTH_MODE` is missing or unknown?

<details><summary>Answers</summary>

1. Authentication establishes who the caller is; authorisation decides whether that caller may perform the action.
2. Header, payload, signature. None is secret: header and payload are only base64url-encoded. Only the signing key is secret.
3. `aud` (audience). The pr-gate agent accepts only tokens whose audience is itself.
4. With HS256 every verifier holds the signing secret and can mint tokens, so a compromised agent can impersonate the orchestrator. With RS256 only the issuer holds the private key.
5. The client secret (or certificate): the platform obtains tokens for the identity without any credential in your configuration.
6. If all services share one identity, tokens from the orchestrator and from any other service are indistinguishable, so "only the orchestrator may call" cannot be enforced.
7. `azp` (in v1 tokens, `appid`); `oid` is the caller's service principal object id.
8. The A2A routes are created by the SDK; middleware protects every route by default (deny by default), including ones a future SDK version adds.
9. No. Internal ingress blocks the internet, but any app in the same environment can still call the agent. Tokens identify the caller.
10. Version, trace id (32 hex chars), parent span id (16 hex chars) and trace flags (sampled or not).
11. A timed operation with name, start/end, attributes and status. Each span records its parent span id; all spans of a trace share the trace id.
12. They contain untrusted repository content and possibly secrets; traces are stored and visible like logs (CLAUDE.md rule 5).
13. Stop gives fast connection errors; pause gives hanging connections that only a timeout catches. Both paths must fail closed.
14. Refuse to start (or reject every request). Never default to "no auth".
</details>

---

## Interview / design-review questions

**Q1. Compare Entra ID tokens with managed identity versus signed internal tokens for CodeGuardian. Which would you ship, and why keep both?**

<details><summary>Model answer</summary>

Entra with managed identity has no secrets to store or rotate, uses asymmetric signing (only Entra can mint), gives central auditing (sign-in logs) and role management, and is the platform-native choice in Azure. Its costs are setup complexity (app registrations, app roles, Graph role assignments that may need admin rights) and that it cannot be exercised fully on a laptop. Signed internal tokens are simple and work in Compose, but introduce a secret, manual rotation and, with HS256, the "every verifier can mint" weakness. I ship Entra in Azure and keep shared mode for local development, with the same middleware and the same deny-by-default behaviour, so the code path is tested everywhere and only the verifier differs. There is never a mode that disables auth.
</details>

**Q2. An attacker compromises the analysis-mcp container. Walk through what they can and cannot do, and which controls stop them.**

<details><summary>Model answer</summary>

They can read the repository files in `/work` (read-only mount) and whatever environment the container has, which should include no secrets. They can reach other services in the environment over the network because internal ingress allows intra-environment calls. They cannot call the pr-gate agent successfully because they cannot obtain a token with the pr-gate audience, the `A2A.Invoke` role and the orchestrator's client id: in Entra mode the analysis-mcp's identity (if it has one) is not on the allow-list; in shared mode, per-agent secrets or asymmetric signing prevent minting. They could return poisoned scanner results to the scanner agent; those are treated as untrusted, schema-validated, verified against real code by the validator, and the gate decision is deterministic. GitHub writes only happen through github-mcp with its own credentials. Further hardening: give MCP servers inbound auth too, restrict egress, and alert on 401 spikes.
</details>

**Q3. Tracing shows the scanner span ending at 60 s but the orchestrator's client span ending at 180 s. What could explain it and how do you investigate?**

<details><summary>Model answer</summary>

The server finished but the client kept waiting: the response may have been lost or delayed (proxy buffering, a large response), the client may be stuck after the response (deserialising a huge artifact, CPU-bound validation on the event loop), the span may be a retry whose first attempt overlapped, or the server span ended when the handler returned while the event stream was still being sent. Investigate by checking span events and attributes (attempt numbers, HTTP status), the response size, the orchestrator's event-loop lag, and logs with the same trace id. Fixes range from moving large outputs to Blob (URL in the artifact) to offloading CPU work to a thread.
</details>

**Q4. How do you make sure `scan_id` and the trace survive the asynchronous hop from the GitHub webhook (Phase 10) to the background PR scan?**

<details><summary>Model answer</summary>

Context variables and the current span do not automatically flow into work queued for later. At enqueue time, capture the `scan_id` (generated in the webhook handler from the delivery id or a new UUID) and the current trace context (`opentelemetry.propagate.inject(carrier)`) into the job payload. When the job runs, set `scan_id_var` and `extract` the context to start the root span as a child (or a linked span) of the webhook request span. Store the `scan_id` as the check run's `external_id` so GitHub UI, Cosmos records, logs and traces all share it.
</details>

**Q5. The failure drill shows three attempts instead of two. Where could the extra retry come from and why does it matter?**

<details><summary>Model answer</summary>

Retries can hide in several layers: the A2A SDK client or transport, an httpx transport configured with `retries=`, a service mesh or Container Apps ingress retry policy, the LangGraph node being re-executed after an exception (a retry policy on the node), or the orchestrator API being called twice by the client. It matters because the project rule (retry once) bounds latency and LLM cost, and hidden retries multiply side effects (duplicate GitHub reviews). The fix is to own retries in one place (the A2A client loop), disable or account for the others, and keep the integration test that counts attempts.
</details>

**Q6. Your security reviewer asks for "zero trust" between services. What does that mean concretely for CodeGuardian?**

<details><summary>Model answer</summary>

Every call is authenticated and authorised regardless of network location: tokens with exact audience and caller allow-lists on every agent (and ideally the MCP servers), least-privilege identities per service (separate managed identities, minimal RBAC roles: only github-mcp holds GitHub write credentials), short-lived credentials, encrypted transport (HTTPS within Container Apps), deny-by-default middleware, network segmentation as an additional layer (internal ingress, restricted egress), and continuous verification through logs and traces (401 rates, unusual callers). It also means treating data from other services, especially repository content and LLM output, as untrusted input that must be validated.
</details>

---

## Glossary

| Term | Meaning |
|---|---|
| Authentication | Establishing the caller's identity |
| Authorisation | Deciding whether the identified caller may perform an action |
| Bearer token | A token that grants access to whoever presents it |
| JWT | JSON Web Token: base64url header, payload (claims) and signature |
| Claim | A key/value statement in a JWT payload (`aud`, `iss`, `exp`, `roles` ...) |
| `aud` | Audience: the service the token is intended for |
| `iss` | Issuer: who minted the token |
| `exp` / `nbf` / `iat` | Expiry / not-before / issued-at times (Unix seconds) |
| `azp` / `appid` | The client application that requested the token (v2 / v1) |
| `roles` | App roles granted to the caller (application permissions) |
| JWKS | JSON Web Key Set: the issuer's public keys, selected by `kid` |
| OAuth 2.0 client credentials | Grant type where a service obtains a token with its own credentials |
| Managed identity | Azure-managed Entra identity for a resource; no secret to manage |
| App registration / app role | Entra object representing an API, and a permission defined on it |
| Internal ingress | Container Apps setting making an app reachable only inside its environment |
| Correlation id | An id attached to all work for one request (`scan_id`) |
| Trace / span | A request's tree of timed operations / one operation in it |
| W3C Trace Context | Standard `traceparent`/`tracestate` headers for propagating traces |
| Baggage | Standard header for propagating application key/values with a trace |
| OpenTelemetry | Vendor-neutral standard and SDKs for traces, metrics and logs |
| OTLP | OpenTelemetry Protocol for exporting telemetry |
| Instrumentation | Library hooks that create spans automatically (FastAPI, httpx) |
| Sampling | Recording only a fraction of traces |
| Failure injection | Deliberately breaking a component to verify failure handling |

---

## Further reading

- Microsoft identity platform access tokens (claims, versions, validation): https://learn.microsoft.com/en-us/entra/identity-platform/access-tokens
- OAuth 2.0 client credentials flow on Microsoft identity platform: https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow
- App roles: https://learn.microsoft.com/en-us/entra/identity-platform/howto-add-app-roles-in-apps
- Managed identities for Azure resources: https://learn.microsoft.com/en-us/entra/identity/managed-identities-azure-resources/overview
- Managed identities in Azure Container Apps: https://learn.microsoft.com/en-us/azure/container-apps/managed-identity
- Ingress in Azure Container Apps: https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview
- Azure Identity client library for Python: https://learn.microsoft.com/en-us/python/api/overview/azure/identity-readme
- PyJWT documentation: https://pyjwt.readthedocs.io/
- RFC 7519 (JWT): https://datatracker.ietf.org/doc/html/rfc7519
- W3C Trace Context: https://www.w3.org/TR/trace-context/
- OpenTelemetry Python: https://opentelemetry.io/docs/languages/python/
- OpenTelemetry Python contrib instrumentations (FastAPI, httpx): https://github.com/open-telemetry/opentelemetry-python-contrib
- Jaeger documentation: https://www.jaegertracing.io/docs/
- Azure Monitor OpenTelemetry for Python: https://learn.microsoft.com/en-us/azure/azure-monitor/app/opentelemetry-enable?tabs=python

---

## Next step

Phase 9 is complete when the checkpoint passes. Phase 10 turns CodeGuardian into a pull-request gate, starting with how GitHub tells you that a PR changed: **[Phase 10 · Skill 1: Webhooks and HMAC](../phase10_pr_gate/phase10_skill1_webhooks_and_hmac.md)**.
