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
    """Regression (Phase 14 drill): scan.failed must carry scan_id so a failed run can be found in Loki.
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
