"""Shared safety helpers for MCP servers: sandboxed paths and safe subprocess calls."""

from __future__ import annotations

import os
import subprocess  # noqa: S404 - used only with argument lists, never a shell
from dataclasses import dataclass
from pathlib import Path

WORK_ROOT = Path(os.environ.get("CG_WORK_ROOT", "/work")).resolve()
MAX_OUTPUT = 5_000_000  # bytes kept from a tool's stdout
_SAFE_ENV_KEYS = ("PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "TEMP", "TMP", "LANG")


class UnsafePathError(ValueError):
    pass


def safe_path(rel: str, root: Path = WORK_ROOT) -> Path:
    """Resolve `rel` under `root`; reject traversal, absolute paths and symlink escapes."""
    root = root.resolve()
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise UnsafePathError(f"path outside workspace: {rel!r}")
    return p


@dataclass
class ToolRun:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def run_tool(args: list[str], cwd: Path, timeout: int = 300) -> ToolRun:
    """Run an analyser with an argument list, a timeout, a scrubbed env and capped output."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(  # noqa: S603 - args is a list built by our own code
            args, cwd=cwd, env=env, capture_output=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return ToolRun(-1, "", f"timeout after {timeout}s", timed_out=True)
    except FileNotFoundError:
        return ToolRun(-1, "", f"tool not installed: {args[0]}")
    out = proc.stdout[:MAX_OUTPUT].decode("utf-8", errors="replace")
    err = proc.stderr[:20_000].decode("utf-8", errors="replace")
    return ToolRun(proc.returncode, out, err)
