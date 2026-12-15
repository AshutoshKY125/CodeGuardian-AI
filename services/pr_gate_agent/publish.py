"""Publish a gate decision to GitHub via github-mcp: check run (+ annotations), review, comment."""

from __future__ import annotations

from pydantic import BaseModel

from common.config import get_settings
from common.mcp_client import call_tool
from common.report import Report

CHECK_NAME = "CodeGuardian AI"


class PublishInput(BaseModel):
    repo: str  # owner/name
    pr_number: int
    check_run_id: int | None = None
    head_sha: str | None = None
    decision: dict  # GateResult as dict
    report: Report | None = None
    report_link: str | None = None


class PublishOutput(BaseModel):
    check_run_id: int | None
    conclusion: str
    review_event: str | None
    errors: list[str] = []


def _summary(inp: PublishInput) -> str:
    d = inp.decision
    lines = [f"**Decision: {d['decision'].upper()}**: {d.get('reason', '')}", ""]
    if inp.report:
        counts = ", ".join(f"{k}: {v}" for k, v in inp.report.summary_counts.items())
        lines += [f"Findings by severity: {counts}", ""]
        for item in inp.report.findings[:15]:
            f = item.finding
            lines.append(f"- `{f.id}` **{f.severity.value}** {f.title} ({f.file_path}:{f.start_line})")
    if inp.report_link:
        lines += ["", f"Full report: {inp.report_link}"]
    lines += [
        "",
        f"_policy {d.get('policy_version', '')}; a reviewer may override a block with a recorded reason._",
    ]
    return "\n".join(lines)


def _annotations(inp: PublishInput) -> list[dict]:
    if not inp.report:
        return []
    blocking = set(inp.decision.get("blocking", []))
    out = []
    for item in inp.report.findings:
        f = item.finding
        level = "failure" if f.id in blocking else ("warning" if f.severity.rank >= 1 else "notice")
        out.append({"path": f.file_path, "start_line": f.start_line, "end_line": f.end_line,
                    "annotation_level": level, "title": f"{f.id} {f.severity.value}",
                    "message": f"{f.title}\n\nFix: {f.suggested_fix[:500]}"})  # fmt: skip
    return out


async def publish_result(inp: PublishInput) -> PublishOutput:
    url = get_settings().github_mcp_url
    decision = inp.decision["decision"]
    conclusion = "failure" if decision == "block" else "success"
    errors: list[str] = []
    check_id = inp.check_run_id
    if check_id is None and inp.head_sha:
        res = await call_tool(
            url, "create_check_run", {"repo": inp.repo, "head_sha": inp.head_sha, "name": CHECK_NAME}
        )
        check_id = res.get("id")
    summary = _summary(inp)
    if check_id:
        res = await call_tool(url, "update_check_run", {
            "repo": inp.repo, "check_run_id": check_id, "conclusion": conclusion,
            "title": f"CodeGuardian AI: {decision.replace('_', ' ')}", "summary": summary,
            "annotations": _annotations(inp)})  # fmt: skip
        if isinstance(res, dict) and res.get("error"):
            errors.append(f"check run: {res.get('error')}")
    event = "REQUEST_CHANGES" if decision == "block" else "APPROVE"
    res = await call_tool(url, "submit_review", {"repo": inp.repo, "pr_number": inp.pr_number, "event": event,
                                                 "body": summary})  # fmt: skip
    if isinstance(res, dict) and res.get("error"):
        # e.g. an App cannot approve its own PR: fall back to a comment; the check run is the real gate
        errors.append(f"review: {res.get('error')}")
        event = None
        await call_tool(url, "post_comment", {"repo": inp.repo, "pr_number": inp.pr_number, "body": summary})
    return PublishOutput(check_run_id=check_id, conclusion=conclusion, review_event=event, errors=errors)
