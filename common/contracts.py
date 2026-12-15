"""A2A skill contracts: the JSON each agent skill accepts and returns (shared by servers and clients)."""

from __future__ import annotations

from pydantic import BaseModel

from common.models import Finding
from common.report import Report


class ScanInput(BaseModel):  # scanner-agent.scan_files / scan_diff
    repo: str  # workspace id (= scan_id)
    files: list[str] | None = None  # None = full scan


class ValidateInput(BaseModel):  # validator-agent.validate_findings
    repo: str
    candidates: list[Finding]
    suppressed_fingerprints: list[str] = []


class BuildInput(BaseModel):  # report-agent.build_report
    scan_id: str
    repo: str
    ref: str
    mode: str
    findings: list[Finding]
    statuses: dict[str, str] = {}
    fixed: list[str] = []
    suppressed: list[dict] = []
    meta: dict = {}
    defects_to_fix: list[str] | None = None
    enrich_all: bool = True  # first build
    enrich_fingerprints: list[str] = []  # rebuild: only the flagged findings


class BuildOutput(BaseModel):
    report: Report
    findings: list[Finding]  # enriched findings (kept by the orchestrator for rebuilds)


class ReportCheckInput(BaseModel):  # report-validator-agent.validate_report
    report: Report
    repo: str


class GateInput(BaseModel):  # pr-gate-agent.decide_pr
    findings: list[Finding]
    scan_ok: bool
    report_ok: bool
