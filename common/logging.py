"""JSON logging with a scan_id correlation id carried through a context variable."""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar

scan_id_var: ContextVar[str | None] = ContextVar("scan_id", default=None)

# Mask obvious secrets before anything is written to logs.
_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|token)(\s*[=:]\s*)(['\"]?)([^\s'\"]{4})[^\s'\"]*"),
    re.compile(r"\b(ghp_|github_pat_|sk-)([A-Za-z0-9_]{4})[A-Za-z0-9_]+"),
]


def mask_secrets(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(r"\1\2\3\4****", text)
    return _SECRET_PATTERNS[1].sub(r"\1\2****", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": mask_secrets(record.getMessage()),
            "scan_id": scan_id_var.get(),
        }
        if record.exc_info:
            payload["exc"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
