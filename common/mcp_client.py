"""Minimal async MCP client: call one tool on a streamable-HTTP MCP server and get plain JSON back.
(version-sensitive: written against the `mcp` 1.x client API)

Phase 15 error handling:
- a connection failure (server down or restarting; never a timeout) is retried with
  exponential backoff, at most MCP_ATTEMPTS times, and only for tools that are safe to repeat;
  writes that could duplicate (create a check run, submit a review, post a comment) never retry;
- after the last attempt it raises CGError(TOOL_ERROR | TOOL_TIMEOUT): callers fail closed;
- a tool that ran and reported an error raises MCPToolError (TOOL_ERROR, not retried).
Every attempt is a `tool.call` span, a cg.tool.calls sample and a `tool.call` log line; every retry
adds to cg.retries.total{component=<mcp server>, error_code}.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from common.errors import CGError, ErrorCode, classify
from common.logging import get_logger, log_event

log = get_logger("mcp.client")
MCP_ATTEMPTS = 3
NOT_IDEMPOTENT = {"create_check_run", "submit_review", "post_comment"}


class MCPToolError(CGError):
    """The tool ran and returned an error (not retried)."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.TOOL_ERROR, message, retryable=False)


async def call_tool(url: str, name: str, args: dict[str, Any], timeout: float = 600) -> Any:
    """One MCP tool call (with retries for connection failures). See the module docstring."""
    from common.a2a_client import backoff_seconds
    from common.telemetry import retries_total

    server = (urlparse(url).hostname or "mcp").split(".")[0]
    attempts = 1 if name in NOT_IDEMPOTENT else MCP_ATTEMPTS
    for attempt in range(1, attempts + 1):
        try:
            return await _call_once(url, server, name, args, timeout)
        except MCPToolError:
            raise
        except Exception as exc:
            code = classify(exc)
            if code is ErrorCode.INTERNAL_ERROR:
                raise
            # Retry only connection failures (the tool never ran). A timeout already waited the full
            # budget, so repeating it could stall a scan for many minutes: fail now instead.
            if attempt == attempts or code is not ErrorCode.TOOL_ERROR:
                raise CGError(code, f"{name} on {server}: {type(exc).__name__} after {attempt} attempt(s)",
                              retryable=False) from exc  # fmt: skip
            retries_total.add(1, {"component": server, "error_code": str(code)})
            delay = backoff_seconds(attempt, base=0.5, cap=5)
            log_event(log, "tool.retry", logging.WARNING, tool=name, mcp_server=server, attempt=attempt,
                      error_code=str(code), delay_ms=round(delay * 1000))  # fmt: skip
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")


async def _call_once(url: str, server: str, name: str, args: dict[str, Any], timeout: float) -> Any:
    """One attempt, traced as `tool.call` (spec 7.5) and counted in cg.tool.calls{tool,status}."""
    from common.telemetry import record_error, span, tool_calls, tool_duration_ms

    status, code, t0 = "error", None, time.perf_counter()
    with span("tool.call", tool=name, mcp_server=server) as sp:
        try:
            async with streamablehttp_client(url, timeout=timeout) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, args)
            status = "error" if result.isError or _is_error_payload(result) else "ok"
            if result.isError:
                code = record_error(None, server, ErrorCode.TOOL_ERROR)
        except Exception as exc:
            code = record_error(exc, server)
            raise
        finally:
            ms = (time.perf_counter() - t0) * 1000
            sp.set_attributes({"cg.status": status, "cg.duration_ms": round(ms)})
            tool_calls.add(1, {"tool": name, "status": status})
            tool_duration_ms.record(ms, {"tool": name})
            log_event(log, "tool.call", logging.INFO if status == "ok" else logging.WARNING,
                      tool=name, mcp_server=server, status=status, duration_ms=round(ms),
                      error_code=code)  # fmt: skip
    if result.isError:
        raise MCPToolError(f"{name}: {_text(result)[:500]}")
    if result.structuredContent is not None:
        sc = result.structuredContent
        return sc["result"] if set(sc) == {"result"} else sc  # FastMCP wraps non-dict returns
    text = _text(result)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _is_error_payload(result) -> bool:
    sc = result.structuredContent
    return isinstance(sc, dict) and "error" in sc


def _text(result) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)
