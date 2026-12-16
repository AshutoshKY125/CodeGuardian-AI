"""Minimal async MCP client: call one tool on a streamable-HTTP MCP server and get plain JSON back.
(version-sensitive: written against the `mcp` 1.x client API)"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import urlparse

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from common.logging import get_logger, log_event

log = get_logger("mcp.client")


class MCPToolError(RuntimeError):
    pass


async def call_tool(url: str, name: str, args: dict[str, Any], timeout: float = 600) -> Any:
    """One MCP tool call, traced as `tool.call` (spec 7.5) and counted in cg.tool.calls{tool,status}."""
    from common.telemetry import span, tool_calls, tool_duration_ms

    server = (urlparse(url).hostname or "mcp").split(".")[0]
    status, t0 = "error", time.perf_counter()
    with span("tool.call", tool=name, mcp_server=server) as sp:
        try:
            async with streamablehttp_client(url, timeout=timeout) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, args)
            status = "error" if result.isError or _is_error_payload(result) else "ok"
        finally:
            ms = (time.perf_counter() - t0) * 1000
            sp.set_attributes({"cg.status": status, "cg.duration_ms": round(ms)})
            tool_calls.add(1, {"tool": name, "status": status})
            tool_duration_ms.record(ms, {"tool": name})
            log_event(log, "tool.call", logging.INFO if status == "ok" else logging.WARNING,
                      tool=name, mcp_server=server, status=status, duration_ms=round(ms))  # fmt: skip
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
