"""Phase 18: per-scan token budget (BUDGET_EXCEEDED) across the orchestrator and the agents."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from common.budget import TokenBudget, budget_var
from common.errors import CGError, ErrorCode, classify, is_retryable


def test_budget_counts_and_reports_remaining():
    b = TokenBudget(1000)
    b.charge(400)
    assert (b.used, b.remaining, b.exhausted) == (400, 600, False)
    b.charge(700)
    assert b.remaining == 0 and b.exhausted
    with pytest.raises(CGError) as e:
        b.check()
    assert classify(e.value) == ErrorCode.BUDGET_EXCEEDED and not is_retryable(ErrorCode.BUDGET_EXCEEDED)


def test_zero_or_missing_limit_means_unlimited():
    for limit in (None, 0):
        b = TokenBudget(limit)
        b.charge(10**9)
        b.check()  # never raises
        assert b.remaining is None


def test_llm_callback_refuses_calls_once_the_budget_is_spent_and_counts_tokens():
    from common.llm import LLMTelemetry

    cb = LLMTelemetry("chat")
    assert cb.raise_error  # otherwise LangChain would swallow the budget error and call the model anyway
    b = TokenBudget(100)
    tok = budget_var.set(b)
    try:
        run = uuid.uuid4()
        cb.on_chat_model_start({}, [], run_id=run)
        usage = {"token_usage": {"prompt_tokens": 80, "completion_tokens": 30}}
        cb.on_llm_end(SimpleNamespace(llm_output=usage), run_id=run)
        assert b.used == 110
        with pytest.raises(CGError) as e:
            cb.on_chat_model_start({}, [], run_id=uuid.uuid4())
        assert e.value.code == ErrorCode.BUDGET_EXCEEDED
    finally:
        budget_var.reset(tok)


def test_agent_call_is_refused_without_network_when_the_scan_budget_is_spent():
    from common.a2a_client import A2AAgentClient, AgentCallError

    client = A2AAgentClient("validator-agent", "http://127.0.0.1:9", call_timeout_s=5)
    b = TokenBudget(10)
    b.charge(10)
    tok = budget_var.set(b)
    try:
        with pytest.raises(AgentCallError) as e:
            asyncio.run(client.call("validate_findings", SimpleNamespace(), object, scan_id="s1"))
        assert e.value.code == ErrorCode.BUDGET_EXCEEDED and not e.value.retryable
    finally:
        budget_var.reset(tok)
