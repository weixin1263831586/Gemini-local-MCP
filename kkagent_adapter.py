from __future__ import annotations

import os
from typing import Any

from fastmcp import FastMCP
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = os.environ.get("KKAGENT_MCP_URL", "").strip()
TOKEN = os.environ.get("KKAGENT_MCP_HTTP_TOKEN", "").strip()


async def _call(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    if not URL or not TOKEN:
        raise RuntimeError(
            "kkagent bridge is disabled. Set KKAGENT_MCP_URL and KKAGENT_MCP_HTTP_TOKEN."
        )
    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with streamablehttp_client(URL, headers=headers) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(name, arguments=arguments or {})
            blocks = []
            for item in (result.content or []):
                if hasattr(item, "text"):
                    blocks.append(item.text)
                else:
                    blocks.append(str(item))
            return {
                "tool": name,
                "is_error": bool(result.isError),
                "content": blocks,
                "structured_content": getattr(result, "structuredContent", None),
            }


def register_kkagent_tools(server: FastMCP) -> None:
    @server.tool()
    async def kkagent_delegate(workspace: str, prompt: str) -> dict[str, Any]:
        """Delegate a long-running coding task to the local kkagent worker. This uses kkagent's configured model."""
        return await _call("delegate", {"workspace": workspace, "prompt": prompt})

    @server.tool()
    async def kkagent_get_progress(task_id: str, wait_ms: int = 0) -> dict[str, Any]:
        """Read progress for an existing kkagent task. Use the same task_id returned by delegate."""
        if wait_ms < 0 or wait_ms > 1_800_000:
            raise ValueError("wait_ms must be between 0 and 1800000.")
        return await _call("get_progress", {"task_id": task_id, "wait_ms": wait_ms})

    @server.tool()
    async def kkagent_get_result(task_id: str) -> dict[str, Any]:
        """Fetch the final report and review snapshot for an existing kkagent task."""
        return await _call("get_result", {"task_id": task_id})

    @server.tool()
    async def kkagent_continue_task(task_id: str, instruction: str) -> dict[str, Any]:
        """Continue or correct an existing kkagent task; do not create a duplicate task."""
        return await _call("continue_task", {"task_id": task_id, "instruction": instruction})

    @server.tool()
    async def kkagent_cancel(task_id: str) -> dict[str, Any]:
        """Cancel an existing kkagent task."""
        return await _call("cancel", {"task_id": task_id})

    @server.tool()
    async def kkagent_list_tasks(workspace: str, limit: int = 10) -> dict[str, Any]:
        """List recent kkagent tasks for one workspace."""
        if limit < 1 or limit > 50:
            raise ValueError("limit must be between 1 and 50.")
        return await _call("list_tasks", {"workspace": workspace, "limit": limit})
