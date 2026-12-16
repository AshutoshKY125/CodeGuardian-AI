"""GitHub webhook (Phase 10): verify -> filter -> dedupe -> check run in_progress -> PR-mode scan.

Security order matters: the HMAC is verified over the RAW body before any parsing.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from collections import OrderedDict

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from common.config import get_settings
from common.logging import get_logger, log_event
from common.mcp_client import call_tool
from common.telemetry import record_error, root_span, set_attrs, webhook_events

log = get_logger("webhook")
router = APIRouter()
ACTIONS = {"opened", "synchronize", "reopened"}
_seen: OrderedDict[str, float] = OrderedDict()  # delivery-id dedupe (per replica; Cosmos-backed in prod)
_SEEN_MAX = 5000


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def _first_time(delivery_id: str) -> bool:
    if delivery_id in _seen:
        return False
    _seen[delivery_id] = time.time()
    while len(_seen) > _SEEN_MAX:
        _seen.popitem(last=False)
    return True


@router.post("/webhooks/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(request: Request, background: BackgroundTasks) -> dict:
    s = get_settings()
    body = await request.body()
    secret = s.webhook_secret.get_secret_value() if s.webhook_secret else ""
    event = request.headers.get("X-GitHub-Event", "")
    known = event if event in ("pull_request", "ping") else "other"  # low-cardinality label
    if not verify_signature(secret, body, request.headers.get("X-Hub-Signature-256")):
        webhook_events.add(1, {"event": known, "outcome": "bad_signature"})  # attack signal (alert 7.7)
        record_error(None, "orchestrator", "WEBHOOK_BAD_SIGNATURE")
        log_event(log, "webhook.rejected", logging.WARNING, error_code="WEBHOOK_BAD_SIGNATURE",
                  delivery_id=request.headers.get("X-GitHub-Delivery", "")[:64])  # fmt: skip
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad signature")
    delivery = request.headers.get("X-GitHub-Delivery", "")
    if event == "ping":
        webhook_events.add(1, {"event": known, "outcome": "ignored"})
        return {"status": "pong"}
    payload = await request.json()
    if event != "pull_request" or payload.get("action") not in ACTIONS:
        webhook_events.add(1, {"event": known, "outcome": "ignored"})
        return {"status": "ignored"}
    if not delivery or not _first_time(delivery):
        webhook_events.add(1, {"event": known, "outcome": "duplicate"})
        return {"status": "duplicate"}
    webhook_events.add(1, {"event": known, "outcome": "accepted"})
    pr = payload["pull_request"]
    background.add_task(start_pr_scan, payload["repository"]["full_name"], pr["number"], pr["head"]["sha"],
                        pr["head"]["repo"]["clone_url"], pr["head"]["ref"], delivery)  # fmt: skip
    return {"status": "accepted"}


async def start_pr_scan(repo: str, pr_number: int, head_sha: str, clone_url: str, ref: str,
                        delivery_id: str | None = None) -> str | None:  # fmt: skip
    """Root span `webhook.github` for the whole PR run (also used by the UI's "Run security gate")."""
    with root_span("webhook.github", event="pull_request", repository=repo, pr_number=pr_number,
                   delivery_id=delivery_id, trigger="webhook" if delivery_id else "ui"):  # fmt: skip
        scan_id = await _start_pr_scan(repo, pr_number, head_sha, clone_url, ref)
        set_attrs(scan_id=scan_id)
        return scan_id


async def _start_pr_scan(repo: str, pr_number: int, head_sha: str, clone_url: str, ref: str) -> str | None:
    """Mark the check in progress, list changed files, then run the graph in PR mode."""
    from services.orchestrator.main import start_graph_run  # late import: avoids a cycle

    url = get_settings().github_mcp_url
    check_id = None
    try:
        check = await call_tool(url, "create_check_run", {"repo": repo, "head_sha": head_sha})
        check_id = check.get("id")
        files = await call_tool(url, "get_pr_files", {"repo": repo, "pr_number": pr_number})
        if isinstance(files, dict):  # error payload
            raise RuntimeError(f"get_pr_files: {files}")
        changed = [f["filename"] for f in files if f.get("status") != "removed"]
    except Exception as exc:
        log.exception("could not start PR scan for %s#%s", repo, pr_number)
        if check_id:  # fail closed and visible
            summary = f"Scan could not start ({type(exc).__name__}). Re-run required."
            args = {"repo": repo, "check_run_id": check_id, "conclusion": "failure",
                    "title": "CodeGuardian AI: error", "summary": summary}  # fmt: skip
            await call_tool(url, "update_check_run", args)
        return None
    return await start_graph_run({
        "repo": repo, "repo_url": clone_url, "ref": ref, "mode": "pr", "pr_number": pr_number,
        "head_sha": head_sha, "changed_files": changed, "check_run_id": check_id,
    })  # fmt: skip
