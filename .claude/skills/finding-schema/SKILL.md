---
name: finding-schema
description: Use when creating, changing or consuming the CodeGuardian `Finding` model (common/models.py), writing a static-analysis normaliser (Semgrep/Bandit/pip-audit/Gitleaks/Ruff → Finding), mapping tool severities to critical/major/minor/info, or computing finding fingerprints.
---

# Finding schema and normalisers

Every component exchanges `common.models.Finding`. It is the contract between agents, the A2A payloads, Cosmos and the reports.

## Canonical model
```python
class Category(str, Enum):
    VULNERABILITY = "vulnerability"
    BUG = "bug"
    CODE_SMELL = "code_smell"
    ERROR = "error"


class Severity(str, Enum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"


class Finding(BaseModel):
    id: str
    category: Category
    severity: Severity
    title: str
    file_path: str
    start_line: int
    end_line: int
    evidence: str  # exact snippet from the repo
    explanation: str
    rule_id: str | None = None
    cwe: str | None = None
    owasp: str | None = None
    suggested_fix: str
    confidence: float = 0.0  # set by Code Validator
    validated: bool = False
```

## Rules
- Add fields only as **optional with defaults**, so stored findings stay readable. Never rename or remove a field without a migration in `evaluation/` and the Cosmos reader.
- Add validators: `start_line >= 1`, `end_line >= start_line`, `0 <= confidence <= 1`, `cwe` matches `^CWE-\d+$`, `owasp` matches `^A\d{2}:\d{4}`.
- `file_path` is repository-relative and uses POSIX separators. It must never be absolute and never contain `..`.
- IDs in reports use the form `CG-0001`, assigned by the Report Generator in a stable order (severity, then path, then line).

## Writing a normaliser (`mcp_servers/analysis_mcp/normalisers/<tool>.py`)
1. Parse the tool's JSON output only. **No LLM** in normalisers.
2. Map the tool's severity to `Severity` with an explicit table, for example Bandit HIGH → MAJOR (CRITICAL if the CWE is 89, 78, 798 or 502), MEDIUM → MINOR, LOW → INFO. Gitleaks → always VULNERABILITY / CRITICAL. pip-audit with a known fix → VULNERABILITY / MAJOR.
3. Fill `evidence` by reading the real lines from the file, not from tool messages. For secrets, **mask** the value (keep the first 4 characters, then `****`).
4. Set `rule_id` to `<tool>:<rule>` (for example `bandit:B608`).
5. Leave `validated=False` and `confidence=0.0`. Only the Code Validator sets them.

## Fingerprint
`sha256(f"{rule_id}|{file_path}|{normalise(evidence)}")`, where `normalise` strips whitespace and lowercases. Use it for memory, suppression and the new/existing/fixed tags.

## Tests
Add a fixture with the tool's raw output to `tests/fixtures/` and assert that the normaliser returns valid `Finding` objects with the expected category and severity.
