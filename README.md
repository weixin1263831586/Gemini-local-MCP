# Gemini Local MCP

Local-first MCP gateway for one configured Git workspace.

## Security model

- HTTP authentication is mandatory. `GEMINI_MCP_AUTH_MODE=static` uses `Authorization: Bearer GEMINI_MCP_AUTH_TOKEN`; `google_oauth` uses OAuth 2.1 authorization-code + PKCE through Google's identity provider.
- Google OAuth mode restricts access to verified addresses in `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS` and uses FastMCP's DCR-capable OAuth proxy.
- `write_file` always requires a separate `GEMINI_MCP_CONFIRM_TOKEN`; leave it empty to disable writes.
- The server binds only to 127.0.0.1. Do not expose port 8001 directly.
- Workspace paths are relative only; traversal and symlink components are rejected.
- Sensitive files and directories are excluded from listing, reading, searching and diffs.
- No arbitrary shell tool exists. Pytest accepts only relative test-file/node selectors, never flags.
- kkagent is disabled by default and, when enabled, is pinned to the configured workspace.

This is a single-user development gateway, not a multi-tenant isolation boundary. Use a dedicated OS account and a dedicated test worktree when possible.

## Requirements

Python 3.10+, Git, ripgrep (for `search_text`), and ngrok Agent v3.
FastMCP is pinned to 2.14.7. Both the static verifier and Google OAuth proxy APIs are available in that release.

## Install and configure

    git clone https://github.com/weixin1263831586/Gemini-local-MCP.git
    cd Gemini-local-MCP
    cp .env.example .env

Install ngrok Agent v3 from the official instructions: https://ngrok.com/download

Sign in to https://dashboard.ngrok.com/ and find the automatically assigned dev domain under Domains. The free account's assigned dev domain is stable across agent restarts; no custom domain or Cloudflare DNS is required.

Configure the ngrok agent token locally (do not put it in this repository or paste it into chat):

    ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>

Set `GEMINI_MCP_WORKSPACE` in `.env` to the absolute path of the one repository. In the default `static` mode, generate two independent tokens:

    openssl rand -hex 32
    openssl rand -hex 24

Put the first in `GEMINI_MCP_AUTH_TOKEN`. The second is optional and goes in `GEMINI_MCP_CONFIRM_TOKEN`. Never reuse the same token or commit `.env`.

## Start both services in one terminal

    chmod +x start.sh start-tunnel.sh start-all.sh stop.sh
    ./start-all.sh

The unified launcher:
1. Starts the MCP server if its configured local port is free.
2. Waits for the listener on `127.0.0.1:<PORT>`.
3. Starts ngrok and uses the stable free dev domain assigned to your account.
4. Keeps both processes attached to the same terminal. Press Ctrl+C once to stop only the child processes started by this launcher.

The MCP endpoint is `https://<your-assigned-domain>/mcp`. The tunnel forwards only to `127.0.0.1:<PORT>`; it does not expose port 8000 or bind the MCP server to a public interface.

If the MCP server is already running in another terminal, the launcher refuses to start a duplicate. Stop that server in its original terminal first, or explicitly use `./start-all.sh --reuse-existing` to attach ngrok to an existing listener after verifying its `/mcp` route. In reuse mode the launcher does not own or stop the existing MCP process.

You can still run `./start.sh` and `./start-tunnel.sh` separately for debugging. `start-tunnel.sh` now uses ngrok, not Cloudflare Quick Tunnel.

## Gemini Apps OAuth setup

For Gemini Apps Developer Mode, prefer `google_oauth` mode instead of trying to pass the static MCP bearer token as a Gemini OAuth credential.

1. Create a Google Cloud OAuth client of type **Web application**.
2. Set the authorized redirect URI to `https://<your-assigned-ngrok-domain>/auth/callback`.
3. Set `GEMINI_MCP_AUTH_MODE=google_oauth` and configure:
   - `GEMINI_MCP_PUBLIC_BASE_URL`: stable HTTPS origin only (no path).
   - `GEMINI_MCP_GOOGLE_CLIENT_ID` and `GEMINI_MCP_GOOGLE_CLIENT_SECRET`: credentials from that Google OAuth client.
   - `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS`: comma-separated allowlist of verified Google account email addresses.
   - `GEMINI_MCP_JWT_SIGNING_KEY`: stable random secret from `openssl rand -hex 32`. Keep it unchanged across restarts so OAuth state and sessions remain valid.
4. Keep `GEMINI_MCP_CONFIRM_TOKEN` separate. OAuth login does not authorize writes by itself.
5. Start with `./start-all.sh` and connect `https://<your-assigned-ngrok-domain>/mcp` in Gemini. The FastMCP OAuth proxy supports Dynamic Client Registration; choose that authentication mode when prompted.

The Google OAuth callback must exactly match the configured public origin and `/auth/callback` path. The ngrok tunnel provides HTTPS transport, not user authentication. Test MCP initialize, tool calls, and GET/SSE behavior through the public endpoint before relying on it.

Google currently lists Gemini custom apps as requiring a personal Google Account, age 18+, US availability, English, and History enabled. Check account eligibility in Gemini before spending time on OAuth setup.

Google guides:
- https://developers.google.com/connected-apps/mcp/dev-mode/usage
- https://developers.google.com/connected-apps/mcp/oauth
- https://support.google.com/gemini/answer/17209137

## Tools

Read-only: workspace_info, list_files, read_file, search_text, git_status, git_diff.
Controlled: write_file (separate confirmation token), run_check (fixed command catalog).
Optional kkagent tools are registered only when KKAGENT_ENABLED=true and both local URL and bearer token are configured. Delegation uses kkagent's own configured model/quota.

## Tests

    source .venv/bin/activate
    python -m unittest discover -s tests -v

## Stop

If started with `./start-all.sh`, press Ctrl+C once in the same terminal. The launcher stops only the processes it started. The standalone `stop.sh` script prints the safe shutdown instructions and intentionally avoids broad process-kill patterns.
