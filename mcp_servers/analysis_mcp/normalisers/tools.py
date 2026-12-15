"""One normaliser per analyser. Each maps the tool's JSON output to list[Finding]."""

from __future__ import annotations

import json
from pathlib import Path

from common.models import Category, Finding, Severity
from mcp_servers.analysis_mcp.normalisers.base import cwe_id, make, mask_secret, read_evidence

_BANDIT_SEV = {"HIGH": Severity.MAJOR, "MEDIUM": Severity.MINOR, "LOW": Severity.INFO}
_SEMGREP_SEV = {"ERROR": Severity.MAJOR, "WARNING": Severity.MINOR, "INFO": Severity.INFO}


def _keep(items: list[Finding | None]) -> list[Finding]:
    return [f for f in items if f is not None]


def bandit(raw: str, repo_root: Path) -> list[Finding]:
    data = json.loads(raw or "{}")
    out = []
    for r in data.get("results", []):
        if r.get("issue_severity") == "LOW":  # import/blacklist advisories (B403, B404, ...): noise
            continue
        cwe = cwe_id((r.get("issue_cwe") or {}).get("id"))
        lines = r.get("line_range") or [r["line_number"]]
        out.append(
            make(
                tool="bandit",
                rule=r["test_id"],
                category=Category.VULNERABILITY,
                severity=_BANDIT_SEV.get(r.get("issue_severity", "LOW"), Severity.INFO),
                title=r["issue_text"].rstrip("."),
                repo_root=repo_root,
                path=r["filename"],
                start=lines[0],
                end=lines[-1],
                explanation=r["issue_text"],
                fix=f"See {r.get('more_info', 'Bandit docs')}",
                cwe=cwe,
            )
        )
    return _keep(out)


def semgrep(raw: str, repo_root: Path) -> list[Finding]:
    data = json.loads(raw or "{}")
    out = []
    for r in data.get("results", []):
        extra = r.get("extra", {})
        meta = extra.get("metadata", {})
        cwe_raw = meta.get("cwe")
        cwe = cwe_id(cwe_raw[0] if isinstance(cwe_raw, list) and cwe_raw else cwe_raw)
        is_security = bool(cwe) or meta.get("category") == "security"
        out.append(
            make(
                tool="semgrep",
                rule=r["check_id"].rsplit(".", 1)[-1],
                category=Category.VULNERABILITY if is_security else Category.BUG,
                severity=_SEMGREP_SEV.get(extra.get("severity", "INFO"), Severity.INFO),
                title=extra.get("message", r["check_id"])[:200],
                repo_root=repo_root,
                path=r["path"],
                start=r["start"]["line"],
                end=r["end"]["line"],
                explanation=extra.get("message", ""),
                fix=extra.get("fix") or "Apply the remediation in the rule's references.",
                cwe=cwe,
            )
        )
    return _keep(out)


def gitleaks(raw: str, repo_root: Path) -> list[Finding]:
    out = []
    for r in json.loads(raw or "[]"):
        start, end = r["StartLine"], r.get("EndLine") or r["StartLine"]
        ev = mask_secret(read_evidence(repo_root, r["File"], start, end), r.get("Secret", ""))
        out.append(
            make(
                tool="gitleaks",
                rule=r["RuleID"],
                category=Category.VULNERABILITY,
                severity=Severity.CRITICAL,
                title=f"Hard-coded secret ({r.get('Description', r['RuleID'])})",
                repo_root=repo_root,
                path=r["File"],
                start=start,
                end=end,
                explanation="A credential is committed to source control and must be considered leaked.",
                fix="Remove the secret, rotate it, and load it from Key Vault / environment at runtime.",
                cwe="CWE-798",
                evidence=ev,
            )
        )
    return _keep(out)


def pip_audit(raw: str, repo_root: Path, requirements: str = "requirements.txt") -> list[Finding]:
    data = json.loads(raw or "{}")
    deps = data.get("dependencies", data if isinstance(data, list) else [])
    req_lines = read_evidence(repo_root, requirements, 1, 10_000).splitlines()
    out = []
    for dep in deps:  # one finding per vulnerable package, listing all its advisories
        vulns = dep.get("vulns", [])
        if not vulns:
            continue
        name = dep["name"]
        line = next((i for i, ln in enumerate(req_lines, 1) if ln.lower().startswith(name.lower())), 1)
        fixes = sorted({fv for v in vulns for fv in v.get("fix_versions", [])})
        ids = ", ".join(v["id"] for v in vulns)
        out.append(
            make(
                tool="pip-audit",
                rule=name,
                category=Category.VULNERABILITY,
                severity=Severity.MAJOR if fixes else Severity.MINOR,
                title=f"Vulnerable dependency {name} {dep.get('version', '')} ({len(vulns)} advisories)",
                repo_root=repo_root,
                path=requirements,
                start=line,
                end=line,
                explanation=f"Known vulnerabilities: {ids}. " + (vulns[0].get("description") or "")[:800],
                fix=f"Upgrade {name} to {fixes[-1]} or later."
                if fixes
                else "No fixed version yet; consider replacing.",
            )
        )
    return _keep(out)


def ruff(raw: str, repo_root: Path) -> list[Finding]:
    out = []
    for r in json.loads(raw or "[]"):
        code = r.get("code") or "E"
        is_bug = code[0] in "FB"  # pyflakes / bugbear = likely bugs; the rest = smells
        out.append(
            make(
                tool="ruff",
                rule=code,
                category=Category.BUG if is_bug else Category.CODE_SMELL,
                severity=Severity.MINOR if is_bug else Severity.INFO,
                title=f"{code}: {r['message']}",
                repo_root=repo_root,
                path=r["filename"],
                start=r["location"]["row"],
                end=r["end_location"]["row"],
                explanation=r["message"],
                fix=(r.get("fix") or {}).get("message") or "See the Ruff rule documentation.",
            )
        )
    return _keep(out)
