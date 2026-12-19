# Gemini Local MCP

A local-first MCP gateway that exposes one explicitly configured Git workspace to Gemini Web and other MCP clients.

**For a complete, repeatable deployment, start with [Deployment Guide](docs/DEPLOYMENT.md).**
For errors and recovery steps, see [Troubleshooting](docs/TROUBLESHOOTING.md).

## Quick start

1. Install Python 3.10+, Git, ripgrep and ngrok Agent v3.
2. Clone this repository, create a virtual environment, and install the pinned dependencies:

   ```bash
   git clone https://github.com/weixin1263831586/Gemini-local-MCP.git
   cd Gemini-local-MCP
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   cp .env.example .env
   chmod 600 .env
   ```

3. Configure the ngrok Agent token locally with `ngrok config add-authtoken <YOUR_NGROK_AUTHTOKEN>`.
4. Configure Google OAuth for Gemini Web:

   ```bash
   bash ./configure-gemini-oauth.sh
   ```

5. Set `GEMINI_MCP_WORKSPACE` in `.env` to the absolute path of the one repository Gemini may access.
6. Start both processes:

   ```bash
   chmod +x start.sh start-tunnel.sh start-all.sh stop.sh
   ./start-all.sh
   ```

7. Add the exact `https://<ngrok-domain>/auth/callback` URI printed by the helper to the Google Cloud OAuth Web Client's **Authorized redirect URIs**.
8. Connect `https://<ngrok-domain>/mcp` as a custom MCP server in Gemini Web. Leave Gemini's downstream client credentials empty when the UI supports Dynamic Client Registration (DCR).

Do not copy secrets into chat, source control, shell command arguments, or Gemini's custom-app client ID/secret fields. The Google OAuth client credentials belong only in the local `.env` file.

## Authentication modes

- `static`: bearer-token authentication for MCP clients that can set an Authorization header. Requires `GEMINI_MCP_AUTH_TOKEN` with at least 32 characters.
- `google_oauth`: OAuth 2.1 authorization-code flow with PKCE, DCR, consent, refresh tokens, and an allowlist of verified Google email addresses. **This mode does not require `GEMINI_MCP_AUTH_TOKEN`.**

Gemini Web custom MCP connections should use `google_oauth`. Static mode is not a workaround for Gemini's OAuth requirements.

## Security boundaries

- The MCP server binds only to `127.0.0.1`; ngrok forwards to that loopback listener. Do not bind the MCP server to `0.0.0.0` or expose port 8001 directly.
- OAuth access is limited to verified accounts listed in `GEMINI_MCP_ALLOWED_GOOGLE_EMAILS`.
- `write_file` requires a separate `GEMINI_MCP_CONFIRM_TOKEN`. Leave it empty to disable writes.
- Workspace paths are relative only. Traversal, symlink components, sensitive files and generated directories are blocked.
- No arbitrary shell tool is exposed. `run_check` accepts only a fixed command catalog; pytest accepts relative test selectors, not arbitrary flags.
- kkagent integration is disabled unless explicitly enabled.
- This is a single-user development gateway, not a multi-tenant security boundary. Prefer a dedicated OS account and dedicated Git worktree.

## MCP tools

Read-only tools include `workspace_info`, `list_files`, `read_file`, `search_text`, `git_status`, and `git_diff`. Controlled execution uses `run_check`. `write_file` is separately gated by a local confirmation token.

## Validation

Run unit tests:

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
```

Check the deployment without exposing credentials:

```bash
python3 diagnose.py
```

The diagnostic reports HTTP status codes and endpoint reachability only; it never prints OAuth secrets, tokens, or authorization URLs.

## Further documentation

- [Deployment Guide](docs/DEPLOYMENT.md) — new host setup, Google Cloud OAuth, ngrok, Gemini connection, update and redeployment.
- [Troubleshooting](docs/TROUBLESHOOTING.md) — DCR, OAuth discovery, consent, callback, token exchange, 401 and ngrok errors.


## One-call read-only workspace audit

Gemini clients may ask for separate approvals when a task requires several MCP tools. For common repository reviews, use the composite `workspace_audit` tool: it performs a bounded, read-only status check, returns staged and unstaged diffs separately, lists untracked paths without reading their contents, and can optionally search for source references. This reduces the approval flow to one tool permission while keeping each operation explicit.

Example request:

```text
Call workspace_audit with include_diffs=true, include_untracked=true,
reference_queries=["system-events.js"], and max_diff_chars=60000.
Only inspect information. Do not modify, stage, commit, or delete anything.
```

The tool does not grant permissions or bypass the Gemini client's approval controls. The user still decides whether to allow it once or always. It does not invoke write tools or arbitrary shell commands.
