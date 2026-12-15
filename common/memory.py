"""Pure memory logic (no I/O): new/existing/fixed diffing and feedback-based suppression."""

from __future__ import annotations

from datetime import UTC, datetime

from common.models import Finding

SUPPRESSING_DECISIONS = {"false_positive", "accepted_risk"}


def diff_findings(
    current: list[Finding], previous_fingerprints: set[str], still_present: set[str] | None = None
) -> tuple[dict[str, str], list[str]]:
    """Returns (fingerprint -> 'new' | 'existing', fixed fingerprints).

    still_present: fingerprints that are in the code but not in `current` (e.g. suppressed by a
    reviewer); they must never be reported as fixed.
    """
    now = {f.fingerprint for f in current}
    statuses = {fp: ("existing" if fp in previous_fingerprints else "new") for fp in now}
    return statuses, sorted(previous_fingerprints - now - (still_present or set()))


def active_suppressions(feedback: list[dict], now: datetime | None = None) -> dict[str, dict]:
    """fingerprint -> latest suppressing decision that has not expired."""
    now = now or datetime.now(UTC)
    latest: dict[str, dict] = {}
    for fb in sorted(feedback, key=lambda x: x["timestamp"]):
        latest[fb["fingerprint"]] = fb  # later decisions override earlier ones
    out = {}
    for fp, fb in latest.items():
        if fb["decision"] not in SUPPRESSING_DECISIONS:
            continue
        expires = fb.get("expires_at")
        if expires and datetime.fromisoformat(expires) < now:
            continue
        out[fp] = fb
    return out


def split_suppressed(
    findings: list[Finding], suppressions: dict[str, dict]
) -> tuple[list[Finding], list[dict]]:
    """Main list vs 'suppressed' appendix entries ({finding, decision, user, timestamp})."""
    kept, suppressed = [], []
    for f in findings:
        fb = suppressions.get(f.fingerprint)
        if fb:
            suppressed.append(
                {"finding": f.model_dump(mode="json"), "decision": fb["decision"], "user": fb["user"],
                 "timestamp": fb["timestamp"]}
            )  # fmt: skip
        else:
            kept.append(f)
    return kept, suppressed
