import json

import pytest
from pydantic import ValidationError

from common.models import Category, Finding, Severity, fingerprint

SAMPLE = {
    "id": "CG-0007",
    "category": "vulnerability",
    "severity": "critical",
    "title": "SQL injection through string-formatted query",
    "file_path": "app/db/users.py",
    "start_line": 42,
    "end_line": 47,
    "evidence": "query = \"SELECT * FROM users WHERE name = '%s'\" % name",
    "explanation": "User-controlled input is concatenated into the SQL statement.",
    "rule_id": "bandit:B608",
    "cwe": "CWE-89",
    "owasp": "A03:2021 Injection",
    "suggested_fix": 'cursor.execute("SELECT * FROM users WHERE name = %s", (name,))',
}


def test_sample_json_validates():
    f = Finding.model_validate_json(json.dumps(SAMPLE))
    assert f.category is Category.VULNERABILITY
    assert f.severity is Severity.CRITICAL
    assert f.validated is False and f.confidence == 0.0


def test_round_trip_json():
    f = Finding(**SAMPLE)
    assert Finding.model_validate_json(f.model_dump_json()) == f


@pytest.mark.parametrize(
    "field,value",
    [
        ("start_line", 0),
        ("category", "typo"),
        ("severity", "high"),
        ("cwe", "89"),
        ("owasp", "Injection"),
        ("confidence", 1.5),
        ("evidence", ""),
        ("file_path", "/etc/passwd"),
        ("file_path", "../secrets.py"),
        ("file_path", "app/../../x.py"),
        ("file_path", "C:/Windows/x.py"),
    ],
)
def test_invalid_values_rejected(field, value):
    with pytest.raises(ValidationError):
        Finding(**{**SAMPLE, field: value})


def test_end_before_start_rejected():
    with pytest.raises(ValidationError):
        Finding(**{**SAMPLE, "start_line": 50, "end_line": 40})


def test_windows_separators_normalised():
    assert Finding(**{**SAMPLE, "file_path": "app\\db\\users.py"}).file_path == "app/db/users.py"


def test_fingerprint_ignores_whitespace_and_case():
    a = fingerprint("bandit:B608", "app/db/users.py", "query = 'x' % name")
    b = fingerprint("bandit:B608", "app/db/users.py", "  QUERY='x'%name ")
    assert a == b
    assert a != fingerprint("bandit:B608", "app/db/other.py", "query = 'x' % name")
    assert Finding(**SAMPLE).fingerprint == fingerprint(
        SAMPLE["rule_id"], SAMPLE["file_path"], SAMPLE["evidence"]
    )


def test_severity_rank_orders():
    ordered = sorted(Severity, key=lambda s: s.rank, reverse=True)
    assert ordered == [Severity.CRITICAL, Severity.MAJOR, Severity.MINOR, Severity.INFO]


def test_evidence_whitespace_preserved_and_assignment_validated():
    f = Finding(**{**SAMPLE, "evidence": "    return eval(x)\n"})
    assert f.evidence == "    return eval(x)\n"  # indentation matters for evidence matching
    with pytest.raises(ValidationError):
        f.start_line = 0
