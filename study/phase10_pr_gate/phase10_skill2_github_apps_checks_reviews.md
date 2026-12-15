# Phase 10 · Skill 2: GitHub Apps, Checks and Reviews

> **Where this skill is used in CodeGuardian**
> - **Phase 10** (this phase): `mcp_servers/github_mcp/` is the **only** component that writes to GitHub (CLAUDE.md rule 9). You will add `github_app.py` (App JWT → installation token, with caching) and `github_api.py` (check runs, annotations, reviews, PR files and diff), and expose them as MCP tools `get_pr_files`, `get_pr_diff`, `create_check_run`, `update_check_run`, `submit_review`, `post_comment` in `server.py`. The orchestrator's webhook (`services/orchestrator/webhook.py`) and the pr-gate agent (`services/pr_gate_agent/`) call those tools. Branch protection on `main` in `codeguardian-sandbox` requires the **`CodeGuardian AI`** check.
> - **Phase 12**: the App private key comes from Key Vault (`github-private-key` secret → `GITHUB_PRIVATE_KEY`), and the webhook URL points to the deployed orchestrator.
>
> **Prerequisites:** [00 · Resources setup, §10](../00_resources_setup.md) (creating the App, the `.pem`, installing it), [Phase 3 · Skill 4: GitHub REST API](../phase03_mcp_servers/phase3_skill4_github_rest_api.md), [Phase 3 · Skill 1: Model Context Protocol](../phase03_mcp_servers/phase3_skill1_model_context_protocol.md), [Phase 9 · Skill 3: Service auth and tracing](../phase09_a2a_services/phase9_skill3_service_auth_and_tracing.md) (JWT basics), [Phase 10 · Skill 1: Webhooks and HMAC](phase10_skill1_webhooks_and_hmac.md).
>
> **Estimated study time:** 9–11 hours (3 h concepts and token lab, 2 h Checks/Reviews API labs on the sandbox, 4–6 h building the github-mcp tools and branch protection).
>
> **Learning objectives.** By the end you can:
> 1. Choose between a GitHub App, an OAuth App and a personal access token, and justify the App.
> 2. Configure an App's permissions and event subscriptions for least privilege.
> 3. Handle the App private key safely (local `.pem` outside the repo, Key Vault in Azure).
> 4. Implement the App JWT → installation access token flow with PyJWT, including expiry and caching.
> 5. Drive the Checks API lifecycle (`queued` → `in_progress` → `completed`), with conclusions, output and annotations batched in groups of 50.
> 6. Submit PR reviews (`APPROVE`, `REQUEST_CHANGES`, `COMMENT`) and know their limits.
> 7. Configure branch protection or a ruleset that requires the `CodeGuardian AI` check, and test it on a sandbox repository.

---

## Why this skill exists

The webhook from Skill 1 tells CodeGuardian *that* a PR changed. To act as a gate, CodeGuardian must also:

- **read** the PR: the changed files and the diff;
- **report** a result in a place GitHub can enforce: a status on the PR's head commit that branch protection can require;
- **explain** the result where developers look: line-level annotations and a review with a summary.

That needs an identity on GitHub with the right permissions. In Phase 3 you experimented with a fine-grained personal access token (PAT). A PAT is *you*: it acts with your account, its scope is tied to your user, and it cannot create check runs (the Checks API's write endpoints are only available to GitHub Apps). A gate that runs as a person is also the wrong audit story: "Alice approved this PR" when Alice's token did it automatically at 3 a.m.

A **GitHub App** is a first-class bot identity: it is installed on specific repositories, has its own fine-grained permissions, gets short-lived tokens, appears in the UI as `codeguardian-ai[bot]`, and is the only kind of integration that can publish **check runs**.

### Mental model: the contractor badge

Your organisation (the GitHub account) lets a contractor company (the App) into specific rooms (installed repositories). The company has a master certificate (the **private key**). It never shows the certificate at the door. Instead, it uses the certificate to sign a short-lived request for a day badge (the **App JWT**, valid for at most 10 minutes), and the front desk exchanges that for a **room badge** for one building (the **installation access token**, valid for 1 hour, limited to the installation's repositories and permissions). Badges expire quickly, so a lost badge is worth little; the certificate stays locked in the safe (Key Vault).

```
 private key (.pem / Key Vault)
        │ sign (RS256)
        ▼
 App JWT  (iss = App ID or Client ID, iat, exp ≤ 10 min)
        │ POST /app/installations/{installation_id}/access_tokens
        ▼
 installation access token  (ghs_..., expires in 1 h, scoped to installed repos + App permissions)
        │ Authorization: Bearer ghs_...
        ▼
 REST API: check runs, reviews, PR files, diff
```

---

## Level 1 · Foundations (beginner)

### 1.1 Three kinds of GitHub credentials

| | Personal access token (PAT) | OAuth App | GitHub App |
|---|---|---|---|
| Acts as | You, the user | A user who authorised the app | Itself (a bot), or on behalf of a user |
| Permissions | Your access, narrowed by token scopes (classic) or fine-grained settings | OAuth scopes (broad, e.g. `repo`) | Fine-grained per permission (checks, pull requests, contents ...) |
| Installed on | n/a | n/a (user grants) | Specific accounts and repositories |
| Token lifetime | Long-lived (until expiry you choose) | Long-lived user tokens | Installation tokens expire after 1 hour |
| Can write check runs | No | No | **Yes** |
| Rate limits | Per user | Per user | Per installation, scaling with the number of repositories/users |
| Webhooks | Repository webhooks configured separately | No built-in | Built in: one App webhook for all installations |
| Best for | Personal scripts, experiments | "Sign in with GitHub" for user-facing apps | Integrations and bots: **CodeGuardian** |

CodeGuardian keeps the PAT (`GITHUB_TOKEN`) only for Phase 3 read experiments. The gate uses the App.

### 1.2 The App you created in the setup guide

[00 · Resources setup §10](../00_resources_setup.md) walked you through creating it. Review what each setting means:

| Setting | Value | Why |
|---|---|---|
| Repository permission **Checks** | Read & write | Create and update the `CodeGuardian AI` check run |
| Repository permission **Pull requests** | Read & write | Read PR files and diff; submit reviews and comments |
| Repository permission **Contents** | Read-only | Clone or fetch file contents at the head SHA for scanning |
| Repository permission **Metadata** | Read-only | Mandatory for all Apps |
| Subscribe to events | **Pull request** | Triggers the webhook from Skill 1 |
| Webhook URL / secret | smee.io URL / the `WEBHOOK_SECRET` | Delivery and HMAC |
| Where can it be installed | Only on this account | Nobody else can install your App |
| Installed on | `codeguardian-sandbox` only | Least privilege: not "All repositories" |

Notice what is **not** there: no `Administration`, no `Contents: write`, no `Workflows`, no organisation permissions. If the App's key leaked, an attacker could post check runs and reviews on one sandbox repository and read its code, but could not push code or change settings. That is least privilege in practice (CLAUDE.md rule 9).

Permissions changes are not silent: if you later add a permission, each installation owner must **accept** the new permissions before they apply. That is a safety feature.

### 1.3 Identifiers you will meet

| Identifier | Example | Where you find it | Used for |
|---|---|---|---|
| App ID | `1234567` | App settings → General | `iss` claim of the App JWT (`GITHUB_APP_ID`) |
| Client ID | `Iv23li...` | App settings → General | Also accepted as `iss` (GitHub's newer recommendation) |
| Installation ID | `4567890` | Webhook payload `installation.id`, or `GET /repos/{owner}/{repo}/installation` | Getting an installation token |
| Private key | `.pem` file | Generated in App settings | Signing the App JWT |
| Bot login | `codeguardian-ai-<you>[bot]` | Appears on reviews | Recognising your own reviews |

### 1.4 The private key: handle it like a production secret

The `.pem` file is the App's master credential. Rules:

- **Locally:** keep it **outside the repository** (for example `C:\Users\<you>\secrets\codeguardian-app.private-key.pem`) and point `GITHUB_PRIVATE_KEY_PATH` in `.env` at it. The `.gitignore` already ignores `*.pem` and pre-commit runs `detect-private-key` and Gitleaks, but keeping it out of the folder is the real protection. In Docker Compose it is mounted only into `github-mcp` as a Compose secret (Phase 9 Skill 1).
- **In Azure:** store the full PEM text in Key Vault as `github-private-key`; Container Apps exposes it to github-mcp as `GITHUB_PRIVATE_KEY` via a `secretref:` (Phase 12).
- **In code:** read it through one helper. `common/azure_clients.py` already has `github_private_key()`, which returns `GITHUB_PRIVATE_KEY` if set and otherwise reads the file at `GITHUB_PRIVATE_KEY_PATH`. Never log it, never put it in an image.
- **Rotation:** an App can have several private keys at once. Generate a new key, deploy it, verify, then delete the old key in the App settings. Delete keys immediately if one may have leaked.

### 1.5 Lab: get an installation token by hand

Install the packages in your project venv (they belong in `mcp_servers/github_mcp/requirements.txt` too):

```powershell
pip install "pyjwt[crypto]" httpx
```

`token_lab.py` (scratch folder; it reads your real `.env` values through `common/`, so run it from the repo root with `python -m` or set `PYTHONPATH`):

```python
import time

import httpx
import jwt

from common.azure_clients import github_private_key
from common.config import get_settings

s = get_settings()
now = int(time.time())
app_jwt = jwt.encode(
    {
        "iat": now - 60,
        "exp": now + 9 * 60,
        "iss": s.github_app_id,
    },  # backdate iat for clock skew; exp <= 10 min
    github_private_key(),
    algorithm="RS256",
)

headers = {
    "Authorization": f"Bearer {app_jwt}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}
with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=10) as gh:
    app = gh.get("/app").json()
    print("authenticated as app:", app["slug"])
    inst = gh.get("/repos/<owner>/codeguardian-sandbox/installation").json()
    print("installation id:", inst["id"])
    tok = gh.post(f"/app/installations/{inst['id']}/access_tokens").json()
    print("token expires at:", tok["expires_at"], "permissions:", tok["permissions"])
    # do NOT print tok["token"]
```

Expected output: your App's slug, the installation id, an expiry about one hour in the future and the permissions map (`checks: write`, `pull_requests: write`, `contents: read`, `metadata: read`).

Two endpoints, two kinds of authentication:

- **App-level endpoints** (`GET /app`, `GET /repos/.../installation`, `POST /app/installations/{id}/access_tokens`) take the **App JWT**.
- **Repository endpoints** (check runs, reviews, PR files) take the **installation token**.

Sending the JWT to a repository endpoint gives 401/403; sending an installation token to `/app` does too.

### 1.6 Check runs, in one picture

A **check run** is a named status attached to one commit SHA, with a rich output panel. It is what appears in a PR's *Checks* tab and in the merge box.

```
                 POST /repos/{o}/{r}/check-runs                         PATCH /repos/{o}/{r}/check-runs/{id}
 webhook ───────────────────────────────────────▶  in_progress  ──────────────────────────────────────────▶ completed
 (opened)        name="CodeGuardian AI"            (yellow dot)     status=completed, conclusion=failure   (red ✗)
                 head_sha=<pr head sha>                             output={title, summary, text,
                 status=in_progress                                         annotations[≤50]}
                 external_id=<scan_id>
```

Statuses are `queued`, `in_progress` and `completed` (GitHub Actions also uses `waiting`, `requested` and `pending` internally). Once `completed`, a check run has a **conclusion**:

| Conclusion | Meaning | Merge box with a required check |
|---|---|---|
| `success` | Passed | Allows merge |
| `neutral` | Informational | Treated as passing |
| `skipped` | Did not run | Treated as passing |
| `failure` | Failed | **Blocks** |
| `cancelled` | Cancelled | Blocks |
| `timed_out` | Timed out | Blocks |
| `action_required` | Needs a user action (with `details_url`) | Blocks |
| `stale` | Set by GitHub for very old incomplete runs | Blocks |

CodeGuardian uses `success` (APPROVE and APPROVE_WITH_WARNINGS) and `failure` (BLOCK, including fail-closed). It deliberately does **not** use `neutral` or `skipped` for anything, because those count as passing and would turn an error into a green merge button.

### 1.7 Reviews, in one picture

A **pull request review** is the bot speaking as a reviewer:

```
POST /repos/{owner}/{repo}/pulls/{number}/reviews
{"commit_id": "<head sha>", "event": "REQUEST_CHANGES", "body": "CodeGuardian AI blocked this PR ..."}
```

`event` is `APPROVE`, `REQUEST_CHANGES` or `COMMENT`. The review appears in the PR conversation with the bot's name. Reviews are **explanations and signals**; the **check run** is what branch protection enforces (section 2.6 explains why).

---

## Level 2 · Working knowledge (intermediate)

### 2.1 The App JWT in detail

| Claim | Value | Notes |
|---|---|---|
| `iat` | now − 60 s | Backdating protects against clock drift between you and GitHub |
| `exp` | now + up to 10 min | GitHub rejects JWTs valid for longer than 10 minutes. Use 9 minutes to be safe |
| `iss` | App ID (or Client ID) | Both are accepted; GitHub's docs now recommend the Client ID. CodeGuardian's `GITHUB_APP_ID` works |
| `alg` | `RS256` | Must be RS256 |

The JWT is cheap to create; create a fresh one whenever you need to call an App-level endpoint. Do not cache it longer than a few minutes.

### 2.2 Installation tokens: scope, expiry and caching

`POST /app/installations/{installation_id}/access_tokens` returns:

```json
{"token": "ghs_...", "expires_at": "2026-12-14T13:05:00Z",
 "permissions": {"checks": "write", "pull_requests": "write", "contents": "read", "metadata": "read"},
 "repository_selection": "selected"}
```

- Tokens expire after **1 hour**. Cache them per installation and refresh a few minutes before `expires_at`. Creating a new token for every API call works, but wastes calls and adds latency.
- You can **narrow** a token further in the request body: `{"repositories": ["codeguardian-sandbox"], "permissions": {"checks": "write"}}`. A token used only for publishing results does not need `contents: read`. This is least privilege at the token level: the scanning path uses a read-only token (`{"contents": "read", "pull_requests": "read"}`), the publishing path a token with `checks: write` and `pull_requests: write`. CLAUDE.md rule 9 asks for read-only repo tokens for scanning.
- Tokens can be revoked early (`DELETE /installation/token`), for example at the end of a job.
- The installation id comes from the webhook payload (`installation.id`), so the PR job can mint the right token without an extra lookup.

### 2.3 Calling the REST API correctly

Every request should send:

```
Authorization: Bearer <installation token>
Accept: application/vnd.github+json
X-GitHub-Api-Version: 2022-11-28
User-Agent: codeguardian-ai
```

The `X-GitHub-Api-Version` header pins the REST API version so behaviour does not change under you. GitHub publishes newer API versions from time to time; check the REST API docs for the versions currently supported and pin one.

Reading PR data:

```
GET /repos/{owner}/{repo}/pulls/{number}/files?per_page=100&page=N   → list of {filename, status, additions, deletions, patch?}
GET /repos/{owner}/{repo}/pulls/{number}   with Accept: application/vnd.github.diff → the unified diff as text
```

The files endpoint is paginated (max 100 per page, and at most 3000 files total); large patches are omitted from `patch`. The diff can be very large; enforce the `MAX_FILES` / `MAX_TOKENS_PER_FILE` budgets after fetching. Everything returned is **untrusted data** (CLAUDE.md rule 4).

### 2.4 The Checks API in detail

**Create** (when the webhook arrives):

```http
POST /repos/{owner}/{repo}/check-runs
{
  "name": "CodeGuardian AI",
  "head_sha": "<40-char sha>",
  "status": "in_progress",
  "external_id": "<scan_id>",
  "started_at": "2026-12-14T12:00:00Z",
  "output": {"title": "Scanning…", "summary": "CodeGuardian AI is scanning the changed files."}
}
```

**Complete** (after `decide_pr`):

```http
PATCH /repos/{owner}/{repo}/check-runs/{check_run_id}
{
  "status": "completed",
  "conclusion": "failure",
  "completed_at": "2026-12-14T12:03:10Z",
  "details_url": "https://<storage>.blob.core.windows.net/reports/<scan_id>.html",
  "output": {
    "title": "Blocked: 1 critical, 1 major",
    "summary": "| Severity | Count |\n|---|---|\n| critical | 1 |\n| major | 1 |\n...",
    "text": "Detailed findings ...",
    "annotations": [
      {"path": "app/db.py", "start_line": 12, "end_line": 12, "annotation_level": "failure",
       "title": "SQL injection (CWE-89)", "message": "User input concatenated into SQL ...",
       "raw_details": "bandit:B608"}
    ]
  }
}
```

Rules worth memorising:

- `name` is the identity that branch protection matches. It must be exactly **`CodeGuardian AI`**, always.
- `head_sha` must be the PR's head commit. A check on any other commit does not affect the merge box.
- `output.summary` and `output.text` are Markdown, each limited to **65,535 characters**. Truncate long content and link to the full report (`details_url`).
- **Annotations: at most 50 per request.** To add more, send several `PATCH` requests with further batches; annotations accumulate on the check run. GitHub also limits how many annotations it displays, so prioritise blocking findings and summarise the rest.
- Annotation `annotation_level` is `notice`, `warning` or `failure`. `path` is repository-relative (exactly `Finding.file_path`), and lines refer to the file **at `head_sha`**. Annotations on files not in the commit are rejected or not shown.
- `start_column`/`end_column` are only valid when `start_line == end_line`.
- `external_id` is yours: CodeGuardian stores `scan_id` there, so you can find the scan from the check and vice versa.
- Only the App that created a check run can update it.

Finding an existing check run (for idempotency):

```
GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs?check_name=CodeGuardian%20AI&filter=latest
```

### 2.5 Reviews in detail

```http
POST /repos/{owner}/{repo}/pulls/{number}/reviews
{"commit_id": "<head sha>", "event": "APPROVE", "body": "CodeGuardian AI: no blocking findings. 2 minor warnings ..."}
```

Facts and limits:

- `REQUEST_CHANGES` and `COMMENT` require a non-empty `body`.
- A reviewer **cannot approve or request changes on their own pull request**. For an App this means it cannot approve PRs authored by the App itself (for example a PR the bot opened). CodeGuardian does not open PRs, so this rarely matters, but handle the 422 error rather than crash.
- **Latest review wins per reviewer.** If the bot requested changes on commit A, and commit B fixes the issue, the bot must submit an `APPROVE` (or dismiss its old review) so that its review state changes. Otherwise the stale `REQUEST_CHANGES` remains visible.
- Review **bodies** are where the human-readable summary goes: counts by severity, the top blocking findings, and a link to the full report. Do not paste secrets or long code into them; CLAUDE.md rule 5 says mask secrets in reports.
- Whether an App's approval counts towards "required approving reviews" in branch protection depends on GitHub's rules for that repository and can change. **Do not design the gate around it.** CodeGuardian's enforceable control is the required status check; the review is communication. The project document says the same: treat the AI approval as one required control, not the only one.
- Reviews can carry inline comments (`comments: [{path, line, body}]`), but annotations on the check run already give line-level feedback without cluttering the conversation. CodeGuardian uses annotations for lines and the review for the summary.

### 2.6 Branch protection and rulesets

The check run only becomes a **gate** when GitHub refuses to merge without it. Two mechanisms exist:

- **Classic branch protection rules** (Settings → Branches → Add rule for `main`).
- **Rulesets** (Settings → Rules → Rulesets), the newer system: several rulesets can apply, they can target many branches by pattern, have explicit bypass lists, and can be enforced or run in "evaluate" mode first.

Either way, enable:

1. **Require a pull request before merging** (no direct pushes to `main`).
2. **Require status checks to pass**, and add **`CodeGuardian AI`**. GitHub suggests check names it has seen recently, so run the App on one PR first, then add it.
3. Where available, **pin the expected source** of the check to your GitHub App. Without this, *any* integration (for example a GitHub Actions workflow someone adds in a PR) could publish a check named `CodeGuardian AI` with `success` and satisfy the rule. Pinning the source app closes that spoofing gap.
4. Optionally **require branches to be up to date** before merging, so the check ran against the latest `main`.
5. **Do not allow bypassing** (classic: "Do not allow bypassing the above settings"; rulesets: an empty or minimal bypass list). An admin who can bypass silently defeats the audit trail; the override path in Skill 3 is the sanctioned exception.

Branch protection and rulesets on **private** repositories require a paid GitHub plan for user accounts and organisations (they are free on public repositories). If your sandbox is private on a free plan, make it public (it holds only seeded demo code) or check the current plan limits.

### 2.7 Rate limits and errors

- Installation tokens have a primary rate limit (5,000 requests per hour as a baseline, higher for large installations). A CodeGuardian PR run makes on the order of ten calls, so primary limits are not the concern.
- **Secondary rate limits** guard against bursts (many writes per minute, many concurrent requests). Posting dozens of annotation batches or reviews quickly can trigger them. Respect `Retry-After` and `x-ratelimit-reset` headers, add backoff, and keep annotation counts sane.
- Typical errors: `401` (expired or wrong token type), `403` (missing permission or rate limited: read the message), `404` (App not installed on the repo, or wrong repo name; GitHub returns 404 rather than 403 to hide private repositories), `422` (validation: wrong SHA, annotation on a path not in the commit, reviewing your own PR).

---

## Level 3 · Production depth (advanced)

### 3.1 Security of the App

- **Private key** in Key Vault; access only for github-mcp's identity; rotate on a schedule and on any suspicion.
- **Webhook secret** (Skill 1) separate from the private key.
- **Least privilege** at three levels: App permissions (only checks, pull requests, contents read), installation scope (only selected repositories), token scope (narrowed per use).
- **One writer.** Only github-mcp holds GitHub credentials (CLAUDE.md rule 9). The scanner, validator and report agents never see a GitHub token; even a prompt-injected agent cannot post a review because it has no credential to do so.
- **Untrusted inputs in outputs.** Finding titles and explanations end up in check-run Markdown and review bodies. They are derived from repository content. Escape or strip HTML, cap lengths, and never render links supplied by scanned code as trusted links. Mask secrets: a finding about a hard-coded key must show the key masked (`common/logging.py`'s `mask_secrets` is a starting point).
- **Spoofed checks.** Pin the check's source app in branch protection (2.6).

### 3.2 Idempotent publishing

A PR job can be retried (A2A retry of `publish_result`, worker restart, duplicate delivery after the dedup TTL). Publishing must be idempotent per `(repo, head_sha)`:

1. Find the existing `CodeGuardian AI` check run for `head_sha` (by `check_name`), preferably the one whose `external_id` is this `scan_id`.
2. If it is already `completed` with the same conclusion, do nothing.
3. Otherwise `PATCH` it (create one if none exists).
4. For reviews, list the bot's reviews on the PR; skip submitting if the latest bot review on this `commit_id` already has the same event.

### 3.3 Failure modes

| Failure | Effect | Handling |
|---|---|---|
| Private key missing or wrong | Every token request fails (401) | github-mcp fails at startup or per call; PR jobs end fail-closed; check may not exist → PR unmergeable |
| Installation token expired mid-job | 401 on a later call | Cache refreshes before expiry; on 401, drop cache and retry once |
| Annotation batch rejected (422) | Check run not completed | Drop invalid annotations (paths not in the commit), log, still complete the check with the right conclusion |
| Secondary rate limit | 403 with retry hints | Back off according to headers; never "complete with success" as a shortcut |
| GitHub outage | Cannot publish | Check stays `in_progress` → PR unmergeable (fail closed); reconciler completes it later |

The pattern is consistent: **nothing in the publishing path can produce a passing check by accident.** The conclusion is computed by the policy (Skill 3) before publishing begins, and publishing errors never change it to `success`.

### 3.4 Testing strategy

- **Unit tests** with `httpx.MockTransport` (or `respx`): token caching and refresh, JWT claims, annotation batching (120 annotations → 3 PATCH calls of 50, 50, 20), conclusion mapping, idempotency logic.
- **Contract fixtures**: real JSON responses captured from the sandbox (sanitised) to test parsing.
- **Sandbox end-to-end**: the two checkpoint PRs (SQL injection and docs-only) on `codeguardian-sandbox` with branch protection on; verify the merge button state.
- Never run tests against a real production repository.

### 3.5 Cost and performance

GitHub API calls are free within rate limits; latency is the cost. Cache installation tokens, fetch PR files once per job, batch annotations, and do not re-download the whole repository when only changed files matter (the scanner reads changed files at `head_sha` plus neighbouring files when shared functions change, per the project document).

---

## Level 4 · Applying it in CodeGuardian

### 4.1 `mcp_servers/github_mcp/github_app.py` (you will build this)

```python
"""GitHub App authentication: App JWT -> installation access token (cached, narrowed)."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import httpx
import jwt

from common.azure_clients import github_private_key
from common.config import get_settings

API = "https://api.github.com"
BASE_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "codeguardian-ai",
}

READ_SCOPE = {"contents": "read", "pull_requests": "read"}
WRITE_SCOPE = {"checks": "write", "pull_requests": "write"}


def make_app_jwt(app_id: str, private_key_pem: str, now: int | None = None) -> str:
    now = int(time.time()) if now is None else now
    return jwt.encode(
        {"iat": now - 60, "exp": now + 9 * 60, "iss": app_id}, private_key_pem, algorithm="RS256"
    )


class InstallationTokens:
    """Caches one token per (installation, permission set). Refreshes 5 minutes before expiry."""

    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        s = get_settings()
        if not s.github_app_id:
            raise RuntimeError("GITHUB_APP_ID is not configured")
        self._app_id = s.github_app_id
        self._key = github_private_key()  # GITHUB_PRIVATE_KEY (Key Vault) or GITHUB_PRIVATE_KEY_PATH (.pem)
        self._http = http or httpx.AsyncClient(base_url=API, headers=BASE_HEADERS, timeout=15)
        self._cache: dict[tuple[int, tuple], tuple[str, float]] = {}
        self._lock = asyncio.Lock()

    async def get(
        self, installation_id: int, permissions: dict[str, str], repo_name: str | None = None
    ) -> str:
        key = (installation_id, tuple(sorted(permissions.items())))
        async with self._lock:
            cached = self._cache.get(key)
            if cached and cached[1] - 300 > time.time():
                return cached[0]
            body: dict = {"permissions": permissions}
            if repo_name:
                body["repositories"] = [repo_name]  # narrow to the one repo being processed
            r = await self._http.post(
                f"/app/installations/{installation_id}/access_tokens",
                json=body,
                headers={"Authorization": f"Bearer {make_app_jwt(self._app_id, self._key)}"},
            )
            r.raise_for_status()
            data = r.json()
            expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00")).timestamp()
            self._cache[key] = (data["token"], expires)
            return data["token"]

    def invalidate(self, installation_id: int) -> None:
        for k in [k for k in self._cache if k[0] == installation_id]:
            del self._cache[k]
```

The private key is read once through `common.azure_clients.github_private_key()`, which already implements "Key Vault value if set, else the local `.pem` path". Nothing here logs the key or the tokens.

### 4.2 `mcp_servers/github_mcp/github_api.py` (you will build this)

```python
"""Thin, typed wrappers over the GitHub REST endpoints CodeGuardian uses."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from mcp_servers.github_mcp.github_app import API, BASE_HEADERS, READ_SCOPE, WRITE_SCOPE, InstallationTokens

CHECK_NAME = "CodeGuardian AI"
ANNOTATION_BATCH = 50
MAX_OUTPUT_CHARS = 65_000  # GitHub limit is 65,535; keep headroom

Conclusion = Literal["success", "failure"]  # CodeGuardian never publishes neutral/skipped
ReviewEvent = Literal["APPROVE", "REQUEST_CHANGES", "COMMENT"]


class Annotation(BaseModel):
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    annotation_level: Literal["notice", "warning", "failure"]
    title: str = Field(max_length=255)
    message: str = Field(max_length=64_000)
    raw_details: str | None = None


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _truncate(text: str) -> str:
    return (
        text
        if len(text) <= MAX_OUTPUT_CHARS
        else text[: MAX_OUTPUT_CHARS - 40] + "\n\n…(truncated, see full report)"
    )


class GitHubApi:
    def __init__(self, tokens: InstallationTokens, http: httpx.AsyncClient | None = None) -> None:
        self._tokens = tokens
        self._http = http or httpx.AsyncClient(base_url=API, headers=BASE_HEADERS, timeout=30)

    async def _req(
        self, method: str, url: str, installation_id: int, scope: dict, repo: str, **kw
    ) -> httpx.Response:
        repo_name = repo.split("/", 1)[1]
        for attempt in (1, 2):
            token = await self._tokens.get(installation_id, scope, repo_name)
            headers = {"Authorization": f"Bearer {token}", **kw.pop("headers", {})}
            r = await self._http.request(method, url, headers=headers, **kw)
            if r.status_code == 401 and attempt == 1:
                self._tokens.invalidate(installation_id)  # expired or revoked: refresh once
                continue
            r.raise_for_status()
            return r
        raise RuntimeError("unreachable")

    # ---------------------------------------------------------------- read (read-only token)
    async def pr_files(self, repo: str, number: int, installation_id: int) -> list[dict]:
        files, page = [], 1
        while True:
            r = await self._req(
                "GET",
                f"/repos/{repo}/pulls/{number}/files",
                installation_id,
                READ_SCOPE,
                repo,
                params={"per_page": 100, "page": page},
            )
            batch = r.json()
            files += [{"filename": f["filename"], "status": f["status"]} for f in batch]
            if len(batch) < 100:
                return files
            page += 1

    async def pr_diff(self, repo: str, number: int, installation_id: int) -> str:
        r = await self._req(
            "GET",
            f"/repos/{repo}/pulls/{number}",
            installation_id,
            READ_SCOPE,
            repo,
            headers={"Accept": "application/vnd.github.diff"},
        )
        return r.text

    # ---------------------------------------------------------------- checks (write token)
    async def find_check_run(self, repo: str, head_sha: str, installation_id: int) -> dict | None:
        r = await self._req(
            "GET",
            f"/repos/{repo}/commits/{head_sha}/check-runs",
            installation_id,
            WRITE_SCOPE,
            repo,
            params={"check_name": CHECK_NAME, "filter": "latest"},
        )
        runs = r.json().get("check_runs", [])
        return runs[0] if runs else None

    async def create_check_run(self, repo: str, head_sha: str, installation_id: int, scan_id: str) -> int:
        existing = await self.find_check_run(repo, head_sha, installation_id)
        if existing and existing["status"] != "completed":
            return existing["id"]  # idempotent: reuse the in-progress run
        r = await self._req(
            "POST",
            f"/repos/{repo}/check-runs",
            installation_id,
            WRITE_SCOPE,
            repo,
            json={
                "name": CHECK_NAME,
                "head_sha": head_sha,
                "status": "in_progress",
                "external_id": scan_id,
                "started_at": _now(),
                "output": {"title": "Scanning…", "summary": "CodeGuardian AI is scanning the changed files."},
            },
        )
        return r.json()["id"]

    async def complete_check_run(
        self,
        repo: str,
        check_run_id: int,
        installation_id: int,
        *,
        conclusion: Conclusion,
        title: str,
        summary: str,
        text: str = "",
        annotations: Sequence[Annotation] = (),
        details_url: str | None = None,
    ) -> None:
        batches = [
            list(annotations[i : i + ANNOTATION_BATCH]) for i in range(0, len(annotations), ANNOTATION_BATCH)
        ]
        url = f"/repos/{repo}/check-runs/{check_run_id}"
        output = {"title": title[:255], "summary": _truncate(summary), "text": _truncate(text)}
        # All but the last batch: add annotations while still in progress
        for batch in batches[:-1]:
            await self._req(
                "PATCH",
                url,
                installation_id,
                WRITE_SCOPE,
                repo,
                json={"output": {**output, "annotations": [a.model_dump(exclude_none=True) for a in batch]}},
            )
        final = {
            "status": "completed",
            "conclusion": conclusion,
            "completed_at": _now(),
            "output": dict(output),
        }
        if batches:
            final["output"]["annotations"] = [a.model_dump(exclude_none=True) for a in batches[-1]]
        if details_url:
            final["details_url"] = details_url
        await self._req("PATCH", url, installation_id, WRITE_SCOPE, repo, json=final)

    # ---------------------------------------------------------------- reviews (write token)
    async def submit_review(
        self, repo: str, number: int, head_sha: str, installation_id: int, event: ReviewEvent, body: str
    ) -> int | None:
        try:
            r = await self._req(
                "POST",
                f"/repos/{repo}/pulls/{number}/reviews",
                installation_id,
                WRITE_SCOPE,
                repo,
                json={"commit_id": head_sha, "event": event, "body": _truncate(body)},
            )
            return r.json()["id"]
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 422:  # e.g. cannot review own PR; the check run is the gate
                return None
            raise
```

Notes:

- The conclusion type only allows `success` or `failure`. The type system itself prevents publishing `neutral` by mistake.
- Annotation batching sends all but the last batch while the run is still open, and the final batch together with `completed`, so the check never shows "completed" with half its annotations.
- A 422 on a review is tolerated (logged by the caller), because the **check run** carries the decision. A failure to complete the check run is **not** tolerated: it raises, and the PR stays unmergeable.

### 4.3 Expose them as MCP tools (you will build this)

In `mcp_servers/github_mcp/server.py` (FastMCP from Phase 3), wrap each method in a tool with a Pydantic-typed signature. The tool names match the design table in the project document (§4.7):

```python
# mcp_servers/github_mcp/server.py (excerpt; version-sensitive: check `pip show mcp`)
from mcp.server.fastmcp import FastMCP

from mcp_servers.github_mcp.github_api import Annotation, GitHubApi
from mcp_servers.github_mcp.github_app import InstallationTokens

mcp = FastMCP("github-mcp")  # host/port from env as in Phase 9 Skill 1
_api: GitHubApi | None = None


def api() -> GitHubApi:
    global _api
    if _api is None:
        _api = GitHubApi(InstallationTokens())
    return _api


@mcp.tool()
async def create_check_run(repo: str, head_sha: str, installation_id: int, scan_id: str) -> int:
    """Create (or reuse) the 'CodeGuardian AI' check run in_progress on head_sha. Returns its id."""
    return await api().create_check_run(repo, head_sha, installation_id, scan_id)


@mcp.tool()
async def update_check_run(
    repo: str,
    check_run_id: int,
    installation_id: int,
    conclusion: str,
    title: str,
    summary: str,
    text: str = "",
    annotations: list[Annotation] | None = None,
    details_url: str | None = None,
) -> str:
    """Complete the check run. conclusion must be 'success' or 'failure'."""
    if conclusion not in ("success", "failure"):
        raise ValueError("conclusion must be success or failure")
    await api().complete_check_run(
        repo,
        check_run_id,
        installation_id,
        conclusion=conclusion,
        title=title,
        summary=summary,
        text=text,
        annotations=annotations or [],
        details_url=details_url,
    )
    return "ok"


@mcp.tool()
async def submit_review(
    repo: str, pr_number: int, head_sha: str, installation_id: int, event: str, body: str
) -> int | None:
    """Submit APPROVE, REQUEST_CHANGES or COMMENT on the PR at head_sha."""
    return await api().submit_review(repo, pr_number, head_sha, installation_id, event, body)


# get_pr_files, get_pr_diff and post_comment follow the same pattern.
```

Three safety points about the MCP layer:

1. **Only the orchestrator and the pr-gate agent connect to github-mcp.** The scanner never gets these tools; an LLM with a `submit_review` tool could be talked into approving a PR. In CodeGuardian, the pr-gate agent calls these tools from **plain code** after the deterministic policy has decided (Skill 3), not from an LLM tool-calling loop.
2. Validate `repo` against an allow-list of installed repositories (from `GET /installation/repositories`) so a bad input cannot target another repository the installation can see.
3. github-mcp itself should require service auth (Phase 9 Skill 3) and run with internal ingress only.

The orchestrator's webhook needs a small client that calls the `create_check_run` tool (the `checks` object in Skill 1's handler). Use the MCP client session pattern from Phase 3 (`streamablehttp_client` + `ClientSession.call_tool`) and wrap it in a class with the `create_in_progress(...)` method the webhook expects.

### 4.4 Publishing a decision (preview of Skill 3)

The pr-gate agent's `publish_result` skill takes a `GateResult` from the policy and maps it to GitHub calls. The mapping table (from the `pr-gate-policy` skill and PLAN §4):

| Decision | Check run conclusion | Annotations | Review |
|---|---|---|---|
| BLOCK | `failure` | `failure` level on blocking findings (+ `warning` on others) | `REQUEST_CHANGES`, counts by severity, report link |
| APPROVE_WITH_WARNINGS | `success` | `warning` / `notice` | `APPROVE`, warnings listed |
| APPROVE | `success` | none | `APPROVE` |
| Fail closed | `failure`, title "CodeGuardian could not complete", summary with the error reason | none | none (a human re-run is required) |
| Override | `success`, title "Approved by override" with user, reason, timestamp | as before | `APPROVE` noting the override |

Skill 3 implements this mapping as a pure function and tests it. Converting a `Finding` into an annotation is mechanical:

```python
from common.models import Finding, Severity
from mcp_servers.github_mcp.github_api import Annotation


def to_annotation(f: Finding, blocking: bool) -> Annotation:
    level = (
        "failure" if blocking else ("warning" if f.severity in (Severity.MAJOR, Severity.MINOR) else "notice")
    )
    ref = " ".join(x for x in (f.cwe, f.rule_id) if x)
    return Annotation(
        path=f.file_path,
        start_line=f.start_line,
        end_line=f.end_line,
        annotation_level=level,
        title=f"{f.severity.value.upper()}: {f.title}"[:255],
        message=f"{f.explanation}\n\nSuggested fix: {f.suggested_fix}"[:64_000],
        raw_details=ref or None,
    )
```

Sort annotations so blocking ones come first; if there are hundreds of minor findings, annotate the blocking ones and the first N warnings, and summarise the rest in the text with a link to the report.

### 4.5 Branch protection on the sandbox (you will do this)

1. Make sure one PR has already received a `CodeGuardian AI` check (so GitHub knows the name).
2. `codeguardian-sandbox` → **Settings** → **Rules → Rulesets** → **New branch ruleset** (or **Branches → Add branch protection rule**).
3. Target: the default branch (`main`). Enforcement: **Active**.
4. Enable **Require a pull request before merging**.
5. Enable **Require status checks to pass**; add `CodeGuardian AI`; where offered, select your App as the expected source.
6. Enable **Block force pushes**; keep the bypass list empty.
7. Save, then open a PR and confirm the merge button says merging is blocked until the check passes.

### 4.6 The Phase 10 checkpoint on the sandbox

With the full PR-mode graph wired (Skill 3 adds the policy):

1. **PR A**: add a seeded SQL injection to a Python file, for example `cursor.execute("SELECT * FROM users WHERE id = " + user_id)`. Expected: check run `failure`, title like "Blocked: 1 critical", an annotation on that exact line, a `REQUEST_CHANGES` review with counts and a report link, and a disabled merge button.
2. **PR B**: change only `README.md`. Expected: check run `success`, an `APPROVE` review, and an enabled merge button.
3. Push a fix to PR A (parameterised query). Expected: a new check run on the new head SHA with `success`, and a new `APPROVE` review replacing the bot's earlier `REQUEST_CHANGES`.

Screenshot both PRs for the demo (Phase 14).

---

## Hands-on exercises

### Exercise 1 (warm-up): decode your App JWT

**Goal:** generate an App JWT with `make_app_jwt` and decode it without verification. Check `iat`, `exp` and `iss`.

**You're done when** `exp - iat` is at most 600 seconds and you can explain why `iat` is in the past.

<details><summary>Solution sketch</summary>

`jwt.decode(token, options={"verify_signature": False})`. `iat = now - 60` tolerates clocks that run slightly ahead of GitHub's; `exp = now + 540` keeps the total lifetime at 600 s, GitHub's maximum.
</details>

### Exercise 2: token with narrowed permissions

**Goal:** request one installation token with only `{"contents": "read"}` and try to create a check run with it.

**You're done when** you see the API refuse the write (403 "Resource not accessible by integration") and can explain why that is good.

<details><summary>Solution sketch</summary>

Narrowed tokens only carry the requested permissions, even if the App has more. The scanning path should run with such a token, so a bug or injection in scanning code cannot write to GitHub.
</details>

### Exercise 3: check-run lifecycle by hand

**Goal:** on a test PR in the sandbox, use `httpx` and your installation token to create a check run named `CodeGuardian AI (lab)` in progress, then complete it with `failure` and two annotations.

**You're done when** the PR's Checks tab shows your run with the two annotations on the right lines, and the "Files changed" view shows them inline.

<details><summary>Solution sketch</summary>

Use the two JSON bodies from section 2.4. The annotation `path` must be a file changed in that commit and lines must exist at `head_sha`. Use a different name than `CodeGuardian AI` to avoid confusing branch protection during the lab.
</details>

### Exercise 4: annotation batching test

**Goal:** unit-test `complete_check_run` with an `httpx.MockTransport` that records requests. Give it 120 annotations.

**You're done when** the test asserts 3 PATCH requests carrying 50, 50 and 20 annotations, and only the last one has `status=completed`.

<details><summary>Solution sketch</summary>

```python
seen = []


def handler(request):
    if request.url.path.endswith("/access_tokens"):
        return httpx.Response(201, json={"token": "t", "expires_at": "2099-01-01T00:00:00Z"})
    seen.append(json.loads(request.content))
    return httpx.Response(200, json={})


transport = httpx.MockTransport(handler)
```
Build `InstallationTokens` with `http=httpx.AsyncClient(transport=transport, base_url=API)` (monkeypatch settings and `github_private_key` to return a test RSA key) and `GitHubApi(tokens, http=...)` with the same transport. Then assert on `seen`.
</details>

### Exercise 5: the stale review problem

**Goal:** on a sandbox PR, submit `REQUEST_CHANGES` as the App, push a commit, then submit `APPROVE` on the new head SHA. Observe the PR's reviewer state.

**You're done when** you can explain why CodeGuardian must submit a new review on every completed scan, not only on blocks.

<details><summary>Solution sketch</summary>

The latest review per reviewer determines that reviewer's state. Without a new `APPROVE`, the old `REQUEST_CHANGES` remains even though the code is fixed, which confuses developers (and may block merges if reviews are required).
</details>

### Exercise 6 (project): github-mcp write tools

**Goal:** implement `github_app.py`, `github_api.py` and the MCP tools; connect the orchestrator's webhook `checks` client to `create_check_run`.

**You're done when** opening a sandbox PR shows **CodeGuardian AI** in progress within a few seconds, and your unit tests cover token caching (one token request for two API calls), 401 refresh, batching and the success/failure-only conclusion rule.

<details><summary>Solution sketch</summary>

Run github-mcp in Compose with the `.pem` mounted as a secret (Phase 9 Skill 1) or on Windows with `GITHUB_PRIVATE_KEY_PATH` in `.env`. If token requests return 401, check the App ID and that the key belongs to this App; if 404 on `/installation`, the App is not installed on the repo.
</details>

### Exercise 7 (project): branch protection and the two PRs

**Goal:** configure the ruleset from 4.5 and run the checkpoint in 4.6.

**You're done when** PR A cannot be merged, PR B can, and you have tried to spoof the check from a GitHub Actions workflow named `CodeGuardian AI` and confirmed the pinned source prevents it (or documented why your plan does not offer pinning).

<details><summary>Solution sketch</summary>

A workflow job named `CodeGuardian AI` creates a check run with that name from the GitHub Actions app. If the rule pins the expected source to your App, GitHub ignores the Actions check for this requirement.
</details>

---

## Common mistakes and troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `401 A JSON web token could not be decoded` | Wrong key, key for another App, or JWT `exp` more than 10 minutes ahead | Regenerate JWT with `exp = now + 540`; check `GITHUB_APP_ID` matches the key |
| `401 'Expiration time' claim ('exp') is too far in the future` or `'Issued at' ... in the future` | Clock skew | Backdate `iat` by 60 s; sync your clock |
| `404` on `/repos/{o}/{r}/installation` | App not installed on that repository | Install it (App → Install App → select repository) |
| `403 Resource not accessible by integration` | Missing App permission, permission not yet accepted, or narrowed token | Check App permissions and installation acceptance; request the right scope |
| `422` creating annotations | Path not in the commit, line out of range, or columns on multi-line annotation | Use `Finding.file_path` and lines at `head_sha`; drop invalid ones |
| Check run appears but merge box ignores it | Check on a different SHA than the PR head, or name mismatch | Use `pull_request.head.sha`; name exactly `CodeGuardian AI` |
| Required check never "found" in settings | GitHub only suggests checks it has seen recently | Run one PR first, then add the check |
| Old `REQUEST_CHANGES` remains after a fix | No new review on the new head | Always submit a review for each completed scan |
| `422 Can not approve your own pull request` | The App authored the PR | Treat as non-fatal; the check run is the gate |
| Private key in `git status` | `.pem` saved inside the repo | Move it out; it is gitignored, but keep it outside the folder anyway |
| Secondary rate limit 403 | Too many writes in a burst | Batch, back off on `Retry-After`, limit annotations |
| Check runs cannot be created with the PAT | Checks write is App-only | Use the App installation token |

---

## Self-check quiz

1. Why does CodeGuardian use a GitHub App rather than a PAT for the gate?
2. Which three repository permissions does the App need, and why not `Contents: write`?
3. What is the maximum lifetime of an App JWT, and what is its `iss`?
4. How long does an installation token live, and how should you cache it?
5. Which endpoints take the App JWT and which take the installation token?
6. What are the three check-run statuses CodeGuardian uses, and which conclusions does it publish?
7. Why does CodeGuardian never publish `neutral` or `skipped`?
8. How many annotations can one API request carry, and how do you send more?
9. Which SHA must a check run be attached to?
10. Why is the review not the enforcement mechanism?
11. What is the risk if branch protection does not pin the check's source app?
12. Where does the private key live locally and in Azure, and which helper reads it?
13. Why may the scanner agent not have the `submit_review` tool?

<details><summary>Answers</summary>

1. Only Apps can write check runs; Apps have their own bot identity, fine-grained permissions, per-repository installation and short-lived tokens, while a PAT acts as a person with long-lived credentials.
2. Checks: read & write, Pull requests: read & write, Contents: read (plus mandatory Metadata: read). Writing code is never needed; least privilege limits damage if the key leaks.
3. 10 minutes. `iss` is the App ID (the Client ID is also accepted).
4. One hour. Cache per installation (and permission set) and refresh a few minutes before `expires_at`; invalidate on 401.
5. App JWT: `/app`, `/repos/{o}/{r}/installation`, `/app/installations/{id}/access_tokens`. Installation token: repository endpoints (check runs, reviews, PR files, diff).
6. `in_progress` (on webhook) and `completed`; `queued` exists too. Conclusions: `success` or `failure` only.
7. They count as passing for required checks, so an error published as neutral would let the PR merge, which violates fail closed.
8. 50. Send further `PATCH` requests with more batches; annotations accumulate.
9. The PR's head commit SHA (`pull_request.head.sha`).
10. Required status checks are enforced by GitHub reliably for any author; whether a bot's approval counts towards required reviews is not something to rely on. The review is a communication channel.
11. Any other integration (for example a workflow added in the PR) could publish a successful check with the same name and satisfy the requirement.
12. Locally a `.pem` outside the repo via `GITHUB_PRIVATE_KEY_PATH`; in Azure Key Vault → `GITHUB_PRIVATE_KEY` via secretref. `common.azure_clients.github_private_key()` reads whichever is set.
13. The scanner's LLM reads untrusted code and could be prompt-injected into approving; GitHub writes must happen only in code after the deterministic policy decided, through github-mcp.
</details>

---

## Interview / design-review questions

**Q1. Design the credential flow so that the scanning path cannot write to GitHub even if fully compromised.**

<details><summary>Model answer</summary>

Only github-mcp holds the App private key. It mints installation tokens narrowed per purpose: read-only (`contents: read`, `pull_requests: read`) for fetching files and diffs, and write (`checks`, `pull_requests: write`) only inside the publishing tools. The scanner and validator never hold a GitHub token; they read code through repo-mcp, which fetched it with a read-only token. github-mcp's write tools are only reachable by the orchestrator and pr-gate identities (service auth + internal ingress), and the pr-gate agent invokes them from deterministic code after `decide()`, never from an LLM tool loop. Even if the scanner is fully controlled by an attacker, it has no credential and no route to a write tool.
</details>

**Q2. A PR receives three pushes within a minute. Describe what happens with check runs and reviews, and how you avoid confusion and waste.**

<details><summary>Model answer</summary>

Each `synchronize` delivery has its own head SHA; each gets its own `CodeGuardian AI` check run on that SHA. Branch protection only looks at the current head, so results for superseded SHAs do not matter for merging. To avoid waste, the worker can check before starting (and between expensive steps) whether the SHA is still the PR's head, and cancel superseded scans, completing their check runs as `cancelled` or `failure` with "superseded" (never success). Reviews are submitted with `commit_id`, and only for the head SHA at publish time, so the visible review state reflects the latest code. Publishing is idempotent per SHA.
</details>

**Q3. GitHub returns 422 when you upload annotations because one finding points to a file that does not exist in the commit. What do you do, and what does it tell you?**

<details><summary>Model answer</summary>

Drop the invalid annotations, complete the check with the conclusion already decided by the policy, and log the event with the finding id. But it is also a signal that a finding refers to a path not in the commit, which should have been caught earlier: the Report Validator's mechanical checks (paths exist, lines in range) should reject such findings, and in PR mode findings must be relative to the head SHA's tree. I would add a test reproducing it and count such events as a quality metric. Importantly, an annotation upload problem must never change the conclusion.
</details>

**Q4. Your security team wants to rotate the App private key monthly without downtime. How?**

<details><summary>Model answer</summary>

GitHub Apps support multiple active private keys. Generate a new key in the App settings, store it as a new version of the `github-private-key` secret in Key Vault, roll github-mcp (Container Apps picks up the new secret version on restart/revision), verify token minting in logs, then delete the old key from the App. Automate it with a runbook or pipeline, alert if token minting fails, and keep the key accessible only to github-mcp's managed identity. Installation tokens minted with the old key remain valid until they expire (one hour), so there is no interruption.
</details>

**Q5. Should CodeGuardian's approval satisfy the repository's "1 approving review required" rule?**

<details><summary>Model answer</summary>

No, by design. The project's stance is that the AI approval is one required control, not the only one. CodeGuardian enforces through a required status check, which guarantees nothing merges with blocking findings. Human review remains a separate requirement for design, logic and context the scanner cannot judge. Letting the bot satisfy the human-review requirement would make an automated, potentially prompt-injectable system the sole approver. Teams may choose otherwise for low-risk repositories, but that is a governance decision to document, not a default.
</details>

---

## Glossary

| Term | Meaning |
|---|---|
| GitHub App | First-class integration with its own identity, permissions and installations |
| OAuth App | Integration that acts on behalf of users with OAuth scopes |
| PAT | Personal access token: a credential that acts as the user |
| Installation | An App installed on an account and selected repositories |
| App JWT | RS256-signed JWT (≤ 10 min) proving the App's identity to GitHub |
| Installation access token | 1-hour token for an installation, optionally narrowed in repos and permissions |
| Check run | A named status with output and annotations attached to a commit SHA |
| Check suite | GitHub's grouping of check runs per App per commit |
| Conclusion | Final result of a completed check run (`success`, `failure`, ...) |
| Annotation | Line-level message attached to a check run (`notice`, `warning`, `failure`) |
| `external_id` | Your own reference stored on a check run (CodeGuardian: `scan_id`) |
| Review | A PR review with event `APPROVE`, `REQUEST_CHANGES` or `COMMENT` |
| Branch protection rule | Classic settings that restrict merging to a branch |
| Ruleset | Newer, composable rules for branches and tags with bypass lists |
| Required status check | A check that must succeed on the head commit before merging |
| Secondary rate limit | GitHub limit on bursts and concurrency, separate from hourly quotas |

---

## Further reading

- About GitHub Apps: https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/about-creating-github-apps
- Deciding when to build a GitHub App: https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/deciding-when-to-build-a-github-app
- Generating a JWT for a GitHub App: https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app
- Authenticating as an installation: https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation
- Managing private keys: https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/managing-private-keys-for-github-apps
- REST API, check runs: https://docs.github.com/en/rest/checks/runs
- Using the REST API to interact with checks: https://docs.github.com/en/rest/guides/using-the-rest-api-to-interact-with-checks
- REST API, pull request reviews: https://docs.github.com/en/rest/pulls/reviews
- REST API, pull requests (files, diff media type): https://docs.github.com/en/rest/pulls/pulls
- About protected branches: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches
- About rulesets: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets
- REST API rate limits: https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
- PyJWT documentation: https://pyjwt.readthedocs.io/

---

## Next step

You can now read PRs and publish results. What remains is the most important part of the gate: the decision itself, made by code, and the audited human override. **[Phase 10 · Skill 3: Policy-as-code and human-in-the-loop](phase10_skill3_policy_as_code_and_hitl.md)**.
