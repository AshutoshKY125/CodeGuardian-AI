"""Report schema shared by the Report Generator and the Report Validator."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from common.models import Finding


class ReportFinding(BaseModel):
    finding: Finding
    status: str = "new"  # new | existing (vs last scan of this repo)


class Report(BaseModel):
    scan_id: str
    repo: str
    ref: str
    mode: str  # full | pr
    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    model: str = ""
    prompt_version: str = ""
    tools: list[str] = []
    files_scanned: int = 0
    files_skipped: list[str] = []
    overall_risk: str = "low"  # critical | high | medium | low
    summary_counts: dict[str, int] = {}  # severity -> count (must equal the details)
    category_counts: dict[str, int] = {}
    change_counts: dict[str, int] = {}  # new / existing / fixed
    top_files: list[tuple[str, int]] = []
    findings: list[ReportFinding] = []
    suppressed: list[dict] = []  # {finding, decision, user, timestamp}
    fixed: list[str] = []  # fingerprints fixed since last scan
    recommendations: dict[str, list[str]] = {}  # fix_first / fix_next / backlog -> finding ids
    validation: dict = {}  # filled in by the Report Validator
    limitations: list[str] = []
