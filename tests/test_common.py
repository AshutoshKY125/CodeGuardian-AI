import json
import logging

from common.config import Settings
from common.logging import JsonFormatter, mask_secrets, scan_id_var


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("CHAT_DEPLOYMENT", "chat-test")
    monkeypatch.setenv("MAX_FILES", "5")
    monkeypatch.setenv("WEBHOOK_SECRET", "s3cr3t-value")
    s = Settings(_env_file=None)
    assert s.chat_deployment == "chat-test"
    assert s.max_files == 5
    assert "s3cr3t" not in repr(s)  # SecretStr hides the value
    assert s.webhook_secret.get_secret_value() == "s3cr3t-value"


def test_mask_secrets():
    out = mask_secrets("password = 'hunter2abc' token=ghp_ABCDEFGHIJKLMNOP")
    assert "hunter2abc" not in out
    assert "ABCDEFGHIJKLMNOP" not in out


def test_json_log_carries_scan_id():
    token = scan_id_var.set("scan-123")
    try:
        rec = logging.LogRecord("t", logging.INFO, __file__, 1, "api_key=abcd1234zz", None, None)
        payload = json.loads(JsonFormatter().format(rec))
    finally:
        scan_id_var.reset(token)
    assert payload["scan_id"] == "scan-123"
    assert "1234zz" not in payload["event"]


def test_blank_key_is_none(monkeypatch):
    monkeypatch.setenv("AOAI_API_KEY", "")
    assert Settings(_env_file=None).aoai_api_key is None


def test_aoai_endpoint_reduced_to_base(monkeypatch):
    monkeypatch.setenv("AOAI_ENDPOINT", "https://x.services.ai.azure.com/openai/v1/responses")
    assert Settings(_env_file=None).aoai_endpoint == "https://x.services.ai.azure.com/"


def test_suppressed_findings_are_not_marked_fixed():
    from common.memory import diff_findings

    statuses, fixed = diff_findings([], {"fp-suppressed", "fp-gone"}, still_present={"fp-suppressed"})
    assert fixed == ["fp-gone"]


def test_fail_node_survives_store_outage(monkeypatch):
    """Fail closed even when Cosmos is unreachable: the fail node must still return BLOCK."""
    import asyncio

    from services.orchestrator import graph

    class DownStore:
        def save_run(self, *a, **k):
            raise ConnectionError("cosmos down")

    monkeypatch.setattr(graph, "get_store", lambda: DownStore())
    out = asyncio.run(graph.fail({"scan_id": "s1", "repo": "o/r", "mode": "full", "errors": ["scan: boom"]}))
    assert out["status"] == "failed" and out["decision"]["decision"] == "block"


def test_run_sets_scan_id_for_every_node(monkeypatch, caplog):
    """Regression (Phase 14 drill): scan.failed must carry scan_id so a failed run can be found in the logs.
    LangGraph runs nodes in copied contexts, so main._run must set scan_id around the whole graph."""
    import asyncio
    import logging

    from common.logging import ContextFilter
    from services.orchestrator import graph, main

    class Store:
        def save_run(self, *a, **k):
            pass

    class FakeGraph:  # runs the real fail node in a separate task, as LangGraph does
        async def ainvoke(self, state, config):
            await asyncio.create_task(graph.fail(state))

    monkeypatch.setattr(graph, "get_store", lambda: Store())
    monkeypatch.setattr(main.app.state, "graph", FakeGraph(), raising=False)
    caplog.handler.addFilter(ContextFilter())  # as the real stdout handler does
    state = {"scan_id": "scan-77", "repo": "o/r", "mode": "full", "errors": ["validate_findings: down"]}
    with caplog.at_level(logging.INFO):
        asyncio.run(main._run("scan-77", state))
    rec = next(r for r in caplog.records if r.getMessage() == "scan.failed")
    assert rec.scan_id == "scan-77"


def test_blocking_store_calls_do_not_stall_the_event_loop(monkeypatch):
    """Regression (Phase 16 load test): sync Cosmos/Blob calls inside async nodes froze the whole
    orchestrator, so GET /scans/{id} of OTHER scans waited 5-13 s. They now run in worker threads."""
    import asyncio
    import time

    from services.orchestrator import graph

    class SlowStore:
        def save_run(self, *a, **k):
            time.sleep(0.5)  # a slow Cosmos write

    monkeypatch.setattr(graph, "get_store", lambda: SlowStore())

    async def main():
        ticks = 0

        async def heartbeat():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        hb = asyncio.create_task(heartbeat())
        await graph.fail({"scan_id": "s1", "repo": "o/r", "mode": "full", "errors": ["scan: boom"]})
        hb.cancel()
        return ticks

    assert asyncio.run(main()) >= 5  # the loop kept running during the 0.5 s write


def test_files_with_findings_ranks_vulnerable_files_first():
    from services.orchestrator.graph import _files_with_findings

    fs = [
        {"file_path": "a.py", "category": "code_smell"},
        {"file_path": "a.py", "category": "code_smell"},
        {"file_path": "b.py", "category": "vulnerability"},
    ]
    assert _files_with_findings(fs) == [("b.py", (1, 1)), ("a.py", (2, 0))]


def test_pr_scan_fails_closed_when_checkout_is_not_the_pr_head(monkeypatch):
    """Regression (Phase 16): a PR scan that cloned the wrong ref scanned other code and APPROVED."""
    import asyncio

    import common.mcp_client
    from services.orchestrator import graph

    async def clone(url, tool, args):
        return {"repo": args["scan_id"], "files": 3, "commit": "a" * 40}

    monkeypatch.setattr(common.mcp_client, "call_tool", clone)
    pr = {"scan_id": "s1", "repo_url": "https://github.com/o/r", "ref": "main", "mode": "pr"}
    bad = asyncio.run(graph.prepare_repo(pr | {"head_sha": "b" * 40}))
    assert "[VALIDATION_FAILED]" in bad["errors"][0] and "not the PR head" in bad["errors"][0]
    ok = asyncio.run(graph.prepare_repo(pr | {"head_sha": "a" * 40}))
    assert ok == {"status": "running"}
    full = asyncio.run(graph.prepare_repo(pr | {"mode": "full", "head_sha": None}))
    assert full == {"status": "running"}


def test_incomplete_pr_scan_counts_as_fail_closed(monkeypatch):
    """Regression (Phase 17 drill): an incomplete PR scan is blocked by policy ("fail closed: scan failed or
    incomplete") and must be counted as fail_closed, or the fail-closed alert never sees it."""
    from common import telemetry
    from services.orchestrator import graph

    calls = []
    monkeypatch.setattr(telemetry, "record_decision", lambda d, **kw: calls.append((d, kw)))
    monkeypatch.setattr(telemetry, "record_scan", lambda **kw: None)

    class Store:
        def save_run(self, *a, **k):
            pass

    monkeypatch.setattr(graph, "get_store", lambda: Store())
    s = {"scan_id": "s1", "repo": "o/r", "mode": "pr", "pr_number": 1, "scan_complete": False,
         "decision": {"decision": "block", "reason": "fail closed: scan failed or incomplete"},
         "scan_meta": {"tool_errors": {"run_bandit": "[TOOL_ERROR] X"}}}  # fmt: skip
    graph._save_run(s, "awaiting_review", {})
    assert calls == [("block", {"fail_closed": True})]


def test_scan_request_rejects_dot_names_and_mismatched_github_urls():
    """Regression (Phase 19 e2e check): repo '../etc' was accepted by the old pattern."""
    import pytest
    from pydantic import ValidationError

    from services.orchestrator.main import ScanRequest

    url = "https://github.com/AshutoshKY125/codeguardian-sandbox"
    assert ScanRequest(repo="AshutoshKY125/codeguardian-sandbox", repo_url=url + ".git").repo
    other_host = "https://gitlab.example.com/x/y"  # non-GitHub: no match rule
    assert ScanRequest(repo="org/r", repo_url=other_host).repo
    for repo, u in [("../etc", url), ("owner/..", url), ("-bad/r", url), ("other/repo", url)]:
        with pytest.raises(ValidationError):
            ScanRequest(repo=repo, repo_url=u)
