"""github-mcp: the only component allowed to read PRs and write checks/reviews/comments.

Auth: GitHub App installation token per repo (Phase 10), or GITHUB_TOKEN (PAT) for local
experiments - see common/github_auth.py.
Run:  python -m mcp_servers.github_mcp.server        (streamable HTTP on :8103/mcp)
"""

from __future__ import annotations

import os
import re

import httpx
from mcp.server.fastmcp import FastMCP

from common.health import Readiness, check_github_app
from common.telemetry import traced

API = "https://api.github.com"
MAX_ANNOTATIONS_PER_CALL = 50  # GitHub Checks API limit
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

mcp = FastMCP(
    "github-mcp", host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8103))
)


def _token(repo: str) -> str:
    from common.github_auth import token_for

    return token_for(repo)


def _client(repo: str, accept: str = "application/vnd.github+json") -> httpx.Client:
    return httpx.Client(
        base_url=API,
        timeout=30,
        headers={
            "Authorization": f"Bearer {_token(_repo(repo))}",
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "codeguardian-ai",
        },
    )


def _repo(repo: str) -> str:
    if not _REPO_RE.match(repo):
        raise ValueError("repo must look like 'owner/name'")
    return repo


def _call(repo: str, method: str, url: str, **kw) -> dict | list:
    with _client(repo) as c:
        r = c.request(method, url, **kw)
    if r.status_code >= 400:
        return {"error": r.status_code, "message": r.text[:500]}
    return r.json() if r.content else {}


@mcp.tool()
@traced("github.api")
def get_pr_files(repo: str, pr_number: int) -> list[dict] | dict:
    """List changed files of a PR: [{filename, status, additions, deletions}] (paginated, max 3000)."""
    files, page = [], 1
    with _client(repo) as c:
        while page <= 30:
            r = c.get(f"/repos/{_repo(repo)}/pulls/{pr_number}/files", params={"per_page": 100, "page": page})
            if r.status_code >= 400:
                return {"error": r.status_code, "message": r.text[:500]}
            batch = r.json()
            files += [{k: f.get(k) for k in ("filename", "status", "additions", "deletions")} for f in batch]
            if len(batch) < 100:
                break
            page += 1
    return files


@mcp.tool()
@traced("github.api")
def get_pr_diff(repo: str, pr_number: int, max_chars: int = 500_000) -> str:
    """Unified diff of a PR (truncated to max_chars)."""
    with _client(repo, "application/vnd.github.diff") as c:
        r = c.get(f"/repos/{_repo(repo)}/pulls/{pr_number}")
    return r.text[:max_chars] if r.status_code < 400 else f"error {r.status_code}"


@mcp.tool()
@traced("github.api")
def create_check_run(repo: str, head_sha: str, name: str = "CodeGuardian AI") -> dict:
    """Create a check run in_progress on a commit. Returns {id, ...}."""
    body = {"name": name, "head_sha": head_sha, "status": "in_progress"}
    return _call(repo, "POST", f"/repos/{_repo(repo)}/check-runs", json=body)


@mcp.tool()
@traced("github.api")
def update_check_run(
    repo: str,
    check_run_id: int,
    conclusion: str,
    title: str,
    summary: str,
    annotations: list[dict] | None = None,
) -> dict:
    """Complete a check run. conclusion: success | failure | neutral. Annotations are sent in batches of 50:
    each {path, start_line, end_line, annotation_level: failure|warning|notice, message}."""
    if conclusion not in {"success", "failure", "neutral"}:
        return {"error": "invalid conclusion"}
    annotations = annotations or []
    batches = [annotations[i : i + MAX_ANNOTATIONS_PER_CALL] for i in range(0, len(annotations), 50)] or [[]]
    result: dict | list = {}
    for i, batch in enumerate(batches):
        body = {"output": {"title": title, "summary": summary[:65_000], "annotations": batch}}
        if i == len(batches) - 1:
            body |= {"status": "completed", "conclusion": conclusion}
        result = _call(repo, "PATCH", f"/repos/{_repo(repo)}/check-runs/{check_run_id}", json=body)
    return result


@mcp.tool()
@traced("github.api")
def submit_review(repo: str, pr_number: int, event: str, body: str) -> dict:
    """Submit a PR review. event: APPROVE | REQUEST_CHANGES | COMMENT."""
    if event not in {"APPROVE", "REQUEST_CHANGES", "COMMENT"}:
        return {"error": "invalid event"}
    return _call(
        repo, "POST", f"/repos/{_repo(repo)}/pulls/{pr_number}/reviews", json={"event": event, "body": body}
    )


@mcp.tool()
@traced("github.api")
def post_comment(repo: str, pr_number: int, body: str) -> dict:
    """Post a comment on the PR conversation."""
    return _call(
        repo, "POST", f"/repos/{_repo(repo)}/issues/{pr_number}/comments", json={"body": body[:65_000]}
    )


@mcp.tool()
@traced("github.api")
def list_open_prs(repo: str) -> list[dict] | dict:
    """Open pull requests: [{number, title, head_sha, head_ref, clone_url, author, updated_at}] (max 30)."""
    res = _call(repo, "GET", f"/repos/{_repo(repo)}/pulls", params={"state": "open", "per_page": 30})
    if isinstance(res, dict):
        return res
    return [{"number": p["number"], "title": p["title"], "head_sha": p["head"]["sha"],
             "head_ref": p["head"]["ref"], "clone_url": p["head"]["repo"]["clone_url"],
             "author": p["user"]["login"], "updated_at": p["updated_at"]} for p in res]  # fmt: skip


@mcp.tool()
@traced("github.api")
def get_pr(repo: str, pr_number: int) -> dict:
    """One pull request: {number, title, head_sha, head_ref, clone_url, state}."""
    p = _call(repo, "GET", f"/repos/{_repo(repo)}/pulls/{pr_number}")
    if "error" in p:
        return p
    head = p["head"]
    return {"number": p["number"], "title": p["title"], "head_sha": head["sha"], "head_ref": head["ref"],
            "clone_url": head["repo"]["clone_url"], "state": p["state"]}  # fmt: skip


_readiness = Readiness({"github_app": check_github_app})


@mcp.custom_route("/ready", methods=["GET"])
async def ready(_request):  # readiness: tools / workspace / credentials (common/health.py)
    return await _readiness.response()


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):  # liveness probe for Docker / Container Apps (not an MCP tool)
    from starlette.responses import JSONResponse

    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    from common.telemetry import run_mcp_server

    run_mcp_server(mcp, "github-mcp")
