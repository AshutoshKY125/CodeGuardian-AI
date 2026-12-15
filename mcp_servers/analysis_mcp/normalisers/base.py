"""Helpers shared by normalisers. Normalisers are pure: tool JSON in, list[Finding] out. No LLM."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

from common.models import Category, Finding, Severity

_counter = itertools.count(1)
_CRITICAL_CWES = {"CWE-89", "CWE-78", "CWE-798", "CWE-502", "CWE-94", "CWE-77"}


def next_id(tool: str) -> str:
    return f"{tool}-{next(_counter):05d}"


def rel_path(repo_root: Path, path: str) -> str:
    p = Path(path)
    if p.is_absolute():
        p = p.resolve().relative_to(repo_root.resolve())
    return p.as_posix().removeprefix("./")


def read_evidence(repo_root: Path, rel: str, start: int, end: int) -> str:
    """Evidence always comes from the real file, never from the tool's message."""
    try:
        lines = (repo_root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[max(0, start - 1) : max(start, end)])


_LONG_TOKEN = re.compile(r"([A-Za-z0-9_\-+/=]{4})[A-Za-z0-9_\-+/=]{12,}")


def mask_secret(text: str, secret: str) -> str:
    """Mask the exact secret; if it can't be found, mask every long token (fail safe)."""
    if secret and secret in text:
        return text.replace(secret, secret[:4] + "****")
    return _LONG_TOKEN.sub(r"\1****", text)


def cwe_id(raw: str | int | None) -> str | None:
    if raw is None:
        return None
    m = re.search(r"(\d+)", str(raw))
    return f"CWE-{m.group(1)}" if m else None


def make(
    *,
    tool: str,
    rule: str,
    category: Category,
    severity: Severity,
    title: str,
    repo_root: Path,
    path: str,
    start: int,
    end: int | None,
    explanation: str,
    fix: str,
    cwe: str | None = None,
    evidence: str | None = None,
) -> Finding | None:
    rel = rel_path(repo_root, path)
    end = max(start, end or start)
    ev = evidence if evidence is not None else read_evidence(repo_root, rel, start, end)
    if not ev.strip():
        return None  # no evidence, no finding
    if cwe in _CRITICAL_CWES and category is Category.VULNERABILITY:  # injection, secrets, deserialisation
        severity = {Severity.MAJOR: Severity.CRITICAL, Severity.MINOR: Severity.MAJOR}.get(severity, severity)
    return Finding(
        id=next_id(tool),
        category=category,
        severity=severity,
        title=title[:200],
        file_path=rel,
        start_line=max(1, start),
        end_line=end,
        evidence=ev,
        explanation=explanation,
        rule_id=f"{tool}:{rule}",
        cwe=cwe,
        suggested_fix=fix,
    )
