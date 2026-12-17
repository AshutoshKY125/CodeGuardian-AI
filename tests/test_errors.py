"""Phase 15: error taxonomy, retries with backoff, readiness, and error data on run records."""

from __future__ import annotations

import asyncio

import httpx
import openai
import pytest

from common import health, mcp_client
from common.a2a_client import AgentCallError, backoff_seconds
from common.errors import CGError, ErrorCode, classify, code_in_text, is_retryable
from services.orchestrator import graph


def _resp(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://aoai.example/openai"))


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (openai.RateLimitError("rate limited", response=_resp(429), body=None), ErrorCode.LLM_RATE_LIMIT),
        (openai.NotFoundError("DeploymentNotFound", response=_resp(404), body=None), ErrorCode.CONFIG_ERROR),
        (openai.AuthenticationError("bad key", response=_resp(401), body=None), ErrorCode.CONFIG_ERROR),
        (openai.APITimeoutError(request=httpx.Request("POST", "https://x")), ErrorCode.LLM_TIMEOUT),
        (openai.BadRequestError("content_filter triggered", response=_resp(400), body=None),
         ErrorCode.LLM_CONTENT_FILTER),
        (ExceptionGroup("tg", [httpx.ConnectError("refused")]), ErrorCode.TOOL_ERROR),
        (httpx.ReadTimeout("slow"), ErrorCode.TOOL_TIMEOUT),
        (TimeoutError("global scan deadline reached"), ErrorCode.SCAN_TIMEOUT),
        (mcp_client.MCPToolError("run_semgrep: crashed"), ErrorCode.TOOL_ERROR),
        (CGError(ErrorCode.VALIDATION_FAILED, "x"), ErrorCode.VALIDATION_FAILED),
        (AgentCallError("validator-agent", "validate", "failed", True, ErrorCode.LLM_RATE_LIMIT),
         ErrorCode.LLM_RATE_LIMIT),
        (ValueError("a bug"), ErrorCode.INTERNAL_ERROR),
    ],
)  # fmt: skip
def test_classify(exc, code):
    assert classify(exc) == code


def test_classify_follows_the_cause_chain():
    class ValidationFailed(RuntimeError):
        pass

    try:
        try:
            raise openai.NotFoundError("DeploymentNotFound", response=_resp(404), body=None)
        except openai.NotFoundError as inner:
            raise ValidationFailed("judge failed") from inner
    except ValidationFailed as outer:
        assert classify(outer) == ErrorCode.CONFIG_ERROR


def test_classify_never_raises():
    class Weird(Exception):
        def __str__(self):
            raise RuntimeError("cannot render")

    assert classify(Weird()) == ErrorCode.INTERNAL_ERROR


def test_code_crosses_a2a_as_marker_only():
    assert code_in_text("internal error [LLM_RATE_LIMIT]; see agent logs") == ErrorCode.LLM_RATE_LIMIT
    assert code_in_text("internal error; see agent logs") is None
    assert code_in_text("[NOT_A_CODE] x") is None


def test_retryable_set():
    assert is_retryable(ErrorCode.LLM_RATE_LIMIT) and is_retryable(ErrorCode.A2A_UNREACHABLE)
    for code in (ErrorCode.CONFIG_ERROR, ErrorCode.WEBHOOK_BAD_SIGNATURE, ErrorCode.SCAN_TIMEOUT,
                 ErrorCode.VALIDATION_FAILED, ErrorCode.INTERNAL_ERROR):  # fmt: skip
        assert not is_retryable(code)


def test_backoff_is_exponential_and_capped():
    for attempt, ceiling in [(1, 1), (2, 2), (3, 4), (10, 20)]:
        assert all(0 <= backoff_seconds(attempt) <= ceiling for _ in range(50))


# ---------------------------------------------------------------- MCP retries
@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(mcp_client.asyncio, "sleep", instant)


def _flaky(monkeypatch, failures: list[BaseException], result="ok"):
    calls = []

    async def fake(url, server, name, args, timeout):
        calls.append(name)
        if failures:
            raise failures.pop(0)
        return result

    monkeypatch.setattr(mcp_client, "_call_once", fake)
    return calls


def test_mcp_retries_connection_failures_then_succeeds(monkeypatch, no_sleep):
    calls = _flaky(monkeypatch, [httpx.ConnectError("down"), httpx.ConnectError("down")])
    assert asyncio.run(mcp_client.call_tool("http://repo-mcp:8000/mcp", "read_file", {})) == "ok"
    assert len(calls) == 3


def test_mcp_gives_up_with_classified_error(monkeypatch, no_sleep):
    calls = _flaky(monkeypatch, [httpx.ConnectError("down")] * 5)
    with pytest.raises(CGError) as e:
        asyncio.run(mcp_client.call_tool("http://analysis-mcp:8000/mcp", "run_semgrep", {}))
    assert e.value.code == ErrorCode.TOOL_ERROR and len(calls) == mcp_client.MCP_ATTEMPTS


def test_mcp_never_retries_writes_or_timeouts(monkeypatch, no_sleep):
    calls = _flaky(monkeypatch, [httpx.ConnectError("down")])
    with pytest.raises(CGError):
        asyncio.run(mcp_client.call_tool("http://github-mcp:8000/mcp", "submit_review", {}))
    assert len(calls) == 1  # a retry could post the review twice
    calls = _flaky(monkeypatch, [httpx.ReadTimeout("slow")])
    with pytest.raises(CGError) as e:
        asyncio.run(mcp_client.call_tool("http://repo-mcp:8000/mcp", "read_file", {}))
    assert e.value.code == ErrorCode.TOOL_TIMEOUT and len(calls) == 1


# ---------------------------------------------------------------- readiness
def test_readiness_reports_codes_only_and_caches():
    calls = []

    def ok():
        calls.append("ok")

    def bad():
        raise openai.AuthenticationError("key sk-123 rejected", response=_resp(401), body=None)

    r = health.Readiness({"cosmos": ok, "aoai": bad})
    ready, report = asyncio.run(r.run())
    assert not ready and report == {"cosmos": "ok", "aoai": "CONFIG_ERROR"}  # no message, no key
    asyncio.run(r.run())
    assert calls == ["ok"]  # second call served from cache


def test_missing_tools_is_a_config_error():
    ready, report = asyncio.run(health.Readiness({"tools": health.check_tools("no-such-binary-xyz")}).run())
    assert not ready and report["tools"] == "CONFIG_ERROR"


# ---------------------------------------------------------------- run records
def test_node_error_format_and_parse():
    e = graph.node_error("validate_findings", "A2A_UNREACHABLE", "AgentCallError: validator down")
    assert e.startswith("validate_findings: [A2A_UNREACHABLE]")
    assert graph.first_error([e]) == ("validate_findings", "A2A_UNREACHABLE")
    assert graph.first_error(["legacy text"]) == (None, None)


def test_failed_run_records_code_step_and_duration(monkeypatch):
    saved = {}

    class Store:
        def save_run(self, repo, run):
            saved.update(run)

    monkeypatch.setattr(graph, "get_store", lambda: Store())
    out = asyncio.run(graph.fail({"scan_id": "s1", "repo": "o/r", "mode": "full", "build_count": 2,
                                  "report_defects": ["CG-0001: path does not exist"]}))  # fmt: skip
    assert out["decision"]["decision"] == "block"
    assert saved["error_code"] == "VALIDATION_FAILED" and saved["failed_step"] == "validate_report"
    assert isinstance(saved["duration_ms"], int)


def test_incomplete_full_scan_is_recorded_with_its_cause(monkeypatch):
    saved = {}

    class Store:
        def save_run(self, repo, run):
            saved.update(run)

    monkeypatch.setattr(graph, "get_store", lambda: Store())
    state = {"scan_id": "s2", "repo": "o/r", "mode": "full", "scan_complete": False,
             "scan_meta": {"tool_errors": {"run_bandit": "[TOOL_ERROR] CGError"}}}  # fmt: skip
    graph._save_run(state, "completed", {})
    assert saved["status"] == "completed" and saved["complete"] is False
    assert saved["error_code"] == "TOOL_ERROR" and saved["failed_step"] == "scan"


def test_not_ready_is_rechecked_sooner_than_ready(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(health.time, "monotonic", lambda: clock[0])
    state = {"fail": True}

    def flaky():
        if state["fail"]:
            raise TimeoutError("cold start")

    r = health.Readiness({"aoai": flaky})
    assert asyncio.run(r.run())[0] is False
    state["fail"] = False
    clock[0] += health.NOT_READY_TTL_S + 1  # well inside READY_TTL_S
    assert asyncio.run(r.run())[0] is True


def test_github_app_readiness_fails_when_the_key_cannot_be_used(monkeypatch, tmp_path):
    """Regression (VM deployment): /ready said ok while the key file was unreadable for the container user."""
    import pytest

    from common import health
    from common.config import get_settings

    bad = tmp_path / "app.pem"
    bad.write_text("not a private key")
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", str(bad))
    monkeypatch.setenv("GITHUB_PRIVATE_KEY", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(health.ConfigError, match="unusable"):
            health.check_github_app()
    finally:
        get_settings.cache_clear()
