from __future__ import annotations
import os
from pathlib import Path
from typing import Any
from fastmcp import FastMCP
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
URL = os.environ.get("KKAGENT_MCP_URL", "").strip()
TOKEN = os.environ.get("KKAGENT_MCP_HTTP_TOKEN", "").strip()

async def _call(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    if not URL or not TOKEN: raise RuntimeError("kkagent bridge is disabled or missing its bearer token.")
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {TOKEN}"}) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(name, arguments=arguments or {})
            blocks = [item.text if hasattr(item, "text") else str(item) for item in (result.content or [])]
            return {"tool": name, "is_error": bool(result.isError), "content": blocks,
                "structured_content": getattr(result, "structuredContent", None)}

def register_kkagent_tools(server: FastMCP, workspace: Path) -> None:
    fixed = str(workspace.resolve())
    @server.tool()
    async def kkagent_delegate(prompt: str) -> dict[str, Any]:
        """Delegate a task to kkagent for the configured workspace only."""
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000: raise ValueError("prompt must contain 1-20000 characters.")
        return await _call("delegate", {"workspace": fixed, "prompt": prompt})
    @server.tool()
    async def kkagent_get_progress(task_id: str, wait_ms: int = 0) -> dict[str, Any]:
        """Read progress for an existing kkagent task."""
        if not task_id or len(task_id) > 200 or not 0 <= wait_ms <= 60000: raise ValueError("Invalid task_id or wait_ms.")
        return await _call("get_progress", {"task_id": task_id, "wait_ms": wait_ms})
    @server.tool()
    async def kkagent_get_result(task_id: str) -> dict[str, Any]:
        """Fetch the final report for an existing task."""
        if not task_id or len(task_id) > 200: raise ValueError("Invalid task_id.")
        return await _call("get_result", {"task_id": task_id})
    @server.tool()
    async def kkagent_continue_task(task_id: str, instruction: str) -> dict[str, Any]:
        """Continue an existing task without creating a duplicate."""
        if not task_id or len(task_id) > 200 or not instruction or len(instruction) > 20000: raise ValueError("Invalid task_id or instruction.")
        return await _call("continue_task", {"task_id": task_id, "instruction": instruction})
    @server.tool()
    async def kkagent_cancel(task_id: str) -> dict[str, Any]:
        """Cancel an existing task."""
        if not task_id or len(task_id) > 200: raise ValueError("Invalid task_id.")
        return await _call("cancel", {"task_id": task_id})
    @server.tool()
    async def kkagent_list_tasks(limit: int = 10) -> dict[str, Any]:
        """List recent tasks for the configured workspace only."""
        if not 1 <= limit <= 50: raise ValueError("limit must be between 1 and 50.")
        return await _call("list_tasks", {"workspace": fixed, "limit": limit})
