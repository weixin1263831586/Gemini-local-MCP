# Gemini Local MCP

Local-first MCP gateway for one configured Git workspace.

## Security model

- Every MCP request requires Authorization: Bearer GEMINI_MCP_AUTH_TOKEN.
- write_file additionally requires a separate GEMINI_MCP_CONFIRM_TOKEN. Leave it empty to disable writes.
- The server binds only to 127.0.0.1. Do not expose port 8001 directly.
- Workspace paths are relative only; traversal and symlink components are rejected.
- Sensitive files and directories are excluded from listing, reading, searching and diffs.
- No arbitrary shell tool exists. Pytest accepts only relative test-file/node selectors, never flags.
- kkagent is disabled by default and, when enabled, is pinned to the configured workspace.

This is a single-user development gateway, not a multi-tenant isolation boundary. Use a dedicated OS account and a dedicated test worktree when possible.

## Requirements

Python 3.10+, Git, ripgrep (for search_text), and cloudflared (for a temporary HTTPS tunnel).
FastMCP is pinned to 2.14.7; its StaticTokenVerifier import path was checked against that release.

## Install and configure

    git clone https://github.com/weixin1263831586/Gemini-local-MCP.git
    cd Gemini-local-MCP
    cp .env.example .env

Set GEMINI_MCP_WORKSPACE to the absolute path of the one repository. Generate two independent tokens:

    openssl rand -hex 32
    openssl rand -hex 24

Put the first in GEMINI_MCP_AUTH_TOKEN. The second is optional and goes in GEMINI_MCP_CONFIRM_TOKEN. Never reuse the same token or commit .env.

## Start

    chmod +x start.sh start-tunnel.sh stop.sh
    ./start.sh

The MCP endpoint listens on http://127.0.0.1:8001/mcp. Port 8000 is not used by the default configuration.

In a second terminal:

    ./start-tunnel.sh

Use the generated HTTPS hostname with /mcp appended. Quick Tunnel URLs change after restart.

## Client authentication

Cloudflare Quick Tunnel provides HTTPS transport, not user authentication. Configure the MCP client to send Authorization: Bearer with GEMINI_MCP_AUTH_TOKEN. If the client cannot send a bearer token, put an identity-aware access proxy with a restrictive policy in front of the tunnel. Do not disable server authentication to work around client incompatibility.

Gemini Apps Developer Mode availability and authentication support depend on Google's current client/account implementation. Confirm that the client can send the required credential before exposing the endpoint.

Google guide: https://developers.google.com/connected-apps/mcp/dev-mode/usage

## Tools

Read-only: workspace_info, list_files, read_file, search_text, git_status, git_diff.
Controlled: write_file (separate confirmation token), run_check (fixed command catalog).
Optional kkagent tools are registered only when KKAGENT_ENABLED=true and both local URL and bearer token are configured. Delegation uses kkagent's own configured model/quota.

## Tests

    source .venv/bin/activate
    python -m unittest discover -s tests -v

## Stop

Stop each foreground process with Ctrl+C. stop.sh intentionally avoids broad pkill patterns so unrelated Python or cloudflared services are not terminated.
