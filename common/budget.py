"""Per-scan token budget (Phase 18, spec cost controls; error code BUDGET_EXCEEDED).

One scan may spend at most MAX_TOKENS_PER_SCAN LLM tokens across ALL agents:

    orchestrator  main._run sets a TokenBudget for the scan (contextvar, shared by every graph node)
        │  A2A call: message metadata token_budget = tokens still available
        ▼
    agent         a2a_server sets a TokenBudget(limit=that number) for the request;
                  common.llm refuses an LLM call once it is spent (CGError BUDGET_EXCEEDED)
                  and counts each call's tokens; the result artifact reports tokens_used
        │
        ▼
    orchestrator  a2a_client charges tokens_used to the scan's budget; the next agent call is refused
                  when nothing is left, so the scan fails closed with BUDGET_EXCEEDED.

Enforcement is per LLM call: calls already running in parallel may overshoot by at most one call each.
"""

from __future__ import annotations

from contextvars import ContextVar

from common.errors import CGError, ErrorCode


class TokenBudget:
    def __init__(self, limit: int | None) -> None:
        self.limit = limit if limit and limit > 0 else None  # None or 0: unlimited
        self.used = 0

    @property
    def remaining(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.used)

    @property
    def exhausted(self) -> bool:
        return self.limit is not None and self.used >= self.limit

    def check(self) -> None:
        """Raise BUDGET_EXCEEDED before spending more (called before each LLM or agent call)."""
        if self.exhausted:
            raise CGError(ErrorCode.BUDGET_EXCEEDED, f"token budget of {self.limit} spent ({self.used} used)")

    def charge(self, tokens: int) -> None:
        self.used += max(0, int(tokens or 0))


budget_var: ContextVar[TokenBudget | None] = ContextVar("token_budget", default=None)


def current() -> TokenBudget | None:
    return budget_var.get()
