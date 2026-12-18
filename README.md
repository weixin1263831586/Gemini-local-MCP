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

Python 3.10+, Git, ripgrep (for search_text), and cloudflared (for a temporary HTTPS tunnel).
FastMCP is pinned to 2.14.7. Both the static verifier and Google OAuth proxy APIs are available in that release.

## Install and configure

    git clone https://github.com/weixin1263831586/Gemini-local-MCP.git
    cd Gemini-local-MCP
    cp .env.example .env

Set `GEMINI_MCP_WORKSPACE` to the absolute path of the one repository. In the default `static` mode, generate two independent tokens:

    openssl rand -hex 32
    openssl rand -hex 24

Put the first in GEMINI_MCP_AUTH_TOKEN. The second is optional and goes in GEMINI_MCP_CONFIRM_TOKEN. Never reuse the same token or commit .env.

## Start

    chmod +x start.sh start-tunnel.sh stop.sh
    ./start.sh

The MCP endpoint listens on `http://127.0.0.1:8001/mcp`. Port 8000 is not used by the default configuration.

In a second terminal:

    ./start-tunnel.sh

Use the generated HTTPS hostname with /mcp appended. Quick Tunnel URLs change after restart.

## Gemini Apps OAuth setup

For Gemini Apps Developer Mode, prefer `google_oauth` mode instead of trying to pass the static MCP bearer token as a Gemini OAuth credential.

1. Create a Google Cloud OAuth client of type **Web application**.
2. Set the authorized redirect URI to `https://<stable-public-host>/auth/callback`.
3. Set `GEMINI_MCP_AUTH_MODE=google_oauth` and configure:
   - `GEMINI_MCP_PUBLIC_BASE_URL`: stable HTTPS origin only (no path).
   - `GEMINI_MCP_GOOGLE_CLIENT_ID` and `GEMINI_MCP_GOOGLE_CLIENT_SECRET`: credentials from that Google OAuth client.
   - `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS`: comma-separated allowlist of verified Google account email addresses.
   - `GEMINI_MCP_JWT_SIGNING_KEY`: stable random secret from `openssl rand -hex 32`. Keep it unchanged across restarts so OAuth state and sessions remain valid.
4. Keep `GEMINI_MCP_CONFIRM_TOKEN` separate. OAuth login does not authorize writes by itself.
5. Restart the MCP server, expose it through a **named Cloudflare Tunnel with a stable hostname**, and connect `https://<stable-public-host>/mcp` in Gemini. The FastMCP OAuth proxy supports Dynamic Client Registration; choose that authentication mode when prompted.

Do not use a Quick Tunnel hostname for a production OAuth callback: its hostname changes after restart and must exactly match the Google Cloud authorized redirect URI. Cloudflare Tunnel provides HTTPS transport, not user authentication.

To create a stable named tunnel (replace the hostname and UUID with your own values):

    cloudflared tunnel login
    cloudflared tunnel create gemini-local-mcp
    cloudflared tunnel route dns gemini-local-mcp mcp.example.com

Create `~/.cloudflared/config.yml`:

    tunnel: <TUNNEL-UUID>
    credentials-file: /home/your-user/.cloudflared/<TUNNEL-UUID>.json
    ingress:
      - hostname: mcp.example.com
        service: http://127.0.0.1:8001
      - service: http_status:404

Set `CLOUDFLARE_TUNNEL_NAME=gemini-local-mcp` and `CLOUDFLARE_TUNNEL_CONFIG=/home/your-user/.cloudflared/config.yml` in `.env`. The tunnel script uses the named tunnel when configured and otherwise preserves Quick Tunnel behavior. Keep the tunnel credentials JSON and Cloudflare certificate outside Git.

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

Stop each foreground process with Ctrl+C. stop.sh intentionally avoids broad pkill patterns so unrelated Python or cloudflared services are not terminated.
