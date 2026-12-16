"""Error taxonomy (Phase 15, monitoring spec 7.9): one small set of codes used on spans, log lines,
metrics (cg.errors.total, cg.retries.total) and run records, so a failure is classified the same way
everywhere. See monitoring/error_catalogue.md for meaning, likely cause and action per code.

    raise CGError(ErrorCode.TOOL_TIMEOUT, "run_semgrep timed out")
    code = classify(exc)          # any exception -> ErrorCode (never raises)
    if is_retryable(code): ...    # transient: rate limits, timeouts, unreachable services

Codes cross A2A boundaries: a failed agent task carries "[CODE]" in its status text (never details),
and the orchestrator's A2A client reads it back, so the run record shows the ROOT cause
(e.g. LLM_RATE_LIMIT in the validator) rather than a generic "agent failed".
"""

from __future__ import annotations

import re
from enum import StrEnum


class ErrorCode(StrEnum):
    LLM_RATE_LIMIT = "LLM_RATE_LIMIT"  # 429 / quota
    LLM_TIMEOUT = "LLM_TIMEOUT"
    LLM_CONTENT_FILTER = "LLM_CONTENT_FILTER"
    LLM_ERROR = "LLM_ERROR"  # other model API errors (5xx, bad response)
    TOOL_TIMEOUT = "TOOL_TIMEOUT"  # MCP server slow
    TOOL_ERROR = "TOOL_ERROR"  # MCP server down, tool crashed, tool returned an error
    A2A_UNREACHABLE = "A2A_UNREACHABLE"  # agent down / connection refused / agent timeout
    A2A_AUTH = "A2A_AUTH"  # bearer token rejected
    GITHUB_API_ERROR = "GITHUB_API_ERROR"
    WEBHOOK_BAD_SIGNATURE = "WEBHOOK_BAD_SIGNATURE"
    VALIDATION_FAILED = "VALIDATION_FAILED"  # report still defective after the rebuild limit
    SCAN_TIMEOUT = "SCAN_TIMEOUT"  # global scan time budget
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"  # token / file budget
    CONFIG_ERROR = "CONFIG_ERROR"  # missing/wrong setting: endpoint, key, deployment name
    STORE_ERROR = "STORE_ERROR"  # Azure data service (Cosmos, Search, Blob) failing (not in spec 7.9; added)
    INTERNAL_ERROR = "INTERNAL_ERROR"  # a bug: anything unclassified


RETRYABLE = {ErrorCode.LLM_RATE_LIMIT, ErrorCode.LLM_TIMEOUT, ErrorCode.TOOL_TIMEOUT, ErrorCode.TOOL_ERROR,
             ErrorCode.A2A_UNREACHABLE, ErrorCode.GITHUB_API_ERROR}  # fmt: skip
_CODE_IN_TEXT = re.compile(r"\[([A-Z0-9_]{4,})\]")


class CGError(Exception):
    """An error that already knows its code."""

    def __init__(self, code: ErrorCode, message: str = "", retryable: bool | None = None) -> None:
        super().__init__(f"[{code}] {message}".strip())
        self.code = code
        self.retryable = code in RETRYABLE if retryable is None else retryable


def is_retryable(code: ErrorCode) -> bool:
    return code in RETRYABLE


def code_in_text(text: str) -> ErrorCode | None:
    """Read a "[CODE]" marker (A2A failure text, node error strings)."""
    for m in _CODE_IN_TEXT.finditer(text or ""):
        if m.group(1) in ErrorCode.__members__:
            return ErrorCode(m.group(1))
    return None


def classify(exc: BaseException) -> ErrorCode:
    """Map any exception to the taxonomy by type and message. Never raises.
    Wrapper exceptions (`raise X(...) from cause`) are classified by their cause when they are
    not recognised themselves, so a wrong deployment name stays CONFIG_ERROR through any wrapping."""
    try:
        seen: set[int] = set()
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            code = _classify(exc)
            if code is not ErrorCode.INTERNAL_ERROR:
                return code
            exc = exc.__cause__
        return ErrorCode.INTERNAL_ERROR
    except Exception:  # classification must never mask the original error
        return ErrorCode.INTERNAL_ERROR


def _classify(exc: BaseException) -> ErrorCode:
    if isinstance(exc, CGError):
        return exc.code
    code = getattr(exc, "code", None)  # AgentCallError carries the remote root cause
    if isinstance(code, ErrorCode):
        return code
    name, text = type(exc).__name__, str(exc)
    low, module = text.lower(), type(exc).__module__ or ""
    if marked := code_in_text(text):
        return marked
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:  # anyio task groups (MCP client)
        return _classify(exc.exceptions[0])
    if isinstance(exc, TimeoutError):
        return ErrorCode.SCAN_TIMEOUT if "budget" in low or "deadline" in low else ErrorCode.TOOL_TIMEOUT
    if module.startswith("openai"):  # Azure OpenAI through the openai SDK / LangChain
        if name == "RateLimitError" or "429" in text:
            return ErrorCode.LLM_RATE_LIMIT
        if name in ("APITimeoutError",):
            return ErrorCode.LLM_TIMEOUT
        if "content_filter" in low or "content management policy" in low:
            return ErrorCode.LLM_CONTENT_FILTER
        if name in ("NotFoundError", "AuthenticationError", "PermissionDeniedError"):
            return ErrorCode.CONFIG_ERROR  # wrong deployment name, endpoint or key
        return ErrorCode.LLM_ERROR
    if module.startswith("azure"):  # azure.core / cosmos / search / storage SDK errors
        if name == "ClientAuthenticationError" or getattr(exc, "status_code", None) in (401, 403):
            return ErrorCode.CONFIG_ERROR  # wrong key or missing role
        return ErrorCode.STORE_ERROR
    if name == "MCPToolError":
        return ErrorCode.TOOL_ERROR
    if module.startswith("httpx") or module.startswith("httpcore"):
        return ErrorCode.TOOL_TIMEOUT if "timeout" in name.lower() else ErrorCode.TOOL_ERROR
    if isinstance(exc, ConnectionError) or name == "ConnectError":
        return ErrorCode.TOOL_ERROR
    if name in ("ValidationError", "KeyError") and ("setting" in low or "environment" in low):
        return ErrorCode.CONFIG_ERROR
    return ErrorCode.INTERNAL_ERROR
