"""Minimal async MCP client: call one tool on a streamable-HTTP MCP server and get plain JSON back.
(version-sensitive: written against the `mcp` 1.x client API)"""

from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class MCPToolError(RuntimeError):
    pass


async def call_tool(url: str, name: str, args: dict[str, Any], timeout: float = 600) -> Any:
    async with streamablehttp_client(url, timeout=timeout) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, args)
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


def _text(result) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)
