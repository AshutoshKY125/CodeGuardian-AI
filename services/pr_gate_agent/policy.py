"""PR gate decision policy: deterministic, auditable, decided by code (never by the LLM)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel

from common.models import Category, Finding, Severity

POLICY_VERSION = "gate-v1"
BLOCKING_SEVERITIES = {Severity.CRITICAL, Severity.MAJOR}
GATED_CATEGORIES = {Category.VULNERABILITY, Category.BUG, Category.ERROR}


class Decision(StrEnum):
    APPROVE = "approve"
    APPROVE_WITH_WARNINGS = "approve_with_warnings"
    BLOCK = "block"


class GateResult(BaseModel):
    decision: Decision
    reason: str
    blocking: list[str] = []  # finding ids
    warnings: list[str] = []
    policy_version: str = POLICY_VERSION


def decide(findings: list[Finding], scan_ok: bool, report_ok: bool) -> GateResult:
    if not scan_ok or not report_ok:
        why = "scan failed or incomplete" if not scan_ok else "report validation failed"
        return GateResult(decision=Decision.BLOCK, reason=f"fail closed: {why}")
    validated = [f for f in findings if f.validated]
    blocking = [
        f.id for f in validated if f.severity in BLOCKING_SEVERITIES and f.category in GATED_CATEGORIES
    ]
    if blocking:
        return GateResult(
            decision=Decision.BLOCK, reason=f"{len(blocking)} blocking finding(s)", blocking=blocking
        )
    if validated:
        return GateResult(
            decision=Decision.APPROVE_WITH_WARNINGS,
            reason="only minor findings or code smells",
            warnings=[f.id for f in validated],
        )
    return GateResult(decision=Decision.APPROVE, reason="no findings")
