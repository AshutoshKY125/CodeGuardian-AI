"""Read/act endpoints for the demo web UI (served at /). Same auth as the API: X-User header
(local dev identity; reviewers come from FEEDBACK_REVIEWERS)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from common.config import get_settings
from common.mcp_client import call_tool
from common.models import Finding
from common.report import Report
from common.storage import get_store

router = APIRouter(prefix="/api")
UI_DIR = Path(__file__).parent / "ui"
STEPS = [
    "prepare_repo",
    "scan",
    "validate_findings",
    "build_report",
    "validate_report",
    "decide_pr",
    "publish",
]
_DONE_WHEN = {  # state key that exists once the step has finished
    "prepare_repo": "candidate_findings",
    "scan": "candidate_findings",
    "validate_findings": "validated_findings",
    "build_report": "report_draft",
    "validate_report": "report_status",
    "decide_pr": "decision",
    "publish": "published",
}


def _deps():
    from services.orchestrator.main import _config, app, current_user, require_reviewer

    return app, _config, current_user, require_reviewer


def current_user_dep():
    from fastapi import Header

    def dep(x_user: str | None = Header(default=None)) -> str:
        return _deps()[2](x_user)

    return dep


def reviewer_dep():
    from fastapi import Header

    def dep(x_user: str | None = Header(default=None)) -> str:
        _, _, cur, rev = _deps()
        return rev(cur(x_user))

    return dep


@router.get("/config")
def ui_config() -> dict:
    s = get_settings()
    return {
        "default_repo": s.demo_repo,
        "reviewers": [r.strip() for r in s.feedback_reviewers.split(",") if r.strip()],
    }


@router.get("/runs")
def list_runs(repo: str, user: str = Depends(current_user_dep())) -> list[dict]:
    keep = (
        "scan_id",
        "mode",
        "status",
        "decision",
        "counts",
        "pr_number",
        "saved_at",
        "override",
        "errors",
        "error_code",
        "failed_step",
        "duration_ms",
        "complete",
        "tokens_used",
    )
    return [{k: r.get(k) for k in keep} for r in get_store().list_runs(repo)]


def _snapshot(scan_id: str):
    app, cfg, *_ = _deps()
    snap = app.state.graph.get_state(cfg(scan_id))
    return snap if snap and snap.values else None


@router.get("/scans/{scan_id}/progress")
def progress(scan_id: str, user: str = Depends(current_user_dep())) -> dict:
    snap = _snapshot(scan_id)
    if snap is None:
        run = get_store().get_run(scan_id)
        if not run:
            raise HTTPException(404, "unknown scan")
        return {
            "scan_id": scan_id,
            "status": run.get("status"),
            "steps": {},
            "decision": run.get("decision"),
            "counts": run.get("counts"),
            "errors": run.get("errors", []),
            "mode": run.get("mode"),
        }
    v, nxt = snap.values, list(snap.next or [])
    steps = {}
    for st in STEPS:
        if st == "decide_pr" and v.get("mode") != "pr":
            continue
        steps[st] = "done" if v.get(_DONE_WHEN[st]) is not None else ("running" if st in nxt else "pending")
    order = list(steps)
    reached = [i for i, k in enumerate(order) if steps[k] in ("done", "running")]
    for i in range(max(reached, default=-1)):  # earlier steps are complete once a later one started
        steps[order[i]] = "done"
    if "fail" in nxt or v.get("status") == "failed":
        # the failing node is named in the first error ("validate_findings: ..."); report
        # validation failures carry no node error, so they point at validate_report
        errs = v.get("errors") or []
        failed = errs[0].split(":", 1)[0] if errs else "validate_report"
        if failed in steps:
            idx = order.index(failed)
            steps = {
                k: ("done" if i < idx else "failed" if i == idx else "pending") for i, k in enumerate(order)
            }
        else:
            steps = {k: ("failed" if st == "running" else st) for k, st in steps.items()}
    status = "awaiting_review" if "human_review" in nxt else v.get("status", "running")
    report = v.get("report_draft") or {}
    return {
        "scan_id": scan_id,
        "mode": v.get("mode"),
        "repo": v.get("repo"),
        "pr_number": v.get("pr_number"),
        "status": status,
        "steps": steps,
        "decision": v.get("decision"),
        "counts": report.get("summary_counts"),
        "change_counts": report.get("change_counts"),
        "risk": report.get("overall_risk"),
        "builds": v.get("build_count", 0),
        "errors": v.get("errors", []),
        "report_ready": bool(report),
        "override": v.get("override"),
    }


@router.get("/scans/{scan_id}/findings")
def findings(scan_id: str, user: str = Depends(current_user_dep())) -> dict:
    snap = _snapshot(scan_id)
    if snap is None or not snap.values.get("report_draft"):
        raise HTTPException(404, "report not available (scan still running, or the server restarted)")
    v = snap.values
    report = Report.model_validate(v["report_draft"])
    originals = sorted(
        (Finding.model_validate(d) for d in v.get("validated_findings", [])),
        key=lambda f: (-f.severity.rank, f.file_path, f.start_line),
    )
    rows = []
    for item, orig in zip(report.findings, originals, strict=False):
        f = item.finding
        rows.append(
            {
                "id": f.id,
                "severity": f.severity.value,
                "category": f.category.value,
                "title": f.title,
                "file": f.file_path,
                "line": f.start_line,
                "cwe": f.cwe,
                "status": item.status,
                "confidence": round(f.confidence, 2),
                "fingerprint": orig.fingerprint,
            }
        )
    suppressed = [
        {
            "title": s["finding"]["title"],
            "file": s["finding"]["file_path"],
            "decision": s["decision"],
            "user": s["user"],
        }
        for s in report.suppressed
    ]
    return {"repo": report.repo, "findings": rows, "suppressed": suppressed}


@router.get("/scans/{scan_id}/report", response_class=HTMLResponse)
def report_html(scan_id: str) -> str:
    """Opened in a new browser tab (no custom header possible), so it is read-only and unauthenticated
    like a report link. Local demo only."""
    from services.report_agent.builder import render_html

    snap = _snapshot(scan_id)
    if snap is not None and snap.values.get("report_draft"):
        return render_html(Report.model_validate(snap.values["report_draft"]))
    run = get_store().get_run(scan_id) or {}
    blob = (run.get("report_blobs") or {}).get("html")
    if blob:
        from common.azure_clients import blob_service_client

        cc = blob_service_client().get_container_client(get_settings().report_container)
        return cc.download_blob(blob).readall().decode("utf-8")
    raise HTTPException(404, "report not found")


@router.get("/prs")
async def open_prs(repo: str, user: str = Depends(current_user_dep())) -> list[dict]:
    res = await call_tool(get_settings().github_mcp_url, "list_open_prs", {"repo": repo})
    if isinstance(res, dict):
        raise HTTPException(502, f"GitHub: {res.get('message', res)}"[:300])
    return res


class PrScanRequest(BaseModel):
    repo: str
    pr_number: int


@router.post("/prs/scan", status_code=202)
async def scan_pr(req: PrScanRequest, user: str = Depends(reviewer_dep())) -> dict:
    """Runs exactly what a verified pull_request webhook runs (check run -> PR scan -> gate -> GitHub).
    Lets the demo trigger the gate on localhost, which GitHub cannot reach."""
    from services.orchestrator.webhook import start_pr_scan

    pr = await call_tool(
        get_settings().github_mcp_url, "get_pr", {"repo": req.repo, "pr_number": req.pr_number}
    )
    if "error" in pr:
        raise HTTPException(502, f"GitHub: {pr.get('message', pr)}"[:300])
    scan_id = await start_pr_scan(req.repo, req.pr_number, pr["head_sha"], pr["clone_url"], pr["head_ref"])
    if not scan_id:
        raise HTTPException(502, "could not start the PR scan (see orchestrator logs)")
    return {"scan_id": scan_id, "pr": pr}
