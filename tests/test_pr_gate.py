import hashlib
import hmac
import json

import pytest

from common.models import Finding
from services.orchestrator import webhook
from services.pr_gate_agent.policy import Decision, decide


def f(category="vulnerability", severity="critical", validated=True, i="CG-0001") -> Finding:
    return Finding(id=i, category=category, severity=severity, title="t", file_path="a.py", start_line=1,
                   end_line=1, evidence="x", explanation="e", suggested_fix="s",
                   validated=validated)  # fmt: skip


@pytest.mark.parametrize(
    "findings,scan_ok,report_ok,expected",
    [
        ([f()], True, True, Decision.BLOCK),
        ([f("bug", "major")], True, True, Decision.BLOCK),
        ([f("error", "critical")], True, True, Decision.BLOCK),
        ([f("code_smell", "major")], True, True, Decision.APPROVE_WITH_WARNINGS),  # smells never block
        ([f("vulnerability", "minor")], True, True, Decision.APPROVE_WITH_WARNINGS),
        ([f(validated=False)], True, True, Decision.APPROVE),  # unvalidated never reaches the decision
        ([], True, True, Decision.APPROVE),
        ([], False, True, Decision.BLOCK),  # scan failed -> fail closed
        ([], True, False, Decision.BLOCK),  # report invalid -> fail closed
    ],
)
def test_gate_policy_table(findings, scan_ok, report_ok, expected):
    assert decide(findings, scan_ok, report_ok).decision is expected


def _sig(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_signature_verification():
    body = b'{"a":1}'
    assert webhook.verify_signature("s3cret", body, _sig("s3cret", body))
    assert not webhook.verify_signature("s3cret", body, _sig("other", body))  # wrong secret
    assert not webhook.verify_signature("s3cret", body + b" ", _sig("s3cret", body))  # tampered body
    assert not webhook.verify_signature("s3cret", body, None)  # unsigned
    assert not webhook.verify_signature("", body, _sig("", body))  # no secret configured -> reject


def test_webhook_endpoint(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from common.config import Settings

    monkeypatch.setattr(webhook, "get_settings", lambda: Settings(_env_file=None, webhook_secret="s3cret"))
    started = []

    async def fake_start(*args):
        started.append(args)

    monkeypatch.setattr(webhook, "start_pr_scan", fake_start)
    app = FastAPI()
    app.include_router(webhook.router)
    client = TestClient(app)
    head = {"sha": "abc", "ref": "f", "repo": {"clone_url": "https://github.com/o/r.git"}}
    pr = {"number": 7, "head": head}
    payload = {"action": "opened", "repository": {"full_name": "o/r"}, "pull_request": pr}
    body = json.dumps(payload).encode()
    hdr = {
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": "d-1",
        "X-Hub-Signature-256": _sig("s3cret", body),
    }
    assert client.post("/webhooks/github", content=body, headers=hdr).json() == {"status": "accepted"}
    assert client.post("/webhooks/github", content=body, headers=hdr).json() == {"status": "duplicate"}
    bad = hdr | {"X-Hub-Signature-256": _sig("wrong", body), "X-GitHub-Delivery": "d-2"}
    assert client.post("/webhooks/github", content=body, headers=bad).status_code == 401
    closed = json.dumps(payload | {"action": "closed"}).encode()
    hdr2 = hdr | {"X-GitHub-Delivery": "d-3", "X-Hub-Signature-256": _sig("s3cret", closed)}
    assert client.post("/webhooks/github", content=closed, headers=hdr2).json() == {"status": "ignored"}
    assert len(started) == 1 and started[0][:3] == ("o/r", 7, "abc")
