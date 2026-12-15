"""Shared Finding schema - the contract between every CodeGuardian component."""

from __future__ import annotations

import hashlib
import re
from enum import StrEnum
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Category(StrEnum):
    VULNERABILITY = "vulnerability"
    BUG = "bug"
    CODE_SMELL = "code_smell"
    ERROR = "error"


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"

    @property
    def rank(self) -> int:
        """Higher is more severe; useful for sorting."""
        return {"critical": 3, "major": 2, "minor": 1, "info": 0}[self.value]


_CWE_RE = re.compile(r"^CWE-\d+$")
_OWASP_RE = re.compile(r"^A\d{2}:\d{4}\b")


class Finding(BaseModel):
    """A single issue found in a repository."""

    model_config = ConfigDict(
        use_enum_values=False, validate_assignment=True
    )  # evidence keeps exact whitespace

    id: str
    category: Category
    severity: Severity
    title: str = Field(min_length=1)
    file_path: str = Field(description="Repository-relative POSIX path")
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    evidence: str = Field(min_length=1, description="Exact code snippet from the repo")
    explanation: str
    rule_id: str | None = None  # e.g. "bandit:B608"
    cwe: str | None = None  # e.g. "CWE-89"
    owasp: str | None = None  # e.g. "A03:2021 Injection"
    suggested_fix: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)  # set by Code Validator
    validated: bool = False

    @field_validator("file_path")
    @classmethod
    def _repo_relative(cls, v: str) -> str:
        v = v.replace("\\", "/")
        p = PurePosixPath(v)
        if not v or p.is_absolute() or re.match(r"^[A-Za-z]:", v) or ".." in p.parts:
            raise ValueError("file_path must be repository-relative without '..'")
        return str(p)

    @field_validator("cwe")
    @classmethod
    def _cwe_format(cls, v: str | None) -> str | None:
        if v is not None and not _CWE_RE.match(v):
            raise ValueError("cwe must look like 'CWE-89'")
        return v

    @field_validator("owasp")
    @classmethod
    def _owasp_format(cls, v: str | None) -> str | None:
        if v is not None and not _OWASP_RE.match(v):
            raise ValueError("owasp must start like 'A03:2021'")
        return v

    @model_validator(mode="after")
    def _line_range(self) -> Finding:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self

    @property
    def fingerprint(self) -> str:
        """Stable identity across scans: rule + path + normalised evidence."""
        return fingerprint(self.rule_id, self.file_path, self.evidence)


def normalise_snippet(snippet: str) -> str:
    return re.sub(r"\s+", "", snippet).lower()


def fingerprint(rule_id: str | None, file_path: str, evidence: str) -> str:
    raw = f"{rule_id or ''}|{file_path}|{normalise_snippet(evidence)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
