# Phase 10 · Skill 1: Webhooks and HMAC Signatures

> **Where this skill is used in CodeGuardian**
> - **Phase 10** (this phase): `services/orchestrator/webhook.py` (you will build it) implements `POST /webhooks/github`. It verifies `X-Hub-Signature-256` over the raw body, accepts only `pull_request` `opened` / `synchronize` / `reopened`, deduplicates by `X-GitHub-Delivery`, marks the **CodeGuardian AI** check run `in_progress`, queues a PR-mode graph run and answers `202` quickly. Tests go in `tests/test_webhook.py`.
> - **Phase 12**: the GitHub App's webhook URL changes from smee.io to `https://<orchestrator-fqdn>/webhooks/github`, and `WEBHOOK_SECRET` comes from Key Vault through a Container Apps secret reference.
> - **Phase 13**: the webhook-to-result latency (target under 5 minutes) is measured from here.
>
> **Prerequisites:** [00 · Resources setup, §10](../00_resources_setup.md) (GitHub App, webhook secret, smee.io channel), [Phase 7 · Skill 3: FastAPI](../phase07_memory/phase7_skill3_fastapi.md), [Phase 8 · Skill 3: Async Python](../phase08_langgraph/phase8_skill3_async_python.md), [Phase 3 · Skill 4: GitHub REST API](../phase03_mcp_servers/phase3_skill4_github_rest_api.md), [Phase 9 · Skill 3: Service auth and tracing](../phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md).
>
> **Estimated study time:** 8–10 hours (3 h concepts and HMAC labs, 2 h production topics, 3–5 h building and testing the handler with real GitHub deliveries).
>
> **Learning objectives.** By the end you can:
> 1. Explain push versus poll and how webhooks work, including GitHub's delivery semantics.
> 2. Read a GitHub `pull_request` payload and its delivery headers.
> 3. Explain HMAC-SHA256 from first principles, and why the comparison must be constant-time and the hash must cover the **raw** body.
> 4. Protect against replays and duplicates with a delivery-id store.
> 5. Answer fast (`202`) and do the slow work asynchronously.
> 6. Receive real deliveries on your laptop (smee.io or a dev tunnel), and redeliver them from the GitHub UI.
> 7. Write tests for signed, unsigned, tampered and duplicate deliveries.

---

## Why this skill exists

CodeGuardian must scan every pull request when it is opened or updated. How does it find out that a PR changed?

**Option A: poll.** Every minute, ask the GitHub API "what PRs changed since last time?" for every installed repository. This wastes API calls when nothing happens (most minutes), uses up rate limits as you add repositories, and adds up to a minute of delay before a scan starts.

**Option B: push (webhooks).** GitHub calls *you*: when a PR event happens, GitHub sends an HTTP `POST` with a JSON description of the event to a URL you registered. No wasted calls, near-instant reaction.

```
 POLL                                             PUSH (webhook)
 ┌────────────┐  "anything new?"  ┌────────┐      ┌────────┐  POST /webhooks/github   ┌──────────────┐
 │ CodeGuardian│ ───────────────▶ │ GitHub │      │ GitHub │ ───────────────────────▶ │ orchestrator │
 │            │ ◀─────────────── │        │      │        │  {"action": "opened",    │              │
 └────────────┘  "no" (×1000)     └────────┘      │        │   "pull_request": {...}} │              │
                                                  │        │ ◀─────── 202 Accepted ── │              │
                                                  └────────┘                          └──────────────┘
```

Push has a catch: your endpoint is a **public URL that accepts requests from the internet**. Anyone who learns it can send a fake "PR opened" event, or worse, a carefully crafted payload. The orchestrator is the only CodeGuardian service with external ingress (CLAUDE.md rule 9), so this endpoint is the system's front door. You need a way to prove that a request really came from GitHub and was not modified. That is what the **HMAC signature** does. CLAUDE.md rule 10 sets the bar:

> *Verify `X-Hub-Signature-256` over the raw body with `hmac.compare_digest` before parsing. Handle only `pull_request` opened, synchronize and reopened, and deduplicate by delivery id.*

### Mental model: the sealed envelope

Imagine GitHub and CodeGuardian share a secret stamp that nobody else has. GitHub stamps a fingerprint of every letter's exact contents with that secret, and writes the result on the envelope. When a letter arrives, CodeGuardian computes the fingerprint of the contents itself with the same secret stamp and compares. If they match, the letter is from GitHub (only GitHub has the stamp) and nobody changed a single character on the way (any change gives a different fingerprint). If they do not match, the letter goes in the bin unopened.

"Unopened" matters: you check the seal **before** reading (parsing) the letter. Parsing untrusted JSON is itself an attack surface.

---

## Level 1 · Foundations (beginner)

### 1.1 What a webhook delivery looks like on the wire

When someone opens a PR in `codeguardian-sandbox`, GitHub sends something like this to your App's webhook URL:

```
POST /webhooks/github HTTP/1.1
Host: smee.io
User-Agent: GitHub-Hookshot/abc1234
Content-Type: application/json
X-GitHub-Event: pull_request
X-GitHub-Delivery: 72d3162e-cc78-11e3-81ab-4c9367dc0958
X-GitHub-Hook-ID: 292430182
X-GitHub-Hook-Installation-Target-Type: integration
X-GitHub-Hook-Installation-Target-ID: 123456
X-Hub-Signature-256: sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17

{"action":"opened","number":7,"pull_request":{...},"repository":{...},"installation":{"id":4567890},"sender":{...}}
```

The headers you use:

| Header | Meaning | CodeGuardian use |
|---|---|---|
| `X-GitHub-Event` | Event type: `pull_request`, `ping`, `push`, `check_run`, ... | Accept only `pull_request` (and answer `ping`) |
| `X-GitHub-Delivery` | A GUID unique to this delivery | Deduplication key; log correlation |
| `X-Hub-Signature-256` | `sha256=` + hex HMAC-SHA256 of the raw body with your webhook secret | Authenticity and integrity |
| `X-Hub-Signature` | Legacy HMAC-SHA1 version, sent only for compatibility | Ignore it; SHA-1 is deprecated for this |
| `X-GitHub-Hook-ID` | The webhook's id | Diagnostics |
| `User-Agent` | Always starts with `GitHub-Hookshot/` | Never trust it for security: anyone can send it |

### 1.2 The `pull_request` event

The `pull_request` event has an `action` field. Common values: `opened`, `synchronize` (new commits pushed to the PR branch), `reopened`, `closed`, `edited` (title/body changed), `labeled`, `assigned`, `review_requested`, `ready_for_review`, `converted_to_draft`. CodeGuardian scans on exactly three:

| Action | Why scan |
|---|---|
| `opened` | New code to review |
| `synchronize` | The code changed (new head commit), so the old result is stale |
| `reopened` | A closed PR is back; its last result may be old |

Everything else is ignored: an `edited` title does not change code, and scanning on `labeled` would waste tokens. (`ready_for_review` is a judgement call: if you skip draft PRs on `opened`, you must scan on `ready_for_review`. CodeGuardian scans drafts too, so it does not need it.)

The payload fields the orchestrator needs:

```python
payload["action"]  # "opened" | "synchronize" | "reopened" | ...
payload["number"]  # PR number, e.g. 7
payload["pull_request"]["head"]["sha"]  # the commit to scan and attach the check run to
payload["pull_request"]["head"]["ref"]  # branch name of the PR
payload["pull_request"]["base"]["ref"]  # target branch, e.g. "main"
payload["pull_request"]["draft"]  # bool
payload["pull_request"]["user"]["login"]  # PR author (used for the override's separation of duties)
payload["repository"]["full_name"]  # "<owner>/codeguardian-sandbox"
payload["installation"]["id"]  # which App installation to use for API tokens (Skill 2)
payload["sender"]["login"]  # who triggered the event
```

Everything in the payload is **data controlled by other people**: PR titles, branch names and bodies can contain anything, including prompt-injection text (CLAUDE.md rule 4). Use the fields as identifiers, validate them, and never place the PR body into a prompt as instructions.

### 1.3 Hash functions in one page

A **cryptographic hash function** such as SHA-256 turns any input into a fixed-size output (32 bytes, shown as 64 hex characters):

```python
import hashlib

print(hashlib.sha256(b'{"action":"opened"}').hexdigest())
print(hashlib.sha256(b'{"action": "opened"}').hexdigest())  # one extra space
```

Expected output: two completely different 64-character strings. Properties that matter:

- **Deterministic**: same bytes in, same hash out.
- **Avalanche**: changing one bit of input changes about half the output bits.
- **One-way**: you cannot recover the input from the hash.
- **Collision-resistant**: you cannot find two inputs with the same hash.

A plain hash proves integrity only if the attacker cannot recompute it. But anyone can compute SHA-256 of a forged body. You need a **key** that only GitHub and you know.

### 1.4 HMAC: a keyed hash

**HMAC** (Hash-based Message Authentication Code, RFC 2104) combines a secret key with a hash function:

```
HMAC(K, m) = H( (K ⊕ opad) ‖ H( (K ⊕ ipad) ‖ m ) )
```

where `ipad` and `opad` are fixed padding constants, `⊕` is XOR and `‖` is concatenation. You do not need to implement it (Python's `hmac` module does), but notice two things:

1. Without the key, nobody can produce the right MAC for a message, even if they have seen many valid (message, MAC) pairs.
2. The nested construction exists for a reason: the naive `sha256(secret + body)` is vulnerable to **length-extension attacks** with SHA-256, where an attacker who saw one valid MAC can compute a valid MAC for the body with extra bytes appended, without knowing the secret. Always use the real HMAC construction.

In Python:

```python
import hashlib
import hmac

secret = b"lab-secret-not-real"  # placeholder
body = b'{"action":"opened","number":7}'

mac = hmac.new(secret, body, hashlib.sha256).hexdigest()
print("sha256=" + mac)
```

That string is exactly what GitHub sends in `X-Hub-Signature-256` (with your real webhook secret and the real body).

Verification is: compute the expected value yourself and compare.

```python
def verify(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


sig = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
print(verify(secret, body, sig))  # True
print(verify(secret, body + b" ", sig))  # False: body changed
print(verify(b"wrong-secret", body, sig))  # False: wrong key
print(verify(secret, body, None))  # False: unsigned
```

GitHub's documentation gives a known test vector you can use to check your code: with the secret `It's a Secret to Everybody` and the payload `Hello, World!`, the expected signature is `sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17`. Try it:

```python
s = "It's a Secret to Everybody".encode()
print(
    verify(s, b"Hello, World!", "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17")
)  # True
```

### 1.5 Why constant-time comparison

A normal string comparison `a == b` stops at the **first differing character**. Comparing `sha256=aaaa...` with `sha256=7aaa...` returns a tiny bit faster than comparing with `sha256=757a...`. An attacker who sends many guesses and measures response times very precisely can, in principle, learn the correct signature one character at a time. This is a **timing attack**.

`hmac.compare_digest(a, b)` takes the same time regardless of where the strings differ (it depends only on length). It costs nothing, so always use it for comparing secrets, MACs and tokens. Over the internet, network jitter makes the attack hard, but "hard" is not "impossible", and reviewers will flag `==` immediately.

### 1.6 Why the raw body

The signature is computed over **the exact bytes GitHub sent**. If you parse the JSON and re-serialise it, the bytes change:

```python
import json

raw = b'{"action":"opened",  "number":7}'
reserialised = json.dumps(json.loads(raw)).encode()
print(raw)  # b'{"action":"opened",  "number":7}'
print(reserialised)  # b'{"action": "opened", "number": 7}'   different bytes, different HMAC
```

Whitespace, key order, unicode escaping (`é` versus `é`) and number formatting can all change. So the rule is: **read the raw bytes, verify, and only then parse those same bytes.** In FastAPI that means `body = await request.body()` and **not** declaring the payload as a Pydantic body parameter (FastAPI would parse it before your code runs).

The PLAN risk table records this exact pitfall: *Webhook 401: hash the raw body; keep the same secret in GitHub and Key Vault.*

### 1.7 Lab: a minimal verified webhook receiver

In a scratch folder:

```python
# hook_lab.py: run with  uvicorn hook_lab:app --port 8000
import hashlib
import hmac
import json
import os

from fastapi import FastAPI, HTTPException, Request

app = FastAPI()
SECRET = os.environ["WEBHOOK_SECRET"].encode()


@app.post("/webhooks/github")
async def github_webhook(request: Request):
    body = await request.body()  # 1. raw bytes
    sig = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):  # 2. verify first
        raise HTTPException(status_code=401, detail="bad signature")
    payload = json.loads(body)  # 3. parse only now
    return {"event": request.headers.get("X-GitHub-Event"), "action": payload.get("action")}
```

Send it a signed and an unsigned request from PowerShell:

```powershell
$env:WEBHOOK_SECRET = "lab-secret-not-real"
# (start uvicorn in another window with the same env var)

$body = '{"action":"opened","number":7}'
$sig = python -c "import hmac,hashlib,sys; print('sha256='+hmac.new(b'lab-secret-not-real', sys.argv[1].encode(), hashlib.sha256).hexdigest())" $body
Invoke-RestMethod -Method Post http://localhost:8000/webhooks/github -ContentType application/json `
  -Headers @{ "X-GitHub-Event" = "pull_request"; "X-Hub-Signature-256" = $sig } -Body $body
# event: pull_request, action: opened

Invoke-RestMethod -Method Post http://localhost:8000/webhooks/github -ContentType application/json `
  -Headers @{ "X-GitHub-Event" = "pull_request" } -Body $body
# error: 401 bad signature
```

Watch out for PowerShell re-encoding: pass the exact same string to the signer and to `-Body`. If the signed request gets 401, print the bytes your server received (`print(body)`) and compare.

---

## Level 2 · Working knowledge (intermediate)

### 2.1 GitHub's delivery semantics

Understand what GitHub promises, and what it does not:

- **Timeout.** GitHub waits about **10 seconds** for your response. Slower than that and the delivery is marked as failed (your code may still be running, but GitHub has given up).
- **Success** is any `2xx` status. GitHub records the status code and response for each delivery; you can see them under the App's settings → *Advanced* → *Recent Deliveries*.
- **No automatic retries.** GitHub does **not** automatically redeliver failed deliveries. You can redeliver manually from the UI or via the REST API (the "redeliver" endpoints for App and repository webhooks). So your handler must be fast and reliable, and a production system needs a reconciliation mechanism (section 3.4).
- **At-least-once in practice.** Even without automatic retries, you will see the same delivery more than once: manual redeliveries, proxies (smee) reconnecting, or your own infrastructure retrying. A **redelivery carries the same `X-GitHub-Delivery` GUID** as the original, which is what makes delivery-id deduplication work.
- **No ordering guarantee.** A `synchronize` for commit B can arrive before the `synchronize` for commit A if A's delivery was slow. Always act on the payload's `head.sha` and attach results to that SHA; never assume "the latest delivery is the latest commit".
- **The `ping` event.** When you create or edit a webhook, GitHub sends `X-GitHub-Event: ping`. Answer it with `2xx` (after signature verification) so the UI shows the hook as healthy.

### 2.2 Respond fast, work later

A PR scan takes minutes; GitHub waits 10 seconds. So the handler must only do cheap, essential work, hand the job to something else, and return:

```
POST /webhooks/github
  1. read raw body                       ~ 0 ms
  2. verify HMAC          (401 if bad)   < 1 ms
  3. filter event/action  (200/204 ignored)
  4. parse + validate payload fields     < 1 ms
  5. dedup by delivery id (200 duplicate)  1–20 ms (in-memory or Cosmos)
  6. mark check run in_progress           100–500 ms (GitHub API via github-mcp)
  7. enqueue PR-mode graph run            < 10 ms
  8. return 202 Accepted
                         ┌──────────────────────────────────────────┐
                         │ worker: LangGraph PR-mode run (minutes)  │
                         │ scan_diff → validate → report → decide_pr│
                         │ → publish (check run completed + review) │
                         └──────────────────────────────────────────┘
```

`202 Accepted` is the semantically correct status: "I have accepted your request for processing, which is not complete." GitHub treats it as success like any 2xx.

Ways to hand off work, from simplest to most durable:

| Mechanism | How | Survives a crash? | CodeGuardian |
|---|---|---|---|
| FastAPI `BackgroundTasks` | Runs after the response, in the same process | No | Fine for a first version |
| In-process `asyncio.Queue` + worker task | Started in the app's lifespan; bounded queue gives back-pressure | No | **Used in this guide** (clear and testable) |
| Durable queue (Azure Service Bus, Storage Queue) | Handler enqueues a message; a worker consumes it, with retries and dead-lettering | Yes | Production upgrade |
| Workflow with durable checkpointing | The LangGraph checkpointer persists each step; a restarted worker resumes threads | Partly (after the run starts) | Combined with any of the above |

With in-process queues, a container restart loses queued jobs. CodeGuardian's design makes that **fail closed** anyway: the check run stays `in_progress` (or is never created), and branch protection requires the check to succeed, so the PR cannot merge until someone re-runs. That is safe, but annoying; the reconciler in 3.4 fixes the annoyance.

### 2.3 Deduplication and replay protection

Two threats, one tool:

- **Duplicates** (benign): the same delivery processed twice would start two scans, double the LLM cost and post two reviews.
- **Replays** (malicious): an attacker who captured a valid signed delivery could resend it. The signature is still valid, because it covers only the body, and GitHub's signature has **no timestamp**. HTTPS makes capture hard, but logs, proxies and debugging tools are places where full requests leak.

Recording every processed `X-GitHub-Delivery` id and refusing to process an id twice handles both. Design points:

- **Atomic "check and set".** Two identical deliveries arriving at the same moment on two replicas must not both pass. Use an operation that succeeds for exactly one caller: a Cosmos DB `create_item` with `id = delivery_id` (a second create fails with HTTP 409 Conflict), a Redis `SET key value NX EX ttl`, or a SQL insert with a unique constraint.
- **Time to live.** Keep ids for a bounded time (for example 7 days) using Cosmos TTL, so the store does not grow forever. Redeliveries older than the TTL would be processed again; combine with the idempotency below.
- **Undo on failure.** If you record the id and then fail to enqueue the job, delete the record before returning an error, so a manual redelivery can succeed.
- **Business-level idempotency.** Delivery ids prevent the same *delivery* from running twice. Two *different* deliveries can still describe the same work (for example `opened` and a quick `synchronize` to the same SHA, or a redelivery after the TTL). Key scans by `(repo, pr_number, head_sha)` too, and make publishing idempotent per head SHA (Skill 2).

### 2.4 Status codes to return

| Situation | Status | Why |
|---|---|---|
| Missing or invalid signature | `401` | Unauthenticated; do not reveal details |
| Webhook secret not configured on the server | `500` (log loudly) | Misconfiguration; **never** treat as "skip verification" |
| `ping` (signed) | `200` | Keeps GitHub's UI green |
| Other event or ignored action (signed) | `204` or `200` with `{"status": "ignored"}` | Success: GitHub should not show errors for events you deliberately ignore |
| Malformed JSON or missing fields (signed) | `400` | GitHub really sent something you cannot handle; visible in Recent Deliveries |
| Duplicate delivery id | `200` with `{"status": "duplicate"}` | Success, nothing to do |
| Queue full | `503` | Lets you see the failure and redeliver later |
| Accepted | `202` | Work is queued |

Do not return `401` for ignored events: it pollutes GitHub's delivery log with false "failures" and hides real signature problems.

### 2.5 Getting deliveries to your laptop

GitHub must reach your webhook URL over the internet. Your laptop's `localhost:8000` is not reachable. Two good options:

**smee.io** (set up in [00 · Resources setup §10](../00_resources_setup.md)): a public relay. GitHub posts to `https://smee.io/<channel>`; a small client on your laptop holds a connection open and forwards each delivery to your local URL. You have Node 24, so:

```powershell
npx smee-client --url https://smee.io/<your-channel> --target http://localhost:8000/webhooks/github
```

Leave it running. Open or update a PR in `codeguardian-sandbox` and watch the delivery arrive in the smee window and in your orchestrator logs. Caveats: the channel URL is effectively public (anyone with it can watch your deliveries' contents and send you requests, which is one more reason to verify signatures); smee is a development tool, not for production; and because the client re-sends the payload, if signatures fail **only** through smee, compare the received bytes with what GitHub shows in Recent Deliveries and try a dev tunnel instead.

**Microsoft dev tunnels** (or a similar tunnelling tool): exposes your local port at a public HTTPS URL directly, without re-sending payloads.

```powershell
winget install Microsoft.devtunnel     # once
devtunnel user login
devtunnel host -p 8000 --allow-anonymous
```

It prints an `https://<id>-8000.<region>.devtunnels.ms` URL; set the App's webhook URL to that plus `/webhooks/github`. `--allow-anonymous` is required because GitHub cannot sign in to your tunnel; the HMAC signature is your protection. Stop the tunnel when you are not testing.

If you run the orchestrator in Docker Compose (Phase 9), the target is still `http://localhost:8000/webhooks/github` because Compose publishes port 8000 on `127.0.0.1`.

### 2.6 Redelivering from the GitHub UI

GitHub → Settings → Developer settings → GitHub Apps → your App → *Advanced* → **Recent Deliveries**. Each delivery shows the request headers and payload, and your response's status and body. **Redeliver** sends it again with the same delivery id. This is the best debugging tool you have:

- Fix a bug, redeliver, and see the new response, without creating new PRs.
- Confirm deduplication: the redelivery should get `200 duplicate` (unless the original failed before the id was recorded).
- Copy a real payload into a test fixture (`tests/fixtures/pr_opened.json`), after removing anything sensitive.

During development you will often want to re-run a duplicate. With the in-memory store, restart the orchestrator; with Cosmos, delete the delivery document. Do not add a "skip dedup" flag that could reach production.

---

## Level 3 · Production depth (advanced)

### 3.1 The order of operations is a security property

```
raw body → verify signature → filter event → parse JSON → validate fields → dedup → side effects
```

Each step only runs if the previous one passed. Moving parsing before verification lets unauthenticated attackers reach your JSON parser (denial-of-service with huge or deeply nested documents, parser bugs). Moving dedup before verification lets attackers fill your dedup store with fake ids (and pre-block real deliveries if they can guess GUIDs). Moving side effects (check run creation) before verification lets anyone make your App call GitHub.

### 3.2 Hardening the endpoint

- **Body size limit.** GitHub caps payloads at 25 MB. Reject larger requests before reading them all (check `Content-Length`, or limit at the ingress). PR payloads are usually tens of kilobytes.
- **Secret handling.** The webhook secret is a shared secret like a password: high entropy (32 random bytes, generated with `secrets.token_hex(32)`), stored in Key Vault in Azure, in your gitignored `.env` locally, never logged. `common/config.py` holds it as `SecretStr`, so it does not appear in `repr()` or accidental logs.
- **Secret rotation.** GitHub has one secret per webhook. To rotate without dropping deliveries, accept **two** secrets for a short window: deploy the orchestrator with both the old and the new secret (verify against either), change the secret in GitHub, then remove the old one from the orchestrator.
- **Fail closed on misconfiguration.** If `WEBHOOK_SECRET` is empty, every request must fail. An `if secret:` guard that skips verification when the secret is missing is the classic bug: one missing Key Vault reference and your gate accepts forged events.
- **Do not leak.** Return a generic `401` body. Log the delivery id and the reason (`missing signature` versus `mismatch`), never the expected signature or the secret.
- **IP allow-listing** (optional). GitHub publishes its webhook source IP ranges through the `GET /meta` API (`hooks` field). You can restrict ingress to those ranges as an additional layer, but they change, and the HMAC check is the real control.
- **Rate limiting.** An attacker can still flood the endpoint with unsigned requests. HMAC rejection is cheap, but put sensible request limits at the ingress.

### 3.3 Failure modes and what the user sees

| Failure | What GitHub/user sees | CodeGuardian behaviour |
|---|---|---|
| Orchestrator down | Delivery failed in Recent Deliveries; no check run | PR cannot merge (required check missing): fail closed |
| Handler crashes after dedup, before enqueue | `500`; id removed by the undo path | Redelivery works |
| Worker crashes mid-scan | Check run stuck `in_progress` | Global timeout + reconciler marks it `failure` with a reason |
| GitHub API down when marking `in_progress` | Handler logs, still enqueues | Worker creates or updates the check run later |
| Duplicate delivery | `200 duplicate` | No second scan |
| Out-of-order `synchronize` | Two scans for two SHAs | Each result is attached to its own SHA; only the head SHA's check counts for merging |

That last row is subtle and important: **check runs are attached to a commit SHA**, and branch protection looks at the check on the PR's current head commit. An old commit's result cannot unblock a newer commit. That makes out-of-order delivery harmless for correctness.

### 3.4 Reconciliation

Because GitHub does not retry, a robust gate adds a periodic job (for example every 10 minutes) that:

1. lists open PRs for each installation,
2. checks whether the head SHA has a `CodeGuardian AI` check run,
3. creates and queues a scan for any head SHA without one, and marks check runs stuck `in_progress` longer than the global timeout as `completed / failure` with "timed out, re-run required".

You can implement this as a scheduled Container Apps job in Phase 12. For the capstone, document it as a known gap if you do not build it.

### 3.5 Observability

Log one structured line per delivery: delivery id, event, action, repo, PR number, head SHA, outcome (`accepted`, `ignored`, `duplicate`, `401`, `400`) and duration. Generate the `scan_id` in the handler and log it, store it as the check run's `external_id` (Skill 2), set `scan_id_var` for the background job and propagate the trace context into it (see the interview answer on async hops in the [Phase 9 · Skill 3](../phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md) guide). A spike in `401`s means either an attack or a secret mismatch after a deployment; alert on it (Phase 13).

### 3.6 Testing

A webhook handler is easy to test thoroughly because its inputs are just bytes and headers. The minimum set, from the `pr-gate-policy` skill:

- signed delivery accepted (`202`) and the job is enqueued exactly once;
- unsigned delivery rejected (`401`), nothing enqueued;
- tampered body (valid signature for a different body) rejected;
- wrong secret rejected;
- duplicate delivery id ignored (`200 duplicate`), enqueued once in total;
- ignored events and actions return 2xx and enqueue nothing;
- `ping` returns 200;
- missing server secret returns 500 and enqueues nothing;
- the signature is checked before parsing: a request with an invalid signature **and** invalid JSON returns `401`, not `400`.

---

## Level 4 · Applying it in CodeGuardian

### 4.1 Design

```
services/orchestrator/
  main.py         FastAPI app; includes webhook.router; lifespan starts the PR job worker
  webhook.py      POST /webhooks/github  (this guide)
  dedup.py        DeliveryStore protocol + InMemoryDeliveryStore + CosmosDeliveryStore
  pr_jobs.py      PRJob model, bounded asyncio queue, worker that runs the PR-mode graph
tests/
  test_webhook.py
  fixtures/pr_opened.json
```

The handler does not call GitHub directly. CLAUDE.md rule 9 says GitHub writes go through `github-mcp` only, so the "mark in progress" step calls the github-mcp tool `create_check_run` (Skill 2 builds that tool). The handler receives it through a small interface so tests can fake it.

### 4.2 `services/orchestrator/dedup.py` (you will build this)

```python
"""Delivery-id deduplication: atomic 'first time seen?' with undo."""

from __future__ import annotations

import time
from typing import Protocol

from azure.cosmos import exceptions as cosmos_exceptions


class DeliveryStore(Protocol):
    async def first_time(self, delivery_id: str) -> bool: ...
    async def forget(self, delivery_id: str) -> None: ...


class InMemoryDeliveryStore:
    """Single-replica only. Good for local runs and tests."""

    def __init__(self, ttl_s: int = 7 * 24 * 3600) -> None:
        self._seen: dict[str, float] = {}
        self._ttl = ttl_s

    async def first_time(self, delivery_id: str) -> bool:
        now = time.monotonic()
        self._seen = {k: v for k, v in self._seen.items() if now - v < self._ttl}
        if delivery_id in self._seen:
            return False
        self._seen[delivery_id] = now  # no await between check and set: atomic within one event loop
        return True

    async def forget(self, delivery_id: str) -> None:
        self._seen.pop(delivery_id, None)


class CosmosDeliveryStore:
    """Multi-replica safe. Container 'deliveries', partition key /id, default TTL enabled (e.g. 7 days)."""

    def __init__(self, container) -> None:  # azure.cosmos.aio ContainerProxy
        self._c = container

    async def first_time(self, delivery_id: str) -> bool:
        try:
            await self._c.create_item({"id": delivery_id, "received_at": int(time.time())})
            return True
        except cosmos_exceptions.CosmosResourceExistsError:  # HTTP 409: someone recorded it first
            return False

    async def forget(self, delivery_id: str) -> None:
        try:
            await self._c.delete_item(delivery_id, partition_key=delivery_id)
        except cosmos_exceptions.CosmosResourceNotFoundError:
            pass
```

Create the `deliveries` container with partition key `/id` and a default TTL (for example 604800 seconds) alongside the Phase 7 containers. Use the async Cosmos client from `azure.cosmos.aio` and the credential logic in `common/azure_clients.py`.

### 4.3 `services/orchestrator/pr_jobs.py` (you will build this)

```python
"""PR-mode jobs: a bounded in-process queue and a worker that runs the LangGraph PR graph."""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel, Field

from common.logging import scan_id_var

log = logging.getLogger("orchestrator.pr_jobs")


class PRJob(BaseModel):
    scan_id: str
    delivery_id: str
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    pr_number: int = Field(ge=1)
    head_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    base_ref: str
    installation_id: int
    author: str
    check_run_id: int | None = None


class QueueFull(Exception):
    pass


class PRJobQueue:
    def __init__(self, maxsize: int = 100) -> None:
        self._q: asyncio.Queue[PRJob] = asyncio.Queue(maxsize=maxsize)

    def put(self, job: PRJob) -> None:
        try:
            self._q.put_nowait(job)
        except asyncio.QueueFull:
            raise QueueFull from None

    async def worker(self, run_pr_graph) -> None:
        """Run forever: one PR job at a time (start several workers for parallelism)."""
        while True:
            job = await self._q.get()
            token = scan_id_var.set(job.scan_id)
            try:
                await run_pr_graph(job)  # Phase 8 graph in mode="pr"; it handles fail-closed publishing
            except Exception:
                log.exception("PR job crashed; the graph's fail path or the reconciler must close the check")
            finally:
                scan_id_var.reset(token)
                self._q.task_done()
```

In `services/orchestrator/main.py`, start the worker in the lifespan:

```python
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pr_queue = PRJobQueue()
    app.state.delivery_store = InMemoryDeliveryStore()  # CosmosDeliveryStore(...) in Azure
    app.state.checks = GithubMcpChecks(get_settings().github_mcp_url)  # Skill 2
    workers = [asyncio.create_task(app.state.pr_queue.worker(run_pr_graph)) for _ in range(2)]
    yield
    for w in workers:
        w.cancel()


app = FastAPI(lifespan=lifespan)
app.include_router(webhook.router)
```

`run_pr_graph(job)` builds the initial `ScanState` (`mode="pr"`, `scan_id`, `repo`, `ref=head_sha`, ...) and invokes the compiled graph with `thread_id` derived from the PR and head SHA (Skill 3 explains why). The graph's `fail` node publishes a failing check run, so even a scan error ends as a visible BLOCK.

### 4.4 `services/orchestrator/webhook.py` (you will build this)

```python
"""POST /webhooks/github: verify HMAC on the raw body FIRST, filter, dedup, mark in progress, enqueue, 202."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from typing import Protocol

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from common.config import get_settings
from services.orchestrator.pr_jobs import PRJob, QueueFull

log = logging.getLogger("orchestrator.webhook")
router = APIRouter()

HANDLED_ACTIONS = frozenset({"opened", "synchronize", "reopened"})
MAX_BODY_BYTES = 5 * 1024 * 1024  # PR payloads are small; GitHub's hard cap is 25 MB
CHECK_NAME = "CodeGuardian AI"


class Checks(Protocol):
    async def create_in_progress(
        self, *, repo: str, head_sha: str, installation_id: int, external_id: str
    ) -> int | None: ...


def signature_is_valid(secrets: list[bytes], body: bytes, header: str | None) -> bool:
    """True if `header` is a valid sha256 HMAC of `body` under any configured secret (rotation)."""
    if not header or not header.startswith("sha256="):
        return False
    for secret in secrets:
        expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, header):
            return True
    return False


def _configured_secrets() -> list[bytes]:
    s = get_settings()
    values = []
    if s.webhook_secret is not None and s.webhook_secret.get_secret_value():
        values.append(s.webhook_secret.get_secret_value().encode())
    # Optional during rotation (you may add WEBHOOK_SECRET_PREVIOUS to Settings):
    prev = getattr(s, "webhook_secret_previous", None)
    if prev is not None and prev.get_secret_value():
        values.append(prev.get_secret_value().encode())
    return values


@router.post("/webhooks/github")
async def github_webhook(request: Request) -> Response:
    delivery_id = request.headers.get("X-GitHub-Delivery", "")
    event = request.headers.get("X-GitHub-Event", "")

    # 0. Cheap size guard before reading the body
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return JSONResponse({"error": "payload too large"}, status_code=413)

    # 1. Raw body, 2. verify signature BEFORE parsing anything
    body = await request.body()
    secrets = _configured_secrets()
    if not secrets:
        log.error("WEBHOOK_SECRET is not configured: rejecting delivery %s", delivery_id)
        return JSONResponse({"error": "server misconfigured"}, status_code=500)  # fail closed
    if not signature_is_valid(secrets, body, request.headers.get("X-Hub-Signature-256")):
        log.warning("401 webhook delivery=%s event=%s: bad or missing signature", delivery_id, event)
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    # 3. Filter events (signed, so 2xx for things we deliberately ignore)
    if event == "ping":
        return JSONResponse({"status": "pong"})
    if event != "pull_request":
        return JSONResponse({"status": "ignored", "reason": "event"}, status_code=200)

    # 4. Parse and validate the fields we use
    try:
        payload = json.loads(body)
        action = payload["action"]
        if action not in HANDLED_ACTIONS:
            return JSONResponse({"status": "ignored", "reason": "action"}, status_code=200)
        pr = payload["pull_request"]
        scan_id = f"pr-{uuid.uuid4().hex[:12]}"
        job = PRJob(
            scan_id=scan_id,
            delivery_id=delivery_id,
            repo=payload["repository"]["full_name"],
            pr_number=payload["number"],
            head_sha=pr["head"]["sha"],
            base_ref=pr["base"]["ref"],
            installation_id=payload["installation"]["id"],
            author=pr["user"]["login"],
        )
    except (
        ValueError,
        KeyError,
        TypeError,
    ) as exc:  # json errors and pydantic ValidationError are ValueErrors
        log.warning("400 webhook delivery=%s: malformed payload (%s)", delivery_id, type(exc).__name__)
        return JSONResponse({"error": "malformed payload"}, status_code=400)

    if not delivery_id:
        return JSONResponse({"error": "missing delivery id"}, status_code=400)

    # 5. Deduplicate (atomic)
    store = request.app.state.delivery_store
    if not await store.first_time(delivery_id):
        log.info("duplicate webhook delivery=%s ignored", delivery_id)
        return JSONResponse({"status": "duplicate"}, status_code=200)

    # 6. Mark the check run in progress (best effort: the worker will create it if this fails)
    try:
        job.check_run_id = await request.app.state.checks.create_in_progress(
            repo=job.repo, head_sha=job.head_sha, installation_id=job.installation_id, external_id=scan_id
        )
    except Exception:
        log.exception(
            "could not create in_progress check run for %s@%s; worker will retry", job.repo, job.head_sha
        )

    # 7. Enqueue; undo the dedup record if we cannot
    try:
        request.app.state.pr_queue.put(job)
    except QueueFull:
        await store.forget(delivery_id)
        log.error("PR queue full; delivery %s not accepted", delivery_id)
        return JSONResponse({"error": "busy, redeliver later"}, status_code=503)

    log.info(
        "accepted delivery=%s %s#%d@%s action=%s scan_id=%s",
        delivery_id,
        job.repo,
        job.pr_number,
        job.head_sha[:7],
        action,
        scan_id,
    )
    # 8. Answer quickly
    return JSONResponse({"status": "accepted", "scan_id": scan_id}, status_code=202)
```

Compare with the illustrative snippet in the project document: the core (raw body, `compare_digest`, filter by event and action, return quickly) is the same; this version adds fail-closed handling of a missing secret, explicit status codes, field validation, deduplication with undo, the in-progress check run and a bounded queue.

Notes on the choices:

- `scan_id` is generated here, not taken from the payload, and becomes the check run's `external_id`. It ties the GitHub UI, logs, traces and Cosmos records together.
- The dedup happens **after** parsing so that only well-formed, signed PR events take a slot in the store, and **before** any side effect.
- `head_sha` is validated as a full 40-character SHA, `repo` as `owner/name`: they flow into API URLs and file paths, so they are validated like any untrusted input.

### 4.5 `tests/test_webhook.py` (you will build this)

```python
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common.config import get_settings
from services.orchestrator import webhook
from services.orchestrator.dedup import InMemoryDeliveryStore
from services.orchestrator.pr_jobs import PRJobQueue

SECRET = "test-webhook-secret"  # test value only
FIXTURE = Path(__file__).parent / "fixtures" / "pr_opened.json"


class FakeChecks:
    def __init__(self):
        self.calls = []

    async def create_in_progress(self, **kw):
        self.calls.append(kw)
        return 101


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    get_settings.cache_clear()
    a = FastAPI()
    a.include_router(webhook.router)
    a.state.delivery_store = InMemoryDeliveryStore()
    a.state.pr_queue = PRJobQueue()
    a.state.checks = FakeChecks()
    yield a
    get_settings.cache_clear()


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def post(client, body: bytes, *, sig: str | None, event="pull_request", delivery="d-1"):
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "Content-Type": "application/json"}
    if sig is not None:
        headers["X-Hub-Signature-256"] = sig
    return client.post("/webhooks/github", content=body, headers=headers)


def pr_body(action="opened") -> bytes:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["action"] = action
    return json.dumps(payload).encode()


def queued(app) -> int:
    return app.state.pr_queue._q.qsize()


def test_signed_delivery_is_accepted_and_queued_once(app):
    body = pr_body()
    r = post(TestClient(app), body, sig=sign(body))
    assert r.status_code == 202
    assert queued(app) == 1
    assert app.state.checks.calls[0]["external_id"] == r.json()["scan_id"]


def test_unsigned_delivery_is_rejected(app):
    r = post(TestClient(app), pr_body(), sig=None)
    assert r.status_code == 401 and queued(app) == 0


def test_tampered_body_is_rejected(app):
    body = pr_body()
    tampered = body.replace(b'"opened"', b'"reopened"')
    r = post(TestClient(app), tampered, sig=sign(body))
    assert r.status_code == 401 and queued(app) == 0


def test_wrong_secret_is_rejected(app):
    body = pr_body()
    assert post(TestClient(app), body, sig=sign(body, "other-secret")).status_code == 401


def test_signature_checked_before_parsing(app):
    assert post(TestClient(app), b"{not json", sig="sha256=" + "0" * 64).status_code == 401


def test_duplicate_delivery_is_ignored(app):
    c, body = TestClient(app), pr_body()
    assert post(c, body, sig=sign(body), delivery="same").status_code == 202
    r = post(c, body, sig=sign(body), delivery="same")
    assert r.status_code == 200 and r.json()["status"] == "duplicate"
    assert queued(app) == 1


@pytest.mark.parametrize("action", ["closed", "edited", "labeled"])
def test_ignored_actions(app, action):
    body = pr_body(action)
    r = post(TestClient(app), body, sig=sign(body))
    assert r.status_code == 200 and queued(app) == 0


def test_other_events_and_ping(app):
    c = TestClient(app)
    body = b'{"zen": "Keep it logically awesome."}'
    assert post(c, body, sig=sign(body), event="ping").json()["status"] == "pong"
    assert post(c, body, sig=sign(body), event="push", delivery="d-2").json()["status"] == "ignored"


def test_missing_server_secret_fails_closed(app, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    body = pr_body()
    r = post(TestClient(app), body, sig=sign(body))
    assert r.status_code == 500 and queued(app) == 0
```

For `tests/fixtures/pr_opened.json`, copy a real delivery payload from *Recent Deliveries* (it contains nothing secret, but trim it to the fields you use and replace real names with placeholders), or write a minimal one:

```json
{
  "action": "opened",
  "number": 7,
  "pull_request": {
    "head": {"sha": "0123456789abcdef0123456789abcdef01234567", "ref": "feature/login"},
    "base": {"ref": "main"},
    "draft": false,
    "user": {"login": "dev-alice"}
  },
  "repository": {"full_name": "example-org/codeguardian-sandbox"},
  "installation": {"id": 4567890},
  "sender": {"login": "dev-alice"}
}
```

Run `pytest tests/test_webhook.py -q`.

### 4.6 End-to-end with GitHub

1. Make sure `.env` has `WEBHOOK_SECRET` (the same value as in the App), `GITHUB_APP_ID` and `GITHUB_PRIVATE_KEY_PATH` (needed by github-mcp in Skill 2).
2. Start the stack (`docker compose up -d --build --wait`) or just the orchestrator on Windows (`uvicorn services.orchestrator.main:app --port 8000`).
3. Start the relay: `npx smee-client --url https://smee.io/<channel> --target http://localhost:8000/webhooks/github`.
4. In `codeguardian-sandbox`, create a branch, change a file, open a PR.
5. Check: the orchestrator log shows `accepted delivery=...`; GitHub's *Recent Deliveries* shows `202`; the PR's *Checks* tab shows **CodeGuardian AI** in progress (once Skill 2's github-mcp tool exists).
6. Redeliver the same delivery from the UI: you get `200 {"status": "duplicate"}`.
7. Temporarily put a wrong `WEBHOOK_SECRET` in `.env`, restart, redeliver: `401`. This is the exact symptom of a Key Vault/GitHub secret mismatch in Phase 12. Restore the secret.

---

## Hands-on exercises

### Exercise 1 (warm-up): the GitHub test vector

**Goal:** write `signature_is_valid` from memory and check it against GitHub's documented example (secret `It's a Secret to Everybody`, payload `Hello, World!`).

**You're done when** the documented signature verifies, and changing one character of the payload or secret makes it fail.

<details><summary>Solution sketch</summary>

See section 1.4. The expected header is `sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17`. Make sure you encode the strings to bytes with UTF-8.
</details>

### Exercise 2: see the raw-body bug

**Goal:** write a deliberately broken handler that declares `payload: dict` as a FastAPI body parameter and signs `json.dumps(payload)`. Send it a signed request whose body has extra spaces.

**You're done when** you see the broken handler return 401 for a genuinely signed request, and can explain why in one sentence.

<details><summary>Solution sketch</summary>

FastAPI parses the body into a dict; `json.dumps` produces different bytes (spacing, escaping, possibly key order), so the HMAC differs. The correct handler signs `await request.body()`.
</details>

### Exercise 3: timing intuition

**Goal:** measure with `timeit` the time of `a == b` for two 71-character strings differing at position 8 versus position 70, and the same for `hmac.compare_digest`.

**You're done when** you can show a (tiny) difference for `==` and none for `compare_digest`, and explain why the effect is still a risk over many requests.

<details><summary>Solution sketch</summary>

Run millions of iterations to see nanosecond-scale differences for `==`. Statistical attacks average out network noise over many samples. `compare_digest` removes the signal entirely, so there is nothing to average.
</details>

### Exercise 4: dedup under concurrency

**Goal:** write an async test that calls `InMemoryDeliveryStore.first_time("x")` 50 times concurrently with `asyncio.gather` and asserts exactly one `True`. Then write a deliberately broken store that `await asyncio.sleep(0)` between the check and the set, and watch the test fail.

**You're done when** you can explain why the Cosmos version uses `create_item` and a 409 instead of "read, then write".

<details><summary>Solution sketch</summary>

An `await` between check and set lets other coroutines run in between, so several see "not seen". Across replicas there is no shared event loop at all; only an atomic operation in the database (unique `id` → 409) guarantees one winner.
</details>

### Exercise 5 (project): build and test the handler

**Goal:** implement `dedup.py`, `pr_jobs.py` and `webhook.py`, and make all tests in 4.5 pass.

**You're done when** `pytest tests/test_webhook.py -q` is green and `ruff check services/orchestrator` is clean.

<details><summary>Solution sketch</summary>

Follow Level 4. A common failure: `get_settings()` is cached with `lru_cache`, so tests that change `WEBHOOK_SECRET` must call `get_settings.cache_clear()`.
</details>

### Exercise 6 (project): real deliveries through smee

**Goal:** receive a real `pull_request` `opened` delivery from `codeguardian-sandbox` on your laptop and get a `202`.

**You're done when** Recent Deliveries shows `202` for `opened` and `synchronize` (push a second commit), `200 duplicate` for a redelivery, and `200 ignored` after you edit the PR title.

<details><summary>Solution sketch</summary>

If you get 401: confirm `.env` and the App use exactly the same secret (no trailing spaces or quotes), restart the orchestrator after changing `.env` (settings are cached), and check whether smee altered the body by comparing with the payload shown in Recent Deliveries. Try a dev tunnel to rule smee out.
</details>

### Exercise 7 (stretch): secret rotation without downtime

**Goal:** add `webhook_secret_previous: SecretStr | None = None` to `Settings` and prove with a test that deliveries signed with either secret are accepted, then that removing the previous secret rejects old signatures.

**You're done when** you can write the 3-step rotation runbook (deploy both, switch GitHub, remove old).

<details><summary>Solution sketch</summary>

`signature_is_valid` already loops over a list of secrets. The runbook: (1) put the new secret in Key Vault as `webhook-secret` and the current one as `webhook-secret-previous`, redeploy; (2) change the secret in the GitHub App settings; (3) after confirming 202s, remove `webhook-secret-previous` and redeploy.
</details>

---

## Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every real delivery gets 401 | Secret mismatch between GitHub and `.env`/Key Vault, or a trailing newline/space in the stored secret | Re-enter the secret in both places; strip whitespace; restart (settings are cached) |
| Signed test requests pass, real ones fail | Handler hashes re-serialised JSON | Hash `await request.body()` |
| 401 only through smee | The relay re-sent a body that differs from the original bytes | Compare bytes; use a dev tunnel |
| GitHub shows "timed out" but your logs show success | Handler did the scan (or slow I/O) before responding | Enqueue and return 202; keep the handler under a second or two |
| Two scans for one PR event | No dedup, or non-atomic dedup across replicas | Atomic store (Cosmos `create_item`, 409) |
| Redelivery after a crash is ignored as duplicate | Id recorded but job never enqueued | Undo (`forget`) on enqueue failure |
| `400` for every delivery | Reading fields from the wrong place (`payload["pull_request"]["number"]` vs `payload["number"]`) or strict validation too strict | Compare with a real payload from Recent Deliveries |
| Check run never appears | Check creation failed (Skill 2 credentials) and the worker never retried | Log the error; create in the worker if `check_run_id` is `None` |
| Results appear on an old commit | Acting on "latest delivery" rather than `head.sha` | Always attach to the payload's `head.sha` |
| Webhook accepted with empty secret | `if secret:` guard skipping verification | Fail closed with 500 when the secret is missing |
| Many 401s in logs from random IPs | Public endpoint being probed | Expected; keep 401s cheap, consider ingress rate limits and alerting |

---

## Self-check quiz

1. What are two disadvantages of polling compared with webhooks?
2. Which three `pull_request` actions does CodeGuardian handle, and why not `edited`?
3. What does `X-GitHub-Delivery` contain, and what is it used for?
4. Why is `sha256(secret + body)` not a safe replacement for HMAC?
5. Why must the HMAC be computed over the raw body?
6. What does `hmac.compare_digest` protect against?
7. Does GitHub automatically retry a failed delivery?
8. What status should the handler return for a signed `push` event, and why not 401?
9. Why must the handler verify the signature before parsing JSON?
10. How does delivery-id deduplication protect against replay attacks, given that GitHub signatures have no timestamp?
11. What happens to a PR if the orchestrator is down when GitHub sends the webhook, and why is that acceptable?
12. Why is the dedup record removed when enqueueing fails?
13. What should happen if `WEBHOOK_SECRET` is not configured?

<details><summary>Answers</summary>

1. Wasted API calls and rate limit when nothing changed; added latency (up to the poll interval); it scales badly with the number of repositories.
2. `opened`, `synchronize`, `reopened`. `edited` changes only title/body, not code, so a scan would waste tokens.
3. A GUID unique to the delivery (redeliveries keep it). Used as the deduplication key and for log correlation.
4. With Merkle–Damgård hashes like SHA-256, it is vulnerable to length-extension attacks: an attacker can append data and compute a valid tag without the secret. HMAC's nested construction prevents this.
5. Parsing and re-serialising changes bytes (whitespace, escaping, ordering), producing a different HMAC, and GitHub signed the exact bytes it sent.
6. Timing attacks that learn the correct signature from how long comparisons take.
7. No. Failed deliveries must be redelivered manually or via the API, or recovered by your own reconciliation.
8. A 2xx (200 or 204, "ignored"). It is a genuine, signed delivery that you deliberately ignore; 401 would show as a failure in GitHub and hide real authentication problems.
9. So unauthenticated requests never reach the JSON parser or any later logic (denial of service, parser bugs, dedup pollution, side effects).
10. A replayed delivery has the same delivery id; the store refuses ids it has seen (within its TTL), so the replay is ignored. Business idempotency by head SHA covers longer windows.
11. No check run is created, so the required `CodeGuardian AI` status check never succeeds and the PR cannot merge: fail closed. A reconciler or a new push recovers.
12. So a later redelivery of the same delivery id is not mistaken for a duplicate and can be processed.
13. Reject every delivery (500) and log an error. Never skip verification.
</details>

---

## Interview / design-review questions

**Q1. Walk me through everything that happens between a developer pushing a commit and the CodeGuardian check turning red, and where it could silently go wrong.**

<details><summary>Model answer</summary>

Push → GitHub emits `pull_request.synchronize` → POSTs to the orchestrator (through smee locally, directly in Azure) → handler reads raw body, verifies HMAC, filters, validates fields, dedups by delivery id, asks github-mcp to create the check run `in_progress` on `head.sha`, enqueues a PR job, returns 202 → worker runs the PR-mode LangGraph: scanner `scan_diff`, validator, report, report-validator, `decide_pr` (deterministic policy) → `publish` updates the check run to `completed/failure` with annotations and submits `REQUEST_CHANGES`. Silent failure points: the delivery never arrives (no retry from GitHub; mitigated by required checks + reconciler), signature mismatch after a secret change (401 spike alert), in-memory queue lost on restart (check stuck in progress; global timeout + reconciler), results attached to the wrong SHA (always use `head.sha`), and duplicate processing (atomic dedup + idempotent publish). Every failure path ends with the PR not mergeable, never with a false approval.
</details>

**Q2. Why not do the whole scan inside the webhook request and return the result?**

<details><summary>Model answer</summary>

GitHub waits only about 10 seconds; scans take minutes, so the delivery would be marked failed and might be redelivered, causing duplicate work. Holding long requests also ties up connections and worker capacity at the ingress, couples GitHub's retry behaviour to scan duration, and makes the endpoint an easy denial-of-service target. Accept-then-process (202 + queue) decouples receipt from processing, lets you apply back-pressure and durable retries, and keeps the public endpoint cheap.
</details>

**Q3. How would you make webhook processing survive orchestrator restarts and scale to several replicas?**

<details><summary>Model answer</summary>

Replace the in-process queue with a durable queue (Azure Service Bus with sessions keyed by PR, or Storage Queues) and move dedup to a shared atomic store (Cosmos `create_item` on delivery id, with TTL). Workers consume messages with peek-lock, complete them only after the graph run finished (or reached a durable checkpoint), and failed messages go to a dead-letter queue that triggers a failing check run. Make publishing idempotent by `(repo, pr, head_sha)`. Use the LangGraph checkpointer so a resumed worker continues a thread instead of restarting. Add the reconciler for deliveries that never arrived. With KEDA-based scaling in Container Apps, workers can scale on queue length.
</details>

**Q4. An auditor asks how you know a given scan was triggered by GitHub and not by an attacker. What evidence do you have?**

<details><summary>Model answer</summary>

Every accepted job passed HMAC verification with a secret held only by GitHub and Key Vault; the log line for acceptance records the delivery id, event, repo, PR, head SHA and the generated scan id, and GitHub's own delivery log for the App shows the same delivery id and our 202 response, so the two records can be matched. The check run's `external_id` links GitHub's UI to the scan id and to traces and Cosmos records. Access to the secret is controlled by Key Vault RBAC and audited in Key Vault logs. If stronger guarantees are required, add IP allow-listing to GitHub's published hook ranges.
</details>

**Q5. The team wants to add `/codeguardian rescan` comments on PRs. What changes and what new risks appear?**

<details><summary>Model answer</summary>

It needs a new event (`issue_comment`), so CLAUDE.md rule 10's event allow-list changes deliberately, with tests. Comments are written by any user who can comment, possibly on public repositories, so you must authorise the commenter (check their repository permission through the API) and rate-limit per PR to avoid cost abuse. The comment text is untrusted and must be matched exactly against a fixed command grammar, never passed to an LLM. The rescan must still target the PR's current head SHA, dedup on delivery id, and publish idempotently. A safer alternative is the Checks API's "Re-run" button (`check_run.rerequested` event), which GitHub only offers to users with write access.
</details>

---

## Glossary

| Term | Meaning |
|---|---|
| Webhook | An HTTP callback: the provider POSTs an event to a URL you registered |
| Push vs poll | Provider notifies you vs you repeatedly ask for changes |
| Delivery | One attempt by GitHub to send one event to one webhook URL |
| `X-GitHub-Delivery` | GUID identifying a delivery; unchanged on redelivery |
| `X-GitHub-Event` | The event type (`pull_request`, `ping`, ...) |
| `X-Hub-Signature-256` | `sha256=` + HMAC-SHA256 of the raw body with the webhook secret |
| Hash function | One-way function mapping input to a fixed-size digest |
| HMAC | Keyed hash construction that authenticates a message with a shared secret |
| Length-extension attack | Forging `H(secret‖m‖extra)` from `H(secret‖m)`; HMAC prevents it |
| Constant-time comparison | Comparison whose duration does not depend on where inputs differ |
| Timing attack | Inferring secrets from how long operations take |
| Raw body | The exact bytes received, before any parsing |
| Replay attack | Re-sending a captured valid request |
| Deduplication | Ensuring each delivery is processed at most once |
| Idempotency | Repeating an operation has the same effect as doing it once |
| 202 Accepted | HTTP status meaning "accepted for processing, not finished" |
| smee.io | Public relay that forwards webhooks to a local client |
| Dev tunnel | A public HTTPS URL forwarding to a local port |
| Reconciler | Periodic job that repairs state missed by event delivery |

---

## Further reading

- GitHub Docs, About webhooks: https://docs.github.com/en/webhooks/about-webhooks
- Validating webhook deliveries: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
- Webhook events and payloads (`pull_request`): https://docs.github.com/en/webhooks/webhook-events-and-payloads#pull_request
- Best practices for using webhooks: https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks
- Handling failed webhook deliveries and redelivery: https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries
- Testing webhooks (including redelivery): https://docs.github.com/en/webhooks/testing-and-troubleshooting-webhooks/testing-webhooks
- Python `hmac` module: https://docs.python.org/3/library/hmac.html
- Python `hashlib` module: https://docs.python.org/3/library/hashlib.html
- RFC 2104, HMAC: https://datatracker.ietf.org/doc/html/rfc2104
- FastAPI, using the Request directly: https://fastapi.tiangolo.com/advanced/using-request-directly/
- Microsoft dev tunnels: https://learn.microsoft.com/en-us/azure/developer/dev-tunnels/overview
- Azure Cosmos DB time to live: https://learn.microsoft.com/en-us/azure/cosmos-db/nosql/time-to-live

---

## Next step

The webhook can now start a PR scan. Next you learn how CodeGuardian authenticates as a GitHub App and reports results through check runs and reviews: **[Phase 10 · Skill 2: GitHub Apps, Checks and Reviews](phase10_skill2_github_apps_checks_reviews.md)**.
