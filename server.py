from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

try:
    from kkagent_adapter import register_kkagent_tools
except ImportError:
    register_kkagent_tools = None

APP_NAME = "Gemini Local Workspace"
WORKSPACE = Path(os.environ.get("GEMINI_MCP_WORKSPACE", ".")).expanduser().resolve()
CONFIRM_TOKEN = os.environ.get("GEMINI_MCP_CONFIRM_TOKEN", "")
MAX_READ_BYTES = int(os.environ.get("GEMINI_MCP_MAX_READ_BYTES", "300000"))
MAX_WRITE_BYTES = int(os.environ.get("GEMINI_MCP_MAX_WRITE_BYTES", "200000"))
MAX_SEARCH_MATCHES = int(os.environ.get("GEMINI_MCP_MAX_SEARCH_MATCHES", "200"))
BLOCKED_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
                 "credentials.json", "service-account.json", "secrets.json"}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
IGNORE_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".next",
}
# Deliberately fixed command catalog: no arbitrary shell / shell=True.
CHECKS: dict[str, list[str]] = {
    "git_status": ["git", "status", "--short", "--branch"],
    "git_diff": ["git", "diff", "--no-ext-diff", "--"],
    "git_diff_cached": ["git", "diff", "--cached", "--no-ext-diff", "--"],
    "git_recent": ["git", "log", "-8", "--oneline", "--decorate"],
    "pytest": ["python3", "-m", "pytest", "-q"],
    "pytest_collect": ["python3", "-m", "pytest", "--collect-only", "-q"],
    "ruff_check": ["ruff", "check", "."],
    "cargo_test": ["cargo", "test"],
    "cargo_fmt_check": ["cargo", "fmt", "--all", "--", "--check"],
    "npm_test": ["npm", "test", "--", "--runInBand"],
}

mcp = FastMCP(
    APP_NAME,
    instructions=(
        "You are connected to one explicitly configured local Git workspace. "
        "Use list_files/read_file/search_text/git_status/git_diff to inspect it. "
        "Never claim a change or test succeeded unless the corresponding tool confirms it. "
        "Writes require the user-provided confirmation token. Shell execution is not exposed; "
        "run_check only accepts the fixed named command catalog."
    ),
)


def _inside_workspace(raw: str) -> Path:
    candidate = (WORKSPACE / raw).resolve()
    try:
        candidate.relative_to(WORKSPACE)
    except ValueError:
        raise ValueError("Path escapes the configured workspace.")
    if candidate == WORKSPACE:
        return candidate
    return candidate


def _require_write_confirmation(token: str) -> None:
    if not CONFIRM_TOKEN:
        raise PermissionError(
            "Writes are disabled. Set GEMINI_MCP_CONFIRM_TOKEN in .env and restart."
        )
    if not token or token != CONFIRM_TOKEN:
        raise PermissionError(
            "Write denied. Ask the user to provide the current local confirmation token."
        )


def _skip(path: Path) -> bool:
    return any(part in IGNORE_DIRS for part in path.parts) or any(
        part in BLOCKED_NAMES or Path(part).suffix.lower() in BLOCKED_SUFFIXES
        for part in path.parts
    )


@mcp.tool()
def workspace_info() -> dict[str, Any]:
    """Return the configured workspace root and enabled capabilities. Read-only."""
    return {
        "workspace": str(WORKSPACE),
        "exists": WORKSPACE.is_dir(),
        "git_repository": (WORKSPACE / ".git").exists(),
        "write_enabled": bool(CONFIRM_TOKEN),
        "max_read_bytes": MAX_READ_BYTES,
        "max_write_bytes": MAX_WRITE_BYTES,
        "checks": sorted(CHECKS),
    }


@mcp.tool()
def list_files(path: str = ".", pattern: str = "*", limit: int = 300) -> dict[str, Any]:
    """List files under the workspace. Paths cannot escape the configured root."""
    base = _inside_workspace(path)
    if not base.exists() or not base.is_dir():
        raise ValueError("Directory does not exist.")
    limit = max(1, min(limit, 1000))
    items: list[str] = []
    truncated = False
    for current, dirs, names in os.walk(base):
        current_path = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".tox"))
        for name in sorted(names):
            p = current_path / name
            if _skip(p.relative_to(WORKSPACE)):
                continue
            rel = p.relative_to(WORKSPACE).as_posix()
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel, pattern):
                items.append(rel)
                if len(items) >= limit:
                    truncated = True
                    break
        if truncated:
            break
    return {"files": items, "count": len(items), "truncated": truncated}


@mcp.tool()
def read_file(path: str, start_line: int = 1, end_line: int = 400) -> dict[str, Any]:
    """Read a UTF-8 text file with line bounds. Binary and oversized files are rejected."""
    target = _inside_workspace(path)
    if _skip(target.relative_to(WORKSPACE)):
        raise PermissionError("Sensitive paths are blocked from MCP access.")
    if not target.is_file():
        raise ValueError("File does not exist.")
    size = target.stat().st_size
    if size > MAX_READ_BYTES:
        raise ValueError(f"File is {size} bytes; limit is {MAX_READ_BYTES}. Narrow or split it.")
    data = target.read_bytes()
    if b"\x00" in data:
        raise ValueError("Binary file is not supported.")
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    start = max(1, start_line)
    end = max(start, min(end_line, start + 999, len(lines)))
    return {
        "path": target.relative_to(WORKSPACE).as_posix(),
        "total_lines": len(lines),
        "start_line": start,
        "end_line": end,
        "content": "\n".join(f"{i}: {lines[i-1]}" for i in range(start, end + 1)),
    }


@mcp.tool()
def search_text(query: str, path: str = ".", glob: str = "*", case_insensitive: bool = False,
                limit: int = 100) -> dict[str, Any]:
    """Search text using ripgrep. Searches only inside the configured workspace."""
    if not query or len(query) > 500:
        raise ValueError("query must contain 1-500 characters.")
    base = _inside_workspace(path)
    if not base.exists():
        raise ValueError("Search path does not exist.")
    limit = max(1, min(limit, MAX_SEARCH_MATCHES))
    cmd = ["rg", "--line-number", "--no-heading", "--color", "never", "--glob", glob]
    for blocked in [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx",
                    "id_rsa", "id_ed25519", "credentials.json", "service-account.json",
                    "secrets.json"]:
        cmd += ["--glob", f"!{blocked}"]
    if case_insensitive:
        cmd.append("--ignore-case")
    cmd += ["--max-count", "100", "--", query, str(base)]
    result = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True, timeout=30)
    if result.returncode not in (0, 1):
        raise RuntimeError((result.stderr or "rg failed").strip())
    lines = result.stdout.splitlines()
    return {"matches": lines[:limit], "count": min(len(lines), limit),
            "truncated": len(lines) > limit}


@mcp.tool()
def git_status() -> str:
    """Return git status for the configured workspace. Read-only."""
    return _run_git(["status", "--short", "--branch"])


@mcp.tool()
def git_diff(staged: bool = False, path: str = "") -> str:
    """Return a bounded diff. Read-only; does not include untracked files."""
    cmd = ["git", "diff", "--no-ext-diff", "--no-renames"]
    if staged:
        cmd.append("--cached")
    cmd += ["--", ":(exclude)**/.env", ":(exclude)**/.env.*",
            ":(exclude)**/*.pem", ":(exclude)**/*.key", ":(exclude)**/*.p12",
            ":(exclude)**/*.pfx", ":(exclude)**/credentials.json",
            ":(exclude)**/service-account.json", ":(exclude)**/secrets.json"]
    if path:
        target = _inside_workspace(path)
        cmd.append(target.relative_to(WORKSPACE).as_posix())
    return _run_git(cmd, max_output=120_000)


def _run_git(args: list[str], max_output: int = 80_000) -> str:
    p = subprocess.run(["git", *args], cwd=WORKSPACE, capture_output=True, text=True, timeout=30)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    output = p.stdout
    if len(output) > max_output:
        output = output[:max_output] + "\n...[truncated]"
    return output


@mcp.tool()
def write_file(path: str, content: str, confirmation_token: str) -> dict[str, Any]:
    """Create/replace one UTF-8 file inside the workspace. Requires local confirmation token."""
    _require_write_confirmation(confirmation_token)
    target = _inside_workspace(path)
    if target.is_dir():
        raise ValueError("Target is a directory.")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        raise ValueError(f"Content exceeds {MAX_WRITE_BYTES} bytes.")
    if target.exists() and target.is_symlink():
        raise ValueError("Symlink targets are not writable.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    return {"written": True, "path": target.relative_to(WORKSPACE).as_posix(),
            "bytes": len(encoded)}


@mcp.tool()
def run_check(check_name: str, extra_args: list[str] | None = None) -> dict[str, Any]:
    """Run one named, pre-approved check. No shell is used; arbitrary commands are rejected."""
    if check_name not in CHECKS:
        raise ValueError(f"Unknown check. Allowed checks: {', '.join(sorted(CHECKS))}")
    extra_args = extra_args or []
    if len(extra_args) > 20 or any(
        not isinstance(a, str) or len(a) > 200 or a.startswith("-") and a in {"-c", "--exec"}
        for a in extra_args
    ):
        raise ValueError("Invalid extra arguments.")
    # pytest can be narrowed to a path/node id; no shell interpretation.
    if check_name not in {"pytest", "pytest_collect"} and extra_args:
        raise ValueError("Extra arguments are only supported for pytest checks.")
    cmd = CHECKS[check_name] + extra_args
    proc = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True, timeout=1800)
    stdout = proc.stdout[-60_000:]
    stderr = proc.stderr[-30_000:]
    return {"check": check_name, "command": shlex.join(cmd), "exit_code": proc.returncode,
            "passed": proc.returncode == 0, "stdout": stdout, "stderr": stderr}


# Optional bridge to the user's existing local kkagent MCP HTTP service.
# The adapter is enabled only when KKAGENT_MCP_URL and KKAGENT_MCP_HTTP_TOKEN are set.
if register_kkagent_tools is not None:
    register_kkagent_tools(mcp)



if __name__ == "__main__":
    if not WORKSPACE.is_dir():
        raise SystemExit(f"GEMINI_MCP_WORKSPACE is not a directory: {WORKSPACE}")
    # Bind loopback only. cloudflared is the only intended public ingress.
    mcp.run(transport="http", host="127.0.0.1", port=int(os.environ.get("PORT", "8000")),
            path="/mcp")
