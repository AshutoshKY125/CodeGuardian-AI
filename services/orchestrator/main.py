"""Orchestrator API (Phases 7-8).

  POST /scans                 start a scan (202, runs in the background)
  GET  /scans/{scan_id}       status, decision, counts, report links
  POST /scans/{scan_id}/override   reviewer override of a BLOCK (resumes the human_review interrupt)
  POST /feedback              mark a finding false_positive | accepted_risk | fixed
  GET  /health
  GET  /  -> web UI (/ui/), backed by /api/* (services/orchestrator/ui_api.py)

Caller identity: X-User header in local dev. Phase 9 replaces this with real authentication
(Entra ID / Container Apps auth); never expose this API publicly before that.
Run:  uvicorn services.orchestrator.main:app --port 8000
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, status
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field, HttpUrl, model_validator

from common.config import get_settings
from common.logging import get_logger, scan_id_var, setup_logging
from common.storage import get_store
from common.telemetry import feedback_total, root_span, setup_telemetry, span
from services.orchestrator.graph import build_graph

log = get_logger("api")
ACCEPTED_RISK_MAX_DAYS = 180


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(get_settings().log_level, "orchestrator")
    # InMemorySaver: runs survive only while the process lives. Swap for a durable saver
    # (SQLite / Postgres / Cosmos) before relying on overrides across restarts.
    app.state.graph = build_graph(checkpointer=InMemorySaver())
    yield


app = FastAPI(title="CodeGuardian AI orchestrator", version="0.1.0", lifespan=lifespan)
setup_telemetry("orchestrator", app)  # before start-up: instrumentation adds ASGI middleware

from fastapi.responses import RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from services.orchestrator.ui_api import UI_DIR  # noqa: E402
from services.orchestrator.ui_api import router as ui_router  # noqa: E402
from services.orchestrator.webhook import router as webhook_router  # noqa: E402

app.include_router(webhook_router)
app.include_router(ui_router)
app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/ui/")


def current_user(x_user: str | None = Header(default=None)) -> str:
    if not x_user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing caller identity")
    return x_user


def require_reviewer(user: str = Depends(current_user)) -> str:
    reviewers = {u.strip() for u in get_settings().feedback_reviewers.split(",") if u.strip()}
    if user not in reviewers:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not an authorised reviewer")
    return user


REPO_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$"


class ScanRequest(BaseModel):
    # GitHub rules: owner = letters, digits, hyphens (no leading hyphen); name = letters, digits, . _ -
    repo: str = Field(pattern=REPO_PATTERN, description="owner/name")
    repo_url: HttpUrl
    ref: str = "main"
    mode: Literal["full", "pr"] = "full"
    pr_number: int | None = None
    head_sha: str | None = None
    changed_files: list[str] | None = None

    @model_validator(mode="after")
    def _repo_matches_url(self) -> ScanRequest:
        """Phase 19 (e2e check): `../etc` passed the old pattern. Reject "." and ".." names, and for GitHub
        URLs require repo_url to point at `repo`, so a scan can't be filed under another repository."""
        if self.repo.split("/")[1] in (".", ".."):
            raise ValueError("repo name must not be '.' or '..'")
        if self.repo_url.host == "github.com":
            path = (self.repo_url.path or "").strip("/").removesuffix(".git")
            if path.lower() != self.repo.lower():
                raise ValueError("repo_url does not point at repo")
        return self


class OverrideRequest(BaseModel):
    approve: bool
    reason: str = Field(min_length=10)


class FeedbackRequest(BaseModel):
    repo: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["false_positive", "accepted_risk", "fixed"]
    reason: str = Field(min_length=5)
    expires_in_days: int | None = Field(default=None, ge=1, le=ACCEPTED_RISK_MAX_DAYS)


def _config(scan_id: str) -> dict:
    return {"configurable": {"thread_id": scan_id}, "recursion_limit": 50}


async def start_graph_run(request: dict, background: BackgroundTasks | None = None) -> str:
    """Start a scan (API or webhook). Returns the scan_id; the run continues in the background."""
    import asyncio

    scan_id = f"scan-{uuid.uuid4().hex[:12]}"
    state = request | {
        "scan_id": scan_id,
        "deadline": time.time() + get_settings().scan_timeout_seconds,
        "build_count": 0,
        "errors": [],
        "status": "running",
    }
    # PR runs start inside the webhook.github root span (webhook.py), so they nest under it;
    # full scans start a new trace: one trace per scan (spec 7.5).
    nested = request.get("mode") == "pr"
    if background is not None:
        background.add_task(_run, scan_id, state, nested)
    else:
        asyncio.get_running_loop().create_task(_run(scan_id, state, nested))
    return scan_id


async def _run(scan_id: str, state: dict | Command, nested: bool = False) -> None:
    resume = isinstance(state, Command)
    attrs = {} if resume else {"repository": state.get("repo"), "mode": state.get("mode"),
                               "ref": state.get("ref"), "pr_number": state.get("pr_number")}  # fmt: skip
    # Set scan_id for the whole run: LangGraph runs each node in a copy of this context, so every
    # node (including the unguarded `fail` and `human_review`) logs with it.
    token = scan_id_var.set(scan_id)
    # Phase 18: one token budget per run, shared by every node (same context mechanism as scan_id)
    from common.budget import TokenBudget, budget_var

    budget_token = budget_var.set(TokenBudget(None if resume else get_settings().max_tokens_per_scan))
    try:
        with (span if nested else root_span)(
            "scan.override" if resume else "scan.run", scan_id=scan_id, **attrs
        ):
            try:
                await app.state.graph.ainvoke(state, _config(scan_id))
            except Exception:  # the graph already fails closed; this is a last-resort log
                log.exception("graph run %s crashed", scan_id)
    finally:
        budget_var.reset(budget_token)
        scan_id_var.reset(token)


from common.health import Readiness, check_blob, check_cosmos  # noqa: E402

_readiness = Readiness({"cosmos": check_cosmos, "blob": check_blob})


@app.get("/ready")
async def ready():
    """Readiness (Phase 15): memory store and report storage answer. /health stays a cheap liveness."""
    return await _readiness.response()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/scans", status_code=status.HTTP_202_ACCEPTED)
async def start_scan(
    req: ScanRequest, background: BackgroundTasks, user: str = Depends(current_user)
) -> dict:
    if req.mode == "pr" and (not req.pr_number or not req.changed_files):
        raise HTTPException(422, "pr mode needs pr_number and changed_files")
    scan_id = await start_graph_run(req.model_dump(mode="json"), background)
    log.info("scan %s requested by %s for %s@%s", scan_id, user, req.repo, req.ref)
    return {"scan_id": scan_id, "status": "accepted"}


@app.get("/scans/{scan_id}")
def get_scan(scan_id: str, user: str = Depends(current_user)) -> dict:
    snap = app.state.graph.get_state(_config(scan_id))
    if not snap.values:
        run = get_store().get_run(scan_id)
        if not run:
            raise HTTPException(404, "unknown scan")
        return run
    v = snap.values
    waiting = bool(snap.next) and "human_review" in snap.next
    return {
        "scan_id": scan_id,
        "status": "awaiting_review" if waiting else v.get("status"),
        "decision": v.get("decision"),
        "counts": (v.get("report_draft") or {}).get("summary_counts"),
        "report": v.get("published"),
        "errors": v.get("errors", []),
        "next": list(snap.next),
    }


@app.post("/scans/{scan_id}/override")
async def override(scan_id: str, req: OverrideRequest, user: str = Depends(require_reviewer)) -> dict:
    snap = app.state.graph.get_state(_config(scan_id))
    if "human_review" not in (snap.next or ()):
        raise HTTPException(409, "scan is not awaiting review")
    await _run(scan_id, Command(resume={"approve": req.approve, "reason": req.reason, "user": user}))
    return get_scan(scan_id, user)


@app.post("/feedback", status_code=status.HTTP_201_CREATED)
def feedback(req: FeedbackRequest, user: str = Depends(current_user)) -> dict:
    if req.decision in {"false_positive", "accepted_risk"}:
        require_reviewer(user)  # only reviewers may hide findings
    store = get_store()
    if not store.get_finding(req.repo, req.fingerprint):
        raise HTTPException(404, "unknown finding fingerprint for this repo")
    item = {"fingerprint": req.fingerprint, "decision": req.decision, "reason": req.reason, "user": user}
    if req.decision == "accepted_risk":
        days = req.expires_in_days or 90
        item["expires_at"] = (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")
    saved = store.add_feedback(req.repo, item)
    feedback_total.add(1, {"type": req.decision})
    return saved
