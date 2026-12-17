"""Phase 18: the live telemetry audit must actually catch what it looks for (no silent PASS)."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hygiene_audit", ROOT / "monitoring/hygiene_audit.py")
audit = importlib.util.module_from_spec(spec)
sys.modules["hygiene_audit"] = audit
spec.loader.exec_module(audit)

SECRETS = {"AOAI_API_KEY": "fake" + "value0123456789"}
CODE = {'query = "SELECT * FROM users WHERE id = %s" % user_id'}


def test_clean_log_line_passes():
    line = '{"event": "tool.call", "tool": "read_file", "file_path": "app/db.py", "duration_ms": 41}'
    assert audit.find_violations(line, SECRETS, CODE) == []


def test_each_violation_kind_is_caught_without_echoing_the_value():
    bad = [
        ("api key fakevalue0123456789 leaked", "env-secret:AOAI_API_KEY"),
        ("token " + "ghp_" + "a" * 36, "secret-shape:github-token"),
        ("-----BEGIN RSA " + "PRIVATE KEY-----", "secret-shape:private-key"),
        ('evidence: query = "SELECT * FROM users WHERE id = %s" % user_id', "source-code"),
        ("contact jane.doe@example.org", "personal-data:email"),
    ]
    for text, expected in bad:
        found = audit.find_violations(text, SECRETS, CODE)
        assert any(f.startswith(expected) for f in found), (expected, found)
        assert all("fakevalue" not in f and "jane" not in f for f in found)


def test_masked_values_and_allowed_addresses_pass():
    masked = "api_key=fake**** noreply@anthropic.com viewer@localhost"
    assert audit.find_violations(masked, SECRETS, CODE) == []
