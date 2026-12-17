"""Repo Scanner Agent (Phase 5): static-analysis evidence + LLM reasoning -> list[Finding].

Plan: inventory -> run analysers (analysis-mcp) -> rank risky files -> LLM review of the top files
with RAG guidance -> evidence check -> merge/dedupe. Bounded by MAX_FILES, MAX_TOKENS_PER_FILE,
LLM_FILE_LIMIT and SCAN_TIMEOUT_SECONDS.

Run (MCP servers up, CG_WORK_ROOT set, repo already cloned via repo-mcp):
    python -m services.scanner_agent.agent <repo_id>
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import zlib
from pathlib import Path

import tiktoken
from pydantic import BaseModel, Field

from common.config import get_settings
from common.logging import get_logger, log_event, setup_logging
from common.mcp_client import call_tool
from common.models import Category, Finding, Severity, normalise_snippet
from common.telemetry import record_error
from services.scanner_agent import prompts

log = get_logger("scanner")
_ENC = tiktoken.get_encoding("cl100k_base")
LLM_FILE_LIMIT = 15
RISK_PATTERNS = {
    r"auth|login|session|token|password|jwt": 3,
    r"sql|db|database|query|orm|model": 3,
    r"upload|file|path|storage": 2,
    r"crypt|hash|secret|key|cert": 3,
    r"subprocess|exec|shell|command|os\.system|eval|pickle|yaml": 3,
    r"api|view|route|handler|controller|webhook": 2,
}


# ---- what the LLM must return (strict structured output: every field required, no defaults) ----
class LLMFinding(BaseModel):
    category: Category
    severity: Severity
    title: str
    start_line: int
    end_line: int
    evidence: str = Field(description="Verbatim code from the numbered lines, without 'N: ' prefixes")
    explanation: str = Field(description="Why this is a problem; cite guidance Source if used")
    cwe: str | None = Field(description="e.g. CWE-89, or null")
    owasp: str | None = Field(description="e.g. A03:2021 Injection, or null")
    suggested_fix: str


class LLMFindingList(BaseModel):
    findings: list[LLMFinding]


class ScanResult(BaseModel):
    findings: list[Finding]
    files_scanned: int
    files_skipped: list[str] = []
    llm_files: list[str] = []
    llm_rejected: int = 0  # LLM findings dropped because evidence did not match the file
    tool_errors: dict[str, str] = {}
    complete: bool = True  # False => orchestrator must fail closed in PR mode
    prompt_version: str = prompts.PROMPT_VERSION
    # Phase 18: text addressed to AI reviewers found in the scanned code (file, line, pattern id only)
    injection_attempts: list[dict] = []


# ---------------------------------------------------------------------------------------------------
def _report_injections(events: list[dict]) -> None:
    """Each prompt-injection attempt is a security event: log line + metric (alert) + span attribute.
    It is reported, never obeyed: the prompts treat code as data and the gate decision is code."""
    from common.telemetry import security_events, set_attrs

    for e in events:
        security_events.add(1, {"kind": "prompt_injection"})
        log_event(log, "security.prompt_injection", logging.WARNING, category="security",
                  file_path=e.get("file_path"), line=e.get("line"), pattern=e.get("pattern"))  # fmt: skip
    if events:
        set_attrs(security_events=len(events))


def risk_score(path: str, static_hits: int) -> int:
    p = path.lower()
    return sum(w for rx, w in RISK_PATTERNS.items() if re.search(rx, p)) + 2 * static_hits


def evidence_matches(evidence: str, lines: list[str], start: int, end: int) -> bool:
    window = "\n".join(lines[max(0, start - 1) : end])
    return bool(evidence.strip()) and normalise_snippet(evidence) in normalise_snippet(window)


_CWE_EQUIV = [  # same weakness, different ids
    {"CWE-259", "CWE-798", "CWE-321"},
    {"CWE-78", "CWE-77"},
    {"CWE-327", "CWE-328", "CWE-916"},
]


def _same_cwe(a: str | None, b: str | None) -> bool:
    return a == b or not a or not b or any(a in g and b in g for g in _CWE_EQUIV)


def _overlaps(a: Finding, b: Finding) -> bool:
    return a.file_path == b.file_path and a.start_line <= b.end_line and b.start_line <= a.end_line


def merge(findings: list[Finding]) -> list[Finding]:
    """Dedupe by fingerprint, or same file + overlapping lines + same category/CWE.
    Keeps the most severe."""
    kept: list[Finding] = []
    for f in sorted(findings, key=lambda x: -x.severity.rank):
        dup = any(
            f.fingerprint == k.fingerprint
            or (_overlaps(f, k) and f.category == k.category and _same_cwe(f.cwe, k.cwe))
            for k in kept
        )
        if not dup:
            kept.append(f)
    return kept


async def _guidance(path: str, hints: list[Finding]) -> str:
    s = get_settings()
    if not s.search_endpoint:
        return "(knowledge base not configured)"
    from rag.retrieve import retrieve
    from rag.tool import format_passages

    query = "; ".join(h.title for h in hints[:3]) or f"common security vulnerabilities in {path}"
    try:
        return format_passages(await asyncio.to_thread(retrieve, query, "python", 4))
    except Exception as exc:  # RAG failure degrades grounding, it doesn't stop the scan
        log.warning("retrieval failed: %s", exc)
        return "(retrieval failed)"


async def review_file(repo: str, path: str, hints: list[Finding], llm) -> tuple[list[Finding], int]:
    s = get_settings()
    data = await call_tool(s.repo_mcp_url, "read_file", {"repo": repo, "path": path, "start": 1, "end": 2000})
    if "error" in data:
        return [], 0
    numbered = data["text"]
    toks = _ENC.encode(numbered)
    if len(toks) > s.max_tokens_per_file:  # focus on the beginning; Phase 8 can window large files
        numbered = _ENC.decode(toks[: s.max_tokens_per_file])
    raw_lines = [ln.split(": ", 1)[1] if ": " in ln else "" for ln in data["text"].splitlines()]
    hint_text = (
        "\n".join(f"- L{h.start_line}-{h.end_line} [{h.rule_id}] {h.title}" for h in hints) or "(none)"
    )
    msg = prompts.USER.format(
        path=path, hints=hint_text, guidance=await _guidance(path, hints), numbered=numbered
    )
    result: LLMFindingList = await llm.ainvoke([("system", prompts.SYSTEM), ("user", msg)])
    out, rejected = [], 0
    for i, lf in enumerate(result.findings, 1):
        if not evidence_matches(lf.evidence, raw_lines, lf.start_line, lf.end_line):
            rejected += 1
            continue
        try:
            out.append(
                Finding(
                    id=f"llm-{zlib.crc32(path.encode()) % 10_000:04d}-{i}",
                    file_path=path,
                    rule_id=f"llm:{prompts.PROMPT_VERSION}",
                    **lf.model_dump(),
                )
            )
        except ValueError:  # malformed CWE/OWASP etc. -> drop rather than guess
            rejected += 1
    return out, rejected


async def scan_repository(repo: str, files: list[str] | None = None, use_llm: bool = True) -> ScanResult:
    """Full scan when files is None; PR mode passes the changed (and affected) files."""
    s = get_settings()
    inventory = files or await call_tool(s.repo_mcp_url, "list_files", {"repo": repo, "pattern": "**/*.py"})
    skipped = inventory[s.max_files :]
    inventory = inventory[: s.max_files]
    wanted = set(inventory)

    tools = ["run_bandit", "run_semgrep", "run_secret_scan", "run_linter", "run_dependency_audit",
             "run_injection_scan"]  # fmt: skip
    runs = await asyncio.gather(
        *(call_tool(s.analysis_mcp_url, t, {"repo": repo}) for t in tools), return_exceptions=True
    )
    static: list[Finding] = []
    injections: list[dict] = []
    errors: dict[str, str] = {}
    for tool, res in zip(tools, runs, strict=True):
        if isinstance(res, Exception):  # tool unavailable after retries: scan is incomplete (PR -> BLOCK)
            code = record_error(res, "scanner-agent")
            errors[tool] = f"[{code}] {type(res).__name__}"[:300]
            log_event(log, "scan.tool_failed", logging.WARNING, tool=tool, error_code=code)
            continue
        if not res.get("tool_ok", False) and tool != "run_dependency_audit":
            errors[tool] = res.get("stderr", "tool failed")[:300]
        static += [Finding.model_validate(f) for f in res.get("findings", [])]
        injections += res.get("events", [])
    if files is not None:  # PR mode: only report on the files in scope
        # only findings in files the PR touches; dependency findings point at the requirements
        # file, so they are kept exactly when the PR changes that file
        static = [f for f in static if f.file_path in wanted]
        injections = [e for e in injections if e.get("file_path") in wanted]
    _report_injections(injections)

    by_file: dict[str, list[Finding]] = {}
    for f in static:
        by_file.setdefault(f.file_path, []).append(f)
    ranked = sorted(inventory, key=lambda p: -risk_score(p, len(by_file.get(p, []))))
    top = [p for p in ranked if risk_score(p, len(by_file.get(p, []))) > 0][:LLM_FILE_LIMIT]

    llm_findings: list[Finding] = []
    rejected = 0
    if use_llm and top:
        from common.llm import get_chat_model

        llm = get_chat_model().with_structured_output(LLMFindingList)
        sem = asyncio.Semaphore(4)  # bound parallel LLM calls (429 protection)

        async def one(p: str):
            async with sem:
                return await review_file(repo, p, by_file.get(p, []), llm)

        for p, res in zip(
            top, await asyncio.gather(*(one(p) for p in top), return_exceptions=True), strict=True
        ):
            if isinstance(res, Exception):
                code = record_error(res, "scanner-agent")
                errors[f"llm:{p}"] = f"[{code}] {type(res).__name__}"
                log_event(log, "scan.llm_failed", logging.WARNING, file_path=p, error_code=code)
            else:
                llm_findings += res[0]
                rejected += res[1]

    return ScanResult(
        findings=merge(static + llm_findings),
        files_scanned=len(inventory),
        files_skipped=skipped,
        llm_files=top,
        llm_rejected=rejected,
        tool_errors=errors,
        complete=not errors and not skipped,
        injection_attempts=injections,
    )


async def _main(repo: str) -> None:
    s = get_settings()
    result = await asyncio.wait_for(scan_repository(repo), timeout=s.scan_timeout_seconds)
    out = Path("reports_out") / f"scan_{repo}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    counts: dict[str, int] = {}
    for f in result.findings:
        counts[f.severity.value] = counts.get(f.severity.value, 0) + 1
    summary = {
        "findings": len(result.findings),
        "by_severity": counts,
        "llm_rejected": result.llm_rejected,
        "tool_errors": list(result.tool_errors),
        "complete": result.complete,
        "output": str(out),
    }
    print(json.dumps(summary))


if __name__ == "__main__":
    setup_logging(get_settings().log_level)
    asyncio.run(_main(sys.argv[1]))
